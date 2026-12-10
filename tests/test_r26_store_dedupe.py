"""R26-B7/B8/B15: Dedupe im Suchpfad, scope-Konsistenz, Skill-Pfad mit Punkt.

Gemessen an 0.1.60 (Runde 23):
- B7: derselbe Absatz unter drei Origins belegte drei von vier Slots.
- B8: ``add()`` mit neuem scope lieferte None und liess den alten scope stehen, waehrend
  ``add_many()`` ueberschrieb.
- B15: ``skills/cat/beta.dotted/SKILL.md`` ergab skill='cat' (falsche Attribution).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store, skill_from_origin  # noqa: E402


def test_gleicher_text_belegt_einen_slot(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "d.db"))
    try:
        for org in ("memories/MEMORY.md", "skills/x/SKILL.md", "skills/x/references/a.md"):
            st.add("Der Port ist 8081 im Betrieb", source="manual", origin=org, scope="t")
        treffer = st.search("Port 8081", 4)
        assert len(treffer) == 1, [t["origin"] for t in treffer]
    finally:
        st.close()


def test_verschiedene_texte_bleiben_erhalten(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "d.db"))
    try:
        st.add("Der Port ist 8081 im Betrieb", source="manual", origin="a", scope="t")
        st.add("Der Port ist 9090 im Betrieb", source="manual", origin="b", scope="t")
        assert len(st.search("Port 8081 9090", 4)) == 2
    finally:
        st.close()


def test_add_zieht_neuen_scope_nach(tmp_path: Path) -> None:
    db = tmp_path / "s.db"
    st = Store(str(db))
    try:
        st.add("Fakt ohne Scope", source="manual", origin="dokument/x", scope="alt")
        ergebnis = st.add("Fakt ohne Scope", source="manual", origin="dokument/x", scope="neu")
        assert ergebnis is None, "add() meldet einen neuen Eintrag fuer einen bekannten Fakt"
        zeile = st._connect().execute(
            "SELECT scope FROM entries WHERE content='Fakt ohne Scope'").fetchone()
        assert zeile[0] == "neu", "add() liess den alten scope stehen"
        # Kein zweiter Eintrag entstanden.
        assert st._connect().execute("SELECT count(*) FROM entries").fetchone()[0] == 1
    finally:
        st.close()


def test_add_laesst_leeren_scope_unberuehrt(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "s.db"))
    try:
        st.add("Fakt mit Scope", source="manual", origin="dokument/y", scope="bleibt")
        st.add("Fakt mit Scope", source="manual", origin="dokument/y", scope="")
        zeile = st._connect().execute(
            "SELECT scope FROM entries WHERE content='Fakt mit Scope'").fetchone()
        assert zeile[0] == "bleibt"
    finally:
        st.close()


def test_skill_name_bei_punkt_im_verzeichnis(tmp_path: Path) -> None:
    assert skill_from_origin("skills/cat/beta.dotted/SKILL.md") == "beta.dotted"
    assert skill_from_origin("skills/beta.dotted/SKILL.md") == "beta.dotted"
    assert skill_from_origin("skills/cat/beta.dotted/references/x.md") == "beta.dotted"
    # Unveraendert: normale Pfade und Dateinamen ohne Verzeichnisrolle.
    assert skill_from_origin("skills/cat/normal/SKILL.md") == "normal"
    assert skill_from_origin("skills/normal/SKILL.md") == "normal"
    assert skill_from_origin("skills/cat/normal/references/api.md") == "normal"
    # Ein Dateiname direkt unter skills/ ist kein Skill-Name.
    assert skill_from_origin("skills/nur-datei.md") == ""
