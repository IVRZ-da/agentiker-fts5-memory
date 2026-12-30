"""agentiker-fts5-memory — Hermes memory provider auf SQLite-FTS5-Basis.

Zero-Token-Prinzip: beim Schreiben und beim Lesen wird kein LLM aufgerufen.
BM25 liefert die Rangfolge, das Budget ist hart gedeckelt.

Aktivierung: `memory.provider: fts5_memory` in ~/.hermes/config.yaml.
Ersetzt den externen Provider (z.B. honcho); die built-in MEMORY.md bleibt unberuehrt.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from typing import Any, Optional
from urllib.request import pathname2url

try:  # als Paket geladen (Hermes)
    from .store import DEFAULT_DB, Store, build_match_query, query_terms
except ImportError:  # pragma: no cover - standalone-Fallback (Tests, direkter Import)
    from store import (  # type: ignore
        DEFAULT_DB,
        Store,
        build_match_query,
        query_terms,
    )

logger = logging.getLogger(__name__)

PLUGIN_VERSION = "0.1.71"
INDICATOR = "FTS5"

# R22-B2: Zustand des Config-Lesers (None = zuletzt erfolgreich gelesen). Ein Lesefehler
# fiel frueher STILL auf DEFAULTS zurueck; hier bleibt er sichtbar (Log + Status).
_CONFIG_FEHLER: Optional[str] = None
_CONFIG_WARNUNG: Optional[str] = None

# Origin fuer Fakten, die das built-in memory-Tool schreibt. Steht in
# Store.PROTECTED_ORIGINS, damit der Reindex sie nicht als verwaiste Quelle loescht.
TOOL_ORIGIN = "memory-tool"

DEFAULTS = {
    "enabled": True,
    # R15-01: Nur lesende Instanz (mode=ro, keine Schema-Init, keine Migration, kein
    # WAL-Besitz-Check). Muss hier stehen, sonst verwirft _load_settings den Key
    # ("if key not in cfg: continue") und readOnly ist ueber config.yaml wirkungslos.
    # Werkzeuge, die schreiben (add/forget), antworten dann mit "attempt to write a
    # readonly database".
    "readOnly": False,
    # Gemessen am 01.12.2026 (tools/gate_messung.py, 40 positive Gold-Fragen):
    # 400 Tokens / 400 Zeichen Snippet = 85,0 % Recall bei 342 Tokens/Turn.
    # 350 / 250 = 85,0 % bei 259 Tokens/Turn — gleicher Recall, 24 % weniger Kontext.
    # Unter 350 faellt der Recall (300 = 82,5 %), ueber 250 bringt das Snippet nichts.
    # 0.1.67 (Welle A, 24.12.2026, DB-Kopie 34.311 Eintraege): maxHits 4 -> 5 bei
    # snippetChars 250 und unveraendert 350 Tokens: 88er-Set 89,8 % -> 92,0 % (+2:
    # C01, F16; paired CI95 [+0,+5]), 45er-Set 95,6 % -> 97,8 % (+1: C01). 6x250
    # liefert dieselbe Quote mit mehr Zeichen (1.260 vs 1.208 avg) -> 5.
    "prefetchTokens": 350,
    "maxHits": 5,
    "minScore": 0.0,
    "dbPath": DEFAULT_DB,
    "snippetChars": 250,
    "toolMaxChars": 6000,  # Gesamtbudget einer fts5_memory_search-Antwort
    "includeSources": "",  # kommasepariert, leer = alle
    # 0.1.71 (Plugin-Ökonomie): Log-Origins belegten im Replay von 40 echten
    # Prefetch-Queries 53 von 198 Treffern (27 %: 33 session:, 20 delegation:*/plan_follow/*)
    # — Slots im 5-Treffer/350-Token-Budget ohne Fakten (Session-Bezeichner-Listen,
    # Delegations-Prompts, Plan-States). Praefixe (origin.startswith, case-insensitiv),
    # Komma-Liste; leer = aus. Die Tool-Suche (fts5_memory_search) filtert NICHT.
    "prefetchExcludeOrigins": "session:,delegation:,plan_follow/",
    "answerTypeBoost": True,  # Frage nach Port/Unit -> Treffer mit Zahl/.service bevorzugen
    # R21-27: Beide wurden von prefetch() gelesen, standen aber nicht in DEFAULTS —
    # _load_settings verwarf sie als "unbekannt", das Schema kannte sie nicht. Ein
    # Schalter, den man setzen kann und der nie wirkt, ist schlimmer als keiner.
    #   snippetAnchor: "coverage" (Termzahl, alt) | "seltenheit" (Seltenheitsgewicht)
    #   answerTypeAnchor: Fenster an den Antworttyp (Port/Unit/Pfad) haengen
    "snippetAnchor": "coverage",
    "answerTypeAnchor": True,
    # System-Bloecke (Cron-Auftrag, Background-Prozess, Skill-Aufruf) vor der Suche aus der
    # Anfrage entfernen. Gemessen: eine Praeambel senkt den Recall von 86,7 % auf 15,6 %,
    # die Bereinigung stellt 86,7 % wieder her (ANALYSE-2026-11-30.md, Abschnitt 10/11).
    "queryNormalize": True,
    # Eigene Store-Datei pro Profil. Default AUS: importer.py und fts5_reindex.py kennen
    # nur den Default-Pfad, eine isolierte DB bliebe leer bzw. wuerde nie nachgezogen.
    "profileIsolation": False,
    # Miss-Log: eine Zeile pro Suche (prefetch/tool). Grundlage fuer Gold-Fragen aus
    # echtem Bedarf. Abschaltbar, weil es einen INSERT pro Turn kostet.
    "queryLog": True,
}

# Antworttyp-Erkennung: nur zwei enge Muster. Ein breites "Datei"-Muster kostet Recall
# (gemessen: 2 Fragen verloren), Port und Unit kosten nichts.
_PORT_Q = re.compile(r"\bport(s|nummer)?\b|\bauf welchem port\b", re.I)
_UNIT_Q = re.compile(r"systemd[- ]unit|\bunit\b|\.service\b", re.I)
# Fragen nach dem ORT eines Dings: "Wo liegt der Key?" "In welcher Datei steht ...?"
# Gemessen 01.12.2026: genau diese Fragen scheiterten, weil die Antwort ein Pfad ist
# (".hermes/.env") und die Frage kein Pfad-Term enthaelt — das Fenster sah woanders hin.
# Zwei Muster, weil die Reihenfolge zaehlt: Ein explizites Pfad-NOMEN ("Pfad",
# "Verzeichnis", "in welcher Datei") schlaegt alles; das blosse Ortsverb ("wo liegt")
# steht HINTER dem Port, sonst wird aus "Wo liegt der Port von Firecrawl?" eine
# Pfad-Frage und der Anker sucht Dateinamen statt Portnummern (gemessen: 8/10 statt
# 10/10 Port-Fragen).
_PATH_NOUN = re.compile(
    r"welcher\s+pfad|welches\s+verzeichnis|in\s+welcher\s+(datei|dateien)"
    r"|\bpfad\b|\bverzeichnis\b", re.I)
_ORT_VERB = re.compile(
    r"\bwo\s+(liegt|liegen|steht|stehen|ist|sind|finde|finden)\b", re.I)
_NUMBER = re.compile(r"\b\d{2,5}\b")
_UNIT_NAME = re.compile(r"\b[a-z0-9][a-z0-9._-]*\.service\b", re.I)
# Pfad oder Dateiname — bewusst ohne Pflicht-Praefix, damit auch "`.env`" trifft.
_PATH_NAME = re.compile(
    r"(?:~|\.{0,2})/[\w.@+-]+(?:/[\w.@+-]+)+"
    r"|\b[\w-]*\.(?:env|json|ya?ml|toml|md|db|log|conf|service|sh|py|ts|tsx)\b", re.I)


def answer_type(query: str) -> str:
    """'port' | 'unit' | 'pfad' | '' — was fuer eine Antwort verlangt die Frage?

    Reihenfolge ist bindend: ``unit`` vor ``pfad`` vor ``port``. Eine Frage nach der
    systemd-Unit ist eine Unit-Frage, auch wenn sie mit "Wo liegt" beginnt.
    """
    q = query or ""
    if _UNIT_Q.search(q):
        return "unit"
    if _PATH_NOUN.search(q):
        return "pfad"
    if _PORT_Q.search(q):
        return "port"
    if _ORT_VERB.search(q):
        return "pfad"
    return ""


def _antwort_muster(kind: str):
    """Regex, auf den das Snippet-Fenster bei diesem Antworttyp zentriert."""
    return {"unit": _UNIT_NAME, "pfad": _PATH_NAME, "port": _NUMBER}.get(kind)


def prefer_answer_type(kind: str, hits: list[dict[str, Any]],
                       query: str = "") -> list[dict[str, Any]]:
    """Treffer mit passender Antwortform nach vorn, Rest hinten anhaengen.

    Die Reihenfolge innerhalb der beiden Gruppen bleibt die bm25-Reihenfolge — ausser bei
    ``unit``: dort stehen Treffer vorn, deren Unit-Name einen Suchbegriff traegt
    (0.1.65/T4, Audit 2026-12-23: Frage "Dovecot/IMAP" lieferte email-processor.service
    vor dovecot.service). Wuerde der Filter alles wegnehmen (kein Treffer enthaelt die
    Antwortform), bleibt die Liste unveraendert — der Filter darf nie einen Treffer
    kosten, nur umsortieren.
    """
    if not hits or kind not in ("port", "unit", "pfad"):
        return hits
    passt, rest = [], []
    for h in hits:
        text = h.get("content") or ""
        if kind == "port":
            ok = bool(_NUMBER.search(text))
        elif kind == "unit":
            ok = bool(_UNIT_NAME.search(text))
        else:
            ok = bool(_PATH_NAME.search(text))
        (passt if ok else rest).append(h)
    if kind == "unit" and passt and query:
        terms = [t for t in _WORT_RE.findall(query.lower()) if len(t) >= 4]
        if terms:
            mit, ohne = [], []
            for h in passt:
                text = (h.get("content") or "").lower()
                units = [m.group(0).lower() for m in _UNIT_NAME.finditer(text)]
                (mit if any(t in u for u in units for t in terms) else ohne).append(h)
            if mit:
                passt = mit + ohne
    return passt + rest if passt else hits


# ---------------------------------------------------------------- Query-Normalisierung
# Der Core und die Plugins stellen der echten Frage System-Bloecke voran (Cron-Auftrag,
# Background-Prozess, Skill-Aufruf, Plan-Box). Diese Bloecke gehen sonst als Query in den
# FTS-MATCH: gemessen 30 statt 3 Terme, und ab sechs Termen baut store.search() den
# AND-Pool gar nicht mehr (AND_MAX_TERMS=5) — der Recall faellt von 86,7 % auf 15,6 %.
#
# Der Katalog stammt aus dem Core, nicht aus Vermutungen: title_generator._MACHINE_PREFIXES,
# conversation_compression_scaffolding, conversation_compression/prompt_builder,
# skill_commands, context_compressor._SYNTHETIC_USER_ROW_PREFIXES — plus die Bloecke
# unserer eigenen Plugins. Ein neuer System-Block entsteht im Core; hier kommt dann ein
# Praefix dazu, kein Algorithmus.
SYSTEM_BLOCK_PREFIXES = (
    # title_generator._MACHINE_PREFIXES / Kompression
    "[CONTEXT COMPACTION", "[Runtime note:", "[System note:", "[SYSTEM]",
    "[System: Your previous tool call", "[Your active task list",
    # Background-Prozess, Delegation, Cron-Antwort
    "[IMPORTANT: Background process ", "[ASYNC DELEGATION", "Cronjob Response:",
    # Steer-Nachricht des Nutzers
    "[OUT-OF-BAND",
    # Skill-Aufruf: stellt den KOMPLETTEN Skill-Text vor die Frage
    "[IMPORTANT: The user has invoked the ",
    # Kompressions- und Planungsstand
    "[PRIOR CONTEXT", "[Planning state preserved",
    # eigene Plugins
    "[PLAN]", "[SCOUT]", "[BUG-HUNT", "<memory-context",
    # Grundsicherung der Friday-Notifications (gateway/run_notifications.py:91,
    # INTERNAL_NOTIFICATION_FOOTER — Rest eines bereits gestrippten Blocks)
    "[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a human user.",
    # Cron-/Automation-Kontextzeile (pre-run script)
    "[CURRENT RUN TIME:",
)
# Bloecke ohne Marker-Praefix, aber mit Tool-/Prozess-Ausgabe im Kopf.
SYSTEM_HEAD_HINTS = ("delivery:", "command:", "output:", "exit code",
                     "review the output above",
                     # Pre-run-script-Block: "## Script Output\nThe following data was collected
                     # by a pre-run script." (Cron-/Automation-Turn, Core 2026-12)
                     "collected by a pre-run script",
                     # Pre-Commit-Report-Boxen des lokalen Hooks (Rest nach gestripptem BG-Block)
                     "warnings (non-blocking)", "-- docs: https://docs.pytest.org",
                     # Runde 29 (0.1.65): Pre-Commit-/pytest-Reste, gemessen 2026-12-23
                     "blocking checks", "files skipped due to complete coverage",
                     "testsuiten erfolgreich")
# Rahmen-Bloecke: Sie oeffnen einen mehrblockigen Systemtext, der aus vielen Absaetzen
# besteht (eine SKILL.md hat 30-60 Leerzeilen-Absaetze). Ohne Rahmen-Logik wuerde nur die
# Marker-Zeile verschwinden und der komplette Skill-Text als Query bleiben — genau der
# Fall, der laut Messung 70 pp kostet. Das Ende ist im Core definiert
# (skill_commands._SINGLE_SKILL_MARKER).
FRAME_OPEN_PREFIXES = ("[IMPORTANT: The user has invoked the ",)
FRAME_END_HINTS = ("skill content is loaded below.]",)
FRAME_MAX_BLOCKS = 200  # Schutz: kein Abschluss gefunden -> nur den Marker-Block verwerfen
# Batch-Turns ohne Nutzeranteil: Der erste Block ist der Kopf, ALLES danach gehoert zum
# selben synthetischen Turn-Text (kein Abschluss-Marker im Core):
# - FOLD-Header: gateway/session_automation.py:150 _FOLD_HEADER / _fold_completion
#   (mehrere background process results als EIN Batch, 2026-12)
# - Delegations-Report: tools/process_registry_notifications.py:165 ("Dispatched: <ts> (… ago)")
# Ein Text, der mit so einem Block beginnt, hat keine Nutzerfrage — der Rest faellt weg.
TURN_BATCH_START_RE = re.compile(
    r"(?:\[IMPORTANT: \d+ background process results arrived while this session was busy\."
    r"|Dispatched: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \()")
SYSTEM_HEAD_CHARS = 120
MIN_QUERY_CHARS = 3
_BLOCK_SPLIT = re.compile(r"\n\s*\n")


_OK_SUMMARY_RE = re.compile(r"^\d+ ok$")


def _ist_system_block(block: str) -> bool:
    """True, wenn der Block ein System-/Prozess-Block ist (Marker oder Kopf-Indikator)."""
    b = block.lstrip()
    if b.startswith(SYSTEM_BLOCK_PREFIXES):
        return True
    # Runde 29 (0.1.65): "5 ok" aus Pre-Commit-/Suite-Zusammenfassungen (Audit 2026-12-23)
    if _OK_SUMMARY_RE.match(b.strip()):
        return True
    head = b[:SYSTEM_HEAD_CHARS].lower()
    return any(hint in head for hint in SYSTEM_HEAD_HINTS)


def _frame_ende(blocks: list[str], start: int) -> Optional[int]:
    """Index des Blocks, der einen geoeffneten Rahmen schliesst (None = nicht gefunden)."""
    ende = min(len(blocks), start + FRAME_MAX_BLOCKS)
    for i in range(start, ende):
        if any(hint in blocks[i] for hint in FRAME_END_HINTS):
            return i
    return None


def _ohne_system_bloecke(blocks: list[str]) -> list[str]:
    """Blockliste ohne System-Bloecke; geoeffnete Rahmen werden bis zum Abschluss uebersprungen."""
    kept: list[str] = []
    i = 0
    while i < len(blocks):
        block = blocks[i]
        if TURN_BATCH_START_RE.match(block.lstrip()):
            # Batch-Kopf: alles ab hier ist derselbe synthetische Notification-Turn.
            break
        if not _ist_system_block(block):
            kept.append(block)
            i += 1
            continue
        if block.lstrip().startswith(FRAME_OPEN_PREFIXES):
            ende = _frame_ende(blocks, i)
            i = ende + 1 if ende is not None else i + 1
            continue
        i += 1
        # Angehaengter Code-Fence gehoert zum Systemblock (z. B. "## Script Output" +
        # ```json … ```): ohne ihn bleibt der Datenblock als Suchquery uebrig.
        if i < len(blocks) and blocks[i].lstrip().startswith("```"):
            i += 1
    return kept


def normalize_query(query: str) -> str:
    """System-Bloecke aus der Suchanfrage entfernen, wo immer sie stehen.

    Genau eine Transformation: blockweise pruefen, System-Bloecke verwerfen (bei einem
    geoeffneten Rahmen inklusive Inhalt bis zum definierten Abschluss), Rest unveraendert
    zurueckgeben. Bewusst **nicht** enthalten (alle drei gemessen und verworfen, siehe
    ANALYSE-2026-11-30.md):

    - Laengen-Kappung: kostet bei legitimen Fragen mit 6-8 Termen 2-4 pp und rettet
      keinen Fall, den der Block-Strip nicht schon rettet.
    - Term-Auswahl (erste/letzte N): je nach Lage der Praeambel 0 % Recall.
    - "kuerzester Block"-Fallback: waehlt bei kurzer Praeambel + langer Frage die
      Praeambel (0,0 %) und verliert bei zwei echten Fragen eine davon (-8,4 pp).

    Die Position der Bloecke ist unerheblich: vorn, mittendrin und hinten kostet eine
    Praeambel identisch. Ein leerer Rest heisst: keine Suche, 0 Tokens.
    """
    text = (query or "").strip()
    if not text:
        return ""
    blocks = [b for b in _BLOCK_SPLIT.split(text) if b.strip()]
    rest = "\n\n".join(_ohne_system_bloecke(blocks)).strip()
    if len(rest) < MIN_QUERY_CHARS:
        return ""
    return rest


# Reine Fortsetzungssignale ("leg los", "weiter", "ja bitte"): 131 von 610 Prefetch-Queries
# im 14-Tage-query_log (22.12.2026). Sie tragen keinen Suchinhalt, treffen aber fachfremde
# Snippets (Probe "leg los" -> Medusa-Legal-API, best_score -10.5). Gated wird nur der
# prefetch-Pfad — eine explizite Tool-Suche nach "weiter" bleibt erlaubt.
FOLLOWUP_WORDS = frozenset((
    "ja", "gerne", "bitte", "danke", "ok", "okay", "passt", "gut", "genau", "weiter",
    "los", "leg", "mach", "das", "so", "mal", "schön", "super", "perfekt", "klar",
    "verstanden", "alles", "und", "dann",
    # Runde 29 (0.1.65): "go welle 2", "mach welle 3" (die Zahl zieht _WORT_RE nicht mit)
    "go", "welle",
    # Welle B (0.1.68, 2026-12-26): Bestaetigungs-/Kommandowörter aus dem 30-Tage-Replay
    # (1177 prefetch-Zeilen): marginal 28 Zeilen / 26 distinct mehr, alle best_score
    # negativ (-5.9 bis -12.9); z. B. "hab ich gemacht", "ja mach den plan", "beides",
    # "setze um", "runde 12 bitte". "wie" bleibt absichtlich aussen -> "wie gehts
    # weiter?" ist weiter Inhaltsfrage (Negativ-Test).
    "hab", "ich", "habe", "gemacht", "erledigt", "fertig", "gestartet", "neustart",
    "neugestartet", "starte", "starten", "startest", "setze", "setzen", "umsetzen", "um",
    "noch", "nach", "zieh", "nachziehen", "beides", "sofort", "jetzt", "erstmal",
    "einmal", "schau", "prüfe", "nimm", "mit", "auch", "dir", "es", "an", "aus", "den",
    "einen", "eine", "plan", "erstellen", "erstelle", "bauen", "daraus", "option",
    "variante", "runde", "phase", "neue", "version", "machn", "dran", "sind", "erst",
    "siehts", "gehts",
))
_WORT_RE = re.compile(r"[a-zäöüß]+")


def is_followup_only(query: str) -> bool:
    """True, wenn die (bereinigte) Anfrage nur aus Fortsetzungs-Floskeln besteht (<= 4 Woerter)."""
    tokens = _WORT_RE.findall((query or "").lower())
    return 0 < len(tokens) <= 4 and all(t in FOLLOWUP_WORDS for t in tokens)



def _profile_db_path(hermes_home: str) -> str:
    """Store-Datei fuer ein Hermes-Profil: <hermes_home>/fts5_memory/memory.db.

    Das Default-Profil (``~/.hermes``) behaelt den historischen Pfad. Ohne diese Bindung
    teilen sich alle Profile (``profiles/<name>``) denselben Index und sehen die Skills
    des jeweils anderen.
    """
    base = str(hermes_home or "").strip()
    if not base:
        return ""
    base = os.path.abspath(os.path.expanduser(base))
    if not base:
        return ""
    default_home = os.path.dirname(os.path.dirname(os.path.abspath(os.path.expanduser(DEFAULT_DB))))
    if base == default_home:
        return DEFAULT_DB
    return os.path.join(base, "fts5_memory", "memory.db")


DELEGATION_ORIGIN = "delegation"
SESSION_ORIGIN = "session"
MAX_DELEGATION_CHARS = 4000   # mehr landet nicht im Index, sonst kippt ein Turn den Store
MAX_IDENTIFIERS = 12
# Obergrenze fuer limit im Tool-Pfad: ohne sie liefert limit=100000 den ganzen Index.
TOOL_LIMIT_MAX = 50

# Reihenfolge = Wertigkeit. Der Port steht vorn, weil MAX_IDENTIFIERS sonst von
# zwoelf Pfaden aufgebraucht wird und genau der Fakt fehlt, fuer den das Plugin gebaut
# ist (gemessen: 12 Pfade + 4 Units + "Port: 5432" -> 5432 nicht enthalten).
_IDENTIFIER_PATTERNS = (
    re.compile(r"Port\s*[:=]?\s*(\d{2,5})\b", re.I),
    re.compile(r"\b[a-z0-9][a-z0-9._-]*\.service\b", re.I),
    # Obergrenze 120 Zeichen: Startzeichen (~ und /) liegen selbst in der Zeichenklasse,
    # der Regex probiert also an jedem Slash erneut einen Lauf ueber den Rest der Zeile.
    # Unbegrenzt war das quadratisch — eine 80.000 Zeichen lange URL brauchte 9 Sekunden
    # in on_pre_compress, das im Turn-Pfad laeuft. Pfade und URLs sind nie laenger.
    re.compile(r"(?:~|/)[\w./@-]{6,120}\.(?:md|py|sh|json|toml|conf|yaml|env|htpasswd)"),
)


def _extract_identifiers(text: str, limit: int = MAX_IDENTIFIERS) -> list[str]:
    """Bezeichner aus Freitext: Ports, Units, Dateipfade — die Sorte Fakt, die man nachschlaegt.

    Bricht beim Erreichen von ``limit`` ab, statt erst alle Muster zu sammeln und dann zu
    schneiden: sonst verbrauchen die zahlreichsten Treffer (Pfade) das Budget.
    """
    gefunden: list[str] = []
    for muster in _IDENTIFIER_PATTERNS:
        if len(gefunden) >= limit:
            break
        for m in muster.finditer(text or ""):
            wert = m.group(1) if m.re.groups else m.group(0)
            if wert and wert not in gefunden:
                gefunden.append(wert)
                if len(gefunden) >= limit:
                    break
    return gefunden[:limit]


def _chunk_text(text: str, size: int = 1200) -> list[str]:
    """An Zeilengrenzen in Bloecke von hoechstens ``size`` Zeichen schneiden."""
    size = max(1, int(size))  # size<=0 liess die while-Schleife endlos laufen
    bloecke, aktuell = [], ""
    for zeile in (text or "").splitlines(keepends=True):
        if aktuell and len(aktuell) + len(zeile) > size:
            bloecke.append(aktuell.strip())
            aktuell = ""
        aktuell += zeile
        while len(aktuell) > size:          # eine einzelne Riesenzeile
            bloecke.append(aktuell[:size].strip())
            aktuell = aktuell[size:]
    if aktuell.strip():
        bloecke.append(aktuell.strip())
    return [b for b in bloecke if b]


def _messages_text(messages: Any) -> str:
    """Text aus einem OpenAI-Transcript ziehen (content ist str oder Liste von Parts)."""
    teile: list[str] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        inhalt = msg.get("content")
        if isinstance(inhalt, str):
            teile.append(inhalt)
        elif isinstance(inhalt, list):
            for part in inhalt:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    teile.append(part["text"])
    return "\n".join(teile)


def _pruefe_dbpfad(wert: Any) -> str:
    """Ein benutzbarer SQLite-Dateipfad oder ``ValueError`` (R18-13).

    ``isinstance(str)`` reichte nicht: ein Verzeichnis, ein relativer Pfad oder
    ``:memory:`` wurden gespeichert, und jeder Turn lief danach in das Ausfall-Banner
    ("GEDAECHTNIS AUSGEFALLEN"). ``:memory:`` ist hier kein gueltiges Ziel — jede
    Thread-Verbindung haette ihre eigene, leere DB.
    """
    if not isinstance(wert, str) or not wert.strip():
        raise ValueError(f"dbPath muss ein Pfad sein, bekam {wert!r}")
    # R21-31: os.environ dekodiert per PEP 383; undekodierbare Bytes werden zu
    # Lone-Surrogaten. So ein Pfad ist kein gueltiges UTF-8 und laesst die Tool-Antwort
    # beim Transport werfen (R20-09 entschaerfte nur die Store-Ausgaben).
    if any("\ud800" <= z <= "\udfff" for z in wert):
        raise ValueError("dbPath enthaelt undekodierbare Bytes (Lone-Surrogat)")
    pfad = os.path.expanduser(wert.strip())
    if pfad == ":memory:" or "mode=memory" in pfad:
        raise ValueError("dbPath muss eine Datei sein, ':memory:' teilt keine Daten zwischen Verbindungen")
    if not os.path.isabs(pfad):
        raise ValueError(f"dbPath muss absolut sein, bekam {wert!r}")
    if os.path.isdir(pfad):
        raise ValueError(f"dbPath ist ein Verzeichnis, keine Datei: {wert!r}")
    return pfad


def _quellen_liste(wert: Any) -> str:
    """``includeSources``: Komma-String ODER YAML-Liste -> normalisierter Komma-String.

    ``str(['skill', 'memory'])`` ergab ``"['skill', 'memory']"``; der Filter splittete an
    ``,`` und verglich ``"['skill'"``/``"'memory']"`` mit den Quellen — 0 Treffer, prefetch
    dauerhaft leer, ohne Warnung (R18-02). Listen sind die natuerliche YAML-Form.
    """
    if isinstance(wert, (list, tuple, set, frozenset)):
        teile = [str(t) for t in wert]
    else:
        teile = str(wert or "").split(",")
    # R19-14: Die Saeuberung laeuft, bis sie stabil ist. Vorher stand ein ``.strip()``
    # NACH dem Quote-Strip, aber das innere Leerzeichen von ``[ 'skill' , 'memory' ]``
    # kam erst durch den Klammer-Strip zum Vorschein — der erste Name behielt seine Quote.
    sauber = []
    for t in teile:
        x = str(t).strip()
        while True:
            neu = x.strip().strip("[]").strip().strip("'\"").strip()
            if neu == x:
                break
            x = neu
        if x:
            sauber.append(x)
    return ",".join(sauber)


# R19-11: Die Quellen, die tatsaechlich als `source` in der DB stehen (Produktion 03.12.:
# manual 404, memory 70, plan_follow 21, reference 19301, skill 5315, user 9).
QUELLEN = ("manual", "memory", "skill", "reference", "user", "plan_follow")


def _erlaubte_quellen(wert: Any) -> set[str]:
    """``includeSources`` -> Set bekannter Quellen (R19-11).

    Unbekannte Eintraege (Tippfehler, falsche Gross-/Kleinschreibung, ``true``) fallen mit
    Warnung weg. Bleibt nichts uebrig, ist das Ergebnis leer — und leer heisst wie bisher
    "alle Quellen". Ein Tippfehler schaltet den Recall damit nicht still ab, ohne dass
    jemand es merkt.
    """
    roh = _quellen_liste(wert)
    if not roh:
        return set()
    bekannt = {q.lower() for q in QUELLEN}
    erlaubt: set[str] = set()
    for teil in roh.split(","):
        name = teil.strip().lower()
        if not name:
            continue
        if name in bekannt:
            erlaubt.add(name)
        else:
            logger.warning("fts5_memory: includeSources=%r ist keine bekannte Quelle, "
                           "ignoriert (bekannt: %s)", name, ", ".join(QUELLEN))
    return erlaubt


def _ausschluss_praefixe(wert: Any) -> tuple[str, ...]:
    """``prefetchExcludeOrigins``: Komma-String ODER YAML-Liste -> Praefix-Tupel.

    Verglichen wird ``origin.startswith(praefix)``, case-insensitiv. Leere Eintraege
    fallen weg, Duplikate werden entfernt. Kaputte Eingaben (bool/Zahl) ergeben ein
    leeres Tupel — der Prefetch laeuft dann ungefiltert weiter, statt still Recall zu
    verlieren (ein Tippfehler darf nicht heimlich alles ausschliessen, das kann dieser
    Filter nur mit einem leeren Praefix, und der fliegt raus).
    """
    if isinstance(wert, (bool, int, float)):
        return ()
    roh = _quellen_liste(wert)
    if not roh:
        return ()
    praefixe: list[str] = []
    for teil in roh.split(","):
        p = teil.strip().lower()
        if p and p not in praefixe:
            praefixe.append(p)
    return tuple(praefixe)


def _origin_ausgeschlossen(origin: Any, praefixe: tuple[str, ...]) -> bool:
    """True, wenn ``origin`` mit einem der Praefixe beginnt (case-insensitiv)."""
    o = str(origin or "").lower()
    return bool(o) and any(o.startswith(p) for p in praefixe)


def _load_settings() -> dict[str, Any]:
    """Liest memory.fts5Memory aus config.yaml; jeder Fehler faellt auf Defaults zurueck."""
    global _CONFIG_FEHLER, _CONFIG_WARNUNG
    cfg = dict(DEFAULTS)
    # R16-05: Das aeussere try umfasst nur noch das LADEN der Datei. Vorher lag die
    # Optionsschleife darin: ein einziger unkonvertierbarer Wert (YAML .inf/.nan ist
    # legal, int(inf) wirft OverflowError, das per-Key-except fing nur TypeError/
    # ValueError) brach die Schleife still ab — readOnly und dbPath blieben auf Default,
    # ohne WARNUNG.
    try:
        from hermes_cli.config import load_config_readonly

        raw = load_config_readonly() or {}
        section = (raw.get("memory") or {}).get("fts5Memory") or {}
        _CONFIG_FEHLER = None
    except Exception as exc:  # Konfiguration ist optional
        # R22-B2: Frueher fiel das STILL auf DEFAULTS zurueck — ein konfiguriertes
        # readOnly:true wurde so zu False und der Provider schrieb in eine DB, die der
        # Betreiber schreibgeschuetzt haben wollte. Der Fehler wird gemerkt (Status/Log)
        # und einmal pro Wechsel gewarnt; auf read_only=True umzuschalten waere hier
        # falsch (ein kaputter Import macht das Plugin sonst dauerhaft lesend).
        _CONFIG_FEHLER = f"{type(exc).__name__}: {exc}"
        if _CONFIG_WARNUNG != _CONFIG_FEHLER:
            _CONFIG_WARNUNG = _CONFIG_FEHLER
            logger.warning("fts5_memory: Config nicht lesbar (%s) — DEFAULTS aktiv, "
                           "readOnly/dbPath unbekannt", _CONFIG_FEHLER)
        section = {}
    if isinstance(section, dict):
        for key, value in section.items():
            if key not in cfg:
                # R19-17: Ein Tippfehler (`maxHit`) wurde still verworfen; Zahlenfehler
                # warnen dagegen. Ohne Warnung sucht man den falschen Abschnitt.
                logger.warning("fts5_memory: unbekannter Config-Key %r ignoriert "
                               "(bekannt: %s)", key, ", ".join(sorted(cfg)))
                continue
            if value is None:
                continue
            if key == "dbPath":
                # R18-13: nicht nur "ist ein String" — benutzbar muss er sein.
                try:
                    cfg[key] = _pruefe_dbpfad(value)
                except ValueError as exc:
                    logger.warning("fts5_memory: %s — Default bleibt", exc)
                continue
            ziel = type(DEFAULTS[key])
            if key in ("includeSources", "prefetchExcludeOrigins"):
                value = _quellen_liste(value)
            if isinstance(value, bool) and ziel is not bool:
                # R18-03: bool ist int. prefetchTokens: true wurde zu 1 und schaltete
                # das prefetch still ab (0..4000 ist fuer 1 formal in Ordnung).
                logger.warning("fts5_memory: %s=%r ignoriert (bool fuer eine Zahl)",
                               key, value)
                continue
            try:
                if ziel is bool:
                    # YAML liefert echte Bools; ein handgeschriebener String ist
                    # trotzdem als solcher gemeint.
                    if isinstance(value, bool):
                        cfg[key] = value
                    elif str(value).strip().lower() in ("1", "true", "yes", "on"):
                        cfg[key] = True
                    elif str(value).strip().lower() in ("0", "false", "no", "off"):
                        cfg[key] = False
                else:
                    wert = ziel(value)
                    # R17-01: Auch der WERT muss passen, nicht nur der Typ. Ein
                    # minScore: 7 oder prefetchTokens: -5000 in config.yaml schaltete
                    # den Recall still ab (prefetch lieferte dauerhaft '').
                    if isinstance(wert, float) and not math.isfinite(wert):
                        logger.warning("fts5_memory: %s=%r ignoriert (nicht endlich)",
                                       key, value)
                        continue
                    verstoss = _grenzen(key, wert)
                    if verstoss:
                        logger.warning("fts5_memory: %s — Default %r bleibt",
                                       verstoss, DEFAULTS[key])
                        continue
                    cfg[key] = wert
            except (TypeError, ValueError, ArithmeticError):
                # Ungeprueft uebernommen hiess: prefetchTokens: "400 Tokens" liess
                # prefetch() in JEDEM Turn mit ValueError abbrechen (die Konvertierung
                # stand dort ausserhalb des try). Erwartet wird der Typ des Defaults.
                # ArithmeticError faengt OverflowError fuer .inf/.nan.
                logger.warning("fts5_memory: %s=%r ignoriert (falscher Typ)", key, value)
    # Umgebung ueberschreibt Config (praktisch fuer Tests)
    for key, env in (("dbPath", "FTS5_MEMORY_DB"), ("prefetchTokens", "FTS5_MEMORY_TOKENS"),
                     ("maxHits", "FTS5_MEMORY_MAX_HITS")):
        val = os.environ.get(env)
        if not val:
            continue
        if key == "dbPath":
            # R18-13: derselbe Benutzbarkeits-Test wie in config.yaml.
            try:
                cfg[key] = _pruefe_dbpfad(val)
            except ValueError as exc:
                logger.warning("fts5_memory: %s=%r ignoriert (%s)", env, val, exc)
            continue
        # Ein kaputter Env-Wert darf nicht das ganze Plugin ausschalten: register()
        # ruft diese Funktion ohne try, ein ValueError hier verhindert das Laden.
        try:
            zahl = int(val)
        except (TypeError, ValueError):
            logger.warning("fts5_memory: %s=%r ist keine Zahl, bleibe bei %s",
                           env, val, cfg[key])
            continue
        # R18-12: Env ueberschreibt Config, aber nicht die Grenzen. Vorher schaltete
        # FTS5_MEMORY_TOKENS=-5 das prefetch dauerhaft still ab, ohne Warnung.
        verstoss = _grenzen(key, zahl)
        if verstoss:
            # R19-05: cfg[key] ist hier bereits der Wert aus config.yaml — "Default
            # bleibt" war falsch und schickte die Diagnose in die Irre.
            logger.warning("fts5_memory: %s — %r aus config bleibt", verstoss, cfg[key])
            continue
        cfg[key] = zahl
    return cfg


def _truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    kopf = text[: max(0, limit - 1)]
    schnitt = kopf.rsplit(" ", 1)[0]
    # Wortgrenze nur, wenn sie nicht fast alles wegwirft: ein Chunk mit einem Leerzeichen
    # am Anfang und keinem weiteren (Base64, Minified, Code) kollabierte auf das erste
    # Wort - aus 9.000 Zeichen wurden 8 (gemessen: 'chunk 5' + 9.000 Zeichen -> 'chunk 5…').
    if len(schnitt) * 2 < len(kopf):
        schnitt = kopf
    return schnitt + "…"


def _cap_rows(rows: list[dict[str, Any]], budget: int) -> tuple[list[dict[str, Any]], int, int]:
    """Schneidet eine Trefferliste auf ``budget`` Zeichen (JSON-Rahmen mitgezaehlt).

    ``fts5_memory_list`` hatte als einziges Tool keine Deckelung: ``limit=100000``
    lieferte 33.595 Zeichen in einem Ergebnis und sprengte das Kontextbudget (R6-9).
    Der erste Treffer wird gekuerzt statt verworfen — ein gekuerzter Eintrag ist besser
    als keiner, ein Budgetbruch ist es nicht.
    """
    gekappt: list[dict[str, Any]] = []
    used = 2  # "[]"
    # {"entries": [...], "chars": N, "omitted": N} kostet ~64 Zeichen und wurde vorher
    # gar nicht gezaehlt (gemessen: chars 4783 / Antwort 4829 bei 20 Eintraegen).
    grenze = max(1, budget - 64)
    for row in rows:
        size = _json_len(row) + 1
        if gekappt and used + size > grenze:
            break
        if used + size > grenze:
            # Platz ist da, nur nicht fuer DIESEN Inhalt: bisektieren statt abschneiden.
            # Das frueher benutzte platz = grenze - used - rahmen war die Rohzeichen-
            # Grenze; JSON-Escaping machte daraus bis zum Doppelten bis Sechsfachen.
            row = _kuerze_zeile(row, grenze - used)
            size = _json_len(row) + 1
            if used + size > grenze or not row.get("content"):
                # Auch mit leerem content passt die Zeile nicht (Rahmen zu gross) oder
                # der Inhalt waere komplett weg - dann lieber gar kein Eintrag.
                break
        gekappt.append(row)
        used += size
    return gekappt, used, max(0, len(rows) - len(gekappt))


def _json_len(obj: Any) -> int:
    """Laenge genau so, wie sie ausgeliefert wird (json.dumps, ein Zeilenumbruch)."""
    return len(json.dumps(obj, ensure_ascii=False))


def _kuerze_zeile(row: dict[str, Any], platz: int) -> dict[str, Any]:
    """Kuerzt ``content``, bis die JSON-Zeile in ``platz`` Zeichen passt.

    Bisektion auf der JSON-Laenge, nicht auf den Rohzeichen: ``"`` wird zu ``\\"``,
    ``\\x01`` zu ``\\u0001`` (sechs Zeichen). Die alte Rohzeichen-Kuerzung sprengte
    das Budget dadurch um bis zu 100 % (gemessen: 12.175 Zeichen bei Budget 6.000).
    """
    kandidat = dict(row)
    if "content" not in kandidat:
        return kandidat
    roh = str(kandidat.get("content") or "")

    def passt(n: int) -> bool:
        kandidat["content"] = roh[:n] + ("…" if n < len(roh) else "")
        return _json_len(kandidat) + 1 <= platz

    if not roh or passt(len(roh)):
        return kandidat
    lo, hi = 0, len(roh)
    while lo < hi:
        mitte = (lo + hi + 1) // 2
        if passt(mitte):
            lo = mitte
        else:
            hi = mitte - 1
    kandidat["content"] = roh[:lo] + "…" if 0 < lo < len(roh) else roh[:lo]
    return kandidat


def _budget_texte(texte: list[str], budget: int) -> list[str]:
    """Verteilt ein Zeichenbudget gleichmaessig auf mehrere Texte.

    ``fts5_memory_context`` mit ``span=5`` und ``snippet=0`` lieferte sechs Volltexte
    (54.518 Zeichen). Jeder Text bekommt hier hoechstens ``budget / n`` Zeichen (R6-9).
    """
    if not texte:
        return texte
    # Die Untergrenze 40 war nicht an budget gekoppelt: bei n Texten entstanden 40*n
    # Zeichen Ausgabe (gemessen: n=11, budget=100 -> 440). Jetzt entscheidet das Budget,
    # wie VIELE Texte passen; jeder behaelt mindestens 40 Zeichen. Der Aufrufer muss
    # die zurueckgegebene Laenge beachten (weggefallene Texte sonst voll stehen).
    je = max(40, budget // len(texte))
    texte = texte[: max(1, budget // je)]
    je = max(40, budget // len(texte))
    return [t if len(t) <= je else t[: je - 1] + "…" for t in texte]


def _kuerze_json(ausgabe: list[dict[str, Any]],
                 bau: Any, budget: int, behalte_ersten: bool = False) -> str:
    """Baut die JSON-Antwort und kuerzt ``content``, bis die Laenge passt.

    Die Rohzeichen-Deckel (``_budget_texte``, feste Reserven 45 + 91/Eintrag) halten
    das Budget nicht: JSON-Escaping und die Metadaten der Eintraege zaehlen mit
    (gemessen: 10.044 Zeichen bei Budget 6.000, weil ein Anfuehrungszeichen zu ``\\"``
    wird). Hier wird auf dem FERTIGEN String gemessen — was ausgeliefert wird, ist das
    Budget. Gekuerzt wird von hinten (unwichtigste Nachbarn zuerst); mit
    ``behalte_ersten`` bleibt der gesuchte Eintrag immer enthalten.
    """
    text = bau(ausgabe)
    if len(text) <= budget:
        return text
    for idx in range(len(ausgabe) - 1, -1, -1):
        letzter = behalte_ersten and idx == 0
        roh = ausgabe[idx].get("content")
        if isinstance(roh, str) and roh:
            lo, hi = 0, len(roh)
            while lo < hi:
                mitte = (lo + hi + 1) // 2
                ausgabe[idx]["content"] = roh[:mitte] + ("…" if mitte < len(roh) else "")
                if len(bau(ausgabe)) <= budget:
                    lo = mitte
                else:
                    hi = mitte - 1
            ausgabe[idx]["content"] = roh[:lo] + ("…" if 0 < lo < len(roh) else roh[:lo])
            if len(bau(ausgabe)) <= budget:
                return bau(ausgabe)
        if letzter:
            # Nicht returnen: die Minimalpruefung unten entscheidet, ob selbst diese
            # Form noch zu gross ist (toolMaxChars < ~120).
            break
        ausgabe.pop(idx)
        if len(bau(ausgabe)) <= budget:
            return bau(ausgabe)
    minimal = bau(ausgabe)
    if len(minimal) > budget:
        # Selbst ohne jeden Inhalt sprengt der Wrapper das Budget (toolMaxChars unter
        # ~120). Eine Antwort MIT Inhalt waere ein Vielfaches darueber; eine kurze,
        # ehrliche Meldung ist besser als ein Budgetbruch, dessen Ursache niemand sieht.
        return json.dumps({"error": "toolMaxChars zu klein fuer dieses Tool",
                           "budget": budget, "minChars": len(minimal)},
                          ensure_ascii=False)
    return minimal


def term_seltenheit(hits: list[dict[str, Any]], terms: list[str]) -> dict[str, float]:
    """Gewicht je Frageterm: 1 / Anzahl der Kandidaten, die ihn enthalten.

    Ohne DB-Zugriff, nur aus der Trefferliste. Hintergrund (gemessen 01.12.2026):
    Das Fenster-Scoring zaehlte bisher nur, WIEYIELE Terme ein Fenster zeigt — damit
    gewann das Fenster mit vielen haeufigen Woertern gegen das mit dem einen seltenen
    Bezeichner. Bei "Wie heisst die systemd-Unit fuer das lokale uncensored Modell?"
    lag ``llama-uncensored.service`` an Position 47, das Fenster sprang aber zu
    "Modell ist Reasoning-Modell" — der Treffer war da, das Fenster sah woanders hin.
    Ein Term, der nur in 2 von 12 Kandidaten steht, unterscheidet; einer in 10 nicht.
    """
    if not hits or not terms:
        return {}
    gew: dict[str, float] = {}
    for term in terms:
        n = sum(1 for h in hits if term in str(h.get("content", "")).lower())
        gew[term] = 1.0 / max(1, n)
    return gew


def _snippet(text: str, limit: int, terms: Optional[list[str]] = None,
             weights: Optional[dict[str, float]] = None, anchor_re=None) -> str:
    """Fenster-Ausschnitt statt Kopf-Abschnitt: das Fenster mit der besten Term-Abdeckung.

    Der Kopf eines Chunks enthaelt oft nur die Überschrift; der gesuchte Port, Pfad oder
    Unit-Name steht weiter unten. Deshalb gleitet ein Fenster der Breite `limit` über den
    Text und die Stelle mit der besten Term-Abdeckung gewinnt. Gleichstand -> frueheste
    Stelle, damit das Verhalten deterministisch bleibt.

    ``weights`` gewichtet Terme nach Seltenheit (siehe :func:`term_seltenheit`): dann
    gewinnt das Fenster mit dem unterscheidungskraeftigen Bezeichner statt das mit den
    meisten Fuellwoertern. Ohne ``weights`` zaehlt jeder Term gleich (altes Verhalten).
    """
    flat = " ".join((text or "").split())
    if limit <= 0:
        # Vorher lief limit=0 in den Fenster-Zweig und lieferte "…" statt des Textes:
        # snippetChars: 0 ist laut Tool-Schema "voller Chunk" und muss auch im Prefetch
        # den Inhalt bedeuten, nicht einen Platzhalter.
        return flat
    if len(flat) <= limit:
        return flat
    terms = [t for t in (terms or []) if t]
    if not terms:
        return _truncate(flat, limit)
    low = flat.lower()
    positions = {0}
    for term in terms:
        start = 0
        while len(positions) < 48:
            p = low.find(term, start)
            if p < 0:
                break
            positions.add(max(0, p - limit // 4))
            start = p + 1
    # Antwortform-Positionen einschraenken (nicht ersetzen): mehrere Kandidaten, dann
    # entscheidet der Term-Score. Blind das ERSTE Match zu nehmen kostete zwei Fragen
    # (gemessen: F07/U04 verloren, weil der erste .service-Name nicht der gesuchte war).
    # ABER: Bei sehr vielen Ankern (Port-Tabelle, 20 Zeilen) waeren die ersten acht
    # willkuerlich — dort bleiben die Term-Positionen erhalten und die Anker kommen dazu
    # (gemessen: Antwort fiel sonst aus dem Fenster, 725 Chunks mit >8 Zahlen-Ankern).
    if anchor_re is not None:
        gesehen = []
        for treffer in anchor_re.finditer(flat):
            gesehen.append(max(0, treffer.start() - limit // 8))
            if len(gesehen) > 8:
                break
        if gesehen:
            if len(gesehen) <= 8:
                positions = set(gesehen)
            else:
                positions = set(positions) | set(gesehen[:8])
    best, best_hits = 0, -1.0
    for pos in sorted(positions):
        window = low[pos: pos + limit]
        if weights:
            hits = sum(weights.get(term, 0.0) for term in terms if term in window)
        else:
            hits = sum(1 for term in terms if term in window)
        if hits > best_hits:
            best, best_hits = pos, hits
    # Die Fensterbreite bleibt volle ``limit`` Zeichen: ein um 2 verkleinertes Fenster
    # schnitt den gesuchten Term am rechten Rand an (gemessen: limit=45 verlor "theta").
    # Die Laengenkorrektur passiert am Ende an der Wortgrenze.
    end = min(len(flat), best + limit)
    piece = flat[best:end].strip()
    # Nur einen angeschnittenen Wortrest verwerfen. Vorher wurde das erste Wort pauschal
    # entfernt — liegt der Schnitt aber auf einem Leerzeichen, ist das Wort vollstaendig
    # und ging verloren (gemessen: "zeta" fehlte bei limit=40, obwohl es im Fenster lag).
    # Dieselbe Ueberlegung gilt am Ende des Fensters.
    if best > 0:
        # Angeschnitten ist das erste Wort nur, wenn davor UND an der Schnittstelle ein
        # Wortzeichen steht. Steht an best oder direkt davor ein Leerzeichen, beginnt dort
        # ein vollstaendiges Wort — genau der Fall, in dem vorher "zeta" verschwand.
        angeschnitten = not (flat[best].isspace() or flat[best - 1].isspace())
        # Markierung immer setzen: sie zeigt an, dass links Inhalt fehlt. Ob sie ins
        # Budget passt, entscheidet die Schleife am Ende (dort faellt zuerst die
        # Markierung, dann das letzte Wort — nie ein Zeichen mitten im Wort).
        piece = "…" + (piece.split(" ", 1)[-1] if angeschnitten else piece)
    if end < len(flat):
        # Analog am Ende: steht hinter dem Schnitt ein Leerzeichen, ist das letzte Wort voll.
        angeschnitten = not (flat[end].isspace() or flat[end - 1].isspace())
        piece = (piece.rsplit(" ", 1)[0] if angeschnitten else piece) + "…"
    # snippetChars ist laut Tool-Schema die Obergrenze der AUSGABE. Die Markierungen
    # machten sie um bis zu 2 Zeichen zu lang (limit=40 -> 41/42). Notfalls faellt das
    # letzte Wort weg — Inhalt vor Markierung, aber nie mitten im Wort.
    # Reihenfolge der Opfer: erst die rechte Markierung (kostet nur ein Zeichen und
    # die Aussage "hier ging es weiter" bleibt am linken Rand), dann das letzte Wort.
    # Ein Zeichen mitten im Wort faellt nie weg.
    while len(piece) > limit:
        if piece.endswith("…"):
            piece = piece[:-1]
        elif " " in piece:
            piece = piece.rsplit(" ", 1)[0] + "…"
        else:
            piece = piece[: max(0, limit - 1)] + "…"
            break
    return piece


def _hermes_home() -> str:
    """HERMES_HOME-Basis: das Elternverzeichnis des Default-Store-Verzeichnisses.

    Eigene Funktion, damit Tests die Grenze verschieben koennen — auf dieser Maschine
    liegt pytest-tmp_path selbst im Home, ein fester Vergleich waere nicht hermetisch.
    """
    return os.path.abspath(os.path.dirname(os.path.dirname(DEFAULT_DB)))


# ------------------------------------------------------ write_approval-Gate
# memory.write_approval gilt im Host fuer das Built-in memory-Tool. Die
# Provider-Werkzeuge (add/forget) und die Auto-Writes der Hooks laufen dort vorbei
# (tools/memory_tool.py gated nur den eigenen Store). Hier bekommen sie denselben
# Gate: erlauben, ablehnen, oder in ein eigenes Pending stagen.
#
# Eigenes Pending-Unterverzeichnis statt <HERMES_HOME>/pending/memory: /memory
# approve spielt ausschliesslich die Built-in-Aktionen (add/replace/remove/batch
# auf MEMORY.md/USER.md) ab — ein FTS5-Datensatz wuerde dort nie angewendet.

PENDING_DIRNAME = "fts5_memory"
PENDING_ID_RE = re.compile(r"^[0-9a-f]{8}$")


def _pending_dir() -> str:
    """Ablage fuer wartende fts5-Schreibvorgaenge: <HERMES_HOME>/pending/fts5_memory."""
    try:
        from hermes_constants import get_hermes_home
        basis = str(get_hermes_home() or "")
    except Exception:
        basis = ""
    return os.path.join(basis or _hermes_home(), "pending", PENDING_DIRNAME)


def _pending_path(pending_id: str) -> Optional[str]:
    if not isinstance(pending_id, str) or not PENDING_ID_RE.fullmatch(pending_id):
        return None
    return os.path.join(_pending_dir(), f"{pending_id}.json")


def _pending_write(payload: dict[str, Any], *, summary: str, origin: str) -> dict[str, Any]:
    """Legt einen Pending-Record atomar ab; ``payload`` ist der Replay-Parameter."""
    pending_id = uuid.uuid4().hex[:8]
    record = {"id": pending_id, "summary": (summary or "").strip(),
              "origin": origin or "foreground", "created_at": time.time(),
              "payload": payload}
    ordner = _pending_dir()
    os.makedirs(ordner, exist_ok=True)
    ziel = os.path.join(ordner, f"{pending_id}.json")
    tmp = ziel + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False)
    os.replace(tmp, ziel)
    return record


def _pending_records() -> list[dict[str, Any]]:
    ordner = _pending_dir()
    if not os.path.isdir(ordner):
        return []
    records: list[dict[str, Any]] = []
    for name in os.listdir(ordner):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(ordner, name), encoding="utf-8") as fh:
                record = json.load(fh)
        except Exception:
            logger.warning("fts5_memory: unlesbarer Pending-Record %s", name)
            continue
        if isinstance(record, dict) and record.get("id"):
            records.append(record)
    records.sort(key=lambda r: r.get("created_at", 0))
    return records


def _pending_read(pending_id: str) -> Optional[dict[str, Any]]:
    pfad = _pending_path(pending_id)
    if not pfad or not os.path.exists(pfad):
        return None
    try:
        with open(pfad, encoding="utf-8") as fh:
            record = json.load(fh)
        return record if isinstance(record, dict) else None
    except Exception:
        return None


def _pending_remove(pending_id: str) -> bool:
    pfad = _pending_path(pending_id)
    if pfad and os.path.exists(pfad):
        try:
            os.remove(pfad)
            return True
        except OSError as exc:
            logger.warning("fts5_memory: Pending-Record %s nicht entfernbar: %s", pending_id, exc)
    return False


def _pending_duplicate(payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Bereits wartender Record mit demselben Schluessel (Action/Inhalt/Scope/Origin)."""
    schluessel = ("action", "content", "scope", "origin")
    for record in _pending_records():
        alt = record.get("payload") or {}
        if isinstance(alt, dict) and all(alt.get(k) == payload.get(k) for k in schluessel):
            return record
    return None


