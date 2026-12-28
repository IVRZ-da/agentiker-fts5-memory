#!/usr/bin/env python3
"""Importiert den vorhandenen Wissensbestand in den FTS5-Store.

Quellen:
  - ~/.hermes/memories/MEMORY.md   (Bloecke, Trenner ist eine Zeile mit "§")
  - ~/.hermes/memories/USER.md     (dito)
  - ~/.hermes/skills/**/SKILL.md   (in Chunks)
  - ~/.hermes/skills/**/references/*.md (in Chunks)

Idempotent: der Store dedupliziert ueber sha1(content). Ein erneuter Lauf aendert nichts,
ausser es sind neue Inhalte dazugekommen.

Aufruf:
  python3 importer.py --dry-run
  python3 importer.py
  python3 importer.py --db /pfad/memory.db --verbose
"""
from __future__ import annotations

import argparse
import fcntl
import os
import re
import sys
import time
from typing import Iterator

try:  # als Paket
    from .store import DEFAULT_DB, Store, scope_from_origin, skill_from_origin
except ImportError:  # standalone
    from store import DEFAULT_DB, Store, scope_from_origin, skill_from_origin  # type: ignore

HERMES_HOME = os.path.expanduser(os.environ.get("HERMES_HOME", "~/.hermes"))

# R22-B5: Provider, miss_report, v11_diagnose und bench lesen FTS5_MEMORY_DB — der
# Importer und die uebrigen Tools nahmen immer DEFAULT_DB. Ein Lauf mit gesetzter
# Variable importierte damit in die falsche Datei.
DB_PFAD = os.path.expanduser(os.environ.get("FTS5_MEMORY_DB") or DEFAULT_DB)


def _lock_pfad(db: str) -> str:
    """Lock-Datei neben der ZIEL-DB (R16-04).

    Vorher hing der Lock fest an ``dirname(DEFAULT_DB)``: ein Import in eine fremde DB
    (Profil, tmp, Test) serialisierte damit gegen die PRODUKTIONS-DB, brach ohne
    Schreibrecht dort still mit rc=2 ab, und parallele Testlaeufe kollidierten mit dem
    Cron-Reindex ('no such table: entries'). Der Cron nutzt DEFAULT_DB und bekommt
    unveraendert denselben Pfad.
    """
    if not db or db == ":memory:":
        return ""
    # R25-4 (00848824): realpath statt abspath. Ueber einen Symlink zeigte ein zweiter
    # Pfad auf dieselbe Datei, bekam aber eine EIGENE Lock-Datei — zwei Importe liefen
    # gleichzeitig auf derselben DB (gemessen: /dev/shm/a/.reindex.lock vs
    # /dev/shm/b/.reindex.lock, realpath identisch).
    #
    # Die Lock-Datei bleibt nach dem Lauf als 0-Byte-Rest liegen. Sie beim Start zu
    # entfernen waere ein Race: ein zweiter Prozess oeffnet die alte Datei, wir loeschen
    # sie, er flockt auf einem verwaisten Inode — zwei Laeufe ohne gemeinsamen Ausschluss.
    ziel = os.path.realpath(os.path.expanduser(db))
    return os.path.join(os.path.dirname(ziel), ".reindex.lock")


# Kompatibilitaet: externe Aufrufer (Cron, aeltere Tests) lesen den Namen noch.
REINDEX_LOCK = _lock_pfad(DB_PFAD)
MEMORIES = [os.path.join(HERMES_HOME, "memories", "MEMORY.md"),
            os.path.join(HERMES_HOME, "memories", "USER.md")]
SKILLS_ROOT = os.path.join(HERMES_HOME, "skills")
MAX_CHUNK = 800


def _home_tag(home: str) -> str:
    """Praefix fuer Origins aus einem NICHT-Default-Home; ``""`` fuer das Default-Home.

    Das Default-Home bleibt untagged, damit die bestehenden relativen Origins
    (``skills/...``) ohne Migration weiter passen. Ein fremdes Home bekommt seinen
    Verzeichnisnamen davor (``benchmark/skills/...``), sonst kollidieren gleiche
    Relativpfade und ein Profil-Lauf ueberschreibt den Inhalt des Default-Homes (R7-8).
    """
    default = os.path.dirname(os.path.dirname(DEFAULT_DB))  # ~/.hermes
    if os.path.abspath(os.path.expanduser(home)) == os.path.abspath(os.path.expanduser(default)):
        return ""
    return os.path.basename(os.path.abspath(os.path.expanduser(home)).rstrip(os.sep)) or ""


