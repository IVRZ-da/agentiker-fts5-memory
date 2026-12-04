"""Fixwelle Runde 20, Welle 3 — R20-09/10/12/13/14."""
import json
import os
import sqlite3
import sys

import pytest
from fts5_memory import store as S
from fts5_memory.store import Store, _beende_schreib_tx, _brich_schreib_tx_ab, _in_schreib_tx, _pfad_anzeigbar


def _anker_abraeumen(pfad):
    conn = S._ANKER.pop(str(pfad), None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass


# ---------------------------------------------------------------- R20-09
def test_r20_09_pfad_anzeigbar_macht_surrogat_transportfaehig():
    roh = "/tmp/memory-\udcff.db"
    with pytest.raises(UnicodeEncodeError):
        roh.encode("utf-8")
    sauber = _pfad_anzeigbar(roh)
    assert sauber.encode("utf-8")                    # transportfaehig
    assert json.dumps({"p": sauber}, ensure_ascii=False).encode("utf-8")


def test_r20_09_doctor_und_stats_mit_surrogat_pfad(tmp_path):
    pfad = str(tmp_path) + "/mem-\udcff.db"
    st = Store(pfad)
    try:
        for antwort in (st.doctor(), st.stats()):
            json.dumps(antwort, ensure_ascii=False).encode("utf-8")
    finally:
        st.close()
        _anker_abraeumen(pfad)


# ---------------------------------------------------------------- R20-14
def test_r20_14_busy_timeout_vorher_wird_beim_wechsel_verworfen(tmp_path):
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    try:
        conn1 = st._connect()
        conn1.execute("PRAGMA busy_timeout=5000")
        S._setze_busy_timeout(st, 1000)              # merkt 5000 als "vorher"
        assert st._local.busy_timeout_vorher == 5000
        st._verbindung_verwerfen()
        assert st._local.busy_timeout_vorher is None  # gehoert zur alten Verbindung

        conn2 = st._connect()
        conn2.execute("PRAGMA busy_timeout=30000")   # extern gesetzt
        S._setze_busy_timeout(st, 1000)
        S._setze_busy_timeout(st, None)
        assert conn2.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    finally:
        st.close()
        _anker_abraeumen(pfad)


# ---------------------------------------------------------------- R20-12
def test_r20_12_backup_liest_readonly_und_kopiert_den_bestand(tmp_path):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                    "tools"))
    import relink_superseded as R

    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    st.add(content="relink-backup-probe", origin="probe/relink")
    st.close()

    inode_vorher = os.stat(pfad).st_ino
    ziel = R.backup(str(pfad))
    assert os.path.exists(ziel)
    mit = sqlite3.connect("file:" + ziel + "?mode=ro", uri=True)
    try:
        assert mit.execute("SELECT COUNT(*) FROM entries").fetchone()[0] >= 1
    finally:
        mit.close()
    assert os.stat(pfad).st_ino == inode_vorher
    _anker_abraeumen(pfad)


# ---------------------------------------------------------------- R20-10
class _BoomConn:
    """Minimal-Connection: commit wirft, rollback zaehlt."""

    def __init__(self, rollback_fehler=False):
        self.in_transaction = True
        self.rollbacks = 0
        self._rollback_fehler = rollback_fehler

    def commit(self):
        raise sqlite3.OperationalError("database or disk is full")

    def rollback(self):
        self.rollbacks += 1
        if self._rollback_fehler:
            raise sqlite3.Error("cannot rollback")

    def execute(self, *a, **k):
        raise AssertionError(f"unerwartetes execute: {a}")


def test_r20_10_beende_schreib_tx_rollt_nach_commit_fehler_zurueck():
    conn = _BoomConn()
    with pytest.raises(sqlite3.OperationalError):
        _beende_schreib_tx(conn, True, "probe")
    assert conn.rollbacks == 1


def test_r20_10_beende_schreib_tx_maskiert_commit_fehler_nicht():
    conn = _BoomConn(rollback_fehler=True)
    with pytest.raises(sqlite3.OperationalError, match="disk is full"):
        _beende_schreib_tx(conn, True, "probe")
    assert conn.rollbacks == 1


def test_r20_10_brich_schreib_tx_ab_schluckt_rollback_fehler():
    class _NoSavepoint:
        """SQLite hat die TX schon selbst verworfen — ROLLBACK TO wirft."""

        def execute(self, *a, **k):
            raise sqlite3.OperationalError("no such savepoint: probe")

    _brich_schreib_tx_ab(_NoSavepoint(), False, "probe")   # darf nicht werfen


def test_r20_10_in_schreib_tx_eigene_tx_exception_bleibt_schreibfaehig(tmp_path):
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    try:
        conn = st._connect()

        def kaputt():
            conn.execute("INSERT INTO entries(content, source, origin, position, hash, "
                         "created_at) VALUES('x','manual','probe/tx',0,'h',"
                         "'2026-12-04T11:00:00')")
            raise ValueError("absichtlich")

        with pytest.raises(ValueError):
            _in_schreib_tx(st, conn, "fts5_probe", kaputt)
        assert conn.in_transaction is False
        assert st.add(content="nach-dem-fehler", origin="probe/tx") is not None
    finally:
        st.close()
        _anker_abraeumen(pfad)


def test_r20_10_in_schreib_tx_fremde_tx_bleibt_intakt(tmp_path):
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    try:
        conn = st._connect()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO entries(content, source, origin, position, hash, "
                     "created_at) VALUES('aufrufer','manual','probe/fremd',0,'hf',"
                     "'2026-12-04T11:00:00')")

        def kaputt():
            raise ValueError("absichtlich")

        with pytest.raises(ValueError):
            _in_schreib_tx(st, conn, "fts5_probe2", kaputt)
        # Die Arbeit des Aufrufers lebt weiter und ist noch zurueckrollbar.
        assert conn.in_transaction is True
        assert conn.execute("SELECT COUNT(*) FROM entries WHERE origin='probe/fremd'").fetchone()[0] == 1
        conn.rollback()
    finally:
        st.close()
        _anker_abraeumen(pfad)
