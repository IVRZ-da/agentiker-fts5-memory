"""R22-A3/A4/A5 + B1/B2: Writer-Marker, fehlende DB, stiller Config-Fehler.

Der Marker ``clean_shutdown`` ist EINE Zeile pro DB. Diese Tests halten fest, wer ihn
setzen und zuruecksetzen darf — und dass ein Konfigurationsfehler nicht mehr still
aussieht wie "leerer Speicher".
"""
from __future__ import annotations

import os
import sqlite3
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import fts5_memory as plugin  # noqa: E402

from store import Store  # noqa: E402


def _meta(db: Path, key: str):
    con = sqlite3.connect(str(db), timeout=0.5)
    try:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def _set_meta(db: Path, key: str, wert: str) -> None:
    con = sqlite3.connect(str(db), timeout=0.5)
    try:
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, wert))
        con.commit()
    finally:
        con.close()


def test_ein_store_schreibt_pid_und_close_setzt_1(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("fakt", source="manual", origin="tool")
    assert _meta(db, "clean_shutdown") == f"0:{os.getpid()}"
    st.close()
    assert _meta(db, "clean_shutdown") == "1"


def test_zweiter_store_hebt_das_0_nicht_auf(tmp_path: Path) -> None:
    """A4: Store B schliesst, waehrend A noch schreibt — der Marker muss 0 bleiben."""
    db = tmp_path / "m.db"
    a = Store(str(db))
    a.add("fakt von a", source="manual", origin="tool")

    b = Store(str(db))
    b.close()                      # b hat nie geschrieben
    assert _meta(db, "clean_shutdown") == f"0:{os.getpid()}", \
        "close() eines zweiten Stores hat das 0 des Schreibers ueberschrieben"

    a.close()
    assert _meta(db, "clean_shutdown") == "1"


def test_fremde_pid_bleibt_stehen(tmp_path: Path) -> None:
    """A5: ein abgestuerzter Fremdprozess darf nicht als 'sauber' gelten."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("fakt", source="manual", origin="tool")
    st.close()
    _set_meta(db, "clean_shutdown", "0:999999")   # fremde PID, Prozess "abgestuerzt"

    wieder = Store(str(db))
    assert wieder._index_geprueft is True, "der Start nach fremdem 0 hat nicht geprueft"
    wieder.add("zweiter fakt", source="manual", origin="tool")
    assert _meta(db, "clean_shutdown") == f"0:{os.getpid()}"
    wieder.close()
    # Die DB gehoert jetzt diesem Prozess: sein Close darf auf 1 heben.
    assert _meta(db, "clean_shutdown") == "1"


def test_marker_rollt_mit_der_transaktion_zurueck(tmp_path: Path) -> None:
    """A3: kein Latch — ein abgebrochener Write hinterlaesst keinen Marker."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("basis", source="manual", origin="tool")
    st.close()
    assert _meta(db, "clean_shutdown") == "1"

    conn = st._connect()
    conn.execute("BEGIN IMMEDIATE")
    st._mark_dirty(conn)
    assert _meta(db, "clean_shutdown") == "1"   # noch nicht committet
    conn.rollback()
    assert _meta(db, "clean_shutdown") == "1", "Marker hat den Rollback ueberlebt"
    st.close()


def test_fehlender_dbpfad_ist_nicht_verfuegbar(tmp_path, monkeypatch) -> None:
    """B1: expliziter dbPath ohne Datei ist ein Fehler, kein 'leerer Speicher'."""
    fehlt = tmp_path / "gibt-es-nicht.db"
    monkeypatch.setenv("FTS5_MEMORY_DB", str(fehlt))
    monkeypatch.setenv("FTS5_MEMORY_TOKENS", "0")
    prov = plugin.Fts5MemoryProvider()
    assert prov.is_available() is False
    assert "dbPath" in prov.unavailable_reason()
    assert not fehlt.exists(), "is_available() hat die fehlende DB angelegt"


def test_config_fehler_wird_gemeldet(monkeypatch, caplog) -> None:
    """B2: ein Config-Lesefehler faellt nicht mehr still auf DEFAULTS zurueck."""
    pkg = types.ModuleType("hermes_cli")
    pkg.__path__ = []  # type: ignore[attr-defined]
    cfg_mod = types.ModuleType("hermes_cli.config")

    def boom():
        raise RuntimeError("config kaputt")

    cfg_mod.load_config_readonly = boom  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", cfg_mod)
    monkeypatch.setattr(plugin, "_CONFIG_WARNUNG", None, raising=False)

    with caplog.at_level("WARNING", logger="fts5_memory"):
        plugin._load_settings()

    assert plugin._CONFIG_FEHLER is not None
    assert "config kaputt" in plugin._CONFIG_FEHLER
    assert any("Config nicht lesbar" in r.message for r in caplog.records)
