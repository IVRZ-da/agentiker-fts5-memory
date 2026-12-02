"""Runde 15: zwei Befunde der Tool-Oberflaeche.

R15-01 — `readOnly` fehlte in DEFAULTS, `_load_settings` verwarf den Key deshalb still:
          die Option war ueber config.yaml nicht erreichbar, der Provider oeffnete immer RW.
R15-02 — `stats()['by_skill']`/`['by_scope']` sind auf 15 gekappt; ohne Gesamtzahl las
          verify.sh daraus "Skills: 15" (live 174) und ein halb importierter Bestand sah
          wie ein vollstaendiger aus.
"""
import json
import sys
import types

import pytest
from fts5_memory import DEFAULTS, Fts5MemoryProvider, _load_settings
from fts5_memory.store import Store


# --------------------------------------------------------------- R15-01: readOnly
def test_r15_01_readonly_steht_in_defaults():
    assert "readOnly" in DEFAULTS, "ohne DEFAULTS-Eintrag verwirft _load_settings den Key"
    assert DEFAULTS["readOnly"] is False


@pytest.fixture
def config(monkeypatch):
    """_load_settings mit einer gefakten config.yaml fuettern (ohne hermes_yaml)."""
    zustand = {"section": {}}
    fake = types.ModuleType("hermes_cli.config")
    fake.load_config_readonly = lambda: {"memory": {"fts5Memory": zustand["section"]}}
    pkg = types.ModuleType("hermes_cli")
    pkg.config = fake
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake)

    def setze(**section):
        zustand["section"] = section
        return _load_settings()

    return setze


def test_r15_01_readonly_aus_config_wird_gelesen(config):
    assert config(readOnly=True)["readOnly"] is True


def test_r15_01_readonly_string_false_bleibt_false(config):
    # YAML liefert echte Bools; ein handgeschriebener String ist trotzdem als solcher gemeint.
    assert config(readOnly="false")["readOnly"] is False
    assert config(readOnly="no")["readOnly"] is False
    assert config(readOnly="yes")["readOnly"] is True


def test_r15_01_ohne_angabe_bleibt_rw(config):
    assert config()["readOnly"] is False


def test_r15_01_provider_mit_readonly_schreibt_nicht(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.add("FAKTX bleibt liegen", origin="datei/a.md")
    st.close()

    p = Fts5MemoryProvider({**DEFAULTS, "dbPath": db, "queryLog": False, "readOnly": True})
    try:
        treffer = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "FAKTX"}))
        assert treffer["results"], "auch eine lesende Instanz muss Treffer liefern"
        roh = p.handle_tool_call("fts5_memory_add", {"content": "darf nicht"})
    finally:
        p.shutdown()
    assert "readonly" in roh.lower(), roh
    st = Store(db)
    try:
        assert not st.search("darf nicht"), "readOnly hat trotzdem geschrieben"
    finally:
        st.close()


# ------------------------------------------------- R15-02: Gesamtzahlen in stats()
def _full(st, n):
    for i in range(n):
        st.add(f"FAKT{i} Inhalt fuer Eintrag {i}", origin=f"datei/{i}.md",
               scope=f"scope{i:03d}", skill=f"skill{i:03d}")


def test_r15_02_stats_nennen_die_gesamtzahl_der_skills(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        _full(st, 20)
        stats = st.stats()
    finally:
        st.close()
    assert len(stats["by_skill"]) == 15, "Vorbedingung: die Liste ist gekappt"
    assert stats["skills_gesamt"] == 20
    assert stats["scopes_gesamt"] == 20


def test_r15_02_gesamtzahlen_zaehlen_nur_gueltige_zeilen(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        _full(st, 3)
        vorher = st.stats()
        # Die Datei verschwindet aus dem Bestand: ihre Zeile wird geschlossen.
        st.replace_origins({"datei/0.md": [{"content": "ANDERS Inhalt", "position": 0}]})
        nachher = st.stats()
    finally:
        st.close()
    assert nachher["superseded"] == vorher["superseded"] + 1
    assert nachher["skills_gesamt"] == vorher["skills_gesamt"] - 1, \
        "eine geschlossene Fassung darf die Gesamtzahl nicht mehr zaehlen"


def test_r15_02_leere_skills_zaehlen_nicht(tmp_path):
    st = Store(str(tmp_path / "m.db"))
    try:
        st.add("OHNE Skill", origin="datei/ohne.md", scope="")
        st.add("MIT Skill", origin="datei/mit.md", scope="stark", skill="stark")
        stats = st.stats()
    finally:
        st.close()
    assert stats["skills_gesamt"] == 1
    assert stats["scopes_gesamt"] == 1
    assert "" not in stats["by_skill"]


def test_r15_02_stats_bleiben_im_tool_budget(tmp_path):
    """Die Gesamtzahlen duerfen die Ausgabe nicht aufblaehen (je ein int)."""
    st = Store(str(tmp_path / "m.db"))
    try:
        _full(st, 40)
        st.close()
        p = Fts5MemoryProvider({**DEFAULTS, "dbPath": str(tmp_path / "m.db"), "queryLog": False})
        try:
            roh = p.handle_tool_call("fts5_memory_stats", {})
        finally:
            p.shutdown()
    finally:
        pass
    daten = json.loads(roh)
    assert daten["skills_gesamt"] == 40
    assert len(roh) < 6000, len(roh)


def test_r15_02_verify_sh_zeigt_die_gesamtzahl():
    """verify.sh darf `len(by_skill)` nicht mehr als Bestand ausgeben."""
    from pathlib import Path

    skript = (Path(__file__).resolve().parent.parent / "verify.sh").read_text()
    assert "skills_gesamt" in skript
    # Der Fallback (alte DB ohne die neuen Felder) ist erlaubt, die reine Laenge nicht:
    assert "Skills       : {len(stats['by_skill'])}" not in skript
