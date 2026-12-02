"""Selbstheilung bei SQLITE_IOERR (0.1.24).

Anlass: Am 01.12.2026 wurde die WAL-Shared-Memory-Datei unter einem laufenden Prozess
geloescht (Restore). Die offene Verbindung zeigte auf einen toten Inode und lieferte
danach fuer JEDEN Zugriff ``disk I/O error`` — auch fuer reine SELECTs. Die Datei selbst
war gesund. Ein Reconnect haette das sofort behoben.
"""
import os
import sqlite3

import pytest

from store import Store, _heilt_io_fehler, _ist_io_fehler, _wal_inode


class Dummy:
    def __init__(self):
        self.verworfen = 0

    def _verbindung_verwerfen(self):
        self.verworfen += 1


def test_ist_io_fehler_erkennt_nur_io():
    assert _ist_io_fehler(sqlite3.OperationalError("disk I/O error"))
    assert _ist_io_fehler(sqlite3.OperationalError("DISK I/O ERROR (522)"))
    assert not _ist_io_fehler(sqlite3.OperationalError("no such table: entries"))
    assert not _ist_io_fehler(sqlite3.DatabaseError("database disk image is malformed"))
    assert not _ist_io_fehler(ValueError("disk I/O error"))   # falscher Typ


def test_retry_heilt_beim_zweiten_versuch():
    stand = {"aufrufe": 0}

    class Ziel(Dummy):
        @_heilt_io_fehler
        def lies(self):
            stand["aufrufe"] += 1
            if stand["aufrufe"] == 1:
                raise sqlite3.OperationalError("disk I/O error")
            return "inhalt"

    z = Ziel()
    assert z.lies() == "inhalt"
    assert z.verworfen == 1, "genau eine Verbindung verworfen"
    assert stand["aufrufe"] == 2


def test_retry_wiederholt_nur_einmal():
    """Kein Loop: der zweite IO-Fehler propagiert."""
    class Ziel(Dummy):
        @_heilt_io_fehler
        def lies(self):
            raise sqlite3.OperationalError("disk I/O error")

    z = Ziel()
    with pytest.raises(sqlite3.OperationalError):
        z.lies()
    assert z.verworfen == 1


def test_korruption_wird_nicht_geheilt():
    """malformed ist kein Verbindungsproblem — ein Retry wuerde es verschleiern."""
    class Ziel(Dummy):
        @_heilt_io_fehler
        def lies(self):
            raise sqlite3.DatabaseError("database disk image is malformed")

    z = Ziel()
    with pytest.raises(sqlite3.DatabaseError):
        z.lies()
    assert z.verworfen == 0


def test_heilung_nach_geloeschter_shm(tmp_path):
    """Der echte Fall: -shm unter laufendem Store entfernen, dann weiterarbeiten."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Firecrawl laeuft auf Port 3002")
    assert st.search("Firecrawl")

    shm = db + "-shm"
    if os.path.exists(shm):
        os.remove(shm)
    # Ohne den Retry wuerde hier (je nach Plattform) ein OperationalError fliegen.
    treffer = st.search("Firecrawl")
    assert treffer, "Suche muss nach dem Reconnect wieder liefern"
    assert st.stats()["valid"] >= 1
    st.close()


def test_schreibpfad_heilt_ebenfalls(tmp_path):
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("erster Eintrag")
    if os.path.exists(db + "-shm"):
        os.remove(db + "-shm")
    neue_id = st.add("zweiter Eintrag mit Port 8081")
    assert neue_id is not None
    assert st.search("8081")
    st.close()


def test_verwerfen_ist_kooperativ(tmp_path):
    """Verwerfen erhoeht die Generation und schliesst nur die EIGENE Verbindung.

    Historie: 0.1.26 schloss alle Verbindungen aller Threads. Griff der Verwerfer eine
    Verbindung ab, mit der ein anderer Thread mitten in execute() stand, beendete CPython
    den Prozess mit SIGSEGV (gemessen 01.12.2026: 3/3 und 5/5 Laeufe exit 139).
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Firecrawl laeuft auf Port 3002")

    eigene = st._connect()
    gen_vorher = st._generation

    st._verbindung_verwerfen()

    assert st._generation == gen_vorher + 1, "Generation hochgezaehlt"
    assert st._local.conn is None, "eigene Verbindung geschlossen"
    with pytest.raises(sqlite3.ProgrammingError):
        eigene.execute("SELECT 1")
    # Naechster Zugriff oeffnet frisch und findet wieder etwas.
    assert st.search("Firecrawl")
    st.close()


