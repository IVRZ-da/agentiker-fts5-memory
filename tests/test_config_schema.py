"""Parity-Tests: deklaratives Dashboard-Schema (config_schema.py) <-> Laufzeit-DEFAULTS.

Hermes' Dashboard-Panel (surface=declared) laden CONFIG_SCHEMA per Pfad aus
config_schema.py; field defaults/keys duerfen nie von DEFAULTS/CONFIG_FELDER
weglaufen. Dazu gehoert get_status_config() fuer ``hermes memory status``.
"""
import importlib.util
import os
import sys
import types

import fts5_memory as plugin
import pytest

PLUGIN_DIR = os.path.dirname(os.path.abspath(plugin.__file__))


def _hermes_root() -> str:
    for kandidat in (os.environ.get("HERMES_AGENT_HOME"),
                     os.path.expanduser("~/.hermes/hermes-agent")):
        if kandidat and os.path.isdir(os.path.join(kandidat, "plugins", "memory")):
            return kandidat
    pytest.fail("Hermes-Quellbaum nicht gefunden (HERMES_AGENT_HOME setzen)")


@pytest.fixture(scope="module")
def schema():
    """CONFIG_SCHEMA so laden, wie Hermes es tut — per Pfad, ohne Paket-Import.

    ``plugins.memory.config_schema`` liegt im Hermes-Quellbaum und ist ein reines
    Datenmodul. Es wird hier direkt von der Platte geladen (mit Stub-Paketen nur in
    sys.modules), damit weder der Hermes-Quellbaum noch plugins.memory/__init__.py
    (haust hermes_cli und agent-Importe) in diesem Prozess ankommen. Sonst waere
    ``agent.memory_provider`` in spaeteren Tests importierbar, obwohl das Plugin
    vorher auf ``object`` zurueckfiel — genau so kippte
    test_runde18::test_r18_erbt_vom_abc.
    """
    root = _hermes_root()
    name = "plugins.memory.config_schema"
    created = []
    modul = sys.modules.get(name)
    if modul is None:
        for pkg_name, pkg_path in (("plugins", os.path.join(root, "plugins")),
                                   ("plugins.memory", os.path.join(root, "plugins", "memory"))):
            if pkg_name not in sys.modules:
                pkg = types.ModuleType(pkg_name)
                pkg.__path__ = [pkg_path]
                pkg.__package__ = pkg_name
                sys.modules[pkg_name] = pkg
                created.append(pkg_name)
        daten_pfad = os.path.join(root, "plugins", "memory", "config_schema.py")
        spec = importlib.util.spec_from_file_location(name, daten_pfad)
        assert spec and spec.loader
        modul = importlib.util.module_from_spec(spec)
        sys.modules[name] = modul
        created.append(name)
        spec.loader.exec_module(modul)
    try:
        pfad = os.path.join(PLUGIN_DIR, "config_schema.py")
        spec = importlib.util.spec_from_file_location(
            "_hermes_memory_config_schema.fts5_memory", pfad)
        assert spec and spec.loader
        plugin_modul = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin_modul)
        yield plugin_modul.CONFIG_SCHEMA
    finally:
        for eintrag in reversed(created):
            sys.modules.pop(eintrag, None)


def test_schema_identity(schema):
    assert schema.name == "fts5_memory"
    assert schema.storage == "provider"
    assert schema.label.strip()


def test_keys_match_defaults_and_config_felder(schema):
    keys = [f.key for f in schema.fields]
    assert len(keys) == len(set(keys)), "doppelter Key im Schema"
    assert set(keys) == set(plugin.DEFAULTS)
    assert set(keys) == set(plugin.CONFIG_FELDER)


def test_defaults_match_runtime_defaults(schema):
    by = {f.key: f for f in schema.fields}
    for key, wert in plugin.DEFAULTS.items():
        feld = by[key]
        if isinstance(wert, bool):
            assert feld.default == str(wert).lower(), (key, feld.default)
        elif isinstance(wert, str) and wert.startswith(os.path.expanduser("~")):
            assert os.path.expanduser(feld.default) == os.path.expanduser(wert), (key, feld.default)
        else:
            assert feld.default == str(wert), (key, feld.default, wert)


def test_kinds_match_runtime_types(schema):
    by = {f.key: f for f in schema.fields}
    for key, wert in plugin.DEFAULTS.items():
        kind = by[key].kind
        if key == "snippetAnchor":
            assert kind == "select", key
        elif isinstance(wert, bool):
            assert kind == "bool", key
        elif isinstance(wert, (int, float)):
            assert kind == "number", key
        else:
            assert kind == "text", key


def test_select_field_has_valid_default_and_options(schema):
    by = {f.key: f for f in schema.fields}
    feld = by["snippetAnchor"]
    optionen = {o.value for o in feld.options}
    assert optionen == {"coverage", "seltenheit"}
    assert feld.default in optionen
    assert all(o.label for o in feld.options)


def test_every_field_has_label_and_description(schema):
    for feld in schema.fields:
        assert feld.label.strip(), feld.key
        assert feld.description.strip(), feld.key


def test_legacy_get_config_schema_agrees(schema):
    legacy = {e["key"]: e for e in plugin.Fts5MemoryProvider(dict(plugin.DEFAULTS)).get_config_schema()}
    assert set(legacy) == {f.key for f in schema.fields}
    for feld in schema.fields:
        assert legacy[feld.key]["default"] == plugin.DEFAULTS[feld.key]


# ---------------------------------------------------------------- get_status_config

def test_status_config_zeigt_effektive_werte():
    settings = dict(plugin.DEFAULTS)
    settings["prefetchTokens"] = 123
    prov = plugin.Fts5MemoryProvider(settings)
    anzeige = prov.get_status_config(None)
    assert set(plugin.DEFAULTS) <= set(anzeige)
    assert anzeige["prefetchTokens"] == 123
    assert anzeige["maxHits"] == plugin.DEFAULTS["maxHits"]
    assert "ausConfig" not in anzeige
    assert "configFehler" not in anzeige


def test_status_config_markiert_keys_aus_config():
    prov = plugin.Fts5MemoryProvider(dict(plugin.DEFAULTS))
    anzeige = prov.get_status_config({"maxHits": 7, "queryLog": False})
    assert anzeige["ausConfig"] == "maxHits, queryLog"
    # unbekannte Keys in der Konfig werden nicht als "ausConfig" gemeldet
    anzeige2 = prov.get_status_config({"gibtEsNicht": 1})
    assert "ausConfig" not in anzeige2


def test_status_config_meldet_config_fehler(monkeypatch):
    monkeypatch.setattr(plugin, "_CONFIG_FEHLER", "OSError: kaputt")
    prov = plugin.Fts5MemoryProvider(dict(plugin.DEFAULTS))
    assert prov.get_status_config({})["configFehler"] == "OSError: kaputt"


def test_default_maxHits_ist_fuenf_seit_01167():
    # 0.1.67 (Welle A): maxHits 4 -> 5 bei snippetChars 250, Messung in MEASUREMENT.md.
    assert plugin.DEFAULTS["maxHits"] == 5
    assert plugin.DEFAULTS["snippetChars"] == 250
    prov = plugin.Fts5MemoryProvider(dict(plugin.DEFAULTS))
    assert prov.get_status_config(None)["maxHits"] == 5