def _scan_wurzeln() -> list[str]:
    """Alle Verzeichnisse, aus denen dieser Lauf Quellen liest.

    Nur unter diesen darf ``purge_missing_origins`` loeschen. Bewusst **nicht**
    ``HERMES_HOME``: darunter liegen auch ``profiles/<name>/...``, und ein Lauf mit dem
    Default-Home wertete deren Origins dann als verwaist (R6-2, gemessen: "1 verwaist
    entfernt" fuer einen Profil-Origin).
    """
    return [os.path.dirname(MEMORIES[0]), SKILLS_ROOT]


HOME_TAG = _home_tag(HERMES_HOME)


def split_blocks(text: str) -> list[str]:
    """MEMORY.md-Struktur: Bloecke getrennt durch eine Zeile mit nur '§'.

    Zeilenweise Trennung, nicht ``\\s*`` um das §: ``\\s`` schluckt auch
    Zeilenumbrueche, wodurch zwei aufeinanderfolgende Trenner samt Inhalt
    verschmolzen (Restblock begann mit '§').
    """
    parts = re.split(r"(?m)^[ \t]*§[ \t]*$", text)
    return [p.strip() for p in parts if p and p.strip() and p.strip() != "§"]


def _nur_ueberschriften(chunk: str) -> bool:
    """True, wenn der Chunk ausschliesslich aus Ueberschriften besteht.

    Frueher wurde pauschal alles unter 40 Zeichen verworfen. Das traf auch kurze, aber
    vollstaendige Fakten ("Port 3002", ein Ein-Satz-Absatz). Massgeblich ist nicht die
    Laenge, sondern ob ueberhaupt Inhalt da ist: ein Chunk aus lauter ``#``-Zeilen
    traegt keinen Fakt.
    """
    zeilen = [z.strip() for z in chunk.splitlines() if z.strip()]
    return bool(zeilen) and all(z.startswith("#") for z in zeilen)


def chunk_markdown(text: str, max_chars: int = MAX_CHUNK) -> list[str]:
    """Teilt Markdown an '## '-Ueberschriften und danach an Absaetzen.

    Chunks behalten die jeweilige Ueberschrift als Praefix (Kontext fuer BM25), damit
    ein Treffer ohne die Datei lesbar bleibt.
    """
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        # Auch der Kurz-Pfad muss filtern: eine Datei aus einer einzigen Ueberschrift
        # haette sonst einen Chunk ohne Inhalt erzeugt.
        return [] if _nur_ueberschriften(text) else [text]

    sections: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("## ") and current:
            sections.append("\n".join(current).strip())
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("\n".join(current).strip())

    chunks: list[str] = []
    for section in sections:
        if len(section) <= max_chars:
            chunks.append(section)
            continue
        headline = section.splitlines()[0] if section.startswith("#") else ""
        buf = ""
        for para in re.split(r"\n\s*\n", section):
            para = para.strip()
            if not para:  # pragma: no cover - section ist getrimmt, Split liefert keine leeren Teile
                continue
            candidate = f"{buf}\n\n{para}".strip()
            if len(candidate) > max_chars and buf:
                chunks.append(buf)
                buf = f"{headline}\n{para}".strip() if headline else para
            else:
                buf = candidate
        if buf:
            chunks.append(buf)
    return [teil for chunk in chunks
            for teil in _split_long(chunk, max_chars)
            if not _nur_ueberschriften(teil)]


def _split_long(text: str, max_chars: int) -> list[str]:
    """Zerlegt einen einzelnen ueberlangen Absatz an Zeilen, sonst an Leerzeichen.

    Ohne das blieb ein Absatz mit 10.000 Zeichen als EIN Chunk stehen, obwohl der
    Docstring ``max_chars`` verspricht: das Budget-Reasoning im Provider (Snippet) und
    die bm25-Termfrequenz gehen von ~800 Zeichen aus.
    """
    if len(text) <= max_chars:
        return [text]
    teile: list[str] = []
    rest = text
    while len(rest) > max_chars:
        fenster = rest[:max_chars]
        schnitt = fenster.rfind("\n")
        if schnitt <= 0:
            schnitt = fenster.rfind(" ")
        if schnitt <= 0:  # ein einziges Wort ohne Trenner: hart schneiden
            schnitt = max_chars
        teile.append(rest[:schnitt].strip())
        rest = rest[schnitt:].strip()
    if rest:
        teile.append(rest)
    return [teil for teil in teile if teil]