def test_wal_besitz_wird_vor_dem_fehler_erkannt(tmp_path):
    """Der Inode-Vergleich heilt, BEVOR SQLite 'disk I/O error' wirft.

    Szenario vom 01.12.2026: Die WAL des Prozesses verschwindet, die Hauptdatei bleibt.
    Lesen laeuft weiter, Schreiben scheitert. Der Store merkt sich den Inode und baut die
    Verbindungen neu auf, sobald er abweicht.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("erster Fakt mit Port 3002")
    erwartet = st._wal_inode_erwartet
    assert erwartet is not None, "nach dem ersten Schreiben ist der Inode bekannt"

    os.remove(db + "-wal")          # Besitz verloren, Hauptdatei unberuehrt
    assert st._wal_inode_erwartet == erwartet, "der Store merkt es noch nicht"

    neue_id = st.add("zweiter Fakt nach dem Verlust")
    assert neue_id is not None, "der Schreibvorgang gelingt statt zu werfen"
    # Der Inode kann vom Dateisystem WIEDERVERWENDET werden (gleiche Nummer fuer die neu
    # angelegte WAL) — der Vergleich ist deshalb eine Heuristik, keine Garantie. Faellt
    # sie durch, greift der IO-Retry aus 0.1.24 als zweite Linie.
    assert st._wal_inode_erwartet is not None, "nach dem Schreiben ist ein Inode gemerkt"
    assert st.search("Verlust")
    st.close()


def test_wal_besitz_ohne_vorherigen_schreibvorgang(tmp_path):
    """Auch ohne add() ist der Inode bekannt (R14-01).

    Frueher stieg _wal_besitz_pruefen bei ``erwartet is None`` aus und nur add() setzte
    den Stempel — ein frisch geoeffneter Store war damit fuer seine ganze Lebensdauer
    ungeschuetzt, und nach einem WAL-Verlust machten set_meta/log_query/forget die DB
    fuer fremde Prozesse unlesbar.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.stats()                      # nur lesend — darf den Stempel trotzdem setzen
    assert st._wal_inode_erwartet is not None, "ohne add() kein Stempel"
    assert st._wal_inode_erwartet == _wal_inode(db)
    st.add("erster")
    assert st._wal_inode_erwartet == _wal_inode(db)
    st.close()


def test_alle_schreib_und_lesepfade_heilen(tmp_path):
    """Jede Methode muss einen disk-I/O-Zustand ueberstehen, nicht nur add und search.

    Gemessen 01.12.2026 (Bug-Hunt Runde 10): neun Pfade warfen rohes OperationalError,
    darunter add_many, replace_origins, forget* und neighbors — der importer brach damit
    beim Reindex ab.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Grundfakt mit Port 3002")

    # Besitz an der WAL verlieren: genau der Zustand, der add/search scheitern liess.
    for endung in ("-wal", "-shm"):
        p = db + endung
        if os.path.exists(p):
            os.remove(p)

    assert st.add_many([{"content": "Batch eins"}, {"content": "Batch zwei"}]) == 2
    assert st.get(1) is not None
    st.neighbors(1)
    st.log_query("probe", 1)
    st.set_meta("probe", "wert")
    st.forget_content("Batch eins")
    # NICHT forget_origin(""): das raeumt jeden Eintrag ohne Origin ab, also auch den
    # Grundfakt — der Test haette sich selbst die Probe geloescht (gemessen).
    assert st.search("Batch zwei"), "verbliebener Fakt ist auffindbar"
    assert st.search("Grundfakt"), "Grundfakt hat den Zustandswechsel ueberlebt"
    st.close()


def test_io_retry_ist_auf_allen_pfaden_gesetzt():
    """Struktur-Gate: kein Datenpfad ohne Heilung (Liste aus Runde 10)."""
    pflicht = ["add", "add_many", "replace_origins", "search", "list_recent", "stats",
               "neighbors", "forget", "forget_origin", "forget_content", "log_query",
               "get", "set_meta"]
    ohne = [name for name in pflicht
            if getattr(getattr(Store, name), "__wrapped__", None) is None]
    assert ohne == [], f"ohne _heilt_io_fehler: {ohne}"
