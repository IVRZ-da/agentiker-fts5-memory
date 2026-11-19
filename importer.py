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
import glob
import os
import re
import sys
import time
from typing import Iterator

try:  # als Paket
    from .store import DEFAULT_DB, Store, skill_from_origin
except ImportError:  # standalone
    from store import DEFAULT_DB, Store, skill_from_origin  # type: ignore

HERMES_HOME = os.path.expanduser(os.environ.get("HERMES_HOME", "~/.hermes"))
MEMORIES = [os.path.join(HERMES_HOME, "memories", "MEMORY.md"),
            os.path.join(HERMES_HOME, "memories", "USER.md")]
SKILLS_ROOT = os.path.join(HERMES_HOME, "skills")
MAX_CHUNK = 800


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
    return [c for c in chunks if not _nur_ueberschriften(c)]


def _lies(path: str) -> str:
    """Liest eine Datei als UTF-8 und schliesst das Handle sicher.

    Frueher stand hier ``open(path).read()`` ohne ``with``: das Handle blieb bis zum
    GC offen. Bei einem Reindex-Lauf ueber ~1900 Dateien sammelt das Deskriptoren.
    """
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def iter_sources(verbose: bool = False) -> Iterator[dict]:
    for path in MEMORIES:
        if not os.path.exists(path):
            continue
        scope = os.path.basename(path).replace(".md", "").lower()
        source = "memory" if scope == "memory" else "user"
        if verbose:
            print(f"  {path} -> {scope}")
        for i, block in enumerate(split_blocks(_lies(path)), 1):
            yield {"content": block, "source": source, "origin": path,
                   "scope": f"{scope}:{i}", "skill": ""}

    skill_files = sorted(glob.glob(os.path.join(SKILLS_ROOT, "**", "SKILL.md"), recursive=True))
    ref_files = sorted(glob.glob(os.path.join(SKILLS_ROOT, "**", "references", "*.md"),
                                 recursive=True))
    for path in skill_files + ref_files:
        # scope bleibt der Ordnername (bei references also "references"): er steht im
        # FTS5-Index und wirkt als Ranking-Anker. Ihn auf den Skill-Namen umzuschreiben
        # senkt den Recall (gemessen 86,7 % -> 82,2 %, siehe MEASUREMENT.md). Der echte
        # Skill-Name steht darum in der nicht indexierten Spalte `skill`.
        scope = os.path.basename(os.path.dirname(path))
        _, _, tail = path.partition(os.sep + "skills" + os.sep)
        origin = f"skills/{tail}" if tail else path
        skill = skill_from_origin(origin)
        source = "skill" if path.endswith("SKILL.md") else "reference"
        if verbose:
            print(f"  {origin} -> {skill or '-'} (scope {scope})")
        try:
            text = _lies(path)
        except Exception as exc:  # pragma: no cover
            print(f"  WARNUNG: {path}: {exc}", file=sys.stderr)
            continue
        for chunk in chunk_markdown(text):
            yield {"content": chunk, "source": source, "origin": origin,
                   "scope": scope, "skill": skill}


def import_all(store: Store, dry_run: bool = False, verbose: bool = False,
               reconcile: bool = True) -> dict:
    """Importiert den Bestand und haelt ihn deckungsgleich mit den Quelldateien.

    ``reconcile=True`` (Default): pro Quelldatei werden die alten Eintraege geloescht und
    die aktuellen eingefuegt, in einer Transaktion; Dateien, die es nicht mehr gibt, fallen
    raus. ``reconcile=False`` ist der alte, rein additive Pfad (nur fuer Vergleiche).
    """
    items = list(iter_sources(verbose=verbose))
    if dry_run:
        by_source: dict[str, int] = {}
        for item in items:
            by_source[item["source"]] = by_source.get(item["source"], 0) + 1
        would = len({i["content"].strip() for i in items})
        return {"dry_run": True, "candidates": len(items), "unique": would,
                "by_source": by_source, "origins": len({i["origin"] for i in items})}

    by_origin: dict[str, list[dict]] = {}
    for item in items:
        by_origin.setdefault(item["origin"], []).append(item)

    if reconcile:
        result = store.replace_origins(by_origin)
        stale = store.purge_missing_origins(set(by_origin))
    else:  # pragma: no cover - nur fuer Altvergleiche
        result = {"added": store.add_many(items), "removed": 0}
        stale = 0

    store.set_meta("last_index_run", time.strftime("%Y-%m-%dT%H:%M:%S"))
    store.set_meta("last_index_added", str(result["added"]))
    store.set_meta("last_index_removed", str(result["removed"] + stale))
    geaendert = result["added"] + result["removed"] + stale
    if geaendert:
        # optimize/VACUUM kosten bei 21.000 Eintraegen ~10 s. Ohne Aenderung gibt es
        # nichts zu verdichten, dann bleibt der Lauf bei unter zwei Sekunden.
        store.optimize()
    return {"dry_run": False, "candidates": len(items), "origins": len(by_origin),
            "added": result["added"], "removed": result["removed"], "stale": stale,
            "optimized": bool(geaendert), "stats": store.stats()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    store = Store(args.db)
    result = import_all(store, dry_run=args.dry_run, verbose=args.verbose)
    if args.dry_run:
        print(f"DRY-RUN: {result['candidates']} Kandidaten, {result['unique']} eindeutig")
        for k, v in sorted(result["by_source"].items()):
            print(f"  {k:12s} {v}")
    else:
        stats = result["stats"]
        print(f"importiert: {result['added']} neu, {result['removed']} ersetzt, "
              f"{result['stale']} verwaist entfernt "
              f"({result['candidates']} Kandidaten aus {result['origins']} Quellen)")
        print(f"Bestand: {stats['entries']} Eintraege, {stats['db_bytes'] / 1024:.0f} KB, "
              f"Stand {stats['last_indexed']}")
        for k, v in sorted(stats["by_source"].items(), key=lambda kv: -kv[1]):
            print(f"  {k:12s} {v}")
    store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
