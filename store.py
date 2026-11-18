"""SQLite-FTS5-Speicher fuer agentiker-fts5-memory.

Kein LLM, kein Netzwerk, keine Abhaengigkeiten ausser der Standardbibliothek.
Alle Operationen sind deterministisch; BM25 liefert die Rangfolge.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".hermes", "fts5_memory", "memory.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT    NOT NULL,
  source     TEXT    NOT NULL DEFAULT 'manual',
  origin     TEXT    NOT NULL DEFAULT '',
  scope      TEXT    NOT NULL DEFAULT '',
  content    TEXT    NOT NULL,
  hash       TEXT    NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS entries_created_idx ON entries(created_at);
CREATE INDEX IF NOT EXISTS entries_scope_idx   ON entries(scope);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  content,
  scope,
  content='entries',
  content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
"""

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
MIN_TOKEN = 3
SPLIT_CHARS = "-_./:"  # Komposita zerlegen: "SearXNG-JSON-API" -> searxng, json, api


def _norm_hash(content: str) -> str:
    return hashlib.sha1(content.strip().encode("utf-8")).hexdigest()


def query_terms(query: str) -> list[str]:
    """Zerlegt eine Frage in suchbare Terme: lowercase, Sonderzeichen weg, Stoppwoerter raus."""
    raw = "".join(ch if (ch.isalnum() or ch in SPLIT_CHARS) else " " for ch in (query or "").lower())
    for ch in SPLIT_CHARS:
        raw = raw.replace(ch, " ")
    seen, ordered = set(), []
    for token in raw.split():
        token = token.strip()
        if len(token) < MIN_TOKEN or token in STOPWORDS or token.isdigit() and len(token) < 2:
            continue
        if token not in seen:
            seen.add(token)
            ordered.append(token)
    return ordered


def _umlaut_variant(token: str) -> str:
    """Deutsche Umschrift auf die Index-Konvention bringen (ae->a, oe->o, ue->u, ss->s).

    Der FTS5-Index laeuft mit remove_diacritics=2, dort wird "Pläne" zu "plane". Eine
    Frage, die "Plaene" schreibt, wuerde ohne diese Faltung nie treffen. Die Variante wird
    nur ZUSÄTZLICH in die OR-Query gehaengt, nie als Ersatz — dadurch entsteht hoechstens
    etwas Rauschen, nie ein verlorener Treffer.
    """
    out = token.replace("ae", "a").replace("oe", "o").replace("ue", "u").replace("ss", "s")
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


