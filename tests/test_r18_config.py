"""Regressionstests Bug-Hunt Runde 18 — Fixwelle 3+4 (0.1.46).

R18-02: includeSources als YAML-Liste schaltete den Recall still ab.
R18-03: bool ist int (prefetchTokens: true -> 1, minScore: true -> 1.0).
R18-12: Env-Overrides umgingen alle Grenzen.
R18-13: dbPath ohne Benutzbarkeitspruefung (Verzeichnis, relativ, :memory:).
R18-18: Banner-Kurzform sprengte das Budget, prefetchTokens=0 war nicht "aus".
R18-21: _zahl ohne bool-Abweisung, _int_arg nur gegen float, 10**400, unhashbarer Name.
R18-22: toter position-is-None-Zweig.
"""
import sys
import types

import pytest

import __init__ as FM
import store as S


@pytest.fixture()
def config(monkeypatch):
    """Setzt memory.fts5Memory fuer _load_settings, ohne echte config.yaml."""
    def setze(werte):
        pkg = types.ModuleType("hermes_cli")
        mod = types.ModuleType("hermes_cli.config")
        mod.load_config_readonly = lambda: {"memory": {"fts5Memory": werte}}
        pkg.config = mod
        monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
        monkeypatch.setitem(sys.modules, "hermes_cli.config", mod)
    return setze


@pytest.fixture()
def st(tmp_path):
    return S.Store(str(tmp_path / "r18c.db"))


# ------------------------------------------------------------------ R18-02
def test_quellen_liste_normalisiert_liste_und_string():
    assert FM._quellen_liste(["skill", "memory"]) == "skill,memory"
    assert FM._quellen_liste((" skill ", "memory")) == "skill,memory"
    assert FM._quellen_liste("skill, memory") == "skill,memory"
    assert FM._quellen_liste(["'skill'", '"memory"']) == "skill,memory"
    assert FM._quellen_liste("") == ""
    assert FM._quellen_liste(None) == ""
    assert FM._quellen_liste([""]) == ""


def test_include_sources_liste_aus_config(config):
    config({"includeSources": ["skill", "memory"]})
    assert FM._load_settings()["includeSources"] == "skill,memory"


def test_include_sources_liste_im_writer(monkeypatch, tmp_path):
    werte = {}
    mod = types.ModuleType("hermes_cli.config")
    mod.load_config = lambda: {"memory": {"fts5Memory": {}}}
    mod.save_config = lambda cfg: werte.update(cfg)
    pkg = types.ModuleType("hermes_cli")
    pkg.config = mod
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", mod)
    FM.Fts5MemoryProvider().write_config_fields(
        {"includeSources": ["skill", "memory"]}, str(tmp_path))
    assert werte["memory"]["fts5Memory"]["includeSources"] == "skill,memory"


def test_prefetch_heilt_kaputten_include_sources_wert(tmp_path):
    """Ein Altbestand "'['skill', 'memory']'" darf den Recall nicht mehr abschalten."""
    db = str(tmp_path / "p.db")
    st = S.Store(db)
    st.add("Port 8080 im Backend", source="skill", origin="skills/x.md")
    prov = FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": db, "includeSources":
                                  "['skill', 'memory']", "prefetchTokens": 200})
    assert "8080" in prov.prefetch("Port 8080")


# ------------------------------------------------------------------ R18-03
def test_bool_als_zahl_wird_verworfen(config):
    config({"prefetchTokens": True, "minScore": True, "maxHits": True})
    cfg = FM._load_settings()
    assert cfg["prefetchTokens"] == FM.DEFAULTS["prefetchTokens"]
    assert cfg["minScore"] == FM.DEFAULTS["minScore"]
    assert cfg["maxHits"] == FM.DEFAULTS["maxHits"]


def test_zahl_weist_bool_ab():
    with pytest.raises(ValueError):
        FM.Fts5MemoryProvider._zahl("minScore", True)
    with pytest.raises(ValueError):
        FM.Fts5MemoryProvider._ganzzahl("maxHits", True)
    assert FM.Fts5MemoryProvider._zahl("minScore", 0.5) == 0.5


# ------------------------------------------------------------------ R18-12
def test_env_tokens_ausserhalb_der_grenzen(monkeypatch):
    monkeypatch.setenv("FTS5_MEMORY_TOKENS", "-5")
    assert FM._load_settings()["prefetchTokens"] == FM.DEFAULTS["prefetchTokens"]
    monkeypatch.setenv("FTS5_MEMORY_TOKENS", "999999")
    assert FM._load_settings()["prefetchTokens"] == FM.DEFAULTS["prefetchTokens"]
    monkeypatch.setenv("FTS5_MEMORY_TOKENS", "400")
    assert FM._load_settings()["prefetchTokens"] == 400


