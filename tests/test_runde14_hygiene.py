"""Runde 14, Datenhygiene: Sitzungs-Fakten laufen ab, meta._probe verschwindet.

Entscheidung von Johannes am 02.12.2026: session:/delegation:-Origins bleiben
90 Tage. Importierte Dokumente haben kein Ablaufdatum.
"""
from fts5_memory.store import Store


def _alter(st, tage: int, wo: str) -> None:
    st._connect().execute(
        f"UPDATE entries SET created_at = datetime('now', '-{tage} days') WHERE {wo}")
    st._connect().commit()


def test_hygiene_loescht_alte_sitzungs_fakten(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    alt_session = st.add("ZZOLDSESS Notiz", origin="session:alt1")
    neu_session = st.add("ZZNEWSESS Notiz", origin="session:neu1")
    alt_delegation = st.add("ZZOLDDELEG Notiz", origin="delegation:alt2")
    assert alt_session and neu_session and alt_delegation
    _alter(st, 100, f"id={alt_session}")
    _alter(st, 200, f"id={alt_delegation}")

    ergebnis = st.prune_session_fakten(90)
    st.close()

    assert ergebnis["session_fakten"] == 2
    st2 = Store(str(tmp_path / "m.db"))
    try:
        assert st2.search("ZZOLDSESS") == []
        assert st2.search("ZZOLDDELEG") == []
        assert len(st2.search("ZZNEWSESS")) == 1, "junge Sitzungsnotiz wurde geloescht"
    finally:
        st2.close()


def test_hygiene_laesst_dokumente_und_tool_fakten_stehen(tmp_path):
    """Ein 200 Tage altes Skill-Dokument darf die Retention nicht treffen."""
    st = Store(str(tmp_path / "m.db"))
    dok = st.add("ZZALTESDOK", origin="skills/x/SKILL.md", source="skill")
    tool = st.add("ZZALTESTOOL", origin="tool")
    _alter(st, 400, f"id={dok}")
    _alter(st, 400, f"id={tool}")

    assert st.prune_session_fakten(90)["session_fakten"] == 0
    st.close()

    st2 = Store(str(tmp_path / "m.db"))
    try:
        assert len(st2.search("ZZALTESDOK")) == 1, "importiertes Dokument wurde geloescht"
        assert len(st2.search("ZZALTESTOOL")) == 1, "tool-Fakt wurde geloescht"
    finally:
        st2.close()


def test_hygiene_entfernt_meta_probe(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    st.set_meta("_probe", "x")
    assert st.prune_session_fakten(90)["meta_probe"] == 1
    assert not st.get_meta("_probe"), "meta._probe steht noch"
    st.close()
