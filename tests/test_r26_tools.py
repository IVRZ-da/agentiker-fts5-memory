"""R26-B9/B10/B11/B13/B14: Werkzeuge und Texterkennung.

B9  cp1252-Dateien wurden als latin-1 gelesen (€/„/" wurden Steuerzeichen).
B10 `relink_superseded --apply` meldete Exit 0, wenn nur Kettenenden offen waren.
B11 `gate_messung.py` ohne DB -> Traceback + Exit 1 statt Exit 2.
B13 `miss_report.py` existiert nicht mehr (Befund gegenstandslos).
B14 `konflikt_inventur.py` Exit 1 statt 2.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from fts5_memory.importer import _lies  # noqa: E402


def test_cp1252_wird_korrekt_gelesen(tmp_path: Path) -> None:
    datei = tmp_path / "windows.md"
    datei.write_bytes("12€ „Angebot“".encode("cp1252"))
    text = _lies(str(datei))
    assert "€" in text and "„" in text and "“" in text, repr(text)
    assert "\x80" not in text and "\x93" not in text


def test_utf8_bleibt_unveraendert(tmp_path: Path) -> None:
    datei = tmp_path / "utf8.md"
    datei.write_text("Preis 12€ für Größe", encoding="utf-8")
    assert _lies(str(datei)) == "Preis 12€ für Größe"


def test_konflikt_inventur_ohne_db_exit_2(monkeypatch, capsys) -> None:
    import konflikt_inventur

    monkeypatch.setattr(sys, "argv", ["konflikt_inventur", "--db", "/nicht/vorhanden.db"])
    assert konflikt_inventur.main() == 2
    assert "keine DB" in capsys.readouterr().err


def test_gate_messung_ohne_db_exit_2(tmp_path: Path, monkeypatch, capsys) -> None:
    import gate_messung

    gold = tmp_path / "questions.json"
    gold.write_text('{"questions": []}', encoding="utf-8")
    monkeypatch.setattr(gate_messung, "GOLD", str(gold))
    monkeypatch.setattr(sys, "argv", ["gate_messung", "--db", "/nicht/vorhanden.db"])
    assert gate_messung.main() == 2
    assert "DB fehlt" in capsys.readouterr().err


def test_relink_meldet_offene_kettenenden(tmp_path: Path, monkeypatch, capsys) -> None:
    import relink_superseded

    db = tmp_path / "r.db"
    db.write_bytes(b"")
    monkeypatch.setattr(sys, "argv", ["relink_superseded", "--apply", "--db", str(db)])
    monkeypatch.setattr(relink_superseded, "backup", lambda pfad: "backup-egal")
    monkeypatch.setattr(relink_superseded, "Store",
                        lambda pfad: _FakeStore({"geprueft": 0, "tot": 0, "fremde_pos": 0,
                                                 "kette": 2, "nicht_angefasst": 2,
                                                 "geaendert": 0}))
    assert relink_superseded.main() == 1
    assert "offen geblieben" in capsys.readouterr().out


class _FakeStore:
    def __init__(self, befund):
        self._befund = befund

    def relink_superseded(self, **kwargs):
        return dict(self._befund)

    def close(self):
        pass


def _kleine_db(tmp_path: Path):
    from store import Store
    db = tmp_path / "happy.db"
    st = Store(str(db))
    try:
        st.add("Der Dienst hoert auf Port 8081 im Betrieb", source="manual",
               origin="dienste/a.md", scope="t")
        st.add("PostgreSQL laeuft auf Port 5432 im Betrieb", source="manual",
               origin="dienste/b.md", scope="t")
    finally:
        st.close()
    return db


def test_konflikt_inventur_happy_path(tmp_path: Path, monkeypatch, capsys) -> None:
    """Deckt den Auswertepfad des Werkzeugs ab (Coverage-Gate)."""
    import konflikt_inventur

    db = _kleine_db(tmp_path)
    monkeypatch.setattr(sys, "argv", ["konflikt_inventur", "--db", str(db)])
    assert konflikt_inventur.main() == 0
    assert "Port-Konflikte" in capsys.readouterr().out


def test_gate_messung_happy_path(tmp_path: Path, monkeypatch, capsys) -> None:
    """Leere Gold-Datei: der Lauf muss sauber durchlaufen und 0 zurueckgeben."""
    import gate_messung

    gold = tmp_path / "questions.json"
    gold.write_text('{"questions": []}', encoding="utf-8")
    monkeypatch.setattr(gate_messung, "GOLD", str(gold))
    db = _kleine_db(tmp_path)
    monkeypatch.setattr(sys, "argv", ["gate_messung", "--db", str(db)])
    assert gate_messung.main() == 0
