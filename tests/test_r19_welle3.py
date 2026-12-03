"""Regressionstests Bug-Hunt Runde 19 — Fixwelle 3 (0.1.50).

R19-06: _int_arg lehnte -2**63 ab (gueltiger SQLite-INTEGER).
R19-11: includeSources unvalidiert -> Tippfehler schaltete den Recall still ab.
R19-12: fts5_memory_search ignorierte includeSources.
R19-13: _setze_busy_timeout(None) verwarf ein hoeheres Verbindungs-Timeout.
R19-14: Leerzeichen in der Listen-Darstellung liessen eine Quote im Namen stehen.
R19-17: Argumentpruefung erst nach dem Store-Aufbau; unbekannte Config-Keys still.
"""
import json
import sys
import types

import pytest

import __init__ as FM
import store as S
from store import Store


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


def prov(**extra):
    return FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": ":memory:", **extra})


# ------------------------------------------------------------------ R19-14
def test_r19_14_leerzeichen_in_der_listen_darstellung():
    assert FM._quellen_liste("[ 'skill' , 'memory' ]") == "skill,memory"
    assert FM._quellen_liste("['skill', 'memory']") == "skill,memory"
    assert FM._quellen_liste(["'skill'", '"memory"']) == "skill,memory"
    assert FM._quellen_liste(" skill , memory ") == "skill,memory"


# ------------------------------------------------------------------ R19-11
def test_r19_11_unbekannte_quelle_wird_mit_warnung_verworfen(caplog):
    with caplog.at_level("WARNING"):
        assert FM._erlaubte_quellen("Skill,skil,memory") == {"skill", "memory"}
    assert "skil" in caplog.text
    assert "bekannt" in caplog.text


def test_r19_11_kein_treffer_set_bei_nur_unbekannten():
    # true/True sind keine Quelle. Leeres Set heisst "alle Quellen" — kein stilles Aus.
    assert FM._erlaubte_quellen("true") == set()
    assert FM._erlaubte_quellen("") == set()


# ------------------------------------------------------------------ R19-12
def test_r19_12_tool_respektiert_include_sources():
    p = prov(includeSources="skill")
    st = p._store_instance()
    st.add("Port 3002 ist die Firewall-Freigabe", source="memory", origin="tool")
    st.add("Port 3002 steht in der Skill-Doku", source="skill", origin="tool")
    aus = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "Port 3002"}))
    quellen = {r.get("source") for r in aus.get("results", [])}
    assert quellen == {"skill"}, aus


def test_r19_12_ohne_freigabe_liefert_beide_quellen():
    p = prov()
    st = p._store_instance()
    st.add("Port 3002 ist die Firewall-Freigabe", source="memory", origin="tool")
    st.add("Port 3002 steht in der Skill-Doku", source="skill", origin="tool")
    aus = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "Port 3002"}))
    assert {r.get("source") for r in aus.get("results", [])} == {"memory", "skill"}


# ------------------------------------------------------------------ R19-06
def test_r19_06_int_arg_akzeptiert_min_int():
    assert FM.Fts5MemoryProvider._int_arg({"n": -2 ** 63}, "n", 0) == -2 ** 63
    assert FM.Fts5MemoryProvider._int_arg({"n": 2 ** 63 - 1}, "n", 0) == 2 ** 63 - 1
    with pytest.raises(ValueError):
        FM.Fts5MemoryProvider._int_arg({"n": 2 ** 63}, "n", 0)
    with pytest.raises(ValueError):
        FM.Fts5MemoryProvider._int_arg({"n": -2 ** 63 - 1}, "n", 0)


# ------------------------------------------------------------------ R19-13
def test_r19_13_busy_timeout_wird_zurueckgesetzt(tmp_path):
    st = Store(str(tmp_path / "b.db"))
    conn = st._connect()
    conn.execute("PRAGMA busy_timeout=30000")
    S._setze_busy_timeout(st, 2000)
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 2000
    S._setze_busy_timeout(st, None)
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 30000


