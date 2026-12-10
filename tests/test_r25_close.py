"""R25-5: close() darf bei fremder Schreibsperre nicht am busy_timeout haengen.

Befund 50ebce8c (INFO): Der ``clean_shutdown``-Write in ``close()`` ist reine Diagnose,
wartet aber bis ``CLEAN_FLAG_TIMEOUT_S`` (0,3 s, R22-08 — vorher waren es die vollen 10 s
busy_timeout). Diese Grenze ist gewollt; der Test haelt sie fest, damit sie nicht
unbemerkt wieder auf den Verbindungs-Timeout zurueckfaellt.
"""
from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import CLEAN_FLAG_TIMEOUT_S, Store  # noqa: E402


def test_close_bei_fremder_sperre_bleibt_unter_einer_sekunde(tmp_path: Path) -> None:
    db = str(tmp_path / "s.db")
    st = Store(db)
    st.add("fakt fuer den close-deckel", source="manual", origin="t/a", scope="t")

    fremd = sqlite3.connect(db, timeout=1, isolation_level=None)
    fremd.execute("BEGIN EXCLUSIVE")
    try:
        start = time.monotonic()
        st.close()
        dauer = time.monotonic() - start
    finally:
        fremd.execute("ROLLBACK")
        fremd.close()

    assert dauer < 1.0, f"close() blockierte {dauer:.2f}s (Deckel {CLEAN_FLAG_TIMEOUT_S}s)"
    assert CLEAN_FLAG_TIMEOUT_S <= 0.5, "Deckel fuer den Diagnose-Write ist gewachsen"


def test_close_ohne_sperre_ist_sofort_fertig(tmp_path: Path) -> None:
    db = str(tmp_path / "frei.db")
    st = Store(db)
    st.add("fakt ohne sperre", source="manual", origin="t/b", scope="t")
    start = time.monotonic()
    st.close()
    assert time.monotonic() - start < 1.0
