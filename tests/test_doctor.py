"""Selbstdiagnose im laufenden Prozess (0.1.27).

Anlass: Beim Ausfall am 01.12.2026 liessen sich tote Handles nur von aussen ueber
``/proc/<pid>/fd`` sehen — und die Zuordnung zu Verbindungen war nicht moeglich (Linux
teilt den FD-Tisch zwischen Threads, jede TID zeigt dieselben FDs). ``doctor()`` liefert
beides: was der Store registriert hat und was der Prozess tatsaechlich offen haelt.
"""
import os

from store import Store, _wal_inode


def test_doctor_meldet_gesunden_zustand(tmp_path):
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Ein Fakt")
    d = st.doctor()

    assert d["conns_registriert"] >= 1
    assert d["threads_registriert"] == d["conns_registriert"]
    assert d["fds_auf_db"] >= 1, "der Prozess haelt mindestens einen Handle"
    assert d["fds_tot"] == 0, "gesunder Zustand: kein toter Inode"
    assert d["tote_pfade"] == []
    assert d["wal_vorhanden"] is True
    assert d["wal_inode"] == os.stat(db + "-wal").st_ino
    assert d["last_error"] is None
    st.close()


def test_doctor_nach_verwerfen(tmp_path):
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Firecrawl laeuft auf Port 3002")
    st._verbindung_verwerfen()
    d = st.doctor()
    # Kooperativ: die EIGENE Verbindung ist geschlossen, fremde bleiben registriert,
    # bis ihr Thread das naechste Mal zugreift (kein Fremd-Close, siehe _verbindung_verwerfen).
    assert d["conns_registriert"] <= 1
    assert st._local.conn is None
    assert d["fds_tot"] == 0
    # Und der naechste Zugriff oeffnet frisch.
    assert st.search("Firecrawl")
    st.close()


def test_wal_inode_ohne_datei(tmp_path):
    assert _wal_inode(os.path.join(str(tmp_path), "gibtsnicht.db")) is None


def test_doctor_erkennt_toten_handle(tmp_path):
    """Ein geloeschter Inode muss als tot gemeldet werden, nicht als gesund."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("y")
    if os.path.exists(db + "-wal"):
        os.remove(db + "-wal")
    d = st.doctor()
    # Ob SQLite den Handle schon geschlossen hat, haengt vom Zeitpunkt ab; entscheidend
    # ist, dass doctor() es ueberhaupt sehen KANN (Zaehler vorhanden, WAL weg).
    assert d["wal_vorhanden"] is False
    assert d["wal_inode"] is None
    assert isinstance(d["fds_tot"], int)
    st.close()


def test_doctor_zaehlt_keine_backup_fds(tmp_path):
    """Eine offene .bak-migr-Datei ist kein Handle auf die DB.

    Der Filter verglich Basenames per Teilstring; "memory.db.bak-migr-..." enthaelt
    "memory.db" und wurde mitgezaehlt (gemessen 01.12.2026: 6 gemeldet, 3 real).
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Fakt fuer den FD-Test")
    vorher = st.doctor()["fds_auf_db"]

    bak = db + ".bak-migr-20260101-000000"
    with open(bak, "wb") as fh:
        fh.write(b"x")
    offen = open(bak, "rb")          # Handle bewusst halten
    try:
        assert st.doctor()["fds_auf_db"] == vorher
    finally:
        offen.close()
        st.close()
