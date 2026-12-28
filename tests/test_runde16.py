"""Runde 16: Regressionstests fuer die in 0.1.41 gefixten Befunde.

Jeder Test nennt die Befund-Nummer (R16-xx) und den Zustand, der vorher galt —
Mutationstests hatten genau diese Stellen als ungetestet entlarvt.
"""
from __future__ import annotations

import json
import sys
import types

import pytest
from fts5_memory import DEFAULTS, Fts5MemoryProvider
from fts5_memory.store import Store

DOC = "/home/jo/.hermes/skills/ivory-green/demo/SKILL.md"


_OFFEN = []


@pytest.fixture(autouse=True)
def _stores_schliessen():
    """Pre-Commit/Coverage GC'd nicht benutzte Stores und meldet ResourceWarning."""
    yield
    while _OFFEN:
        _OFFEN.pop().close()


def _store(tmp_path, name="m.db"):
    st = Store(str(tmp_path / name))
    _OFFEN.append(st)
    return st


def _prov(tmp_path, name="p.db", **extra):
    v = {**DEFAULTS, "dbPath": str(tmp_path / name), "queryLog": False}
    v.update(extra)
    return Fts5MemoryProvider(v)


def _queries(conn, sql, *a):
    return conn.execute(sql, a).fetchall()


# ---------------------------------------------------------------- R16-01
def test_r16_01_add_many_reaktiviert_nicht_neben_gueltiger_fassung(tmp_path):
    """Zwei gueltige Fassungen derselben Position sind zwei Antworten auf eine Frage."""
    st = _store(tmp_path)
    st.replace_origins({DOC: [{"content": "ALTE FASSUNG port 8080"}]}, {DOC})
    st.replace_origins({DOC: [{"content": "NEUE FASSUNG port 9090"}]}, {DOC})
    assert st.add("ALTE FASSUNG port 8080", origin=DOC) is None

    st.add_many([{"content": "ALTE FASSUNG port 8080", "origin": DOC}])
    gueltig = _queries(st._connect(),
                       "SELECT content FROM entries WHERE origin=? AND valid_until=''", DOC)
    assert [g[0] for g in gueltig] == ["NEUE FASSUNG port 9090"]
    # Der OR-Pool der Suche findet auch die aktuelle Fassung (gemeinsames Wort
    # FASSUNG) — entscheidend ist, dass die alte NICHT mehr ausgeliefert wird.
    assert all("ALTE" not in r["content"] for r in st.search("ALTE FASSUNG"))


def test_r16_01_add_many_reaktiviert_weiterhin_ohne_konkurrenz(tmp_path):
    """R14-06 bleibt: ohne gueltige Fassung an der Position wird wiederbelebt."""
    st = _store(tmp_path)
    st.add_many([{"content": "ZZOLD", "origin": DOC}])
    st.replace_origins({DOC: []}, {DOC})        # schliessen
    assert st.search("ZZOLD") == []
    st.add_many([{"content": "ZZOLD", "origin": DOC}])
    assert len(st.search("ZZOLD")) == 1


# ---------------------------------------------------------------- R16-02
def test_r16_02_reaktivierung_uebernimmt_skill(tmp_path):
    st = _store(tmp_path)
    st.replace_origins({DOC: [{"content": "FAKT OMEGA gilt", "scope": "alt",
                               "skill": "alt-skill"}]}, {DOC})
    st.replace_origins({DOC: []}, {DOC})                       # schliessen
    st.replace_origins({DOC: [{"content": "FAKT OMEGA gilt", "scope": "neu",
                               "skill": "neu-skill"}]}, {DOC})  # zurueck
    zeile = tuple(_queries(st._connect(),
                           "SELECT skill, scope FROM entries WHERE origin=?", DOC)[0])
    assert zeile == ("neu-skill", "neu")
    assert len(st.search("OMEGA", skill="neu-skill")) == 1
    assert st.search("OMEGA", skill="alt-skill") == []


def test_r16_02_verschobene_skill_zuordnung_wird_nachgezogen(tmp_path):
    st = _store(tmp_path)
    st.replace_origins({DOC: [{"content": "FAKT SIGMA", "skill": "a"}]}, {DOC})
    st.replace_origins({DOC: [{"content": "FAKT SIGMA", "skill": "b"}]}, {DOC})
    assert _queries(st._connect(), "SELECT skill FROM entries WHERE origin=?", DOC)[0][0] == "b"


