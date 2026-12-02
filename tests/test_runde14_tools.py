"""Runde 14, Welle 3: Kontext-Nachbarn und Konflikt-Inventur.

R14-08: ``context`` lieferte fuer Sammeltopf-Origins (tool, memory-tool) x-beliebige
fremde Fakten als "Nachbarn". R14-09: die Inventur zaehlte geschlossene Fassungen
als gueltig mit.
"""
import json
import pathlib
import subprocess
import sys

from fts5_memory import DEFAULTS, Fts5MemoryProvider
from fts5_memory.store import Store

PLUGIN = pathlib.Path(__file__).resolve().parent.parent


def _prov(db):
    return Fts5MemoryProvider({**DEFAULTS, "dbPath": db, "queryLog": False})


# ------------------------------------------------- R14-08: keine falschen Nachbarn
def test_r14_08_sammeltopf_liefert_keine_nachbarn(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    infra = st.add("INFRA Port 8080 laeuft", origin="tool")
    st.add("SHOP Port 3002 laeuft", origin="tool")
    st.add("CRON Port 993 laeuft", origin="tool")
    st.close()

    p = _prov(db)
    try:
        out = json.loads(p.handle_tool_call("fts5_memory_context", {"id": infra}))
    finally:
        p.shutdown()
    assert out["neighbors"] == [], "fremde Fakten als Nachbarn ausgeliefert"
    assert "Sammeltopf" in out.get("note", ""), "leere Liste ohne Erklaerung"


def test_r14_08_dokument_liefert_weiterhin_nachbarn(tmp_path):
    """Die Korrektur darf echte Dokument-Nachbarn nicht abschaffen."""
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.replace_origins({"skills/x/SKILL.md": [
        {"content": "CHUNK-EINS steht hier", "origin": "skills/x/SKILL.md"},
        {"content": "CHUNK-ZWEI steht danach", "origin": "skills/x/SKILL.md"},
    ]})
    erste = st._connect().execute(
        "SELECT id FROM entries WHERE origin='skills/x/SKILL.md' "
        "ORDER BY position, id LIMIT 1").fetchone()[0]
    st.close()

    p = _prov(db)
    try:
        out = json.loads(p.handle_tool_call("fts5_memory_context", {"id": erste}))
    finally:
        p.shutdown()
    assert len(out["neighbors"]) == 1, "echter Dokument-Nachbar fehlt"
    assert "CHUNK-ZWEI" in out["neighbors"][0]["content"]
    assert "note" not in out


def test_r14_08_einzelchunk_ohne_note(tmp_path):
    """Ein kurzes Dokument ohne Nachbarn ist kein Sammeltopf — und sagt das nicht."""
    db = str(tmp_path / "m.db")
    st = Store(db)
    nur = st.add("EINZEL-FAKT in kurzer Datei", origin="datei/kurz.md")
    st.close()
    p = _prov(db)
    try:
        out = json.loads(p.handle_tool_call("fts5_memory_context", {"id": nur}))
    finally:
        p.shutdown()
    assert out["neighbors"] == []
    assert "note" not in out, "kurze Datei wurde als Sammeltopf bezeichnet"


# ------------------------------------ R14-09: Inventur zaehlt nur gueltige Zeilen
def test_r14_09_inventur_ignoriert_geschlossene_fassungen(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.add("Dienst laeuft auf Port 3002", origin="datei/a.md")
    st.add("Dienst laeuft auf Port 9999", origin="datei/b.md")
    # b.md wird neu geschrieben -> die 9999-Zeile ist geschlossen
    st.replace_origins({"datei/b.md": [
        {"content": "Dienst laeuft ohne Portangabe", "origin": "datei/b.md"}]})
    st.close()

    ziel = tmp_path / "inv.json"
    lauf = subprocess.run(
        [sys.executable, str(PLUGIN / "tools" / "konflikt_inventur.py"),
         "--db", db, "--json", str(ziel), "--min-chunks", "1"],
        capture_output=True, text=True)
    assert lauf.returncode == 0, lauf.stderr
    daten = json.loads(ziel.read_text(encoding="utf-8"))

    assert daten["entries"] == 2, "Inventur zaehlt die geschlossene Fassung mit"
    werte = {b["wert"] for k in daten["port_konflikte"] for b in k["beispiele"]}
    assert "9999" not in werte, "geschlossene Fassung erzeugt einen Port-Konflikt"
