"""Checkpoint API v2: on_pre_compress schreibt durabel und wirft bei Fehlern.

Hermes reicht v2-Providern die normalisierten evidence_messages (nur user/assistant-
Prosa) und setzt mit compression.checkpoint_required ``require_checkpoint=True``:
jeder Fehler muss werfen, damit der Host das unkomprimierte Transcript behaelt.
"""
import inspect
import sqlite3
import sys
import types

import fts5_memory as plugin
import pytest


def _prov(tmp_path, **extra):
    settings = dict(plugin.DEFAULTS)
    settings["dbPath"] = str(tmp_path / "cp.db")
    settings.update(extra)
    p = plugin.Fts5MemoryProvider(settings)
    p.initialize("cp-session")
    return p


MSG = [{"role": "user",
        "content": "dovecot.service auf Port 8891, Config /etc/dovecot/dovecot.conf"}]


def test_klassenversion_ist_2():
    assert plugin.Fts5MemoryProvider.pre_compress_checkpoint_api_version == 2


def test_signatur_nimmt_require_checkpoint():
    sig = inspect.signature(plugin.Fts5MemoryProvider.on_pre_compress)
    assert "require_checkpoint" in sig.parameters
    assert sig.parameters["require_checkpoint"].kind is inspect.Parameter.KEYWORD_ONLY
    assert any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def test_require_checkpoint_schreibt_durabel(tmp_path):
    prov = _prov(tmp_path)
    try:
        assert prov.on_pre_compress(MSG, require_checkpoint=True) == ""
        # sofort (ohne shutdown/Flush) nachschlagbar
        treffer = prov._store_instance().search("dovecot.service")
        assert treffer and treffer[0]["origin"] == "session:cp-session"
        assert "8891" in treffer[0]["content"]
    finally:
        prov.shutdown()


def test_fehler_wird_geworfen_auch_ohne_require(tmp_path, monkeypatch):
    prov = _prov(tmp_path)
    try:
        def kaputt(*a, **k):
            raise sqlite3.OperationalError("attempt to write a readonly database")

        monkeypatch.setattr(prov._store_instance(), "add", kaputt)
        with pytest.raises(sqlite3.OperationalError):
            prov.on_pre_compress(MSG, require_checkpoint=True)
        # v2 heisst: ein Rueckgabewert "" garantiert den Schreibvorgang.
        with pytest.raises(sqlite3.OperationalError):
            prov.on_pre_compress(MSG)
    finally:
        prov.shutdown()


def test_readonly_store_wirft_bei_required_checkpoint(tmp_path):
    prov = _prov(tmp_path)
    try:
        prov._store_instance().add("seed", source="manual", scope="x", origin="seed")
    finally:
        prov.shutdown()
    ro = plugin.Fts5MemoryProvider(dict(plugin.DEFAULTS, dbPath=str(tmp_path / "cp.db"),
                                        readOnly=True))
    ro.initialize("cp-session")
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.on_pre_compress(MSG, require_checkpoint=True)
    finally:
        ro.shutdown()


def test_evidence_messages_form(tmp_path):
    prov = _prov(tmp_path)
    try:
        evidence = [{"role": "user",
                     "content": [{"type": "text", "text": "nginx.service auf Port 8443"}]}]
        assert prov.on_pre_compress(evidence, require_checkpoint=True) == ""
        assert prov._store_instance().search("nginx.service")
    finally:
        prov.shutdown()


def test_ohne_bezeichner_kein_schreibvorgang(tmp_path):
    prov = _prov(tmp_path)
    try:
        assert prov.on_pre_compress([{"role": "user", "content": "nur prose, keine fakten"}],
                                    require_checkpoint=True) == ""
        assert prov._store_instance().stats()["entries"] == 0
    finally:
        prov.shutdown()


def _fake_gate(monkeypatch, tmp_path):
    pkg = types.ModuleType("tools")
    wa = types.ModuleType("tools.write_approval")
    setattr(wa, "MEMORY", "memory")
    setattr(wa, "write_approval_enabled", lambda subsystem: True)
    setattr(pkg, "write_approval", wa)
    monkeypatch.setitem(sys.modules, "tools", pkg)
    monkeypatch.setitem(sys.modules, "tools.write_approval", wa)
    pending = tmp_path / "pending"
    monkeypatch.setattr(plugin, "_pending_dir", lambda: str(pending))
    return pending


def test_mit_write_approval_gestaged_statt_geschrieben(tmp_path, monkeypatch):
    pending = _fake_gate(monkeypatch, tmp_path)
    prov = _prov(tmp_path)
    try:
        assert prov.on_pre_compress(MSG, require_checkpoint=True) == ""
        assert prov._store_instance().stats()["entries"] == 0
        assert len(list(pending.glob("*.json"))) == 1
    finally:
        prov.shutdown()


def test_require_checkpoint_und_staging_fehler_wirft(tmp_path, monkeypatch):
    _fake_gate(monkeypatch, tmp_path)
    prov = _prov(tmp_path)
    try:
        def kaputt(*a, **k):
            raise OSError("Platte voll")

        monkeypatch.setattr(plugin, "_pending_write", kaputt)
        with pytest.raises(RuntimeError):
            prov.on_pre_compress(MSG, require_checkpoint=True)
        assert prov.on_pre_compress(MSG) == ""
        assert prov._store_instance().stats()["entries"] == 0
    finally:
        prov.shutdown()
