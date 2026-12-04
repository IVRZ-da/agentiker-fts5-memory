"""R21-35: scope-Spalte traegt keine Unterordner aus references/ mehr."""

import pytest
from fts5_memory import store as S
from fts5_memory.store import SCOPE_BACKFILL_VERSION, Store, scope_from_origin

import importer

REF = "skills/creative/ascii-art/references/video/shaders.md"


def _aufraeumen(pfad):
    S._anker_freigeben(str(pfad))


# ---------------------------------------------------------------- Ableitung
@pytest.mark.parametrize("origin,erwartet", [
    (REF, "references"),
    ("skills/ivory-green/references/deployment-workflow/rollback.md", "references"),
    ("skills/ivory-green/references/plain.md", "references"),
    ("benchmark/skills/x/references/a/b/c.md", "references"),
    ("skills/ivory-green/SKILL.md", ""),
    ("tool", ""),
    ("session:abc", ""),
    ("", ""),
])
def test_scope_from_origin(origin, erwartet):
    assert scope_from_origin(origin) == erwartet


# ---------------------------------------------------------------- Backfill
def test_scope_backfill_korrigiert_unterordner(tmp_path):
    pfad = str(tmp_path / "m.db")
    try:
        Store(pfad).close()
        st = Store(pfad)
        st.add("shader-chunk", origin=REF, scope="video", source="reference")
        st.add("tool-fakt", origin="tool", scope="tool")
        conn = st._connect()
        geaendert = st._backfill_scope(conn)
        assert geaendert == 1
        assert conn.execute("SELECT scope FROM entries WHERE origin=?", (REF,)).fetchone()[0] \
            == "references"
        assert conn.execute("SELECT scope FROM entries WHERE origin='tool'").fetchone()[0] \
            == "tool", "Sammeltopf-Scope wurde angefasst"
        assert st._backfill_scope(conn) == 0, "Backfill ist nicht idempotent"
        st.close()
    finally:
        _aufraeumen(pfad)


def test_scope_backfill_version_wird_beim_oeffnen_angewendet(tmp_path):
    """Der Marker erzwingt den Lauf auch ohne Schema-Bump (R21-35)."""
    pfad = str(tmp_path / "m.db")
    try:
        Store(pfad).close()
        st = Store(pfad)
        st.add("shader-chunk", origin=REF, scope="video", source="reference")
        conn = st._connect()
        conn.execute("UPDATE meta SET value='0' WHERE key='scope_backfill_version'")
        conn.commit()
        st.close()

        st = Store(pfad)                       # Migration beim Oeffnen
        conn = st._connect()
        assert conn.execute("SELECT scope FROM entries WHERE origin=?", (REF,)).fetchone()[0] \
            == "references"
        wert = conn.execute(
            "SELECT value FROM meta WHERE key='scope_backfill_version'").fetchone()[0]
        assert wert == SCOPE_BACKFILL_VERSION
        st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- Importer
def test_importer_yieldet_scope_references(tmp_path, monkeypatch):
    wurzel = tmp_path / "skills"
    datei = wurzel / "creative" / "ascii-art" / "references" / "video" / "shaders.md"
    datei.parent.mkdir(parents=True)
    datei.write_text("# Shader\n\nEin Text ueber Shader und Licht.\n", encoding="utf-8")
    monkeypatch.setattr(importer, "SKILLS_ROOT", str(wurzel))
    monkeypatch.setattr(importer, "HOME_TAG", "")
    treffer = [e for e in importer.iter_sources() if "shaders.md" in e["origin"]]
    assert treffer, "Referenzdatei wurde nicht geliefert"
    assert treffer[0]["scope"] == "references"
    assert treffer[0]["skill"] == "ascii-art"