class Store:
    """FTS5-Store mit thread-lokalen Verbindungen.

    sqlite3-Connections duerfen nur im erzeugenden Thread benutzt werden. Hermes ruft
    prefetch() und Tool-Aufrufe aus unterschiedlichen Threads auf, deshalb haelt jeder
    Thread seine eigene Verbindung (threading.local). WAL + timeout=10 regeln parallele
    Schreibzugriffe; die Datei bleibt eine einzige.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or DEFAULT_DB
        if self.db_path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._local = threading.local()
        self._init_schema()

    # ---------------------------------------------------------------- intern
    def _connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
            conn.row_factory = sqlite3.Row
            if self.db_path != ":memory:":
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        conn.executescript(SCHEMA)
        conn.commit()

    # ----------------------------------------------------------------- writes
    def add(self, content: str, source: str = "manual", origin: str = "",
            scope: str = "") -> Optional[int]:
        """Fuegt einen Eintrag hinzu. Idempotent ueber sha1(content).

        Rueckgabe: id bei neuem Eintrag, None wenn bereits vorhanden oder leer.
        """
        text = (content or "").strip()
        if not text:
            return None
        h = _norm_hash(text)
        conn = self._connect()
        cur = conn.execute(
            "INSERT OR IGNORE INTO entries(created_at, source, origin, scope, content, hash) "
            "VALUES(?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%dT%H:%M:%S"), source, origin, scope, text, h))
        conn.commit()
        return cur.lastrowid if cur.rowcount else None

    def add_many(self, items: Iterable[dict[str, Any]]) -> int:
        """Batch-Insert. Jedes item: content (Pflicht), source, origin, scope."""
        added = 0
        for item in items:
            if self.add(item.get("content", ""), item.get("source", "manual"),
                        item.get("origin", ""), item.get("scope", "")):
                added += 1
        return added

    def forget(self, entry_id: int) -> bool:
        conn = self._connect()
        cur = conn.execute("DELETE FROM entries WHERE id=?", (int(entry_id),))
        conn.commit()
        return bool(cur.rowcount)

    def forget_origin(self, origin: str) -> int:
        """Loescht alles, was aus einer bestimmten Quelle importiert wurde (Re-Import)."""
        conn = self._connect()
        cur = conn.execute("DELETE FROM entries WHERE origin=?", (origin,))
        conn.commit()
        return cur.rowcount

    # ------------------------------------------------------------------ reads
    def search(self, query: str, limit: int = 6, scope: str = "") -> list[dict[str, Any]]:
        """Zweistufige BM25-Suche: AND-Treffer zuerst, dann OR-Treffer als Auffuellung.

        Beide Pools werden ausgeschoepft (kein vorzeitiger Abbruch), dedupliziert und nach
        (Prioritaet, bm25) gemischt: ein Chunk, der alle Frageterme enthaelt, steht vor einem
        Chunk, der nur ein haeufiges Wort trifft. Rueckgabe nach bm25 (kleiner = besser).
        """
        limit = max(1, int(limit))
        pool_cap = max(limit * 3, 24)
        collected: list[dict[str, Any]] = []
        seen: set[int] = set()
        for prio, match in ((0, build_and_query(query)), (1, build_match_query(query))):
            if not match:
                continue
            for row in self._run_match(match, pool_cap, scope):
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                row["_prio"] = prio
                collected.append(row)
        collected.sort(key=lambda r: (r["_prio"], r["score"]))
        for row in collected:
            row.pop("_prio", None)
        return collected[:limit]

    def _run_match(self, match: str, limit: int, scope: str) -> list[dict[str, Any]]:
        sql = ("SELECT e.id, e.content, e.source, e.origin, e.scope, e.created_at, "
               "       bm25(entries_fts) AS score "
               "FROM entries_fts JOIN entries e ON e.id = entries_fts.rowid "
               "WHERE entries_fts MATCH ?")
        params: list[Any] = [match]
        if scope:
            sql += " AND e.scope = ?"
            params.append(scope)
        sql += " ORDER BY score LIMIT ?"
        params.append(limit)
        try:
            return [dict(r) for r in self._connect().execute(sql, params).fetchall()]
        except sqlite3.OperationalError:
            return []

    def list_recent(self, limit: int = 20, scope: str = "") -> list[dict[str, Any]]:
        sql = "SELECT id, content, source, origin, scope, created_at FROM entries"
        params: list[Any] = []
        if scope:
            sql += " WHERE scope = ?"
            params.append(scope)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, int(limit)))
        return [dict(r) for r in self._connect().execute(sql, params).fetchall()]

    def get(self, entry_id: int) -> Optional[dict[str, Any]]:
        row = self._connect().execute(
            "SELECT id, content, source, origin, scope, created_at FROM entries WHERE id=?",
            (int(entry_id),)).fetchone()
        return dict(row) if row else None

    def stats(self) -> dict[str, Any]:
        conn = self._connect()
        total = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        by_source = {r[0]: r[1] for r in conn.execute(
            "SELECT source, COUNT(*) FROM entries GROUP BY source ORDER BY 2 DESC")}
        by_scope = {r[0]: r[1] for r in conn.execute(
            "SELECT scope, COUNT(*) FROM entries WHERE scope<>'' GROUP BY scope "
            "ORDER BY 2 DESC LIMIT 15")}
        size = os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0
        return {"entries": total, "by_source": by_source, "by_scope": by_scope,
                "db_path": self.db_path, "db_bytes": size}

    def close(self) -> None:
        """Schliesst die Verbindung des aktuellen Threads (andere Threads schliessen selbst)."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
