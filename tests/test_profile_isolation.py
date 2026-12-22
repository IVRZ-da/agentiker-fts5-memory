"""Profil-Isolation sichtbar machen: README-Vertrag + Warnung bei geteilter DB.

Default profileIsolation=false: nicht-Default-Profile zeigen still auf die gemeinsame
Store-Datei (Skills und Fakten aller Profile). Seit 0.1.63 loggt der Provider dafuer
eine Warnung (einmal pro Profil-Home), mit Isolation bleibt sie aus.
"""
import logging
import os

import fts5_memory as plugin


def _prov(tmp_path, **extra):
    settings = dict(plugin.DEFAULTS)
    settings["dbPath"] = str(tmp_path / "shared.db")
    settings.update(extra)
    return plugin.Fts5MemoryProvider(settings)


def _isolation_warnungen(caplog):
    return [r for r in caplog.records
            if r.levelno >= logging.WARNING and "profileIsolation" in r.getMessage()]


def test_warnung_bei_profil_ohne_isolation(tmp_path, caplog):
    prov = _prov(tmp_path)
    try:
        with caplog.at_level(logging.WARNING):
            prov.initialize("s1", hermes_home=str(tmp_path / "profiles" / "benchmark"))
        treffer = _isolation_warnungen(caplog)
        assert len(treffer) == 1
        text = treffer[0].getMessage()
        assert "profileIsolation" in text and "gemeinsame" in text
        assert str(tmp_path / "profiles" / "benchmark") in text
        assert os.path.basename(str(tmp_path / "shared.db")) in text
    finally:
        prov.shutdown()


def test_warnung_nur_einmal_pro_profil_home(tmp_path, caplog):
    prov = _prov(tmp_path)
    try:
        home = str(tmp_path / "profiles" / "benchmark")
        with caplog.at_level(logging.WARNING):
            prov.initialize("s1", hermes_home=home)
            prov._bind_profile(home)
            prov._bind_profile(home)
        assert len(_isolation_warnungen(caplog)) == 1
        with caplog.at_level(logging.WARNING):
            prov._bind_profile(str(tmp_path / "profiles" / "andere"))
        assert len(_isolation_warnungen(caplog)) == 2
    finally:
        prov.shutdown()


def test_keine_warnung_fuer_default_home(tmp_path, caplog, monkeypatch):
    default_db = str(tmp_path / "heim" / "fts5_memory" / "memory.db")
    monkeypatch.setattr(plugin, "DEFAULT_DB", default_db)
    prov = _prov(tmp_path, dbPath=default_db)
    try:
        with caplog.at_level(logging.WARNING):
            prov.initialize("s1", hermes_home=str(tmp_path / "heim"))
        assert _isolation_warnungen(caplog) == []
    finally:
        prov.shutdown()


def test_keine_warnung_ohne_hermes_home(tmp_path, caplog):
    prov = _prov(tmp_path)
    try:
        with caplog.at_level(logging.WARNING):
            prov.initialize("s1")
        assert _isolation_warnungen(caplog) == []
    finally:
        prov.shutdown()


def test_keine_warnung_mit_isolation(tmp_path, caplog, monkeypatch):
    default_db = str(tmp_path / "heim" / "fts5_memory" / "memory.db")
    monkeypatch.setattr(plugin, "DEFAULT_DB", default_db)
    prov = _prov(tmp_path, dbPath=default_db, profileIsolation=True)
    home = str(tmp_path / "profiles" / "benchmark")
    try:
        with caplog.at_level(logging.WARNING):
            prov.initialize("s1", hermes_home=home)
        assert _isolation_warnungen(caplog) == []
        assert prov._settings["dbPath"] == os.path.join(home, "fts5_memory", "memory.db")
    finally:
        prov.shutdown()


def test_lesefunktion_der_warnung_bleibt_seiteneffektfrei(tmp_path):
    """``_warn_shared_profile`` legt nichts an und schreibt nicht."""
    prov = _prov(tmp_path)
    try:
        vorher = sorted(os.listdir(tmp_path))
        prov._warn_shared_profile(str(tmp_path / "profiles" / "x"))
        assert sorted(os.listdir(tmp_path)) == vorher
    finally:
        prov.shutdown()
