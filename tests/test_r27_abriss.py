"""R27-A10: Marker-Tests mit ECHTEM Abriss und zwei Prozessen.

Befund `840769a7`: Die R21-Tests simulierten den Absturz mit ``close(write_stamp=False)``.
Das ist kein Prozessabriss — es fehlten der ``os._exit``-Fall (Prozess stirbt mitten im
Betrieb, ohne Aufräumen) und der Fall zweier Prozesse auf derselben DB.
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store  # noqa: E402


def _subprozess(code: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)],
                          capture_output=True, text=True, timeout=timeout, check=False)


def _marker(db: Path):
    con = sqlite3.connect(str(db))
    try:
        row = con.execute("SELECT value FROM meta WHERE key='clean_shutdown'").fetchone()
    finally:
        con.close()
    return row[0] if row else None


def _gueltige_zeilen(db: Path) -> int:
    con = sqlite3.connect(str(db))
    try:
        return con.execute("SELECT count(*) FROM entries WHERE valid_until=''").fetchone()[0]
    finally:
        con.close()


def test_echter_abriss_hinterlaesst_dirty_marker(tmp_path: Path) -> None:
    """``os._exit`` mitten im Betrieb: kein close(), kein atexit, kein Aufräumen."""
    db = tmp_path / "abriss.db"
    lauf = _subprozess(f"""
        import os, sys
        sys.path.insert(0, {str(REPO)!r})
        from store import Store
        st = Store({str(db)!r})
        st.add("Fakt vor dem Abriss", source="manual", origin="abriss/1")
        print("PID", os.getpid(), flush=True)
        os._exit(0)          # kein close, kein atexit
    """)
    assert lauf.returncode == 0, lauf.stderr
    assert _gueltige_zeilen(db) == 1, lauf.stderr

    marker = _marker(db)
    assert marker and marker.startswith("0:"), f"kein dirty-Marker nach Abriss: {marker!r}"


def test_naechster_start_nach_abriss_prueft_und_heilt(tmp_path: Path) -> None:
    """Der tote Marker darf nicht ewig stehen bleiben (R25-3) — er wird beim Close zu '1'."""
    db = tmp_path / "heilung.db"
    lauf = _subprozess(f"""
        import os, sys
        sys.path.insert(0, {str(REPO)!r})
        from store import Store
        st = Store({str(db)!r})
        st.add("Fakt vor dem Abriss", source="manual", origin="abriss/2")
        os._exit(0)
    """)
    assert lauf.returncode == 0, lauf.stderr

    st = Store(str(db))
    try:
        assert st.search("Abriss", 3), "Suche nach dem Abriss leer"
        assert st.last_error is None, st.last_error
    finally:
        st.close()
    assert _marker(db) == "1", "der tote Marker wurde nicht uebernommen"


def test_zwei_prozesse_schreiben_ohne_verlust(tmp_path: Path) -> None:
    """Zwei echte Prozesse auf derselben DB: beide Fakten da, kein Sauber-Marker."""
    db = tmp_path / "zwei.db"
    vorlage = """
        import sys
        sys.path.insert(0, {repo!r})
        from store import Store
        st = Store({db!r})
        st.add({text!r}, source="manual", origin={origin!r})
        st.close()
    """
    for text, origin in (("Fakt von Prozess A", "p/a"), ("Fakt von Prozess B", "p/b")):
        lauf = _subprozess(vorlage.format(repo=str(REPO), db=str(db), text=text, origin=origin))
        assert lauf.returncode == 0, lauf.stderr

    assert _gueltige_zeilen(db) == 2
    st = Store(str(db))
    try:
        treffer = {h["origin"] for h in st.search("Fakt von Prozess", 5)}
        assert treffer == {"p/a", "p/b"}, treffer
    finally:
        st.close()
