"""Tests fuer die query_log-Messfelder ms/chars_out/tokens_out (0.1.65, Audit 2026-12-23).

Hintergrund: der Effekt der 0.1.64-Normalisierung (weniger Prefetch-Aufrufe) war nur in
Aufrufzahl belegbar, nicht in Latenz und gelieferten Zeichen/Tokens. Die drei Felder
schliessen die Luecke: ms = Dauer der Suche, chars_out = gelieferter Kontext,
tokens_out = chars_out // 4 (Hermes-Tokenrechnung).
"""

from __future__ import annotations

import sqlite3

from fts5_memory import DEFAULTS, Fts5MemoryProvider
from fts5_memory.store import SCHEMA_VERSION, Store


def test_log_query_speichert_die_messfelder(tmp_path):
    db = str(tmp_path / "x.db")
    st = Store(db)
    st.log_query("Auf welchem Port laeuft Firecrawl?", 2, -5.0,
                 channel="tool", session_id="s-1",
                 ms=12.5, chars_out=400, tokens_out=100)
    row = sqlite3.connect(db).execute(
        "SELECT channel, ms, chars_out, tokens_out FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row == ("tool", 12.5, 400, 100)


def test_provider_prefetch_loggt_latenz_und_groesse(tmp_path):
    db = str(tmp_path / "p.db")
    settings = dict(DEFAULTS)
    settings.update({"dbPath": db, "queryLog": True})
    p = Fts5MemoryProvider(settings)
    p.initialize("s-log")
    p._store_instance().add("Firecrawl API laeuft auf Port 3002", scope="test")
    out = p.prefetch("Auf welchem Port laeuft Firecrawl?")
    assert out and "3002" in out
    ms, chars, toks = sqlite3.connect(db).execute(
        "SELECT ms, chars_out, tokens_out FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert ms > 0
    assert chars == len(out)
    assert toks == len(out) // 4


def test_migration_ergaenzt_die_spalten_in_alter_db(tmp_path):
    # Alte DB: Schema ohne die drei Spalten, user_version 5 (vor 0.1.65).
    db = str(tmp_path / "mig.db")
    st = Store(db)
    st.log_query("frage", 0, 0.0, channel="tool", session_id="")
    c = sqlite3.connect(db)
    for col in ("ms", "chars_out", "tokens_out"):
        c.execute(f"ALTER TABLE query_log DROP COLUMN {col}")
    c.execute("PRAGMA user_version=5")
    c.commit()
    c.close()
    assert SCHEMA_VERSION >= 6
    Store(db)  # Migration
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(query_log)")}
    assert {"ms", "chars_out", "tokens_out"} <= cols
    # Bestandszeilen behalten Defaults.
    vals = sqlite3.connect(db).execute(
        "SELECT ms, chars_out, tokens_out FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert vals == (0.0, 0, 0)


def test_tool_pfad_loggt_ms(tmp_path):
    db = str(tmp_path / "t.db")
    settings = dict(DEFAULTS)
    settings.update({"dbPath": db, "queryLog": True})
    p = Fts5MemoryProvider(settings)
    p.initialize("s-tool")
    p._store_instance().add("Firecrawl API laeuft auf Port 3002", scope="test")
    out = p.handle_tool_call("fts5_memory_search", {"query": "Port 3002"})
    assert "3002" in out
    ms, chars = sqlite3.connect(db).execute(
        "SELECT ms, chars_out FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert ms > 0
    assert chars > 0


# ---------------------------------------------------------------------------
# 0.1.66: chars_in + skip_reason + Skip-Zeilen (Welle A/T1, Audit 2026-12-24)
# ---------------------------------------------------------------------------

def _provider(tmp_path, name: str) -> tuple[Fts5MemoryProvider, str]:
    db = str(tmp_path / name)
    settings = dict(DEFAULTS)
    settings.update({"dbPath": db, "queryLog": True})
    p = Fts5MemoryProvider(settings)
    p.initialize("s-skip")
    return p, db


def _letzte_zeile(db: str) -> tuple:
    return sqlite3.connect(db).execute(
        "SELECT channel, hits, chars_in, skip_reason FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()


def test_migration_ergaenzt_chars_in_und_skip_reason(tmp_path):
    db = str(tmp_path / "mig66.db")
    st = Store(db)
    st.log_query("frage", 0, 0.0, channel="tool", session_id="")
    c = sqlite3.connect(db)
    for col in ("chars_in", "skip_reason"):
        c.execute(f"ALTER TABLE query_log DROP COLUMN {col}")
    c.execute("PRAGMA user_version=6")
    c.commit()
    c.close()
    assert SCHEMA_VERSION >= 7
    Store(db)  # Migration
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(query_log)")}
    assert {"chars_in", "skip_reason"} <= cols
    vals = sqlite3.connect(db).execute(
        "SELECT chars_in, skip_reason FROM query_log ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert vals == (0, "")


def test_prefetch_skip_norm_empty_loggt_zeile(tmp_path):
    p, db = _provider(tmp_path, "sn.db")
    roh = "[SYSTEM]\nhello"
    assert p.prefetch(roh) == ""
    channel, hits, chars_in, reason = _letzte_zeile(db)
    assert channel == "prefetch+skip:norm"
    assert reason == "norm_empty"
    assert hits == 0
    assert chars_in == len(roh)


def test_prefetch_skip_followup_loggt_zeile(tmp_path):
    p, db = _provider(tmp_path, "sf.db")
    assert p.prefetch("leg los") == ""
    assert _letzte_zeile(db) == ("prefetch+skip:followup", 0, len("leg los"), "followup")


def test_prefetch_skip_no_terms_loggt_zeile(tmp_path):
    p, db = _provider(tmp_path, "snt.db")
    assert p.prefetch("C++") == ""
    assert _letzte_zeile(db) == ("prefetch+skip:no_terms", 0, 3, "no_terms")


def test_prefetch_normalpfad_traegt_chars_in(tmp_path):
    p, db = _provider(tmp_path, "pn.db")
    p._store_instance().add("Firecrawl API laeuft auf Port 3002", scope="test")
    frage = "Auf welchem Port laeuft Firecrawl?"
    assert "3002" in p.prefetch(frage)
    channel, hits, chars_in, reason = _letzte_zeile(db)
    assert channel == "prefetch"
    assert hits > 0
    assert chars_in == len(frage)
    assert reason == ""


def test_tool_skip_empty_loggt_zeile(tmp_path):
    p, db = _provider(tmp_path, "te.db")
    out = p.handle_tool_call("fts5_memory_search", {"query": "C++"})
    assert "keine suchbaren Begriffe" in out
    assert _letzte_zeile(db) == ("tool+skip:empty", 0, 3, "no_terms")


def test_tool_normalpfad_traegt_chars_in_der_rohanfrage(tmp_path):
    p, db = _provider(tmp_path, "tn.db")
    p._store_instance().add("Firecrawl API laeuft auf Port 3002", scope="test")
    roh = "[SYSTEM]\nfoo\n\nPort 3002"
    out = p.handle_tool_call("fts5_memory_search", {"query": roh})
    assert "3002" in out
    channel, hits, chars_in, reason = _letzte_zeile(db)
    assert channel == "tool+norm"
    assert hits > 0
    assert chars_in == len(roh)
    assert reason == ""


def test_tool_skip_norm_empty_loggt_zeile(tmp_path):
    p, db = _provider(tmp_path, "tsn.db")
    out = p.handle_tool_call("fts5_memory_search", {"query": "[SYSTEM]\nhello"})
    assert "System-Block" in out
    assert _letzte_zeile(db) == ("tool+skip:norm", 0, len("[SYSTEM]\nhello"), "norm_empty")


def test_query_log_und_stats_ignorieren_skip_zeilen(tmp_path):
    st = Store(str(tmp_path / "q.db"))
    st.log_query("Port 3002", 2, -5.0, channel="tool", chars_in=9)
    st.log_query("leg los", 0, 0.0, channel="prefetch+skip:followup",
                 chars_in=7, skip_reason="followup")
    st.log_query("[SYSTEM]", 0, 0.0, channel="tool+skip:norm",
                 chars_in=8, skip_reason="norm_empty")
    assert [r["query"] for r in st.query_log(limit=10, days=1)] == ["Port 3002"]
    assert st.query_log(limit=10, days=1, misses_only=True) == []
    stats = st.query_log_stats()
    assert stats["queries"] == 1
    assert stats["without_hits"] == 0
