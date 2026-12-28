"""Runde 17: Abloese-Verweise (superseded_by) praezise setzen.

R16-16: Das Link-UPDATE fasste jede geschlossene Zeile der Position — auch eine, deren
Chunk ersatzlos aus der Datei fiel. Die Historie behauptete dann einen Ersatz, den es
nie gab.
R16-17: Eine Rueckrollung (A -> B -> A) liess B ohne Abloese-Zeiger zurueck; genau dann
fehlt die Antwort auf "wodurch wurde B abgeloest".
"""
from __future__ import annotations

import pytest
from fts5_memory.store import Store

DOC = "/home/jo/.hermes/skills/ivory-green/demo/SKILL.md"


_OFFEN = []


@pytest.fixture(autouse=True)
def _stores_schliessen():
    """Pre-Commit/Coverage GC'd nicht benutzte Stores und meldet ResourceWarning."""
    yield
    while _OFFEN:
        _OFFEN.pop().close()


def _store(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    _OFFEN.append(st)
    return st


def _replace(st, texte):
    return st.replace_origins({DOC: [{"content": t} for t in texte]}, {DOC})


def _zeile(st, text):
    """(id, valid_until, superseded_by) des Chunks mit exakt diesem Inhalt."""
    return tuple(st._connect().execute(
        "SELECT id, valid_until, superseded_by FROM entries WHERE origin=? AND content=?",
        (DOC, text)).fetchone())


def test_r17_normale_ersetzung_verlinkt_weiterhin(tmp_path):
    """Regression: der regulaere Fall (A wird durch B ersetzt) behaelt seinen Zeiger."""
    st = _store(tmp_path)
    _replace(st, ["FASSUNG A port 1111"])
    _replace(st, ["FASSUNG B port 2222"])
    a = _zeile(st, "FASSUNG A port 1111")
    b = _zeile(st, "FASSUNG B port 2222")
    assert a[1] != "" and a[2] == b[0]


def test_r17_kein_link_fuer_ersatzlos_verschwundenen_chunk(tmp_path):
    """R16-16: ZWEI faellt aus der Datei; ein spaeterer Text an derselben Position ist
    kein Ersatz fuer ihn."""
    st = _store(tmp_path)
    _replace(st, ["ABSCHNITT EINS", "ABSCHNITT ZWEI", "ABSCHNITT DREI"])
    _replace(st, ["ABSCHNITT EINS", "ABSCHNITT DREI"])            # ZWEI verschwindet
    _replace(st, ["ABSCHNITT EINS", "VOELLIG NEUER TEXT", "ABSCHNITT DREI"])

    zwei = _zeile(st, "ABSCHNITT ZWEI")
    assert zwei[1] != "", "ZWEI muss geschlossen sein"
    assert zwei[2] == 0, "ZWEI hatte nie einen Ersatz, superseded_by muss 0 bleiben"


def test_r17_link_trifft_nur_den_in_diesem_lauf_ersetzten_chunk(tmp_path):
    """Gegenprobe: wird ZWEI im SELBEN Lauf ersetzt, entsteht der Zeiger."""
    st = _store(tmp_path)
    _replace(st, ["ABSCHNITT EINS", "ABSCHNITT ZWEI"])
    _replace(st, ["ABSCHNITT EINS", "ABSCHNITT ZWEI NEU"])
    alt = _zeile(st, "ABSCHNITT ZWEI")
    neu = _zeile(st, "ABSCHNITT ZWEI NEU")
    assert alt[2] == neu[0]


def test_r17_rollback_verlinkt_den_abgeloesten_nachfolger(tmp_path):
    """R16-17: A -> B -> A. B ist abgeloest, der Zeiger fehlte."""
    st = _store(tmp_path)
    _replace(st, ["FASSUNG A port 1111"])
    _replace(st, ["FASSUNG B port 2222"])
    _replace(st, ["FASSUNG A port 1111"])                          # Rollback

    a = _zeile(st, "FASSUNG A port 1111")
    b = _zeile(st, "FASSUNG B port 2222")
    assert a[1] == "", "A muss wieder gueltig sein"
    assert a[2] == 0, "A zeigt nicht auf sich selbst"
    assert b[1] != "", "B muss geschlossen sein"
    assert b[2] == a[0], "B wurde durch A abgeloest — der Zeiger fehlt"


def test_r17_rollback_ohne_vorgaenger_verlinkt_nichts(tmp_path):
    """Eine Datei, die nur verschwindet und wiederkommt, hat keinen Abloese-Fall."""
    st = _store(tmp_path)
    _replace(st, ["NUR DIESER CHUNK"])
    _replace(st, [])                                               # Datei leer
    _replace(st, ["NUR DIESER CHUNK"])                             # zurueck
    assert _zeile(st, "NUR DIESER CHUNK")[2] == 0
