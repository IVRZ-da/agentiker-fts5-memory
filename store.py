"""SQLite-FTS5-Speicher fuer agentiker-fts5-memory.

Kein LLM, kein Netzwerk, keine Abhaengigkeiten ausser der Standardbibliothek.
Alle Operationen sind deterministisch; BM25 liefert die Rangfolge.
"""
from __future__ import annotations

import atexit
import functools
import hashlib
import logging
import os
import sqlite3
import threading
import time
import unicodedata
import weakref
from typing import Any, Iterable, Optional
from urllib.request import pathname2url

logger = logging.getLogger(__name__)

# Trace fuer die WAL-Fehlersuche (01.12.2026): Jede Verbindung, die geoeffnet oder
# verworfen wird, landet mit Thread, Anzahl und WAL-Inode im Log. Ohne
# FTS5_MEMORY_TRACE=1 kostet das nichts. Gedacht fuer den naechsten Ausfall: dann steht
# die Reihenfolge im Log, statt dass man sie aus /proc raten muss.
_TRACE = os.environ.get("FTS5_MEMORY_TRACE", "") not in ("", "0", "false", "False")


def _pfad_anzeigbar(pfad: str) -> str:
    """Pfade fuer JSON/Transport entschaerfen (R20-09).

    ``os.fsdecode`` kann undekodierbare Bytes als Lone-Surrogat zurueckgeben. Ein solcher
    ``dbPath`` ist kein gueltiges UTF-8; ``json.dumps(..., ensure_ascii=False)`` liefert dann
    einen str, der beim Kodieren fuer den Transport wirft — die Tool-Antwort waere dauerhaft
    kaputt. ``backslashreplace`` macht daraus lesbaren ASCII (``\\udcff``) und bleibt stabil.
    """
    try:
        pfad.encode("utf-8")
        return pfad
    except UnicodeEncodeError:
        return pfad.encode("utf-8", "backslashreplace").decode("utf-8")


def _wal_inode(db_path: str) -> Optional[int]:
    """Inode der WAL-Datei, oder None wenn sie fehlt. Nur fuer den Trace."""
    try:
        return os.stat(db_path + "-wal").st_ino
    except OSError:
        return None


def _datei_identitaet(db_path: str) -> Optional[tuple[int, int]]:
    """``(st_dev, st_ino)`` der Datenbankdatei, oder None solange sie fehlt.

    Gegenstueck zu ``_wal_inode`` fuer die HAUPTdatei: der WAL-Inode allein genuegt
    nicht (R23-N1). Wird die DB-Datei ersetzt (Restore, ``os.replace``) und die
    ``-wal`` bleibt liegen, ist der WAL-Inode unveraendert — die Verbindung schreibt
    dann in den geloeschten Inode, waehrend dieselbe WAL ihre Frames auf die NEUE
    Datei anwendet (gemessen: jeder Treffer doppelt, ``quick_check`` gruen).
    ``st_dev`` gehoert dazu, damit ein Wechsel ueber Dateisystemgrenzen nicht als
    "gleiche Inode" durchgeht (Inode-Nummern sind nur je Geraet eindeutig).
    """
    try:
        info = os.stat(db_path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino)

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".hermes", "fts5_memory", "memory.db")

# Schutz gegen Massenloeschung durch einen Lauf mit falschen Quellen (fremdes
# HERMES_HOME, halb restaurierter Baum). Geprueft wird der Anteil der bekannten
# Origins einer Scan-Wurzel, der noch in ``keep`` steht. Unterhalb der Schwelle wird
# die Wurzel nicht aufgeraeumt. 0.5 heisst: die Haelfte muss noch da sein; einzelne
# geloeschte Skills (typisch > 95 % verbleibend) laufen unveraendert durch.
MIN_KEEP_ANTEIL = 0.5
# Unter so wenigen bekannten Origins ist der Anteil statistisch wertlos.
MIN_BESTAND_FUER_ANTEIL = 20

# Wird in PRAGMA user_version geschrieben, nachdem Schema und Migrationen durch sind.
# Bei jeder Schema-Aenderung erhoehen: der Store prueft dann wieder per executescript.
# v5 (R23-B4): gefaltete Indexspalte entries.fold, damit ß und ss sich gegenseitig finden.
# v6 (0.1.65): query_log.ms / chars_out / tokens_out (Latenz-/Groessenbeleg je Suche).
# v7 (0.1.66): query_log.chars_in / skip_reason (Input-Groesse vor der Bereinigung
#   und Grund, warum ein Turn gar nicht gesucht hat). Ohne diese zwei Felder ist der
#   Effekt der Normalizer-/Follow-up-Gates aus dem Log nicht messbar: bereinigte und
#   uebersprungene Anfragen sahen bisher aus wie "kein Treffer".
SCHEMA_VERSION = 7
# Sicherung vor Schema-Arbeit (executescript/Migration). Der Praefix landet hinter dem
# DB-Namen, damit die Cron-Rotation die Dateien mitzaehlt: memory.db.bak-migr-<ts>.
MIGRATION_BACKUP_PREFIX = ".bak-migr-"
MIGRATION_BACKUP_KEEP = 2      # aeltere Sicherungen werden geloescht (40 MB je Datei)
# Objekte, ohne die der Store nicht arbeiten kann. Fehlt eines, laeuft executescript.
_PFLICHT_OBJEKTE = ("entries", "entries_fts", "entries_ai", "entries_ad", "entries_au",
                    "meta", "query_log")
# Meldungen, bei denen ein Fehlschlag NICHT als Schema-Fehler gilt: die Reparatur war
# nur gerade nicht moeglich. Alles andere (z.B. "no such column") bleibt ein Fehler.
_SPERRE_MELDUNGEN = ("locked", "busy", "readonly", "read-only", "read only",
                     "disk is full", "unable to open")


def _ist_sperre(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(meldung in text for meldung in _SPERRE_MELDUNGEN)


# R17-07: Nur diese beiden Meldungen sind voruebergehend — ein Retry kann sie loesen.
# "readonly", "disk is full" und "unable to open" wiederholt man nicht, die bleiben Fehler.
_TRANSIENTE_SPERREN = ("database is locked", "database table is locked",
                       "database schema is locked", "database is busy")
# Begrenzt: drei Versuche mit 0,5 s / 1,0 s Pause. Mehr kostet im Turn mehr, als ein
# fehlgeschlagener Write wert ist; der 10-s-Timeout je Versuch bleibt die harte Grenze.
WRITE_RETRIES = 3
WRITE_RETRY_DELAY = 0.5
# R18-10: Nach dem ersten Timeout ist die Lage klar — weitere Versuche warten nur noch
# kurz. Vorher addierten sich drei volle 10-s-busy_timeouts zu 31,5 s Blockade im Turn
# (gemessen bei 45 s Fremdsperre). Mit 2 s ab Versuch 2 sind es ~15,5 s.
BUSY_TIMEOUT_MS = 10_000
# R22-08: Der clean_shutdown-Write in close() ist reine Diagnose. Er darf einen
# Shutdown/Prefetch-Turn nicht bis zum vollen busy_timeout blockieren (gemessen 10,07 s).
CLEAN_FLAG_TIMEOUT_S = 0.3

# R22-A4/A5: Welche Store-Objekte dieses Prozesses haben ungesicherte Writes?
# ``clean_shutdown`` ist EINE Zeile pro DB. Ohne diese Registry konnte der Close eines
# zweiten Stores (oder eines zweiten Prozesses) das ``0`` eines noch schreibenden
# Stores ueberschreiben — der naechste Start uebersprang dann integrity_check().
# Schluessel ist der absolute DB-Pfad, Wert die id() der schreibenden Store-Objekte.
_DIRTY_STORES: dict[str, set[int]] = {}
_DIRTY_LOCK = threading.Lock()


def _dirty_registrieren(db_path: str, instanz: int) -> None:
    with _DIRTY_LOCK:
        _DIRTY_STORES.setdefault(db_path, set()).add(instanz)


def _dirty_abmelden(db_path: str, instanz: int) -> None:
    with _DIRTY_LOCK:
        menge = _DIRTY_STORES.get(db_path)
        if menge is not None:
            menge.discard(instanz)
            if not menge:
                _DIRTY_STORES.pop(db_path, None)


def _dirty_offen(db_path: str, ausser: Optional[int] = None) -> bool:
    with _DIRTY_LOCK:
        menge = _DIRTY_STORES.get(db_path, set())
        return bool(menge - ({ausser} if ausser is not None else set()))


def _pid_lebt(marker: str) -> bool:
    """Laeuft der Prozess aus einem ``0:<pid>``-Marker noch?

    R25-3 (506b69b2): Ein abgestuerzter Schreiber hinterlaesst ``0:<tote pid>``. Der Wert
    wurde bisher von jedem Close ignoriert ("fremder Schreiber"), also pruefte JEDER
    weitere Start den Index — auf der Live-DB gemessen 0,8–1,0 s statt Millisekunden.
    Eine tote PID ist kein Schreiber mehr; ein ``0:`` einer LEBENDEN PID bleibt tabu.
    """
    text = str(marker or "")
    if not text.startswith("0:"):
        return False
    try:
        pid = int(text.split(":", 1)[1])
    except (IndexError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Existiert, gehoert nur einem anderen Benutzer — also lebendig.
        return True
    return True
RETRY_BUSY_TIMEOUT_MS = 2_000


def _ist_transiente_sperre(exc: Exception) -> bool:
    """Voruebergehende Sperre (SQLITE_BUSY/SQLITE_LOCKED) — Kandidat fuer einen Retry."""
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    text = str(exc).lower()
    return any(meldung in text for meldung in _TRANSIENTE_SPERREN)


def _setze_busy_timeout(store: Any, millisekunden: Optional[int]) -> None:
    """busy_timeout der Thread-Verbindung setzen (R18-10), ``None`` = zuruecksetzen.

    Wird nur vom Retry-Pfad benutzt: nach dem ersten 10-s-Timeout warten die
    Wiederholungen kurz. Fehlertolerant, weil der Dekorator in Tests auch auf
    Dummies laeuft, die keine Verbindung haben.

    R19-13: Der vorher gueltige Wert wird gemerkt und im ``finally`` zurueckgeschrieben.
    Vorher setzte der Reset hart ``BUSY_TIMEOUT_MS`` (10 s) — ein extern gesetztes
    30-s-Timeout war nach einem Retry dauerhaft weg.
    """
    local = getattr(store, "_local", None)
    if local is None:
        return
    conn = getattr(local, "conn", None)
    if conn is None:
        return
    try:
        if millisekunden is None:
            vorher = getattr(local, "busy_timeout_vorher", None)
            if vorher is None:
                return
            conn.execute(f"PRAGMA busy_timeout={int(vorher)}")
            local.busy_timeout_vorher = None
            return
        if getattr(local, "busy_timeout_vorher", None) is None:
            row = conn.execute("PRAGMA busy_timeout").fetchone()
            local.busy_timeout_vorher = int(row[0]) if row else BUSY_TIMEOUT_MS
        conn.execute(f"PRAGMA busy_timeout={int(millisekunden)}")
    except sqlite3.Error:
        pass


def _betrete_schreib_tx(store: Any, conn: sqlite3.Connection) -> bool:
    """Merkt sich, wem die offene Transaktion gehoert (R19-01/02/08/10).

    Rueckgabe ``True``: diese Methode besitzt die Transaktion und muss sie am Ende
    committen. ``False``: es ist eine FREMDE Transaktion des Aufrufers offen — dann
    wird nur ein SAVEPOINT betreten und ``_local.fremde_tx`` gesetzt, damit der
    Retry-Dekorator sie weder zurueckrollt noch wiederholt.

    Ohne diesen gemeinsamen Einstieg kehrte die R18-16-Klasse zurueck: von vier
    Schreibmethoden hatten drei ein eigenes ``commit()`` auf fremder Arbeit.
    """
    eigene = not conn.in_transaction
    local = getattr(store, "_local", None)
    if local is None:
        return eigene
    if eigene:
        # Eine frueher fremde Transaktion ist beendet; die naechste Sperre darf wieder
        # zurueckgerollt und wiederholt werden.
        if getattr(local, "fremde_tx", False):
            local.fremde_tx = False
    else:
        local.fremde_tx = True
    return eigene


def _beende_schreib_tx(conn: sqlite3.Connection, eigene: bool, name: str) -> None:
    """Commit bei eigener Transaktion, RELEASE des SAVEPOINT bei fremder.

    R20-01: Ein gescheiterter COMMIT (SQLITE_FULL/IOERR) muss die Transaktion
    schliessen. Vorher blieb sie offen, der naechste Schreibpfad hielt sie ueber
    ``_betrete_schreib_tx`` fuer FREMDE Arbeit und setzte nur noch SAVEPOINTs —
    committet wurde nie wieder, jeder weitere Write des Threads war still verloren.
    """
    if not eigene:
        conn.execute(f"RELEASE SAVEPOINT {name}")
        return
    try:
        conn.commit()
    except BaseException:
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error:
            pass
        raise


def _brich_schreib_tx_ab(conn: sqlite3.Connection, eigene: bool, name: str) -> None:
    """Rollback bei eigener Transaktion, ROLLBACK TO/RELEASE bei fremder."""
    if eigene:
        conn.rollback()
        return
    try:
        conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
        conn.execute(f"RELEASE SAVEPOINT {name}")
    except sqlite3.Error:
        # SQLite hat die Transaktion bereits selbst zurueckgerollt.
        pass


def _in_schreib_tx(store: Any, conn: sqlite3.Connection, name: str, arbeit):
    """Fuehrt ``arbeit()`` in einer eigenen Transaktion oder einem SAVEPOINT aus (R19-01/02/10).

    Fuer kurze Schreibpfade, deren Body nur aus Statements besteht. Komplexe Methoden
    (add_many, replace_origins) verwalten den Rahmen selbst, nutzen aber dieselben drei
    Helfer.
    """
    eigene = _betrete_schreib_tx(store, conn)
    if not eigene:
        conn.execute(f"SAVEPOINT {name}")
    try:
        ergebnis = arbeit()
    except BaseException:
        _brich_schreib_tx_ab(conn, eigene, name)
        raise
    _beende_schreib_tx(conn, eigene, name)
    return ergebnis


def _transaktion_zuruecksetzen(store: Any) -> None:
    """Offene Transaktion der Thread-Verbindung zuruecknehmen (R17-07).

    Nach ``database is locked`` bleibt die Verbindung mit ``in_transaction=True``
    zurueck. Der naechste Lesezugriff macht daraus eine echte offene Transaktion und
    danach scheitert JEDER Schreibversuch sofort mit SQLITE_BUSY_SNAPSHOT — auch wenn
    die Sperre laengst weg ist. Gemessen 03.12.2026: add() 10,0 s Timeout, ein
    search(), danach 0,00 s bei jedem weiteren Write.
    """
    local = getattr(store, "_local", None)
    conn = getattr(local, "conn", None) if local is not None else None
    if conn is None:
        return
    if getattr(local, "fremde_tx", False) and conn.in_transaction:
        # R19-08: Diese offene Transaktion gehoert dem Aufrufer. Ein rollback() hier
        # verwirft seine Arbeit; der SAVEPOINT-Zweig von add_many nimmt seine eigene
        # Arbeit per ROLLBACK TO SAVEPOINT zurueck.
        return
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT    NOT NULL,
  source     TEXT    NOT NULL DEFAULT 'manual',
  origin     TEXT    NOT NULL DEFAULT '',
  scope      TEXT    NOT NULL DEFAULT '',
  skill      TEXT    NOT NULL DEFAULT '',
  -- Position im Quelldokument. Noetig, weil die id die Einfuege-Reihenfolge abbildet:
  -- nach einem Teil-Update steht der geaenderte Chunk am Ende und nicht mehr an seiner
  -- Stelle im Dokument. neighbors() sortiert darueber.
  position   INTEGER NOT NULL DEFAULT 0,
  content    TEXT    NOT NULL,
  -- R23-B4: gefaltete Fassung fuer den Index (ß -> ss). ``content`` bleibt der
  -- Originaltext; gesucht wird ueber beide Spalten, damit "Strasse" und "Straße"
  -- sich gegenseitig finden. VIRTUAL statt STORED: keine zweite Textkopie auf der
  -- Platte (die DB ist 49 MB), berechnet wird nur beim Indizieren.
  fold       TEXT    GENERATED ALWAYS AS (replace(replace(content, 'ß', 'ss'), 'ẞ', 'SS')) VIRTUAL,
  hash       TEXT    NOT NULL,
  -- Supersession (0.1.21): eine Fassung wird beim Re-Import nicht geloescht, sondern
  -- mit valid_until geschlossen. Leer = gueltig. Der Suchpfad filtert darauf, die
  -- Historie bleibt nachschlagbar (seit wann gilt ein Port, was stand vorher da).
  -- superseded_by zeigt auf die neue Fassung gleicher position, wenn es eine gibt.
  valid_until   TEXT    NOT NULL DEFAULT '',
  superseded_by INTEGER NOT NULL DEFAULT 0,
  -- Dedupe gilt pro Quelle, nicht global: derselbe Absatz kann in SKILL.md und in
  -- references/ stehen. Global UNIQUE hiess, dass nur die Erstdatei ihn besitzt —
  -- und beim Loeschen der Erstdatei der Inhalt komplett verschwand.
  UNIQUE(hash, origin)
);
CREATE INDEX IF NOT EXISTS entries_created_idx ON entries(created_at);
CREATE INDEX IF NOT EXISTS entries_scope_idx   ON entries(scope);
-- Index auf valid_until legt _migrate() an: im SCHEMA scheitert er auf einer alten DB,
-- weil executescript VOR den ALTER TABLE laeuft (no such column: valid_until).

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- Miss-Log: eine Zeile pro Suche (prefetch und Tool). Hier waechst das Gold-Set aus
-- echtem Bedarf statt aus erfundenen Fragen. Rollover auf QUERY_LOG_MAX_ROWS Zeilen.
CREATE TABLE IF NOT EXISTS query_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT    NOT NULL,
  channel    TEXT    NOT NULL DEFAULT 'prefetch',  -- prefetch | tool | *+skip:<grund>
  query      TEXT    NOT NULL,
  hits       INTEGER NOT NULL DEFAULT 0,
  best_score REAL    NOT NULL DEFAULT 0,           -- bm25 des Top-Treffers, negativer = besser
  session_id TEXT    NOT NULL DEFAULT '',
  -- 0.1.65 (Audit 2026-12-23): Messfelder je Suche — Latenz und gelieferter Kontext
  ms         REAL    NOT NULL DEFAULT 0,           -- Dauer der Suche in ms (0 = nicht gemessen)
  chars_out  INTEGER NOT NULL DEFAULT 0,           -- gelieferte Zeichen (Kontextblock/Toolantwort)
  tokens_out INTEGER NOT NULL DEFAULT 0,           -- chars_out // 4 (Hermes-Tokenrechnung)
  -- 0.1.66: Input-Groesse VOR der Bereinigung und Grund eines Skips
  chars_in   INTEGER NOT NULL DEFAULT 0,           -- Zeichen der Rohanfrage (vor normalize_query)
  skip_reason TEXT   NOT NULL DEFAULT ''           -- '' | norm_empty | followup | no_terms
);
CREATE INDEX IF NOT EXISTS query_log_created_idx ON query_log(created_at);

-- R23-B4: ``fold`` ist die dritte Indexspalte (ß -> ss). Sie steht bewusst NICHT im
-- bm25-Gewicht (0.0 in _run_match), damit sich das Ranking nicht verschiebt.
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  content,
  scope,
  fold,
  content='entries',
  content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, content, scope, fold)
    VALUES (new.id, new.content, new.scope, new.fold);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope, fold)
    VALUES('delete', old.id, old.content, old.scope, old.fold);
END;
"""

# Der UPDATE-Trigger feuert nur bei den Spalten, die im FTS-Index stehen. Ohne das
# "OF content, scope" schreibt jedes Metadaten-Update (z.B. ein skill-Backfill ueber
# 21.000 Zeilen) den kompletten FTS-Index neu — gemessen 4,3 s gegen < 0,2 s.
UPDATE_TRIGGER = """
CREATE TRIGGER entries_au AFTER UPDATE OF content, scope ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope, fold)
    VALUES('delete', old.id, old.content, old.scope, old.fold);
  INSERT INTO entries_fts(rowid, content, scope, fold)
    VALUES (new.id, new.content, new.scope, new.fold);
END;
"""

# FTS-DDL und Insert/Delete-Trigger als Konstanten (R23-B4): SCHEMA enthaelt denselben
# Text inline (ein einziges executescript), aber _migrate_fold baut die Tabelle auf einer
# bestehenden DB neu auf und braucht dieselbe Definition. Beide Stellen gehoeren
# zusammen — tests/test_r24_b4_scharfes_s.py prueft, dass "fold" in allen vorkommt.
FTS_TABLE_SQL = """CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  content,
  scope,
  fold,
  content='entries',
  content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
)"""

INSERT_TRIGGER_SQL = """CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, content, scope, fold)
    VALUES (new.id, new.content, new.scope, new.fold);
END;"""

DELETE_TRIGGER_SQL = """CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope, fold)
    VALUES('delete', old.id, old.content, old.scope, old.fold);