def _lies(path: str) -> str:
    """Liest eine Datei als Text und schliesst das Handle sicher.

    Frueher stand hier ``open(path).read()`` ohne ``with``: das Handle blieb bis zum
    GC offen. Bei einem Reindex-Lauf ueber ~1900 Dateien sammelt das Deskriptoren.

    Encoding-Kette statt ``errors="replace"``: eine latin-1- oder UTF-16-Datei wurde
    vorher stumm zu Ersatzzeichen bzw. NUL-Bytes, die Fakten waren danach nicht mehr
    auffindbar, und der Lauf meldete trotzdem OK (gemessen: "Kaese" 0 Treffer, kein
    stderr). Binärinhalt (NUL) wird uebersprungen statt indiziert.
    """
    with open(path, "rb") as handle:
        roh = handle.read()
    # BOM zuerst: UTF-16-Text besteht zur Haelfte aus NUL-Bytes und wuerde von der
    # Binaerpruefung darunter sonst verworfen.
    if roh.startswith((b"\xff\xfe", b"\xfe\xff")):
        return roh.decode("utf-16", "replace")
    # NUL-Pruefung VOR dem Dekodieren: 0x00 ist gueltiges UTF-8, ein Binaerblock kam
    # sonst als Text mit NULs durch und fiel erst im Index auf.
    if roh.count(b"\x00") > max(1, len(roh) // 100):
        print(f"  WARNUNG: {path}: Binaerinhalt (NUL) — nicht indiziert", file=sys.stderr)
        return ""
    try:
        # utf-8-sig entfernt ein BOM: sonst beginnt der erste Chunk mit U+FEFF und steht
        # in jedem Snippet unsichtbar vor dem Text.
        return roh.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    # R26-B9: cp1252 vor latin-1. latin-1 dekodiert jeden Byte (nie ein Fehler), ist fuer
    # deutsche Windows-Dateien aber falsch: 0x80/0x84/0x93 wurden zu Steuerzeichen statt
    # €/„/" (gemessen: "12€ „X\"" -> Codepoints 0x80/0x84/0x93 im Index).
    try:
        return roh.decode("cp1252")
    except UnicodeDecodeError:
        print(f"  WARNUNG: {path}: kein UTF-8/cp1252, als latin-1 gelesen", file=sys.stderr)
        return roh.decode("latin-1")


def _iter_md_unter(root: str, unlesbar: list[str] | None = None) -> Iterator[str]:
    """Alle ``*.md`` unter ``root`` — ohne Symlink-Zyklen.

    ``glob(recursive=True)`` folgt Symlinks. Ein Link zurueck auf den Skills-Root liess
    den Import dieselbe Datei unter immer laengeren Pfaden neu indizieren (gemessen:
    eine 30-Byte-Datei -> 43 Origins, Pfadtiefe 82).

    ``unlesbar`` sammelt Verzeichnisse, die nicht gelesen werden konnten. ``os.walk``
    ueberspringt sie sonst stumm, der Importer hielt ihre Dateien fuer geloescht und
    ``purge`` raeumte den Index-Anteil ab (R6-6, gemessen: chmod 000 -> "1 verwaist
    entfernt", keine Warnung in stderr).
    """
    besucht: set[str] = set()

    def _fehler(exc: OSError) -> None:
        pfad = getattr(exc, "filename", "") or root
        if unlesbar is not None:
            unlesbar.append(pfad)
        print(f"  WARNUNG: {pfad}: {exc}", file=sys.stderr)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=_fehler):
        echt = os.path.realpath(dirpath)
        if echt in besucht:
            dirnames[:] = []
            continue
        besucht.add(echt)
        # Versteckte Verzeichnisse ueberspringen: glob() tat das standardmaessig, und
        # unter .archive/ liegen 71 ausgemusterte Skills, die sonst wieder im Index
        # landen wuerden. Symlink-Verzeichnisse fallen raus, weil realpath schon oben
        # gegen Zyklen schuetzt und ein Link aus dem Baum heraus fremde Inhalte zieht.
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            # Symlink-DATEIEN ueberspringen: ein Link unter references/ auf eine Datei
            # ausserhalb des Baums wurde verfolgt und ihr Inhalt indiziert, mit dem
            # Link-Pfad als Origin (damit von purge geschuetzt). Verzeichnis-Symlinks
            # fallen schon oben raus (R6-10).
            if name.endswith(".md") and not name.startswith("."):
                voll = os.path.join(dirpath, name)
                if os.path.islink(voll):
                    # Nicht indizieren ist gewollt (R6-10), aber "Inhalt weg, Datei da"
                    # passierte spurlos: der alte Eintrag wird beim naechsten Lauf
                    # geraeumt, ohne dass jemand sieht warum. (Die Zeile kann doppelt
                    # erscheinen, weil skills/ und references/ in zwei Laeufen gescannt
                    # werden - sichtbar ist besser als still.)
                    print(f"  HINWEIS: {voll}: Symlink uebersprungen "
                          f"(nicht indiziert; ein alter Eintrag dazu wird geraeumt)",
                          file=sys.stderr)
                    continue
                yield voll


