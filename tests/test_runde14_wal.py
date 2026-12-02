"""Runde 14, R14-01: Der WAL-Besitz-Stempel darf nicht an der Reihenfolge der Aufrufe haengen.

Vor dem Fix: `_wal_inode_erwartet` blieb nach einem frisch geoeffneten Store None und wurde
ausschliesslich von add() gesetzt. Ein Store, dessen erster Schreibvorgang add_many/set_meta/
log_query/forget/forget_content war, hatte damit gar keinen Schutz: nach einem WAL-Verlust
schrieben diese Pfade in den geloeschten Inode, meldeten "ok", und eine fremde Verbindung
bekam "disk I/O error".
"""
import os
import sqlite3

import pytest

from store import Store, _wal_inode


def _fremdzugriff(db):
    """Wie ein zweiter Prozess: eigene Verbindung, nur lesen."""
    x = sqlite3.connect(db, timeout=2)
    try:
        return x.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    finally:
        x.close()


def _verlust(db, st):
    """WAL-Besitzverlust simulieren, wie ihn Restore/fremder Checkpoint erzeugt."""
    conn = st._connect()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.commit()
    for suffix in ("-wal", "-shm"):
        try:
            os.unlink(db + suffix)
        except FileNotFoundError:
            pass


SCHREIBPFADE = {
    "add": lambda s: s.add("fakt add", origin="tool"),
    "add_many": lambda s: s.add_many([{"content": "fakt add_many", "origin": "datei/a.md"}]),
    "set_meta": lambda s: s.set_meta("k", "v"),
    "log_query": lambda s: s.log_query("probe", 1, 0.5),
    "forget_content": lambda s: s.forget_content("fakt add", origin="tool"),
    "forget": lambda s: s.forget(1),
    "replace_origins": lambda s: s.replace_origins(
        {"datei/a.md": [{"content": "fakt replace", "origin": "datei/a.md"}]}),
}


def test_r14_01_erster_connect_adoptiert_die_vorhandene_wal(tmp_path):
    """Nach dem Oeffnen ist der Stempel gesetzt, auch ohne add()."""
    st = Store(os.path.join(str(tmp_path), "m.db"))
    st._connect()
    # Der _connect() muss die inzwischen (durch die Schema-Init) entstandene WAL adoptieren.
    assert st._wal_inode_erwartet == _wal_inode(st.db_path)
    st.stats()                      # lesender Pfad, setzt den Stempel ebenfalls
    assert st._wal_inode_erwartet is not None
    assert st._wal_inode_erwartet == _wal_inode(st.db_path)
    st.close()


@pytest.mark.parametrize("name", sorted(SCHREIBPFADE))
def test_r14_01_jeder_schreibpfad_hinterlaesst_einen_stempel(tmp_path, name):
    """Alle neun Pfade, nicht nur add(): nach dem Aufruf ist der Inode bekannt."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    SCHREIBPFADE[name](st)
    assert st._wal_inode_erwartet is not None, f"{name} hat den Stempel nicht gesetzt"
    assert st._wal_inode_erwartet == _wal_inode(db), f"{name}: Stempel != echter Inode"
    st.close()


@pytest.mark.parametrize("name", ["set_meta", "log_query", "forget_content", "forget"])
def test_r14_01_wal_verlust_ohne_add_macht_die_db_nicht_unlesbar(tmp_path, name):
    """Der Kern: erster Schreibvorgang ist NICHT add(), danach WAL-Verlust, dann schreiben."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add_many([{"content": "M1", "origin": "tool", "source": "manual"},
                 {"content": "M2", "origin": "tool", "source": "manual"}])
    _verlust(db, st)

    SCHREIBPFADE[name](st)          # darf nicht in den geloeschten Inode schreiben
    assert os.path.exists(db + "-wal"), "keine neue WAL angelegt — Verbindung nicht erneuert"
    assert _fremdzugriff(db) >= 0, "fremde Verbindung muss lesen koennen"
    st.close()
    assert _fremdzugriff(db) >= 0


def test_r14_01_stempel_wird_nach_dem_schreiben_aktualisiert(tmp_path):
    """Nach einem Lauf zeigt der Stempel auf die AKTUELLE WAL.

    Der Inode kann vom Dateisystem wiederverwendet werden (gemessen 02.12.2026: nach dem
    Verlust dieselbe Nummer), deshalb ist "neue Nummer" hier keine gueltige Forderung —
    der Vergleich in _wal_besitz_pruefen ist eine Heuristik, der IO-Retry die zweite Linie.
    Geprueft wird: Stempel == echter Inode der jetzt vorhandenen WAL, und die DB bleibt
    fuer eine fremde Verbindung lesbar.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add_many([{"content": "erster", "origin": "datei/a.md"}])
    assert st._wal_inode_erwartet is not None
    _verlust(db, st)
    st.set_meta("nach", "verlust")
    assert st._wal_inode_erwartet is not None
    assert st._wal_inode_erwartet == _wal_inode(db), "Stempel passt nicht zur aktuellen WAL"
    assert os.path.exists(db + "-wal"), "keine neue WAL angelegt"
    st.close()
    assert _fremdzugriff(db) >= 0
