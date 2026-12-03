"""Regressionstests Bug-Hunt Runde 19 — Fixwelle 2 (0.1.49).

R19-01/02/10: relink_superseded, replace_origins und add() committeten eine offene
              Transaktion des Aufrufers. R18-16 war nur in add_many umgesetzt.
"""
import sqlite3
import sys
import types

import pytest

import __init__ as FM
from store import Store


@pytest.fixture()
def st(tmp_path):
    return Store(str(tmp_path / "r19w2.db"))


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


def fremde_arbeit(conn, content="FREMD"):
    conn.execute("BEGIN")
    conn.execute("INSERT INTO entries(created_at,source,origin,scope,skill,content,hash) "
                 "VALUES('2026-01-01','manual','fremd','','',?,?)", (content, "h_" + content))
    return conn


def probes(st):
    return sqlite3.connect(st.db_path, timeout=5.0)


def test_r19_01_relink_committet_fremde_transaktion_nicht(st):
    doc = "skills/r19w2/rl.md"
    conn = st._connect()
    conn.execute(
        "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash,"
        "valid_until,superseded_by) VALUES('2026-01-01','skill',?,'','',0,'ALT','halt',"
        "'2026-01-01T00:00:00',99999)", (doc,))
    conn.commit()
    fremde_arbeit(conn)

    assert st.relink_superseded(dry_run=False)["geaendert"] == 1
    assert conn.in_transaction is True

    conn.rollback()
    p = probes(st)
    assert p.execute("SELECT COUNT(*) FROM entries WHERE origin='fremd'").fetchone()[0] == 0
    assert p.execute("SELECT superseded_by FROM entries WHERE content='ALT'").fetchone()[0] == 99999
    p.close()


def test_r19_02_replace_origins_committet_fremde_transaktion_nicht(st):
    doc = "skills/r19w2/ro.md"
    st.replace_origins({doc: [{"content": "R1"}]})
    conn = st._connect()
    fremde_arbeit(conn)

    st.replace_origins({doc: [{"content": "R2"}]})
    assert conn.in_transaction is True

    conn.rollback()
    p = probes(st)
    assert p.execute("SELECT COUNT(*) FROM entries WHERE origin='fremd'").fetchone()[0] == 0
    gueltig = [r[0] for r in p.execute(
        "SELECT content FROM entries WHERE origin=? AND valid_until=''", (doc,))]
    assert gueltig == ["R1"]
    p.close()


def test_r19_10_add_committet_fremde_transaktion_nicht(st):
    conn = st._connect()
    fremde_arbeit(conn)

    st.add("NEUER FAKT", origin="tool")
    assert conn.in_transaction is True

    conn.rollback()
    p = probes(st)
    assert p.execute("SELECT COUNT(*) FROM entries WHERE origin='fremd'").fetchone()[0] == 0
    assert p.execute("SELECT COUNT(*) FROM entries WHERE content='NEUER FAKT'").fetchone()[0] == 0
    p.close()


def test_eigene_transaktion_committet_weiterhin(st):
    doc = "skills/r19w2/eigen.md"
    st.replace_origins({doc: [{"content": "E1"}]})
    st.add_many([{"content": "E2", "origin": "skills/r19w2/neu.md"}])
    st.add("FAKT-TOOL", origin="tool")
    p = probes(st)
    assert p.execute("SELECT COUNT(*) FROM entries WHERE content='E2'").fetchone()[0] == 1
    assert p.execute("SELECT COUNT(*) FROM entries WHERE content='FAKT-TOOL'").fetchone()[0] == 1
    p.close()


# ------------------------------------------------------------------ R19-03/04
def baue_kette(st, doc, glieder, ende_gueltig):
    conn = st._connect()
    ids = []
    for i in range(glieder):
        cur = conn.execute(
            "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash,"
            "valid_until,superseded_by) VALUES('2026-01-01','skill',?,'','',?,?,?,?,0)",
            (doc, 0, "C%d" % i, "hk%d" % i, "2026-01-01T00:00:00"))
        ids.append(cur.lastrowid)
    for i in range(glieder - 1):
        conn.execute("UPDATE entries SET superseded_by=? WHERE id=?", (ids[i + 1], ids[i]))
    if ende_gueltig:
        cur = conn.execute(
            "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash,"
            "valid_until,superseded_by) VALUES('2026-01-01','skill',?,'','',0,'ENDE','hende','',0)",
            (doc,))
        conn.execute("UPDATE entries SET superseded_by=? WHERE id=?", (cur.lastrowid, ids[-1]))
    conn.commit()
    return ids


def test_r19_03_dry_run_ohne_ketten_zaehlt_die_luecken(st):
    doc = "skills/r19w2/zaehler.md"
    baue_kette(st, doc, 3, ende_gueltig=False)
    ohne = st.relink_superseded(dry_run=True)
    assert ohne["kette"] == 2
    assert ohne["geprueft"] == 0
    assert ohne["nicht_angefasst"] == 2
    mit = st.relink_superseded(dry_run=True, ketten=True)
    assert mit["kette"] == 2
    assert mit["geprueft"] == 2


# ------------------------------------------------------------------ R19-05
def test_r19_05_env_verstoss_loggt_bleibenden_config_wert(config, monkeypatch, caplog):
    config({"prefetchTokens": 2000})
    monkeypatch.setenv("FTS5_MEMORY_TOKENS", "-5")
    with caplog.at_level("WARNING"):
        werte = FM._load_settings()
    assert werte["prefetchTokens"] == 2000
    assert "2000" in caplog.text
    assert "Default" not in caplog.text