def _write_origin(wa: Any = None) -> str:
    """Herkunft fuer den Pending-Record (foreground/background_review), wie der Host."""
    try:
        if wa is None:
            from tools import write_approval as wa
        return str(wa.current_origin() or "foreground")
    except Exception:
        return "foreground"


def _write_gate(summary: str, detail: str, payload: dict[str, Any]) -> Optional[str]:
    """Gate fuer die Tool-Writes. ``None`` = jetzt schreiben, sonst die JSON-Antwort.

    Fragt den Host (tools.write_approval.evaluate_gate): im interaktiven CLI darf
    das Gate inline nachfragen, sonst ``staged``. Fehlt das Host-Modul (Standalone),
    wird geschrieben wie bisher — dasselbe Fail-open wie im Host-Tool.
    """
    try:
        from tools import write_approval as wa
    except Exception:
        return None
    try:
        entscheidung = wa.evaluate_gate(wa.MEMORY, inline_summary=summary, inline_detail=detail)
    except Exception as exc:
        logger.debug("fts5_memory write gate: %s", exc)
        return None
    if entscheidung.allow:
        return None
    if entscheidung.blocked:
        return json.dumps({"success": False, "blocked": True, "message": entscheidung.message},
                          ensure_ascii=False)
    # Gate an, kein Inline-OK: stagen statt schreiben (auch bei Fehler nicht durchrutschen).
    try:
        vorhanden = _pending_duplicate(payload)
        record = vorhanden or _pending_write(payload, summary=summary, origin=_write_origin(wa))
    except Exception as exc:
        logger.warning("fts5_memory: Staging fehlgeschlagen: %s", exc)
        return json.dumps({"success": False, "staged": False,
                           "error": f"Staging fehlgeschlagen: {exc}"}, ensure_ascii=False)
    return json.dumps({"success": True, "staged": True, "pending_id": record["id"],
                       "message": entscheidung.message,
                       "hint": f"Freigabe: fts5_memory_pending action=approve id={record['id']}"},
                      ensure_ascii=False)


