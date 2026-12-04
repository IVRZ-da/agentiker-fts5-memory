"""Randpfade des Providers: Settings-Pfade, Snippet-Fenster, Filter, Fehler-JSON."""
import json
import sys
import types

import pytest
from fts5_memory import (
    DEFAULTS,
    Fts5MemoryProvider,
    _load_settings,
    _snippet,
    _truncate,
    create_provider,
)


@pytest.fixture()
def provider(tmp_path):
    p = Fts5MemoryProvider({**DEFAULTS, "dbPath": str(tmp_path / "edge.db")})
    yield p
    p.shutdown()


# ----------------------------------------------------------------- Settings
class TestLoadSettings:
    def test_config_wird_gelesen(self, monkeypatch):
        pkg = types.ModuleType("hermes_cli")
        pkg.__path__ = []  # type: ignore[attr-defined]
        cfg_mod = types.ModuleType("hermes_cli.config")
        cfg_mod.load_config_readonly = lambda: {  # type: ignore[attr-defined]
            "memory": {"fts5Memory": {"prefetchTokens": 250, "snippetChars": 111,
                                      "unbekannterSchluessel": 1, "maxHits": None}}
        }
        monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
        monkeypatch.setitem(sys.modules, "hermes_cli.config", cfg_mod)
        cfg = _load_settings()
        assert cfg["prefetchTokens"] == 250
        assert cfg["snippetChars"] == 111
        assert "unbekannterSchluessel" not in cfg
        assert cfg["maxHits"] == DEFAULTS["maxHits"]  # None wird ignoriert

    def test_kaputte_config_faellt_auf_defaults(self, monkeypatch):
        pkg = types.ModuleType("hermes_cli")
        pkg.__path__ = []  # type: ignore[attr-defined]
        cfg_mod = types.ModuleType("hermes_cli.config")

        def boom():
            raise RuntimeError("config kaputt")

        cfg_mod.load_config_readonly = boom  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
        monkeypatch.setitem(sys.modules, "hermes_cli.config", cfg_mod)
        for env in ("FTS5_MEMORY_DB", "FTS5_MEMORY_TOKENS", "FTS5_MEMORY_MAX_HITS"):
            monkeypatch.delenv(env, raising=False)
        assert _load_settings()["prefetchTokens"] == DEFAULTS["prefetchTokens"]

    def test_env_ueberschreibt_config(self, monkeypatch):
        monkeypatch.setenv("FTS5_MEMORY_DB", "/tmp/env.db")
        monkeypatch.setenv("FTS5_MEMORY_TOKENS", "123")
        monkeypatch.setenv("FTS5_MEMORY_MAX_HITS", "9")
        cfg = _load_settings()
        assert cfg["dbPath"] == "/tmp/env.db"
        assert cfg["prefetchTokens"] == 123
        assert cfg["maxHits"] == 9

    @pytest.mark.parametrize("env,wert", [
        ("FTS5_MEMORY_TOKENS", "abc"),
        ("FTS5_MEMORY_MAX_HITS", "vier"),
        ("FTS5_MEMORY_TOKENS", ""),
        ("FTS5_MEMORY_MAX_HITS", "3.5"),
    ])
    def test_kaputte_env_variable_crasht_nicht(self, monkeypatch, env, wert):
        """Regression: int() ohne Schutz warf ValueError in register() und das Plugin lud nicht."""
        monkeypatch.delenv("FTS5_MEMORY_TOKENS", raising=False)
        monkeypatch.delenv("FTS5_MEMORY_MAX_HITS", raising=False)
        monkeypatch.setenv(env, wert)
        cfg = _load_settings()  # darf nicht werfen
        schluessel = {"FTS5_MEMORY_TOKENS": "prefetchTokens",
                      "FTS5_MEMORY_MAX_HITS": "maxHits"}[env]
        assert isinstance(cfg[schluessel], int)
        assert cfg[schluessel] == DEFAULTS[schluessel]