def iter_sources(verbose: bool = False, seen: set[str] | None = None,
                 gelesen: set[str] | None = None,
                 unlesbar: list[str] | None = None) -> Iterator[dict]:
    """Alle importierbaren Eintraege.

    ``gelesen`` sammelt nur die Origins, deren Datei erfolgreich gelesen wurde — auch
    wenn dabei null Chunks herauskamen. Nur diese duerfen geleert werden; eine
    unlesbare Datei steht in ``seen`` und behaelt ihren Index-Anteil.

    ``seen`` sammelt jeden gesehenen Origin, AUCH wenn die Datei unlesbar ist. import_all
    reicht das an purge_missing_origins() weiter: eine Datei, die existiert und nur
    gerade nicht lesbar ist, darf nicht wie eine geloeschte behandelt werden.
    """
    for path in MEMORIES:
        if not os.path.exists(path):
            continue
        if seen is not None:
            seen.add(path)
        scope = os.path.basename(path).replace(".md", "").lower()
        source = "memory" if scope == "memory" else "user"
        if verbose:
            print(f"  {path} -> {scope}")
        try:
            blocks = split_blocks(_lies(path))
        except OSError as exc:
            # Wie im Skill-Pfad: eine unlesbare Datei ueberspringen, nicht den ganzen
            # Reindex abbrechen. Der Origin steht schon in `seen` und bleibt im Index.
            print(f"  WARNUNG: {path}: {exc}", file=sys.stderr)
            continue
        if gelesen is not None:
            gelesen.add(path)
        for i, block in enumerate(blocks, 1):
            yield {"content": block, "source": source, "origin": path,
                   "scope": f"{scope}:{i}", "skill": ""}

    skill_files = sorted(p for p in _iter_md_unter(SKILLS_ROOT, unlesbar)
                         if os.path.basename(p) == "SKILL.md")
    # Das "**" zwischen references und *.md ist Pflicht: Referenzen liegen auch in
    # Unterordnern (real z.B. ivory-green/references/deployment-workflow/*.md) — 140
    # Dateien, die das flache Muster nie importiert hat. SKILL.md unter references/
    # steht schon in skill_files und wuerde sonst zweimal geliefert.
    ref_files = sorted(p for p in _iter_md_unter(SKILLS_ROOT, unlesbar)
                       if "references" in p.split(os.sep) and os.path.basename(p) != "SKILL.md")
    for path in skill_files + ref_files:
        # scope steht im FTS5-Index und wirkt als Ranking-Anker. Ihn auf den Skill-Namen
        # umzuschreiben senkt den Recall (gemessen 86,7 % -> 82,2 %, siehe MEASUREMENT.md;
        # in Runde 21 erneut: 91,1 % -> 88,9 %). Der echte Skill-Name steht darum in der
        # nicht indexierten Spalte `skill`, der Scope bleibt strukturell ("references"
        # bzw. Kategorie-Ordner).
        _, _, tail = path.partition(os.sep + "skills" + os.sep)
        # Tag nur fuer fremde Homes (siehe _home_tag): Default bleibt "skills/..."
        praefix = f"{HOME_TAG}/" if HOME_TAG else ""
        origin = f"{praefix}skills/{tail}" if tail else path
        # R21-35: scope kommt aus dem Origin (Referenzen -> "references"), damit
        # references/<unterordner>/x.md nicht den Unterordner als Scope traegt. Fuer
        # SKILL.md bleibt der Kategorie-Ordner (Ranking-Anker; Bench: neutral bis besser).
        scope = scope_from_origin(origin) or os.path.basename(os.path.dirname(path))
        skill = skill_from_origin(origin)
        source = "skill" if path.endswith("SKILL.md") else "reference"
        if verbose:
            print(f"  {origin} -> {skill or '-'} (scope {scope})")
        if seen is not None:
            seen.add(origin)
        try:
            text = _lies(path)
        except OSError as exc:
            print(f"  WARNUNG: {path}: {exc}", file=sys.stderr)
            continue
        if gelesen is not None:
            gelesen.add(origin)
        for chunk in chunk_markdown(text):
            yield {"content": chunk, "source": source, "origin": origin,
                   "scope": scope, "skill": skill}