def _write_approval_aktiv() -> bool:
    """True, wenn ``memory.write_approval`` im Host aktiv ist (Gate an).

    Ohne Gate ist das Pending-Werkzeug totes Schema: Tool-Writes und Hooks schreiben
    direkt, es entsteht nie ein Record. Hermes injiziert Memory-Provider-Tools immer
    eager (memory_manager_tools::inject_memory_provider_tools, kein Deferral-Seam) —
    jedes Schema kostet jeden Turn (gemessen 106,8 Tok/Turn bei 0 Calls in 30 Tagen).
    Deshalb erscheint ``fts5_memory_pending`` nur, wenn das Gate es braucht.
    Fehlt das Host-Modul (Standalone/Hook-Lauf), gilt das Gate als aus — dieselbe
    Richtung wie ``_hook_gate`` (ohne Modul wird direkt geschrieben, nie gestaged).
    """
    try:
        from tools import write_approval as wa
        return bool(wa.write_approval_enabled(wa.MEMORY))
    except Exception:
        return False


def _hook_gate(summary: str, payload: dict[str, Any], origin: str) -> bool:
    """Gate fuer die Auto-Writes der Hooks. ``True`` = jetzt schreiben, ``False`` = gestaged.

    Hooks haben keinen Anwender am Prompt: mit aktivem memory.write_approval wird
    nur gestaged (wie der background_review-Fork beim Built-in-Tool). Schlaegt das
    Stagen fehl, wird NICHT geschrieben — das Gate ist an.
    """
    try:
        from tools import write_approval as wa
        if not wa.write_approval_enabled(wa.MEMORY):
            return True
    except Exception:
        return True
    try:
        if _pending_duplicate(payload) is None:
            _pending_write(payload, summary=summary, origin=origin)
    except Exception as exc:
        logger.warning("fts5_memory: Hook-Staging fehlgeschlagen: %s", exc)
    return False


