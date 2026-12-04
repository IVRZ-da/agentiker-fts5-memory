"""Fixwelle Runde 21, Welle 2 — Skill-Zuordnung, relink, force-Backfill."""

from fts5_memory.store import Store, skill_from_origin


def _aufraeumen(pfad):
    from fts5_memory import store as S
    S._anker_freigeben(str(pfad))


# ---------------------------------------------------------------- R21-07
def test_r21_07_verschachtelte_references_ergeben_den_skill():
    """``references/<unterordner>/x.md`` gehoert zum Skill, nicht zum Unterordner (R21-07)."""
    assert skill_from_origin(
        "skills/creative/ascii-art/references/video/shaders.md") == "ascii-art"
    assert skill_from_origin(
        "skills/ivory-green/references/deployment-workflow/rollback.md") == "ivory-green"
    # Die flachen Formen bleiben unveraendert.
    assert skill_from_origin("skills/creative/ascii-art/references/setup.md") == "ascii-art"
    assert skill_from_origin("skills/general/plan-follow/SKILL.md") == "plan-follow"
    assert skill_from_origin("skills/plan-follow/references/x.md") == "plan-follow"
    assert skill_from_origin("benchmark/skills/foo/SKILL.md") == "foo"


def test_r21_07_backfill_korrigiert_bestand(tmp_path):
    """SKILL_BACKFILL_VERSION 3 rechnet vorhandene Zeilen einmalig neu (R21-07)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        origin = "skills/creative/ascii-art/references/video/shaders.md"
        st.add_many([{"content": "shader notiz", "origin": origin}])
        conn = st._connect()
        conn.execute("UPDATE entries SET skill='video' WHERE origin=?", (origin,))
        conn.execute("UPDATE meta SET value='2' WHERE key='skill_backfill_version'")
        conn.commit()
        st.close()

        st = Store(pfad)                     # Bump auf 3 -> force-Backfill
        skill = st._connect().execute(
            "SELECT skill FROM entries WHERE origin=?", (origin,)).fetchone()[0]
        st.close()
        assert skill == "ascii-art"
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-08
def _dokument_mit_reihenfolgewechsel(st, doc):
    st.replace_origins({doc: [{"content": "PARA-A"}, {"content": "PARA-B"}]})
    st.replace_origins({doc: [{"content": "PARA-X"}, {"content": "PARA-B"}]})
    a = st._connect().execute(
        "SELECT id, superseded_by FROM entries WHERE origin=? AND content='PARA-A'",
        (doc,)).fetchone()
    st.replace_origins({doc: [{"content": "PARA-B"}, {"content": "PARA-X"}]})
    return a[0], a[1]


def test_r21_08_fremde_position_bleibt_unangetastet(tmp_path):
    """Ein Zeiger auf eine gueltige Zeile an anderer Position wird nicht umgebogen (R21-08)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        doc = "skills/x/dok.md"
        eid, ziel = _dokument_mit_reihenfolgewechsel(st, doc)
        ergebnis = st.relink_superseded(dry_run=False)
        assert ergebnis["fremde_pos"] >= 1
        assert ergebnis["geaendert"] == 0
        assert st._connect().execute(
            "SELECT superseded_by FROM entries WHERE id=?", (eid,)).fetchone()[0] == ziel
        st.close()
    finally:
        _aufraeumen(pfad)


def test_r21_08_opt_in_holt_das_alte_verhalten(tmp_path):
    """``fremde_pos=True`` biegt weiter um (bewusster Opt-in, R21-08)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        doc = "skills/x/dok.md"
        eid, ziel = _dokument_mit_reihenfolgewechsel(st, doc)
        assert st.relink_superseded(dry_run=False, fremde_pos=True)["geaendert"] == 1
        neu = st._connect().execute(
            "SELECT superseded_by FROM entries WHERE id=?", (eid,)).fetchone()[0]
        assert neu != ziel
        st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-11
def test_r21_11_force_backfill_leert_falsche_skills(tmp_path):
    """force=True schreibt skill='' fuer Origins ohne Skill-Pfad (R21-11)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.add("infra fakt", origin="tool")
        st._connect().execute("UPDATE entries SET skill='falscher-skill' WHERE origin='tool'")
        st._connect().commit()
        st._backfill_skill(st._connect(), force=True)
        skill = st._connect().execute(
            "SELECT skill FROM entries WHERE origin='tool'").fetchone()[0]
        st.close()
        assert skill == ""
    finally:
        _aufraeumen(pfad)
