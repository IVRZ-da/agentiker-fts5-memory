"""Fixwelle Runde 21, Welle 4 — URI-codierte Pfade (mode=ro) und importer-Verzeichnisse."""
import sys

from fts5_memory import store as S
from fts5_memory.store import Store

import importer


def _aufraeumen(pfad):
    S._anker_freigeben(str(pfad))


# ---------------------------------------------------------------- R21-16
def test_r21_16_readonly_store_mit_hash_im_pfad(tmp_path):
    """Ein '#' im Pfad darf mode=ro nicht aushebeln (R21-16).

    Ohne pathname2url begann '#' ein URI-Fragment: der Pfad wurde abgeschnitten,
    ``?mode=ro`` fiel weg, SQLite legte eine Phantom-Datei an und die Suche meldete
    "no such table: entries_fts".
    """
    ordner = tmp_path / "dir#hash"
    ordner.mkdir()
    pfad = str(ordner / "memory.db")
    try:
        st = Store(pfad)
        st.add("fakt mit raute", origin="tool")
        st.close()

        st = Store(pfad, read_only=True)
        try:
            assert st.search("raute"), "read-only-Store fand nichts (Phantom-Datei?)"
        finally:
            st.close()
        assert not (tmp_path / "dir").exists(), "Phantom-Datei angelegt"
    finally:
        _aufraeumen(pfad)


def test_r21_16_readonly_store_mit_fragezeichen_im_pfad(tmp_path):
    """Auch '?' im Pfad bleibt Teil des Dateinamens (R21-16)."""
    ordner = tmp_path / "dir?frage"
    ordner.mkdir()
    pfad = str(ordner / "memory.db")
    try:
        st = Store(pfad)
        st.add("fakt mit fragezeichen", origin="tool")
        st.close()
        st = Store(pfad, read_only=True)
        try:
            assert st.search("fragezeichen")
        finally:
            st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-17
def test_r21_17_importer_legt_neues_zielverzeichnis_an(tmp_path, monkeypatch):
    """Ein --db in ein noch fehlendes Verzeichnis scheitert nicht an der Lock-Datei (R21-17)."""
    ziel = tmp_path / "neu" / "sub" / "memory.db"

    def fake_import(store, verbose=False):
        return {"added": 0, "removed": 0, "superseded": 0, "reactivated": 0,
                "stale": 0, "candidates": 0, "origins": 0,
                "stats": {**store.stats(), "last_indexed": ""}}

    monkeypatch.setattr(importer, "import_all", fake_import)
    monkeypatch.setattr(sys, "argv", ["importer.py", "--db", str(ziel)])
    rc = importer.main()
    _aufraeumen(ziel)
    assert rc == 0, "main() brach ab — Lock-Verzeichnis fehlte"
    assert ziel.parent.is_dir(), "Zielverzeichnis wurde nicht angelegt"