# R16-18: Der Vertrag ist ein ABC. Ohne die Basis akzeptiert der allgemeine
# PluginContext die Registrierung nicht ("does not inherit from MemoryProvider") und
# `hermes memory setup`/das Dashboard sehen keine Felder. Standalone (direkter Import
# des Plugins ohne Hermes-Prozess) faellt auf object zurueck.
try:  # pragma: no cover - im Hermes-Prozess immer vorhanden
    from agent.memory_provider import MemoryProvider as _MemoryProviderBasis
except Exception:  # pragma: no cover - Standalone
    _MemoryProviderBasis = object


# Beschreibung und Eingabegrenzen der Setup-Felder (R16-18). Werte kommen aus DEFAULTS,
# damit Schema und Laufzeit nicht auseinanderlaufen.
CONFIG_FELDER: dict[str, tuple[str, dict[str, Any]]] = {
    "enabled": ("Memory-Provider aktiv", {"type": "boolean"}),
    "readOnly": ("Nur lesend oeffnen (mode=ro, keine Migration)", {"type": "boolean"}),
    "prefetchTokens": ("Token-Budget des Prefetch pro Turn",
                       {"type": "integer", "minimum": 0, "maximum": 4000, "step": 50}),
    "maxHits": ("Treffer pro Turn im Prefetch",
                {"type": "integer", "minimum": 1, "maximum": 20}),
    "minScore": ("Relative Mindestqualitaet (0 = alles, 1 = nur der beste Treffer)",
                 {"type": "number", "minimum": 0.0, "maximum": 1.0, "step": 0.05}),
    "dbPath": ("Pfad zur SQLite-Datei", {"type": "text"}),
    "snippetChars": ("Zeichen pro Treffer",
                     {"type": "integer", "minimum": 0, "maximum": 4000, "step": 50}),
    "toolMaxChars": ("Zeichenbudget einer Tool-Antwort",
                     {"type": "integer", "minimum": 200, "maximum": 200000, "step": 100}),
    "includeSources": ("Nur diese Quellen, Komma-Liste (leer = alle)", {"type": "text"}),
    "prefetchExcludeOrigins": ("Prefetch: Origins mit diesen Praefixen ueberspringen "
                              "(Komma-Liste, leer = aus)", {"type": "text"}),
    "answerTypeBoost": ("Treffer nach Antworttyp umsortieren", {"type": "boolean"}),
    # R21-27: beide wurden von prefetch() gelesen, fehlten aber hier und in DEFAULTS.
    "snippetAnchor": ("Fenster-Anker im Snippet: coverage (Termzahl) oder seltenheit",
                      {"type": "text"}),
    "answerTypeAnchor": ("Snippet-Fenster an den Antworttyp haengen (Port/Unit/Pfad)",
                         {"type": "boolean"}),
    "queryNormalize": ("Anfragen normalisieren (System-Bloecke entfernen)",
                       {"type": "boolean"}),
    "profileIsolation": ("Profile getrennt halten", {"type": "boolean"}),
    "queryLog": ("Anfragen protokollieren (Grundlage fuer den Miss-Report)",
                 {"type": "boolean"}),
}


def _grenzen(key: str, wert: Any) -> Optional[str]:
    """Verletzt ``wert`` die in CONFIG_FELDER deklarierten Grenzen? Klartext oder None.

    R17-01: Schema und Laufzeit muessen dieselben Grenzen kennen. Die Setup-UI schreibt
    nur, was das Schema erlaubt — wer daneben in config.yaml schreibt, wurde nicht
    geprueft (minScore: 7 schaltete den Recall still ab).
    """
    _, grenzen = CONFIG_FELDER.get(key, ("", {}))
    minimum, maximum = grenzen.get("minimum"), grenzen.get("maximum")
    if minimum is not None and wert < minimum:
        return f"{key}={wert!r} liegt unter dem Minimum {minimum}"
    if maximum is not None and wert > maximum:
        return f"{key}={wert!r} liegt ueber dem Maximum {maximum}"
    return None


