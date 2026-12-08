"""R22-01/R22-02: close() darf fremde Threads weder toeten noch committen.

Die Tests bilden die Faelle nach, die die R21-Suite nicht sah (A10):
ein echter Thread-Wechsel beim Close, eine fremde offene Transaktion, ein
Prozessabriss per os._exit und eine weggeschobene Datenbank.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store  # noqa: E402


def _meta(db: Path, key: str):
    con = sqlite3.connect(str(db), timeout=0.5)
    try:
        return con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    finally:
        con.close()


def test_close_waehrend_laufender_suche_crasht_nicht(tmp_path: Path) -> None:
    """R22-01: close() waehrend ein anderer Thread sucht, darf nicht SIGSEGV werfen.

    Vor dem Fix schloss close() die Verbindung des Such-Threads unter dessen
    ``execute()`` weg: 1/20 Einzellaeufe exit 139 (gemessen 08.12.2026).
    """
    st = Store(str(tmp_path / "m.db"))
    for i in range(20):
        st.add(f"needle alpha {i}", source="manual", origin="tool")

    stop = threading.Event()
    fehler: list[BaseException] = []
    gesehen = {"treffer": 0}

    def sucher() -> None:
        while not stop.is_set():
            try:
                treffer = st.search("needle", limit=5)
                gesehen["treffer"] += len(treffer)
            except sqlite3.ProgrammingError as exc:  # geschlossene Verbindung benutzt
                fehler.append(exc)
                return
            except sqlite3.Error as exc:  # busy/korrupt sind keine Close-Fehler
                fehler.append(exc)
                return

    thread = threading.Thread(target=sucher, name="r22-sucher")
    thread.start()
    time.sleep(0.05)
    st.close()                      # darf nur die EIGENE Verbindung schliessen
    time.sleep(0.05)
    stop.set()
    thread.join(timeout=10)

    assert not thread.is_alive(), "Suchthread haengt nach close()"
    assert not fehler, f"close() hat den Suchthread beschaedigt: {fehler!r}"
    # Der Store bleibt nach close() benutzbar (Docstring-Vertrag).
    st.add("nach close", source="manual", origin="tool")


def test_close_committet_keine_fremde_transaktion(tmp_path: Path) -> None:
    """R22-02: die offene Transaktion eines anderen Threads bleibt unangetastet."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("basis", source="manual", origin="tool")

    bereit = threading.Event()
    freigabe = threading.Event()
    fehler: list[BaseException] = []

    def schreiber() -> None:
        conn = st._connect()        # eigene, thread-lokale Verbindung
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO entries(content, source, origin, created_at, hash) "
            "VALUES('halbfertig','manual','tx-test','2026-12-08T00:00:00','halbfertig-hash')")
        bereit.set()
        freigabe.wait(timeout=10)
        try:
            conn.rollback()         # muss auf der eigenen Verbindung noch gehen
        except BaseException as exc:  # noqa: BLE001 - genau dieser Fall ist der Test
            fehler.append(exc)

    thread = threading.Thread(target=schreiber, name="r22-schreiber")
    thread.start()
    assert bereit.wait(timeout=10), "Schreiber hat keine Transaktion geoeffnet"

    st.close()
    con = sqlite3.connect(str(db), timeout=0.5)
    try:
        sichtbar = con.execute(
            "SELECT COUNT(*) FROM entries WHERE content='halbfertig'").fetchone()[0]
    finally:
        con.close()
    freigabe.set()
    thread.join(timeout=10)

    assert sichtbar == 0, "close() hat die fremde offene Transaktion committet"
    assert not fehler, f"fremde Verbindung wurde unter dem Besitzer geschlossen: {fehler!r}"


def test_close_legt_keine_phantom_db_an(tmp_path: Path) -> None:
    """R22-06/07: ohne Schema-Wert darf close() keine neue (leere) DB anlegen."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("x", source="manual", origin="tool")
    assert st._index_geprueft is True

    weg = tmp_path / "weg.db"
    for suffix in ("", "-wal", "-shm"):
        quelle = Path(str(db) + suffix)
        if quelle.exists():
            os.replace(quelle, Path(str(weg) + suffix))

    st._stamp_schema = None         # simuliert den gescheiterten Flag-Write
    st.close()

    assert not db.exists(), "close() hat eine leere Phantom-DB angelegt"


def test_os_exit_laesst_marker_stehen(tmp_path: Path) -> None:
    """R21-01 bleibt intakt: ein echter Abriss hinterlaesst '0', der Start prueft."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    st.add("basis", source="manual", origin="tool")
    st.close()
    assert _meta(db, "clean_shutdown") == ("1",)

    code = (
        "import os, sys\n"
        f"sys.path.insert(0, {str(REPO)!r})\n"
        "from store import Store\n"
        f"st = Store({str(db)!r})\n"
        "st.add('absturz', source='manual', origin='absturz')\n"
        "os._exit(7)\n"
    )
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)     # sonst laedt der Subprozess die Runtime-Extensions
    rc = subprocess.run([sys.executable, "-c", code], env=env,
                        capture_output=True, text=True, timeout=120)
    assert rc.returncode == 7, rc.stderr[-2000:]

    # R22-A5: der Marker traegt die PID des Schreibers.
    marke = _meta(db, "clean_shutdown")
    assert marke is not None and str(marke[0]).startswith("0:"), marke

    wieder = Store(str(db))
    try:
        assert wieder._index_geprueft is True, "Start nach Abriss hat nicht geprueft"
        # Der Write vor dem Abriss war committet und muss lesbar sein.
        assert [h["content"] for h in wieder.search("absturz", limit=2)] == ["absturz"]
    finally:
        wieder.close()