# ---------------------------------------------------------------- R16-03
def test_r16_03_forget_content_raeumt_tote_verweise(tmp_path):
    st = _store(tmp_path)
    st.replace_origins({DOC: [{"content": "FASSUNG A port 1111"}]}, {DOC})
    st.replace_origins({DOC: [{"content": "FASSUNG B port 2222"}]}, {DOC})
    assert st.forget_content("FASSUNG B port 2222", origin=DOC) == 1
    tote = _queries(st._connect(),
                    "SELECT COUNT(*) FROM entries WHERE superseded_by<>0 AND "
                    "superseded_by NOT IN (SELECT id FROM entries)")[0][0]
    assert tote == 0


def test_r16_03_prune_repariert_tote_verweise_weiterhin(tmp_path):
    st = _store(tmp_path)
    st.add("ALTER FAKT", source="memory", origin="session:abc")
    neu = st.add("NEUER FAKT", source="memory", origin="memory-tool")
    st._connect().execute("UPDATE entries SET superseded_by=? WHERE id=1", (99999,))
    st._connect().commit()
    hyg = st.prune_session_fakten(1)
    # Der kuenstliche Zeiger auf die geloeschte Sitzungszeile wird mit repariert.
    assert hyg["tote_verweise"] == 1 and neu is not None
    assert _queries(st._connect(),
                    "SELECT COUNT(*) FROM entries WHERE superseded_by=99999")[0][0] == 0


# ---------------------------------------------------------------- R16-04
def test_r16_04_lock_pfad_folgt_der_ziel_db():
    from fts5_memory import importer as imp
    assert imp._lock_pfad("/tmp/profil/memory.db") == "/tmp/profil/.reindex.lock"
    assert imp._lock_pfad(":memory:") == ""
    # Der Cron-Pfad (DEFAULT_DB) bleibt derselbe wie vorher.
    assert imp._lock_pfad(imp.DEFAULT_DB) == imp.REINDEX_LOCK


# ---------------------------------------------------------------- R16-05
def test_r16_05_inf_verwirft_nicht_die_restliche_config(monkeypatch):
    import fts5_memory as F
    mod = types.ModuleType("hermes_cli.config")
    mod.load_config_readonly = lambda: {"memory": {"fts5Memory": {
        "snippetChars": float("inf"), "readOnly": True, "toolMaxChars": 1234}}}
    pkg = types.ModuleType("hermes_cli")
    pkg.config = mod
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", mod)
    s = F._load_settings()
    assert s["snippetChars"] == DEFAULTS["snippetChars"]   # .inf verworfen
    assert s["readOnly"] is True                            # danach weitergelesen
    assert s["toolMaxChars"] == 1234


# ---------------------------------------------------------------- R16-07/08
def test_r16_07_lazy_connect_fehler_erzeugt_banner(tmp_path):
    kaputt = tmp_path / "keindb"
    kaputt.mkdir()                       # Verzeichnis statt Datei
    p = _prov(tmp_path, dbPath=str(kaputt), readOnly=True, prefetchTokens=40)
    try:
        out = p.prefetch("forgejo port")
    finally:
        p.shutdown()
    assert "GEDAECHTNIS AUSGEFALLEN" in out
    # R16-08: Banner haelt das Budget (40 Tokens = 160 Zeichen).
    assert len(out) <= 160


def test_r16_08_banner_bei_konstruktorfehler_haelt_budget(tmp_path):
    p = Fts5MemoryProvider({**DEFAULTS, "dbPath": ":memory:", "readOnly": True,
                            "queryLog": False, "prefetchTokens": 40})
    try:
        out = p.prefetch("egal")
    finally:
        p.shutdown()
    assert "GEDAECHTNIS AUSGEFALLEN" in out and len(out) <= 160


# ---------------------------------------------------------------- R16-09
def test_r16_09_system_prompt_block_meldet_kaputte_db(tmp_path):
    kaputt = tmp_path / "kaputt.db"
    kaputt.write_bytes(b"garbage" * 500)
    p = _prov(tmp_path, dbPath=str(kaputt), readOnly=True)
    try:
        p.prefetch("x")                  # erzwingt den ersten Query
        block = p.system_prompt_block()
    finally:
        p.shutdown()
    assert "GESTOERT" in block or "AUSGEFALLEN" in block


# ---------------------------------------------------------------- R16-10
def test_r16_10_kurzanfrage_wird_als_kurz_gemeldet(tmp_path):
    p = _prov(tmp_path)
    try:
        hint = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "IP"}))["hint"]
        leer = json.loads(p.handle_tool_call("fts5_memory_search", {"query": " "}))["hint"]
    finally:
        p.shutdown()
    assert "zu kurz" in hint
    assert leer == "query ist leer"