def test_env_max_hits_ausserhalb_der_grenzen(monkeypatch):
    monkeypatch.setenv("FTS5_MEMORY_MAX_HITS", "999999")
    assert FM._load_settings()["maxHits"] == FM.DEFAULTS["maxHits"]


def test_env_dbpfad_unbenutzbar(monkeypatch):
    monkeypatch.setenv("FTS5_MEMORY_DB", "relativ.db")
    assert FM._load_settings()["dbPath"] == FM.DEFAULTS["dbPath"]
    monkeypatch.setenv("FTS5_MEMORY_DB", "/tmp")
    assert FM._load_settings()["dbPath"] == FM.DEFAULTS["dbPath"]
    monkeypatch.setenv("FTS5_MEMORY_DB", ":memory:")
    assert FM._load_settings()["dbPath"] == FM.DEFAULTS["dbPath"]


# ------------------------------------------------------------------ R18-13
def test_pruefe_dbpfad():
    assert FM._pruefe_dbpfad("~/x.db").endswith("/x.db")
    for schlecht in (":memory:", "relativ.db", "/tmp", "", "   ", 123, None):
        with pytest.raises(ValueError):
            FM._pruefe_dbpfad(schlecht)


def test_dbpath_verzeichnis_im_writer(monkeypatch, tmp_path):
    mod = types.ModuleType("hermes_cli.config")
    mod.load_config = lambda: {"memory": {"fts5Memory": {}}}
    mod.save_config = lambda cfg: None
    pkg = types.ModuleType("hermes_cli")
    pkg.config = mod
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", mod)
    prov = FM.Fts5MemoryProvider()
    for schlecht in ("/tmp", "relativ.db", ":memory:"):
        with pytest.raises(ValueError):
            prov.write_config_fields({"dbPath": schlecht}, str(tmp_path))


def test_dbpath_aus_config_unbenutzbar(config):
    config({"dbPath": "/tmp"})
    assert FM._load_settings()["dbPath"] == FM.DEFAULTS["dbPath"]


# ------------------------------------------------------------------ R18-18
def test_banner_null_ist_aus_und_kurzform_im_budget():
    rahmen = "<fts5-memory>SUCHINDEX-FEHLER: {g} — kaputt.</fts5-memory>"
    kurz = "<fts5-memory>SUCHINDEX-FEHLER</fts5-memory>"
    assert FM.Fts5MemoryProvider._banner(rahmen, "x", 0, kurz) == ""
    assert FM.Fts5MemoryProvider._banner(rahmen, "x", None, kurz) == ""
    for tokens in range(1, 20):
        text = FM.Fts5MemoryProvider._banner(rahmen, "grund " * 50, tokens, kurz)
        assert len(text) <= tokens * 4, (tokens, len(text))


# ------------------------------------------------------------------ R18-21
def test_int_arg_randfaelle():
    from decimal import Decimal
    _ = FM.Fts5MemoryProvider._int_arg
    assert FM.Fts5MemoryProvider._int_arg({"n": 2}, "n", 0) == 2
    assert FM.Fts5MemoryProvider._int_arg({"n": 2.0}, "n", 0) == 2
    assert FM.Fts5MemoryProvider._int_arg({"n": "3"}, "n", 0) == 3
    assert FM.Fts5MemoryProvider._int_arg({"n": Decimal("4")}, "n", 0) == 4
    for schlecht in (2.9, Decimal("2.9"), True, "abc", 10 ** 400):
        with pytest.raises(ValueError):
            FM.Fts5MemoryProvider._int_arg({"n": schlecht}, "n", 0)


def test_unhashbarer_tool_name_ist_ein_fehler():
    """R18-21: eine Liste als tool_name warf TypeError VOR dem try — jetzt sauberes JSON."""
    import json as _json
    prov = FM.Fts5MemoryProvider({**FM.DEFAULTS})
    antwort = prov.handle_tool_call(["fts5_memory_search"], {})
    assert "unbekanntes Tool" in _json.loads(antwort)["error"]


# ------------------------------------------------------------------ R18-22
def test_position_ist_not_null(st):
    """R18-22: position ist NOT NULL DEFAULT 0 — der entfernte is-None-Zweig war tot."""
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        st._connect().execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, position, "
            "content, hash) VALUES('2026-01-01','manual','','','',NULL,'x','h-null')")
