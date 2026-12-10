"""R26-B19/C3: README-Semantik und ISO-Zeitstempel.

B19: Die README nannte `minScore` einen "bm25 cutoff". Tatsaechlich ist er relativ (0..1)
gegen den besten Treffer — ein absoluter Wert wie 0.5 wuerde wegen der negativen Rohscores
alles verwerfen.

C3: `created_at` trug den Lauf-Stempel inklusive Eindeutigkeits-Suffix (`.2`/`.3`), der nur
in `valid_until` gehoert. Live standen drei solcher Zeilen im Bestand.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store  # noqa: E402

ISO = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")


def test_created_at_ist_iso_ohne_suffix(tmp_path: Path) -> None:
    st = Store(str(tmp_path / "z.db"))
    try:
        # Zwei Laeufe: der zweite schliesst den ersten und bekommt ggf. ".2" in
        # valid_until — created_at muss ohne Suffix bleiben.
        st.replace_origins({"doc/x": [{"content": "Fassung A", "source": "manual"}]})
        st.replace_origins({"doc/x": [{"content": "Fassung B", "source": "manual"}]})
        zeilen = st._connect().execute(
            "SELECT created_at, valid_until FROM entries ORDER BY id").fetchall()
        assert zeilen
        for created, _valid in zeilen:
            assert ISO.match(created), f"created_at nicht ISO: {created!r}"
    finally:
        st.close()


def test_readme_beschreibt_minscore_relativ() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert "bm25 cutoff" not in text, "README nennt minScore weiter einen bm25-Cutoff"
    assert "RELATIVE" in text
