"""Runde 18: ABC-Vertrag und Setup-UI (R16-18).

Vorher erbte Fts5MemoryProvider von object: der allgemeine PluginContext verwarf die
Registrierung, `hermes memory setup` und das Dashboard sahen keine Felder.
"""
from __future__ import annotations

import sys

import pytest
from fts5_memory import CONFIG_FELDER, DEFAULTS, Fts5MemoryProvider

ERLAUBTE_TYPEN = {"text", "integer", "number", "boolean"}


def _prov():
    return Fts5MemoryProvider({**DEFAULTS, "dbPath": ":memory:"})


def test_r18_erbt_vom_abc():
    abc = pytest.importorskip(
        "agent.memory_provider",
        reason="agent-Paket nur im Hermes-Interpreter vorhanden; der Hook laeuft standalone")
    assert issubclass(Fts5MemoryProvider, abc.MemoryProvider)
    p = _prov()
    try:
        assert isinstance(p, abc.MemoryProvider)
        # Die eigenen Methoden ersetzen die Defaults des ABC.
        assert Fts5MemoryProvider.get_config_schema is not abc.MemoryProvider.get_config_schema
    finally:
        p.shutdown()


def test_r18_schema_deckt_alle_defaults_ab():
    p = _prov()
    try:
        schema = p.get_config_schema()
    finally:
        p.shutdown()
    keys = {f["key"] for f in schema}
    assert keys == set(DEFAULTS), f"Schema und DEFAULTS laufen auseinander: {keys ^ set(DEFAULTS)}"
    assert len(CONFIG_FELDER) == len(DEFAULTS), "CONFIG_FELDER hat eine Luecke"


def test_r18_schema_felder_sind_wohlgeformt():
    p = _prov()
    try:
        schema = p.get_config_schema()
    finally:
        p.shutdown()
    for feld in schema:
        assert feld["type"] in ERLAUBTE_TYPEN, feld
        assert isinstance(feld["description"], str) and feld["description"].strip()
        assert "default" in feld
    prefetch = next(f for f in schema if f["key"] == "prefetchTokens")
    assert prefetch["minimum"] == 0 and prefetch["maximum"] == 4000 and prefetch["step"] == 50


def test_r18_read_config_fields_liefert_werte_und_platzhalter():
    p = _prov()
    try:
        aus = p.read_config_fields("/home/jo/.hermes")
    finally:
        p.shutdown()
    # R21-34: values enthaelt nur explizit gespeicherte Keys (Vertrag: fehlend = unset);
    # die effektiven Werte stehen in placeholders, dbPath immer.
    assert set(aus["values"]) <= set(DEFAULTS)
    assert aus["placeholders"]["dbPath"]
    assert set(aus["placeholders"]) | set(aus["values"]) >= set(DEFAULTS) - {"dbPath"}


def _fake_config(monkeypatch, loader):
    """Ersetzt hermes_cli.config (im Test-Interpreter fehlt hermes_yaml) und sammelt
    den gespeicherten Stand."""
    import types

    gespeichert: dict = {}
    fake = types.ModuleType("hermes_cli.config")
    fake.load_config = loader
    fake.save_config = lambda cfg, **kw: gespeichert.update(cfg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake)
    return gespeichert


def test_r18_write_config_fields_typisiert_und_loescht(monkeypatch, tmp_path):
    gespeichert = _fake_config(
        monkeypatch, lambda: {"memory": {"fts5Memory": {"maxHits": 4, "enabled": True}}})

    p = _prov()
    try:
        p.write_config_fields({"readOnly": "true", "prefetchTokens": "500",
                               "maxHits": None, "includeSources": "skill"}, str(tmp_path))
    finally:
        p.shutdown()
    abschnitt = gespeichert["memory"]["fts5Memory"]
    assert abschnitt["readOnly"] is True          # String -> bool
    assert abschnitt["prefetchTokens"] == 500     # String -> int
    assert "maxHits" not in abschnitt             # None loescht
    assert abschnitt["includeSources"] == "skill"
    assert abschnitt["enabled"] is True           # Bestand bleibt


def test_r18_write_config_fields_weist_muell_ab(monkeypatch, tmp_path):
    _fake_config(monkeypatch, lambda: {})
    p = _prov()
    try:
        for werte in ({"gibtsnicht": 1}, {"prefetchTokens": "viele"},
                      {"readOnly": "vielleicht"}, {"minScore": "hoch"}):
            with pytest.raises(ValueError):
                p.write_config_fields(werte, str(tmp_path))
    finally:
        p.shutdown()


def test_r18_save_config_delegiert(monkeypatch, tmp_path):
    p = _prov()
    gerufen: list = []
    try:
        monkeypatch.setattr(p, "write_config_fields",
                            lambda values, home: gerufen.append((values, home)))
        p.save_config({"maxHits": 6}, str(tmp_path))
    finally:
        p.shutdown()
    assert gerufen == [({"maxHits": 6}, str(tmp_path))]
