"""Versions-Gleichheit: plugin.yaml, PLUGIN_VERSION und CHANGELOG-Kopf muessen uebereinstimmen.

Der Pre-Commit-Hook prueft den Abgleich nur grob; dieser Test haelt ihn dauerhaft fest.
"""
import os
import re

import fts5_memory as plugin

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _lies(name: str) -> str:
    with open(os.path.join(PLUGIN_DIR, name), encoding="utf-8") as fh:
        return fh.read()


def test_version_sync_plugin_yaml_runtime_changelog():
    yaml_match = re.search(r"^version:\s*(\S+)", _lies("plugin.yaml"), re.M)
    changelog_match = re.search(r"^## \[([0-9.]+)\]", _lies("CHANGELOG.md"), re.M)
    assert yaml_match is not None, "plugin.yaml ohne version-Zeile"
    assert changelog_match is not None, "CHANGELOG ohne Versions-Kopf"
    yaml_version = yaml_match.group(1)
    changelog_version = changelog_match.group(1)
    assert yaml_version == plugin.PLUGIN_VERSION, (
        f"plugin.yaml {yaml_version} != PLUGIN_VERSION {plugin.PLUGIN_VERSION}")
    assert changelog_version == plugin.PLUGIN_VERSION, (
        f"CHANGELOG {changelog_version} != PLUGIN_VERSION {plugin.PLUGIN_VERSION}")
    pyproject_match = re.search(r'^version\s*=\s*"([0-9.]+)"', _lies("pyproject.toml"), re.M)
    assert pyproject_match is not None, "pyproject.toml ohne version"
    assert pyproject_match.group(1) == plugin.PLUGIN_VERSION, (
        f"pyproject.toml {pyproject_match.group(1)} != PLUGIN_VERSION {plugin.PLUGIN_VERSION}")


def test_identity_signature_nennt_dieselbe_version():
    sig = plugin.Fts5MemoryProvider(plugin.DEFAULTS).identity_signature()
    assert sig["version"] == plugin.PLUGIN_VERSION
