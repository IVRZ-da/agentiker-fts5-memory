"""R21-01: Der Stempel ist ein Marker IN der DB (clean_shutdown), nicht die WAL-Groesse."""
import os

from fts5_memory import store as S
from fts5_memory.store import Store


def _aufraeumen(pfad):
    S._anker_freigeben(str(pfad))


def _flag(pfad):
    import sqlite3
    c = sqlite3.connect(pfad)
    try:
        row = c.execute("SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
        return None if row is None else row[0]
    finally:
        c.close()


def test_r21_01_sauberer_lauf_setzt_marker(tmp_path):
    pfad = str(tmp_path / "m.db")
    try:
        st = Store(pfad)
        st.add("fakt im sauberen lauf", origin="tool")
        st.close()
        assert _flag(pfad) == "1"

        st = Store(pfad)
        assert st._stamp_matches() is True
        assert st._index_geprueft is True, "sauberer Vorlauf -> keine Vollpruefung"
        st.close()
    finally:
        _aufraeumen(pfad)


def test_r21_01_schreibvorgang_entwertet_den_marker(tmp_path):
    """Ein Absturz laesst die 0 stehen — dann muss der naechste Start pruefen."""
    pfad = str(tmp_path / "m.db")
    try:
        Store(pfad).close()                     # saubere Anlage: Marker 1
        assert _flag(pfad) == "1"

        st = Store(pfad)
        st.add("fakt", origin="tool")           # erster Write -> Marker 0
        marke = _flag(pfad)
        assert marke is not None and marke.startswith("0:"), marke  # R22-A5: mit Writer-PID
        # Absturz: keine Stempel-Schreibung beim Schliessen
        st.close(write_stamp=False)

        st = Store(pfad)
        assert st._stamp_matches() is False
        assert st._index_geprueft is True, "Pruefung lief und bestand"
        st.close()
        assert _flag(pfad) == "1"
    finally:
        _aufraeumen(pfad)


def test_r21_01_verify_ohne_schreibvorgang_prueft_nicht(tmp_path, monkeypatch):
    """Ein reiner Leselauf (kein Write) ueberspringt integrity_check beim Folgestart."""
    pfad = str(tmp_path / "m.db")
    try:
        st = Store(pfad)
        st.add("fakt", origin="tool")
        st.close()

        aufrufe = {"n": 0}
        echt = Store.integrity_check

        def zaehlend(self, *a, **k):
            aufrufe["n"] += 1
            return echt(self, *a, **k)

        monkeypatch.setattr(Store, "integrity_check", zaehlend)
        st = Store(pfad)
        st.search("fakt")                       # keine Schreibvorgaenge
        st.close()
        assert aufrufe["n"] == 0, "Vollpruefung lief trotz sauberem Vorlauf"
        assert _flag(pfad) == "1"
    finally:
        _aufraeumen(pfad)


def test_r21_01_read_only_schreibt_nichts(tmp_path):
    pfad = str(tmp_path / "m.db")
    try:
        st = Store(pfad)
        st.add("fakt", origin="tool")
        st.close()
        vorher = os.stat(pfad).st_mtime_ns
        st = Store(pfad, read_only=True)
        st.search("fakt")
        st.close()
        assert os.stat(pfad).st_mtime_ns == vorher, "read-only-Store hat geschrieben"
    finally:
        _aufraeumen(pfad)


def test_r21_01_fremde_groesse_aendert_nichts(tmp_path):
    """Der Marker ist unabhaengig von der WAL-Groesse (der eigentliche R21-01-Fehler)."""
    pfad = str(tmp_path / "m.db")
    try:
        st = Store(pfad)
        st.add("fakt", origin="tool")
        st.close()
        wal = pfad + "-wal"
        if os.path.exists(wal):
            os.utime(wal, (0, 0))               # mtime der WAL verbiegen
        st = Store(pfad)
        assert st._stamp_matches() is True, "WAL-Details duerfen den Marker nicht kippen"
        st.close()
    finally:
        _aufraeumen(pfad)