# ------------------------------------------------------------------ Snippets
class TestSnippet:
    def test_truncate_kurz(self):
        assert _truncate("  a   b  ", 20) == "a b"

    def test_truncate_lang_setzt_ellipse(self):
        out = _truncate("wort " * 30, 20)
        assert out.endswith("…") and len(out) <= 20

    def test_truncate_leer(self):
        assert _truncate(None, 10) == ""

    def test_snippet_ohne_terms_kuerzt_den_kopf(self):
        text = "A" * 60
        assert _snippet(text, 10) == _truncate(text, 10)

    def test_snippet_fenster_springt_zum_term(self):
        text = "kopfzeile " * 15 + "Port 8081 ist belegt " + "fuelltext " * 15
        out = _snippet(text, 40, ["port", "8081"])
        assert "8081" in out
        assert out.startswith("…")

    def test_snippet_kurz_bleibt_vollstaendig(self):
        assert _snippet("Port 3002", 100) == "Port 3002"


# ------------------------------------------------------------------ Provider
class TestProviderRandfaelle:
    def test_unavailable_reason_varianten(self, tmp_path):
        disabled = Fts5MemoryProvider({**DEFAULTS, "enabled": False})
        assert "enabled" in disabled.unavailable_reason()
        # R21-33: Der Grund ist nicht mehr fest verdrahtet. Nach einem gescheiterten
        # is_available() steht der ECHTE Fehler drin; ohne Fehler nennt die Meldung den
        # Zustand neutral.
        other = Fts5MemoryProvider({**DEFAULTS, "dbPath": str(tmp_path / "x.db")})
        assert other.unavailable_reason() == "fts5_memory ist nicht verfuegbar"
        other._store_fehler = "OperationalError: unable to open database file"
        assert other.unavailable_reason().startswith("OperationalError")

    def test_system_prompt_block_meldet_diagnosefehler(self, provider):
        """R16-09: Frueher setzte der Zweig store=None, danach griff `if not total: ""`.
        Der GESTOERT-Text war unerreichbar — ein kaputter Index schwieg im System-Prompt."""
        class Broken:
            def stats(self):
                raise RuntimeError("db weg")

            def close(self):
                pass

        provider._store = Broken()
        block = provider.system_prompt_block()
        assert "GESTOERT" in block and "db weg" in block

    def test_system_prompt_block_ohne_eintraege_leer(self, provider):
        assert provider.system_prompt_block() == ""

    def test_system_prompt_block_mit_eintraegen(self, provider):
        provider.on_memory_write("add", "memory", "Firecrawl Port 3002 ist belegt")
        block = provider.system_prompt_block()
        assert "FTS5-Memory aktiv" in block and "fts5_memory_search" in block

    def test_prefetch_min_score_filtert_alles(self, provider):
        provider._settings["minScore"] = 1000.0
        provider.handle_tool_call("fts5_memory_add",
                                  {"content": "Firecrawl Port 3002", "source": "memory"})
        assert provider.prefetch("Firecrawl Port") == ""

    def test_prefetch_include_sources_filtert(self, provider):
        provider._settings["includeSources"] = " skill , "
        provider.handle_tool_call("fts5_memory_add",
                                  {"content": "Firecrawl Port 3002", "source": "memory"})
        assert provider.prefetch("Firecrawl Port") == ""

    def test_prefetch_include_sources_laesst_durch(self, provider):
        provider._settings["includeSources"] = "memory"
        provider.handle_tool_call("fts5_memory_add",
                                  {"content": "Firecrawl Port 3002", "source": "memory"})
        assert "3002" in provider.prefetch("Firecrawl Port")

    def test_prefetch_budget_zu_klein_gibt_leer(self, provider):
        provider._settings["prefetchTokens"] = 1
        provider.handle_tool_call("fts5_memory_add",
                                  {"content": "Firecrawl Port 3002", "source": "memory"})
        assert provider.prefetch("Firecrawl Port") == ""

    def test_prefetch_aus_und_null_tokens(self, provider):
        provider._settings["enabled"] = False
        assert provider.prefetch("irgendwas") == ""
        provider._settings["enabled"] = True
        provider._settings["prefetchTokens"] = 0
        assert provider.prefetch("irgendwas") == ""

    def test_recall_status_ohne_hits_ist_none(self, provider):
        assert provider.recall_status() is None

    def test_recall_status_mit_hits(self, provider, monkeypatch):
        """Stub fuer agent.memory_provider: unabhaengig davon, ob Hermes importierbar ist."""
        pkg = types.ModuleType("agent")
        pkg.__path__ = []  # type: ignore[attr-defined]
        mod = types.ModuleType("agent.memory_provider")

        class RecallStatus:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        mod.RecallStatus = RecallStatus  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "agent", pkg)
        monkeypatch.setitem(sys.modules, "agent.memory_provider", mod)
        provider._last_hits = 3
        status = provider.recall_status()
        assert status.kwargs["count"] == 3
        assert status.kwargs["glyph"] == "⌕"
        provider._last_hits = 0
        assert provider.recall_status() is None

    def test_recall_status_ohne_hermes_modul(self, provider, monkeypatch):
        monkeypatch.setitem(sys.modules, "agent.memory_provider", None)
        assert provider.recall_status() is None

    def test_handle_tool_call_fehler_als_json(self, provider):
        out = json.loads(provider.handle_tool_call("fts5_memory_forget", {"id": "keine-zahl"}))
        assert "error" in out

    def test_handle_tool_call_unbekanntes_tool(self, provider):
        out = json.loads(provider.handle_tool_call("gibt_es_nicht", {}))
        assert "unbekanntes Tool" in out["error"]

    def test_create_provider_fabrik(self, tmp_path):
        p = create_provider({**DEFAULTS, "dbPath": str(tmp_path / "fabrik.db")})
        assert isinstance(p, Fts5MemoryProvider)
        assert p.name == "fts5_memory"
        p.shutdown()