def import_all(store: "Store | None", dry_run: bool = False, verbose: bool = False,
               reconcile: bool = True) -> dict:
    """Importiert den Bestand und haelt ihn deckungsgleich mit den Quelldateien.

    ``reconcile=True`` (Default): pro Quelldatei werden die alten Eintraege geloescht und
    die aktuellen eingefuegt, in einer Transaktion; Dateien, die es nicht mehr gibt, fallen
    raus. ``reconcile=False`` ist der alte, rein additive Pfad (nur fuer Vergleiche).
    """
    seen: set[str] = set()
    gelesen: set[str] = set()
    unlesbar: list[str] = []
    items = list(iter_sources(verbose=verbose, seen=seen, gelesen=gelesen, unlesbar=unlesbar))
    if dry_run:
        by_source: dict[str, int] = {}
        for item in items:
            by_source[item["source"]] = by_source.get(item["source"], 0) + 1
        would = len({i["content"].strip() for i in items})
        return {"dry_run": True, "candidates": len(items), "unique": would,
                "by_source": by_source, "origins": len({i["origin"] for i in items})}

    assert store is not None  # der Trockenlauf ist oben zurueckgekehrt

    by_origin: dict[str, list[dict]] = {}
    for item in items:
        by_origin.setdefault(item["origin"], []).append(item)

    if reconcile:
        # `gelesen` statt `seen`: nur Dateien, die wirklich gelesen wurden, duerfen
        # auf null Chunks schrumpfen. Eine unlesbare Datei bleibt in `seen` und behaelt
        # ihren Bestand (Test: test_unlesbare_datei_behaelt_ihren_anteil_weiter).
        result = store.replace_origins(by_origin, gelesen)
        # purge gegen alle GESEHENEN Origins, nicht nur gegen die mit Inhalt: eine
        # unlesbare Datei steht nicht in by_origin, existiert aber weiter. Mit
        # set(by_origin) wuerde purge sie als geloescht werten und ihren kompletten
        # Index-Anteil entfernen (bis zum naechsten erfolgreichen Lauf).
        #
        # Grenze sind die WURZELN dieses Laufs, nicht HERMES_HOME: Profile liegen
        # physisch unter ~/.hermes/profiles/<name>/ und wurden von einem Lauf mit dem
        # Default-Home als verwaist geloescht (R6-2).
        stale = store.purge_missing_origins(seen | set(by_origin),
                                            under=_scan_wurzeln(),
                                            unterbrochen=unlesbar,
                                            home_tag=HOME_TAG)
        # Welle B/T4 (0.1.69): Datei-Origin ist Master — identische memory-tool-Zeilen
        # (Spiegel aus on_memory_write) entfernen, sonst steht derselbe Fakt doppelt.
        tool_dupes = store.drop_tool_duplicates([p for p in gelesen if p in MEMORIES])
    else:  # pragma: no cover - nur fuer Altvergleiche
        result = {"added": store.add_many(items), "removed": 0,
                  "superseded": 0, "reactivated": 0}
        stale = 0
        tool_dupes = 0

    store.set_meta("last_index_run", time.strftime("%Y-%m-%dT%H:%M:%S"))
    store.set_meta("last_index_added", str(result["added"]))
    # "removed" heisst seit 0.1.21: aus dem Index verschwunden — geschlossene Fassungen
    # (superseded) und verwaiste Origins (stale) gehoeren dazu. Sonst meldet der Lauf
    # 0 Entfernungen, obwohl 363 Chunks nicht mehr durchsuchbar sind.
    verschwunden = result["removed"] + result["superseded"] + stale
    store.set_meta("last_index_removed", str(verschwunden))
    geaendert = result["added"] + result["reactivated"] + verschwunden
    if geaendert:
        # optimize/VACUUM kosten bei 21.000 Eintraegen ~10 s. Ohne Aenderung gibt es
        # nichts zu verdichten, dann bleibt der Lauf bei unter zwei Sekunden.
        store.optimize()
    return {"dry_run": False, "candidates": len(items), "origins": len(by_origin),
            "added": result["added"], "removed": result["removed"], "stale": stale,
            "superseded": result["superseded"], "reactivated": result["reactivated"],
            "tool_dupes_removed": tool_dupes,
            "optimized": bool(geaendert), "stats": store.stats()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB_PFAD)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    if args.dry_run:
        # Ohne Store: dessen Konstruktion legt Datei, Schema, Trigger und .fts-check an
        # (gemessen: 69.632 Bytes, 9 Tabellen fuer einen "nur mal schauen"-Lauf).
        # import_all liefert im Trockenlauf vor jedem Store-Zugriff zurueck.
        result = import_all(None, dry_run=True, verbose=args.verbose)
        print(f"DRY-RUN: {result['candidates']} Kandidaten, {result['unique']} eindeutig")
        for k, v in sorted(result["by_source"].items()):
            print(f"  {k:12s} {v}")
        return 0

    # Derselbe Lock wie der Cron-Reindex (~/.hermes/scripts/fts5_reindex.py). Ohne ihn
    # koennen zwei Importer gleichzeitig laufen: replace_origins liest den Bestand in
    # einer DEFERRED-Transaktion, beide sehen denselben Stand und schreiben danach —
    # Ergebnis sind ZWEI gueltige Fassungen derselben Datei (gemessen 01.12.2026:
    # search('FASSUNG B') lieferte 2 Treffer).
    lock_fh = None
    lock_pfad = _lock_pfad(args.db)
    if lock_pfad:
        # R21-17: Store(args.db) legt die Elternverzeichnisse erst weiter unten an; die
        # Lock-Datei liegt daneben und scheiterte in einem neuen Zielverzeichnis mit
        # "[Errno 2] No such file or directory" — gemeldet als Rechteproblem.
        os.makedirs(os.path.dirname(os.path.abspath(lock_pfad)), exist_ok=True)
        try:
            lock_fh = open(lock_pfad, "w")
        except OSError as exc:
            # R14-P3: Vorher galt JEDER OSError als "anderer Import laeuft" — auch ein
            # fehlendes Schreibrecht auf ~/.hermes. Der Lauf endete still mit 2.
            print(f"FEHLER: Lock-Datei nicht schreibbar ({lock_pfad}): {exc}")
            return 1
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"SKIP: anderer Import/Reindex laeuft bereits ({lock_pfad})")
            lock_fh.close()
            return 2
        except OSError as exc:
            print(f"FEHLER: flock auf {lock_pfad}: {exc}")
            lock_fh.close()
            return 1

    store = None
    try:
        store = Store(args.db)
        result = import_all(store, verbose=args.verbose)
        stats = result["stats"]
        print(f"importiert: {result['added']} neu, {result['removed']} geloescht, "
              f"{result['superseded']} geschlossen, {result['reactivated']} reaktiviert, "
              f"{result['stale']} verwaist entfernt "
              f"({result['candidates']} Kandidaten aus {result['origins']} Quellen)")
        print(f"Bestand: {stats['entries']} Eintraege, {stats['db_bytes'] / 1024:.0f} KB, "
              f"Stand {stats['last_indexed']}")
        for k, v in sorted(stats["by_source"].items(), key=lambda kv: -kv[1]):
            print(f"  {k:12s} {v}")
        # R14-Hygiene: Sitzungs-Fakten laufen nach 90 Tagen ab (Entscheidung 02.12.);
        # importierte Dokumente sind davon nie betroffen. Ohne Ausgabe, solange nichts
        # faellig ist — der Stundenlauf soll nicht rauschen.
        hyg = store.prune_session_fakten(90)
        # R16-06: tote Verweise (R15-05) fehlten in der Bedingung — ein Lauf, der NUR
        # sie reparierte, meldete nichts.
        if hyg["session_fakten"] or hyg["meta_probe"] or hyg.get("tote_verweise"):
            print(f"Hygiene: {hyg['session_fakten']} alte Sitzungs-Fakten entfernt, "
                  f"{hyg.get('tote_verweise', 0)} tote Verweise repariert")
    finally:
        # Ohne finally blieb bei einem Fehler (disk full, database is locked) die
        # WAL-Verbindung offen. R16-04: Store erst IM try, damit auch ein Fehler im
        # Konstruktor den Lock freigibt.
        if store is not None:
            store.close()
        if lock_fh is not None:
            try:
                fcntl.flock(lock_fh, fcntl.LOCK_UN)
            finally:
                lock_fh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
