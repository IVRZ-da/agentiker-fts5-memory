"""Selbstheilung bei SQLITE_IOERR (0.1.24).

Anlass: Am 01.12.2026 wurde die WAL-Shared-Memory-Datei unter einem laufenden Prozess
geloescht (Restore). Die offene Verbindung zeigte auf einen toten Inode und lieferte
danach fuer JEDEN Zugriff ``disk I/O error`` — auch fuer reine SELECTs. Die Datei selbst
war gesund. Ein Reconnect haette das sofort behoben.
"""
import os
import sqlite3

import pytest

from store import Store, _heilt_io_fehler, _ist_io_fehler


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


def test_verwerfen_schliesst_alle_verbindungen(tmp_path):
    """Ein toter Handle vergiftet den ganzen Prozess — also alle schliessen, nicht einen.

    Gemessen 01.12.2026: Der Retry lief (Log "Verbindung verworfen"), half aber nicht,
    weil vier weitere Thread-Handles auf die geloeschte -shm zeigten und SQLite die
    Shared-Memory-Datei nicht neu aufbauen konnte.
    """
    import threading

    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("erster")

    fremd: dict = {}

    def andere_thread():
        fremd["conn"] = st._connect()

    t = threading.Thread(target=andere_thread)
    t.start()
    t.join()
    assert fremd["conn"] is not None
    assert len(st._all_conns) >= 1, "beide Verbindungen sind registriert"

    st._verbindung_verwerfen()

    assert st._all_conns == [], "Registry ist leer"
    assert st._conn_owner == {}
    # Die fremde Verbindung ist wirklich zu — nicht nur aus der Liste entfernt.
    with pytest.raises(sqlite3.ProgrammingError):
        fremd["conn"].execute("SELECT 1")
    # Und der Store arbeitet sofort wieder.
    assert st.search("erster")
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
    """Ohne bekannten Inode wird nichts geprueft — der erste Schreibvorgang setzt ihn."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.stats()                      # nur lesend
    assert st._wal_inode_erwartet is None
    st.add("erster")
    assert st._wal_inode_erwartet is not None
    st.close()
