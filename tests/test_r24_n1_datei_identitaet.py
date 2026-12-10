"""R23-N1: die Verbindung muss auf der Datei sitzen, die am Pfad liegt.

``_wal_besitz_pruefen`` vergleicht nur den WAL-Inode. Wird die Hauptdatei ersetzt
(Restore, ``os.replace``) und die ``-wal`` bleibt liegen, ist dieser Inode unveraendert:
die Verbindung arbeitet auf einer geloeschten Inode, ihre Commits landen in der
gemeinsamen WAL und deren Frames werden auf die NEUE Datei angewendet. Gemessen
10.12.2026: jeder Treffer doppelt, ``quick_check`` gruen.

Diese Tests halten fest, dass die Datei-Identitaet ``(st_dev, st_ino)`` je Verbindung
geprueft und eine ersetzte Datei erkannt wird — vor dem Schreiben.
"""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import Store  # noqa: E402

LOG = "fts5_memory.store"


def _checkpoint(db: Path) -> None:
    """WAL in die Hauptdatei ziehen, damit eine Kopie den vollen Stand traegt."""
    con = sqlite3.connect(str(db), timeout=5.0)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()


def _ersetzen(db: Path) -> None:
    """Datei am Pfad durch eine Kopie ersetzen: neue Inode, ``-wal`` bleibt liegen.

    Genau der Fall aus dem Bericht: der WAL-Inode aendert sich NICHT, der Schutz von
    0.1.57 schweigt also.
    """
    _checkpoint(db)
    kopie = db.with_suffix(db.suffix + ".neu")
    shutil.copy2(db, kopie)
    os.replace(kopie, db)


def _fd_ziele(db: Path) -> list[str]:
    out: list[str] = []
    for fd in os.listdir("/proc/self/fd"):
        try:
            ziel = os.readlink("/proc/self/fd/" + fd)
        except OSError:
            continue
        if os.path.basename(str(db)) in ziel:
            out.append(ziel)
    return out


def test_ersetzung_wird_erkannt_und_die_verbindung_ersetzt(tmp_path: Path, caplog) -> None:
    db = tmp_path / "m.db"
    st = Store(str(db))
    try:
        st.add("zebrawort-111", source="manual", origin="t/a", scope="t")
        _ersetzen(db)
        with caplog.at_level(logging.WARNING, logger=LOG):
            st.add("quallenwort-222", source="manual", origin="t/b", scope="t")
        assert "DB-Datei ersetzt" in caplog.text
        # Die tote Inode ist weg: keine offene Datei darf noch "(deleted)" sein.
        ziele = _fd_ziele(db)
        assert ziele, "der Store muss eine Verbindung offen halten"
        assert not [z for z in ziele if z.endswith("(deleted)")], ziele
    finally:
        st.close()


def test_nach_ersetzung_kein_doppelter_treffer(tmp_path: Path) -> None:
    """Der Schaden aus dem Bericht: 2 Treffer je Eintrag bei 1 Zeile Inhalt.

    Der Leser wird geoeffnet, SOLANGE der Schreiber noch offen ist — genau die
    Anordnung aus dem Repro; ein Close vorher checkpointet die WAL und glaettet das
    Symptom.

    Hinweis: Der Doppel-Treffer selbst ist nicht isoliert reproduzierbar — er haengt
    am prozessweiten WAL-Anker (``_anker_erneuern``), also an der Vorgeschichte des
    Prozesses. Dieser Test haelt den Sollzustand fest; dass die Pruefung wirkt, zeigen
    ``test_ersetzung_wird_erkannt_*`` und ``test_leser_sieht_nach_ersetzung_*``.
    """
    db = tmp_path / "m.db"
    st = Store(str(db))
    try:
        st.add("zebrawort-111", source="manual", origin="t/a", scope="t")
        _ersetzen(db)
        st.add("quallenwort-222", source="manual", origin="t/b", scope="t")

        leser = Store(str(db), read_only=True)
        try:
            assert len(leser.search("zebrawort-111", 10)) == 1
            assert len(leser.search("quallenwort-222", 10)) == 1
        finally:
            leser.close()
    finally:
        st.close()

    con = sqlite3.connect("file:" + str(db) + "?mode=ro", uri=True)
    try:
        assert con.execute("SELECT count(*) FROM entries WHERE content LIKE '%quallenwort%'"
                           ).fetchone()[0] == 1
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        con.close()


def test_ohne_ersetzung_kein_neuaufbau(tmp_path: Path, caplog) -> None:
    """Kein Fehlalarm: normales Schreiben darf keine Verbindung verwerfen."""
    db = tmp_path / "m.db"
    st = Store(str(db))
    try:
        st.add("zebrawort-111", source="manual", origin="t/a", scope="t")
        generation = st._generation
        with caplog.at_level(logging.WARNING, logger=LOG):
            st.add("quallenwort-222", source="manual", origin="t/b", scope="t")
            st.search("zebrawort-111", 5)
            _checkpoint(db)
            st.add("drachenwort-333", source="manual", origin="t/c", scope="t")
        assert st._generation == generation
        assert "DB-Datei ersetzt" not in caplog.text
    finally:
        st.close()


def test_leser_sieht_nach_ersetzung_die_neue_datei(tmp_path: Path) -> None:
    """Auch read_only darf nicht ewig auf der alten Inode weiterlesen."""
    db = tmp_path / "m.db"
    alt = Store(str(db))
    try:
        alt.add("alphawort-111", source="manual", origin="t/a", scope="t")
    finally:
        alt.close()

    leser = Store(str(db), read_only=True)
    try:
        assert len(leser.search("alphawort-111", 5)) == 1

        neu_datei = tmp_path / "neu.db"
        neu = Store(str(neu_datei))
        try:
            neu.add("betawort-222", source="manual", origin="t/b", scope="t")
        finally:
            neu.close()
        _checkpoint(neu_datei)
        os.replace(neu_datei, db)

        assert len(leser.search("betawort-222", 5)) == 1
    finally:
        leser.close()


def test_in_memory_wird_uebersprungen() -> None:
    """:memory: hat keine Datei — die Identitaetspruefung darf nicht scheitern."""
    st = Store(":memory:")
    try:
        st.add("speicherprobe-111", source="manual", origin="t/a", scope="t")
        assert len(st.search("speicherprobe-111", 5)) == 1
    finally:
        st.close()
