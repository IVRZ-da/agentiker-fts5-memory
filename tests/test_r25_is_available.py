"""R25-1/R25-2: is_available() darf nicht luegen und nichts anlegen.

Gemessen an 0.1.59 (Runde 23, Befunde ed4742d8 und 211954ce):
- eine 0444-DB meldete ``True``, danach scheiterte jedes ``add()`` mit "attempt to write
  a readonly database";
- eine 0-Byte-Datei wurde beim Pruefen von 0 auf 4096 Byte gebracht (Schema + WAL),
  eine abgeschnittene DB galt danach als verfuegbar.

Beide Befunde teilen sich dieselbe Funktion: erst pruefen, dann oeffnen — und zwar lesend.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fts5_memory import Fts5MemoryProvider  # noqa: E402
from fts5_memory.store import Store  # noqa: E402


def _provider(db: Path, **extra) -> Fts5MemoryProvider:
    p = Fts5MemoryProvider()
    p._settings.update({"dbPath": str(db), "enabled": True, **extra})
    return p


def _gefuellte_db(db: Path) -> None:
    st = Store(str(db))
    try:
        st.add("fakt fuer die verfuegbarkeit", source="manual", origin="t/a", scope="t")
    finally:
        st.close()


def _nur_lesen(db: Path) -> None:
    os.chmod(db, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def _wieder_schreibbar(db: Path) -> None:
    os.chmod(db, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)


def test_nicht_beschreibbare_db_wird_abgelehnt(tmp_path):
    db = tmp_path / "m.db"
    _gefuellte_db(db)
    _nur_lesen(db)
    try:
        p = _provider(db)
        assert p.is_available() is False
        assert "nicht beschreibbar" in p.unavailable_reason()
    finally:
        _wieder_schreibbar(db)

    # Gegenprobe: mit Schreibrecht ist dieselbe DB verfuegbar.
    assert _provider(db).is_available() is True


def test_leere_datei_wird_nicht_angelegt(tmp_path):
    db = tmp_path / "leer.db"
    db.write_bytes(b"")
    vorher = db.stat().st_size
    p = _provider(db)
    assert p.is_available() is False
    assert "ohne Schema" in p.unavailable_reason()
    assert db.stat().st_size == vorher, "is_available() hat in die Datei geschrieben"
    assert not (tmp_path / "leer.db-wal").exists(), "is_available() hat eine WAL angelegt"


def test_abgeschnittene_db_wird_abgelehnt(tmp_path):
    db = tmp_path / "halb.db"
    db.write_bytes(b"SQLite f")          # Header-Rest, keine Tabelle
    p = _provider(db)
    assert p.is_available() is False
    # Je nach Rest antwortet SQLite "file is not a database" (nicht lesbar) oder die
    # Datei ist lesbar, hat aber keine Tabelle — beides muss als Grund ankommen.
    grund = p.unavailable_reason()
    assert "ohne Schema" in grund or "nicht lesbar" in grund, grund


def test_verfuegbare_db_bleibt_unveraendert(tmp_path):
    db = tmp_path / "gut.db"
    _gefuellte_db(db)
    vorher = (db.stat().st_size, db.stat().st_mtime_ns)
    assert _provider(db).is_available() is True
    nachher = (db.stat().st_size, db.stat().st_mtime_ns)
    assert nachher == vorher, "is_available() hat die Datei veraendert"


def test_read_only_akzeptiert_0444(tmp_path):
    db = tmp_path / "ro.db"
    _gefuellte_db(db)
    _nur_lesen(db)
    try:
        p = _provider(db, readOnly=True)
        assert p.is_available() is True, p.unavailable_reason()
    finally:
        _wieder_schreibbar(db)


def test_fehlender_expliziter_pfad_bleibt_fehler(tmp_path):
    """R22-B1 darf durch die neue Logik nicht verloren gehen."""
    p = _provider(tmp_path / "gibtsnicht.db")
    assert p.is_available() is False
    assert "keine Datei" in p.unavailable_reason()
