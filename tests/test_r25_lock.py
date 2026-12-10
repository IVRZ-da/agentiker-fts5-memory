"""R25-4: Der Reindex-Lock muss die DATEI meiden, nicht den Pfad.

Gemessen an 0.1.59 (Runde 23, Befund 00848824): ``_lock_pfad`` bildete den Lock aus
``abspath``. Ein Import ueber einen Symlink bekam damit eine eigene Lock-Datei, obwohl
``realpath`` auf dieselbe DB zeigt — zwei Laeufe konnten gleichzeitig importieren.

Die Lock-Datei selbst bleibt bewusst als 0-Byte-Rest liegen: sie beim Start zu entfernen
wuerde den Inode austauschen, waehrend ein anderer Prozess auf der alten Datei haelt — dann
gibt es keinen gemeinsamen Ausschluss mehr (klassisches Lockfile-Race).
"""
from __future__ import annotations

import fcntl
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fts5_memory.importer import _lock_pfad  # noqa: E402


def test_symlink_und_echter_pfad_teilen_sich_den_lock(tmp_path: Path) -> None:
    echt = tmp_path / "echt" / "memory.db"
    echt.parent.mkdir()
    echt.write_bytes(b"")
    anders = tmp_path / "anders"
    anders.mkdir()
    link = anders / "link.db"
    os.symlink(echt, link)

    assert _lock_pfad(str(link)) == _lock_pfad(str(echt))
    assert os.path.realpath(str(link)) == os.path.realpath(str(echt))


def test_lock_ueber_symlink_blockiert_wirklich(tmp_path: Path) -> None:
    """Der Beweis: haelt der eine Pfad den Lock, scheitert der andere sofort."""
    echt = tmp_path / "a" / "memory.db"
    echt.parent.mkdir()
    echt.write_bytes(b"")
    anders = tmp_path / "b"
    anders.mkdir()
    link = anders / "link.db"
    os.symlink(echt, link)

    pfad_direkt = _lock_pfad(str(echt))
    pfad_link = _lock_pfad(str(link))
    fh = open(pfad_direkt, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        zweiter = open(pfad_link, "w")
        try:
            try:
                fcntl.flock(zweiter, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                pass          # erwartet: derselbe Inode haelt den Lock
            else:
                raise AssertionError("zwei Locks auf derselben DB — Ausschluss fehlt")
        finally:
            zweiter.close()
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def test_ohne_db_kein_lock() -> None:
    assert _lock_pfad("") == ""
    assert _lock_pfad(":memory:") == ""
