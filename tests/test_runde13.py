"""Regressionen aus Bug-Hunt Runde 13 (0.1.33).

R13-01  Acht Schreibpfade prueften den WAL-Besitz nicht: forget_content meldete nach
        WAL-Verlust Erfolg und hinterliess eine DB, die fuer neue Prozesse
        "disk I/O error" lieferte. Die Pruefung sitzt jetzt in _connect().
"""
from __future__ import annotations

import os
import sqlite3

import pytest

from store import Store


def _checkpoint_und_wal_entfernen(st: Store, db: str) -> None:
    """Bestand in die Hauptdatei schreiben, dann die WAL unter dem Prozess loeschen."""
    conn = st._connect()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.commit()
    assert os.path.exists(db + "-wal")
    os.remove(db + "-wal")
    assert not os.path.exists(db + "-wal")


def _fremdzugriff(db: str) -> int:
    """Was ein NEUER Prozess sieht (Cron-Importer, verify.sh, hermes doctor)."""
    fremd = sqlite3.connect(db)
    try:
        return fremd.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    finally:
        fremd.close()


def _vorbereiten(tmp_path) -> tuple[Store, str]:
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("FAKT-ALT: wird gleich geloescht", source="manual", origin="tool")
    st.replace_origins({"skills/x.md": [{"content": "Skill-Inhalt fuer pfad-b",
                                         "source": "skill"}]})
    _checkpoint_und_wal_entfernen(st, db)
    return st, db


def test_set_meta_nach_wal_verlust_ueberlebt(tmp_path):
    st, db = _vorbereiten(tmp_path)
    st.set_meta("probe", "wert")
    assert st.get_meta("probe") == "wert"
    fremd = sqlite3.connect(db)
    try:
        assert fremd.execute("SELECT value FROM meta WHERE key='probe'").fetchone()[0] == "wert"
    finally:
        fremd.close()
    st.close()


def test_log_query_nach_wal_verlust_ueberlebt(tmp_path):
    st, db = _vorbereiten(tmp_path)
    st.log_query("Port 3002", hits=3, best_score=1.5)
    fremd = sqlite3.connect(db)
    try:
        assert fremd.execute("SELECT COUNT(*) FROM query_log").fetchone()[0] == 1
    finally:
        fremd.close()
    st.close()


def test_forget_content_nach_wal_verlust_loescht_wirklich(tmp_path):
    """Der gemessene P1: vorher meldete die Methode Erfolg und die DB war danach kaputt."""
    st, db = _vorbereiten(tmp_path)
    geloescht = st.forget_content("FAKT-ALT: wird gleich geloescht", origin="tool")
    assert geloescht == 1
    fremd = sqlite3.connect(db)
    try:
        assert fremd.execute(
            "SELECT COUNT(*) FROM entries WHERE content LIKE 'FAKT-ALT%'").fetchone()[0] == 0
    finally:
        fremd.close()
    st.close()


@pytest.mark.parametrize("pfad", ["add", "add_many", "replace_origins", "forget",
                                  "forget_origin", "forget_content", "log_query", "set_meta"])
def test_kein_schreibpfad_macht_die_db_bei_wal_verlust_unlesbar(tmp_path, pfad):
    """Struktur-Gate: _connect() prueft den Besitz, also darf KEIN Pfad die DB zerstoeren."""
    st, db = _vorbereiten(tmp_path)
    zeile = st._connect().execute(
        "SELECT id FROM entries WHERE origin='skills/x.md'").fetchone()[0]
    if pfad == "add":
        st.add("NEU-1", source="manual", origin="tool")
    elif pfad == "add_many":
        st.add_many([{"content": "NEU-2", "source": "manual", "origin": "tool"}])
    elif pfad == "replace_origins":
        st.replace_origins({"skills/y.md": [{"content": "NEU-3", "source": "skill"}]})
    elif pfad == "forget":
        st.forget(zeile)
    elif pfad == "forget_origin":
        st.forget_origin("skills/x.md")
    elif pfad == "forget_content":
        st.forget_content("FAKT-ALT: wird gleich geloescht", origin="tool")
    elif pfad == "log_query":
        st.log_query("probe", 1, 0.5)
    elif pfad == "set_meta":
        st.set_meta("probe", "1")
    # Der eigentliche Punkt: ein fremder Prozess muss die DB weiter lesen koennen.
    assert _fremdzugriff(db) > 0
    st.close()