class TestHuntRegressionen:
    """Regressionen aus dem Bug-Hunt 2026-11-21 (Belege: BUGHUNT-2026-11-21.md)."""

    def test_falscher_config_typ_faellt_auf_default(self, monkeypatch):
        """P2: Config-Werte wurden ungeprueft uebernommen (prefetchTokens: 'viel')."""
        pkg = types.ModuleType("hermes_cli")
        pkg.__path__ = []  # type: ignore[attr-defined]
        cfg_mod = types.ModuleType("hermes_cli.config")
        cfg_mod.load_config_readonly = lambda: {"memory": {"fts5Memory": {  # type: ignore[attr-defined]
            "prefetchTokens": "400 Tokens", "minScore": "hoch", "maxHits": "vier",
            "snippetChars": 200.0, "enabled": "false", "dbPath": 42}}}
        monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
        monkeypatch.setitem(sys.modules, "hermes_cli.config", cfg_mod)
        for env in ("FTS5_MEMORY_DB", "FTS5_MEMORY_TOKENS", "FTS5_MEMORY_MAX_HITS"):
            monkeypatch.delenv(env, raising=False)
        cfg = _load_settings()
        assert cfg["prefetchTokens"] == DEFAULTS["prefetchTokens"]
        assert cfg["minScore"] == DEFAULTS["minScore"]
        assert cfg["maxHits"] == DEFAULTS["maxHits"]
        assert cfg["snippetChars"] == 200, "ein float mit ganzem Wert ist konvertierbar"
        assert cfg["enabled"] is False, "der String 'false' ist als False gemeint"
        # R5-5: dbPath wird NICHT mehr per type() konvertiert. int 42 wurde zu "42" und
        # legte damit eine DB-Datei "42" im Arbeitsverzeichnis an.
        assert cfg["dbPath"] == DEFAULTS["dbPath"]
