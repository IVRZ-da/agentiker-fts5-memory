"""Fixwelle Runde 21, Welle 6 — Tool-/Config-Schicht (__init__.py)."""
import json

import pytest
from fts5_memory import CONFIG_FELDER, DEFAULTS, Fts5MemoryProvider, _pruefe_dbpfad


def _prov(tmp_path, **extra):
    einstellungen = {**DEFAULTS, "dbPath": str(tmp_path / "memory.db"), **extra}
    return Fts5MemoryProvider(einstellungen)


# ---------------------------------------------------------------- R21-27
def test_r21_27_snippet_schalter_sind_konfigurierbar():
    """snippetAnchor und answerTypeAnchor stehen in DEFAULTS und im Schema (R21-27)."""
    for key in ("snippetAnchor", "answerTypeAnchor"):
        assert key in DEFAULTS, f"{key} fehlt in DEFAULTS"
        assert key in CONFIG_FELDER, f"{key} fehlt in CONFIG_FELDER"
    prov = Fts5MemoryProvider({**DEFAULTS})
    try:
        keys = {f["key"] for f in prov.get_config_schema()}
    finally:
        prov.shutdown()
    assert {"snippetAnchor", "answerTypeAnchor"} <= keys


# ---------------------------------------------------------------- R21-28
def test_r21_28_read_only_ohne_datei_ist_nicht_verfuegbar(tmp_path):
    """is_available() prueft bei readOnly wirklich lesend (R21-28)."""
    prov = _prov(tmp_path, readOnly=True, enabled=True)   # Datei existiert nicht
    try:
        assert prov.is_available() is False
        # R22-B1: der Grund nennt jetzt den Pfad ("keine Datei") statt nur den SQLite-Text.
        grund = prov.unavailable_reason()
        assert ("OperationalError" in grund or "unable to open" in grund.lower()
                or "keine Datei" in grund), grund
    finally:
        prov.shutdown()


# ---------------------------------------------------------------- R21-29
def test_r21_29_nicht_string_argumente_werden_abgewiesen(tmp_path):
    """scope/skill/source als Liste landen nicht als Repr im Index (R21-29)."""
    prov = _prov(tmp_path)
    try:
        roh = prov.handle_tool_call("fts5_memory_add",
                                    {"content": "fakt mit liste", "scope": ["a", "b"]})
        assert "error" in json.loads(roh)
        assert prov._store_instance().stats()["entries"] == 0

        roh = prov.handle_tool_call("fts5_memory_search", {"query": "langer text",
                                                           "scope": {"k": "v"}})
        assert "error" in json.loads(roh)
    finally:
        prov.shutdown()


# ---------------------------------------------------------------- R21-30
def test_r21_30_quellenfilter_ignoriert_grossschreibung(tmp_path):
    """source='Skill' bleibt mit includeSources='skill' sichtbar (R21-30)."""
    prov = _prov(tmp_path, includeSources="skill", queryLog=False)
    try:
        store = prov._store_instance()
        store.add("sichtbarer fakt mit quellenfilter", source="Skill", origin="tool")
        block = prov.prefetch("Quellenfilter")
        assert "sichtbarer fakt" in block, f"Treffer fehlt im Kontext: {block[:200]!r}"
    finally:
        prov.shutdown()


# ---------------------------------------------------------------- R21-31
def test_r21_31_dbpfad_mit_lone_surrogat_wird_abgelehnt():
    """Undekodierbare Bytes im dbPath brechen sonst den Transport (R21-31)."""
    kaputt = "/tmp/x\udcff/memory.db"
    with pytest.raises(ValueError):
        _pruefe_dbpfad(kaputt)


# ---------------------------------------------------------------- R21-32
def test_r21_32_schreib_hooks_sind_ausserhalb_des_primaerkontexts_stumm(tmp_path):
    """agent_context='cron' verhindert Schreibzugriffe der Hooks (R21-32)."""
    prov = _prov(tmp_path)
    try:
        prov.initialize("sess-1", hermes_home=str(tmp_path), agent_context="cron")
        prov.on_session_end([{"role": "user", "content": "Port 8080 und Unit foo.service"}])
        assert prov._store_instance().stats()["entries"] == 0

        prov.initialize("sess-1", hermes_home=str(tmp_path), agent_context="primary")
        prov.on_session_end([{"role": "user", "content": "Port 8080 und Unit foo.service"}])
        assert prov._store_instance().stats()["entries"] >= 1
    finally:
        prov.shutdown()


# ---------------------------------------------------------------- R21-34
def test_r21_34_read_config_fields_trennt_unset_und_default(tmp_path):
    """values enthaelt nur gespeicherte Keys, placeholders die effektiven (R21-34)."""
    prov = _prov(tmp_path)
    try:
        aus = prov.read_config_fields(str(tmp_path))
    finally:
        prov.shutdown()
    assert set(aus["values"]) <= set(DEFAULTS)
    assert isinstance(aus["placeholders"]["dbPath"], str) and aus["placeholders"]["dbPath"]
    assert "prefetchTokens" not in aus["values"] or isinstance(
        aus["values"]["prefetchTokens"], int)