def test_r19_13_reset_ohne_vorherigen_wert_aendert_nichts(tmp_path):
    st = Store(str(tmp_path / "b2.db"))
    conn = st._connect()
    conn.execute("PRAGMA busy_timeout=7000")
    S._setze_busy_timeout(st, None)
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 7000


# ------------------------------------------------------------------ R19-17
def test_r19_17_argumentpruefung_vor_dem_store():
    p = FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": "/gibt/es/nicht/x.db"})
    aus = json.loads(p.handle_tool_call("fts5_memory_search", {"query": None}))
    assert aus["error"] == "query muss ein String sein"


def test_r19_17_unbekannter_config_key_wird_gemeldet(config, caplog):
    config({"maxHit": 8})
    with caplog.at_level("WARNING"):
        werte = FM._load_settings()
    assert werte["maxHits"] == FM.DEFAULTS["maxHits"]
    assert "maxHit" in caplog.text


# ------------------------------------------------------------- R19-16
def test_r19_16_plan_follow_ist_sammeltopf():
    for origin in ("plan_follow/abc", "tool", "memory-tool", "session:x", "delegation:y"):
        assert Store.ist_sammeltopf(origin) is True, origin
    assert Store.ist_sammeltopf("skills/a/SKILL.md") is False
    assert Store.ist_sammeltopf("references/x.md") is False


# ------------------------------------------------------------- R19-15 Testluecken
def test_m10_zweiter_add_many_warnt_nicht(tmp_path, caplog):
    """M10: der Hash-Vergleich in _ohne_belegte_positionen darf nicht verschwinden."""
    st = Store(str(tmp_path / "m10.db"))
    doc = "skills/m10/dok.md"
    st.add_many([{"content": "A", "origin": doc}])
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert st.add_many([{"content": "A", "origin": doc}]) == 0
    assert "nicht geschrieben" not in caplog.text


def test_m31_dbpfad_datei_uri_mit_memory():
    with pytest.raises(ValueError):
        FM._pruefe_dbpfad("file:/tmp/x.db?mode=memory")
    with pytest.raises(ValueError):
        FM._pruefe_dbpfad(":memory:")


def test_savepoint_rollback_laesst_fremde_tx_intakt(tmp_path):
    st = Store(str(tmp_path / "sp.db"))
    conn = st._connect()
    conn.execute("BEGIN")
    conn.execute("INSERT INTO entries(created_at,source,origin,scope,skill,content,hash) "
                 "VALUES('2026-01-01','manual','fremd','','','FREMD','hfremd')")
    orig = st._insert_rows
    st._insert_rows = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("probe"))
    try:
        with pytest.raises(RuntimeError):
            st.add_many([{"content": "NEU", "origin": "skills/sp/neu.md"}])
    finally:
        st._insert_rows = orig
    assert conn.in_transaction is True
    conn.rollback()
    probe = S.sqlite3.connect(st.db_path, timeout=5.0)
    assert probe.execute("SELECT COUNT(*) FROM entries WHERE origin='fremd'").fetchone()[0] == 0
    assert probe.execute("SELECT COUNT(*) FROM entries WHERE content='NEU'").fetchone()[0] == 0
    probe.close()


def test_leere_eingaben(tmp_path):
    st = Store(str(tmp_path / "leer.db"))
    assert st.add_many([]) == 0
    assert st._verlinke_abgeloeste(st._connect(), "x", []) == 0


def test_busy_timeout_fehlerzweig_wird_geschluckt():
    class Boom:
        def execute(self, *a, **k):
            raise S.sqlite3.OperationalError("probe")

        def fetchone(self):
            return None

    class Dummy:
        _local = types.SimpleNamespace(conn=Boom())

    S._setze_busy_timeout(Dummy(), 2000)
    S._setze_busy_timeout(Dummy(), None)


def test_config_nan_wird_verworfen(config, caplog):
    config({"minScore": float("nan")})
    with caplog.at_level("WARNING"):
        werte = FM._load_settings()
    assert werte["minScore"] == FM.DEFAULTS["minScore"]
    assert "minScore" in caplog.text
