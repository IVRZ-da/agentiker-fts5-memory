"""R26-A9/C2: Rebuild entwertet den Stempel; Rangfolge bei Pool-Truncation.

A9 (gemessen an 0.1.60): Marker '1' + leerer Rueckindex -> der naechste Start prueft nicht,
die Suche liefert still 0 Treffer bei last_error None. Ein Rebuild muss den Stempel
entwerten, sonst beschreibt er den Zustand von vorher.

C2: Der Mutant ``ORDER BY bm25(...) DESC`` ueberlebte alle 798 Tests, weil der einzige
Ranking-Test zwei Dokumente hat. Hier sind es mehr als ``pool_cap`` (>= 24), damit die
Truncation wirklich greift.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store  # noqa: E402


def _gefuellt(tmp_path: Path, n: int = 12) -> Store:
    st = Store(str(tmp_path / "i.db"))
    for i in range(n):
        st.add(f"Fakt {i} ueber Port {9000 + i}", source="manual", origin=f"o/{i}", scope="t")
    return st


def test_rebuild_entwertet_den_stempel(tmp_path: Path) -> None:
    db = tmp_path / "i.db"
    st = _gefuellt(tmp_path)
    st.close()                             # sauberer Close -> Marker '1'

    con = sqlite3.connect(str(db))
    con.execute("INSERT INTO entries_fts(entries_fts) VALUES('delete-all')")
    con.commit()
    con.close()

    st = Store(str(db))
    try:
        befund = st.integrity_check(rebuild_on_failure=True)
        assert befund["rebuilt"] is True, befund
    finally:
        st.close()

    con = sqlite3.connect(str(db))
    try:
        marker = con.execute("SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()[0]
    finally:
        con.close()
    assert marker.startswith("0:"), f"Rebuild hinterliess 'sauber' (Marker {marker!r})"

    # Der naechste Start muss pruefen und den Index reparieren — nicht still 0 Treffer liefern.
    st = Store(str(db))
    try:
        assert st.search("Port 9003", 3), "Index blieb leer und ungeprueft"
    finally:
        st.close()


def test_ohne_rebuild_bleibt_der_marker_sauber(tmp_path: Path) -> None:
    st = _gefuellt(tmp_path)
    st.close()
    st = Store(str(tmp_path / "i.db"))
    try:
        befund = st.integrity_check(rebuild_on_failure=True)
        assert befund["rebuilt"] is False
    finally:
        st.close()
    con = sqlite3.connect(str(tmp_path / "i.db"))
    try:
        marker = con.execute("SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()[0]
    finally:
        con.close()
    assert marker == "1", "ein gesunder Index wurde als dirty markiert"


def test_rangfolge_bei_mehr_als_pool_cap_treffern(tmp_path: Path) -> None:
    """Der C2-Mutant (Sortierung DESC) muss hier sterben."""
    st = Store(str(tmp_path / "r.db"))
    try:
        # 6 kurze Dokumente mit dem Term dreimal, 54 lange mit einmal -> eindeutig beste.
        for i in range(6):
            st.add("alphabet alphabet alphabet kern %d" % i, source="manual",
                   origin="kurz/%d" % i, scope="t")
        fuell = " ".join("wort%d" % k for k in range(40))
        for i in range(54):
            st.add("alphabet %s ende %d" % (fuell, i), source="manual",
                   origin="lang/%d" % i, scope="t")

        treffer = st.search("alphabet", 5)
        assert len(treffer) == 5
        assert all(t["origin"].startswith("kurz/") for t in treffer), \
            [t["origin"] for t in treffer]
    finally:
        st.close()
