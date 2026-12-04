"""Fixwelle Runde 20 — Regressionstests je Befund (R20-01, -04, -05, -06, -15)."""
import sqlite3

import pytest
from fts5_memory.store import Store, _heilt_io_fehler


class Boom(sqlite3.Connection):
    """Verbindung, deren naechster commit() wie eine volle Platte scheitert (R20-01)."""

    fehlversuche = 0

    def commit(self):  # noqa: D102
        if Boom.fehlversuche > 0:
            Boom.fehlversuche -= 1
            raise sqlite3.OperationalError("database or disk is full")
        return super().commit()


def _store_mit_boom(tmp_path):
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    conn = Boom(str(pfad), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    st._local.conn = conn
    st._local.generation = st._generation
    return st, conn, pfad


# ---------------------------------------------------------------- R20-01
def test_r20_01_optimize_commit_fehler_rollt_zurueck(tmp_path):
    """Ein gescheiterter COMMIT darf keine offene Transaktion hinterlassen."""
    st, conn, pfad = _store_mit_boom(tmp_path)
    Boom.fehlversuche = 1
    erg = st.optimize()
    assert erg["optimized"] is False
    assert conn.in_transaction is False, "Transaktion blieb offen — naechster Write waere verloren"

    # Der naechste Write muss sichtbar ankommen (vorher: added=1, aber nichts committet).
    st.replace_origins({"skills/a.md": [{"content": "R20-01-CHUNK", "position": 1}]})
    c = sqlite3.connect(str(pfad))
    n = c.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/a.md'").fetchone()[0]
    c.close()
    st.close()
    assert n == 1


def test_r20_01_log_query_commit_fehler_laesst_keine_tx_offen(tmp_path):
    """log_query darf werfen-frei bleiben und trotzdem aufraeumen."""
    st, conn, pfad = _store_mit_boom(tmp_path)
    Boom.fehlversuche = 1
    st.log_query("probe frage", 1)  # darf nicht werfen
    assert conn.in_transaction is False
    st.close()


def test_r20_15_add_commit_fehler_rollt_zurueck(tmp_path):
    """R20-15: derselbe Defekt in add() — der Fix sitzt zentral in _beende_schreib_tx."""
    st, conn, pfad = _store_mit_boom(tmp_path)
    Boom.fehlversuche = 1
    with pytest.raises(sqlite3.OperationalError):
        st.add(content="R20-15-CHUNK", origin="probe/add")
    assert conn.in_transaction is False, "add() liess die Transaktion offen"

    Boom.fehlversuche = 0
    st.add(content="R20-15-CHUNK", origin="probe/add")
    c = sqlite3.connect(str(pfad))
    n = c.execute("SELECT COUNT(*) FROM entries WHERE origin='probe/add'").fetchone()[0]
    c.close()
    st.close()
    assert n == 1


# ---------------------------------------------------------------- R20-05
def test_r20_05_integrity_check_meldet_db_struktur(tmp_path):
    """integrity_check muss neben dem FTS-Index auch die Seitenstruktur ausweisen."""
    st = Store(str(tmp_path / "memory.db"))
    st.add(content="R20-05-CHUNK", origin="probe/gate")
    r = st.integrity_check()
    st.close()
    assert r["ok"] is True
    assert r["db_ok"] is True
    assert r["db_detail"] == "ok"


# ---------------------------------------------------------------- R20-04
class _DummyStore:
    """Minimal-Store fuer den Dekorator: echte Verbindung, offene TX, fremde_tx=True."""

    db_path = None

    def __init__(self, conn):
        import threading
        self._local = threading.local()
        self._local.conn = conn
        self._local.fremde_tx = True
        self.calls = 0

    def _verbindung_verwerfen(self):
        c = getattr(self._local, "conn", None)
        self._local.conn = None
        self._local.generation = None
        self._local.fremde_tx = True
        if c is not None:
            try:
                c.close()
            except sqlite3.Error:
                pass


def test_r20_04_io_fehler_bei_fremder_tx_wirft_statt_ok(tmp_path):
    """Ein IO-Fehler mit offener Aufrufer-TX darf nicht als 'ok' zurueckkommen."""
    d = _DummyStore(sqlite3.connect(str(tmp_path / "x.db")))
    d._local.conn.execute("BEGIN")

    @_heilt_io_fehler
    def methode(self):
        self.calls += 1
        raise sqlite3.OperationalError("disk I/O error")

    with pytest.raises(sqlite3.OperationalError):
        methode(d)
    assert d.calls == 1, "kein Retry auf einer verlorenen fremden Transaktion"


# ---------------------------------------------------------------- R20-06
def test_r20_06_forget_content_committet_keine_fremde_arbeit(tmp_path):
    """forget_content darf die offene Transaktion des Aufrufers nicht mitcommitten."""
    pfad = tmp_path / "memory.db"
    st = Store(str(pfad))
    st.add(content="R20-06-ALT", origin="probe/forget")

    conn = st._connect()
    conn.execute("BEGIN")
    conn.execute(
        "INSERT INTO entries(created_at,source,origin,scope,skill,content,hash) "
        "VALUES('2026-12-04','manual','__marker__','','','MARKER','m1')")
    assert st.forget_content("R20-06-ALT", origin="probe/forget") == 1
    conn.rollback()

    c = sqlite3.connect(str(pfad))
    marker = c.execute("SELECT COUNT(*) FROM entries WHERE origin='__marker__'").fetchone()[0]
    alt = c.execute("SELECT COUNT(*) FROM entries WHERE origin='probe/forget'").fetchone()[0]
    c.close()
    st.close()
    assert marker == 0, "fremde Arbeit wurde mitcommittet"
    assert alt == 1, "der Rollback des Aufrufers muss die Loeschung zuruecknehmen"
