"""Tests fuer die Sicherung vor Schema-Migrationen (0.1.22).

Anlass: Am 30.11.2026 brach eine Migration auf der Live-DB ab (``database disk image is
malformed``). Die einzige Sicherung war zufaellig die des Cron-Laufs. Seither zieht der
Store vor jeder Schema-Arbeit selbst eine Kopie — und migriert nicht, wenn das scheitert.
"""
import os
import sqlite3

import pytest

import store as store_mod
from store import (
    MIGRATION_BACKUP_KEEP,
    MIGRATION_BACKUP_PREFIX,
    SCHEMA_VERSION,
    Store,
)

# Schema-Stand 3 (vor valid_until/superseded_by) — bewusst ohne die neuen Spalten.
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
  UNIQUE(hash, origin)
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _alt_db(pfad, zeilen=3):
    conn = sqlite3.connect(pfad)
    conn.executescript(ALT_SCHEMA)
    for i in range(zeilen):
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, position, "
            "content, hash) VALUES('2026-01-01T00:00:00','skill','skills/a/SKILL.md',"
            "'','a',?,?,?)",
            (i, f"Fakt {i} mit Port {3000 + i}", f"h{i}"))
    conn.commit()
    conn.close()


def _backups(tmp_path):
    return sorted(f for f in os.listdir(str(tmp_path)) if MIGRATION_BACKUP_PREFIX in f)


def _spalten(pfad):
    c = sqlite3.connect(pfad)
    try:
        return [r[1] for r in c.execute("PRAGMA table_info(entries)")]
    finally:
        c.close()


def test_alt_db_bekommt_backup_vor_migration(tmp_path):
    pfad = os.path.join(str(tmp_path), "alt.db")
    _alt_db(pfad)

    st = Store(pfad)                      # loest die Migration aus
    assert st._connect().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    st.close()

    dateien = _backups(tmp_path)
    assert len(dateien) == 1, "genau eine Sicherung vor der Migration"
    kopie = os.path.join(str(tmp_path), dateien[0])
    assert os.path.getsize(kopie) > 0
    # Die Kopie zeigt den Stand VOR der Migration: Daten da, neue Spalten noch nicht.
    assert "valid_until" not in _spalten(kopie)
    c = sqlite3.connect(kopie)
    assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 3
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()


def test_frischer_store_ohne_daten_zieht_kein_backup(tmp_path):
    st = Store(os.path.join(str(tmp_path), "neu.db"))
    st.close()
    assert _backups(tmp_path) == []


def test_aktuelle_db_zieht_kein_backup(tmp_path):
    pfad = os.path.join(str(tmp_path), "s.db")
    st = Store(pfad)
    st.add("Firecrawl laeuft auf Port 3002")
    st.close()

    st2 = Store(pfad)                     # zweiter Start: nichts zu migrieren
    st2.close()
    assert _backups(tmp_path) == []


def test_backup_fehler_verhindert_die_migration(tmp_path, monkeypatch):
    """Fail-safe: ohne Sicherung wird nicht migriert — lieber laut ausfallen."""
    pfad = os.path.join(str(tmp_path), "alt.db")
    _alt_db(pfad)

    def kaputt(self, conn):
        raise OSError("No space left on device")

    monkeypatch.setattr(store_mod.Store, "_backup_vor_migration", kaputt)
    with pytest.raises(RuntimeError, match="Sicherung vor Migration"):
        Store(pfad)

    # Die DB ist unangetastet: altes Schema, alle Zeilen.
    assert "valid_until" not in _spalten(pfad)
    c = sqlite3.connect(pfad)
    assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 3
    c.close()


def test_rotation_behaelt_nur_die_letzten_zwei(tmp_path):
    pfad = os.path.join(str(tmp_path), "s.db")
    st = Store(pfad)
    st.add("Fakt")
    for i in range(4):
        # Echte Sicherung: hat Inhalt und ein gestaffeltes Alter. Die Rotation sortiert
        # nach mtime, nicht nach Namen (0-Byte-Reste werden geloescht, siehe unten).
        datei = pfad + MIGRATION_BACKUP_PREFIX + f"2026010{i}-000000"
        with open(datei, "wb") as fh:
            fh.write(b"x" * 1024)
        os.utime(datei, (1_000_000 + i, 1_000_000 + i))

    st._migrations_backups_rotieren()
    st.close()

    rest = _backups(tmp_path)
    assert len(rest) == MIGRATION_BACKUP_KEEP
    assert rest[-1].endswith("20260103-000000"), "die neueste bleibt"


def test_rotation_loescht_nullbyte_reste(tmp_path):
    """0-Byte-"Sicherungen" duerfen keine intakte verdraengen (Vorfall 01.12.2026)."""
    pfad = os.path.join(str(tmp_path), "z.db")
    st = Store(pfad)
    st.add("Fakt")
    gut = pfad + MIGRATION_BACKUP_PREFIX + "20260101-000000"
    with open(gut, "wb") as fh:
        fh.write(b"x" * 4096)
    os.utime(gut, (1_000_000, 1_000_000))
    # Fuenf 0-Byte-Reste, wie sie im Live-Verzeichnis lagen — alle juenger als die gute.
    for i in range(5):
        rest = pfad + MIGRATION_BACKUP_PREFIX + f"2026019{i}-000000"
        open(rest, "wb").close()
        os.utime(rest, (2_000_000 + i, 2_000_000 + i))

    st._migrations_backups_rotieren()
    st.close()

    uebrig = _backups(tmp_path)
    assert uebrig == [os.path.basename(gut)], f"nur die intakte bleibt, war: {uebrig}"
    assert os.path.getsize(gut) > 0


def test_migration_backup_ist_kein_verzeichnis_und_kein_duplikat(tmp_path):
    """Zwei Läufe auf derselben Altdatenbank dürfen sich nicht gegenseitig stören."""
    pfad = os.path.join(str(tmp_path), "alt.db")
    _alt_db(pfad)
    Store(pfad).close()
    Store(pfad).close()                   # zweiter Lauf: bereits migriert -> kein Backup
    assert len(_backups(tmp_path)) == 1