def test_connect_prueft_den_besitz_nur_bei_gecachter_verbindung(tmp_path):
    """Die Pruefung darf beim Neuaufbau nicht gegen den frischen Inode laufen."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("X", source="manual", origin="tool")
    _checkpoint_und_wal_entfernen(st, db)
    conn = st._connect()                       # erkennt den Verlust, baut neu auf
    assert conn is not None
    assert st._wal_inode_erwartet is not None, "nach dem Aufbau ist der Inode gemerkt"
    assert _fremdzugriff(db) == 1
    st.close()


# --------------------------------------------------------- Tool-Flaeche (R13-02 u.a.)
import json  # noqa: E402

from fts5_memory import DEFAULTS, Fts5MemoryProvider  # noqa: E402


@pytest.fixture()
def prov(tmp_path):
    settings = dict(DEFAULTS)
    settings.update({"dbPath": os.path.join(str(tmp_path), "p.db"), "prefetchTokens": 400})
    p = Fts5MemoryProvider(settings)
    p.initialize("h13")
    for i in range(6):
        p.handle_tool_call("fts5_memory_add",
                           {"content": f"Port 300{i} laeuft auf dem Testserver",
                            "scope": "netz", "skill": "h13-skill", "source": "skill"})
    yield p
    p.shutdown()


def test_r13_02_add_und_list_deklarieren_skill(prov):
    schemas = {s["name"]: s for s in prov.get_tool_schemas()}
    assert "skill" in schemas["fts5_memory_add"]["parameters"]["properties"]
    assert "skill" in schemas["fts5_memory_list"]["parameters"]["properties"]


def test_r13_02_add_mit_skill_ist_ueber_skill_filterbar(prov):
    prov.handle_tool_call("fts5_memory_add", {
        "content": "Der Sonderfakt gilt nur in diesem Skill",
        "skill": "h13-skill", "source": "skill"})
    data = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Sonderfakt", "skill": "h13-skill", "limit": 3}))
    assert data["results"], data
    assert all(r["skill"] == "h13-skill" for r in data["results"])


def test_r13_03_query_null_ist_ein_fehler(prov):
    data = json.loads(prov.handle_tool_call("fts5_memory_search", {"query": None}))
    assert data.get("error") and not data.get("results")


def test_r13_03_leere_anfrage_nennt_die_ursache(prov):
    data = json.loads(prov.handle_tool_call("fts5_memory_search", {"query": "   "}))
    assert data["hint"] == "query ist leer"


def test_r13_05_ungueltiges_limit_nennt_den_parameter(prov):
    data = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port", "limit": "abc"}))
    assert "limit muss eine ganze Zahl sein" in data["error"]


def test_r13_07_limit_null_nutzt_den_default(prov):
    data = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port", "limit": 0}))
    assert len(data["results"]) > 1, "limit=0 war frueher genau ein Treffer"


def test_r13_07_negatives_snippet_ist_wie_null(prov):
    a = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port 3001", "snippet": -1, "limit": 1}))
    b = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port 3001", "snippet": 0, "limit": 1}))
    assert a["results"][0]["content"] == b["results"][0]["content"]


def test_r13_08_leerer_content_hat_einen_grund(prov):
    data = json.loads(prov.handle_tool_call("fts5_memory_add", {"content": "   "}))
    assert data == {"added": False, "id": None, "reason": "empty"}


# -------------------------------------------------------------- Store (R13-04/06)
def test_r13_04_by_scope_zaehlt_keine_geschlossenen_fassungen(tmp_path):
    st = Store(os.path.join(str(tmp_path), "m.db"))
    st.replace_origins({"skills/a.md": [{"content": "Fassung eins", "source": "skill",
                                         "scope": "probe"}]})
    st.replace_origins({"skills/a.md": [{"content": "Fassung zwei", "source": "skill",
                                         "scope": "probe"}]})
    s = st.stats()
    assert s["valid"] == 1 and s["superseded"] == 1, s
    assert s["by_scope"]["probe"] == 1, s["by_scope"]
    st.close()


def test_r13_06_seen_schliesst_manual_zeilen(tmp_path):
    """Der gemessene Fall: seen-Zweig sah source='manual' nicht und schloss nichts."""
    st = Store(os.path.join(str(tmp_path), "m.db"))
    st.replace_origins({"skills/a.md": [{"content": "Fakt A", "position": 0},
                                        {"content": "Fakt B", "position": 1}]})
    res = st.replace_origins({}, seen={"skills/a.md"})
    assert res["superseded"] == 2, res
    conn = st._connect()
    assert conn.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/a.md' "
                        "AND valid_until=''").fetchone()[0] == 0
    st.close()


def test_r13_06_leeres_mapping_schliesst_manual_zeilen(tmp_path):
    st = Store(os.path.join(str(tmp_path), "m.db"))
    st.replace_origins({"skills/b.md": [{"content": "Fakt C", "source": "manual"}]})
    res = st.replace_origins({"skills/b.md": []})
    assert res["superseded"] == 1, res
    st.close()


def test_r13_09_test_darf_die_produktions_db_nicht_oeffnen(tmp_path):
    """Ein Test-Store auf der Live-Datei loescht beim Schliessen die -wal.

    Ein laufender Gateway haelt danach tote Handles, jede Suche endet mit
    "disk I/O error" (gemessen 02.12.2026). Der Guard greift nur unter pytest.
    """
    from store import DEFAULT_DB
    with pytest.raises(RuntimeError, match="Produktions-DB"):
        Store(DEFAULT_DB)
    # tmp_path und :memory: bleiben erlaubt
    Store(os.path.join(str(tmp_path), "ok.db")).close()
    Store(":memory:").close()