class Fts5MemoryProvider(_MemoryProviderBasis):
    """MemoryProvider-Implementierung. Haelt genau eine Store-Instanz pro Agent."""

    def __init__(self, settings: Optional[dict[str, Any]] = None):
        self._settings = settings or _load_settings()
        self._store: Optional[Store] = None
        # Grund, warum der Store sich nicht oeffnen liess ("" = kein Fehler). Ohne diese
        # Notiz war der Ausfall unsichtbar: prefetch() fing die Exception und gab ""
        # zurueck, system_prompt_block() landete im total=0-Zweig - der Agent sah
        # "nichts gespeichert" statt "Gedaechtnis kaputt" (korrupte DB: "database disk
        # image is malformed").
        self._store_fehler = ""
        # Hermes ruft prefetch() (eigener Thread) und Tool-Calls parallel; ohne Lock
        # erzeugte der Lazy-Init in _store_instance() mehrere Store-Instanzen, jede mit
        # eigener Schema-/Integritaetspruefung auf derselben Datei.
        self._store_lock = threading.Lock()
        self._session_id = ""
        # R21-32: "primary" | "subagent" | "cron" | "flush". Gesetzt in initialize();
        # Schreib-Hooks sind ausserhalb des Primaerkontexts stumm (Prefetch bleibt lesend).
        self._agent_context = "primary"
        self._turns = 0
        self._last_hits = 0
        # Profil-Home, fuer das die "gemeinsame DB ohne profileIsolation"-Warnung schon lief
        self._isolation_warned_for = ""

    # ------------------------------------------------------------ ABC-Vertrag
    @property
    def name(self) -> str:
        return "fts5_memory"

    # ------------------------------------------------------- Setup-UI (R16-18)
    def get_config_schema(self) -> list[dict[str, Any]]:
        """Felder fuer ``hermes memory setup`` und das Dashboard.

        Quelle ist DEFAULTS: ein neuer Schalter erscheint automatisch im Schema, statt
        in einer zweiten Liste vergessen zu werden. ``type``/``minimum``/``maximum``/
        ``step`` kommen aus CONFIG_FELDER.
        """
        felder: list[dict[str, Any]] = []
        for key, vorgabe in DEFAULTS.items():
            text, grenzen = CONFIG_FELDER.get(key, (key, {}))
            eintrag: dict[str, Any] = {"key": key, "description": text,
                                       "default": vorgabe}
            eintrag.update(grenzen)
            felder.append(eintrag)
        return felder

    def read_config_fields(self, hermes_home: str) -> dict[str, Any]:
        """Aktuelle Werte fuer die Setup-UI; ``placeholders`` zeigt den effektiven Pfad.

        R21-34: ``values`` enthaelt nur, was WIRKLICH in config.yaml steht. Der Vertrag
        (agent/memory_provider.py) sagt: ein fehlender Key gilt als unset. Vorher kamen
        alle DEFAULTS als "gespeichert" zurueck — jedes Feld wirkte explizit gesetzt, und
        ein Speichern aus dem Panel schrieb alle Defaults fest, sodass spaetere
        Default-Aenderungen den Nutzer nie mehr erreichten.
        """
        try:
            from hermes_cli.config import load_config_readonly

            cfg = load_config_readonly() or {}
            roh = (cfg.get("memory") or {}).get("fts5Memory") or {}
            werte = {k: v for k, v in roh.items() if k in DEFAULTS}
        except Exception as exc:  # pragma: no cover - Host ohne Config-Modul
            logger.debug("fts5_memory read_config_fields: %s", exc)
            werte = {}
        effektiv = dict(DEFAULTS)
        effektiv.update(_load_settings())
        return {"values": werte,
                "placeholders": {k: v for k, v in effektiv.items()
                                 if k not in werte and k != "dbPath"}
                | {"dbPath": effektiv.get("dbPath", DEFAULT_DB)}}

    def write_config_fields(self, values: dict[str, Any], hermes_home: str) -> None:
        """Schreibt die uebergebenen Felder nach ``memory.fts5Memory``.

        Nur bekannte Keys; ``None`` loescht einen Key (zurueck auf den Default).
        Ungueltige Werte loesen ``ValueError`` aus — der Host zeigt daraus ein 400,
        statt eine kaputte Konfiguration zu speichern.
        """
        from hermes_cli.config import load_config
        from hermes_cli.config import save_config as _save_config

        cfg = load_config() or {}
        if not isinstance(cfg.get("memory"), dict):
            cfg["memory"] = {}
        abschnitt = cfg["memory"].get("fts5Memory")
        if not isinstance(abschnitt, dict):
            abschnitt = cfg["memory"]["fts5Memory"] = {}
        for key, wert in values.items():
            if key not in DEFAULTS:
                raise ValueError(f"unbekanntes Feld: {key}")
            if wert is None:
                abschnitt.pop(key, None)
                continue
            if key in ("includeSources", "prefetchExcludeOrigins"):
                wert = _quellen_liste(wert)
            ziel = type(DEFAULTS[key])
            if ziel is bool:
                if isinstance(wert, str):
                    klein = wert.strip().lower()
                    if klein in ("1", "true", "yes", "on"):
                        wert = True
                    elif klein in ("0", "false", "no", "off"):
                        wert = False
                    else:
                        raise ValueError(f"{key} muss true oder false sein, bekam {wert!r}")
                abschnitt[key] = bool(wert)
            elif ziel is int:
                # R17-04: OverflowError bei float('inf') gehoert als ValueError (400)
                # gemeldet; R17-01: Grenzen aus CONFIG_FELDER werden geprueft.
                abschnitt[key] = self._ganzzahl(key, wert)
            elif ziel is float:
                abschnitt[key] = self._zahl(key, wert)
            elif key == "dbPath":
                # R17-14: str(123) machte daraus "123" und damit eine DB im
                # Arbeitsverzeichnis des Gateways. R18-13: zusaetzlich muss der Pfad
                # benutzbar sein (absolute Datei, kein Verzeichnis, kein :memory:).
                abschnitt[key] = _pruefe_dbpfad(wert)
            else:
                abschnitt[key] = str(wert)
        _save_config(cfg)
        # R26-B3: Bisher endete die Methode hier. Der laufende Provider behielt seine
        # alten Settings und den offenen Store — ein dbPath-Wechsel wirkte erst nach einem
        # Neustart, ohne Hinweis an den Aufrufer. Jetzt uebernimmt die Instanz die neuen
        # Werte und verwirft den Store; der naechste Zugriff oeffnet auf dem neuen Pfad.
        self._settings.update(abschnitt)
        if self._store is not None:
            try:
                self._store.close()
            except Exception as exc:  # pragma: no cover - defensiv
                logger.debug("fts5_memory: alter Store nicht schliessbar: %s", exc)
            self._store = None
        self._store_fehler = None

    @staticmethod
    def _ganzzahl(key: str, wert: Any) -> int:
        """Ganzzahl aus der Setup-UI: kein bool, kein 2.9, kein inf, in den Grenzen."""
        if isinstance(wert, bool):
            raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}")
        if isinstance(wert, float) and not wert.is_integer():
            raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}")
        try:
            zahl = int(wert)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}") from exc
        verstoss = _grenzen(key, zahl)
        if verstoss:
            raise ValueError(verstoss)
        return zahl

    @staticmethod
    def _zahl(key: str, wert: Any) -> float:
        """Fliesstyp aus der Setup-UI: kein bool, endlich, innerhalb der Grenzen."""
        if isinstance(wert, bool):
            # R18-03: float(True) ist 1.0 und lag fuer minScore formal in den Grenzen.
            raise ValueError(f"{key} muss eine Zahl sein, bekam {wert!r}")
        try:
            zahl = float(wert)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{key} muss eine Zahl sein, bekam {wert!r}") from exc
        if not math.isfinite(zahl):
            raise ValueError(f"{key} muss eine endliche Zahl sein, bekam {wert!r}")
        verstoss = _grenzen(key, zahl)
        if verstoss:
            raise ValueError(verstoss)
        return zahl

    def save_config(self, values: dict[str, Any], hermes_home: str = "") -> None:
        """CLI-Pfad von ``hermes memory setup``: gleiche Semantik wie die UI."""
        self.write_config_fields(values, hermes_home)

    def get_status_config(self, config: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Aufbereitete Werte fuer ``hermes memory status``.

        Ohne diesen Hook druckt der Host die rohe ``memory.fts5Memory``-Sektion —
        also nur explizit gesetzte Keys, leer bei einer reinen Default-Konfiguration.
        Hier stehen alle effektiven Werte (geladene Settings inkl. Profil-Bindung und
        Env-Overrides), dazu welche Keys aus config.yaml kommen und ob der Config-Leser
        einen Fehler gemeldet hat. Keine Secrets enthalten.
        """
        effektiv = dict(DEFAULTS)
        effektiv.update(self._settings or {})
        anzeige = {key: effektiv.get(key, DEFAULTS[key]) for key in DEFAULTS}
        roh = config if isinstance(config, dict) else {}
        gesetzt = [key for key in DEFAULTS if key in roh]
        if gesetzt:
            anzeige["ausConfig"] = ", ".join(gesetzt)
        if _CONFIG_FEHLER:
            anzeige["configFehler"] = _CONFIG_FEHLER
        return anzeige

    def is_available(self) -> bool:
        if not self._settings.get("enabled", True):
            return False
        # R22-B1: Ein EXPLIZIT gesetzter dbPath, der auf keine Datei zeigt, ist ein
        # Konfigurationsfehler — nicht "leerer Speicher". Vorher legte der Store im
        # RW-Modus eine neue DB an, is_available() meldete True und der Agent sah
        # "nichts gespeichert" statt "falscher Pfad" (gemessen).
        pfad = str(self._settings.get("dbPath") or "")
        pfad_abs = os.path.expanduser(pfad) if pfad else ""
        if (pfad and pfad != DEFAULTS["dbPath"] and pfad != ":memory:"
                and not os.path.exists(pfad_abs)):
            self._store_fehler = (f"dbPath zeigt auf keine Datei: {pfad} — der Store "
                                  "wuerde eine leere DB anlegen")
            logger.warning("fts5_memory: %s", self._store_fehler)
            return False
        # R25-1 (ed4742d8): Eine 0444-DB galt als verfuegbar, weil das blosse Oeffnen
        # keinen Schreibzugriff braucht — danach scheiterte jedes add() mit "attempt to
        # write a readonly database" und der Agent bekam "nicht verfuegbar" als Grund.
        # Das Schreibrecht wird jetzt vorab geprueft (nur wenn nicht readOnly).
        if (pfad_abs and pfad != ":memory:" and not self._settings.get("readOnly")
                and os.path.exists(pfad_abs) and not os.access(pfad_abs, os.W_OK)):
            self._store_fehler = (f"DB-Datei nicht beschreibbar: {pfad} — fts5Memory "
                                  "schreibt, readOnly ist false")
            logger.warning("fts5_memory: %s", self._store_fehler)
            return False
        # R25-2 (211954ce): Fuer eine VORHANDENE Datei wird nur gelesen. Vorher lief
        # _store_instance() (RW) und legte auf einer 0-Byte-Datei Schema + WAL an
        # (gemessen: 0 -> 4096 Byte); eine abgeschnittene DB galt danach als verfuegbar.
        if pfad_abs and pfad != ":memory:" and os.path.exists(pfad_abs):
            try:
                con = sqlite3.connect(
                    "file:" + pathname2url(os.path.abspath(pfad_abs)) + "?mode=ro",
                    uri=True, timeout=2.0)
            except sqlite3.Error as exc:
                self._store_fehler = f"DB nicht lesbar: {type(exc).__name__}: {exc}"
                logger.debug("fts5_memory nicht verfuegbar: %s", exc)
                return False
            try:
                namen = {row[0] for row in
                         con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            except sqlite3.Error as exc:
                self._store_fehler = f"DB nicht lesbar: {type(exc).__name__}: {exc}"
                logger.debug("fts5_memory nicht verfuegbar: %s", exc)
                return False
            finally:
                con.close()
            if "entries" not in namen:
                self._store_fehler = (f"DB ohne Schema ({os.path.getsize(pfad_abs)} Byte): "
                                      f"{pfad} — leer oder abgeschnitten")
                logger.warning("fts5_memory: %s", self._store_fehler)
                return False
            return True
        try:
            store = self._store_instance()
        except Exception as exc:  # pragma: no cover - Umgebungsfehler
            self._store_fehler = f"{type(exc).__name__}: {exc}"
            logger.debug("fts5_memory nicht verfuegbar: %s", exc)
            return False
        if self._settings.get("readOnly"):
            # R21-28: Ein read-only-Store baut nur den URI; ein fehlender oder unlesbarer
            # Pfad faellt erst bei der ersten Query auf. Ohne diese Probe aktiviert der
            # Core den Provider und jeder Turn zeigt ein SUCHINDEX-Banner.
            try:
                store._connect().execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            except Exception as exc:
                self._store_fehler = f"{type(exc).__name__}: {exc}"
                logger.debug("fts5_memory nicht verfuegbar (Leseprobe): %s", exc)
                return False
        return True

    def unavailable_reason(self) -> str:
        if not self._settings.get("enabled", True):
            return "fts5Memory.enabled ist false"
        # R21-33: Vorher stand hier immer "SQLite-Datei nicht beschreibbar" — auch bei
        # fehlender Datei, fehlender Tabelle oder Korruption. Der echte Text liegt laengst
        # in _store_fehler.
        return self._store_fehler or "fts5_memory ist nicht verfuegbar"

    def initialize(self, session_id: str, **kwargs) -> None:
        self._session_id = session_id or ""
        # R21-32: Der Vertrag von agent/memory_provider.py erlaubt Schreibzugriffe nur im
        # Primaerkontext. Ohne dieses Merkmal schrieben auch Subagenten, Cron-Laeufe und
        # Flush-Hooks in den gemeinsamen Index.
        self._agent_context = str(kwargs.get("agent_context") or "primary")
        self._bind_profile(kwargs.get("hermes_home"))
        try:
            stats = self._store_instance().stats()
            logger.debug("fts5_memory: %s Eintraege (%s)", stats["entries"], stats["db_path"])
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory initialize: %s", exc)

    def _bind_profile(self, hermes_home: Any) -> None:
        """Store an das Profil binden — nur bei ``profileIsolation: true``.

        Standard ist die gemeinsame DB: ``importer.py`` (SKILLS_ROOT/MEMORIES) und
        ``fts5_reindex.py`` kennen ausschliesslich den Default-Pfad. Eine isolierte DB
        wuerde deshalb nie befuellt. Wer die Trennung will, schaltet sie ein **und**
        laesst den Reindex ueber die Profil-Pfade laufen.
        """
        try:
            if not self._settings.get("profileIsolation"):
                self._warn_shared_profile(hermes_home)
                return
            ziel = _profile_db_path(str(hermes_home or ""))
            if not ziel:
                return
            aktuell = os.path.abspath(os.path.expanduser(
                str(self._settings.get("dbPath") or DEFAULT_DB)))
            if aktuell != os.path.abspath(os.path.expanduser(DEFAULT_DB)):
                return  # bewusst konfiguriert
            if ziel != aktuell:
                self._settings["dbPath"] = ziel
                # Store nicht einfach wegwerfen: sonst bleiben seine Verbindungen samt
                # WAL-Handle offen (ein Satz pro Profilwechsel im selben Prozess).
                if self._store is not None:
                    try:
                        self._store.close()
                    except Exception as exc:  # pragma: no cover
                        logger.debug("fts5_memory _bind_profile close: %s", exc)
                self._store = None
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory _bind_profile: %s", exc)

    def _warn_shared_profile(self, hermes_home: Any) -> None:
        """Warnt einmal pro Profil-Home, wenn ein Nicht-Default-Profil auf die gemeinsame DB zeigt.

        Ohne ``profileIsolation: true`` landen alle Profile in derselben Store-Datei —
        sonst still, der Nutzer sieht nur die Skills fremder Profile in seinen Treffern.
        """
        basis = str(hermes_home or "").strip()
        if not basis:
            return
        basis_abs = os.path.abspath(os.path.expanduser(basis))
        default_home = os.path.dirname(os.path.dirname(
            os.path.abspath(os.path.expanduser(DEFAULT_DB))))
        if basis_abs == default_home or basis_abs == self._isolation_warned_for:
            return
        ziel = _profile_db_path(basis_abs)
        if not ziel or os.path.abspath(ziel) == os.path.abspath(os.path.expanduser(DEFAULT_DB)):
            return
        self._isolation_warned_for = basis_abs
        aktuell = os.path.abspath(os.path.expanduser(
            str(self._settings.get("dbPath") or DEFAULT_DB)))
        logger.warning(
            "fts5_memory: Profil-Home %s nutzt ohne profileIsolation die gemeinsame "
            "Store-Datei %s (alle Profile teilen Index und Skills). Fuer Trennung "
            "memory.fts5Memory.profileIsolation=true setzen und importer.py/"
            "fts5_reindex.py auf den Profil-Pfad %s richten.",
            basis_abs, aktuell, ziel)

    def on_profile_created(self, profile_name: str, hermes_home: str) -> None:
        """Verzeichnis fuer die Store-Datei des neuen Profils anlegen (nur mit Isolation)."""
        try:
            if not self._settings.get("profileIsolation"):
                return
            ziel = _profile_db_path(hermes_home)
            if ziel:
                os.makedirs(os.path.dirname(ziel), exist_ok=True)
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory on_profile_created: %s", exc)

    def on_profile_renamed(self, old_name: str, new_name: str, hermes_home: str) -> None:
        """Store-Datei des umbenannten Profils mitnehmen, sonst startet es ohne Gedaechtnis.

        Es werden db, -wal und -shm gemeinsam verschoben; ein existierendes Ziel wird nie
        ueberschrieben. Fehlende Dateien sind kein Fehler.
        """
        try:
            ziel = _profile_db_path(hermes_home)
            if not ziel:
                return
            neu_home = os.path.dirname(os.path.dirname(ziel))
            alt_home = os.path.join(os.path.dirname(neu_home), str(old_name))
            alt_db = os.path.join(alt_home, "fts5_memory", "memory.db")
            if not os.path.exists(alt_db) or os.path.exists(ziel):
                return
            os.makedirs(os.path.dirname(ziel), exist_ok=True)
            for suffix in ("", "-wal", "-shm"):
                quelle = alt_db + suffix
                if os.path.exists(quelle):
                    os.replace(quelle, ziel + suffix)
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory on_profile_renamed: %s", exc)

    def on_session_switch(self, new_session_id: str, *, parent_session_id: str = "",
                          reset: bool = False, rewound: bool = False, **kwargs) -> None:
        """Session-ID rebinden; der Treffer-Zaehler darf nicht von der alten Session stammen."""
        self._session_id = new_session_id or ""
        self._last_hits = 0

    @staticmethod
    def _text_arg(args: dict[str, Any], key: str) -> str:
        """String-Argument oder ``''``; alles andere ist ein Aufruffehler (R21-29).

        ``str(args.get(...) or '')`` schrieb ``"['alpha', 'beta']"`` bzw. ``"{'k': 'v'}"``
        in den Index. Der Wert ist danach ueber den exakten Filter unerreichbar und
        erscheint als Pseudowert in ``stats.by_source``.
        """
        wert = args.get(key)
        if wert is None:
            return ""
        if not isinstance(wert, str):
            raise ValueError(f"{key} muss ein String sein, bekam {type(wert).__name__}")
        return wert

    def _darf_schreiben(self) -> bool:
        """R21-32: Schreib-Hooks nur im Primaerkontext (Vertrag von memory_provider).

        Subagenten, Cron-Laeufe und Flush-Hooks haben eigene Sessions und wuerden sonst
        ihre Zwischenstaende dauerhaft in den gemeinsamen Index schreiben.
        """
        return getattr(self, "_agent_context", "primary") in ("", "primary")

    def on_delegation(self, task: str, result: str, *, child_session_id: str = "",
                      **kwargs) -> None:
        """Ergebnis einer Delegation in den Store schreiben.

        Das Wissen eines Subagenten ist nach dem Turn weg — hier landet es im Index
        (``source="manual"``, damit der Reindex es nicht als verwaiste Quelldatei loescht).
        Gekuerzt auf MAX_DELEGATION_CHARS und an Zeilengrenzen gestueckelt.
        """
        text = (result or "").strip()
        if not text or not self._darf_schreiben():
            return
        try:
            origin = f"{DELEGATION_ORIGIN}:{child_session_id or 'unbekannt'}"
            kopf = f"Delegation: {(task or '').strip()[:200]}"
            bloecke = _chunk_text(text[:MAX_DELEGATION_CHARS], 1200)
            store = None
            for i, block in enumerate(bloecke):
                inhalt = f"{kopf}\n\n{block}" if i == 0 else block
                payload = {"action": "auto_add", "content": inhalt, "source": "manual",
                           "scope": "delegation", "origin": origin, "skill": ""}
                if not _hook_gate(f"delegation -> fts5 memory: {kopf}", payload,
                                  origin="hook:on_delegation"):
                    continue
                if store is None:
                    store = self._store_instance()
                store.add(inhalt, source="manual", origin=origin,
                          scope="delegation", skill="")
        except Exception as exc:  # pragma: no cover - Hooks duerfen den Turn nie brechen
            logger.debug("fts5_memory on_delegation: %s", exc)

    # Checkpoint API v2: was hier erfolgreich zurueckkehrt, ist DURABEL im Store.
    pre_compress_checkpoint_api_version = 2

    def on_pre_compress(self, messages: list[dict[str, Any]], *,
                        require_checkpoint: bool = False, **kwargs) -> str:
        """Bezeichner aus dem Transcript retten, bevor es verdichtet wird (API v2).

        Hermes reicht v2-Providern die normalisierten ``evidence_messages`` (nur
        user/assistant-Prosa, ohne Tool-Rows/Summaries) als ``messages`` herein.
        Jeder Fehler wirft: mit ``require_checkpoint`` (gesetzt von
        ``compression.checkpoint_required``) behaelt der Host das unkomprimierte
        Transcript, ohne Flag loggt er den Fehler nur. Ein Rueckgabewert "" heisst
        damit: Bezeichner sind durabel gespeichert — bzw. bei aktivem
        memory.write_approval durabel als Pending-Record vorgemerkt.

        Rueckgabe bleibt leer: der Hook-Text landet im Summary-Prompt und kostet dort
        Tokens. Die Fakten stehen stattdessen im Index (``source="manual"``,
        ``origin="session:<id>"``).
        """
        fakten = _extract_identifiers(_messages_text(messages))
        if not fakten or not self._darf_schreiben():
            return ""
        inhalt = "Session-Bezeichner vor Kompression: " + ", ".join(fakten)
        origin = f"{SESSION_ORIGIN}:{self._session_id or 'unbekannt'}"
        payload = {"action": "auto_add", "content": inhalt, "source": "manual",
                   "scope": "session", "origin": origin, "skill": ""}
        if not _hook_gate("session identifiers before compression", payload,
                          origin="hook:on_pre_compress"):
            # Gestaged (write_approval) ODER Staging fehlgeschlagen. Ein required
            # Checkpoint darf nie "ok" melden, wenn weder Store noch Pending den Fakt hat.
            if require_checkpoint and _pending_duplicate(payload) is None:
                raise RuntimeError("fts5_memory: Checkpoint weder gespeichert noch vorgemerkt")
            return ""
        self._store_instance().add(inhalt, source="manual", origin=origin,
                                   scope="session", skill="")
        logger.debug("fts5_memory on_pre_compress: Checkpoint gespeichert (%s)",
                     "required" if require_checkpoint else "best-effort")
        return ""

    def on_session_end(self, messages: list[dict[str, Any]]) -> None:
        """Bezeichner am Session-Ende retten.

        ``on_pre_compress`` greift nur, wenn tatsaechlich verdichtet wird; kurze Sessions
        enden ohne Kompression. Dieselbe Extraktion, eigener Text — Wiederholungen faengt
        der Hash-Dedupe (UNIQUE(hash, origin)) ab.
        """
        try:
            fakten = _extract_identifiers(_messages_text(messages))
            if fakten and self._darf_schreiben():
                inhalt = "Session-Bezeichner am Ende: " + ", ".join(fakten)
                origin = f"{SESSION_ORIGIN}:{self._session_id or 'unbekannt'}"
                payload = {"action": "auto_add", "content": inhalt, "source": "manual",
                           "scope": "session", "origin": origin, "skill": ""}
                if _hook_gate("session identifiers at session end", payload,
                              origin="hook:on_session_end"):
                    self._store_instance().add(inhalt, source="manual", origin=origin,
                                               scope="session", skill="")
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory on_session_end: %s", exc)

    def identity_signature(self) -> dict[str, Any]:
        return {"provider": "fts5_memory", "version": PLUGIN_VERSION, "indicator": INDICATOR}

    def shutdown(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    def backup_paths(self) -> list[str]:
        """Alle Dateien des Stores, damit `hermes backup` sie mitschreibt.

        Bewusst ohne initialize(): Pfade kommen aus den Settings (dbPath), die
        Dateien muessen nicht existieren. Ohne diesen Hook lag der komplette
        FTS5-Bestand ausserhalb jedes Backups.

        Im WAL-Modus (``PRAGMA journal_mode=WAL`` in ``Store._connect``) liegen
        committete Transaktionen bis zum naechsten Checkpoint in ``-wal``. Ein
        Backup nur der Hauptdatei enthaelt sie nicht — bei einem frisch
        angelegten Store fehlt darin sogar die Tabelle ``entries``. ``-shm`` ist
        nur der Shared-Memory-Index und wird von SQLite neu aufgebaut, gehoert
        aber zur Dateifamilie.

        Gemeldet wird nur, was ausserhalb ``HERMES_HOME`` liegt: ``hermes backup``
        laeuft ohnehin ueber das ganze Home (``_iter_backup_files``), eine zusaetzliche
        Deklaration legte die Datei als ``_external/<rel>`` ein zweites Mal ab — und
        bei ``profileIsolation: true`` zeigte sie auf den gemeinsamen Default-Store
        statt auf die Profil-DB, weil ``initialize()`` hier bewusst nicht laeuft.
        """
        path = os.path.abspath(os.path.expanduser(
            str(self._settings.get("dbPath") or DEFAULT_DB)))
        home = _hermes_home()
        if path == home or path.startswith(home + os.sep):
            logger.debug("fts5_memory backup_paths: %s liegt in HERMES_HOME und wird "
                         "vom normalen Home-Backup erfasst", path)
            return []
        pfade = [path]
        for suffix in ("-wal", "-shm"):
            if os.path.exists(path + suffix):
                pfade.append(path + suffix)
        return pfade

    # ------------------------------------------------------------- Prompt-Teil
    def system_prompt_block(self) -> str:
        """Bewusst klein: wird beim Bau des System-Prompts einmal je Session gerufen."""
        fehler = ""
        total = 0
        try:
            store = self._store_instance()
        except Exception as exc:
            store = None
            fehler = f"{type(exc).__name__}: {exc}"
        if store is not None:
            try:
                # R26-B16: "suchbar" sind nur die gueltigen Zeilen. `entries` zaehlt die
                # geschlossenen Fassungen mit (live 29.367 statt 27.091) — der Prompt
                # versprach mehr, als die Suche hergibt.
                total = store.stats()["valid"]
            except Exception as exc:
                # R16-09: Frueher setzte dieser Zweig `store = None`; danach griff
                # `if not total: return ""` und der GESTOERT-Zweig darunter war
                # unerreichbar. Ein Diagnosefehler ist kein leerer Store.
                fehler = f"{type(exc).__name__}: {exc}"
        if self._store_fehler:
            return (f"FTS5-Memory AUSGEFALLEN ({self._store_fehler}). Es wird nichts "
                    f"gesucht — Fakten anders pruefen.")
        if fehler:
            return (f"FTS5-Memory GESTOERT ({fehler}). Treffer der Suche sind "
                    f"unzuverlaessig — Fakten anders pruefen.")
        if store is not None and store.last_error:
            # Ein gestoerter Index ist kein "nichts gespeichert". Ohne diesen Hinweis sieht
            # eine leere Suche fuer den Agenten aus wie "dazu ist nichts bekannt" — er raet
            # dann weiter, statt den Ausfall zu bemerken.
            return (f"FTS5-Memory GESTOERT ({store.last_error}). Treffer der Suche sind "
                    f"unzuverlaessig — Fakten anders pruefen.")
        if not total:
            return ""
        return (f"FTS5-Memory aktiv ({total} suchbare Eintraege). Fuer exakte Fakten (Ports, "
                f"Pfade, Unit-Namen, Regeln) fts5_memory_search nutzen — schneller und "
                f"verlaesslicher als Raten.")

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """BM25-Suche mit hartem Budget. Leerer String = kein Kontext, keine Tokens."""
        # 0.1.65: Latenz fuer query_log.ms (Audit 2026-12-23)
        t0 = time.perf_counter()
        # 0.1.66: Rohanfrage VOR der Bereinigung — query_log.chars_in macht den Effekt
        # der Normalizer-/Follow-up-Gates messbar (Skip-Zeilen tragen den Grund).
        roh = (query or "").strip()

        def _skip(channel: str, reason: str) -> None:
            """Skip-Zeile fuer die Gate-Quote: 0 Treffer, Input-Laenge, Grund."""
            if not (self._settings.get("queryLog", True)
                    and not self._settings.get("readOnly")):
                return
            try:
                self._store_instance().log_query(
                    roh, 0, 0.0, channel=channel,
                    session_id=session_id or self._session_id,
                    ms=(time.perf_counter() - t0) * 1000.0,
                    chars_in=len(roh), skip_reason=reason)
            except Exception as exc:  # pragma: no cover - Log darf den Turn nie brechen
                logger.debug("fts5_memory log_query: %s", exc)

        if not self._settings.get("enabled", True):
            self._last_hits = 0   # recall_status darf keinen alten Stand weiterzeigen
            return ""
        # Alle Settings-Konvertierungen in EINEM try: vorher standen prefetchTokens und
        # minScore ausserhalb, ein YAML-Wert wie "400 Tokens" warf damit ValueError in
        # jedem Turn — entgegen dem Vertrag "Hooks duerfen den Turn nie brechen".
        # R16-07: Vorgabe VOR dem try, damit der Ausfall-Banner auch dann ein Budget
        # hat, wenn schon die erste Konvertierung scheitert.
        budget_tokens = int(DEFAULTS["prefetchTokens"])
        try:
            budget_tokens = int(self._settings.get("prefetchTokens", DEFAULTS["prefetchTokens"]))
            limit = int(self._settings.get("maxHits", DEFAULTS["maxHits"])
                        or DEFAULTS["maxHits"])
            min_score = float(self._settings.get("minScore", 0.0) or 0.0)
            snippet = int(self._settings.get("snippetChars", DEFAULTS["snippetChars"]))
        except (TypeError, ValueError, ArithmeticError) as exc:
            logger.warning("fts5_memory: prefetch-Settings unbrauchbar (%s) — Defaults", exc)
            budget_tokens = int(DEFAULTS["prefetchTokens"])
            limit, min_score = 4, 0.0
            snippet = int(DEFAULTS["snippetChars"])
        if budget_tokens <= 0:
            self._last_hits = 0
            return ""
        try:
            # Antworttyp-Regel (0.1.6): die Frage nach einem Port oder einer systemd-Unit
            # wird mit einem groesseren Pool beantwortet und dann umsortiert, damit Chunks
            # mit Zahl bzw. `.service` im Block stehen. Kostet 0 Tokens, nur etwas SQLite-
            # Arbeit — gemessen +2 Fragen ohne Verlust (88er-Gold-Set).
            # Reihenfolge ist bindend: normalisieren VOR answer_type(). Sonst kippt die
            # Antworttyp-Regel auf Praeambel-Woerter — steht "systemd unit" im Cron-Text,
            # wird aus einer Port-Frage eine Unit-Frage und der Pool nach .service
            # umsortiert (gemessen). Ein leerer Rest heisst: reine System-Nachricht.
            normalisiert = False
            if self._settings.get("queryNormalize", True):
                sauber = normalize_query(query)
                normalisiert = bool(sauber) and sauber != (query or "").strip()
                if not sauber:
                    _skip("prefetch+skip:norm", "norm_empty")
                    self._last_hits = 0
                    return ""
                query = sauber
            if is_followup_only(query):
                _skip("prefetch+skip:followup", "followup")
                self._last_hits = 0
                return ""
            if not build_match_query(query):
                # 0.1.66: 'C++' o.ae. — kein suchbarer Term, der MATCH-Ausdruck waere
                # leer. Eigene Skip-Zeile statt eines Schein-Misses im Report.
                _skip("prefetch+skip:no_terms", "no_terms")
                self._last_hits = 0
                return ""
            kind = answer_type(query) if self._settings.get("answerTypeBoost", True) else ""
            allowed = _erlaubte_quellen(self._settings.get("includeSources"))
            exclude = _ausschluss_praefixe(self._settings.get(
                "prefetchExcludeOrigins", DEFAULTS["prefetchExcludeOrigins"]))
            # Der Quellenfilter wird NACH der Suche angewendet. Ohne groesseren Pool waeren
            # die besten `limit` Treffer fremder Quellen und die Antwort leer, obwohl
            # passende Eintraege existieren (gemessen: 4x memory + 3x skill, maxHits=4,
            # includeSources="skill" -> prefetch "").
            # 0.1.65 (T4, Audit 2026-12-23): kind=unit braucht einen tieferen Pool —
            # die Unit-Namen-Treffer stehen bei "Dovecot/IMAP" auf Rang 30/37, limit*3=12
            # schnitt sie ab, bevor prefer_answer_type sie nach vorn holen konnte.
            pool = limit * 10 if kind else limit
            if allowed:
                pool = max(pool, limit * 8)
            if exclude:
                # 0.1.71: dieselbe Falle wie bei includeSources — sind die besten
                # `limit` Treffer Log-Origins, bliebe der Block leer, obwohl Fakten
                # tiefer stehen.
                pool = max(pool, limit * 8)
            store = self._store_instance()
            hits = store.search(query, limit=pool)
            if kind:
                hits = prefer_answer_type(kind, hits, query)
        except Exception as exc:
            logger.debug("fts5_memory prefetch: %s", exc)
            self._last_hits = 0
            # R16-07: Auch ein Fehler aus dem LAZY Connect (readOnly auf fehlender,
            # kaputter oder gesperrter DB) muss sichtbar sein. _store_fehler wird nur
            # gesetzt, wenn schon der Konstruktor wirft; der haeufigere Fall entsteht
            # erst bei search(). Vorher lief der Turn ohne Recall und ohne Hinweis,
            # is_available() blieb True.
            grund = str(self._store_fehler or f"{type(exc).__name__}: {exc}")
            grund = grund.replace(os.path.expanduser("~"), "~")
            rahmen = ("<fts5-memory>GEDAECHTNIS AUSGEFALLEN: {g} — es wird nichts "
                      "gesucht. Fakten anders pruefen.</fts5-memory>")
            # R16-08/R17-03: derselbe Deckel fuer BEIDE Ausfall-Banner.
            return self._banner(rahmen, grund, budget_tokens,
                                "<fts5-memory>GEDAECHTNIS AUSGEFALLEN</fts5-memory>")
        if store.last_error:
            # Gestoerter Index: eine leere Trefferliste heisst hier NICHT "nichts gespeichert".
            # Der Hinweis kostet ~25 Tokens und verhindert, dass der Agent auf einer
            # ausgefallenen Suche weiterraet. Bewusst ohne Miss-Log-Eintrag: ein Ausfall ist
            # keine unbeantwortete Frage und wuerde das Gold-Set verfaelschen.
            self._last_hits = 0
            # R17-03: Der Deckel aus R16-08 stand nur im except-Zweig — und der ist bei
            # gesetztem last_error unerreichbar. Genau dieser Zweig feuerte gemessen mit
            # 169 Zeichen bei einem Budget von 40.
            return self._banner(
                "<fts5-memory>SUCHINDEX-FEHLER: {g} — die Suche ist ausgefallen, "
                "nicht leer.</fts5-memory>",
                str(store.last_error), budget_tokens,
                "<fts5-memory>SUCHINDEX-FEHLER</fts5-memory>")
        # Quellenfilter VOR minScore: sonst normiert minScore gegen einen Treffer, den
        # der Filter im naechsten Schritt wegwirft. Gemessen: 2x memory (bester bm25) +
        # 2x skill, includeSources="skill" -> 98 Zeichen, mit minScore=0.7 zusaetzlich
        # -> 0 Zeichen, weil die skill-Treffer unter 50 % des memory-Scores lagen (R6-5).
        # Die beiden R5-Fixes (Filter, relative Schwelle) neutralisierten sich damit.
        if allowed:
            # R21-30: allowed ist kleingeschrieben (search vergleicht ebenfalls so). Hier
            # wurde direkt verglichen — ein Eintrag mit source='Skill' war im Tool
            # sichtbar, im automatisch injizierten Kontext aber unsichtbar.
            hits = [h for h in hits if (h.get("source") or "").lower() in allowed]
        if exclude:
            # 0.1.71: Log-Origins (Session-Bezeichner-Listen, Delegations-Reports,
            # plan_follow-States) sind Suchrauschen fuer den Prefetch — 27 % der Treffer
            # im Replay, nie eine Antwort. Vor minScore, damit die relative Schwelle
            # gegen echte Treffer normiert. Die Tool-Suche filtert bewusst NICHT.
            hits = [h for h in hits if not _origin_ausgeschlossen(h.get("origin"), exclude)]
        # minScore ist RELATIV zum besten Treffer (0..1): bm25 liefert Rohwerte um 1e-6,
        # ein absoluter Schwellwert wie 1.0 war damit unerreichbar und schaltete den
        # Recall komplett ab (gemessen: 0.001 -> 0 Treffer, 0.0 -> 184 Zeichen).
        # 0 laesst alles durch, 1.0 nur den besten Treffer.
        if min_score > 0 and hits:
            bester = min(h["score"] for h in hits)   # bm25: negativer = besser
            if bester:
                hits = [h for h in hits if (h["score"] / bester) >= min_score]
        hits = hits[:limit]
        # Kein Early-Return bei 0 Treffern: der Miss ist der wichtigste Eintrag im
        # Log, aus ihm waechst das Gold-Set. Die Schleife unten laeuft dann leer,
        # `gezeigt` bleibt 0 und wird trotzdem geloggt.
        schluss = "</fts5-memory>"
        # Die Schliesszeile und der Zeilenumbruch davor kosten auch Zeichen
        # (gemessen: Budget 40 -> 50 Zeichen im Block).
        budget_chars = budget_tokens * 4 - len(schluss) - 1
        try:
            terms = query_terms(query)
        except Exception:  # pragma: no cover - defensiv
            terms = []
        # Fenster-Anker: "coverage" zaehlt Terme (alt), "seltenheit" gewichtet nach
        # Seltenheit im Kandidaten-Set — dann gewinnt der Bezeichner gegen Fuellwoerter.
        anchor = str(self._settings.get("snippetAnchor")
                     or os.environ.get("FTS5_SNIPPET_ANCHOR") or "coverage")
        gewichte = term_seltenheit(hits, terms) if anchor == "seltenheit" else {}
        # Der Antworttyp lenkt das Fenster: bei einer Unit-Frage muss das Snippet den
        # .service-Namen zeigen, nicht die Stelle mit den meisten Fuellwoertern.
        muster = (_antwort_muster(kind)
                  if self._settings.get("answerTypeAnchor", True) else None)
        lines, gezeigt = ["<fts5-memory>"], 0
        used = len("<fts5-memory>") + 1
        for hit in hits:
            # Label bewusst aus scope/source, NICHT aus skill: der Skill-Name ist laenger
            # ("ivory-green" statt "references") und kostet im 400-Token-Budget messbar
            # Recall (86,7 % -> 84,4 %). Im Tool-Output steht skill weiterhin drin.
            label = hit.get("scope") or hit.get("source") or "memory"
            line = f"- [{label}] {_snippet(hit['content'], snippet, terms, gewichte or None, muster)}"
            rest = budget_chars - used - 1
            if len(line) > rest:
                # Der erste Treffer wird gekuerzt statt verworfen: sonst ist die Antwort
                # leer, obwohl ein Fakt da ist (gemessen: prefetchTokens=100 -> '').
                # Ab dem zweiten Treffer gilt das Budget hart.
                # R26-B6: Der Fallback hing an `rest > 60`. Bei prefetchTokens 21/22
                # (rest = 53/57) passte damit KEINE Kurzzeile, obwohl eine hineinpasst —
                # der Block blieb leer trotz Treffern. Jetzt ab 8 Zeichen.
                # R26-B18: an der Wortgrenze kuerzen statt mitten im Token (gemessen:
                # "…Unit ivory-shop.serv…", "Pfa…").
                if not gezeigt and rest >= 8:
                    kandidat = line[:rest - 1]
                    schnitt = kandidat.rfind(" ")
                    if schnitt > len(kandidat) // 2:
                        kandidat = kandidat[:schnitt]
                    lines.append(kandidat + "…")
                    used += len(lines[-1]) + 1
                    gezeigt = 1
                break
            lines.append(line)
            used += len(line) + 1
            gezeigt += 1
        # Miss-Log NACH allen Kuerzungen — auch dem Token-Budget. Vorher stand es
        # davor und zaehlte Treffer, die nie im Kontext ankamen (gemessen: Log 4,
        # Block 2). Aus dieser Statistik wird das Gold-Set gebaut.
        if self._settings.get("queryLog", True) and not self._settings.get("readOnly"):
            # R26-B12: Ein readOnly-Store kann nicht protokollieren — der INSERT scheiterte
            # still (logger.debug) und niemand sah, dass das Miss-Log aus ist. Jetzt wird
            # gar nicht erst geschrieben und der Zustand ist an der Config ablesbar
            # (queryLog=true bei readOnly=true ergibt keinen Eintrag).
            try:
                _out_text = "\n".join(lines + ([schluss] if gezeigt else []))
                store.log_query(query, gezeigt,
                                hits[0]["score"] if gezeigt else 0.0,
                                # "+norm" trennt bereinigte von rohen Anfragen: sonst ist
                                # die Statistik ab dem Einbau nicht mehr vergleichbar.
                                channel="prefetch+norm" if normalisiert else "prefetch",
                                session_id=session_id or self._session_id,
                                ms=(time.perf_counter() - t0) * 1000.0,
                                chars_out=len(_out_text),
                                tokens_out=len(_out_text) // 4,
                                chars_in=len(roh), skip_reason="")
            except Exception as exc:  # pragma: no cover
                logger.debug("fts5_memory log_query: %s", exc)
        if not gezeigt:
            self._last_hits = 0
            return ""
        lines.append(schluss)
        self._last_hits = gezeigt
        return "\n".join(lines)

    def recall_status(self):
        try:
            from agent.memory_provider import RecallStatus
        except Exception:  # pragma: no cover
            return None
        if not self._last_hits:
            return None
        return RecallStatus(provider_label=INDICATOR, count=self._last_hits, glyph="⌕")

    def sync_turn(self, *args, **kwargs) -> None:
        """Bewusst leer: Turn-Texte sind Rauschen. Persistenz laeuft ueber on_memory_write
        oder das Tool fts5_memory_add."""
        self._turns += 1

    def on_memory_write(self, action: str, target: str, content: str,
                        metadata: Optional[dict[str, Any]] = None) -> None:
        """Spiegelt Writes des built-in memory-Tools in den Index.

        Vertrag (agent/memory_provider.py): ``action`` ist ``add | replace | remove``.
        Ein memory-tool-patch kommt als ``replace`` mit dem vollstaendigen neuen Eintrag
        in ``content``; der alte steht in ``metadata["previous_content"]``.

        ``replace`` und ``remove`` MUESSEN den alten Eintrag loeschen, sonst stehen beide
        Fassungen im Index und das Gedaechtnis liefert widerspruechliche "exakte Fakten".

        Der Origin ist ``memory-tool`` und steht in ``Store.PROTECTED_ORIGINS``: diese
        Fakten haben keine Quelldatei und wuerden vom Reindex sonst geloescht.
        """
        try:
            if not self._darf_schreiben():
                # R21-32: Writes des memory-Tools aus Subagenten/Cron nicht spiegeln.
                return
            store = self._store_instance()
            scope = target or "memory"
            source = target or "memory"
            meta = metadata or {}
            previous = str(meta.get("previous_content") or meta.get("old_text") or "")

            if action == "add":
                if content and not store.has_file_twin(content):
                    store.add(content, source=source, origin=TOOL_ORIGIN, scope=scope)
                return

            # "patch" ist kein Vertragswert, wird aber wie "replace" behandelt, damit
            # aeltere Caller den alten Eintrag ebenfalls verlieren.
            if action in {"replace", "patch", "remove"}:
                removed = store.forget_content(previous, origin=TOOL_ORIGIN) if previous else 0
                if action != "remove" and content and not store.has_file_twin(content):
                    store.add(content, source=source, origin=TOOL_ORIGIN, scope=scope)
                if action != "remove" and not removed and previous:
                    logger.debug("fts5_memory on_memory_write: previous_content ohne Treffer "
                                 "(%d Zeichen), neue Fassung trotzdem gespiegelt", len(previous))
                return

            logger.debug("fts5_memory on_memory_write: unbekannte action %r ignoriert", action)
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory on_memory_write: %s", exc)

    # ------------------------------------------------------------------- Tools
    def get_tool_schemas(self) -> list[dict[str, Any]]:
        # Doku nennt den effektiven Default (Settings, sonst DEFAULTS) — der Wert, den
        # handle_tool_call tatsaechlich liefert (R9-4-Test); nicht das Modul-Literal.
        doku_limit = int(self._settings.get("maxHits", DEFAULTS["maxHits"])
                         or DEFAULTS["maxHits"])

        def schema(name: str, description: str, props: dict[str, Any],
                   required: list[str] | None = None) -> dict[str, Any]:
            return {"name": name, "description": description,
                    "parameters": {"type": "object", "properties": props,
                                   "required": required or []}}

        schemas = [
            schema("fts5_memory_search",
                   "Exakte Volltextsuche im lokalen FTS5-Memory (BM25). Nutze es fuer Ports, "
                   "Pfade, systemd-Unit-Namen, Regeln und fruehere Fakten statt zu raten.",
                   {"query": {"type": "string", "description": "Suchbegriffe, Freitext"},
                    "limit": {"type": "integer",
                              "description": f"Treffer (default {doku_limit}, "
                                             f"max {TOOL_LIMIT_MAX})"},
                    "scope": {"type": "string", "description": "optional: nur ein Scope"},
                    "skill": {"type": "string",
                              "description": "optional: nur ein Skill (auch dessen references)"},
                    "snippet": {"type": "integer",
                                "description": f"Zeichen pro Treffer (default "
                                               f"{DEFAULTS['snippetChars']}, 0 = voller Chunk)"},
                    "max_chars": {"type": "integer",
                                  "description": "Gesamtbudget der Antwort (default 6000 Zeichen)"}},
                   ["query"]),
            schema("fts5_memory_context",
                   "Laedt die Nachbar-Abschnitte eines Treffers (gleiche Datei, +-span). "
                   "Nutze es, wenn ein Treffer den Fakt nur anreisst oder Kontext fehlt.",
                   {"id": {"type": "integer", "description": "Treffer-ID aus der Suche"},
                    "span": {"type": "integer", "description": "Chunks davor/danach (1-5, default 1)"},
                    "snippet": {"type": "integer",
                                "description": f"Zeichen pro Chunk (default "
                                               f"{DEFAULTS['snippetChars']}, 0 = voller Chunk)"}},
                   ["id"]),
            schema("fts5_memory_add",
                   "Speichert einen Fakt idempotent im FTS5-Memory (Dedupe ueber Inhalts-Hash).",
                   {"content": {"type": "string", "description": "Der Fakt, ein bis drei Saetze"},
                    "scope": {"type": "string", "description": "optional: Thema/Skill (exakter Filter)"},
                    "skill": {"type": "string",
                              "description": "optional: Skill-Name; skill=... findet den Fakt "
                                             "auch aus references (scope filtert exakt)"},
                    "source": {"type": "string", "description": "manual|skill|reference|memory"}},
                   ["content"]),
            schema("fts5_memory_list",
                   "Listet die zuletzt gespeicherten Eintraege (chronologisch).",
                   {"limit": {"type": "integer",
                              "description": f"Anzahl (default 20, max {TOOL_LIMIT_MAX}; "
                                             f"0 = default)"},
                    "scope": {"type": "string", "description": "optional: nur ein Scope"},
                    "skill": {"type": "string",
                              "description": "optional: nur ein Skill (auch dessen references)"}}),
            schema("fts5_memory_forget",
                   "Loescht einen Eintrag per ID (siehe fts5_memory_search/list).",
                   {"id": {"type": "integer"}}, ["id"]),
            schema("fts5_memory_stats",
                   "Zeigt Anzahl, Quellen, Scopes und Dateigroesse des FTS5-Memory.", {}),
            schema("fts5_memory_doctor",
                   "Selbstdiagnose im laufenden Prozess: tote Datei-Handles auf memory.db*, "
                   "registrierte Verbindungen, WAL-Zustand. Fuer Fehlersuche bei "
                   "'disk I/O error'.", {}),
        ]
        # 0.1.70 (Plugin-Ökonomie): Das Pending-Tool kostet als eager Schema jeden Turn
        # (106,8 Tok/Turn gemessen), wird ohne aktives Gate aber nie aufgerufen (0 Calls in
        # 30 Tagen, memory.write_approval=false). Schema deshalb nur bei aktivem Gate.
        if _write_approval_aktiv():
            schemas.append(
                schema("fts5_memory_pending",
                       "Listet, genehmigt oder verwirft wartende FTS5-Memory-Schreibvorgaenge "
                       "(aktiv bei memory.write_approval).",
                       {"action": {"type": "string",
                                   "description": "list (default) | approve | reject"},
                        "id": {"type": "string",
                               "description": "Pending-ID (8 Hex-Zeichen) fuer approve/reject"}}),
            )
        return schemas

    @staticmethod
    def _banner(rahmen: str, grund: str, budget_tokens: int, kurz: str) -> str:
        """Ausfall-Banner in das Token-Budget zwingen (R16-08/R17-03).

        ``rahmen`` enthaelt ``{g}`` (drei Zeichen) fuer den Grund. Passt der Rahmen
        nicht ins Budget, bleibt nur die Kurzform — ein halber Satz ohne Ursache waere
        teurer als wertlos, die Kurzform nennt wenigstens die Art des Ausfalls.
        """
        budget = max(0, int(budget_tokens or 0)) * 4
        if budget <= 0:
            # R18-18: prefetchTokens=0 heisst AUS. Vorher schrieb der Ausfall trotzdem
            # die 50-Zeichen-Kurzform in den Turn.
            return ""
        rest = budget - (len(rahmen) - 3)
        if rest >= 8:
            return rahmen.format(g=grund[:rest])
        # Die Kurzform ist die Untergrenze — auch sie muss ins Budget passen.
        if len(kurz) <= budget:
            return kurz
        return kurz[: max(0, budget - 1)] + "…" if budget >= 8 else ""

    @staticmethod
    def _int_arg(args: dict[str, Any], key: str, default: int) -> int:
        """Optionale Integer-Parameter: fehlend UND explizit null heisst Default."""
        wert = args.get(key)
        if wert is None:
            return default
        # R17-06: bool ist in Python ein int — id=true loeschte Eintrag 1. 2.9 wurde
        # stillschweigend zu 2, inf liess int() mit rohem OverflowError platzen.
        if isinstance(wert, bool):
            raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}")
        if not isinstance(wert, (int, str)):
            # R18-21: Decimal/np.float32 sind keine Python-float; vorher truncierte int()
            # sie still. Jetzt gilt: ganzzahliger Wert ja, Bruchteil nein.
            try:
                if wert != int(wert):
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}") from None
        # Ein kaputter Typ ("keine-zahl") ist ein Fehler und soll als solcher ankommen,
        # kein stiller Default werden. Aber mit Parameter-Namen: vorher las der Aufrufer
        # "invalid literal for int() with base 10: 'abc'" (R13-05).
        try:
            zahl = int(wert)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{key} muss eine ganze Zahl sein, bekam {wert!r}") from None
        # R18-21: 10**400 ist ein int, aber kein SQLite-INTEGER — die Bindung warf eine
        # rohe OverflowError-Meldung statt eines Parameter-Fehlers.
        # R19-06: -2**63 ist der kleinste gueltige Wert; abs() lehnte ihn ab.
        if not (-2 ** 63 <= zahl <= 2 ** 63 - 1):
            raise ValueError(f"{key} liegt ausserhalb des SQLite-Bereichs, bekam {wert!r}")
        return zahl

    TOOL_NAMES = frozenset({
        "fts5_memory_search", "fts5_memory_context", "fts5_memory_add",
        "fts5_memory_list", "fts5_memory_forget", "fts5_memory_stats",
        "fts5_memory_doctor", "fts5_memory_pending"})

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs) -> str:
        if not isinstance(tool_name, str) or tool_name not in self.TOOL_NAMES:
            # R14-P3: Vorher wurde zuerst der Store angelegt. Ein unbekannter Name
            # meldete dann einen Store-Fehler ("database is locked") statt der
            # eigentlichen Ursache.
            return json.dumps({"error": f"unbekanntes Tool: {tool_name}"}, ensure_ascii=False)
        # R16-11: Ein None/Liste/String als args loeste AttributeError aus und lieferte
        # "'NoneType' object has no attribute 'get'" als Nutzerfehlertext.
        if not isinstance(args, dict):
            return json.dumps({"error": "args muss ein JSON-Objekt sein"},
                              ensure_ascii=False)
        # R13-03: str(None) == "None" suchte nach dem Wort "None" und lieferte plausible
        # falsche Treffer. R19-17: Die Pruefung steht VOR dem Store-Aufbau — sonst meldet
        # eine kaputte DB "unable to open database file" statt des Argumentfehlers.
        if tool_name == "fts5_memory_search" and not isinstance(args.get("query"), str):
            return json.dumps({"results": [], "error": "query muss ein String sein"},
                              ensure_ascii=False)
        try:
            store = self._store_instance()
            if tool_name == "fts5_memory_search":
                t_start = time.perf_counter()  # 0.1.65: query_log.ms
                query = args["query"]
                # 0.1.66: Rohanfrage vor der Bereinigung (query_log.chars_in)
                roh = query.strip()
                # Dieselbe Bereinigung wie im prefetch-Pfad: ein Agent, der einen
                # System-Block zitiert, sucht sonst mit 30 statt 3 Termen.
                normalisiert = False

                def _log(n_treffer: int, score: float, text: str = "",
                         channel: str = "", skip_reason: str = "") -> None:
                    """Loggt, was im Kontext ankommt — nicht, was die Suche gefunden hat.

                    0.1.66: chars_in = Rohanfrage vor der Bereinigung; Skip-Zeilen
                    ('tool+skip:norm', 'tool+skip:empty') tragen den Grund in skip_reason.
                    """
                    if not self._settings.get("queryLog", True):
                        return
                    try:
                        store.log_query(
                            query, n_treffer, score,
                            channel=channel or ("tool+norm" if normalisiert else "tool"),
                            session_id=self._session_id,
                            ms=(time.perf_counter() - t_start) * 1000.0,
                            chars_out=len(text), tokens_out=len(text) // 4,
                            chars_in=len(roh), skip_reason=skip_reason)
                    except Exception as exc:  # pragma: no cover
                        logger.debug("fts5_memory log_query: %s", exc)

                if self._settings.get("queryNormalize", True):
                    sauber = normalize_query(query)
                    normalisiert = bool(sauber) and sauber != query.strip()
                    if not sauber:
                        # R16-10: Leere Anfrage, zu kurze Anfrage und System-Block sind
                        # drei verschiedene Ursachen. Vorher hiess jede nicht-leere
                        # Anfrage unter MIN_QUERY_CHARS "System-Block" — auch 'IP'.
                        rest = query.strip()
                        if not rest:
                            hinweis = "query ist leer"
                        elif len(rest) < MIN_QUERY_CHARS:
                            hinweis = (f"Anfrage zu kurz (mindestens {MIN_QUERY_CHARS} "
                                       f"Zeichen)")
                        else:
                            hinweis = "Anfrage bestand nur aus einem System-Block"
                        if roh:
                            # 0.1.66: auch der leere Bereinigungs-Rest ist eine
                            # Gate-Messung, kein stiller Return (query-Log zaehlt
                            # sonst nur die durchgelassenen Aufrufe).
                            _log(0, 0.0, channel="tool+skip:norm", skip_reason="norm_empty")
                        return json.dumps({"results": [], "hint": hinweis},
                                          ensure_ascii=False)
                    query = sauber
                # R27-B17: 'C++' oder 'R' bestehen nur aus Termen unter MIN_TOKEN; der
                # MATCH-Ausdruck bleibt leer und die Antwort lautete "kein Treffer",
                # obwohl nie gesucht wurde. Eigener Hinweis statt falscher Auskunft.
                if not build_match_query(query):
                    # 0.1.66: ohne diese Zeile waren genau diese Aufrufe unsichtbar
                    # (weder Treffer noch Miss im Log).
                    _log(0, 0.0, channel="tool+skip:empty", skip_reason="no_terms")
                    return json.dumps(
                        {"results": [],
                         "hint": "keine suchbaren Begriffe — Terme brauchen mindestens "
                                 "2 Zeichen (Symbole wie 'C++' fallen weg)"},
                        ensure_ascii=False)
                # Obergrenze: ohne sie zieht limit=100000 den ganzen Index in den Kontext
                # (gemessen: 300 Eintraege -> 41.715 Zeichen, Default-Budget ist 6000).
                standard_limit = int(self._settings.get("maxHits", DEFAULTS["maxHits"])
                                     or DEFAULTS["maxHits"])
                limit = self._int_arg(args, "limit", standard_limit)
                # R13-07: limit=0 meint "Default", nicht "genau ein Treffer".
                limit = standard_limit if limit <= 0 else min(limit, TOOL_LIMIT_MAX)
                # R19-12: Dieselbe Quellenfreigabe wie im prefetch. Vorher lieferte das
                # Tool alle Quellen, auch wenn includeSources etwas anderes sagte — wer
                # die Freigabe als Scope-Grenze versteht, konnte sie hier umgehen.
                allowed = _erlaubte_quellen(self._settings.get("includeSources"))
                pool = limit * 8 if allowed else limit
                hits = store.search(query,
                                    limit=pool,
                                    scope=self._text_arg(args, "scope"),
                                    skill=self._text_arg(args, "skill"))
                if allowed:
                    hits = [h for h in hits
                            if (h.get("source") or "").lower() in allowed][:limit]
                if not hits:
                    _log(0, 0.0)
                    hinweis = "kein Treffer"
                    if store.last_error:
                        hinweis = (f"SUCHINDEX-FEHLER: {store.last_error} — die Suche ist "
                                   f"ausgefallen, nicht leer")
                    return json.dumps({"results": [], "hint": hinweis}, ensure_ascii=False)
                # Budget auch fuer das Tool: ein Volltext-Chunk kann bis 9.000 Zeichen haben,
                # zehn Treffer waeren ~2.400 Tokens. Default: 400 Zeichen pro Treffer (Fenster
                # an der term-dichtesten Stelle) und 6.000 Zeichen fuer die ganze Antwort.
                terms = query_terms(query)
                # R13-07: negativ ist kein eigener Modus — dokumentiert ist "0 = voller Chunk".
                # R14-P3: `or 400` machte aus dem konfigurierten 0 (= voller Chunk)
                # wieder 400. Nur ein FEHLENDER Wert ist der Default.
                cfg_snippet = self._settings.get("snippetChars")
                snippet_chars = max(0, self._int_arg(
                    args, "snippet",
                    DEFAULTS["snippetChars"] if cfg_snippet is None else int(cfg_snippet)))
                budget_max = max(1, int(self._settings.get("toolMaxChars", 6000) or 6000))
                # max_chars ist eine Obergrenze, keine Freikarte: gemessen lieferte
                # max_chars=1e9 den kompletten Index in einem Ergebnis.
                # Die Untergrenze 200 gilt nur, solange sie die Konfiguration nicht
                # ueberschreibt: toolMaxChars=100 ergab vorher eine Antwort mit 191
                # Zeichen, weil max(200, min(100, 100)) = 200 war (R6-8).
                gewuenscht = self._int_arg(args, "max_chars", budget_max)
                if "max_chars" in args and args.get("max_chars") is not None:
                    # R14-P3: eine ausdrueckliche Angabe wird respektiert. Vorher zog
                    # die Untergrenze 200 auch max_chars=50 auf 200 hoch — der Agent
                    # bekam vier mal so viel, wie er angefordert hatte.
                    budget = max(1, min(gewuenscht, budget_max))
                else:
                    budget = max(min(200, budget_max), min(gewuenscht, budget_max))
                results: list[dict[str, Any]] = []
                for hit in hits:
                    text = (_snippet(hit["content"], snippet_chars, terms)
                            if snippet_chars > 0 else hit["content"])
                    results.append({"id": hit["id"], "score": round(hit["score"], 3),
                                    "scope": hit["scope"], "skill": hit.get("skill", ""),
                                    "source": hit["source"], "content": text})
                # Gedeckelt wird am FERTIGEN Payload, nicht am einzelnen Treffer: der
                # Wrapper ({"results":…,"chars":…,"omitted":…}) kostet selbst Zeichen.
                # Mit der alten Schaetzung "len(text) + 120" lieferte die Antwort 642
                # Zeichen bei Budget 600 und 523 bei Budget 300, wenn der skill-Name
                # lang war (R9-3, gemessen).
                stand = {"n": 0, "chars": 0}

                def bau_search(es: list[dict[str, Any]]) -> str:
                    stand["n"] = len(es)
                    stand["chars"] = sum(len(e.get("content", "")) for e in es)
                    payload: dict[str, Any] = {
                        "results": es, "chars": stand["chars"],
                        "omitted": max(0, len(hits) - len(es))}
                    if store.last_error:
                        payload["warnung"] = f"SUCHINDEX-FEHLER: {store.last_error}"
                    return json.dumps(payload, ensure_ascii=False)

                ausgabe = _kuerze_json(results, bau_search, budget, behalte_ersten=True)
                # Erst hier loggen: gemeint ist, was ausgeliefert wurde, nicht was die Suche
                # fand. Vorher standen 6 im Log bei 2 Ergebnissen im Kontext (Prefetch macht
                # das seit 0.1.9 genauso) — das Miss-Log ist die Quelle fuer neue Gold-Fragen.
                _log(stand["n"],
                     min((r["score"] for r in results[:stand["n"]]), default=0.0),
                     ausgabe)
                return ausgabe

            if tool_name == "fts5_memory_context":
                entry_id = self._int_arg(args, "id", 0)
                if not entry_id:
                    return json.dumps({"error": "id fehlt"}, ensure_ascii=False)
                span = max(1, min(self._int_arg(args, "span", 1), 5))
                cfg_snippet = self._settings.get("snippetChars")
                snippet_chars = self._int_arg(
                    args, "snippet",
                    DEFAULTS["snippetChars"] if cfg_snippet is None else int(cfg_snippet))
                # span=5 x snippet=0 lieferte 6 Volltexte = 54.518 Zeichen (R6-9).
                snippet_chars = max(0, min(snippet_chars, 4000))
                selbst = store.get(entry_id)

                def pack(row: dict[str, Any]) -> dict[str, Any]:
                    text = (row["content"] if snippet_chars <= 0
                            else _snippet(row["content"], snippet_chars, []))
                    return {"id": row["id"], "content": text,
                            "source": row.get("source", ""), "scope": row.get("scope", ""),
                            "skill": row.get("skill", "")}

                nachbarn = store.neighbors(entry_id, span)
                if selbst is None:
                    return json.dumps({"error": f"kein Eintrag mit id {entry_id}"},
                                      ensure_ascii=False)
                budget_max = max(1, int(self._settings.get("toolMaxChars", 6000) or 6000))
                ausgabe = [pack(selbst)] + [pack(n) for n in nachbarn]
                # Der JSON-Rahmen (parent/neighbors/origin + 5 Felder je Eintrag,
                # ~91 Zeichen) wurde vorher nicht mitgezaehlt: bei snippet=0 lieferte
                # context 6.995 Zeichen bei Budget 6.000.
                budget_texte = max(1, budget_max - 45 - 91 * len(ausgabe))
                texte = _budget_texte([e["content"] for e in ausgabe], budget_texte)
                # _budget_texte darf Texte wegfallen lassen; ohne diesen Schnitt blieben
                # sie mit vollem Text stehen und das Budget war wieder offen.
                ausgabe = ausgabe[:len(texte)]
                for eintrag, text in zip(ausgabe, texte):
                    eintrag["content"] = text

                # R14-08: Sammeltopf-Origins haben keine Dokumentreihenfolge. Dann gibt
                # es keine Nachbarn — und das wird gesagt, statt eine leere Liste als
                # "Dokumentende" missverstehen zu lassen.
                origin_selbst = selbst.get("origin", "")
                # R16-12: Ein LEERER Origin ist genauso wenig ein Dokument wie ein
                # Sammeltopf; ohne diese Bedingung fiel der Hinweis weg und die leere
                # Nachbarliste las sich wie ein Dokumentende.
                kein_dokument = (not origin_selbst
                                 or store.ist_sammeltopf(origin_selbst))

                def bau(es: list[dict[str, Any]]) -> str:
                    rahmen: dict[str, Any] = {"parent": es[0], "neighbors": es[1:],
                                              "origin": origin_selbst}
                    if kein_dokument and len(es) == 1:
                        rahmen["note"] = (
                            "kein Dokument-Chunk: dieser Origin ist ein Sammeltopf ohne "
                            "Reihenfolge — es gibt keine Nachbar-Abschnitte")
                    return json.dumps(rahmen, ensure_ascii=False)

                # Letzte Instanz: exakt auf der ausgelieferten Laenge messen.
                return _kuerze_json(ausgabe, bau, budget_max, behalte_ersten=True)

            if tool_name == "fts5_memory_add":
                inhalt = args.get("content")
                if not isinstance(inhalt, str):
                    # str(None) == "None" und str([...]) == "['a']" landeten sonst als
                    # "Fakt" im Gedaechtnis und kamen bei der Suche zurueck.
                    return json.dumps({"added": False,
                                       "error": "content muss ein String sein"},
                                      ensure_ascii=False)
                if not inhalt.strip():
                    # R13-08: vorher identisch zu "schon vorhanden" ({"added": false,
                    # "id": null}) — "verworfen" und "war schon da" waren nicht trennbar.
                    return json.dumps({"added": False, "id": None, "reason": "empty"},
                                      ensure_ascii=False)
                quelle = self._text_arg(args, "source") or "manual"
                scope = self._text_arg(args, "scope")
                skill = self._text_arg(args, "skill")
                payload = {"action": "add", "content": inhalt, "source": quelle,
                           "scope": scope, "skill": skill}
                gated = _write_gate(f"add to fts5 memory: {inhalt[:120]}", inhalt[:500], payload)
                if gated is not None:
                    return gated
                new_id = store.add(inhalt, source=quelle, scope=scope,
                                   origin="tool", skill=skill)
                return json.dumps({"added": new_id is not None, "id": new_id}, ensure_ascii=False)

            if tool_name == "fts5_memory_list":
                # Kein Cap war hier der Fehler: limit=100000 lieferte 33.595 Zeichen in
                # einem Ergebnis, waehrend search() gedeckelt war (R6-9).
                budget_max = max(1, int(self._settings.get("toolMaxChars", 6000) or 6000))
                limit = self._int_arg(args, "limit", 20)
                # R13-07: 0 heisst Default, nicht "genau ein Eintrag".
                limit = 20 if limit <= 0 else min(limit, TOOL_LIMIT_MAX)
                rows = store.list_recent(limit=limit,
                                         scope=self._text_arg(args, "scope"),
                                         skill=self._text_arg(args, "skill"))
                rows, _budget, omitted = _cap_rows(rows, budget_max)

                def bau_list(es: list[dict[str, Any]]) -> str:
                    # R14-P3: gleiche Einheit wie in search — Zeichen der Inhalte, nicht
                    # der Budgetverbrauch inklusive JSON-Rahmen. Vorher hiessen zwei
                    # Zahlen "chars" und bedeuteten Verschiedenes.
                    payload: dict[str, Any] = {
                        "entries": es,
                        "chars": sum(len(e.get("content", "") or "") for e in es)}
                    if omitted:
                        payload["omitted"] = omitted
                    return json.dumps(payload, ensure_ascii=False)

                return _kuerze_json(rows, bau_list, budget_max)

            if tool_name == "fts5_memory_forget":
                entry_id = self._int_arg(args, "id", 0)
                # R16-11: Ohne id wurde forget(0) aufgerufen und meldete
                # {"deleted": false} — ununterscheidbar von "Eintrag existiert nicht";
                # readOnly antwortete sogar mit einem Schreibfehler. context verlangt
                # die id seit jeher explizit, forget jetzt auch.
                if not entry_id:
                    return json.dumps({"error": "id fehlt"}, ensure_ascii=False)
                payload = {"action": "forget", "id": entry_id}
                gated = _write_gate(f"delete fts5 memory entry {entry_id}",
                                    f"forget id={entry_id}", payload)
                if gated is not None:
                    return gated
                ok = store.forget(entry_id)
                return json.dumps({"deleted": ok}, ensure_ascii=False)

            if tool_name == "fts5_memory_stats":
                # R22-B2: Ein Config-Lesefehler ist sichtbar, statt still auf DEFAULTS
                # zu laufen (readOnly/dbPath waeren dann unbekannt).
                daten = store.stats()
                daten["config_error"] = _CONFIG_FEHLER
                return json.dumps(daten, ensure_ascii=False)

            if tool_name == "fts5_memory_doctor":
                return json.dumps(store.doctor(), ensure_ascii=False)

            if tool_name == "fts5_memory_pending":
                aktion = (self._text_arg(args, "action") or "list").strip().lower()
                pending_id = (self._text_arg(args, "id") or "").strip()
                if aktion == "list":
                    records = _pending_records()
                    return json.dumps({"pending": records, "count": len(records)},
                                      ensure_ascii=False)
                if aktion not in {"approve", "reject"}:
                    return json.dumps({"error": f"unbekannte Aktion: {aktion!r} "
                                                "(list|approve|reject)"}, ensure_ascii=False)
                if not pending_id:
                    return json.dumps({"error": "id fehlt"}, ensure_ascii=False)
                record = _pending_read(pending_id)
                if record is None:
                    return json.dumps({"error": f"unbekannte Pending-ID: {pending_id}"},
                                      ensure_ascii=False)
                if aktion == "reject":
                    entfernt = _pending_remove(pending_id)
                    return json.dumps({"rejected": entfernt, "id": pending_id},
                                      ensure_ascii=False)
                try:
                    ergebnis = self._apply_pending(record.get("payload") or {})
                except Exception as exc:
                    return json.dumps({"approved": False, "id": pending_id,
                                       "error": str(exc)}, ensure_ascii=False)
                _pending_remove(pending_id)
                return json.dumps({"approved": True, "id": pending_id, **ergebnis},
                                  ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        return json.dumps({"error": f"unbekanntes Tool: {tool_name}"}, ensure_ascii=False)

    # ---------------------------------------------------------------- intern
    def _apply_pending(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Replay eines Pending-Records nach Freigabe (fts5_memory_pending approve).

        Laeuft absichtlich OHNE das Gate: die Freigabe ist die Zustimmung.
        """
        aktion = str(payload.get("action") or "")
        store = self._store_instance()
        if aktion == "add":
            new_id = store.add(str(payload.get("content") or ""),
                               source=str(payload.get("source") or "manual"),
                               scope=str(payload.get("scope") or ""),
                               origin="tool",
                               skill=str(payload.get("skill") or ""))
            return {"added": new_id is not None, "id": new_id}
        if aktion == "forget":
            return {"deleted": store.forget(int(payload.get("id") or 0))}
        if aktion == "auto_add":
            new_id = store.add(str(payload.get("content") or ""),
                               source=str(payload.get("source") or "manual"),
                               scope=str(payload.get("scope") or ""),
                               origin=str(payload.get("origin") or "hook"),
                               skill=str(payload.get("skill") or ""))
            return {"added": new_id is not None, "id": new_id}
        raise ValueError(f"unbekannte Aktion im Pending-Record: {aktion!r}")

    def _store_instance(self) -> Store:
        """Store lazy anlegen — mit Lock.

        Hermes ruft ``prefetch()`` in einem eigenen Thread auf, waehrend Tool-Calls und
        Hooks parallel laufen. Ohne Lock erzeugten zwoelf gleichzeitige Threads zwoelf
        Store-Instanzen (gemessen), jede mit eigenem ``_init_schema`` auf derselben Datei.
        Doppelt geprueft, damit der haeufige Pfad ohne Lock auskommt.
        """
        store = self._store
        if store is not None:
            return store
        with self._store_lock:
            if self._store is None:
                try:
                    self._store = Store(str(self._settings.get("dbPath") or DEFAULT_DB),
                                        read_only=bool(self._settings.get("readOnly")))
                except Exception as exc:
                    # Der Banner laeuft in JEDEM Turn mit und traegt den Fehlertext mit.
                    # Ein voller DB-Pfad blaehte ihn auf das Dreifache (gemessen: 501
                    # Zeichen bei prefetchTokens=40). Home kuerzen, hart deckeln.
                    kurz = str(exc).replace(os.path.expanduser("~"), "~")
                    if len(kurz) > 120:
                        kurz = kurz[:119] + "…"
                    self._store_fehler = f"{type(exc).__name__}: {kurz}"
                    raise
                self._store_fehler = ""
            return self._store


def create_provider(settings: Optional[dict[str, Any]] = None) -> Fts5MemoryProvider:
    """Fabrik fuer Tests und fuer register()."""
    return Fts5MemoryProvider(settings)


def register(ctx) -> None:
    """Hermes-Plugin-Einstiegspunkt."""
    ctx.register_memory_provider(Fts5MemoryProvider(_load_settings()))
