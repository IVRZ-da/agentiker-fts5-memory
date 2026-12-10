"""R25-3: Writer-Marker muessen aufraeumen — bei GC und bei toter PID.

Zwei Befunde aus Runde 23 (15afe93b, 506b69b2):

- ``_DIRTY_STORES`` haelt ``id(store)`` ohne Weakref. Stirbt ein Store ohne ``close()``,
  bleibt die Id liegen; CPython vergibt Ids wieder, ein spaeterer Store gilt dann als
  "anderer Schreiber" und sein ``close()`` setzt den Marker nicht auf ``1``.
- Ein abgestuerzter Prozess hinterlaesst ``clean_shutdown='0:<tote PID>'``. Das wurde von
  jedem Close als "fremder Schreiber" respektiert — jeder weitere Start prueft den Index
  (Live-DB gemessen 0,8–1,0 s statt Millisekunden).
"""
from __future__ import annotations

import gc
import os
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import _DIRTY_STORES, Store  # noqa: E402


def _marker(db: Path):
    con = sqlite3.connect(str(db))
    try:
        row = con.execute("SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
    finally:
        con.close()
    return row[0] if row else None


def _setze_marker(db: Path, wert: str) -> None:
    con = sqlite3.connect(str(db))
    try:
        con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('clean_shutdown', ?)",
                    (wert,))
        con.commit()
    finally:
        con.close()


def _gefuellt(db: Path) -> None:
    st = Store(str(db))
    try:
        st.add("fakt fuer den marker", source="manual", origin="t/a", scope="t")
    finally:
        st.close()


def test_tote_pid_wird_uebernommen(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    _gefuellt(db)
    _setze_marker(db, "0:999999")          # diese PID gibt es nicht
    st = Store(str(db))
    try:
        assert st.search("fakt", 3)
    finally:
        st.close()
    assert _marker(db) == "1", "toter Marker blieb stehen — jeder Start prueft erneut"


def test_lebende_fremde_pid_bleibt_tabu(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    _gefuellt(db)
    _setze_marker(db, f"0:{os.getppid()}")  # lebt, ist aber nicht dieser Prozess
    st = Store(str(db))
    try:
        st.search("fakt", 3)
    finally:
        st.close()
    assert _marker(db) != "1", "ein lebender fremder Schreiber wurde ueberschrieben"


def test_gc_leiche_wird_abgemeldet(tmp_path: Path) -> None:
    db = tmp_path / "g.db"
    st = Store(str(db))
    st.add("fakt im gc-test", source="manual", origin="t/g", scope="t")
    schluessel = os.path.abspath(str(db))
    assert id(st) in _DIRTY_STORES.get(schluessel, set())

    ident = id(st)
    del st
    gc.collect()

    assert ident not in _DIRTY_STORES.get(schluessel, set()), \
        "Store-Leiche blieb in _DIRTY_STORES"


def test_close_meldet_registry_ab(tmp_path: Path) -> None:
    db = tmp_path / "c.db"
    st = Store(str(db))
    st.add("fakt im close-test", source="manual", origin="t/c", scope="t")
    schluessel = os.path.abspath(str(db))
    assert schluessel in _DIRTY_STORES
    st.close()
    assert schluessel not in _DIRTY_STORES


def test_zweiter_store_im_prozess_verhindert_sauber(tmp_path: Path) -> None:
    """R22-A4 darf nicht kippen: solange ein zweiter Store schreibt, bleibt die DB dirty."""
    db = tmp_path / "z.db"
    a = Store(str(db))
    try:
        a.add("fakt von a", source="manual", origin="t/a", scope="t")
        b = Store(str(db))
        b.add("fakt von b", source="manual", origin="t/b", scope="t")
        a.close()                      # b schreibt noch
        assert _marker(db) != "1", "Close von a hat die DB trotz schreibendem b als sauber markiert"
        b.close()
        assert _marker(db) == "1"
    finally:
        try:
            a.close()
        except Exception:
            pass
