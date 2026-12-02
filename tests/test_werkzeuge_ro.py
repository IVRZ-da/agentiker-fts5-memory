"""Runde 14, R14-04/10/14: Lesende Werkzeuge duerfen die Produktions-DB nicht RW oeffnen.

Anlass: Ein RW-Open checkpointet beim Schliessen die WAL; haelt der Gateway eine tote
Verbindung, wird er blind (R13-09). Der Docstring von wal_ursache.py behauptete "die
Live-DB wird nie angefasst", der Code machte `sqlite3.connect(LIVE_DB)`.
"""
import os
import re
import sqlite3
import subprocess
import sys

import pytest

from store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _quelle(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_r14_04_kein_rw_connect_auf_die_live_db():
    """wal_ursache zieht seine Kopie ueber mode=ro, nicht ueber einen RW-Open.

    Die Kandidaten-Funktionen duerfen die LABOR-Kopie (``db``) weiterhin RW oeffnen —
    sie sollen sie ja beschaedigen. Verboten ist der RW-Zugriff auf ``LIVE_DB``.
    """
    quelle = _quelle("tools/wal_ursache.py")
    assert "sqlite3.connect(LIVE_DB)" not in quelle
    live = [z for z in quelle.splitlines() if "sqlite3.connect(" in z and "LIVE_DB" in z]
    assert live, "kein Zugriff auf LIVE_DB gefunden — Test veraltet?"
    for zeile in live:
        assert "mode=ro" in zeile, f"RW-Open auf die Live-DB: {zeile.strip()[:90]}"
        assert "uri=True" in zeile, f"mode=ro ohne uri=True: {zeile.strip()[:90]}"


@pytest.mark.parametrize("rel", ["tools/gate_messung.py", "tools/v11_diagnose.py",
                                 "miss_report.py"])
def test_r14_10_store_wird_nur_lesend_geoeffnet(rel):
    """Jeder Store der Diagnose-Werkzeuge traegt read_only=True."""
    quelle = _quelle(rel)
    aufrufe = re.findall(r"Store\((.*?)\)", quelle, re.S)
    assert aufrufe, f"{rel}: kein Store-Aufruf gefunden — Test veraltet?"
    for args in aufrufe:
        assert "read_only=True" in args, f"{rel}: Store ohne read_only: Store({args[:60]})"


def test_r14_14_v11_diagnose_schliesst_den_store():
    quelle = _quelle("tools/v11_diagnose.py")
    assert quelle.count("store.close()") >= 1, "v11_diagnose laesst die Verbindung offen"


def test_read_only_store_liest_und_schreibt_nicht(tmp_path):
    """Der neue Modus: lesen ja, anfassen nein."""
    db = os.path.join(str(tmp_path), "m.db")
    schreib = Store(db)
    schreib.add("fakt fuer den lesetest")
    schreib.close()
    vorher = (os.stat(db).st_mtime_ns, os.stat(db).st_size)

    leser = Store(db, read_only=True)
    assert leser.stats()["entries"] == 1
    assert leser.search("fakt")
    with pytest.raises(sqlite3.OperationalError):
        leser.add("darf nicht geschrieben werden")
    leser.close()

    nachher = (os.stat(db).st_mtime_ns, os.stat(db).st_size)
    assert nachher == vorher, "der Lese-Store hat die Datei veraendert"


def test_read_only_store_legt_keine_db_an(tmp_path):
    """Fehlt die Datei, entsteht sie nicht still — ein Leser legt nichts an."""
    db = os.path.join(str(tmp_path), "gibtsnicht.db")
    leser = Store(db, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        leser.stats()
    leser.close()
    assert not os.path.exists(db), "read_only hat eine neue DB angelegt"


def test_miss_report_aendert_die_kopie_nicht(tmp_path):
    """Das Werkzeug laeuft und laesst die Datei unberuehrt."""
    db = os.path.join(str(tmp_path), "m.db")
    schreib = Store(db)
    schreib.add("port 3002", source="manual", origin="tool")
    schreib.log_query("port 3002", 1, 0.5)
    schreib.close()
    vorher = (os.stat(db).st_mtime_ns, os.stat(db).st_size)

    res = subprocess.run([sys.executable, os.path.join(ROOT, "miss_report.py"), "--db", db],
                         capture_output=True, text=True, cwd=ROOT)
    assert res.returncode == 0, res.stderr[-400:]
    assert "Miss-Report" in res.stdout or "Ohne jeden Treffer" in res.stdout, res.stdout[:300]
    assert (os.stat(db).st_mtime_ns, os.stat(db).st_size) == vorher, \
        "miss_report hat die DB veraendert"