# ---------------------------------------------------------------- R16-11
def test_r16_11_args_muss_objekt_sein(tmp_path):
    p = _prov(tmp_path)
    try:
        for args in (None, [], "query"):
            aus = json.loads(p.handle_tool_call("fts5_memory_search", args))
            assert aus["error"] == "args muss ein JSON-Objekt sein"
    finally:
        p.shutdown()


def test_r16_11_forget_ohne_id_meldet_fehler(tmp_path):
    p = _prov(tmp_path)
    try:
        for args in ({}, {"id": 0}, {"id": None}):
            aus = json.loads(p.handle_tool_call("fts5_memory_forget", args))
            assert aus == {"error": "id fehlt"}
    finally:
        p.shutdown()


# ---------------------------------------------------------------- R16-12
def test_r16_12_context_ohne_origin_nennt_den_grund(tmp_path):
    p = _prov(tmp_path)
    try:
        eid = json.loads(p.handle_tool_call("fts5_memory_add",
                                            {"content": "FAKT OHNE ORIGIN 4711"}))["id"]
        aus = json.loads(p.handle_tool_call("fts5_memory_context", {"id": eid}))
    finally:
        p.shutdown()
    assert aus["neighbors"] == [] and "note" in aus


# ---------------------------------------------------------------- R16-14
def test_r16_14_snippet_default_im_schema_stimmt_mit_defaults(tmp_path):
    p = _prov(tmp_path)
    try:
        schemas = {s["name"]: s for s in p.get_tool_schemas()}
    finally:
        p.shutdown()
    text = schemas["fts5_memory_search"]["parameters"]["properties"]["snippet"]["description"]
    assert str(DEFAULTS["snippetChars"]) in text
    assert "default 400" not in text


# ---------------------------------------------------------------- Testsuite-Luecken
def test_r16_15_fts_loeschtrigger_haelt_den_index_konsistent(tmp_path):
    """Mutation 'Trigger-Body -> SELECT 1' ueberlebte die Suite vorher."""
    st = _store(tmp_path)
    ids = [st.add(f"FAKT {i}", source="memory", origin="memory-tool") for i in range(3)]
    st.forget(ids[1])
    c = st._connect()
    fts = {r[0] for r in _queries(c, "SELECT rowid FROM entries_fts")}
    ents = {r[0] for r in _queries(c, "SELECT id FROM entries")}
    assert fts == ents


def test_r16_15_prune_superseded_null_behaelt_zurueckdatierte_fassung(tmp_path):
    """Mutation '<= 0 -> < 0' ueberlebte die Suite vorher."""
    st = _store(tmp_path)
    st.replace_origins({DOC: [{"content": "ALT"}]}, {DOC})
    st.replace_origins({DOC: [{"content": "NEU"}]}, {DOC})
    c = st._connect()
    c.execute("UPDATE entries SET valid_until='2020-01-01T00:00:00' WHERE valid_until<>''")
    c.commit()
    assert st.prune_superseded(0) == 0
    assert _queries(c, "SELECT COUNT(*) FROM entries")[0][0] == 2
    assert st.prune_superseded(1) == 1


def test_r16_15_read_only_legt_kein_verzeichnis_an(tmp_path):
    """Mutation 'if not self.read_only and ...' ueberlebte die Suite vorher."""
    ziel = tmp_path / "gibt-es-nicht" / "tiefer" / "memory.db"
    Store(str(ziel), read_only=True)
    assert not ziel.parent.exists()


def test_r16_15_migrationssicherung_prueft_die_zeilenzahl(tmp_path):
    """Mutation 'if kopiert != erwartet -> if False' ueberlebte die Suite vorher."""
    st = _store(tmp_path)
    for i in range(3):
        st.add(f"FAKT {i}", source="memory", origin="memory-tool")

    class HalbeVerbindung:
        """backup() kopiert eine fremde, kleinere DB — die Pruefung muss anschlagen."""

        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *a):
            return self._conn.execute(sql, *a)

        def backup(self, ziel):
            fremd = Store(str(tmp_path / "fremd.db"))
            fremd.add("nur ein Fakt", source="memory", origin="memory-tool")
            fremd._connect().backup(ziel)
            fremd.close()

    with pytest.raises(RuntimeError, match="unvollstaendig"):
        st._backup_vor_migration(HalbeVerbindung(st._connect()))
    assert not list(tmp_path.glob("*.bak-migr-*"))
