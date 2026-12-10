"""R23-B4: ß und ss muessen sich gegenseitig finden — ohne Rauschen.

Der Index laeuft mit ``remove_diacritics 2``; das faltet ä/ö/ü, aber ß bleibt ß.
Gemessen am 10.12.2026 auf der Live-DB: "straße" 12 Treffer, "strasse" 8 — vier
Fakten waren ueber die andere Schreibweise unerreichbar. Die alte Faltung
``ss -> s`` ("strasse" -> "strase") traf nie etwas.

Loesung: ``entries.fold`` (generiert, ß -> ss) als dritte FTS-Spalte, Query-Faltung
ß -> ss, Gewicht 0.0 im bm25 (Ranking unveraendert).
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import (  # noqa: E402
    DELETE_TRIGGER_SQL,
    FTS_TABLE_SQL,
    INSERT_TRIGGER_SQL,
    SCHEMA,
    SCHEMA_VERSION,
    UPDATE_TRIGGER,
    Store,
    _umlaut_variant,
)

# Schema-Stand 0.1.58 (user_version 4): keine fold-Spalte, FTS mit zwei Spalten.
ALT_SCHEMA = """
CREATE TABLE entries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'manual',
  origin TEXT NOT NULL DEFAULT '',
  scope TEXT NOT NULL DEFAULT '',
  skill TEXT NOT NULL DEFAULT '',
  position INTEGER NOT NULL DEFAULT 0,
  content TEXT NOT NULL,
  hash TEXT NOT NULL,
  valid_until TEXT NOT NULL DEFAULT '',
  superseded_by INTEGER NOT NULL DEFAULT 0,
  UNIQUE(hash, origin)
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE query_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  channel TEXT NOT NULL DEFAULT 'prefetch',
  query TEXT NOT NULL,
  hits INTEGER NOT NULL DEFAULT 0,
  best_score REAL NOT NULL DEFAULT 0,
  session_id TEXT NOT NULL DEFAULT ''
);
CREATE VIRTUAL TABLE entries_fts USING fts5(
  content, scope, content='entries', content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);
CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
END;
CREATE TRIGGER entries_au AFTER UPDATE OF content, scope ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
PRAGMA user_version=4;
"""


def test_scharfes_s_wird_ueberall_gefunden(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "m.db"))
    try:
        st.add("Die Straße ist wegen Bauarbeiten gesperrt.", source="manual",
               origin="t/a", scope="t")
        assert len(st.search("strasse", 5)) == 1
        assert len(st.search("straße", 5)) == 1
        # Die Zusatzvariante darf den Originaltext nicht ersetzen.
        treffer = st.search("strasse", 5)[0]
        assert "Straße" in treffer["content"]
    finally:
        st.close()


def test_umlaut_s_und_ss_in_beiden_richtungen(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "m.db"))
    try:
        st.add("Der Fußweg ist zu.", source="manual", origin="t/a", scope="t")
        st.add("Bitte schließen Sie die Tür.", source="manual", origin="t/b", scope="t")
        assert len(st.search("fuss", 5)) == 1
        assert len(st.search("fuß", 5)) == 1
        assert len(st.search("schliessen", 5)) == 1
        assert len(st.search("schließen", 5)) == 1
    finally:
        st.close()


def test_kein_fus_rauschen_mehr(tmp_path: Path) -> None:
    """``ss -> s`` machte aus "fuss" die Variante "fus"* — die traf "Fusion"."""
    st = Store(str(tmp_path / "m.db"))
    try:
        st.add("Fusion von Datenbanken", source="manual", origin="t/a", scope="t")
        st.add("Der Fußweg ist zu.", source="manual", origin="t/b", scope="t")
        ids = [r["origin"] for r in st.search("fuss", 10)]
        assert ids == ["t/b"], ids
    finally:
        st.close()


def test_faltung_der_query_terme() -> None:
    assert _umlaut_variant("straße") == "strasse"
    assert _umlaut_variant("Straße".lower()) == "strasse"
    # ss -> s ist entfallen: daraus wurde "strase" und traf nichts.
    assert _umlaut_variant("strasse") == ""
    assert _umlaut_variant("fuss") == ""
    # Die Umlaut-Umschrift bleibt erhalten.
    assert _umlaut_variant("plaene") == "plane"


def test_schema_und_migration_konstanten_passen_zusammen() -> None:
    """SCHEMA ist inline, _migrate_fold nutzt Konstanten — beide muessen fold tragen."""
    for text in (SCHEMA, FTS_TABLE_SQL, INSERT_TRIGGER_SQL, DELETE_TRIGGER_SQL, UPDATE_TRIGGER):
        assert "fold" in text


def test_migration_zieht_bestehende_eintraege_nach(tmp_path: Path) -> None:
    """Eine DB im 0.1.58-Stand (v4, ohne fold) wird beim Oeffnen migriert."""
    db = tmp_path / "alt.db"
    con = sqlite3.connect(str(db))
    try:
        con.executescript(ALT_SCHEMA)
        con.execute("INSERT INTO entries(created_at, source, origin, scope, content, hash) "
                    "VALUES('2026-12-01T00:00:00', 'manual', 't/alt', 't', "
                    "'Die Straße war gesperrt.', 'h1')")
        con.commit()
        assert con.execute("PRAGMA user_version").fetchone()[0] == 4
    finally:
        con.close()

    st = Store(str(db))
    try:
        # Migration: ß-Zeile ist ueber die ss-Schreibweise erreichbar.
        assert len(st.search("strasse", 5)) == 1
        assert len(st.search("straße", 5)) == 1
    finally:
        st.close()

    con = sqlite3.connect(str(db))
    try:
        assert con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        spalten = {r[1] for r in con.execute("PRAGMA table_xinfo(entries)")}
        assert "fold" in spalten
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert con.execute("INSERT INTO entries_fts(entries_fts) VALUES('integrity-check')"
                           ).fetchall() is not None
    finally:
        con.close()