END;"""

# Nur deutsche und englische Funktions- und Fragewoerter. Fachbegriffe bleiben unangetastet.
STOPWORDS = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "eines",
    "und", "oder", "aber", "ist", "sind", "war", "waren", "wird", "werden", "wurde",
    "hat", "haben", "hatte", "kann", "kannst", "soll", "sollte", "muss", "darf",
    "wo", "was", "wer", "wie", "welche", "welcher", "welches", "welchen", "welchem",
    "wieviel", "wieviele", "wievielte", "wofuer", "worin", "womit", "wann", "warum",
    "laeuft", "laufen", "liegt", "liegen", "gibt", "geht", "steht", "stehen",
    "heisst", "heissen", "genau", "genaue", "genauer", "nochmal", "bitte", "nenne",
    "nenn", "sag", "sage", "gib", "zeige", "zeig", "erklaere", "erklaer", "beschreibe",
    "geschrieben", "dokumentiert", "eingetragen", "hinterlegt", "definiert", "aktiv",
    "ab", "an", "auf", "aus", "bei", "bis", "in", "im", "am", "um", "seit", "etwa", "ca",
    "fuer", "für", "von", "vom", "zum", "zur", "mit", "ohne", "nach", "vor",
    "ueber", "über", "unter", "zwischen", "durch", "gegen", "dann", "als", "wenn",
    "dass", "weil", "damit", "dort", "hier", "diese", "dieser", "dieses", "diesen",
    "ich", "du", "er", "sie", "es", "wir", "ihr", "mich", "mir", "dir", "sich",
    "nicht", "kein", "keine", "keinen", "auch", "noch", "nur", "schon", "mehr",
    "this", "that", "the", "and", "or", "is", "are", "was", "were", "be", "been",
    "what", "which", "where", "when", "who", "how", "does", "do", "did", "for",
    "with", "without", "from", "to", "of", "a", "an", "it", "on", "at", "in",
}
MIN_TOKEN = 2
AND_MAX_TERMS = 5  # ab 6 Termen ist der AND-Pool praktisch immer leer (gemessen 69 % der Fragen)
SPLIT_CHARS = "-_./:"  # Komposita zerlegen: "SearXNG-JSON-API" -> searxng, json, api
# Schema-Version des skill-Backfills. Bei Aenderung von skill_from_origin hochzaehlen,
# damit bestehende Stores ihre skill-Spalte einmalig neu berechnen.
SKILL_BACKFILL_VERSION = "4"
# R21-35: eigener Marker fuer die scope-Spalte. Getrennt vom Skill-Backfill, weil beide
# unabhaengig laufen sollen (ein Skill-Bump darf den Scope-Backfill nicht erneut ausloesen).
SCOPE_BACKFILL_VERSION = "1"
# R27-B8: eigener Marker fuer die Hash-Normalisierung (NFC + Whitespace). Getrennt von den
# Backfills, weil sie die Zeilen-Identitaet aendert und genau einmal laufen darf.
HASH_NORM_VERSION = "1"

# OperationalError-Meldungen, die auf einen kaputten MATCH-Ausdruck hindeuten. Sie sind
# erwartbar (der Aufrufer probiert eine zweite Variante) und duerfen kein Alarm sein.
# Alles andere — "database is locked", "disk I/O error", "malformed" — ist Infrastruktur.
_QUERY_ERROR_HINTS = (
    "fts5",
    "syntax error",
    "unterminated",
    "unbalanced",
    "unknown special query",
    "malformed match",
)
# "no such column" steht bewusst NICHT in der Liste: das ist kein kaputter
# MATCH-Ausdruck, sondern ein Schemafehler (z. B. halb migrierter Store). Er muss
# als Infrastrukturfehler in last_error landen, sonst sucht der Agent stumm ins Leere.


def _norm_hash(content: str) -> str:
    """Hash des Inhalts fuer die Idempotenz — normalisiert (R27-B8).

    Vorher nur ``content.strip()``: derselbe Fakt mit zwei Leerzeichen oder in NFD-Form galt
    als neu (gemessen: 3 Varianten -> 3 ids, 3 Slots). Jetzt Unicode-NFC und jede
    Whitespace-Folge auf ein Leerzeichen. Bestehende Stores bringt ``_migrate_hash_norm``
    einmalig auf diese Form (Marker ``hash_norm_version``).
    """
    text = unicodedata.normalize("NFC", content or "")
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()


def _norm_pfad(pfad: str, basis: str = "") -> str:
    """Vergleichsform eines Origin-Pfads (``~`` aufgeloest, absolut, normalisiert).

    Relative Origins (``skills/foo/SKILL.md``) loest ``abspath`` sonst gegen das
    Arbeitsverzeichnis auf — also gegen den Ort des Aufrufs, nicht gegen das Home.
    ``basis`` ist die gemeinsame Wurzel der gescannten Verzeichnisse und macht daraus
    wieder einen echten Pfad.
    """
    p = os.path.expanduser(str(pfad))
    if basis and not os.path.isabs(p):
        p = os.path.join(basis, p)
    return os.path.abspath(p)


def _origin_ohne_home(origin: str) -> str:
    """Home-Praefix eines Origins entfernen: ``benchmark/skills/x/SKILL.md`` -> ``skills/x/SKILL.md``.

    Origins aus dem Default-Home sind untagged (``skills/...``), damit die bestehenden
    Eintraege keine Migration brauchen. Ein Lauf aus einem fremden Home stellt sein
    Home-Verzeichnis voran (``benchmark/skills/...``), sonst kollidierten gleiche
    Relativpfade: ein Profil-Lauf ersetzte den Inhalt von ``skills/<x>/SKILL.md`` aus
    dem Default-Home (R7-8, gemessen: removed=1 added=1, Inhalt A -> B).

    Absolute Pfade und Tag-freie Origins bleiben unveraendert.
    """
    parts = [p for p in (origin or "").replace("\\", "/").split("/") if p]
    if len(parts) > 1 and parts[0] != "skills" and parts[1] == "skills":
        return "/".join(parts[1:])
    return origin


def _origin_heimat(origin: str) -> Optional[str]:
    """Home-Tag eines relativen Skill-Origins.

    ``""`` heisst Default-Home (ungetaggte Form ``skills/...``), ein Name heisst
    Fremd-Home (``benchmark/skills/...``), ``None`` heisst "nicht zuordenbar"
    (absoluter Pfad, ``~``-Pfad, oder gar kein Skill-Origin).
    """
    p = str(origin or "")
    if not p or os.path.isabs(p) or p.startswith("~"):
        return None
    parts = [x for x in p.replace("\\", "/").split("/") if x]
    if not parts:
        return None
    if parts[0] == "skills":
        return ""
    if len(parts) > 1 and parts[1] == "skills":
        return parts[0]
    return None


def _origin_pfad(origin: str, home_tag: str = "", basis: str = "") -> Optional[str]:
    """Vergleichspfad eines Origins — nur wenn er zum scannenden Home gehoert.

    Ein Origin gehoert dem Home, das sein Tag nennt; ohne Tag dem Default-Home. Ein
    Lauf darf nur die Origins SEINES Homes bewerten (R9-1/R9-2): sonst loeste ein
    Default-Lauf das Praefix ``benchmark/`` ab und hielt fremde Profil-Eintraege fuer
    verwaist (gemessen: deleted=1, Profil-Skill weg), und ein Profil-Lauf loeste
    ungetaggte Default-Origins gegen sein eigenes Home auf.

    Rueckgabe ``None`` = fremdes Home oder kein Skill-Origin -> der Origin bleibt
    unberuehrt, weder geloescht noch in der Anteilspruefung mitgezaehlt.
    """
    heimat = _origin_heimat(origin)
    if heimat is None:
        return _norm_pfad(origin, basis)
    if heimat != (home_tag or ""):
        return None
    return _norm_pfad(_origin_ohne_home(origin), basis)


def _unter_pfad_norm(pfad: str, wurzel: str) -> bool:
    """Liegt der schon normalisierte Vergleichspfad unter ``wurzel``?"""
    try:
        return os.path.commonpath([_norm_pfad(pfad),
                                   os.path.normpath(wurzel)]) == os.path.normpath(wurzel)
    except ValueError:
        return False


def _unter_pfad(origin: str, wurzel: str, basis: str = "") -> bool:
    """Liegt ``origin`` unter ``wurzel``?

    ``commonpath`` statt ``startswith``: sonst gilt ``/home/jo/.hermes/skills-alt`` als
    unter ``/home/jo/.hermes/skills``. ``ValueError`` faengt den Fall "verschiedene
    Laufwerke" (Windows-Pfad auf POSIX) — dann liegt der Origin nirgends darunter.
    """
    # normpath auf der Wurzel: mit Trailing-Slash ("<dir>/", "<dir>//") verglich
    # commonpath gegen die unnormalisierte Form und war falsch-negativ — als Wurzel eine
    # Leiche, als Sperrverzeichnis ein ungeschuetzter Origin.
    return _unter_pfad_norm(_norm_pfad(_origin_ohne_home(origin), basis), wurzel)


def scope_from_origin(origin: str) -> str:
    """Scope fuer Import-Origins: ``"references"`` unterhalb ``.../references/``, sonst ``""``.

    R21-35: Der Importer nahm bisher den Ordnernamen der Datei. Bei
    ``references/<unterordner>/x.md`` wurde daraus der Unterordner — Live-Bestand
    04.12.: 1.773 Zeilen mit ``video`` 557, ``archive`` 307, ``layouts`` 191,
    ``styles`` 167, ``components`` 161, ``tones`` 81. ``scope`` ist eine FTS-Spalte und
    wirkt als Ranking-Anker, deshalb wurde bewusst gemessen (``tests/bench.py``, K=4,
    Live-Kopie): Basis 91,1 %, alle Referenzen auf ``references`` 91,1 % (gleich),
    Scope = Skillname 88,9 % / Prefetch 86,7 % (schlechter). Die Normalisierung ist
    also qualitaetsneutral; der Unterordner ist reines Rauschen im Filter.
    """
    pfad = (origin or "").replace("\\", "/")
    if "/references/" in pfad:
        return "references"
    return ""


def skill_from_origin(origin: str) -> str:
    """Skill-Name aus einem Import-Pfad ermitteln.

    Der Pfad hat zwei Formen, und beide muessen denselben Namen ergeben:

        skills/<kategorie>/<skill>/SKILL.md            -> <skill>
        skills/<kategorie>/<skill>/references/x.md     -> <skill>
        skills/<skill>/SKILL.md                        -> <skill>   (Skill ohne Kategorie)
        skills/<skill>/references/x.md                 -> <skill>

    Frueher wurde blind ``parts[2]`` genommen. Fuer Skills ohne Kategorieordner
    liefert das "SKILL.md" bzw. "references" — beides keine Skill-Namen (real 110
    Eintraege betroffen). Darum: Verzeichnisse ab ``skills/`` nehmen, das Segment
    ``references`` und den Dateinamen entfernen, den Rest von hinten lesen.
    """
    parts = [p for p in (origin or "").replace("\\", "/").split("/") if p]
    # ``skills`` kann hinter einem Home-Praefix stehen (``benchmark/skills/...``) oder
    # mitten in einem absoluten Pfad (``/home/x/.hermes/skills/...``). Blind parts[0]
    # zu pruefen liess die Skill-Spalte fuer Profil-Eintraege leer.
    if "skills" in parts:
        parts = parts[parts.index("skills"):]
    else:
        return ""
    # R21-07: Am Struktur-Segment ABSCHNEIDEN, nicht herausfiltern. Der Filter
    # (``p != "references"``) entfernte nur ``references`` selbst; bei
    # ``skills/<cat>/<skill>/references/<unterordner>/x.md`` blieb der UNTERORDNER
    # stehen und wurde als Skillname gespeichert (real 1.780 Zeilen, u. a. ``video``
    # 557, ``archive`` 314, ``layouts`` 191). Mit Abschneiden gilt wieder die Regel
    # "hinterstes Segment vor ``references`` ist der Skill".
    segs: list[str] = []
    rest = parts[1:]
    for i, p in enumerate(rest):
        if p in ("references", "scripts", "templates", "assets"):
            break
        if "." in p:
            # R26-B15: Ein Punkt heisst nicht automatisch "Dateiname". Bei
            # ``skills/cat/beta.dotted/SKILL.md`` ist ``beta.dotted`` ein VERZEICHNIS;
            # bisher brach die Schleife dort ab und der ELTERNORDNER wurde zum Skill
            # erklaert (gemessen: skill='cat'). Nur das LETZTE Segment ist der Dateiname.
            if i < len(rest) - 1:
                segs.append(p)
            break
        segs.append(p)
    if not segs:
        return ""
    # Hinterstes verbleibendes Segment ist der Skill-Name (bei Kategorie: parts[2],
    # ohne Kategorie: parts[1]).
    return segs[-1]


def query_terms(query: str) -> list[str]:
    """Zerlegt eine Frage in suchbare Terme: lowercase, Sonderzeichen weg, Stoppwoerter raus."""
    raw = "".join(ch if (ch.isalnum() or ch in SPLIT_CHARS) else " " for ch in (query or "").lower())
    for ch in SPLIT_CHARS:
        raw = raw.replace(ch, " ")
    seen, ordered = set(), []
    for token in raw.split():
        token = token.strip()
        # MIN_TOKEN deckt einstellige Zahlen bereits ab; ein eigener isdigit()-Zweig waere
        # unerreichbar (len < MIN_TOKEN greift vorher) und hat nur eine Absicht vorgetaeuscht.
        if len(token) < MIN_TOKEN or token in STOPWORDS:
            continue
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return ordered


def _umlaut_variant(token: str) -> str:
    """Deutsche Umschrift auf die Index-Konvention bringen (ae->a, oe->o, ue->u, ß->ss).

    Der FTS5-Index laeuft mit remove_diacritics=2, dort wird "Pläne" zu "plane". Eine
    Frage, die "Plaene" schreibt, wuerde ohne diese Faltung nie treffen. Die Variante wird
    nur ZUSÄTZLICH in die OR-Query gehaengt, nie als Ersatz — dadurch entsteht hoechstens
    etwas Rauschen, nie ein verlorener Treffer.

    R23-B4: ``ss`` -> ``s`` war die falsche Richtung ("strasse" -> "strase", traf nie
    etwas). Gebraucht wird ß -> ss, denn der Index traegt in ``entries.fold`` die
    ss-Schreibweise: ``remove_diacritics 2`` faltet ä/ö/ü, aber ß bleibt ß. Wer "Straße"
    tippt, findet damit auch "Strasse" — und umgekehrt ueber die gefaltete Spalte.
    """
    out = (token.replace("ae", "a").replace("oe", "o").replace("ue", "u")
                .replace("ß", "ss").replace("ẞ", "ss"))
    return out if out != token and len(out) >= MIN_TOKEN else ""


def build_match_query(query: str) -> str:
    """Baut eine FTS5-MATCH-Expression aus freiem Text (OR-Verknuepfung, Praefix-Terme).

    Reine Fragewoerter werden entfernt; bleibt nichts uebrig, ist das Ergebnis leer und
    der Aufrufer injiziert keinen Kontext. Zu jedem Term kommt, falls abweichend, die
    umschrift-gefaltete Variante dazu (siehe _umlaut_variant).
    """
    terms = query_terms(query)
    if not terms:
        return ""
    expanded: list[str] = []
    for term in terms:
        expanded.append(term)
        variant = _umlaut_variant(term)
        if variant:
            expanded.append(variant)
    return " OR ".join(f'"{t}"*' for t in expanded)


def build_and_query(query: str) -> str:
    """Wie build_match_query, verlangt aber alle Terme. Fuer den ersten, praezisen Versuch."""
    terms = query_terms(query)
    if not terms:
        return ""
    return " AND ".join(f'"{t}"*' for t in terms)


def _ist_io_fehler(exc: BaseException) -> bool:
    """Nur Fehler, die eine kaputte VERBINDUNG anzeigen — nicht kaputte Daten.

    ``disk I/O error`` (SQLITE_IOERR) entsteht zum Beispiel, wenn die WAL-Datei
    (``-shm``/``-wal``) unter einem laufenden Prozess geloescht oder ersetzt wird: die
    offene Verbindung zeigt dann auf einen toten Inode. Neu oeffnen heilt das.
    ``malformed`` oder ``no such table`` heilen NICHT — die bleiben Alarm, sonst
    verschleiert ein Retry eine echte Korruption.
    """
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    return "disk i/o" in str(exc).lower()


def _heilt_io_fehler(methode):
    """Einmaliger Reconnect bei SQLITE_IOERR; der zweite Fehler propagiert.

    Ohne diesen Zweig blieb ein Store nach einem einzigen IO-Fehler dauerhaft kaputt,
    obwohl die Datei in Ordnung war (01.12.2026: geloeschte ``-shm`` unter laufendem
    Prozess -> jeder Zugriff ``disk I/O error``, auch reine SELECTs auf ``stats``).
    """
    @functools.wraps(methode)
    def wrapper(self, *args, **kwargs):
        versuch = 0
        io_versuch = 0
        try:
            while True:
                try:
                    ergebnis = methode(self, *args, **kwargs)
                    break
                except sqlite3.OperationalError as exc:
                    if _ist_io_fehler(exc):
                        io_versuch += 1
                        if io_versuch > 1:
                            # Zweiter IO-Fehler: die Verbindung ist bereits verworfen,
                            # ein weiterer Versuch bringt nur denselben Fehler.
                            raise
                        fremde_tx_io = bool(getattr(getattr(self, "_local", None),
                                                    "fremde_tx", False))
                        # R20-04: Die Verbindung ist durch den IO-Fehler tot, eine offene
                        # Transaktion des Aufrufers damit verloren. Ein Retry liefe auf einer
                        # NEUEN Verbindung ohne seine Arbeit und meldete "ok" — der Aufrufer
                        # erfuehre nie, dass sein Stand weg ist. Also verwerfen und laut
                        # scheitern; R19-08 gilt hier genauso wie im Sperr-Zweig.
                        self._verbindung_verwerfen()
                        if fremde_tx_io:
                            logger.error("fts5_memory: %s — Verbindung mit fremder "
                                         "Transaktion verworfen (%s); Aufrufer muss neu "
                                         "aufsetzen", exc, methode.__name__)
                            raise
                        logger.warning("fts5_memory: %s — Verbindung verworfen, "
                                       "neuer Versuch (%s)", exc, methode.__name__)
                        _transaktion_zuruecksetzen(self)
                        # R20-08: stiller Retry war die halbe Heilung. Die Struktur wird
                        # nachgeprueft und ein Schaden laut gemeldet.
                        _struktur_alarm(self, "disk I/O error")
                        continue
                    # R17-07: Eine Sperre ist voruebergehend. Ohne diesen Zweig blieb die
                    # Verbindung mit in_transaction=True zurueck und war nach EINEM Timeout
                    # fuer den Rest der Prozesslebenszeit schreibunfaehig (der naechste
                    # Lesezugriff machte daraus SQLITE_BUSY_SNAPSHOT bei jedem Write).
                    # Erst zuruecksetzen (Pflicht, auch ohne Retry), dann begrenzt wiederholen.
                    # R19-08: In einer FREMDEN Transaktion ist beides falsch: der rollback
                    # wuerde die Arbeit des Aufrufers verwerfen, und ein Retry kann nicht
                    # gelingen, weil sein Snapshot ungueltig bleibt (BUSY_SNAPSHOT). Der
                    # Aufrufer entscheidet ueber seinen Neustart.
                    fremde_tx = bool(getattr(getattr(self, "_local", None),
                                             "fremde_tx", False))
                    _transaktion_zuruecksetzen(self)
                    if (fremde_tx or not _ist_transiente_sperre(exc)
                            or versuch >= WRITE_RETRIES - 1):
                        raise
                    versuch += 1
                    # R18-10: Nach dem ersten Timeout nur noch kurz warten. Drei volle
                    # 10-s-Timeouts blockierten den Turn gemessen 31,5 s.
                    _setze_busy_timeout(self, RETRY_BUSY_TIMEOUT_MS)
                    time.sleep(WRITE_RETRY_DELAY * versuch)
                    logger.warning("fts5_memory: %s — Versuch %s/%s (%s)",
                                   exc, versuch + 1, WRITE_RETRIES, methode.__name__)

            # R14-01: Den WAL-Inode merkte sich bisher nur add(). Damit hing der Schutz an
            # der Aufrufreihenfolge: ein Store, dessen erster Schreibvorgang add_many,
            # set_meta, log_query oder forget war, hatte gar keinen Stempel. Zentral nach
            # jedem erfolgreichen Lauf (auch lesend — dann ist der aktuelle Inode der
            # richtige) statt in jedem der neun Pfade einzeln.
            # getattr statt self.db_path: der Decorator wird in Tests auf einen Dummy
            # angewendet, der nur das Retry-Verhalten prueft. Ohne Pfad gibt es keinen Stempel.
            pfad = getattr(self, "db_path", None)
            if pfad is not None:
                self._wal_inode_erwartet = _wal_inode(pfad)
            return ergebnis
        finally:
            # Nur nach einem Retry gesenkt — dann wieder den Normalwert setzen, auch wenn
            # der letzte Versuch geworfen hat.
            if versuch:
                _setze_busy_timeout(self, None)

    return wrapper


_ANKER: dict[str, sqlite3.Connection] = {}
# R21-05: Pruefen und Anlegen muessen zusammen atomar sein. Ohne Lock sahen zwei
# gleichzeitig anlegende Threads ein leeres Dict und oeffneten je eine Verbindung; nur
# die letzte blieb erreichbar, die anderen hielten je 3 FDs bis zum Prozessende.
_ANKER_LOCK = threading.Lock()


def _anker_halten(db_path: str) -> None:
    """Eine dauerhafte Verbindung pro DB-Pfad halten (R20-03).

    Ursache der Seitenmischung vom 03.12.2026: Beim Ende einer Agent-Session schloss
    ``Store.close()`` alle Verbindungen. War das die letzte auf der Datei, loeschte SQLite
    die ``-wal``; andere Agenten im selben Prozess bauen ihre Verbindungen lazy auf, also
    hielt in der Luecke niemand die Datei. Der naechste ``_connect()`` legte eine NEUE
    WAL-Generation an, waehrend ein Thread noch auf dem alten Pager stand
    (``disk I/O error``, seitenweise gemischte Tabellen).

    Ein Anker verhindert den „letzten Close" fuer die Lebensdauer des Prozesses. Er haelt
    keine Transaktion und blockiert daher kein VACUUM. Beim Prozessende schliesst ihn
    ``_anker_schliessen``.

    R21-01/02: Der Anker ist keine Einbahnstrasse. Er wird beim Verwerfen der
    Verbindungen erneuert (``_anker_erneuern``) und nie auf eine Datei gelegt, die es
    nicht gibt — sonst legte ``sqlite3.connect`` eine leere DB an oder der Anker hielte
    einen geloeschten Inode, den die Selbstheilung nicht mehr loswird.
    """
    if db_path == ":memory:" or not os.path.exists(db_path):
        return
    with _ANKER_LOCK:
        if db_path in _ANKER:
            return
        try:
            conn = sqlite3.connect(db_path, timeout=10.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error as exc:
            # Kein Anker ist kein Grund, den Store zu verweigern: dann gilt wieder der
            # bisherige Weg mit _wal_besitz_pruefen.
            logger.debug("fts5_memory: WAL-Anker nicht moeglich (%s): %s", db_path, exc)
            return
        _ANKER[db_path] = conn


def _anker_erneuern(db_path: str) -> None:
    """Anker nach WAL-Verlust neu aufsetzen (R21-02).

    Der Anker haelt die Datei-Handles der Generation, mit der er angelegt wurde. Wird die
    ``-wal``/``-shm`` von aussen entfernt oder ersetzt (Restore, ``rm``, Reparatur), bleibt
    seine Verbindung auf den geloeschten Inodes stehen und meldet Gesundheit
    (``SELECT 1``, ``quick_check`` ok), waehrend jede ANDERE Verbindung im Prozess
    dauerhaft ``disk I/O error`` bekommt — auch ein frisches ``sqlite3.connect``. Genau
    das macht die Selbstheilung aus R13-01/R14-01 unwirksam. Deshalb: Anker schliessen
    und auf der aktuellen Datei neu legen.
    """
    _anker_freigeben(db_path)
    _anker_halten(db_path)


def _anker_freigeben(db_path: str) -> None:
    with _ANKER_LOCK:
        conn = _ANKER.pop(db_path, None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass


@atexit.register
def _anker_schliessen() -> None:
    with _ANKER_LOCK:
        conns = list(_ANKER.values())
        _ANKER.clear()
    for conn in conns:
        try:
            conn.close()
        except sqlite3.Error:
            pass


def _struktur_alarm(store: Any, grund: str) -> None:
    """Nach einem IO-Fehler die Seitenstruktur pruefen und laut melden (R20-08).

    ``_heilt_io_fehler`` verwarf bisher die Verbindung und wiederholte still. Ein
    seitenweise beschaedigter Baum (03.12.2026: ``query_log``) blieb damit unsichtbar,
    solange SQLite nicht selbst warf. ``quick_check`` kostet Millisekunden und macht aus
    dem stillen Retry ein sichtbares Signal.
    """
    verbinden = getattr(store, "_connect", None)
    if verbinden is None:
        return
    try:
        conn = verbinden()
        roh = conn.execute("PRAGMA quick_check").fetchall()
    except sqlite3.Error as exc:
        logger.error("fts5_memory: Strukturpruefung nach %s nicht moeglich: %s", grund, exc)
        return
    if len(roh) == 1 and roh[0][0] == "ok":
        return
    detail = "; ".join(str(z[0]) for z in roh[:3])
    store.last_error = f"DB-STRUKTUR: {detail}"
    logger.error("fts5_memory: DB-Struktur nach %s beschaedigt: %s", grund, detail)


class Store:
    """FTS5-Store mit thread-lokalen Verbindungen.

    sqlite3-Connections duerfen nur im erzeugenden Thread benutzt werden. Hermes ruft
    prefetch() und Tool-Aufrufe aus unterschiedlichen Threads auf, deshalb haelt jeder
    Thread seine eigene Verbindung (threading.local). WAL + timeout=10 regeln parallele
    Schreibzugriffe; die Datei bleibt eine einzige.
    """

    def __init__(self, db_path: Optional[str] = None, read_only: bool = False):
        roh = db_path or DEFAULT_DB
        # expanduser hier, nicht beim Aufrufer: "~/mymem/memory.db" aus der Config landete
        # sonst als Verzeichnis "~" unter dem Arbeitsverzeichnis (gemessen), waehrend
        # backup_paths() den expandierten Pfad nannte.
        self.db_path = roh if roh == ":memory:" else os.path.expanduser(str(roh))
        # R14-04: Lesende Werkzeuge (Konflikt-Inventur, Diagnose, Gate-Messung) duerfen
        # die Produktions-DB nicht wie ihre eigene oeffnen. Ein RW-Open checkpointet beim
        # Schliessen die WAL des laufenden Gateways (R13-09); hier wird die Verbindung
        # stattdessen mit mode=ro aufgebaut und die Schema-Init uebersprungen — ein Leser
        # legt nichts an und migriert nichts.
        self.read_only = bool(read_only)
        # R15-06: ":memory:" ist kein Pfad. Der read-only-Zweig baut den URI mit
        # os.path.abspath() und oeffnete damit eine Datei namens ":memory:" im
        # Arbeitsverzeichnis — entweder "unable to open database file" oder, schlimmer,
        # den Inhalt einer zufaelligen Datei dieses Namens. Eine leere In-Memory-DB kann
        # man nicht read-only oeffnen, also lieber klar verweigern.
        if self.read_only and self.db_path == ":memory:":
            raise ValueError("read_only=True ist mit ':memory:' nicht moeglich: es gibt "
                             "keine Datei zum Lesen")
        # R13-09: Kein Test darf die Produktions-DB oeffnen. Schliesst der letzte
        # Fremdprozess seine Verbindung, loescht SQLite die -wal; ein laufender Gateway
        # haelt danach tote Handles und jede Suche endet mit "disk I/O error" (gemessen
        # 02.12.2026: zwei Test-Oeffnungen waehrend der Suite, 28 Datei-Events,
        # Memory-Provider blind). Der Guard greift nur unter pytest — Produktion und
        # die Werkzeuge in tools/ bleiben unberuehrt.
        if (os.environ.get("PYTEST_CURRENT_TEST")
                and self.db_path != ":memory:"
                and os.path.abspath(self.db_path) == os.path.abspath(DEFAULT_DB)):
            raise RuntimeError(
                "Tests duerfen die Produktions-DB nicht oeffnen "
                f"({self.db_path}). Setze dbPath auf tmp_path oder monkeypatche DEFAULT_DB.")
        # Letzter Infrastrukturfehler der Suche (None = alles gut). Ein kaputter Index
        # sieht sonst fuer den Aufrufer genauso aus wie "keine Treffer".
        self.last_error: Optional[str] = None
        if not self.read_only and self.db_path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        # R20-07: Ein Tippfehler im dbPath legte bisher still eine leere DB an — add()
        # meldete Erfolg, search() fand nie wieder etwas, ohne jeden Hinweis.
        # R20-03: Fuer BESTEHENDE Dateien wird ein WAL-Anker gehalten, damit der letzte
        # Verbindungs-Close die -wal nicht unter anderen Agenten wegzieht.
        self.db_neu_angelegt = (not self.read_only
                                and self.db_path != ":memory:"
                                and not os.path.exists(self.db_path))
        if not self.read_only and self.db_path != ":memory:":
            if self.db_neu_angelegt:
                logger.warning("fts5_memory: neue Datenbank angelegt (%s) — kein Bestand "
                               "vorhanden, alle frueheren Fakten fehlen in dieser Datei",
                               self.db_path)
            else:
                _anker_halten(self.db_path)
        self._local = threading.local()
        # Inode der WAL nach dem letzten erfolgreichen Schreibvorgang. Weicht er ab, hat
        # der Prozess den Besitz an der WAL verloren (siehe _wal_besitz_pruefen).
        self._wal_inode_erwartet: Optional[int] = None
        # Verwerfen ist kooperativ: _verbindung_verwerfen() erhoeht die Generation, jeder
        # Thread erneuert beim naechsten _connect() seine EIGENE Verbindung. Fremde
        # Verbindungen zu schliessen war ein Use-after-free (SIGSEGV in 0.1.26).
        self._generation = 0
        # Registrierte Verbindungen aller Threads: ohne diese Liste koennte close() nur
        # die eigene Verbindung schliessen und die uebrigen Handles blieben offen.
        self._all_conns: list[sqlite3.Connection] = []
        # Besitzer-Thread je Verbindung. Hermes ruft prefetch() pro Turn aus einem neuen
        # Thread; ohne diese Zuordnung bleibt pro Turn eine Verbindung (2 FDs) bis zum
        # Prozessende offen. _reap_dead_threads() sammelt die Handles beendeter Threads ein.
        self._conn_owner: dict[int, threading.Thread] = {}
        self._conn_lock = threading.Lock()
        self._migrated = False
        # R25-3 (15afe93b): Meldet das Store-Objekt aus _DIRTY_STORES ab, auch wenn es
        # ohne close() stirbt. Ohne ihn blieb die id() liegen und CPython vergibt Ids
        # wieder — ein spaeterer Store galt dann als "anderer Schreiber".
        self._dirty_finalizer: Optional[weakref.finalize] = None
        # Instanzwert statt Klassenkonstante: Tests und Sonderfaelle koennen eine kleinere
        # Grenze setzen, ohne das Klassenattribut zu ueberschreiben.
        self.query_log_max_rows = self.QUERY_LOG_MAX_ROWS
        self._stats_cache: Optional[tuple[tuple, dict[str, Any]]] = None
        # Wahr, sobald dieses Store-Objekt weiss, dass der FTS-Index in Ordnung ist:
        # entweder der Stempel passte (der Vorlauf hat geprueft und seither hat sich
        # nichts geaendert) oder integrity_check() hat in diesem Prozess bestanden.
        # Nur dann darf close() den "sauber beendet, Index geprueft"-Stempel schreiben.
        # Vorher stempelte close() auch eine UEBERSPRUNGENE Pruefung als bestanden und
        # der naechste Start uebersprang integrity_check() dauerhaft — ein kaputter
        # Index blieb unsichtbar (R6-3, gemessen: 0 Treffer, last_error None).
        self._index_geprueft = False
        # R22-A3: Der frueher hier stehende Prozess-Latch ist entfallen. Der Marker wird
        # jetzt bei jedem Write IN der Nutz-Transaktion geschrieben (kein eigener Commit,
        # kein Latch) und rollt mit ihr zurueck — ein abgebrochener Write hinterlaesst
        # also nie ein falsches "sauber".
        # schema_version fuer die Diagnose-Datei (wird in close() vor dem Schliessen gelesen).
        self._stamp_schema: Optional[int] = None
        # Der SUCHINDEX-Alarm aus einer blockierten Schema-Init ist erledigt, sobald
        # eine MATCH-Query nachweislich laeuft (R6-4).
        self._init_alarm = False
        if self.read_only:
            # Kein Schema, keine Migration, kein Backup, kein Stempel: ein Leser aendert
            # nichts. Fehlt die DB oder das Schema, scheitert die erste Query — das ist
            # die ehrliche Antwort und kein stiller Neuaufbau.
            return
        try:
            self._init_schema()
        except Exception:
            # Migration/Setup gescheitert: die bereits geoeffnete Verbindung darf nicht
            # als Leck zurueckbleiben (ResourceWarning, offenes WAL-Handle).
            # OHNE Stempel: der beschreibt sonst den kaputten Zustand als "geprueft" und
            # der naechste Start ueberspringt integrity_check().
            self.close(write_stamp=False)
            raise

    # ---------------------------------------------------------------- intern
    def _verbindung_verwerfen(self) -> None:
        """Verbindungen erneuern — kooperativ, ohne fremde Threads zu schliessen.

        Historie: 0.1.26 schloss hier ALLE Verbindungen aller Threads. Das war ein
        Use-after-free: Griff der Verwerfer eine Verbindung ab, mit der ein anderer
        Thread mitten in ``execute()`` stand, beendete CPython den Prozess mit SIGSEGV
        (gemessen 01.12.2026: 3/3 und 5/5 Laeufe exit 139) — der Docstring versprach
        "einen ProgrammingError", es gab keinen.

        Jetzt erhoeht die Methode nur eine Generation und schliesst die EIGENE
        Verbindung. Jeder Thread merkt beim naechsten ``_connect()``, dass seine
        Generation veraltet ist, und erneuert seine Verbindung selbst. Ergebnis ist
        dasselbe (nach dem Verwerfen arbeitet jeder Thread auf einem frischen Handle),
        nur ohne Zugriff auf fremde Objekte.
        """
        with self._conn_lock:
            self._generation += 1
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        self._local.generation = None
        # R23-N1: Die Datei-Identitaet gehoert zur konkreten Verbindung. Bleibt sie
        # stehen, gilt die neue Inode als "bekannt", obwohl die naechste Verbindung
        # wieder auf der aktuellen Datei sitzt — die Pruefung waere dauerhaft blind.
        self._local.db_ident = None
        self._abmelden(conn)
        # R20-14: Der gemerkte Vorher-Wert gehoert zu DIESER Verbindung. Bleibt er stehen,
        # schreibt der naechste Retry ihn auf die neue Verbindung und verwirft ein extern
        # gesetztes Timeout, das nie gelesen wurde.
        self._local.busy_timeout_vorher = None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
        # R21-02: Der Anker dieser DB haelt die Datei-Handles der alten WAL-Generation.
        # Bleibt er stehen, bekommt JEDE neue Verbindung dieses Prozesses dauerhaft
        # "disk I/O error" (auch ein frisches sqlite3.connect) — die Selbstheilung waere
        # damit tot. Also: Anker schliessen und auf der aktuellen Datei neu legen.
        if not self.read_only and self.db_path != ":memory:":
            _anker_erneuern(self.db_path)

    def _wal_besitz_pruefen(self) -> None:
        """Besitz an der aktuellen WAL verloren? Dann alle Verbindungen neu aufbauen.

        Gemessen 01.12.2026: Nach einem Restore hielten die Verbindungen geloeschte
        ``-wal``-Inodes; die *aktuelle* WAL gehoerte dem Prozess nicht mehr. Jeder andere
        Prozess (Skript, Bench, Cron), der die DB schloss, loeschte sie. Lesen lief
        weiter (Hauptdatei), Schreiben scheiterte. Der Inode-Vergleich kostet ~10 us und
        erkennt den Verlust, BEVOR SQLite ``disk I/O error`` wirft.
        """
        if self.read_only:
            # Ein Leser besitzt keine WAL und hat nichts neu aufzubauen; ein Verwurf
            # wuerde nur sinnlos Verbindungen schliessen.
            return
        erwartet = self._wal_inode_erwartet
        jetzt = _wal_inode(self.db_path)
        if erwartet is None:
            # R14-01: Bisher stieg die Pruefung hier aus. Der Stempel entsteht beim
            # Verbindungsaufbau — zu einem Zeitpunkt, an dem die -wal einer frisch
            # angelegten DB noch gar nicht existiert; gesetzt hat ihn danach nur add().
            # Bei jedem frisch geoeffneten Store (Gateway-Start, importer-Lauf) war der
            # Schutz damit fuer die gesamte Lebensdauer aus, und nach einem WAL-Verlust
            # schrieben set_meta/log_query/forget/forget_content in den geloeschten
            # Inode: die Methode meldete "ok", eine fremde Verbindung bekam
            # "disk I/O error" (gemessen 02.12.2026, vier von vier Pfaden).
            # Also: die JETZT vorhandene WAL adoptieren, statt gar nichts zu pruefen.
            self._wal_inode_erwartet = jetzt
            return
        if jetzt != erwartet:
            logger.warning("fts5_memory: WAL-Inode gewechselt (%s -> %s) — Verbindungen "
                           "werden neu aufgebaut", erwartet, jetzt)
            self._verbindung_verwerfen()
            self._wal_inode_erwartet = None

    def _datei_identitaet_pruefen(self) -> None:
        """Zeigt die eigene Verbindung noch auf die Datei, die am Pfad liegt?

        R23-N1: ``_wal_besitz_pruefen`` kennt nur den WAL-Inode. Bleibt die ``-wal``
        beim Ersetzen der Hauptdatei liegen, ist der WAL-Inode unveraendert und die
        Pruefung schweigt — die Verbindung arbeitet dann auf einer geloeschten Inode
        (``/proc/self/fd``: "… (deleted)"), und ihre Commits landen in der gemeinsamen
        WAL, deren Frames auf die NEUE Datei angewendet werden. Gemessen 10.12.2026:
        jeder Eintrag doppelt in der Suche (2 statt 1), Inhaltstabelle korrekt,
        ``quick_check`` gruen — also ein Schaden, den keine Integritaetspruefung sieht.

        Verglichen wird ``(st_dev, st_ino)`` der Datei am Pfad mit dem Wert, der beim
        Aufbau DIESER Verbindung galt. Abweichung heisst: die Datei wurde ersetzt
        (Restore, ``os.replace``) — die Verbindung wird verworfen und auf der aktuellen
        Datei neu aufgebaut, bevor geschrieben wird.
        """
        if self.db_path == ":memory:":
            return
        erwartet = getattr(self._local, "db_ident", None)
        jetzt = _datei_identitaet(self.db_path)
        if erwartet is None:
            # Erste Verbindung, oder die Datei existierte beim Aufbau noch nicht
            # (Neuanlage): die JETZT liegende Inode ist die Referenz.
            self._local.db_ident = jetzt
            return
        if jetzt != erwartet:
            logger.warning("fts5_memory: DB-Datei ersetzt (Identitaet %s -> %s) — "
                           "Verbindungen werden neu aufgebaut", erwartet, jetzt)
            self._verbindung_verwerfen()
            self._local.db_ident = None

    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if (conn is not None
                and getattr(self._local, "generation", None) != self._generation):
            # Ein anderes Verwerfen hat die Generation erhoeht: dieser Thread erneuert
            # seine EIGENE Verbindung (kooperativ, kein Zugriff auf fremde Objekte).
            logger.debug("fts5_memory: Generation veraltet — eigene Verbindung wird erneuert")
            self._abmelden(conn)
            try:
                conn.close()
            except sqlite3.Error:
                pass
            conn = None
            self._local.conn = None
        if conn is not None and not self._conn_usable(conn):
            # close() hat diese Verbindung geschlossen, konnte aber nur das thread-local
            # des Aufrufers leeren. Ohne diese Pruefung gaebe dieser Thread die
            # geschlossene Verbindung zurueck und jede Suche wuerde ProgrammingError
            # werfen — der Docstring von close() verspricht das Gegenteil.
            logger.debug("fts5_memory: geschlossene Verbindung ersetzt (Thread-Wiederverwendung)")
            conn = None
            self._local.conn = None
        if conn is not None:
            # R23-N1: Zuerst die Hauptdatei-Identitaet — der WAL-Inode allein ist blind,
            # wenn die DB ersetzt wird und die -wal liegen bleibt.
            self._datei_identitaet_pruefen()
            conn = getattr(self._local, "conn", None)
        if conn is not None:
            # Besitz an der WAL verloren? Die Datei kann unter dem laufenden Prozess
            # verschwinden (Restore, fremder Checkpoint, journal_mode-Wechsel). Ohne
            # diese Pruefung schreiben alle Pfade in den geloeschten Inode: das Commit
            # gelingt, eine NEUE Verbindung bekommt danach "disk I/O error"
            # (R13-01, gemessen 2/2). Zentral hier statt je Pfad: von neun Schreibpfaden
            # rief bisher nur add() die Pruefung, der CHANGELOG versprach sie fuer alle.
            self._wal_besitz_pruefen()
            conn = getattr(self._local, "conn", None)
        if conn is None:
            # check_same_thread=False, damit close() beim Shutdown auch die Verbindungen
            # der anderen Threads einsammeln kann. Benutzt wird jede Connection weiterhin
            # ausschliesslich von dem Thread, der sie angelegt hat (thread-local) — das
            # flag erlaubt nur das Schliessen, nicht paralleles Arbeiten.
            if self.read_only:
                # R14-04: mode=ro statt RW. Ein RW-Open checkpointet beim Schliessen die
                # WAL des laufenden Gateways (R13-09); ein Leser braucht das nicht und
                # darf es nicht ausloesen. Kein PRAGMA journal_mode/synchronous: beide
                # fassen die Datei an.
                # R21-16: pathname2url haelt '#' und '?' im Pfad aus der URI. Vorher
                # begann ein '#' ein Fragment: der Pfad wurde abgeschnitten, mode=ro fiel
                # weg und SQLite legte eine Phantom-Datei an ("no such table").
                conn = sqlite3.connect(
                    "file:" + pathname2url(os.path.abspath(self.db_path)) + "?mode=ro",
                    uri=True, timeout=10.0, check_same_thread=False)
            else:
                conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            if not self.read_only:
                if self.db_path != ":memory:":
                    try:
                        conn.execute("PRAGMA journal_mode=WAL")
                    except sqlite3.OperationalError:
                        # read-only DB (Restore, Verify, Read-Replica): im vorhandenen
                        # Journal-Modus weiterarbeiten, statt den Store zu verweigern.
                        logger.debug("fts5_memory: journal_mode nicht aenderbar (read-only?)")
                try:
                    conn.execute("PRAGMA synchronous=NORMAL")
                except sqlite3.OperationalError:
                    # Ein nicht setzbares Tuning-Pragma darf den Store nicht verweigern.
                    # Achtung: das macht die Datei noch nicht read-only-tauglich — im
                    # WAL-Modus braucht schon das Oeffnen Schreibzugriff auf die -shm.
                    logger.debug("fts5_memory: synchronous nicht setzbar (read-only?)")
            self._local.conn = conn
            self._local.generation = self._generation
            self._reap_dead_threads()
            with self._conn_lock:
                self._all_conns.append(conn)
                self._conn_owner[id(conn)] = threading.current_thread()
            if _TRACE:
                logger.info("fts5 trace: connect thread=%s total=%d wal_inode=%s",
                            threading.current_thread().name, len(self._all_conns),
                            _wal_inode(self.db_path))
            # Der Inode, den DIESE Verbindung kennt. Der naechste _connect() vergleicht
            # ihn; nur so faellt ein Besitzverlust auf, bevor geschrieben wird (R13-01).
            self._wal_inode_erwartet = _wal_inode(self.db_path)
            # R23-N1: Identitaet der Hauptdatei, auf der DIESE Verbindung sitzt.
            self._local.db_ident = _datei_identitaet(self.db_path)
        return conn

    def _reap_dead_threads(self) -> None:
        """Verbindungen beendeter Threads schliessen.

        Hermes ruft ``prefetch()`` pro Turn aus einem frischen Thread. Jede Verbindung
        blieb bisher in ``_all_conns``, bis der Prozess endet — gemessen 2 Dateideskriptoren
        pro Turn (60 Turns = +120 FDs). Bei ``ulimit -n`` 4096 laeuft ein langlebiger
        Prozess damit in EMFILE, und jede weitere Suche scheitert.

        Geprueft wird gegen das Thread-Objekt, nicht gegen ``threading.get_ident()``:
        Idents werden nach dem Ende eines Threads wiederverwendet, ein Ident-Vergleich
        wuerde eine tote Verbindung dann faelschlich als lebendig einstufen.
        """
        with self._conn_lock:
            for conn in list(self._all_conns):
                besitzer = self._conn_owner.get(id(conn))
                if besitzer is None or besitzer.is_alive():
                    continue
                self._all_conns.remove(conn)
                self._conn_owner.pop(id(conn), None)
                try:
                    conn.close()
                except sqlite3.Error:  # bereits geschlossen
                    pass

    def _abmelden(self, conn: Optional[sqlite3.Connection]) -> None:
        """Verbindung aus der Prozess-Registry nehmen (R22-01).

        Seit ``close()`` fremde Verbindungen nicht mehr einsammelt, muss jeder Thread
        seine alte Verbindung selbst abmelden, sonst waechst ``_all_conns`` mit toten
        Handles (und ``_reap_dead_threads`` prueft sie bei jedem Connect mit).
        """
        if conn is None:
            return
        with self._conn_lock:
            self._all_conns = [c for c in self._all_conns if c is not conn]
            self._conn_owner.pop(id(conn), None)

    @staticmethod
    def _conn_usable(conn: sqlite3.Connection) -> bool:
        """True, solange die Verbindung benutzbar ist.

        Python hat kein ``is_closed``-Flag; ein Ein-Zeilen-SELECT ist die billigste
        verlaessliche Probe (Mikrosekunden) und die einzige, die auch eine von einem
        fremden Thread geschlossene Verbindung erkennt.
        """
        try:
            conn.execute("SELECT 1")
            return True
        except sqlite3.ProgrammingError:
            return False
        except sqlite3.Error:
            # Andere Fehler (busy, korrupt) sind keine "geschlossen"-Aussage — die
            # Verbindung bleibt, der eigentliche Fehler kommt an der Operation.
            return True

    def _file_stamp(self) -> tuple[int, ...]:
        """(mtime_ns, size) von DB und WAL-Datei als Cache-Schluessel.

        WAL ist Pflicht: im WAL-Modus schreibt ein zweiter Prozess seine Commits in
        ``memory.db-wal``, die mtime der Hauptdatei bleibt dabei unveraendert.
        """
        stamp: list[int] = []
        for path in (self.db_path, self.db_path + "-wal"):
            try:
                info = os.stat(path)
                stamp.extend((info.st_mtime_ns, info.st_size))
            except OSError:
                stamp.extend((0, 0))
        return tuple(stamp)

    def _stamp_token(self, schema_version: Optional[int] = None) -> str:
        """Inhalt der Diagnose-Datei ``.fts-check`` (R21-01, Format v2).

        Frueher war das ein Fingerabdruck aus mtime/Groesse von DB und ``-wal``. Mit dem
        WAL-Anker taugt er nicht mehr: der Anker haelt die ``-wal`` am Leben, ihr Loeschen
        beim Prozessende aendert mtime und Groesse der Hauptdatei, und der naechste Start
        haette JEDEN Index neu geprueft (390–865 ms auf 43 MB). ``PRAGMA schema_version``
        steht dagegen IN der Datei und aendert sich nur bei DDL — also genau dann, wenn ein
        Fremdprozess am Schema dreht (z. B. ein DROP TABLE wie in R5-9).
        """
        if schema_version is None:
            try:
                wert = self._connect().execute("PRAGMA schema_version").fetchone()
            except sqlite3.Error:
                return "v2:?"
            if wert is None or wert[0] is None:
                return "v2:?"
            schema_version = int(wert[0])
        return f"v2:{int(schema_version)}"

    def _stamp_matches(self) -> bool:
        """True, wenn der Vorlauf sauber beendet wurde (R21-01).

        Drei Bedingungen: ``meta.clean_shutdown='1'`` (close() setzt sie, der erste echte
        Write im Prozess loescht sie), die Diagnose-Datei hat das aktuelle Format und ihre
        ``schema_version`` passt zur DB (DDL von aussen faellt damit auf; wer die Datei
        loescht, erzwingt eine Vollpruefung).
        """
        if self.db_path == ":memory:":
            return False
        try:
            with open(self.db_path + ".fts-check", encoding="utf-8") as fh:
                datei = fh.read().strip()
        except OSError:
            return False
        try:
            conn = self._connect()
            if datei != self._stamp_token(conn.execute(
                    "PRAGMA schema_version").fetchone()[0]):
                return False
            row = conn.execute(
                "SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
        except sqlite3.Error:
            return False
        return row is not None and str(row[0]) == "1"

    def _mark_dirty(self, conn: Optional[sqlite3.Connection] = None) -> None:
        """Merkt "nicht sauber beendet" in der DB — mit der PID des Schreibers.

        R22-A3: Kein Prozess-Latch mehr. Frueher setzte das Flag ``_dirty_marked`` schon
        vor dem Versuch; nach einem Sperr-Fehler oder einem Rollback blieb es stehen, und
        der naechste Write schrieb ohne Marker (gemessen: naechster Start prüfte 0x).
        Jetzt wird bei jedem Write IN der laufenden Transaktion geschrieben — der Marker
        committet mit ihr und rollt mit ihr zurueck.

        R22-A4/A5: Der Wert traegt die PID (``0:<pid>``). Nur wer diesen Wert selbst
        gesetzt hat, darf ihn in ``close()`` auf ``1`` heben; ein zweiter Store im selben
        Prozess verhindert das ueber ``_DIRTY_STORES``. Vorher ueberschrieb der Close
        eines zweiten Stores bzw. Prozesses das ``0`` eines noch schreibenden.

        Fehlt der Aufruf in einem Pfad, ist die Folge harmlos: der naechste Start prueft
        dann wie vor 0.1.56.
        """
        if self.read_only or self.db_path == ":memory:":
            return
        try:
            conn = conn or self._connect()
            eigene_pid = f"0:{os.getpid()}"
            # Idempotent: steht der eigene Marker schon, ist kein zweiter Write noetig.
            # Sonst war jeder unveraenderte replace_origins-Lauf ein Schreibvorgang
            # (Test: "unveraenderter Lauf muss schreibfrei sein").
            row = conn.execute(
                "SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
            if row is None or str(row[0]) != eigene_pid:
                conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('clean_shutdown', ?)",
                    (eigene_pid,))
                # R22-A3a: KEIN eigener Commit. Der Marker gehoert in die Transaktion des
                # Schreibpfads, die ihn mitcommittet und bei Rollback mitnimmt (A3). Ein
                # Commit hier kostete pro add() ein zusaetzliches fsync und verschluckte
                # den Commit-Fehler des Aufrufers (R20-15: add() warf nicht mehr).
        except sqlite3.Error as exc:  # pragma: no cover - gesperrte DB
            logger.debug("fts5_memory: clean_shutdown nicht setzbar: %s", exc)
            return
        schluessel = os.path.abspath(self.db_path)
        _dirty_registrieren(schluessel, id(self))
        if self._dirty_finalizer is None:
            # R25-3: Der Finalizer laeuft bei GC VOR der Freigabe des Objekts, die id()
            # ist zu diesem Zeitpunkt also noch eindeutig.
            self._dirty_finalizer = weakref.finalize(
                self, _dirty_abmelden, schluessel, id(self))

    def _set_clean_flag(self) -> None:
        """Setzt ``clean_shutdown='1'`` auf einer eigenen, kurzlebigen Verbindung.

        R22-02: Frueher wurde die aelteste Verbindung aus ``_all_conns`` benutzt — oft
        die eines anderen Threads. ``commit()`` dort committete dessen offene halbe
        Transaktion (gemessen: halbfertige Zeile persistiert, Rollback danach
        ``ProgrammingError``); die Transaktionen der uebrigen Verbindungen rollte
        ``conn.close()`` still zurueck. Der Flag-Write oeffnet darum seine EIGENE
        Verbindung mit kurzem Timeout (R22-08) und ``mode=rw``: eine weggeschobene Datei
        fuehrt zu einem Fehler statt zu einer leeren Phantom-DB (R22-06/07), und eine
        neue Verbindung im Thread-Local bleibt aus (R22-06).

        Der Write ist reine Diagnose. Scheitert er, bleibt ``'0'`` stehen und der
        naechste Start prueft den Index wie vor 0.1.56.
        """
        if self.read_only or self.db_path == ":memory:" or not os.path.exists(self.db_path):
            return
        conn: Optional[sqlite3.Connection] = None
        eigene_pid = f"0:{os.getpid()}"
        schluessel = os.path.abspath(self.db_path)
        try:
            conn = sqlite3.connect(
                "file:" + pathname2url(schluessel) + "?mode=rw",
                uri=True, timeout=CLEAN_FLAG_TIMEOUT_S)
            conn.execute(f"PRAGMA busy_timeout={int(CLEAN_FLAG_TIMEOUT_S * 1000)}")
            # R22-A4/A5: Wert und Registry entscheiden, ob dieser Close die DB als sauber
            # markieren darf. ``0:<fremde pid>`` heisst: ein anderer Prozess schreibt noch
            # (oder ist abgestuerzt) — dann bleibt das 0 stehen und der naechste Start
            # prueft. Ein zweiter Store im selben Prozess steht in _DIRTY_STORES.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
            wert = str(row[0]) if row is not None and row[0] is not None else ""
            andere = _dirty_offen(schluessel, ausser=id(self))
            # R25-3 (506b69b2): Ein Marker mit TOTER PID ist kein Schreiber mehr. Vorher
            # blieb er fuer immer stehen und jeder Start zahlte den integrity_check
            # (Live-DB: 0,8–1,0 s). Ein 0: einer LEBENDEN fremden PID bleibt tabu.
            fremd_tot = wert.startswith("0:") and wert != eigene_pid and not _pid_lebt(wert)
            # R26-A9: '1' heisst "Index geprueft". Nach einem Rebuild ist der Stempel
            # entwertet (self._index_geprueft False) — dann darf der Close nicht wieder
            # "sauber" schreiben, sonst ueberspringt der naechste Start die Pruefung.
            if (wert in ("", "1", eigene_pid) or fremd_tot) and not andere and self._index_geprueft:
                conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES('clean_shutdown', '1')")
                conn.commit()
                # Fuer die Diagnose-Datei, die erst NACH dem Schliessen geschrieben wird.
                self._stamp_schema = conn.execute("PRAGMA schema_version").fetchone()[0]
            else:
                conn.rollback()
                logger.debug("fts5_memory: clean_shutdown bleibt stehen (Wert %r, andere "
                             "Schreiber: %s)", wert, andere)
        except sqlite3.Error as exc:  # pragma: no cover - gesperrte DB
            logger.debug("fts5_memory: clean_shutdown nicht setzbar: %s", exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    def _write_stamp(self) -> None:
        """Schreibt den Diagnose-Stempel ``.fts-check`` (nur Datei, keine DB-Verbindung)."""
        if self.db_path == ":memory:" or self.read_only:
            return
        if self._stamp_schema is None:
            # R22-06: Ohne Schema-Wert (Flag-Write gescheitert) oeffnete
            # ``_stamp_token(None)`` ueber ``_connect()`` eine NEUE Verbindung. close()
            # hinterliess damit ein lebendes Handle samt WAL — bei weggeschobener Datei
            # sogar eine leere Phantom-DB (R22-07). Der Stempel ist reine Diagnose:
            # lieber keiner als ein Nebenwirkungs-Open im Shutdown.
            return
        token = self._stamp_token(self._stamp_schema)
        try:
            with open(self.db_path + ".fts-check", "w", encoding="utf-8") as fh:
                fh.write(token)
        except OSError:
            pass

    def _db_version(self) -> int:
        """``PRAGMA user_version`` der Datei (0 = jede DB von vor 0.1.14)."""
        try:
            return int(self._connect().execute("PRAGMA user_version").fetchone()[0])
        except (sqlite3.Error, TypeError):  # pragma: no cover - defekte Datei
            return 0

    def _schema_aktuell(self) -> bool:
        """True, wenn Schema und Migrationen schon aktuell sind — rein lesend.

        Geprueft wird die Struktur, nicht nur ``user_version``: eine DB aus 0.1.13 hat
        user_version 0, ist aber vollstaendig. Sie darf ohne Schreibsperre oeffnen.
        ``user_version`` > SCHEMA_VERSION heisst: neuere Version, nicht anfassen.
        """
        conn = self._connect()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                return False
            namen = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','trigger')")}
            if not all(objekt in namen for objekt in _PFLICHT_OBJEKTE):
                return False
            # table_xinfo: fold ist eine generierte Spalte und fehlt in table_info.
            spalten = {row[1] for row in conn.execute("PRAGMA table_xinfo(entries)")}
            # R23-B4: ohne fold ist der Index nicht ß-fest — als "nicht aktuell" behandeln,
            # sonst laeuft _migrate auf einer DB mit passender user_version nie.
            if "skill" not in spalten or "fold" not in spalten:
                return False
            return not self._has_global_hash_unique(conn)
        except sqlite3.Error:
            return False

    def _backup_vor_migration(self, conn: sqlite3.Connection) -> Optional[str]:
        """Kopie der DB vor ``executescript``/Migration. ``None`` = nichts zu sichern.

        Nutzt die Backup-API von sqlite3 statt eines Datei-cp: sie sieht den committeten
        WAL-Stand. Am 30.11.2026 brach eine Migration auf einer halb migrierten DB ab
        (``database disk image is malformed``); die einzige Sicherung war zufaellig die
        des Cron-Laufs. Ein Migrationslauf darf nie ohne Rueckweg beginnen.

        Wirft bei Fehlschlag — der Aufrufer migriert dann **nicht**. Ein volles
        Dateisystem soll den Store laut ausfallen lassen, statt still das Schema zu
        verbiegen.
        """
        pfad = self.db_path
        if pfad == ":memory:" or not os.path.exists(pfad):
            return None
        # Nur sichern, wenn es Nutzdaten gibt. Ein frischer Store (Schema, 0 Zeilen) braucht
        # keine Kopie; eine UNLESBARE DB dagegen erst recht — dort faellt der COUNT aus und
        # wir sichern trotzdem.
        try:
            if conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0:
                return None
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return None          # noch kein Schema angelegt: nichts zu retten
            # alles andere (malformed, locked) -> sichern ist hier besonders wichtig
        ziel = f"{pfad}{MIGRATION_BACKUP_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}"
        # In eine TEMP-Datei sichern und erst nach erfolgreicher Pruefung umbenennen.
        # Vorher entstand die Datei sofort unter dem offiziellen Namen; brach der Lauf ab
        # (SIGKILL, volles FS, Backup-Fehler), blieb eine 0-Byte-"Sicherung" stehen, die
        # bei der Rotation eine intakte aeltere verdraengte. Gemessen 01.12.2026: fuenf
        # .bak-migr-Dateien im Live-Verzeichnis, ALLE 0 Bytes.
        temp = f"{ziel}.tmp-{os.getpid()}"
        sicherung = sqlite3.connect(temp)
        try:
            conn.backup(sicherung)
            # Pruefen statt hoffen: Integritaet und Zeilenzahl der Kopie.
            try:
                erwartet = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            except sqlite3.OperationalError:
                erwartet = None       # unlesbare Quelle: Inhalt nicht vergleichbar
            zustand = sicherung.execute("PRAGMA integrity_check").fetchone()[0]
            if zustand != "ok":
                raise RuntimeError(f"Migrationssicherung nicht integer: {zustand}")
            if erwartet is not None:
                kopiert = sicherung.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
                if kopiert != erwartet:
                    raise RuntimeError("Migrationssicherung unvollstaendig: "
                                       f"{kopiert} von {erwartet} Zeilen")
        except Exception:
            try:
                sicherung.close()
            finally:
                try:
                    os.remove(temp)
                except OSError:
                    pass
            raise
        sicherung.close()
        os.replace(temp, ziel)        # atomar: vollstaendig oder gar keine Datei
        self._migrations_backups_rotieren()
        return ziel

    def _migrations_backups_rotieren(self) -> None:
        """Nur die letzten ``MIGRATION_BACKUP_KEEP`` Sicherungen behalten.

        Ohne Deckel waechst das Verzeichnis bei einem wiederholt abbrechenden
        Migrationslauf um 40 MB pro Start.
        """
        verzeichnis = os.path.dirname(self.db_path) or "."
        praefix = os.path.basename(self.db_path) + MIGRATION_BACKUP_PREFIX
        try:
            vorhanden = [f for f in os.listdir(verzeichnis)
                         if f.startswith(praefix) and ".tmp-" not in f]
        except OSError:
            return
        # 0-Byte-Reste alter Laeufe werden geloescht, nicht als "Sicherung" gezaehlt:
        # sie wuerden bei der Auswahl nach Alter eine intakte Datei verdraengen
        # (gemessen 01.12.2026: fuenf 0-Byte-Dateien, keine brauchbare Sicherung).
        brauchbar: list[tuple[float, str]] = []
        for datei in vorhanden:
            pfad = os.path.join(verzeichnis, datei)
            try:
                if os.path.getsize(pfad) > 0:
                    brauchbar.append((os.path.getmtime(pfad), datei))
                else:
                    os.remove(pfad)
            except OSError:
                continue
        # Nach ALTER sortieren, nicht nach Namen: Zeitstempel koennen bei gleicher
        # Sekunde kollidieren, und ein Name sagt nichts ueber die Vollstaendigkeit.
        for _, datei in sorted(brauchbar)[:-MIGRATION_BACKUP_KEEP]:
            try:
                os.remove(os.path.join(verzeichnis, datei))
            except OSError:
                pass

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            version = self._db_version()
            if version > SCHEMA_VERSION:
                # Die Datei stammt aus einer NEUEREN Plugin-Version (Downgrade, zweiter
                # Rechner). Hier darf nichts geschrieben werden: vorher setzte
                # executescript den Stempel auf 3 zurueck, die neuere Schema-Version war
                # damit geloescht und ein spaeteres Release hielt die DB fuer migriert
                # (R6-7, gemessen: user_version 4 -> 3).
                self._migrated = True
                logger.warning(
                    "fts5_memory: DB-Schema v%s ist neuer als dieses Plugin (v%s) — keine "
                    "Migration, kein Schema-Schreiben", version, SCHEMA_VERSION)
                return
            # Sicherung VOR jeder Schema-Arbeit (Version-Bump oder fehlende Objekte).
            # Scheitert sie, wird nicht migriert: lieber ein sichtbar ausgefallener Store
            # als ein halb verbogenes Schema.
            if version < SCHEMA_VERSION or not self._schema_aktuell():
                try:
                    sicherung = self._backup_vor_migration(conn)
                except Exception as exc:
                    raise RuntimeError(
                        f"Sicherung vor Migration fehlgeschlagen ({type(exc).__name__}: "
                        f"{exc}) — DB bleibt unveraendert") from exc
                if sicherung:
                    logger.info("fts5_memory: Sicherung vor Migration: %s", sicherung)
            if not self._schema_aktuell():
                # executescript() nur bei Bedarf: schon das Parsen von
                # "CREATE TABLE IF NOT EXISTS" beginnt eine Write-Transaktion. Lief
                # gerade ein Reindex, scheiterte der Start eines neuen Stores nach dem
                # busy_timeout mit "database is locked" (Teil von R5-2).
                conn.executescript(SCHEMA)
            if not self._migrated:
                # _migrate() ist NICHT optional: hier laufen die Daten-Backfills und die
                # Stempel-Reparatur (fehlender .fts-check -> integrity_check + rebuild).
                self._migrate(conn)
                # Stempel ERST nach erfolgreicher Migration. Vorher stand er davor: brach
                # _migrate() ab, galt die DB beim naechsten Start als fertig migriert
                # (0.1.21: halb migriert, user_version 4, Spalten fehlten).
                conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                self._migrated = True
            if version != SCHEMA_VERSION:
                # Auch eine vollstaendige Alt-DB (user_version 0, alles bis 0.1.13) bekommt
                # den Versionsstempel. Ohne ihn kann ein kuenftiger SCHEMA_VERSION-Bump sie
                # nie invalidieren — sie saehe immer wie "Version 0, also migrieren" aus.
                # Read-only: still ueberspringen, das ist kein Fehlerfall.
                try:
                    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                except sqlite3.OperationalError as exc:
                    logger.debug("fts5_memory: user_version nicht setzbar (%s)", exc)
            conn.commit()
        except sqlite3.OperationalError as exc:
            if not _ist_sperre(exc):
                raise
            # locked/read-only/full: Reparatur jetzt nicht moeglich. Der Store bleibt
            # offen und meldet den Ausfall, statt den Aufrufer ohne Store zu lassen.
            self._migrated = True
            self.last_error = f"SUCHINDEX: Schema nicht initialisierbar ({exc})"
            self._init_alarm = True
            logger.warning("fts5_memory: Schema-Init blockiert: %s", exc)
        # Hier KEIN _write_stamp(): der Stempel beschreibt den Zustand NACH einem
        # sauberen Schliessen (WAL gecheckpointet). Wuerde er hier nach dem Connect
        # geschrieben, enthielte er die frisch angelegte WAL und der naechste Start
        # waere nie ein Treffer.


    @staticmethod
    def _has_global_hash_unique(conn: sqlite3.Connection) -> bool:
        """True, wenn entries noch den alten globalen UNIQUE(hash) traegt."""
        for row in conn.execute("PRAGMA index_list(entries)"):
            # (seq, name, unique, origin, partial); unique=1 und origin='u' = Tabellen-Constraint
            if len(row) < 4 or not row[2]:
                continue
            cols = [r[0] for r in conn.execute(
                "SELECT name FROM pragma_index_info(?)", (row[1],))]
            if cols == ["hash"]:
                return True
        return False

    def _migrate_hash_norm(self, conn: sqlite3.Connection) -> int:
        """Hashe auf die normalisierte Form bringen — R27-B8.

        Laeuft genau einmal (Marker ``hash_norm_version``). Zwei Zeilen mit demselben
        Origin koennen sich NUR in Leerzeichen oder Unicode-Form unterscheiden; nach der
        Normalisierung tragen sie denselben ``(hash, origin)`` und die UNIQUE-Constraint
        liesse den zweiten UPDATE platzen. Deshalb:

        1. alle Hashes auf eine eindeutige Zwischenform (``tmp-migr-<id>``),
        2. Gruppen aus dem Speicher bilden (Original-Hash gemerkt),
        3. pro Gruppe gewinnt die gueltige Zeile (sonst die kleinste id); die Verlierer
           werden geschlossen und behalten ihren ALTEN Hash,
        4. erst danach die Ziel-Hashes schreiben.

        Rueckgabe: Zahl der geschlossenen Dubletten.
        """
        spalten = {row[1] for row in conn.execute("PRAGMA table_info(entries)")}
        if not {"id", "hash", "origin", "content"}.issubset(spalten):
            return 0
        # Sehr alte Stores (vor valid_until/superseded_by) laufen hier durch, bevor die
        # Spalten-Migration greift — dann gibt es nichts zu schliessen, nur zu rehashen.
        hat_valid = "valid_until" in spalten
        hat_super = "superseded_by" in spalten
        zeilen = conn.execute(
            "SELECT id, hash, origin, content, "
            + ("valid_until" if hat_valid else "''") + " FROM entries").fetchall()
        if not zeilen:
            return 0
        gruppen: dict[tuple[str, str], list[tuple[int, str]]] = {}
        alt = {}
        for id_, hash_, origin, content, valid in zeilen:
            id_ = int(id_)
            alt[id_] = str(hash_ or "")
            gruppen.setdefault((_norm_hash(content or ""), str(origin or "")), []).append(
                (id_, str(valid or "")))
        stempel = time.strftime("%Y-%m-%dT%H:%M:%S")
        ziel: dict[int, str] = {}
        geschlossen = 0
        for (hash_neu, _origin), mitglieder in gruppen.items():
            if len(mitglieder) == 1:
                ziel[mitglieder[0][0]] = hash_neu
                continue
            offen = [m for m in mitglieder if not m[1]]
            gewinner = min(offen or mitglieder)[0]
            for id_, valid in mitglieder:
                if id_ == gewinner:
                    ziel[id_] = hash_neu
                    continue
                ziel[id_] = alt[id_]      # Verlierer behaelt seinen Hash (nicht suchbar)
                if not valid and hat_valid:
                    if hat_super:
                        conn.execute(
                            "UPDATE entries SET valid_until=?, superseded_by=? "
                            "WHERE id=? AND valid_until=''", (stempel, gewinner, id_))
                    else:
                        conn.execute(
                            "UPDATE entries SET valid_until=? WHERE id=? AND valid_until=''",
                            (stempel, id_))
                    geschlossen += 1
        # Zwischenform gegen die UNIQUE(hash, origin)-Kollision, dann die Ziele setzen.
        conn.execute("UPDATE entries SET hash = 'tmp-migr-' || id")
        conn.executemany("UPDATE entries SET hash=? WHERE id=?",
                         [(h, i) for i, h in ziel.items()])
        return geschlossen

    def _migrate_hash_scope(self, conn: sqlite3.Connection) -> bool:
        """Loest UNIQUE(hash) durch UNIQUE(hash, origin) ab.

        SQLite kann einen Tabellen-Constraint nicht per ALTER aendern, darum Rebuild
        nach dem offiziellen Muster: Trigger aus, neue Tabelle, Copy, DROP, RENAME,
        Indizes und Trigger neu, FTS rebuild.

        Der gesamte Umbau laeuft in EINER Transaktion. Bricht er in der Mitte ab, waere
        die Tabelle sonst ohne Trigger und ohne FTS-Inhalt zurueckgeblieben — stiller
        Totalausfall der Suche.

        ``executescript`` ist hier verboten: es committet implizit und wuerde die
        Transaktion vorzeitig schliessen. Darum nur einzelne ``execute``-Aufrufe.

        Rueckgabe: True, wenn umgebaut wurde.
        """
        if not self._has_global_hash_unique(conn):
            return False
        started = not conn.in_transaction
        if started:
            conn.execute("BEGIN IMMEDIATE")
        try:
            for trigger in ("entries_ai", "entries_ad", "entries_au"):
                conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            # Leiche eines frueheren, nicht sauber zurueckgerollten Laufs: ohne dieses
            # DROP scheitert jedes weitere Oeffnen mit "table entries_rebuild already
            # exists" — der Store waere dauerhaft tot.
            conn.execute("DROP TABLE IF EXISTS entries_rebuild")
            # R23-B4: fold mitnehmen. Der Rebuild laeuft nach _migrate_fold, die Spalte
            # existiert also — ohne sie passte die Tabelle nicht mehr zur FTS-Tabelle
            # (drei Spalten) und jeder rebuild/Insert scheiterte mit "no such column".
            conn.execute("""
                CREATE TABLE entries_rebuild (
                  id         INTEGER PRIMARY KEY AUTOINCREMENT,
                  created_at TEXT    NOT NULL,
                  source     TEXT    NOT NULL DEFAULT 'manual',
                  origin     TEXT    NOT NULL DEFAULT '',
                  scope      TEXT    NOT NULL DEFAULT '',
                  skill      TEXT    NOT NULL DEFAULT '',
                  content    TEXT    NOT NULL,
                  fold       TEXT    GENERATED ALWAYS AS
                             (replace(replace(content, 'ß', 'ss'), 'ẞ', 'SS')) VIRTUAL,
                  hash       TEXT    NOT NULL,
                  UNIQUE(hash, origin)
                )""")
            conn.execute(
                "INSERT INTO entries_rebuild"
                "(id, created_at, source, origin, scope, skill, content, hash) "
                "SELECT id, created_at, source, origin, scope, skill, content, hash "
                "FROM entries")
            conn.execute("DROP TABLE entries")
            conn.execute("ALTER TABLE entries_rebuild RENAME TO entries")
            conn.execute("CREATE INDEX IF NOT EXISTS entries_created_idx ON entries(created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS entries_scope_idx   ON entries(scope)")
            conn.execute("CREATE INDEX IF NOT EXISTS entries_skill_idx   ON entries(skill)")
            conn.execute("CREATE INDEX IF NOT EXISTS entries_origin_idx  ON entries(origin)")
            # Trigger neu setzen (die alten sind mit der Tabelle verschwunden). R23-B4:
            # die gemeinsamen Konstanten — sonst referenzieren sie eine Spalte, die die
            # neue FTS-Tabelle hat, die Trigger aber nicht fuellen.
            conn.execute(INSERT_TRIGGER_SQL)
            conn.execute(DELETE_TRIGGER_SQL)
            conn.execute(UPDATE_TRIGGER.strip())
            # FTS neu aufbauen, damit der external-content-Index garantiert zur Tabelle passt.
            conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
            if started:
                conn.commit()
        except Exception:
            if started:
                conn.rollback()
            raise
        return True

    def _migrate_fold(self, conn: sqlite3.Connection) -> bool:
        """Ergaenzt die gefaltete Indexspalte (ß -> ss) samt FTS-Neubau (R23-B4).

        SQLite kann einer FTS5-Tabelle keine Spalte hinzufuegen, deshalb wird der Index
        neu angelegt und aus ``entries`` neu befuellt. Das laeuft in EINER Transaktion:
        bricht der Lauf mittendrin ab, waere die DB sonst ohne FTS-Tabelle und ohne
        Trigger zurueck — stiller Totalausfall der Suche (gleiche Klasse wie in
        ``_migrate_hash_scope``).

        Rueckgabe: True, wenn umgebaut wurde.
        """
        # table_xinfo, nicht table_info: VALUES-generierte Spalten (hidden=2) fehlen in
        # table_info — die Pruefung saehe fold nie und liefe in "duplicate column name".
        spalten = {row[1] for row in conn.execute("PRAGMA table_xinfo(entries)")}
        if "fold" in spalten:
            return False
        started = not conn.in_transaction
        if started:
            conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "ALTER TABLE entries ADD COLUMN fold TEXT GENERATED ALWAYS AS "
                "(replace(replace(content, 'ß', 'ss'), 'ẞ', 'SS')) VIRTUAL")
            for trigger in ("entries_ai", "entries_ad", "entries_au"):
                conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            conn.execute("DROP TABLE IF EXISTS entries_fts")
            conn.execute(FTS_TABLE_SQL)
            conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
            conn.execute(INSERT_TRIGGER_SQL)
            conn.execute(DELETE_TRIGGER_SQL)
            conn.execute(UPDATE_TRIGGER.strip())
            if started:
                conn.commit()
        except Exception:
            if started:
                conn.rollback()
            raise
        return True

    def _migrate(self, conn: sqlite3.Connection) -> int:
        """Bringt bestehende Stores auf das skill-Schema. Rueckgabe: Anzahl Backfills.

        Die Spalte ``skill`` steht bewusst NICHT im FTS5-Index. ``scope`` bleibt der
        einzige indexierte Text neben ``content``, damit sich das BM25-Ranking durch die
        Migration nicht verschiebt — belegt durch test_ranking_snapshot_unchanged.
        """
        columns = {row[1] for row in conn.execute("PRAGMA table_info(entries)")}
        backfilled = 0
        # Reihenfolge ist bindend: erst die skill-Spalte ergaenzen (aeltere Stores haben
        # sie nicht), dann der Tabellen-Rebuild. Umgekehrt kopiert der Rebuild eine
        # Spalte, die es noch nicht gibt ("no such column: skill").
        braucht_skill = "skill" not in columns
        if braucht_skill:
            conn.execute("ALTER TABLE entries ADD COLUMN skill TEXT NOT NULL DEFAULT ''")
        # R23-B4: fold ZUERST. Die FTS-Tabelle aus SCHEMA erwartet die Spalte bereits —
        # jeder rebuild/Insert davor scheitert mit "no such column: T.fold". Der
        # Tabellen-Rebuild in _migrate_hash_scope nimmt fold mit (siehe dort), weil er
        # hiernach laeuft.
        rebuilt_fold = self._migrate_fold(conn)
        rebuilt_scope = self._migrate_hash_scope(conn)
        if braucht_skill:
            backfilled = self._backfill_skill(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS entries_skill_idx ON entries(skill)")
        # Erstbackfill der Skill-Namen. Version 2 korrigiert Skills ohne Kategorieordner,
        # denen die alte parts[2]-Logik "SKILL.md" bzw. "references" zugewiesen hat.
        # Der Marker macht den Lauf idempotent: nur einmal pro Schema-Version.
        row = conn.execute(
            "SELECT value FROM meta WHERE key='skill_backfill_version'").fetchone()
        if row is None or str(row[0]) != SKILL_BACKFILL_VERSION:
            backfilled += self._backfill_skill(conn, force=True)
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('skill_backfill_version', ?)",
                (SKILL_BACKFILL_VERSION,))
        # R21-35: scope der Referenz-Origins normalisieren (eigener Marker, eigene Messung).
        row = conn.execute(
            "SELECT value FROM meta WHERE key='scope_backfill_version'").fetchone()
        if row is None or str(row[0]) != SCOPE_BACKFILL_VERSION:
            backfilled += self._backfill_scope(conn)
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('scope_backfill_version', ?)",
                (SCOPE_BACKFILL_VERSION,))
        # R27-B8: Hashes auf die normalisierte Form bringen. Eigener Marker, weil die
        # Migration die Zeilen-Identitaet aendert (Duplikate werden geschlossen) und genau
        # einmal laufen darf. Laeuft NACH den Backfills: deren UPDATEs arbeiten mit ids,
        # nicht mit Hashes.
        row = conn.execute(
            "SELECT value FROM meta WHERE key='hash_norm_version'").fetchone()
        if row is None or str(row[0]) != HASH_NORM_VERSION:
            self._migrate_hash_norm(conn)
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('hash_norm_version', ?)",
                (HASH_NORM_VERSION,))
        # origin-Index: der Importer fragt je Quelldatei die vorhandenen Hashes ab. Ohne
        # Index ist das ein Full Table Scan pro Datei (1.891 x 21.000 Zeilen = 15 s).
        conn.execute("CREATE INDEX IF NOT EXISTS entries_origin_idx ON entries(origin)")
        # position: Dokumentreihenfolge fuer neighbors(). Muss NACH _migrate_hash_scope
        # laufen — der Rebuild legt die Tabelle ohne diese Spalte neu an, und die
        # Spaltenliste oben ist dann veraltet.
        columns = [r[1] for r in conn.execute("PRAGMA table_info(entries)")]
        if "position" not in columns:
            conn.execute("ALTER TABLE entries ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS entries_origin_pos_idx ON entries(origin, position)")
        # Supersession (0.1.21): bestehende Zeilen sind gueltig (Default ''), es gibt nichts
        # zu backfillen. ALTER statt Tabellen-Rebuild, weil der FTS-Index external-content
        # ist und ein Rebuild bei 24k Zeilen den kompletten Index neu schreiben wuerde.
        if "valid_until" not in columns:
            conn.execute("ALTER TABLE entries ADD COLUMN valid_until TEXT NOT NULL DEFAULT ''")
        if "superseded_by" not in columns:
            conn.execute("ALTER TABLE entries ADD COLUMN superseded_by INTEGER NOT NULL DEFAULT 0")
        # 0.1.65: query_log-Messfelder (Latenz/Groesse je Suche; Audit 2026-12-23)
        qcols = [r[1] for r in conn.execute("PRAGMA table_info(query_log)")]
        for qname, qddl in (("ms", "REAL NOT NULL DEFAULT 0"),
                            ("chars_out", "INTEGER NOT NULL DEFAULT 0"),
                            ("tokens_out", "INTEGER NOT NULL DEFAULT 0"),
                            # 0.1.66: Input-Groesse + Skip-Grund (Audit 2026-12-24)
                            ("chars_in", "INTEGER NOT NULL DEFAULT 0"),
                            ("skip_reason", "TEXT NOT NULL DEFAULT ''")):
            if qname not in qcols:
                conn.execute(f"ALTER TABLE query_log ADD COLUMN {qname} {qddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS entries_valid_idx ON entries(valid_until)")
        # UPDATE-Trigger auf die indexierten Spalten verengen: alte Trigger aus frueheren
        # Versionen kennen das "OF content, scope" nicht und wuerden bei jedem skill-Update
        # den kompletten FTS-Index neu schreiben.
        # Selbstheilung: ein inkonsistenter FTS-Index (Index leer, Tabelle voll - nach einem
        # abgebrochenen Rebuild) laesst JEDEN Write ueber die Trigger mit "database disk
        # image is malformed" scheitern, auch den Reindex selbst. Der Cron repariert erst
        # NACH dem Import (fts5_reindex.py:113) und kommt damit zu spaet. Ein COUNT(*)-
        # Vergleich taugt nicht: bei external content beantwortet FTS5 ihn aus der
        # Content-Tabelle, beide Zahlen sind dann immer gleich. integrity-check mit rank=1
        # kostet 0,08 s bei 21k Zeilen — einmal pro Store-Instanz, nicht pro Turn.
        # Trigger nur anfassen, wenn er sich wirklich geaendert hat: DROP+CREATE bei
        # jedem Start ist eine Schema-Mutation (WAL waechst, eine read-only DB laesst
        # sich gar nicht mehr oeffnen). executescript waere hier ohnehin falsch — es
        # committet die offene Migrations-Transaktion vorzeitig.
        trigger = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='entries_au'"
        ).fetchone()
        if trigger is None or "OF content, scope" not in (trigger[0] or ""):
            conn.execute("DROP TRIGGER IF EXISTS entries_au")
            conn.execute(UPDATE_TRIGGER.strip())
        # Die vollstaendige Pruefung (rank=1) kostet auf der realen DB 203 ms bei 23.923
        # Zeilen und skaliert linear. Sie laeuft nur, wenn seit dem letzten sauberen Lauf
        # etwas passiert ist (Stempel passt nicht) oder die Migration selbst umgebaut hat.
        # Pruefung nur bei Anlass: Stempel passt nicht (Absturz oder Write seit dem
        # letzten sauberen Lauf) oder die Migration hat selbst umgebaut. Gemessen ist
        # auch der billige Struktur-Check (rank=0) mit 130 ms bei 23.923 Zeilen kein
        # Millisekunden-Vorgang — er taugt nicht als Vorpruefung bei jedem Start.
        # Der taegliche Reindex prueft ohnehin mit rank=1 und rebuildet bei Schaeden.
        if braucht_skill or rebuilt_scope or rebuilt_fold or not self._stamp_matches():
            befund = self.integrity_check(rebuild_on_failure=True)
            if befund["rebuilt"]:
                logger.warning("fts5_memory: FTS-Index war inkonsistent (%s) — beim Oeffnen "
                               "neu aufgebaut", befund["detail"])
            if not befund["checked"]:
                # Gesperrt/read-only: die Pruefung fiel aus. Ohne diesen Zweig galt der
                # Index danach als geprueft und close() stempelte den Zustand fest (R6-3).
                logger.warning("fts5_memory: Index-Pruefung uebersprungen (%s) — wird beim "
                               "naechsten Start wiederholt", befund["detail"])
        else:
            # Stempel passt: der Vorlauf hat geprueft, seither hat sich nichts geaendert.
            self._index_geprueft = True
        return backfilled

    def _backfill_scope(self, conn: sqlite3.Connection) -> int:
        """Normalisiert den Scope aller Referenz-Origins auf ``"references"`` (R21-35).

        Nur Origins unterhalb ``references/`` werden angefasst: Sammeltoepfe tragen
        ``tool``/``session:…``, MEMORY/USER ``memory:0`` — alles bedeutungstragend.
        Idempotent: bereits richtige Zeilen zaehlen nicht als Aenderung.
        """
        updates = []
        for entry_id, origin, scope in conn.execute(
                "SELECT id, origin, scope FROM entries WHERE origin LIKE '%/references/%'"):
            soll = scope_from_origin(origin)
            if soll and scope != soll:
                updates.append((soll, entry_id))
        if updates:
            conn.executemany("UPDATE entries SET scope=? WHERE id=?", updates)
        return len(updates)

    def _backfill_skill(self, conn: sqlite3.Connection, force: bool = False) -> int:
        """Setzt ``skill`` aus dem Origin. ``force`` rechnet auch vorhandene Werte neu.

        Ohne ``force`` werden nur leere Skill-Spalten gefuellt (Erstmigration). Mit
        ``force`` wird jede Zeile verglichen und nur Abweichungen geschrieben — so
        korrigiert ein Versionsbump falsch zugewiesene Namen ohne Full-Rewrite.
        """
        query = ("SELECT id, origin, skill FROM entries" if force
                 else "SELECT id, origin, skill FROM entries WHERE skill=''")
        updates = []
        for entry_id, origin, current in conn.execute(query):
            skill = skill_from_origin(origin)
            if not skill:
                # R21-11: Ohne force ist ein leerer Wert "keine Aussage" (Erstmigration) —
                # nichts zu tun. Mit force heisst er "dieser Origin hat keinen Skill":
                # ein falsch gesetzter Name (real: 2 Zeilen ('tool',
                # 'bug-hunt-ivory-green')) bliebe sonst fuer immer stehen und der
                # skill-Filter lieferte sachfremde Tool-Fakten.
                if not force or not current:
                    continue
            if force and skill == (current or ""):
                continue
            updates.append((skill, entry_id))
        if updates:
            conn.executemany("UPDATE entries SET skill=? WHERE id=?", updates)
        return len(updates)

    # ----------------------------------------------------------------- writes
    def _rows_for(self, items: Iterable[dict[str, Any]], now: str) -> list[tuple]:
        rows = []
        # R18-08: Positionen zaehlen JE ORIGIN. `enumerate` ueber die ganze Liste verteilte
        # sie ueber mehrere Dokumente (gemessen: dok1 -> 0 und 2, dok2 -> 1); neighbors()
        # und der Skip in add_many rechneten dann mit falschen Positionen. Bei einem
        # einzelnen Origin (replace_origins ruft je Origin auf) bleibt alles wie vorher.
        zaehler: dict[str, int] = {}
        for item in items:
            text = (item.get("content") or "").strip()
            if not text:
                continue
            origin = item.get("origin", "") or ""
            position = zaehler.get(origin, 0)
            zaehler[origin] = position + 1
            rows.append((now, item.get("source", "manual") or "manual", origin,
                         item.get("scope", "") or "", item.get("skill", "") or
                         skill_from_origin(origin), position, text, _norm_hash(text)))
        return rows

    def _verlinke_abgeloeste(self, conn: sqlite3.Connection, origin: str,
                             hashes: list[tuple[int, str]]) -> int:
        """``superseded_by`` der in DIESEM Lauf geschlossenen Chunks setzen (R16-16/17).

        ``hashes`` sind ``(position, hash)``-Paare der soeben geschlossenen Zeilen. Ziel
        ist die gültige Zeile derselben Position (der neue Chunk bzw. die reaktivierte
        Fassung). Vorher traf das UPDATE jede geschlossene Zeile der Position — auch eine,
        deren Chunk ersatzlos aus der Datei gefallen war; die Historie behauptete dann
        einen Ersatz, den es nie gab.
        """
        if not hashes:
            return 0
        return conn.executemany(
            "UPDATE entries SET superseded_by=COALESCE(("
            "  SELECT n.id FROM entries n WHERE n.origin=? AND n.position=? "
            "  AND n.valid_until='' ORDER BY n.id DESC LIMIT 1), 0) "
            "WHERE origin=? AND hash=? AND valid_until!='' AND superseded_by=0",
            [(origin, pos, origin, h) for pos, h in hashes]).rowcount

    def _ohne_belegte_positionen(self, conn: sqlite3.Connection,
                                 rows: list[tuple]) -> list[tuple]:
        """R16-01/R17-08/R17-09: Für Dokument-Origins darf pro Position nur EINE gültige
        Zeile stehen — die Fassung, die der letzte abgeschlossene Reindex geschrieben hat.
        Ein eintreffender Chunk, dessen ZIEL-Position bereits eine ANDERE gültige Fassung
        trägt, wird nicht geschrieben (sonst standen zwei gültige Antworten nebeneinander,
        gemessen 03.12.).

        Geprüft wird die Ziel-Position des eintreffenden Chunks, nicht irgendeine Position
        seiner geschlossenen Zeile: vorher fiel ein Chunk weg, der im Dokument nur
        weitergewandert war (stiller Verlust, Rückgabe 0).

        Nur für add_many: replace_origins bringt den Bestand selbst in Ordnung (der
        Positionsabgleich schiebt die bestehenden Zeilen nach) und darf einen neuen Chunk
        auf eine noch belegte Position setzen.
        """
        if not rows:
            return rows
        uebersprungen = 0
        behalten: list[tuple] = []
        # Zeilen je Dokument-Origin und die Zielposition je Hash.
        nach_origin: dict[str, list[tuple]] = {}
        for r in rows:
            origin = r[2] or ""
            if not origin or self.ist_sammeltopf(origin):
                continue
            nach_origin.setdefault(origin, []).append(r)
        ziel: dict[str, dict[str, int]] = {
            origin: {r[-1]: r[5] for r in rs} for origin, rs in nach_origin.items()
        }
        # R19-07: Fixpunkt statt pauschaler Freigabe. Vorher galt eine Position als frei,
        # sobald ihr Hash IRGENDWO im Batch stand. Wurde diese Batch-Zeile anschliessend
        # uebersprungen (weil ihre Zielposition von einem Nicht-Batch-Hash belegt war),
        # blieb sie auf ihrer alten Position — und die naechste neue Zeile setzte sich
        # daneben: zwei gueltige Fassungen je (origin,position), beide in search
        # (gemessen 03.12.: [A@0,B@1] + add_many([B,C]) -> B@1 und C@1).
        # Gesperrt wird eine Zeile, wenn die fremde Fassung an ihrer Zielposition bleibt:
        # nicht im Batch, im Batch aber mit gleicher Zielposition, oder selbst gesperrt.
        gesperrt: dict[str, set[str]] = {}
        for origin, rs in nach_origin.items():
            belegt = {
                pos: h for pos, h in conn.execute(
                    "SELECT position, hash FROM entries WHERE origin=? "
                    "AND valid_until='' AND position IS NOT NULL", (origin,))}
            blockiert: set[str] = set()
            while True:
                neu = False
                for r in rs:
                    p, h = r[5], r[-1]
                    if h in blockiert:
                        continue
                    vorhanden = belegt.get(p)
                    if vorhanden is None or vorhanden == h:
                        continue
                    ziel_von_vorhanden = ziel[origin].get(vorhanden)
                    if (vorhanden not in blockiert
                            and ziel_von_vorhanden is not None
                            and ziel_von_vorhanden != p):
                        # Der Kollege raeumt die Position wirklich: er kommt woanders an.
                        continue
                    blockiert.add(h)
                    neu = True
                if not neu:
                    break
            gesperrt[origin] = blockiert

        for r in rows:
            origin = r[2] or ""
            if not origin or self.ist_sammeltopf(origin):
                # Kein Dokument: leerer Origin ist der Standard fuer add() (dort gilt
                # `if not origin or ist_sammeltopf`), jede Zeile ist ihr eigener Fakt.
                behalten.append(r)
                continue
            # R18-22: `position` ist NOT NULL DEFAULT 0 (Produktion: 0 NULLs), add()
            # schreibt 0 und nicht NULL — der frueher hier stehende `is None`-Zweig war
            # unerreichbar und ist entfernt.
            if r[-1] in gesperrt.get(origin, ()):
                uebersprungen += 1
                continue
            behalten.append(r)
        if uebersprungen:
            # Nicht still: der Aufrufer bekommt 0 zurueck (das heisst sonst "war schon
            # da") — der Grund gehoert ins Log, sonst ist der Verlust unsichtbar.
            logger.warning("fts5_memory: %s Chunk(s) nicht geschrieben — an ihrer "
                           "Position steht bereits eine gueltige Fassung", uebersprungen)
        return behalten

    def _insert_rows(self, conn: sqlite3.Connection, rows: list[tuple]) -> None:
        """Fuegt vorbereitete Zeilen ein, OHNE zu committen (Aufrufer besitzt die Transaktion).

        R14-06: Statt ``INSERT OR IGNORE`` wird eine GESCHLOSSENE Zeile mit demselben
        ``UNIQUE(hash, origin)`` reaktiviert. Vorher verschluckte SQLite den Insert
        stillschweigend: der Fakt blieb dauerhaft aus search/list_recent/neighbors
        draussen, waehrend der Aufrufer "war schon da" hoerte. Eine OFFENE Zeile bleibt
        unberuehrt (die WHERE-Klausel verhindert das Update) — add() bleibt idempotent.
        """
        if rows:
            self._mark_dirty(conn)
            # R15-04: Eine reaktivierte Zeile uebernahm bisher nur valid_until/superseded_by.
            # Der Chunk kann im Dokument aber verschoben sein (position) oder unter einem
            # anderen scope/skill/source stehen — neighbors() sortierte dann nach der alten
            # Position. Leere Werte ueberschreiben nichts (CASE), created_at bleibt: sie
            # beantwortet "seit wann existiert dieser Text".
            # Kein `WHERE valid_until <> ''` mehr: das schuetzte die Idempotenz von add(),
            # verhinderte aber, dass ein Lauf die Position einer OFFENEN Zeile korrigiert
            # (gemessen: zwei Chunks mit position 1 nach dem Umsortieren der Datei).
            conn.executemany(
                "INSERT INTO entries(created_at, source, origin, scope, skill, "
                "position, content, hash) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(hash, origin) DO UPDATE SET valid_until='', superseded_by=0, "
                "scope=CASE WHEN excluded.scope<>'' THEN excluded.scope ELSE entries.scope END, "
                "skill=CASE WHEN excluded.skill<>'' THEN excluded.skill ELSE entries.skill END, "
                "source=CASE WHEN excluded.source<>'' THEN excluded.source ELSE entries.source END, "
                "position=COALESCE(excluded.position, entries.position)", rows)

    @_heilt_io_fehler
    def add(self, content: str, source: str = "manual", origin: str = "",
            scope: str = "", skill: str = "") -> Optional[int]:
        """Fuegt einen Eintrag hinzu. Idempotent ueber sha1(content).

        Rueckgabe: id bei neuem Eintrag, None wenn bereits vorhanden oder leer.

        Grenze (R21-10, bewusst): ``add()`` ist fuer Einzel-Fakten gedacht. Auf einem
        DOKUMENT-Origin setzt es KEINE Position (alle Zeilen landen auf 0) und ersetzt
        keine Fassung — fuer Dokumente ist ``add_many``/``replace_origins`` der Vertrag.
        Ueber die Tools ist der Fall nicht erreichbar (``origin='tool'``).
        """
        text = (content or "").strip()
        if not text:
            return None
        h = _norm_hash(text)
        self._wal_besitz_pruefen()
        conn = self._connect()
        werte = (time.strftime("%Y-%m-%dT%H:%M:%S"), source, origin, scope,
                 skill or skill_from_origin(origin), text, h)
        # R15-03: Reaktivieren ist nur in Sammeltoepfen richtig. Dort ist jeder Fakt eine
        # eigene gueltige Zeile (tool/memory-tool/session:/delegation:), A und B duerfen
        # gleichzeitig gelten. Bei einem DOKUMENT-Origin liegt die Zeile dagegen in einer
        # Fassung: die Reaktivierung machte sie neben der aktuellen Fassung gueltig
        # (gemessen: zwei gueltige Fassungen, beide in search). Der Weg zurueck fuer
        # Dokumente ist replace_origins — add() auf einem solchen Origin meldet dann
        # "war schon da" (None), statt den Bestand zu verwirren.
        # R19-10: Eine offene Transaktion des Aufrufers ist FREMDE Arbeit — ein
        # `with conn:` committete sie mit und machte sein rollback() unmoeglich. Bei
        # eigener Transaktion bleibt es beim impliziten Commit (add() ist der heisseste
        # Pfad, kein BEGIN IMMEDIATE), bei fremder wird ein SAVEPOINT betreten.
        eigene_tx = _betrete_schreib_tx(self, conn)
        if not eigene_tx:
            conn.execute("SAVEPOINT fts5_add")
        # R21-01: ab dem ersten echten Write gilt der Index als "nicht sauber geprueft".
        # Erst NACH dem SAVEPOINT: ein INSERT vorher beginnt eine implizite Transaktion
        # und "SAVEPOINT/BEGIN inside a transaction" scheitert.
        self._mark_dirty(conn)
        try:
            if not origin or self.ist_sammeltopf(origin):
                # R14-06: eine geschlossene Zeile wird reaktiviert statt verschluckt; eine
                # offene bleibt unberuehrt (kein RETURNING-Treffer) -> add() bleibt idempotent.
                # R15-04: scope/skill/source der reaktivierten Zeile folgen dem Aufrufer,
                # leere Werte ueberschreiben nichts.
                #
                # R17-07: der Schreibvorgang laeuft in einer Transaktion. Ein nacktes
                # conn.commit() am Ende liess die Transaktion bei einem Fehler (z. B.
                # "database is locked") offen — danach war der Thread dauerhaft
                # schreibunfaehig (SQLITE_BUSY_SNAPSHOT bei jedem weiteren Write).
                cur = conn.execute(
                    "INSERT INTO entries(created_at, source, origin, scope, skill, "
                    "content, hash) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(hash, origin) DO UPDATE SET valid_until='', superseded_by=0, "
                    "scope=CASE WHEN excluded.scope<>'' THEN excluded.scope ELSE entries.scope END, "
                    "skill=CASE WHEN excluded.skill<>'' THEN excluded.skill ELSE entries.skill END, "
                    "source=CASE WHEN excluded.source<>'' THEN excluded.source ELSE entries.source END "
                    "WHERE entries.valid_until <> '' "
                    "RETURNING id",
                    werte)
            else:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO entries(created_at, source, origin, scope, skill, "
                    "content, hash) VALUES(?,?,?,?,?,?,?) RETURNING id", werte)
            zeile = cur.fetchone()
            if zeile is None and (scope or skill):
                # R26-B8: Ein bekannter Fakt behaelt seine Fassung (kein Reaktivieren —
                # R15-03 gilt weiter), aber scope/skill/source folgen dem Aufrufer, leere
                # Werte ueberschreiben nichts. Vorher ignorierte add() den neuen scope
                # still, waehrend add_many() ihn ueberschrieb (gemessen: zwei Wege, zwei
                # Ergebnisse). Die Rueckgabe bleibt None ("war schon da").
                conn.execute(
                    "UPDATE entries SET "
                    "scope=CASE WHEN ?<>'' THEN ? ELSE scope END, "
                    "skill=CASE WHEN ?<>'' THEN ? ELSE skill END, "
                    "source=CASE WHEN ?<>'' THEN ? ELSE source END "
                    "WHERE hash=? AND origin=? AND valid_until=''",
                    (scope, scope, skill, skill, source, source, h, origin))
        except BaseException:
            _brich_schreib_tx_ab(conn, eigene_tx, "fts5_add")
            raise
        _beende_schreib_tx(conn, eigene_tx, "fts5_add")
        return zeile[0] if zeile else None

    @_heilt_io_fehler
    def add_many(self, items: Iterable[dict[str, Any]]) -> int:
        """Batch-Insert in einer Transaktion. Jedes item: content (Pflicht), source,
        origin, scope, skill."""
        conn = self._connect()
        rows = self._rows_for(items, time.strftime("%Y-%m-%dT%H:%M:%S"))
        if not rows:
            return 0
        # R18-16/R19-08: Eine bereits offene Transaktion ist FREMDE Arbeit. Sie wird
        # nicht committet; der Batch laeuft als SAVEPOINT darin. _betrete_schreib_tx
        # setzt auch das Kennzeichen, an dem der Dekorator eine fremde TX erkennt.
        eigene_tx = _betrete_schreib_tx(self, conn)
        if eigene_tx:
            conn.execute("BEGIN IMMEDIATE")
        else:
            conn.execute("SAVEPOINT fts5_add_many")
            # R19-08: Kennzeichen fuer den Dekorator. Ohne es rollte ein BUSY im
            # Savepoint-Zweig die GANZE Verbindung zurueck (fremde Arbeit weg) und der
            # Retry committete den Batch als eigene Transaktion.
            self._local.fremde_tx = True
        try:
            # COUNT-Differenz statt cursor.rowcount/total_changes: die FTS-Trigger zaehlen
            # sonst mit und liefern ein Vielfaches der echten Einfuegungen.
            # R17-15: Beide Zaehlungen INNERHALB der Transaktion — und die Transaktion holt
            # die Schreibsperre SOFORT (BEGIN IMMEDIATE). Ein `with conn:` ist DEFERRED: es
            # nimmt beim Lesen nur eine SHARED-Sperre, ein fremder Commit zwischen den beiden
            # COUNT(*) landete in der Differenz (gemessen: 2 gemeldet, 1 geschrieben; der
            # Importer uebernahm den Wert als `added`). Dieselbe Begruendung wie in
            # replace_origins.
            before = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            # R18-07: Der Skip gehoert IN die Schreibtransaktion. Vorher lief er davor:
            # zwischen Entscheidung und BEGIN IMMEDIATE konnte ein zweiter Prozess
            # schreiben — beide entschieden auf demselben Stand und schrieben zwei
            # Fassungen auf eine Position (TOCTOU).
            # R16-01/R17-08/R17-09: nur für den Batch-Pfad. replace_origins bringt den
            # Bestand selbst in Ordnung und darf neue Chunks auf belegte Positionen setzen.
            rows = self._ohne_belegte_positionen(conn, rows)
            if rows:
                self._insert_rows(conn, rows)
            after = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        except BaseException:
            _brich_schreib_tx_ab(conn, eigene_tx, "fts5_add_many")
            raise
        _beende_schreib_tx(conn, eigene_tx, "fts5_add_many")
        return after - before

    # ---------------------------------------------------------- reconciliation
    # Origins, die der Reindex nie anfassen darf. "memory-tool" ist der Origin, den
    # on_memory_write() setzt: diese Fakten stammen aus dem built-in memory-Tool und
    # haben keine Quelldatei, stehen also nie in `keep` von purge_missing_origins().
    # Ohne den Eintrag hier loescht der naechste Reindex jeden gespiegelten Fakt.
    PROTECTED_ORIGINS = frozenset({"", "tool", "memory-tool"})
    IMPORT_SOURCES = frozenset({"memory", "user", "skill", "reference"})

    @_heilt_io_fehler
    def _lauf_stempel(self, conn: sqlite3.Connection) -> str:
        """Eindeutigen Lauf-Stempel fuer ``valid_until`` bilden (R21-14).

        ``valid_until`` ist sekundengenau und dient neben der Historie auch
        ``neighbors()`` als Lauf-Identitaet: alle Zeilen, die ein ``replace_origins``
        schliesst, tragen denselben Wert. Zwei Laeufe in derselben Sekunde erzeugten
        identische Stempel, danach mischte die Nachbarschaft zwei Versionen (gemessen:
        drei Laeufe -> ein Stempel, neighbors(1) lieferte den Nachbarn der falschen
        Fassung). Ein Anhaengsel ``.2``/``.3`` macht ihn eindeutig; alle Vergleiche im
        Code sind ``=``, ``<> ''`` oder ``<`` gegen ein Praefix — die Ordnung bleibt.
        """
        basis = time.strftime("%Y-%m-%dT%H:%M:%S")
        kandidat, nummer = basis, 1
        while conn.execute("SELECT 1 FROM entries WHERE valid_until=? LIMIT 1",
                           (kandidat,)).fetchone():
            nummer += 1
            kandidat = f"{basis}.{nummer}"
        return kandidat

    @_heilt_io_fehler
    def replace_origins(self, mapping: dict[str, list[dict[str, Any]]],
                        seen: Optional[set[str]] = None) -> dict[str, int]:
        """Bringt je origin den Bestand auf den Stand der Quelle (Diff, nicht Blind-Replace).

        Verglichen werden die Inhalts-Hashes: nur verschwundene Chunks werden geloescht,
        nur neue eingefuegt. Ein Lauf ohne Aenderung schreibt damit null Zeilen — ein
        blindes delete+insert kostete gemessen 20 s und 6,6 MB DB-Wachstum pro Lauf.

        Guard: ein leerer oder geschuetzter origin (``""``, ``"tool"``) wird nie angefasst —
        sonst wuerde ein Bug im Aufrufer alle manuell gespeicherten Fakten loeschen.
        Bricht irgendetwas ab, rollt die Transaktion ALLE origins zurueck (getestet in
        test_replace_origins_rollback_laesst_alte_eintraege_stehen).

        ``seen`` sind alle Origins, die der Importer in diesem Lauf gesehen hat. Sie
        werden auch dann geleert, wenn sie keine Chunks mehr liefern — sonst bleibt der
        Inhalt einer geschrumpften oder geleerten Datei dauerhaft im Index.
        """
        conn = self._connect()
        now = self._lauf_stempel(conn)
        # R26-C3: ``created_at`` ist ein Zeitpunkt, kein Lauf-Stempel. Der
        # Eindeutigkeits-Suffix ``.2``/``.3`` (R21-14) gehoert in ``valid_until``; in
        # ``created_at`` standen dadurch Zeilen wie ``2026-12-10T04:30:22.2`` (live drei),
        # die kein ISO-8601 mehr sind. Fuer die Zeilen-Erzeugung gilt die Basis.
        zeitpunkt = now.split(".", 1)[0]
        added = removed = superseded = reactivated = 0
        # BEGIN IMMEDIATE statt der impliziten DEFERRED-Transaktion von `with conn:`.
        # DEFERRED nimmt beim Lesen nur eine SHARED-Sperre; zwei Prozesse (Importer und
        # Cron, oder zwei direkte Aufrufe am flock vorbei) koennen beide den Bestand
        # lesen und danach schreiben — Ergebnis sind ZWEI gueltige Fassungen derselben
        # Datei (gemessen 01.12.2026: search('FASSUNG B') lieferte 2 Treffer).
        # IMMEDIATE holt die Schreibsperre sofort; der zweite Laeufer wartet (timeout=10).
        # R19-02: Eine offene Transaktion des Aufrufers ist FREMDE Arbeit. Sie wird nicht
        # mehr committet (`if conn.in_transaction: conn.commit()` machte ein spaeteres
        # rollback() des Aufrufers unmoeglich); der Lauf betritt einen SAVEPOINT darin.
        eigene_tx = _betrete_schreib_tx(self, conn)
        if eigene_tx:
            conn.execute("BEGIN IMMEDIATE")
        else:
            conn.execute("SAVEPOINT fts5_replace")
        # R21-01: nach der Transaktion setzen, nicht davor (siehe add()).
        self._mark_dirty(conn)
        try:
            for origin, items in mapping.items():
                if not origin or origin in self.PROTECTED_ORIGINS:
                    continue
                rows = self._rows_for(
                    [{**item, "origin": item.get("origin") or origin} for item in items], zeitpunkt)
                # Quellen aus dem, was dieser Lauf schreibt — nicht aus einer festen
                # Liste. `_rows_for` setzt ohne Angabe source="manual"; die feste Liste
                # ('memory','user','skill','reference') sah solche Zeilen nie, also
                # schloss der Lauf seinen EIGENEN Bestand nicht und legte bei jedem
                # Aufruf eine zweite gueltige Fassung an (gemessen 01.12.2026: zwei
                # gueltige Zeilen fuer denselben origin, selbst bei sequenziellen Laeufen).
                # R13-06: der Rueckfall muss dieselben Quellen kennen wie der Bestand.
                # Ohne "manual" fand ein Lauf mit leerer Chunk-Liste seinen eigenen
                # Bestand nicht (Quelle von _rows_for) und schloss gar nichts.
                # R14-05: Der Bestand wird OHNE Quellenfilter gebildet. Die Identitaet
                # einer Zeile ist UNIQUE(hash, origin) — quellenlos. Vorher sah ein Lauf
                # nur Zeilen der Quellen, die er selbst schrieb: eine Zeile desselben
                # Origins aus einer anderen Quelle wurde nie geschlossen (zweite gueltige
                # Fassung, beide von search geliefert) und nie reaktiviert (dauerhaft
                # unauffindbar). `source` ist jetzt nur noch eine Eigenschaft neuer Zeilen.
                bestand = {row[0]: (row[1] if row[1] is not None else 0, row[2] or "",
                                   row[3] or "", row[4] or "")
                           for row in conn.execute(
                               "SELECT hash, position, scope, valid_until, skill FROM entries "
                               "WHERE origin=?", (origin,))}
                have = set(bestand)
                # R17-10: Verlinkung erst NACH dem Positionsabgleich (siehe unten).
                zu_verlinken: list[tuple[int, str]] = []
                # row[-1] statt fester Index: der Hash ist immer das letzte Feld von
                # _rows_for(); eine zusaetzliche Spalte (position) hat den festen Index
                # 6 sonst still auf `content` verschoben.
                want = {row[-1] for row in rows}
                # Verschwundene Chunks werden seit 0.1.21 geschlossen statt geloescht:
                # die Fassung gilt nicht mehr (search filtert valid_until=''), bleibt
                # aber fuer den Audit und die Frage "seit wann gilt X" erhalten.
                # Bereits geschlossene Zeilen zaehlen nicht erneut.
                weg = [h for h in (have - want) if not bestand[h][2]]
                if weg:
                    conn.executemany(
                        "UPDATE entries SET valid_until=? "
                        "WHERE origin=? AND hash=? AND valid_until=''",
                        [(now, origin, h) for h in weg])
                    superseded += len(weg)
                # Inhalt kommt zurueck (Datei zurueckgerollt, Block wieder eingefuegt):
                # Zeile wieder oeffnen. Ohne das blockiert UNIQUE(hash, origin) den
                # Insert, und der Fakt waere fuer immer unsichtbar.
                zurueck = [h for h in want if h in bestand and bestand[h][2]]
                if zurueck:
                    # R16-02: skill mitziehen. Vorher schrieb der Zweig nur
                    # valid_until/superseded_by; eine Zeile unter skills/A, die unter
                    # skills/B zurueckkam, blieb auf skill=A und war ueber
                    # search(skill="B")/prefetch-Filter nicht erreichbar.
                    soll_skill = {row[-1]: (row[4] or "") for row in rows}
                    conn.executemany(
                        "UPDATE entries SET valid_until='', superseded_by=0, "
                        "skill=CASE WHEN ?<>'' THEN ? ELSE skill END "
                        "WHERE origin=? AND hash=?",
                        [(soll_skill.get(h, ""), soll_skill.get(h, ""), origin, h)
                         for h in zurueck])
                    reactivated += len(zurueck)
                    # R16-17: Die Rueckrollung schliesst die zwischenzeitliche Fassung
                    # (in `weg`). Verlinkt wird sie aber erst nach dem Positionsabgleich
                    # (R17-10): vorher suchte der Subselect den Nachfolger an der ALTEN
                    # Position, waehrend alle Zeilen noch ihre alten Positionen trugen —
                    # Ergebnis war ein Zeiger auf die falsche Zeile.
                    zu_verlinken.extend((bestand[h][0], h) for h in weg)
                neu = [row for row in rows if row[-1] not in have]
                if neu:
                    before = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
                    self._insert_rows(conn, neu)
                    added += conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - before
                    # Vorgaengerfassung verlinken: gleiche Dokumentposition ist die einzige
                    # deterministische Zuordnung (der Hash aendert sich ja gerade).
                    neue_pos = sorted({row[5] if row[5] is not None else 0 for row in neu})
                    # R16-16: nur Chunks, die DIESER Lauf an einer Position mit neuem
                    # Inhalt geschlossen hat. Der alte positionsweite UPDATE traf auch
                    # Zeilen aus frueheren Laeufen, deren Chunk ersatzlos verschwand.
                    zu = [(bestand[h][0], h) for h in weg if bestand[h][0] in neue_pos]
                    zu_verlinken.extend(zu)
                # Position und Scope angleichen.
                # Position, weil ein neuer Block am Dateianfang sonst auf 0 landet und die
                # alten Positionen stehen bleiben (gemessen: A,X,B -> 0,0,1; neighbors()
                # liefert dort das falsche Umfeld). Scope, weil eine geaenderte Zuordnung
                # bei gleichem Inhalt denselben Hash hat und damit nie geschrieben wurde.
                # Nur echte Abweichungen: ein unveraenderter Lauf schreibt null Zeilen.
                soll = {row[-1]: (row[5] if row[5] is not None else 0, row[3] or "",
                                  row[4] or "")
                        for row in rows}
                verschoben = [(pos, scope, skill, skill, origin, h)
                              for h, (pos, scope, skill) in soll.items()
                              # [:2] weil bestand seit 0.1.21 (position, scope, valid_until)
                              # traegt; ohne den Schnitt war der Vergleich immer wahr und
                              # jeder Lauf schrieb alle Zeilen neu. R16-02: skill gehoert
                              # in denselben Abgleich (Index 3), sonst bleibt eine
                              # verschobene Zuordnung stehen.
                              if h in bestand and (bestand[h][:2] != (pos, scope)
                                                   or (skill and bestand[h][3] != skill))]
                if verschoben:
                    conn.executemany(
                        "UPDATE entries SET position=?, scope=?, "
                        "skill=CASE WHEN ?<>'' THEN ? ELSE skill END "
                        "WHERE origin=? AND hash=?",
                        verschoben)
                if zu_verlinken:
                    # R17-10: erst jetzt verlinken. Der Positionsabgleich oben hat die
                    # Zeilen an ihren neuen Platz geschrieben; der Subselect in
                    # _verlinke_abgeloeste findet damit die tatsaechliche Nachfolgerin
                    # derselben Position. Vorher lief er VOR dem Abgleich und zeigte auf
                    # die falsche Zeile (gemessen 03.12.: C -> id=1, obwohl auf Position 0
                    # B stand) oder gar nicht (B ohne Nachfolger nach A,B -> C,B -> B,A).
                    self._verlinke_abgeloeste(conn, origin, sorted(set(zu_verlinken)))
            # Origins, die es noch gibt, aber die jetzt null Chunks liefern (Datei auf
            # "nur Ueberschriften" geschrumpft, geleert, oder alle Chunks gefiltert):
            # sie fehlen in `mapping` und wuerden von purge_missing_origins() als
            # "existiert weiter" geschuetzt. Ohne diesen Zweig bleiben ihre alten
            # Chunks fuer immer im Index und werden weiter als Fakten ausgeliefert.
            if seen:
                leer = [o for o in set(seen) - set(mapping)
                        if o and o not in self.PROTECTED_ORIGINS]
                for origin in leer:
                    # Auch hier schliessen statt loeschen (0.1.21): die Datei ist
                    # verschwunden, ihre Chunks gelten nicht mehr, bleiben aber als
                    # Historie. prune_superseded() bzw. purge raeumen endgueltig auf.
                    # R13-06: OHNE Quellenfilter. Der Origin ist eine Datei; liefert sie
                    # keine Chunks mehr, ist JEDE ihrer Zeilen veraltet — auch eine mit
                    # source='manual'. Die feste Liste hier liess genau solche Zeilen
                    # gueltig und lieferte Fakten einer geschrumpften Datei weiter
                    # (dieselbe Klasse wie der 0.1.31-P1, zwei Pfade weiter).
                    cur = conn.execute(
                        "UPDATE entries SET valid_until=? "
                        "WHERE origin=? AND valid_until=''", (now, origin))
                    superseded += cur.rowcount or 0
        except BaseException:
            _brich_schreib_tx_ab(conn, eigene_tx, "fts5_replace")
            raise
        _beende_schreib_tx(conn, eigene_tx, "fts5_replace")
        return {"added": added, "removed": removed,
                "superseded": superseded, "reactivated": reactivated}

    def purge_missing_origins(self, keep: set[str],
                              under: str | Iterable[str] = "",
                              unterbrochen: Iterable[str] = (),
                              home_tag: str = "") -> int:
        """Loescht importierte Eintraege, deren Quelldatei es nicht mehr gibt.

        Geprueft wird jeder Origin, der wie ein Skill-Pfad aussieht (``_origin_pfad``);
        Eintraege ohne Dateibezug (``origin="tool"``, ``memory-tool``, ``session:...``,
        absolute Pfade) liefern dort ``None`` und bleiben unberuehrt. Frueher entschied
        zusaetzlich eine feste Quellen-Liste — Zeilen anderer Quellen waren damit
        unsterblich (R14-07).

        ``under`` nennt die Wurzeln, die der Importer in diesem Lauf **tatsaechlich
        gescannt** hat (``HERMES_HOME/memories`` und ``HERMES_HOME/skills``). Gelöscht wird
        nur, was unter einer dieser Wurzeln liegt — alles andere ist nicht "verwaist",
        sondern ausserhalb unseres Zustands und bleibt stehen.

        Vorher war ``under`` ein Praefix auf Home-Ebene. Damit lagen die Profile
        (``~/.hermes/profiles/<name>/``) mit darunter und ein Lauf mit dem Default-Home
        loeschte den Bestand jedes Profils (R6-2, gemessen: "1 verwaist entfernt").
        Die zweite Fassung pruefte ``os.path.isabs`` und loeschte Nicht-POSIX-Origins
        (Windows-Pfad, ``../x``, ``~/x``) unabhaengig von ``under`` immer (R6-11).
        Beides ist jetzt dieselbe Regel: nicht unter einer gescannten Wurzel -> behalten.

        ``unterbrochen`` nennt Verzeichnisse, die der Lauf nicht lesen konnte. Ihre
        Origins bleiben stehen: eine unlesbare Datei ist nicht geloescht (R6-6).

        ``home_tag`` ist das Home, aus dem dieser Lauf importiert (``""`` = Default-Home,
        sonst der Verzeichnisname, siehe ``importer._home_tag``). Nur Origins dieses
        Homes werden bewertet. Vorher loeste ein Default-Lauf das Profil-Praefix ab und
        hielt fremde Eintraege fuer verwaist (R9-1: gemessen deleted=1, Profil-Skill weg),
        und ein Profil-Lauf sah fuer seine eigenen getaggten Origins 0 % in keep
        (R9-2: jedes Aufraeumen still gesperrt).
        """
        conn = self._connect()
        if not keep:
            # Ein Lauf ohne Quellen ist kein "alles geloescht", sondern ein kaputter
            # Import: falsches HERMES_HOME, nicht gemountetes Home, leerer Skill-Baum.
            # Wuerde purge hier durchlaufen, waere der komplette importierte Bestand
            # weg (~21k Zeilen) — dieselbe Schutzlogik wie in replace_origins().
            logger.warning(
                "fts5_memory: purge_missing_origins ohne keep-Liste uebersprungen "
                "(Quellen nicht lesbar?)")
            return 0
        # Path-Objekte zulassen: list(Path) warf TypeError, und zwar NACH
        # replace_origins, also mit halb fertigem Lauf.
        if isinstance(under, (str, os.PathLike)):
            wurzeln = [under]
        else:
            wurzeln = list(under)
        wurzeln = [os.path.normpath(os.path.abspath(os.path.expanduser(os.fspath(w))))
                   for w in wurzeln if w]
        # Verzeichnisse, die dieser Lauf nicht lesen konnte (Rechte, nicht gemountetes
        # Share): ihre Dateien sind nicht geloescht, nur unsichtbar (R6-6).
        gesperrt = [os.path.normpath(os.path.abspath(os.path.expanduser(os.fspath(u))))
                    for u in unterbrochen if u]
        # Eine gesperrte Stelle kann nur INNERHALB einer Scan-Wurzel liegen. Ein
        # Fremdpfad zog commonpath nach oben (/home) und schaltete damit das Aufraeumen
        # global und still ab (gemessen: 2 loeschbare Origins, deleted=0).
        gesperrt = [g for g in gesperrt if any(_unter_pfad(g, w) for w in wurzeln)]
        # Relative Origins (skills/foo/SKILL.md) gegen die gemeinsame Wurzel aufloesen,
        # nicht gegen das Arbeitsverzeichnis. Nur die SCAN-Wurzeln zaehlen: gesperrte
        # Verzeichnisse liegen darunter und wuerden die Basis verfaelschen.
        basis = os.path.commonpath(wurzeln) if wurzeln else ""
        # Ist die gemeinsame Wurzel selbst eine der Wurzeln (nur eine uebergeben), ist
        # sie als Basis zu eng: ein relativer Origin landete dann per Konstruktion
        # "darunter" — auch ein Windows-Pfad oder "../fremd" (R6-11).
        if basis and any(basis == w for w in wurzeln):
            basis = os.path.dirname(basis)
        # Eine Wurzel, unter der dieser Lauf NICHTS gesehen hat, ist kein "alles
        # geloescht", sondern ein leerer oder halb restaurierter Baum — genau der Fall,
        # den der Docstring oben als geschuetzt nennt ("leerer Skill-Baum"). Die
        # globale Pruefung `if not keep` greift hier nicht, weil das lesbare
        # memories/ die keep-Menge fuellt. Gemessen: memories/ lesbar + leeres skills/
        # loeschte 23.955 von 23.983 Zeilen.
        leer = [w for w in wurzeln if not any(_unter_pfad(k, w, basis) for k in keep if k)]
        if leer:
            logger.warning(
                "fts5_memory: %d Scan-Wurzel(n) ohne Quellen (%s) — Bestand bleibt "
                "stehen (leerer oder teilrestaurierter Baum?)",
                len(leer), ", ".join(leer))
            wurzeln = [w for w in wurzeln if w not in leer]
        # Ohne belastbare Wurzel gibt es keine Grenze. Vorher hiess "keine Wurzel"
        # "alles ausserhalb keep loeschen" (under="" als Default der Methode).
        if not wurzeln:
            logger.warning(
                "fts5_memory: purge_missing_origins ohne belastbare Scan-Wurzel "
                "uebersprungen (nichts geloescht)")
            return 0
        # keep enthaelt Origins, so wie der Importer sie vergibt (getaggt bzw.
        # ungetaggt) — manche Aufrufer und Tests uebergeben absolute Pfade. Beide
        # Formen muessen dieselbe Vergleichsform bekommen wie die Origins aus der DB,
        # sonst gilt jeder Eintrag als verwaist (R9-2: der Tag-Strip fehlte hier).
        bekannt: set[str] = set()
        for k in keep:
            if not k:
                continue
            p = _origin_pfad(k, home_tag, basis)
            if p is not None:
                bekannt.add(p)
        # Kandidaten sind ALLE Origins, nicht nur die mit gueltiger Zeile. Sonst bleibt
        # ein Origin, dessen Datei geschrumpft ist (alle Chunks geschlossen), fuer immer
        # stehen: er taucht weder in `known` noch in `pfade` auf und wird deshalb nie
        # geprueft (gemessen 01.12.2026: solche Origins wuchsen unbegrenzt weiter).
        # `MAX(valid_until='')` = 1, sobald mindestens eine offene Zeile existiert —
        # dieses Flag entscheidet nur ueber die Anteilspruefung, nicht ueber die Kandidatur.
        # 'manual' gehoert dazu: _rows_for und add() setzen diese Quelle als Vorgabe, und
        # ohne sie war ein so gespeicherter Origin fuer purge unsichtbar (gemessen 02.12.2026).
        # R14-07: KEIN Quellenfilter mehr. Die feste Fuenfer-Liste machte jede Zeile
        # einer anderen Quelle unsterblich (z.B. source='project'): sie wurde beim
        # Leerlaufen der Datei nicht geschlossen und beim Loeschen nicht gepurgt.
        # Die Sicherheit kommt aus _origin_pfad(): Origins, die kein Skill-Pfad sind
        # (tool, memory-tool, session:..., absolute Pfade), liefern None und bleiben
        # unberuehrt.
        alle: dict[str, bool] = {}
        for origin, offen in conn.execute(
                "SELECT origin, MAX(valid_until='') FROM entries "
                "WHERE origin<>'' GROUP BY origin"):
            if origin:
                alle[origin] = bool(offen)
        # Origin -> Vergleichspfad, aber nur fuer Origins des EIGENEN Homes. Fremde Homes
        # (getaggte Profil-Origins in einem Default-Lauf) bekommen None: sie werden
        # weder geloescht noch in der Anteilspruefung mitgezaehlt (R9-1/R9-2).
        pfade = {o: _origin_pfad(o, home_tag, basis) for o in alle}
        # Anteilspruefung nur ueber Origins mit gueltiger Zeile: geschlossene Fassungen
        # sind Historie, kein Bestand, den ein Lauf gesehen haben muesste. Ohne diese
        # Einschraenkung sank der Anteil mit jeder geschlossenen Fassung und eine
        # gesunde Wurzel wurde verdaechtig.
        gueltig = {o for o, offen in alle.items() if offen}
        # Anteilspruefung gegen Massenloeschung. Der leer-Guard oben greift nur bei
        # EXAKT null Quellen einer Wurzel; ein halb restaurierter Baum mit einem
        # einzigen Skill besteht ihn (gemessen: 1 von 231 Skills -> deleted=23.927).
        # Derselbe Effekt bei fremdem HERMES_HOME: relative Origins werden gegen die
        # fremde Wurzel aufgeloest, nur 14 % gelten als "bekannt", und 88,9 % des
        # Bestands wird geloescht (gemessen: 23.983 -> 2.667 Zeilen, deleted=21.316).
        # Deshalb: steht fuer eine Wurzel nur ein kleiner Teil der dort bekannten
        # Origins noch in keep, ist der LAUF verdaechtig, nicht der Bestand.
        verdaechtig: list[tuple[str, int, int, float]] = []
        for w in wurzeln:
            drin = [p for o in gueltig
                    if (p := pfade.get(o)) is not None and _unter_pfad_norm(p, w)]
            if len(drin) < MIN_BESTAND_FUER_ANTEIL:
                continue
            bleibt = sum(1 for p in drin if p in bekannt)
            anteil = bleibt / len(drin)
            if anteil < MIN_KEEP_ANTEIL:
                verdaechtig.append((w, bleibt, len(drin), anteil))
        if verdaechtig:
            for w, bleibt, gesamt, anteil in verdaechtig:
                logger.warning(
                    "fts5_memory: nur %d von %d bekannten Origins unter %s stehen noch "
                    "in keep (%.1f %%) — diese Wurzel wird NICHT aufgeraeumt. Stimmt "
                    "das HERMES_HOME? Fuer ein gewolltes Gross-Loeschen "
                    "min_keep_anteil senken.", bleibt, gesamt, w, anteil * 100)
            weggefallen = {w for w, *_ in verdaechtig}
            wurzeln = [w for w in wurzeln if w not in weggefallen]
        if not wurzeln:
            return 0
        weg = []
        for origin, p in pfade.items():
            if p is None or origin in self.PROTECTED_ORIGINS:
                continue
            if p in bekannt:
                continue
            if not any(_unter_pfad_norm(p, w) for w in wurzeln):
                continue
            if any(_unter_pfad_norm(p, g) for g in gesperrt):
                continue
            weg.append(origin)
        if not weg:
            return 0
        # R19-10: eigene Transaktion oder SAVEPOINT in der des Aufrufers.
        def arbeit():
            geloescht = 0
            for origin in weg:
                # R14-07: auch hier KEIN Quellenfilter. Er stand in zwei Abfragen
                # (Kandidatenliste und DELETE); nur die erste zu fixen liess die Zeile
                # source='project' stehen und meldete deleted=0. `weg` enthaelt bereits
                # nur Datei-Origins dieses Homes, nicht in PROTECTED_ORIGINS.
                geloescht += conn.execute(
                    "DELETE FROM entries WHERE origin=?", (origin,)).rowcount
            return geloescht

        return _in_schreib_tx(self, conn, "fts5_purge", arbeit)

    def optimize(self, vacuum_freelist_pct: float = 15.0) -> dict[str, Any]:
        """FTS-Segmente zusammenfassen, WAL zurueckgeben, DB bei Bedarf verdichten.

        ``optimize`` merged die beim Schreiben entstandenen Segmente; PASSIVE-Checkpoint
        blockiert keine offenen Reader (TRUNCATE wuerde es tun). VACUUM nur, wenn mehr als
        ``vacuum_freelist_pct`` Prozent der Seiten frei sind — sonst waere jeder Lauf eine
        Komplettkopie der Datei.
        """
        conn = self._connect()
        try:
            # R20-01: derselbe Rahmen wie alle Schreibpfade. Ein gescheiterter COMMIT
            # (SQLITE_FULL/IOERR) liess die Transaktion vorher offen; der naechste
            # Schreibpfad hielt sie fuer fremd und committete nie wieder.
            _in_schreib_tx(self, conn, "fts5_optimize", lambda: conn.execute(
                "INSERT INTO entries_fts(entries_fts) VALUES('optimize')"))
        except sqlite3.OperationalError as exc:
            # Ein paralleler Schreiber haelt die DB. Die Segmente bleiben dann stehen,
            # verloren geht nichts — der Reindex soll deswegen nicht als Fehler enden
            # (gemessen: 'database is locked' nach 10 s Wartezeit, Arbeit war committet).
            logger.warning("optimize uebersprungen (paralleler Zugriff): %s", exc)
            self._stats_cache = None
            return {"busy": None, "log_frames": None, "checkpointed": None,
                    "freelist_pages": None, "vacuumed": False, "optimized": False}
        busy, log_frames, checkpointed = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        pages = conn.execute("PRAGMA page_count").fetchone()[0] or 0
        free = conn.execute("PRAGMA freelist_count").fetchone()[0] or 0
        vacuumed = False
        if pages and (free / pages) * 100 >= vacuum_freelist_pct:
            # VACUUM braucht exklusiven Zugriff und wirft bei parallelem Leser oder
            # Schreiber "database is locked". Der Import ist an dieser Stelle bereits
            # committet — ohne try endete der Cron-Lauf trotzdem als Fehler, obwohl
            # nichts verloren ging.
            try:
                conn.execute("VACUUM")
                vacuumed = True
            except sqlite3.OperationalError as exc:
                logger.warning("VACUUM uebersprungen (paralleler Zugriff): %s", exc)
        self._stats_cache = None
        return {"busy": busy, "log_frames": log_frames, "checkpointed": checkpointed,
                "freelist_pages": free, "vacuumed": vacuumed, "optimized": True}

    def doctor(self) -> dict[str, Any]:
        """Selbstdiagnose im laufenden Prozess: tote Handles, Verbindungen, WAL-Zustand.

        Von aussen sieht man nur ``/proc/<pid>/fd``; von innen sieht man zusaetzlich, wie
        viele Verbindungen der Store registriert hat und ob die WAL-Datei auf der Platte
        noch existiert. Genau diese Differenz erklaerte den Zustand vom 01.12.2026:
        7 Handles auf die DB, davon 4 auf einer geloeschten ``-wal``, waehrend die Datei
        auf der Platte neu angelegt war.
        """
        eigene: dict[str, str] = {}
        try:
            for eintrag in os.listdir("/proc/self/fd"):
                try:
                    ziel = os.readlink(f"/proc/self/fd/{eintrag}")
                except OSError:
                    continue
                # Exakter Vergleich statt Teilstring: `in` matchte auch
                # "memory.db.bak-migr-..." und meldete 6 FDs, wo 3 real sind (gemessen
                # 01.12.2026). -wal und -shm gehoeren dazu, alles andere nicht.
                eigen = os.path.basename(self.db_path)
                if os.path.basename(ziel) in (eigen, eigen + "-wal", eigen + "-shm"):
                    eigene[eintrag] = ziel
        except OSError:
            pass
        wal = self.db_path + "-wal"
        try:
            wal_inode: int | None = os.stat(wal).st_ino
        except OSError:
            wal_inode = None
        tote = sorted({z for z in eigene.values() if "(deleted)" in z})
        return {
            "db": _pfad_anzeigbar(self.db_path),
            "conns_registriert": len(self._all_conns),
            "threads_registriert": len(self._conn_owner),
            "fds_auf_db": len(eigene),
            "fds_tot": sum(1 for z in eigene.values() if "(deleted)" in z),
            "tote_pfade": tote,
            "wal_vorhanden": wal_inode is not None,
            "wal_inode": wal_inode,
            "last_error": self.last_error,
        }

    def integrity_check(self, rebuild_on_failure: bool = False,
                        rank: bool = True) -> dict[str, Any]:
        """Rueckindex gegen die External-Content-Tabelle pruefen (0,08 s bei 21.000 Zeilen).

        'integrity-check' ist die einzige Aussage darueber, ob entries_fts noch zu entries
        passt. Bei False ist der Index kaputt — dann hilft nur 'rebuild' aus dem
        Primaerinhalt, was teuer ist und deshalb nur auf Ansage laeuft.
        """
        conn = self._connect()
        # Der Aufrufer kann eine offene Transaktion haben: _migrate() ruft uns
        # mitten in einer Sequenz aus skill-Backfill-UPDATEs und dem Marker
        # `INSERT OR REPLACE INTO meta(skill_backfill_version)`. Ein commit()
        # hier wuerde diese fremde Arbeit vorzeitig persistieren — schlaegt der
        # Rest der Migration danach fehl, gilt der Backfill trotzdem als
        # erledigt und laeuft nie wieder. Deshalb committen wir nur, wenn wir
        # die Transaktion selbst eroeffnet haben.
        fremde_transaktion = conn.in_transaction

        def _commit() -> None:
            if not fremde_transaktion:
                conn.commit()

        pruefbar = True
        try:
            # rank=1 ist Pflicht: ohne das Flag prueft FTS5 nur die interne Struktur und
            # merkt nicht, wenn eine Zeile aus `entries` im Rueckindex fehlt (gemessen —
            # ein Test mit absichtlich fehlendem Eintrag lief ohne rank=1 als "ok" durch).
            # rank=True prueft zusaetzlich die Docsize jeder Zeile (teuer, O(n)).
            # rank=False prueft nur die interne Struktur und kostet Millisekunden —
            # taugt als Vorpruefung bei jedem Start.
            conn.execute("INSERT INTO entries_fts(entries_fts, rank) VALUES('integrity-check', ?)",
                         (1 if rank else 0,))
            _commit()
            ok, detail = True, "ok"
        except sqlite3.OperationalError as exc:
            # locked / readonly / "disk full" sind keine Aussage ueber den Index. Frueher
            # galt jeder DatabaseError als Korruption, der Rebuild lief los und riss den
            # Store mit: Store() warf 'attempt to write a readonly database', obwohl der
            # Kommentar oben read-only ausdruecklich unterstuetzt (gemessen).
            # ok=False, aber pruefbar=False: "nicht geprueft" ist nicht "in Ordnung".
            # Kein last_error — der Index ist nicht als kaputt befundet, nur unbekannt.
            ok, detail, pruefbar = False, f"nicht pruefbar: {type(exc).__name__}: {exc}", False
        except sqlite3.DatabaseError as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
            # Auch fuer search() sichtbar machen: ein inkonsistenter Index liefert dort
            # stillschweigend null Treffer (SQLite wirft bei external content nicht), der
            # einzige Hinweis ist dieser Befund. Ohne die Zuweisung bleibt last_error None
            # und der Ausfall ist unsichtbar, bis jemand den Cron-Log liest.
            self.last_error = f"SUCHINDEX: {detail}"
        rebuilt = False
        if not ok and pruefbar and rebuild_on_failure:
            try:
                conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('rebuild')")
                _commit()
                rebuilt = True
                self._stats_cache = None
                # nach dem Rebuild ist die Aussage "kaputt" nicht mehr aktuell
                conn.execute("INSERT INTO entries_fts(entries_fts, rank) VALUES('integrity-check', 1)")
                _commit()
                ok, detail = True, "rebuilt-ok"
                self.last_error = None  # der Ausfall ist behoben, kein Alarm mehr noetig
            except sqlite3.Error as exc:
                # Der Index bleibt kaputt — aber der Store bleibt benutzbar und der
                # Befund steht in last_error, statt als Exception im Aufrufer zu landen.
                ok = False
                detail = f"rebuild fehlgeschlagen: {type(exc).__name__}: {exc}"
                self.last_error = f"SUCHINDEX: {detail}"
        if pruefbar and ok:
            # Ab hier darf close() den "Index geprueft"-Stempel schreiben. Bei
            # checked=False (Sperre/read-only) bleibt das Flag False — sonst friert der
            # Stempel einen ungeprueften Zustand als geprueft ein (R6-3).
            self._index_geprueft = True
        if rebuilt:
            # R26-A9: Der Rebuild hat den Rueckindex neu geschrieben. Der Stempel
            # (.fts-check, schema_version) beschreibt den VORHERIGEN Stand — er darf den
            # naechsten Start nicht von der Pruefung abhalten (gemessen: Marker '1' +
            # leerer Index -> Start prueft 0x, Suche still 0 Treffer, last_error None).
            # Also: Marker auf dirty und diesen Close NICHT stempeln.
            self._mark_dirty(conn)
            self._index_geprueft = False
            # _mark_dirty schreibt bewusst ohne Commit (R22-A3a). Hier ist der Aufruf
            # aber der letzte Schritt des Rebuilds — ohne Commit rollt das Schliessen der
            # Verbindung den Marker weg und der alte '1' bleibt stehen (gemessen).
            _commit()
        # R20-05: Der FTS-Rueckindex ist nur die halbe Antwort. 'integrity-check' sagt
        # nichts ueber die Seitenstruktur der Datei — am 03.12.2026 war query_log
        # seitenweise zerstoert, waehrend dieser Check "ok" meldete und verify.sh gruen
        # blieb. quick_check kostet Millisekunden und deckt die Tabellenbaeume ab.
        try:
            roh = conn.execute("PRAGMA quick_check").fetchall()
            db_ok = len(roh) == 1 and roh[0][0] == "ok"
            db_detail = "ok" if db_ok else "; ".join(str(z[0]) for z in roh[:5])
        except sqlite3.Error as exc:
            db_ok, db_detail = False, f"nicht pruefbar: {type(exc).__name__}: {exc}"
        if not db_ok:
            self.last_error = f"DB-STRUKTUR: {db_detail}"
        elif (self.last_error or "").startswith("DB-STRUKTUR"):
            # R21-04: Der Alarm wird nur durch einen erfolgreichen quick_check
            # widerrufen — nicht mehr von der naechsten Suche (die Treffer liefert,
            # obwohl einzelne Seiten defekt sind).
            self.last_error = None
        return {"ok": ok, "detail": detail, "rebuilt": rebuilt, "checked": pruefbar,
                "db_ok": db_ok, "db_detail": db_detail}

    # ------------------------------------------------------------- Miss-Log
    # Wie viele Suchanfragen behalten werden. 5.000 Zeilen sind bei einem Turn pro
    # Anfrage etwa ein Vierteljahr; aeltere fallen beim naechsten Insert raus.
    QUERY_LOG_MAX_ROWS = 5000
    QUERY_LOG_MAX_CHARS = 300

    @_heilt_io_fehler
    def log_query(self, query: str, hits: int, best_score: float = 0.0,
                  channel: str = "prefetch", session_id: str = "",
                  ms: float = 0.0, chars_out: int = 0, tokens_out: int = 0,
                  chars_in: int = 0, skip_reason: str = "") -> None:
        """Eine Suchanfrage mitschreiben — Grundlage fuer datengetriebene Gold-Fragen.

        0.1.66: ``chars_in`` ist die Laenge der Rohanfrage VOR der Bereinigung, und
        Skip-Zeilen (``channel`` mit ``+skip:``, ``hits=0``) tragen in ``skip_reason``
        den Grund (``norm_empty`` | ``followup`` | ``no_terms``). Nur mit beidem ist
        der Effekt der Normalizer-/Follow-up-Gates messbar; miss_report blendet die
        Skip-Kanaele aus (siehe ``query_log``/``query_log_stats``).

        Laeuft im Turn-Pfad, deshalb bewusst duenn: ein INSERT plus ein COUNT auf
        hoechstens QUERY_LOG_MAX_ROWS Zeilen (~0,05 ms). Der Rollover laeuft exakt bei
        jedem Insert — eine Modulo-Pruefung liesse die Tabelle bis zu 100 Zeilen
        darueber hinaus wachsen. Fehler duerfen die Suche nie brechen.

        Der Dekorator ``_heilt_io_fehler`` ist gesetzt (Runde 11: neun Pfade ohne Heilung),
        alle ``sqlite3.Error`` werden hier zusaetzlich gefangen — ein Logeintrag ist nie
        wichtiger als die Suche (gemessen 01.12.2026: Fehler riss den Turn-Pfad ab, statt
        still zu enden). Der COMMIT laeuft seit R20-01 in einem eigenen Rahmen, der bei
        Fehlschlag zurueckrollt: vorher blieb die Transaktion offen, und der naechste
        Schreibpfad hielt sie fuer fremd und committete nie wieder.
        """
        roh = (query or "").strip()
        if not roh:
            return
        text = roh[:self.QUERY_LOG_MAX_CHARS]
        if len(roh) > self.QUERY_LOG_MAX_CHARS:
            # R21-13: Der gespeicherte Text ist der Gruppierungsschluessel von query_log().
            # Zwei lange Fragen, die sich erst hinter dem Cap unterscheiden, verschmolzen
            # sonst zu einer Zeile (n=2, gemischtes best_score). Der Hash macht die Zeile
            # eindeutig, ohne den Report mit 1000-Zeichen-Anfragen zu fuellen.
            kuerzel = hashlib.sha1(roh.encode("utf-8", "backslashreplace")).hexdigest()[:8]
            text = f"{text}…{kuerzel}"
        try:
            conn = self._connect()

            def arbeit() -> int:
                cur = conn.execute(
                    "INSERT INTO query_log(created_at, channel, query, hits, best_score, "
                    "session_id, ms, chars_out, tokens_out, chars_in, skip_reason) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (time.strftime("%Y-%m-%dT%H:%M:%S"), channel, text, int(hits),
                     float(best_score), session_id or "", float(ms), int(chars_out),
                     int(tokens_out), int(chars_in), str(skip_reason or "")))
                neue_id = cur.lastrowid or 0
                # Rollover exakt statt "ungefaehr": ein COUNT auf 5.000 Zeilen kostet
                # ~0,05 ms und haelt die Tabelle wirklich klein. Mit einer Modulo-Pruefung
                # waechst sie um bis zu 100 Zeilen ueber die Grenze hinaus.
                anzahl = conn.execute("SELECT COUNT(*) FROM query_log").fetchone()[0]
                if anzahl > self.query_log_max_rows:
                    # R21-12: nach ANZAHL loeschen, nicht nach id-Schwelle. Die Schwelle
                    # unterstellte dichte ids; nach Restore oder manuellem Aufraeumen
                    # traf sie mehr Zeilen als noetig (gemessen: ids 1,2,100 -> Cap 3,
                    # danach 2 Zeilen statt 3).
                    conn.execute(
                        "DELETE FROM query_log WHERE id IN ("
                        "  SELECT id FROM query_log ORDER BY id LIMIT ?)",
                        (anzahl - self.query_log_max_rows,))
                return neue_id

            # R20-01: Commit-Fehler (SQLITE_FULL/IOERR) liessen die Transaktion offen; der
            # naechste Schreibpfad hielt sie fuer fremd und committete nie wieder — jeder
            # weitere Write des Threads war still verloren. Der Rahmen rollt jetzt zurueck.
            _in_schreib_tx(self, conn, "fts5_log_query", arbeit)
        except (sqlite3.Error, ValueError, TypeError) as exc:
            logger.debug("fts5_memory: query_log nicht geschrieben (%s: %s)",
                         type(exc).__name__, exc)

    def query_log(self, limit: int = 20, days: int = 30,
                  misses_only: bool = False,
                  with_hits_only: bool = False) -> list[dict[str, Any]]:
        """Haeufigste Anfragen der letzten ``days`` Tage, gruppiert nach Query und Kanal.

        ``score_best``/``score_worst`` sind bm25-Werte des Top-Treffers (negativer =
        besser). ``leer`` zaehlt die Anfragen ohne jeden Treffer — das ist der harte
        Bedarf, den ein Gold-Set abdecken muss.
        """
        conn = self._connect()
        grenze = time.strftime("%Y-%m-%dT%H:%M:%S",
                               time.localtime(time.time() - max(1, int(days)) * 86400))
        sql = ("SELECT query, channel, COUNT(*) AS n, SUM(hits=0) AS leer, "
               "MAX(hits) AS max_hits, MIN(best_score) AS score_best, "
               "MAX(best_score) AS score_worst, MAX(created_at) AS zuletzt "
               # 0.1.66: Skip-Zeilen (channel '*+skip:*') sind Gate-Telemetrie, keine
               # unbeantworteten Fragen — sonst stuenden Normalizer-/Follow-up-Skips
               # als "ohne Treffer"-Misses im Miss-Report.
               "FROM query_log WHERE created_at >= ? AND channel NOT LIKE '%+skip:%' ")
        if misses_only:
            sql += "AND hits=0 "
        sql += "GROUP BY query, channel "
        if with_hits_only:
            # Ohne HAVING standen Anfragen, die nie einen Treffer hatten, auch im
            # "Mit Treffern"-Abschnitt des Reports (gemessen: dieselben Zeilen in beiden
            # Listen). miss_report trennt die Abschnitte jetzt ueber diesen Filter.
            sql += "HAVING SUM(hits) > 0 "
        sql += "ORDER BY leer DESC, n DESC LIMIT ?"
        return [dict(r) for r in conn.execute(sql, (grenze, int(limit)))]

    def query_log_stats(self) -> dict[str, Any]:
        """Wie voll ist das Miss-Log: Zeilen, Zeitraum, Anteil Anfragen ohne Treffer."""
        conn = self._connect()
        row = conn.execute(
            "SELECT COUNT(*), SUM(hits=0), MIN(created_at), MAX(created_at) "
            "FROM query_log WHERE channel NOT LIKE '%+skip:%'").fetchone()
        gesamt, leer, von, bis = (row[0] or 0), (row[1] or 0), row[2], row[3]
        return {"queries": gesamt, "without_hits": leer,
                "share_without_hits": round(100.0 * leer / gesamt, 1) if gesamt else 0.0,
                "first": von, "last": bis, "max_rows": self.query_log_max_rows}

    # Origins, unter denen viele unabhaengige Fakten liegen und die kein Dokument sind.
    SAMMELTOPF_ORIGINS = frozenset({"tool", "memory-tool"})
    # R19-16: plan_follow/* sammelt Versionen eines Plans — alle Zeilen stehen auf
    # position=0 (Produktion 03.12.: 257 Zeilen, 21 Origins). Ohne diesen Eintrag liefen
    # relink, neighbors und die Positionspruefung ueber Origins ohne Dokumentreihenfolge.
    SAMMELTOPF_PRAEFIXE = ("session:", "delegation:", "plan_follow/")

    @classmethod
    def ist_sammeltopf(cls, origin: str) -> bool:
        """True fuer Origins ohne Dokumentreihenfolge (R14-08).

        ``tool`` und ``memory-tool`` sammeln alles, was per Tool geschrieben wurde;
        ``session:*``/``delegation:*`` alles einer Sitzung, ``plan_follow/*`` die
        Planstaende. Ein kurzes Dokument mit nur einem Chunk ist ausdruecklich KEIN
        Sammeltopf — es hat nur keine Nachbarn.
        """
        return (origin in cls.SAMMELTOPF_ORIGINS
                or origin.startswith(cls.SAMMELTOPF_PRAEFIXE))

    @_heilt_io_fehler
    def neighbors(self, entry_id: int, span: int = 1) -> list[dict[str, Any]]:
        """Chunks direkt vor/nach ``entry_id`` in derselben Quelldatei.

        Ein Treffer ist oft nur ein Ausschnitt: die Zeile mit dem Fakt steht im Nachbar-
        Chunk derselben Datei (``origin``). Der Prefetch darf das nicht automatisch tun
        (gemessen: kostet Recall, weil es Budget verbraucht), als Nachladen auf Anfrage
        ist es genau richtig.
        """
        conn = self._connect()
        row = conn.execute(
            "SELECT origin, valid_until FROM entries WHERE id=?",
            (int(entry_id),)).fetchone()
        if row is None or not row[0]:
            return []
        origin = row[0]
        span = max(1, min(int(span), 5))
        # R14-08: Sammeltoepfe — origin="tool" (fts5_memory_add), "memory-tool"
        # (on_memory_write), "session:..."/"delegation:..." — sind kein Dokument.
        # Dort waeren "Nachbarn" x-beliebige fremde Fakten (gemessen: infra-Fakt mit
        # shop-/cron-Nachbarn). Ehrlicher Befund: keine Nachbarn.
        if self.ist_sammeltopf(origin):
            return []
        # Position INNERHALB des Dokuments, nicht im globalen ID-Raum: replace_origins()
        # loescht bei einer Aenderung nur die betroffenen Chunks und fuegt sie mit neuen,
        # hoeheren IDs wieder ein — `id BETWEEN` traefe danach fremde Chunks oder keinen.
        rows = conn.execute(
            "SELECT id, content, origin, source, scope, skill, created_at FROM entries "
            "WHERE origin=? AND valid_until=? ORDER BY position, id",
            # R14-P3: Bei einer GESCHLOSSENEN Fassung sind die Nachbarn die Chunks aus
            # demselben Lauf (gleicher valid_until-Stempel), nicht die aktuellen. Vorher
            # war der Filter fest auf '' — context(historie_id) lieferte immer [].
            (origin, row["valid_until"] or "")).fetchall()
        index = next((i for i, r in enumerate(rows) if r["id"] == int(entry_id)), None)
        if index is None:  # pragma: no cover - nur bei parallelem Loeschen zwischen den Queries
            return []
        umfeld = rows[max(0, index - span):index] + rows[index + 1:index + 1 + span]
        return [dict(r) for r in umfeld]

    @staticmethod
    def _raeume_tote_verweise(conn: sqlite3.Connection) -> int:
        """``superseded_by``-Zeiger auf nicht mehr existierende ids auf 0 setzen (R16-03).

        forget() raeumte den Zeiger auf SEINE id, prune_session_fakten alle toten
        Verweise (R15-05) — forget_content und forget_origin taten nichts. Jeder Pfad,
        der ids loescht, muss denselben Zustand hinterlassen; sonst zeigt die Historie
        auf eine id, die es nicht mehr gibt (Audit laeuft ins Leere).
        """
        return conn.execute(
            "UPDATE entries SET superseded_by=0 WHERE superseded_by<>0 AND "
            "superseded_by NOT IN (SELECT id FROM entries)").rowcount

    @_heilt_io_fehler
    def relink_superseded(self, dry_run: bool = True, ketten: bool = False,
                          fremde_pos: bool = False) -> dict[str, int]:
        """``superseded_by`` reparieren: Ziel muss eine gueltige Zeile sein (R18-15).

        Drei Kategorien, nur Dokument-Origins (in Sammeltoepfen ist die Position
        bedeutungslos):

        * ``tot``        — Ziel existiert nicht mehr.
        * ``fremde_pos`` — Ziel steht an einer ANDEREN Position (Altlast vor R17-10;
          Produktion 03.12.: 48 Zeiger).
        * ``kette``      — Ziel ist geschlossen und die Kette endet NICHT in einer
          gueltigen Zeile (Produktion 03.12.: 63 Luecken; die 183 im Runde-18-Report
          waren die Zeiger auf geschlossene Zeilen vor der Praezisierung in 0.1.47).
          Das ist eine Kettenluecke, kein falscher Zeiger: ein Re-Link auf die aktuelle
          Fassung wuerde Zwischenglieder ueberspringen. Deshalb nur mit ``ketten=True``.
          ``nicht_angefasst`` nennt die Luecken, die ein Dry-Run ohne ``ketten=True``
          gesehen, aber nicht in die Kandidatenliste genommen hat.

        ``fremde_pos`` (Zeiger auf eine gueltige Zeile an anderer Position) wird seit
        R21-08 nur gezaehlt, nie umgebogen: nach einem Reorder ist der Zeiger richtig,
        und ein Umbiegen traf 38 von 38 funktionierende Zeiger im Live-Bestand.

        Gesetzt wird die gueltige Zeile an der EIGENEN Position; gibt es keine, 0
        ("ersatzlos verschwunden"). ``dry_run`` (Default) zaehlt nur.
        """
        conn = self._connect()
        if not dry_run:
            self._mark_dirty(conn)
        zeilen = conn.execute(
            "SELECT e.id, e.origin, e.position, e.superseded_by, "
            "       CASE WHEN n.id IS NULL THEN 'tot' "
            "            WHEN n.valid_until <> '' THEN 'kette' "
            "            WHEN n.position <> e.position THEN 'fremde_pos' "
            "            ELSE 'kette' END "
            "FROM entries e LEFT JOIN entries n ON n.id = e.superseded_by "
            "WHERE e.valid_until <> '' AND e.superseded_by <> 0 "
            "  AND e.origin IS NOT NULL AND e.origin <> ''").fetchall()

        def endet_gueltig(start: int) -> bool:
            # R19-09: kein Deckel. Ein Limit von 10 (Startzeile mitgezaehlt) kippte echte
            # Ketten mit 10-19 Gliedern in die Kategorie "Luecke" — in der Produktion 62
            # von 63 Kandidaten. Ein --ketten-Lauf haette den Kopf direkt ans Kettenende
            # gehaengt und die Zwischenglieder uebersprungen. Der Zyklus wird ueber
            # `gesehen` erkannt; mehr als einmal laesst sich keine id besuchen.
            aktuell, gesehen = start, set()
            while True:
                row = conn.execute(
                    "SELECT superseded_by, valid_until FROM entries WHERE id=?",
                    (aktuell,)).fetchone()
                if row is None:
                    return False
                folge, wert = row
                if wert == "":
                    return True
                if not folge or folge in gesehen:
                    return False
                gesehen.add(folge)
                aktuell = folge

        zaehler = {"tot": 0, "fremde_pos": 0, "kette": 0}
        nicht_angefasst = 0
        kandidaten = []
        for eid, origin, pos, sup, art in zeilen:
            if self.ist_sammeltopf(origin or ""):
                continue
            if art == "kette" and endet_gueltig(sup):
                # Intakte Kette: keine Luecke, kein Kandidat.
                continue
            if art == "kette" and not ketten:
                # R19-03: zaehlen statt verschweigen. Der Dry-Run ohne --ketten meldete
                # "Kettenenden 0", obwohl in der Produktion 63 Luecken liegen; der
                # Operator las daraus "nichts zu tun". Angefasst wird weiterhin nichts.
                zaehler["kette"] += 1
                nicht_angefasst += 1
                continue
            if art == "fremde_pos" and not fremde_pos:
                # R21-08: Der Zeiger zeigt auf eine GUELTIGE Fassung. Nach einem Reorder
                # in replace_origins bleibt die geschlossene Zeile auf ihrer alten
                # ``position``, der Nachfolger wandert — der Zeiger ist semantisch richtig
                # und wird hier NICHT angefasst. Ihn auf "die Zeile an meiner Position"
                # umzubiegen traf im Live-Bestand 38 von 38 funktionierende Zeiger und
                # setzte sie auf einen fremden Absatz. Ohne diese Trennung kann das
                # Werkzeug eine echte Fehlverdrahtung nicht von einer Positionsdifferenz
                # unterscheiden — beides sieht in der DB identisch aus.
                # ``fremde_pos=True`` holt das alte Verhalten bewusst zurueck.
                zaehler["fremde_pos"] += 1
                nicht_angefasst += 1
                continue
            zaehler[art] += 1
            kandidaten.append((eid, origin, pos))
        if dry_run or not kandidaten:
            return {**zaehler, "geprueft": len(kandidaten), "geaendert": 0,
                    "nicht_angefasst": nicht_angefasst,
                    "dry_run": int(bool(dry_run))}
        # R19-01: dieselbe Regel wie in add_many (R18-16). Eine offene Transaktion des
        # Aufrufers wird nicht committet; der Lauf betritt einen SAVEPOINT darin.
        eigene_tx = _betrete_schreib_tx(self, conn)
        if eigene_tx:
            conn.execute("BEGIN IMMEDIATE")
        else:
            conn.execute("SAVEPOINT fts5_relink")
        try:
            cur = conn.executemany(
                "UPDATE entries SET superseded_by=COALESCE(("
                "  SELECT n.id FROM entries n WHERE n.origin=? AND n.position=? "
                "  AND n.valid_until='' ORDER BY n.id DESC LIMIT 1), 0) "
                "WHERE id=? AND valid_until<>''",
                [(origin, pos, eid) for eid, origin, pos in kandidaten])
        except BaseException:
            _brich_schreib_tx_ab(conn, eigene_tx, "fts5_relink")
            raise
        _beende_schreib_tx(conn, eigene_tx, "fts5_relink")
        return {**zaehler, "geprueft": len(kandidaten), "geaendert": cur.rowcount,
                "nicht_angefasst": nicht_angefasst, "dry_run": 0}

    @_heilt_io_fehler
    def forget(self, entry_id: int) -> bool:
        conn = self._connect()
        self._mark_dirty(conn)
        ziel = int(entry_id)
        # R14-P3: sonst blieb ein toter Verweis stehen — superseded_by zeigte auf eine
        # geloeschte id, jeder spaetere Blick auf die Historie lief ins Leere.
        # R19-10: eigene Transaktion oder SAVEPOINT in der des Aufrufers. Zwei
        # Statements, deshalb als Block — ein Fehler dazwischen darf keine Zeile
        # geloescht zuruecklassen.
        def arbeit():
            conn.execute("UPDATE entries SET superseded_by=0 WHERE superseded_by=?", (ziel,))
            return conn.execute("DELETE FROM entries WHERE id=?", (ziel,))

        cur = _in_schreib_tx(self, conn, "fts5_forget", arbeit)
        return bool(cur.rowcount)

    @_heilt_io_fehler
    def prune_session_fakten(self, tage: int = 90) -> dict[str, int]:
        """Begrenzt die Lebensdauer von Sitzungs-Fakten (R14, Entscheidung: 90 Tage).

        Betroffen sind ausschliesslich ``origin LIKE 'session:%'`` und
        ``'delegation:%'`` — importierte Dokumente (skills/references) haben kein
        Ablaufdatum. Nebenbei faellt die Altlast ``meta._probe`` weg, die im Code
        keinen Setzer hat (Reste aus einer Probe).
        """
        tage = max(1, int(tage))
        grenze = time.strftime("%Y-%m-%dT%H:%M:%S",
                               time.localtime(time.time() - tage * 86400))
        conn = self._connect()
        self._mark_dirty(conn)
        # R19-10: eigene Transaktion oder SAVEPOINT in der des Aufrufers.
        def arbeit():
            weg = conn.execute(
                "DELETE FROM entries "
                "WHERE (origin LIKE 'session:%' OR origin LIKE 'delegation:%') "
                "AND created_at <> '' AND created_at < ?", (grenze,)).rowcount
            probe = conn.execute("DELETE FROM meta WHERE key='_probe'").rowcount
            # R15-05: Das DELETE kann der Zielpunkt eines superseded_by-Verweises sein
            # (eine gueltige Zeile zeigt auf die Sitzungszeile, die sie ersetzt hat).
            # R16-03: derselbe Helfer wie forget()/forget_content().
            tote = self._raeume_tote_verweise(conn)
            return weg, probe, tote

        weg, probe, tote = _in_schreib_tx(self, conn, "fts5_prune_session", arbeit)
        return {"session_fakten": weg, "meta_probe": probe, "tote_verweise": tote}

    @_heilt_io_fehler
    def forget_origin(self, origin: str) -> int:
        """Loescht alles, was aus einer bestimmten Quelle importiert wurde (Re-Import).

        Ein leerer Origin ist kein Bestand, sondern die Vorgabe von ``add()``: ``DELETE
        WHERE origin=''`` traefe alle Fakten ohne Dokumentbezug (R21-15). Deshalb
        verweigert der Pfad ihn, wie die anderen destruktiven Pfade.
        """
        ziel = (origin or "").strip()
        if not ziel:
            raise ValueError("forget_origin braucht einen Origin — '' wuerde alle "
                             "Eintraege ohne Dokumentbezug loeschen")
        conn = self._connect()
        self._mark_dirty(conn)
        cur = _in_schreib_tx(self, conn, "fts5_forget_origin", lambda: conn.execute(
            "DELETE FROM entries WHERE origin=?", (ziel,)))
        return cur.rowcount

    @_heilt_io_fehler
    def forget_content(self, content: str, origin: Optional[str] = None) -> int:
        """Loescht Eintraege mit exakt diesem Inhalt (Vergleich ueber den Inhalts-Hash).

        Wird von on_memory_write() fuer ``replace``/``remove`` gebraucht: das built-in
        memory-Tool meldet den alten Eintrag in ``metadata["previous_content"]``, hier
        wird er entfernt, bevor die neue Fassung eingefuegt wird. Ohne ``origin`` wuerde
        ein Fakt, der auch in einer Quelldatei steht, aus dem Datei-Import geloescht —
        deshalb setzt der Aufrufer den eigenen Origin.

        Rueckgabe: Anzahl geloeschter Zeilen. Nach der Hash-Entkopplung (UNIQUE pro
        origin) kann derselbe Inhalt mehrfach existieren, darum rowcount statt bool.
        """
        text = (content or "").strip()
        if not text:
            return 0
        h = _norm_hash(text)
        conn = self._connect()
        self._mark_dirty(conn)

        def arbeit() -> int:
            if origin is None:
                cur = conn.execute("DELETE FROM entries WHERE hash=?", (h,))
            else:
                cur = conn.execute("DELETE FROM entries WHERE hash=? AND origin=?", (h, origin))
            geloescht = cur.rowcount
            if not geloescht:
                # Hash-genau hat nicht gepasst (Whitespace, Zeilenumbrueche, Formatierung).
                # Dann bleibt der alte Eintrag stehen und on_memory_write spiegelt die neue
                # Fassung daneben — das Gedaechtnis liefert zwei widersprechende Fakten
                # (gemessen 01.12.2026: 2 gueltige Zeilen nach einem replace, nur debug-Log).
                # Geloescht wird nur, wenn GENAU EIN Kandidat normalisiert gleich ist; bei
                # mehreren waere die Wahl geraten, bei keinem gibt es nichts zu loeschen.
                zusammen = " ".join(text.split())
                sql = ("SELECT id, content FROM entries "
                       "WHERE length(content) BETWEEN ? AND ?")
                params: list[Any] = [max(0, len(text) - 24), len(text) + 24]
                if origin is not None:
                    sql += " AND origin=?"
                    params.append(origin)
                treffer = [r[0] for r in conn.execute(sql, params)
                           if " ".join((r[1] or "").split()) == zusammen]
                if len(treffer) == 1:
                    conn.execute("DELETE FROM entries WHERE id=?", (treffer[0],))
                    geloescht = 1
                    logger.debug("fts5_memory: forget_content unscharf getroffen (id=%s)",
                                 treffer[0])
            # R16-03: forget() nullt Zeiger auf die eigene id, dieser Pfad nicht. Ein
            # superseded_by auf die gerade geloeschte Zeile bliebe stehen und zeigte ins Leere.
            if geloescht:
                self._raeume_tote_verweise(conn)
            return geloescht

        # R20-06: Das nackte conn.commit() hier war die letzte Stelle ohne Rahmen
        # (R19-01/02/10) — es committete die Arbeit des Aufrufers mit. Bei offener
        # Aufrufer-Transaktion laeuft der Loeschvorgang jetzt als SAVEPOINT darin.
        return _in_schreib_tx(self, conn, "fts5_forget_content", arbeit)

    # Welle B/T4 (0.1.69): Datei-Origin (memories/MEMORY.md|USER.md) ist Master; der
    # on_memory_write-Spiegel (origin 'memory-tool') legte textidentische Zeilen doppelt
    # ab (10 Paare in der Live-DB, 2026-12-26). Die Suche dedupliziert Text zwar schon
    # (R26-B7), die Zeilen kosteten aber Index und sauberes replace/remove.

    def has_file_twin(self, content: str) -> bool:
        """True, wenn derselbe Inhalt (normalisiert) schon als Gedaechtnis-Datei-Zeile gilt."""
        text = (content or "").strip()
        if not text:
            return False
        h = _norm_hash(text)
        row = self._connect().execute(
            "SELECT 1 FROM entries WHERE hash=? AND valid_until='' "
            "AND (origin LIKE '%/memories/MEMORY.md' OR origin LIKE '%/memories/USER.md') "
            "LIMIT 1", (h,)).fetchone()
        return row is not None

    def drop_tool_duplicates(self, memory_origins: list[str], dry_run: bool = False) -> int:
        """Entfernt gueltige memory-tool-Zeilen, die identisch zu Gueltigen der Datei-Origins sind.

        Rueckgabe: Anzahl betroffener Zeilen (dry_run: nur gezaehlt, nichts geloescht).
        """
        if not memory_origins:
            return 0
        conn = self._connect()
        platz = ",".join("?" for _ in memory_origins)
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM entries WHERE origin='memory-tool' AND valid_until='' AND hash IN "
            f"(SELECT hash FROM entries WHERE valid_until='' AND origin IN ({platz}))",
            list(memory_origins))]
        if not ids or dry_run:
            return len(ids)

        def arbeit() -> int:
            conn.execute("DELETE FROM entries WHERE id IN (%s)" % ",".join("?" for _ in ids), ids)
            self._raeume_tote_verweise(conn)
            return len(ids)

        return _in_schreib_tx(self, conn, "fts5_drop_tool_duplicates", arbeit)

    # ------------------------------------------------------------------ reads
    @_heilt_io_fehler
    def search(self, query: str, limit: int = 6, scope: str = "",
               skill: str = "", include_superseded: bool = False) -> list[dict[str, Any]]:
        """Zweistufige BM25-Suche: AND-Treffer zuerst, dann OR-Treffer als Auffuellung.

        Beide Pools werden ausgeschoepft (kein vorzeitiger Abbruch), dedupliziert und nach
        (Prioritaet, bm25) gemischt: ein Chunk, der alle Frageterme enthaelt, steht vor einem
        Chunk, der nur ein haeufiges Wort trifft. Rueckgabe nach bm25 (kleiner = besser).

        ``include_superseded`` nimmt seit 0.1.21 auch geschlossene Fassungen mit auf
        (Audit: "was stand vorher da"). Der Normalfall sieht nur gueltige Zeilen, damit
        eine geaenderte Datei nicht zwei widersprechende Antworten liefert.
        """
        limit = max(1, int(limit))
        pool_cap = max(limit * 3, 24)
        collected: list[dict[str, Any]] = []
        seen: set[int] = set()
        # R26-B7: zusaetzlich ueber den TEXT deduplizieren. Derselbe Absatz kann in
        # MEMORY.md, einer SKILL.md und references/ stehen (UNIQUE gilt pro Origin) — bisher
        # belegte er drei von vier Kontext-Slots (gemessen: 3 Origins -> 3 Slots).
        gesehen_text: set[str] = set()
        # Der AND-Pool zuerst: er liefert nur Chunks, die ALLE Frageterme enthalten, und
        # steht damit vor dem OR-Pool. Ab fünf Termen ist er praktisch immer leer (69 % der
        # Bench-Fragen), kostet aber eine zweite MATCH-Query — darum nur bei kurzen Queries.
        pools = [(1, build_match_query(query))]
        if len(query_terms(query)) <= AND_MAX_TERMS:
            pools.insert(0, (0, build_and_query(query)))
        for prio, match in pools:
            if not match:
                continue
            for row in self._run_match(match, pool_cap, scope, skill, include_superseded):
                if row["id"] in seen:
                    continue
                kennung = " ".join(str(row.get("content") or "").split()).lower()
                if kennung in gesehen_text:
                    continue
                gesehen_text.add(kennung)
                seen.add(row["id"])
                row["_prio"] = prio
                collected.append(row)
        collected.sort(key=lambda r: (r["_prio"], r["score"]))
        for row in collected:
            row.pop("_prio", None)
        return collected[:limit]

    def _run_match(self, match: str, limit: int, scope: str = "",
                   skill: str = "", include_superseded: bool = False) -> list[dict[str, Any]]:
        sql = ("SELECT e.id, e.content, e.source, e.origin, e.scope, e.skill, e.created_at, "
               "       e.valid_until, e.superseded_by, "
               # R23-B4: fold ist durchsuchbar, wiegt im Ranking aber 0.0 — sonst
               # verschiebt die zusaetzliche Spalte das BM25 (gemessen: identische
               # Scores und Reihenfolge mit 1.0/1.0/0.0 gegen die alte 2-Spalten-Tabelle).
               "       bm25(entries_fts, 1.0, 1.0, 0.0) AS score "
               "FROM entries_fts JOIN entries e ON e.id = entries_fts.rowid "
               "WHERE entries_fts MATCH ?")
        params: list[Any] = [match]
        if not include_superseded:
            sql += " AND e.valid_until=''"
        if scope:
            sql += " AND e.scope = ?"
            params.append(scope)
        if skill:
            sql += " AND e.skill = ?"
            params.append(skill)
        # R23-B4: ORDER BY rank sortiert mit den DEFAULT-Gewichten (jede Spalte 1.0) und
        # passt damit nicht mehr zum Score: ein Treffer, der NUR ueber die fold-Spalte
        # kommt, waere im Rang bevorzugt, waehrend sein Score 0-Beitrag zeigt. Deshalb
        # explizit gewichtet sortieren. Der vorsortierte Rang-Pfad entfaellt damit
        # (gemessen 4,51 -> 6,05 ms je Query); die Alternative waere ein zweiter
        # FTS-Index nur fuer die Faltung, also zwei Queries pro Suche.
        sql += " ORDER BY bm25(entries_fts, 1.0, 1.0, 0.0) LIMIT ?"
        params.append(limit)
        try:
            rows = [dict(r) for r in self._connect().execute(sql, params).fetchall()]
        except sqlite3.DatabaseError as exc:
            # DatabaseError ist die gemeinsame Oberklasse — nur so kommt auch
            # "database disk image is malformed" (SQLITE_CORRUPT) hier an; als
            # OperationalError waere der Fall ungefangen durchgelaufen.
            # Ein kaputter Query (FTS-Syntax) ist erwartbar: der Aufrufer hat schon eine
            # zweite Variante in petto, leeres Ergebnis ist die richtige Antwort.
            # Alles andere (Tabelle fehlt, "database is locked", "disk image malformed")
            # ist ein Infrastrukturfehler und darf nicht als "keine Treffer" durchgehen —
            # sonst raet der Agent wieder, ohne dass jemand merkt, dass der Index kaputt ist.
            if _ist_io_fehler(exc):
                # Verbindungsproblem, kein Indexbefund: durchlassen, damit der
                # _heilt_io_fehler-Dekorator auf search() die Verbindungen erneuert und
                # den Aufruf wiederholt. Vorher verschluckte dieser Zweig den Fehler
                # (last_error + []), weshalb der Retry auf search() nie anlief
                # (gemessen 01.12.2026: 2/2 Suchen scheiterten, 0 Reconnects).
                raise
            meldung = str(exc).lower()
            if any(h in meldung for h in _QUERY_ERROR_HINTS):
                logger.debug("fts5_memory: MATCH-Query verworfen (%s)", exc)
                return []
            logger.warning("fts5_memory: SUCHINDEX FEHLER — Suche liefert keine Treffer, "
                           "obwohl der Index befragt wurde: %s", exc)
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        # Eine erfolgreiche Befragung raeumt einen *transienten* Alarm (ein einmaliges
        # "database is locked" soll nicht fuer den Rest des Prozesses stehen bleiben).
        # Ein struktureller Befund bleibt: "SUCHINDEX" kommt von integrity_check und
        # wird nur durch einen erfolgreichen Rebuild widerrufen. Vorher loeschte jede
        # Suche mit Treffern die Warnung, obwohl der Index weiter inkonsistent war.
        if self.last_error and not self.last_error.startswith(("SUCHINDEX", "DB-STRUKTUR")):
            self.last_error = None
        elif self.last_error and self._init_alarm:
            # Die Schema-Init war nur blockiert (Lock/read-only); dass diese MATCH-Query
            # Zeilen liefert, beweist, dass der Index benutzbar ist. Ohne diesen Zweig
            # stand der Alarm fuer die gesamte Prozess-Lebensdauer und prefetch() gab
            # statt Erinnerungen einen Banner zurueck (R6-4, gemessen: 146 Zeichen
            # Banner bei 0 Fakten, waehrend die Suche normal traf).
            self.last_error = None
            self._init_alarm = False
        return rows

    @_heilt_io_fehler
    def list_recent(self, limit: int = 20, scope: str = "", skill: str = "") -> list[dict[str, Any]]:
        sql = ("SELECT id, content, source, origin, scope, skill, created_at, valid_until "
               "FROM entries")
        where, params = ["valid_until=''"], []
        if scope:
            where.append("scope = ?")
            params.append(scope)
        if skill:
            where.append("skill = ?")
            params.append(skill)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        return [dict(r) for r in self._connect().execute(sql, params).fetchall()]

    @_heilt_io_fehler
    def get(self, entry_id: int) -> Optional[dict[str, Any]]:
        row = self._connect().execute(
            "SELECT id, content, source, origin, scope, skill, created_at, valid_until, "
            "superseded_by FROM entries WHERE id=?",
            (int(entry_id),)).fetchone()
        return dict(row) if row else None

    def prune_superseded(self, max_days: int = 90) -> int:
        """Geschlossene Fassungen nach ``max_days`` endgueltig entfernen.

        Ohne Deckel waechst der Store mit jedem Skill-Update um die geaenderten Chunks
        (gemessen: 363 bei einem Reindex am 30.11.). Der Suchpfad sieht sie ohnehin nicht,
        sie kosten nur Platz. ``max_days <= 0`` heisst: nie aufraeumen.
        """
        if int(max_days) <= 0:
            return 0
        # Zeitstempel sind Lokalzeit (time.strftime ohne gmtime — wie ueberall im Store).
        # Lokale ISO-Strings sind ueber eine Zeitumstellung NICHT monoton: zweimal
        # "02:30" liegen eine Stunde auseinander. Die Grenze muss deshalb eine Stunde
        # FRUEHER liegen (-3600), nicht spaeter: eine spaetere Grenze wuerde Fassungen
        # loeschen, die noch keine max_days alt sind. Bei 90 Tagen Aufbewahrung ist eine
        # Stunde Mehrbestand irrelevant, eine Stunde zu frueh geloescht ist Datenverlust.
        grenze = time.strftime("%Y-%m-%dT%H:%M:%S",
                               time.localtime(time.time() - int(max_days) * 86400 - 3600))
        conn = self._connect()
        self._mark_dirty(conn)
        cur = _in_schreib_tx(self, conn, "fts5_prune_superseded", lambda: conn.execute(
            "DELETE FROM entries WHERE valid_until<>'' AND valid_until < ?", (grenze,)))
        self._stats_cache = None
        return cur.rowcount or 0

    @_heilt_io_fehler
    def stats(self) -> dict[str, Any]:
        """Bestand, Quellen, Scopes, Skills, Frische.

        Ergebnis wird pro Store-Instanz zwischengespeichert und ueber (mtime, size) von
        DB **und** WAL-Datei invalidiert. Der Aufruf liegt in system_prompt_block() und
        laeuft damit in jedem Turn; ohne Cache kostet er 11,4 ms, mit Cache ~0,03 ms.
        Der Datei-Stempel statt eines reinen In-Memory-Flags, weil der Cron-Reindex in
        einem anderen Prozess schreibt.
        """
        stamp = None if self.db_path == ":memory:" else self._file_stamp()
        if stamp is not None and self._stats_cache is not None and self._stats_cache[0] == stamp:
            return self._stats_cache[1]

        conn = self._connect()
        total = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        # Seit 0.1.21 bleiben geschlossene Fassungen im Store (Audit, "seit wann gilt X").
        # Sie duerfen nicht als Bestand zaehlen: die Suche sieht sie nicht.
        superseded = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE valid_until<>''").fetchone()[0]
        by_source = {r[0]: r[1] for r in conn.execute(
            # R14-P3: ohne LIMIT schrieb ein Store mit vielen Quellen 7.463 Zeichen
            # JSON (400 distinkte source) und sprengte toolMaxChars. Die Gesamtzahl
            # steht als eigenes Feld daneben.
            "SELECT source, COUNT(*) FROM entries WHERE valid_until='' "
            "GROUP BY source ORDER BY 2 DESC LIMIT 25")}
        sources_gesamt = conn.execute(
            "SELECT COUNT(DISTINCT source) FROM entries WHERE valid_until=''").fetchone()[0]
        by_scope = {r[0]: r[1] for r in conn.execute(
            # valid_until='' wie bei by_source/by_skill: geschlossene Fassungen sind
            # Historie, keine gueltigen Eintraege (R13-04: references 17444 statt 17367).
            "SELECT scope, COUNT(*) FROM entries WHERE scope<>'' AND valid_until='' "
            "GROUP BY scope ORDER BY 2 DESC LIMIT 15")}
        # R15-02: Die Liste oben ist gekappt und sagt das nicht. Ohne Gesamtzahl las
        # verify.sh daraus "Skills: 15" bei 175 vorhandenen Skills — ein halb
        # importierter Bestand sah wie ein vollstaendiger aus.
        scopes_gesamt = conn.execute(
            "SELECT COUNT(DISTINCT scope) FROM entries WHERE scope<>'' AND valid_until=''"
        ).fetchone()[0]
        by_skill = {r[0]: r[1] for r in conn.execute(
            # valid_until='' wie bei by_source: geschlossene Fassungen sind Historie,
            # keine gueltigen Eintraege (vorher 24.401 statt 24.241 gezaehlt).
            "SELECT skill, COUNT(*) FROM entries WHERE skill<>'' AND valid_until='' "
            "GROUP BY skill ORDER BY 2 DESC LIMIT 15")}
        skills_gesamt = conn.execute(
            "SELECT COUNT(DISTINCT skill) FROM entries WHERE skill<>'' AND valid_until=''"
        ).fetchone()[0]
        newest = conn.execute("SELECT MAX(created_at) FROM entries").fetchone()[0] or ""
        # db_bytes = Hauptdatei + WAL. Im WAL-Modus liegt der aktuelle Bestand dort:
        # die Hauptdatei kann 4 KB zeigen, waehrend 1 MB im -wal steht (gemessen).
        # Wer daraus Speicherbedarf oder Backup-Volumen ableitet, lag sonst komplett
        # daneben. stamp = (mtime_db, size_db, mtime_wal, size_wal).
        size = (stamp[1] + stamp[3]) if stamp else 0
        result = {"entries": total, "valid": total - superseded, "superseded": superseded,
                  "by_source": by_source, "by_scope": by_scope,
                  "by_skill": by_skill, "sources": sources_gesamt,
                  # R15-02: by_scope/by_skill sind auf 15 gekappt (Budget). Die
                  # Gesamtzahlen stehen daneben, sonst liest ein Aufrufer die Liste als
                  # Bestand (verify.sh meldete "Skills: 15" bei 175).
                  "scopes_gesamt": scopes_gesamt, "skills_gesamt": skills_gesamt,
                  "db_path": _pfad_anzeigbar(self.db_path), "db_bytes": size,
                  # R20-07: meldet, dass diese Datei in diesem Lauf neu angelegt wurde
                  # (Tippfehler im dbPath) — sonst wirkt das leere Gedaechtnis wie "nichts
                  # gespeichert" statt wie "falsche Datei".
                  "db_neu_angelegt": bool(getattr(self, "db_neu_angelegt", False)),
                  "last_indexed": self.get_meta("last_index_run") or newest,
                  "newest_entry": newest}
        if stamp is not None:
            self._stats_cache = (stamp, result)
        return result

    # -------------------------------------------------------------------- meta
    @_heilt_io_fehler
    def set_meta(self, key: str, value: str) -> None:
        conn = self._connect()
        _in_schreib_tx(self, conn, "fts5_meta", lambda: conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value))))
        self._stats_cache = None

    def get_meta(self, key: str, default: str = "") -> str:
        row = self._connect().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def close(self, write_stamp: bool = True) -> None:
        """Schliesst die eigene Verbindung; fremde Threads raeumen kooperativ auf.

        Die Connections liegen thread-lokal. Sie hier einzusammeln und zu schliessen war
        ein Use-after-free (R22-01): Griff ``close()`` eine Verbindung ab, mit der ein
        anderer Thread mitten in ``execute()`` stand, beendete CPython den Prozess mit
        SIGSEGV (gemessen 08.12.2026: 1/20 Einzel-Close, 3/3 im Rundenlauf; erreichbar
        ueber Profilwechsel und Shutdown, weil dort Prefetch-/Turn-Threads laufen).
        Dieselbe Klasse hatte schon 0.1.26 (``_verbindung_verwerfen``).

        Jetzt dasselbe kooperative Muster: Generation erhoehen, eigene Verbindung
        schliessen. Jeder andere Thread merkt die veraltete Generation beim naechsten
        ``_connect()`` und erneuert seine Verbindung selbst. Verbindungen beendeter
        Threads raeumt weiterhin ``_reap_dead_threads()`` ab.

        Der Aufruf ist fuer den Shutdown gedacht. Ein Thread, der danach weiterarbeitet,
        holt sich in ``_connect()`` eine neue Verbindung.

        ``write_stamp=False`` fuer den Abbruchpfad: der Stempel behauptet "sauber
        beendet, Index geprueft". Schreibt ihn eine gescheiterte Initialisierung,
        ueberspringt der naechste Start integrity_check() und arbeitet mit einem leeren
        Index weiter, ohne Alarm (gemessen).
        """
        with self._conn_lock:
            self._generation += 1
            eigene = getattr(self._local, "conn", None)
            self._local.conn = None
            self._local.generation = None
            if eigene is not None:
                self._all_conns = [c for c in self._all_conns if c is not eigene]
                self._conn_owner.pop(id(eigene), None)
        # Verbindungen BEENDETER Threads sind gefahrlos schliessbar (niemand arbeitet
        # mehr darauf) und halten sonst Handles/WAL offen, bis der naechste Connect
        # aufraeumt. Lebende Threads bleiben unangetastet (R22-01).
        self._reap_dead_threads()
        # R22-A4: Dieser Store schreibt ab jetzt nicht mehr — erst danach darf der
        # Flag-Write entscheiden, ob die DB als sauber gilt.
        _dirty_abmelden(os.path.abspath(self.db_path), id(self))
        # R25-3: Der Close hat abgemeldet — der Finalizer darf nicht spaeter erneut
        # laufen (er wuerde nur dieselbe id() verwerfen).
        if self._dirty_finalizer is not None:
            self._dirty_finalizer.detach()
            self._dirty_finalizer = None
        # R21-01 (VERWORFEN 0.1.55): Hier stand ein TRUNCATE-Checkpoint, damit der Stempel
        # ohne WAL-Groesse passt. Er ist am 04.12. live gescheitert: ein Fremdprozess
        # (Migration) leerte die WAL, waehrend der Gateway eine Lesetransaktion hielt —
        # danach bekam JEDER neue Connect im Gateway "disk I/O error", weil der Anker die
        # alte WAL-Generation festhielt. Ein Checkpoint aus einem zweiten Prozess ist
        # nicht sicher; der Preis fuer den ehrlichen Stempel (~0,4 s Startpruefung) bleibt.
        # R21-01: Marker VOR dem Schliessen setzen — auf einer EIGENEN, kurzlebigen
        # Verbindung (R22-02). Frueher nahm der Write kandidaten[0] aus _all_conns, also
        # oft die Verbindung eines anderen Threads, und commit()ete dort dessen offene
        # Transaktion; die uebrigen rollte conn.close() still zurueck.
        sauber = bool(write_stamp) and not self.read_only and self._index_geprueft
        if sauber:
            self._set_clean_flag()
        if eigene is not None:
            try:
                eigene.close()
            except sqlite3.Error:  # bereits geschlossen
                pass
        # R21-03: Der gemerkte Vorher-Wert des busy_timeout gehoert zu DIESER Verbindung
        # (R20-14 nur in _verbindung_verwerfen). Bleibt er stehen, schreibt der naechste
        # Retry ihn auf die neue Verbindung und verwirft ein extern gesetztes Timeout,
        # das nie gelesen wurde.
        self._local.busy_timeout_vorher = None
        # Nach dem Schliessen ist die WAL gecheckpointet bzw. geloescht — erst jetzt
        # stimmt der Fingerabdruck fuer "sauber beendet".
        # Nur stempeln, wenn der Index in diesem Prozess tatsaechlich geprueft wurde
        # (Stempel des Vorlaufs passte oder integrity_check() bestand). Eine
        # uebersprungene Pruefung darf nicht als bestanden gelten (R6-3).
        if write_stamp and not self.read_only and self._index_geprueft:
            self._write_stamp()
