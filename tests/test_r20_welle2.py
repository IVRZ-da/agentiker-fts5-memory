"""Fixwelle Runde 20, Welle 2 — WAL-Anker, Phantom-dbPath, Struktur-Alarm."""
import logging
import os
import sqlite3

from fts5_memory import store as S
from fts5_memory.store import Store, _struktur_alarm


def _anker_abraeumen(pfad):
    conn = S._ANKER.pop(str(pfad), None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# ---------------------------------------------------------------- R20-03
def test_r20_03_anker_haelt_die_wal_nach_dem_letzten_close(tmp_path):
    """Der letzte Verbindungs-Close darf die WAL nicht loeschen (R20-03)."""
    pfad = tmp_path / "memory.db"
    try:
        st1 = Store(str(pfad))          # legt die Datei an -> noch kein Anker
        st1.add(content="anker-probe", origin="probe/anker")
        st1.close()

        st2 = Store(str(pfad))          # Datei existiert -> Anker
        assert str(pfad) in S._ANKER
        st2.add(content="anker-probe-zwei", origin="probe/anker")
        st2.close()

        assert os.path.exists(str(pfad) + "-wal"), "WAL wurde trotz Anker geloescht"
        assert os.path.exists(str(pfad) + "-shm")
    finally:
        _anker_abraeumen(pfad)


def test_r20_03_ohne_anker_kein_eintrag(tmp_path):
    """Frisch angelegte DBs bekommen keinen Anker (keine Handle-Leichen)."""
    pfad = tmp_path / "neu.db"
    st = Store(str(pfad))
    try:
        assert str(pfad) not in S._ANKER
    finally:
        st.close()


# ---------------------------------------------------------------- R20-07
def test_r20_07_neue_db_wird_gemeldet(tmp_path, caplog):
    """Ein dbPath ohne Bestand wird gemeldet statt still als leerer Store benutzt."""
    pfad = tmp_path / "fehlt" / "memory.db"
    with caplog.at_level(logging.WARNING, logger="fts5_memory.store"):
        st = Store(str(pfad))
        try:
            assert st.db_neu_angelegt is True
            assert st.stats()["db_neu_angelegt"] is True
        finally:
            st.close()
    assert any("neue Datenbank angelegt" in r.message for r in caplog.records)


def test_r20_07_bestehende_db_ist_nicht_neu(tmp_path):
    pfad = tmp_path / "memory.db"
    st1 = Store(str(pfad))
    st1.add(content="bestand", origin="probe/neu")
    st1.close()
    try:
        st2 = Store(str(pfad))
        assert st2.db_neu_angelegt is False
        assert st2.stats()["db_neu_angelegt"] is False
        st2.close()
    finally:
        _anker_abraeumen(pfad)


# ---------------------------------------------------------------- R20-08
def test_r20_08_struktur_alarm_bleibt_bei_intakter_db_ruhig(tmp_path):
    st = Store(str(tmp_path / "memory.db"))
    st.add(content="gesund", origin="probe/alarm")
    _struktur_alarm(st, "test")
    st.close()
    assert st.last_error is None


def test_r20_08_struktur_alarm_meldet_seitenschaden(tmp_path, caplog):
    """Eine seitenweise zerstoerte Datei muss nach dem IO-Retry laut werden."""
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    st.add(content="x" * 200, origin="probe/alarm")
    st.close()

    roh = bytearray(pfad.read_bytes())
    for i in range(4096, min(len(roh), 8192)):
        roh[i] = 0xFF
    pfad.write_bytes(bytes(roh))

    leser = Store(str(pfad), read_only=True)
    with caplog.at_level(logging.ERROR, logger="fts5_memory.store"):
        _struktur_alarm(leser, "disk I/O error")
    leser.close()
    meldungen = [r.message for r in caplog.records]
    assert meldungen, "kein Alarm bei zerstoerter Seite"
    assert any("DB-Struktur" in m or "Strukturpruefung" in m for m in meldungen)
