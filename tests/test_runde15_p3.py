"""Runde 15, P3-Paket: R15-03 bis R15-06.

R15-03 — add() reaktivierte eine Zeile in einer geschlossenen Fassung; sie galt dann
          gleichzeitig mit der aktuellen Fassung (beide in search).
R15-04 — Eine reaktivierte Zeile behielt scope/skill/source/position der alten Fassung.
R15-05 — prune_session_fakten loeschte Sitzungszeilen, auf die ein superseded_by-Verweis
          zeigte (forget() repariert das seit R14-P3).
R15-06 — Store(":memory:", read_only=True) oeffnete eine Datei namens ":memory:" im
          Arbeitsverzeichnis statt klar zu verweigern.
"""
import os
import time

import pytest
from fts5_memory.store import Store


# ------------------------------------------------- R15-03: Reaktivierung nur Sammeltopf
def test_r15_03_sammeltopf_reaktiviert_weiterhin(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        erste = st.add("ZZFAKT gilt wieder", origin="tool", scope="infra")
        st._connect().execute(
            "UPDATE entries SET valid_until='2026-01-01T00:00:00' WHERE id=?", (erste,))
        st._connect().commit()
        assert st.search("ZZFAKT") == []

        wieder = st.add("ZZFAKT gilt wieder", origin="tool")
        assert wieder == erste
        assert len(st.search("ZZFAKT")) == 1
    finally:
        st.close()


def test_r15_03_dokument_reaktiviert_nicht(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        st.add("ZZALT stand in der Datei", origin="datei/x.md")
        st.replace_origins({"datei/x.md": [{"content": "ZZNEU steht drin", "position": 0}]})
        assert st.search("ZZALT") == []

        assert st.add("ZZALT stand in der Datei", origin="datei/x.md") is None
        assert st.search("ZZALT") == [], "alter Chunk gilt neben der aktuellen Fassung"
        offen = [r for r in st.list_recent(limit=50) if r["origin"] == "datei/x.md"]
        assert len(offen) == 1 and "ZZNEU" in offen[0]["content"]
    finally:
        st.close()


# ------------------------------------------- R15-04: Metadaten bei Reaktivierung
def test_r15_04_sammeltopf_uebernimmt_neue_metadaten(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        erste = st.add("ZZMETA Fakt", origin="tool", scope="alt", source="manual", skill="alt")
        st._connect().execute(
            "UPDATE entries SET valid_until='2026-01-01T00:00:00' WHERE id=?", (erste,))
        st._connect().commit()

        assert st.add("ZZMETA Fakt", origin="tool", scope="neu", source="user",
                      skill="neu") == erste
        zeile = st._connect().execute(
            "SELECT scope, source, skill FROM entries WHERE id=?", (erste,)).fetchone()
        assert (zeile["scope"], zeile["source"], zeile["skill"]) == ("neu", "user", "neu")
    finally:
        st.close()


def test_r15_04_leere_werte_ueberschreiben_nichts(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        erste = st.add("ZZMETA2 Fakt", origin="tool", scope="behalten", skill="behalten")
        st._connect().execute(
            "UPDATE entries SET valid_until='2026-01-01T00:00:00' WHERE id=?", (erste,))
        st._connect().commit()
        assert st.add("ZZMETA2 Fakt", origin="tool", scope="", skill="") == erste
        zeile = st._connect().execute(
            "SELECT scope, skill FROM entries WHERE id=?", (erste,)).fetchone()
        assert (zeile["scope"], zeile["skill"]) == ("behalten", "behalten")
    finally:
        st.close()


def test_r15_04_replace_uebernimmt_neue_position(tmp_path):
    """Verschiebt sich ein Chunk im Dokument, muss neighbors() die neue Lage sehen."""
    st = Store(str(tmp_path / "m.db"))
    try:
        st.replace_origins({"datei/lang.md": [
            {"content": "ZZKOPF", "position": 0},
            {"content": "ZZMITTE", "position": 1},
            {"content": "ZZENDE", "position": 2},
        ]})
        zeile = st._connect().execute(
            "SELECT id FROM entries WHERE content='ZZMITTE' AND valid_until=''").fetchone()
        assert [n["content"] for n in st.neighbors(zeile["id"], span=1)] == \
            ["ZZKOPF", "ZZENDE"], "Vorbedingung: MITTE steht in der Mitte"

        # Die Datei wird umsortiert: MITTE rutscht ans Ende (Position 1 -> 2).
        st.replace_origins({"datei/lang.md": [
            {"content": "ZZKOPF", "position": 0},
            {"content": "ZZENDE", "position": 1},
            {"content": "ZZMITTE", "position": 2},
        ]})
        zeile = st._connect().execute(
            "SELECT id, position FROM entries WHERE content='ZZMITTE' AND valid_until=''"
        ).fetchone()
        assert zeile["position"] == 2, "Position der reaktivierten Zeile blieb alt"
        assert [n["content"] for n in st.neighbors(zeile["id"], span=1)] == ["ZZENDE"], \
            "neighbors sortiert nach der alten Position"
    finally:
        st.close()


# ------------------------------------------------- R15-05: prune repariert Verweise
def test_r15_05_prune_repariert_tote_verweise(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        conn = st._connect()
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
            "VALUES(?,?,?,?,?,?,?)",
            ("2020-01-01T00:00:00", "manual", "session:alt", "", "", "ZZALT", "hAlt"))
        ziel = conn.execute("SELECT id FROM entries WHERE hash='hAlt'").fetchone()[0]
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash, "
            "superseded_by) VALUES(?,?,?,?,?,?,?,?)",
            ("2026-12-02T10:00:00", "manual", "tool", "", "", "ZZOFFEN", "hOffen", ziel))
        conn.commit()

        ergebnis = st.prune_session_fakten(90)
        assert ergebnis["session_fakten"] == 1
        assert ergebnis["tote_verweise"] == 1, ergebnis
        zeile = conn.execute(
            "SELECT superseded_by FROM entries WHERE hash='hOffen'").fetchone()
        assert zeile["superseded_by"] == 0, "toter Verweis blieb stehen"
    finally:
        st.close()


def test_r15_05_prune_laesst_gueltige_verweise_stehen(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        conn = st._connect()
        # Ziel ist eine JUNGE Sitzungszeile: prune laesst sie stehen, der Verweis gilt.
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
            "VALUES(?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%dT%H:%M:%S"), "manual", "session:neu", "", "", "ZZNEU", "hNeu"))
        ziel = conn.execute("SELECT id FROM entries WHERE hash='hNeu'").fetchone()[0]
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash, "
            "superseded_by) VALUES(?,?,?,?,?,?,?,?)",
            ("2026-12-02T10:00:00", "manual", "tool", "", "", "ZZOFFEN", "hOffen", ziel))
        conn.commit()
        ergebnis = st.prune_session_fakten(90)
        assert ergebnis["session_fakten"] == 0, ergebnis
        assert ergebnis["tote_verweise"] == 0, ergebnis
        zeile = conn.execute("SELECT superseded_by FROM entries WHERE hash='hOffen'").fetchone()
        assert zeile["superseded_by"] == ziel, "gueltiger Verweis wurde genullt"
    finally:
        st.close()


# --------------------------------------------------------- R15-06: :memory: + read_only
def test_r15_06_read_only_memory_wird_verweigert(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)   # eine Datei namens ":memory:" im CWD darf nicht zaehlen
    with pytest.raises(ValueError, match="read_only"):
        Store(":memory:", read_only=True)


def test_r15_06_read_write_memory_bleibt_erlaubt():
    st = Store(":memory:")
    try:
        assert st.add("ZZMEM Fakt") is not None
        assert len(st.search("ZZMEM")) == 1
    finally:
        st.close()


def test_r15_06_liest_keine_datei_namens_memory(tmp_path, monkeypatch):
    """Ohne Guard haette mode=ro die Datei ':memory:' im CWD geoeffnet."""
    import sqlite3

    monkeypatch.chdir(tmp_path)
    fremd = os.path.join(str(tmp_path), ":memory:")
    c = sqlite3.connect(fremd)
    c.execute("CREATE TABLE geheim(x)")
    c.execute("INSERT INTO geheim VALUES('FREMDDATEI')")
    c.commit()
    c.close()
    with pytest.raises(ValueError):
        Store(":memory:", read_only=True)
