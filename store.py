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
  skill      TEXT    NOT NULL DEFAULT '',
  content    TEXT    NOT NULL,
  hash       TEXT    NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS entries_created_idx ON entries(created_at);
CREATE INDEX IF NOT EXISTS entries_scope_idx   ON entries(scope);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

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
"""

# Der UPDATE-Trigger feuert nur bei den Spalten, die im FTS-Index stehen. Ohne das
# "OF content, scope" schreibt jedes Metadaten-Update (z.B. ein skill-Backfill ueber
# 21.000 Zeilen) den kompletten FTS-Index neu — gemessen 4,3 s gegen < 0,2 s.
UPDATE_TRIGGER = """
CREATE TRIGGER entries_au AFTER UPDATE OF content, scope ON entries BEGIN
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
MIN_TOKEN = 2
AND_MAX_TERMS = 5  # ab 6 Termen ist der AND-Pool praktisch immer leer (gemessen 69 % der Fragen)
SPLIT_CHARS = "-_./:"  # Komposita zerlegen: "SearXNG-JSON-API" -> searxng, json, api


def _norm_hash(content: str) -> str:
    return hashlib.sha1(content.strip().encode("utf-8")).hexdigest()


def skill_from_origin(origin: str) -> str:
    """Skill-Name aus einem Import-Pfad: ``skills/<kategorie>/<skill>/...`` -> ``<skill>``.

    Der Importer setzt ``scope`` aus ``basename(dirname(path))``; bei
    ``skills/foo/bar/references/x.md`` ist das ``references``, nicht ``bar``. ``scope``
    bleibt aus Ranking-Gruenden unveraendert (siehe _migrate), darum traegt ``skill``
    den echten Namen.
    """
    parts = (origin or "").replace("\\", "/").split("/")
    if len(parts) >= 3 and parts[0] == "skills" and parts[2]:
        return parts[2]
    return ""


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
        self._migrated = False
        self._stats_cache: Optional[tuple[tuple, dict[str, Any]]] = None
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

    def _init_schema(self) -> None:
        conn = self._connect()
        conn.executescript(SCHEMA)
        if not self._migrated:
            self._migrate(conn)
            self._migrated = True
        conn.commit()

    def _migrate(self, conn: sqlite3.Connection) -> int:
        """Bringt bestehende Stores auf das skill-Schema. Rueckgabe: Anzahl Backfills.

        Die Spalte ``skill`` steht bewusst NICHT im FTS5-Index. ``scope`` bleibt der
        einzige indexierte Text neben ``content``, damit sich das BM25-Ranking durch die
        Migration nicht verschiebt — belegt durch test_ranking_snapshot_unchanged.
        """
        columns = {row[1] for row in conn.execute("PRAGMA table_info(entries)")}
        backfilled = 0
        if "skill" not in columns:
            conn.execute("ALTER TABLE entries ADD COLUMN skill TEXT NOT NULL DEFAULT ''")
            backfilled = self._backfill_skill(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS entries_skill_idx ON entries(skill)")
        # origin-Index: der Importer fragt je Quelldatei die vorhandenen Hashes ab. Ohne
        # Index ist das ein Full Table Scan pro Datei (1.891 x 21.000 Zeilen = 15 s).
        conn.execute("CREATE INDEX IF NOT EXISTS entries_origin_idx ON entries(origin)")
        # UPDATE-Trigger auf die indexierten Spalten verengen: alte Trigger aus frueheren
        # Versionen kennen das "OF content, scope" nicht und wuerden bei jedem skill-Update
        # den kompletten FTS-Index neu schreiben.
        conn.execute("DROP TRIGGER IF EXISTS entries_au")
        conn.executescript(UPDATE_TRIGGER)
        return backfilled

    def _backfill_skill(self, conn: sqlite3.Connection) -> int:
        updates = []
        for entry_id, origin in conn.execute("SELECT id, origin FROM entries WHERE skill=''"):
            skill = skill_from_origin(origin)
            if skill:
                updates.append((skill, entry_id))
        if updates:
            conn.executemany("UPDATE entries SET skill=? WHERE id=?", updates)
        return len(updates)

    # ----------------------------------------------------------------- writes
    def _rows_for(self, items: Iterable[dict[str, Any]], now: str) -> list[tuple]:
        rows = []
        for item in items:
            text = (item.get("content") or "").strip()
            if not text:
                continue
            origin = item.get("origin", "") or ""
            rows.append((now, item.get("source", "manual") or "manual", origin,
                         item.get("scope", "") or "", item.get("skill", "") or
                         skill_from_origin(origin), text, _norm_hash(text)))
        return rows

    def _insert_rows(self, conn: sqlite3.Connection, rows: list[tuple]) -> None:
        """Fuegt vorbereitete Zeilen ein, OHNE zu committen (Aufrufer besitzt die Transaktion)."""
        if rows:
            conn.executemany(
                "INSERT OR IGNORE INTO entries(created_at, source, origin, scope, skill, "
                "content, hash) VALUES(?,?,?,?,?,?,?)", rows)

    def add(self, content: str, source: str = "manual", origin: str = "",
            scope: str = "", skill: str = "") -> Optional[int]:
        """Fuegt einen Eintrag hinzu. Idempotent ueber sha1(content).

        Rueckgabe: id bei neuem Eintrag, None wenn bereits vorhanden oder leer.
        """
        text = (content or "").strip()
        if not text:
            return None
        h = _norm_hash(text)
        conn = self._connect()
        cur = conn.execute(
            "INSERT OR IGNORE INTO entries(created_at, source, origin, scope, skill, content, hash) "
            "VALUES(?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%dT%H:%M:%S"), source, origin, scope,
             skill or skill_from_origin(origin), text, h))
        conn.commit()
        return cur.lastrowid if cur.rowcount else None

    def add_many(self, items: Iterable[dict[str, Any]]) -> int:
        """Batch-Insert in einer Transaktion. Jedes item: content (Pflicht), source,
        origin, scope, skill."""
        conn = self._connect()
        rows = self._rows_for(items, time.strftime("%Y-%m-%dT%H:%M:%S"))
        if not rows:
            return 0
        # COUNT-Differenz statt cursor.rowcount/total_changes: die FTS-Trigger zaehlen
        # sonst mit und liefern ein Vielfaches der echten Einfuegungen.
        before = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        with conn:  # eine Transaktion statt commit pro Zeile
            self._insert_rows(conn, rows)
        return conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - before

    # ---------------------------------------------------------- reconciliation
    PROTECTED_ORIGINS = frozenset({"", "tool"})
    IMPORT_SOURCES = frozenset({"memory", "user", "skill", "reference"})

    def replace_origins(self, mapping: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
        """Bringt je origin den Bestand auf den Stand der Quelle (Diff, nicht Blind-Replace).

        Verglichen werden die Inhalts-Hashes: nur verschwundene Chunks werden geloescht,
        nur neue eingefuegt. Ein Lauf ohne Aenderung schreibt damit null Zeilen — ein
        blindes delete+insert kostete gemessen 20 s und 6,6 MB DB-Wachstum pro Lauf.

        Guard: ein leerer oder geschuetzter origin (``""``, ``"tool"``) wird nie angefasst —
        sonst wuerde ein Bug im Aufrufer alle manuell gespeicherten Fakten loeschen.
        Bricht irgendetwas ab, rollt die Transaktion ALLE origins zurueck (getestet in
        test_replace_origins_rollback_laesst_alte_eintraege_stehen).
        """
        conn = self._connect()
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        added = removed = 0
        with conn:
            for origin, items in mapping.items():
                if not origin or origin in self.PROTECTED_ORIGINS:
                    continue
                rows = self._rows_for(items, now)
                have = {row[0] for row in conn.execute(
                    "SELECT hash FROM entries WHERE origin=? AND source IN "
                    "('memory','user','skill','reference')", (origin,))}
                want = {row[6] for row in rows}
                weg = have - want
                if weg:
                    conn.executemany(
                        "DELETE FROM entries WHERE origin=? AND hash=?",
                        [(origin, h) for h in weg])
                    removed += len(weg)
                neu = [row for row in rows if row[6] not in have]
                if neu:
                    before = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
                    self._insert_rows(conn, neu)
                    added += conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] - before
        return {"added": added, "removed": removed}

    def purge_missing_origins(self, keep: set[str]) -> int:
        """Loescht importierte Eintraege, deren Quelldatei es nicht mehr gibt.

        Nur Quellen, die der Importer kontrolliert (memory/user/skill/reference); Eintraege
        aus dem Tool (``origin="tool"``, ``source="manual"``) bleiben unberuehrt.
        """
        conn = self._connect()
        known = [row[0] for row in conn.execute(
            "SELECT DISTINCT origin FROM entries WHERE source IN "
            "('memory','user','skill','reference')")]
        weg = [o for o in known if o and o not in keep and o not in self.PROTECTED_ORIGINS]
        if not weg:
            return 0
        deleted = 0
        with conn:
            for origin in weg:
                deleted += conn.execute(
                    "DELETE FROM entries WHERE origin=? AND source IN "
                    "('memory','user','skill','reference')", (origin,)).rowcount
        return deleted

    def optimize(self, vacuum_freelist_pct: float = 15.0) -> dict[str, Any]:
        """FTS-Segmente zusammenfassen, WAL zurueckgeben, DB bei Bedarf verdichten.

        ``optimize`` merged die beim Schreiben entstandenen Segmente; PASSIVE-Checkpoint
        blockiert keine offenen Reader (TRUNCATE wuerde es tun). VACUUM nur, wenn mehr als
        ``vacuum_freelist_pct`` Prozent der Seiten frei sind — sonst waere jeder Lauf eine
        Komplettkopie der Datei.
        """
        conn = self._connect()
        conn.execute("INSERT INTO entries_fts(entries_fts) VALUES('optimize')")
        conn.commit()
        busy, log_frames, checkpointed = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        pages = conn.execute("PRAGMA page_count").fetchone()[0] or 0
        free = conn.execute("PRAGMA freelist_count").fetchone()[0] or 0
        vacuumed = False
        if pages and (free / pages) * 100 >= vacuum_freelist_pct:
            conn.execute("VACUUM")
            vacuumed = True
        self._stats_cache = None
        return {"busy": busy, "log_frames": log_frames, "checkpointed": checkpointed,
                "freelist_pages": free, "vacuumed": vacuumed}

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
    def search(self, query: str, limit: int = 6, scope: str = "",
               skill: str = "") -> list[dict[str, Any]]:
        """Zweistufige BM25-Suche: AND-Treffer zuerst, dann OR-Treffer als Auffuellung.

        Beide Pools werden ausgeschoepft (kein vorzeitiger Abbruch), dedupliziert und nach
        (Prioritaet, bm25) gemischt: ein Chunk, der alle Frageterme enthaelt, steht vor einem
        Chunk, der nur ein haeufiges Wort trifft. Rueckgabe nach bm25 (kleiner = besser).
        """
        limit = max(1, int(limit))
        pool_cap = max(limit * 3, 24)
        collected: list[dict[str, Any]] = []
        seen: set[int] = set()
        # Der AND-Pool zuerst: er liefert nur Chunks, die ALLE Frageterme enthalten, und
        # steht damit vor dem OR-Pool. Ab fünf Termen ist er praktisch immer leer (69 % der
        # Bench-Fragen), kostet aber eine zweite MATCH-Query — darum nur bei kurzen Queries.
        pools = [(1, build_match_query(query))]
        if len(query_terms(query)) <= AND_MAX_TERMS:
            pools.insert(0, (0, build_and_query(query)))
        for prio, match in pools:
            if not match:
                continue
            for row in self._run_match(match, pool_cap, scope, skill):
                if row["id"] in seen:
                    continue
                seen.add(row["id"])
                row["_prio"] = prio
                collected.append(row)
        collected.sort(key=lambda r: (r["_prio"], r["score"]))
        for row in collected:
            row.pop("_prio", None)
        return collected[:limit]

    def _run_match(self, match: str, limit: int, scope: str = "",
                   skill: str = "") -> list[dict[str, Any]]:
        sql = ("SELECT e.id, e.content, e.source, e.origin, e.scope, e.skill, e.created_at, "
               "       bm25(entries_fts) AS score "
               "FROM entries_fts JOIN entries e ON e.id = entries_fts.rowid "
               "WHERE entries_fts MATCH ?")
        params: list[Any] = [match]
        if scope:
            sql += " AND e.scope = ?"
            params.append(scope)
        if skill:
            sql += " AND e.skill = ?"
            params.append(skill)
        sql += " ORDER BY score LIMIT ?"
        params.append(limit)
        try:
            return [dict(r) for r in self._connect().execute(sql, params).fetchall()]
        except sqlite3.OperationalError:
            return []

    def list_recent(self, limit: int = 20, scope: str = "", skill: str = "") -> list[dict[str, Any]]:
        sql = "SELECT id, content, source, origin, scope, skill, created_at FROM entries"
        where, params = [], []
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

    def get(self, entry_id: int) -> Optional[dict[str, Any]]:
        row = self._connect().execute(
            "SELECT id, content, source, origin, scope, skill, created_at FROM entries WHERE id=?",
            (int(entry_id),)).fetchone()
        return dict(row) if row else None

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
        by_source = {r[0]: r[1] for r in conn.execute(
            "SELECT source, COUNT(*) FROM entries GROUP BY source ORDER BY 2 DESC")}
        by_scope = {r[0]: r[1] for r in conn.execute(
            "SELECT scope, COUNT(*) FROM entries WHERE scope<>'' GROUP BY scope "
            "ORDER BY 2 DESC LIMIT 15")}
        by_skill = {r[0]: r[1] for r in conn.execute(
            "SELECT skill, COUNT(*) FROM entries WHERE skill<>'' GROUP BY skill "
            "ORDER BY 2 DESC LIMIT 15")}
        newest = conn.execute("SELECT MAX(created_at) FROM entries").fetchone()[0] or ""
        size = stamp[1] if stamp else 0
        result = {"entries": total, "by_source": by_source, "by_scope": by_scope,
                  "by_skill": by_skill, "db_path": self.db_path, "db_bytes": size,
                  "last_indexed": self.get_meta("last_index_run") or newest,
                  "newest_entry": newest}
        if stamp is not None:
            self._stats_cache = (stamp, result)
        return result

    # -------------------------------------------------------------------- meta
    def set_meta(self, key: str, value: str) -> None:
        conn = self._connect()
        conn.execute("INSERT INTO meta(key, value) VALUES(?,?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        conn.commit()
        self._stats_cache = None

    def get_meta(self, key: str, default: str = "") -> str:
        row = self._connect().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def close(self) -> None:
        """Schliesst die Verbindung des aktuellen Threads (andere Threads schliessen selbst)."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
