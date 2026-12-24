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
