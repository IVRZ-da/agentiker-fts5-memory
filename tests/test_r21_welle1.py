"""Fixwelle Runde 21, Welle 1 — WAL-Anker (Stempel, Erneuerung, Timeout, Lock)."""
import os
import sqlite3
import threading

from fts5_memory import store as S
from fts5_memory.store import Store


def _aufraeumen(pfad):
    S._anker_freigeben(str(pfad))


# ---------------------------------------------------------------- R21-01
def test_r21_01_anker_laesst_die_wal_stehen(tmp_path):
    """Der Anker haelt die WAL — genau deshalb ist der Startstempel mit WAL-Groesse (R21-01).

    Ein TRUNCATE-Checkpoint in close() hat das am 04.12. live geheilt, aber einen
    laufenden Leser im Gateway zerstoert ("disk I/O error" bei jedem neuen Connect).
    Der Fix wurde in 0.1.55 verworfen; dieser Test haelt den Zustand fest, den er
    erzeugen muesste, damit niemand ihn versehentlich wieder einbaut.
    """
    pfad = str(tmp_path / "memory.db")
    try:
        Store(pfad).close()                   # Datei anlegen (frische DB: kein Anker)
        st = Store(pfad)                      # Datei existiert -> Anker
        st.add(content="stempel-probe", origin="probe/stempel")
        st.close()
        assert os.path.exists(pfad + "-wal"), "ohne Anker gibt es keine WAL zu pruefen"
        assert os.path.getsize(pfad + "-wal") > 0, "WAL wurde geleert (TRUNCATE?)"
    finally:
        _aufraeumen(pfad)


def test_r21_01_stempel_im_gleichen_prozess_passt(tmp_path):
    """Sauberer Lauf -> Marker 1 und passende Diagnose-Datei (R21-01, 0.1.56)."""
    pfad = str(tmp_path / "memory.db")
    try:
        Store(pfad).close()                   # Datei anlegen
        st = Store(pfad)                      # Anker
        st.add(content="zweiter lauf", origin="probe/stempel")
        st.close()
        stempel = open(pfad + ".fts-check", encoding="utf-8").read().strip()
        assert stempel.startswith("v2:"), f"Stempelformat: {stempel!r}"
        assert "|" not in stempel, "Stempel traegt wieder eine WAL-Groesse"
        st = Store(pfad)
        assert st._stamp_matches() is True
        st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-02
def test_r21_02_anker_wird_nach_wal_verlust_erneuert(tmp_path):
    """Externer Verlust von -wal/-shm darf den Prozess nicht dauerhaft lahmlegen (R21-02)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.add(content="vorher", origin="probe/anker")
        st.close()

        st = Store(pfad)                      # Anker entsteht
        assert pfad in S._ANKER
        for suffix in ("-wal", "-shm"):
            os.remove(pfad + suffix)

        st.add(content="nachher", origin="probe/anker")   # vor dem Fix: disk I/O error
        assert pfad in S._ANKER, "Anker wurde nicht neu gesetzt"

        fremd = sqlite3.connect(pfad)         # vor dem Fix: disk I/O error
        try:
            assert fremd.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            zeilen = [z[0] for z in fremd.execute("SELECT content FROM entries")]
        finally:
            fremd.close()
        assert "nachher" in zeilen
        st.close()
    finally:
        _aufraeumen(pfad)


def test_r21_02_kein_anker_auf_fehlende_datei(tmp_path):
    """Ohne Datei kein Anker — sonst legt sqlite3.connect eine leere DB an (R21-02)."""
    pfad = str(tmp_path / "gibtsnicht.db")
    S._anker_halten(pfad)
    assert pfad not in S._ANKER
    assert not os.path.exists(pfad)


# ---------------------------------------------------------------- R21-03
def test_r21_03_close_verwirft_gemerkten_busy_timeout(tmp_path):
    """close() setzt busy_timeout_vorher zurueck (R21-03, Luecke neben R20-14)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        conn = st._connect()
        conn.execute("PRAGMA busy_timeout=30000")
        S._setze_busy_timeout(st, 2000)
        assert getattr(st._local, "busy_timeout_vorher", None) == 30000
        st.close()
        assert getattr(st._local, "busy_timeout_vorher", None) is None

        conn2 = st._connect()
        S._setze_busy_timeout(st, None)
        assert conn2.execute("PRAGMA busy_timeout").fetchone()[0] == S.BUSY_TIMEOUT_MS
        st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-05
def test_r21_05_paralleles_anlegen_erzeugt_einen_anker(tmp_path, monkeypatch):
    """N Threads, die gleichzeitig einen Store anlegen, oeffnen genau EINEN Anker (R21-05).

    Vor dem Fix sah jeder Thread ein leeres ``_ANKER`` und oeffnete eine eigene
    Anker-Verbindung; nur die letzte blieb erreichbar, die anderen hielten je 3 FDs bis
    zum Prozessende (gemessen: 8 Threads -> 8 Anker statt 1). Gezaehlt wird an den
    ``sqlite3.connect``-Aufrufen: pro Store einer, plus genau einer fuer den Anker.
    """
    pfad = str(tmp_path / "memory.db")
    try:
        Store(pfad).close()                   # Datei anlegen, Anker noch nicht noetig
        _aufraeumen(pfad)
        n = 8
        zaehler = {"n": 0}
        echt = S.sqlite3.connect

        def zaehlend(*args, **kwargs):
            zaehler["n"] += 1
            return echt(*args, **kwargs)

        monkeypatch.setattr(S.sqlite3, "connect", zaehlend)
        schranke = threading.Barrier(n)
        stores = []
        fehler = []

        def arbeit():
            try:
                schranke.wait()
                stores.append(Store(pfad))
            except Exception as exc:  # noqa: BLE001
                fehler.append(exc)

        threads = [threading.Thread(target=arbeit) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert not fehler
        assert pfad in S._ANKER
        assert zaehler["n"] == n + 1, (
            f"{zaehler['n']} Verbindungen fuer {n} Stores — Anker-Race (erwartet {n + 1})")
        for st in stores:
            st.close()
    finally:
        _aufraeumen(pfad)
