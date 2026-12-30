"""Tests fuer prefetchExcludeOrigins (0.1.71, Plugin-Ökonomie).

Log-Origins (session:, delegation:, plan_follow/) sind Suchrauschen fuer den
automatisch injizierten Prefetch: Replay 40 echter Queries -> 53/198 Treffer (27 %)
aus genau diesen Origins. Der Filter gilt nur fuer den Prefetch, nie fuer das Tool.
"""
import json
import os

import fts5_memory as plugin
from fts5_memory import DEFAULTS, Fts5MemoryProvider


def _prov(tmp_path, **overrides):
    settings = dict(DEFAULTS)
    settings.update({"dbPath": os.path.join(tmp_path, "x.db"), "queryLog": False})
    settings.update(overrides)
    prov = Fts5MemoryProvider(settings)
    prov.initialize("test-session")
    return prov


class TestNormalisierung:
    def test_default_praefixe(self):
        assert DEFAULTS["prefetchExcludeOrigins"] == "session:,delegation:,plan_follow/"

    def test_komma_string_und_liste_gleich(self):
        assert plugin._ausschluss_praefixe("session:, delegation: ,plan_follow/") == (
            "session:", "delegation:", "plan_follow/")
        assert plugin._ausschluss_praefixe(["Session: ", "delegation:"]) == (
            "session:", "delegation:")

    def test_leer_und_duplikate_und_kaputt(self):
        assert plugin._ausschluss_praefixe("") == ()
        assert plugin._ausschluss_praefixe(None) == ()
        assert plugin._ausschluss_praefixe("session:,SESSION:") == ("session:",)
        # bool/Zahl sind keine Praefix-Listen -> ungefiltert weiter, nie still alles aus.
        assert plugin._ausschluss_praefixe(True) == ()
        assert plugin._ausschluss_praefixe(7) == ()

    def test_origin_ausgeschlossen_case_insensitiv(self):
        praefixe = ("session:", "delegation:")
        assert plugin._origin_ausgeschlossen("session:abc", praefixe) is True
        assert plugin._origin_ausgeschlossen("SESSION:abc", praefixe) is True
        assert plugin._origin_ausgeschlossen("delegation:20261230_1", praefixe) is True
        assert plugin._origin_ausgeschlossen("skills/x/SKILL.md", praefixe) is False
        assert plugin._origin_ausgeschlossen("", praefixe) is False
        assert plugin._origin_ausgeschlossen(None, praefixe) is False


class TestPrefetchFilter:
    def _full(self, prov):
        store = prov._store_instance()
        for origin, text in (
            ("session:abc", "Zebrawort SESSION-Rauschen Bezeichner-Liste"),
            ("delegation:20261230_001", "Zebrawort DELEGATION-Prompt Review"),
            ("plan_follow/2026-12-30-x", "Zebrawort PLAN-State aktiv"),
            ("skills/demo/SKILL.md", "Zebrawort SKILL-Fakt Port 4321"),
        ):
            store.add(text, source="manual", origin=origin, scope="demo")

    def test_default_filtert_log_origins(self, tmp_path):
        prov = _prov(tmp_path)
        try:
            self._full(prov)
            block = prov.prefetch("Zebrawort")
            assert "SKILL-Fakt Port 4321" in block
            assert "SESSION-Rauschen" not in block
            assert "DELEGATION-Prompt" not in block
            assert "PLAN-State" not in block
        finally:
            prov.shutdown()

    def test_leere_liste_filtert_nicht(self, tmp_path):
        prov = _prov(tmp_path, prefetchExcludeOrigins="")
        try:
            self._full(prov)
            block = prov.prefetch("Zebrawort")
            assert "SESSION-Rauschen" in block
            assert "SKILL-Fakt Port 4321" in block
        finally:
            prov.shutdown()

    def test_liste_als_yaml_form_wirkt(self, tmp_path):
        prov = _prov(tmp_path, prefetchExcludeOrigins=["session:"])
        try:
            self._full(prov)
            block = prov.prefetch("Zebrawort")
            assert "SESSION-Rauschen" not in block
            assert "DELEGATION-Prompt" in block
        finally:
            prov.shutdown()

    def test_pool_reicht_tiefer_wenn_noise_vorn_steht(self, tmp_path):
        # 12 Session-Treffer mit demselben Wort + 1 Skill-Fakt; maxHits=2 -> Pool 16
        # (limit*8), ohne Pool-Bump waeren die 2 Slots reines Rauschen.
        prov = _prov(tmp_path, maxHits=2)
        try:
            store = prov._store_instance()
            for i in range(12):
                store.add(f"Zebrawort SESSION-Noise Nummer {i} Bezeichner",
                          source="manual", origin=f"session:n{i}", scope="session")
            store.add("Zebrawort SKILL-Fakt Port 4321", source="manual",
                      origin="skills/demo/SKILL.md", scope="demo")
            block = prov.prefetch("Zebrawort")
            assert "SKILL-Fakt Port 4321" in block
            assert "SESSION-Noise" not in block
        finally:
            prov.shutdown()

    def test_tool_suche_filtert_nicht(self, tmp_path):
        prov = _prov(tmp_path)
        try:
            self._full(prov)
            roh = prov.handle_tool_call("fts5_memory_search", {"query": "Zebrawort"})
            payload = json.loads(roh)
            inhalte = " ".join(r.get("content", "") for r in payload["results"])
            assert "SESSION-Rauschen" in inhalte, payload
        finally:
            prov.shutdown()

    def test_include_sources_und_exclude_kombiniert(self, tmp_path):
        prov = _prov(tmp_path, includeSources="manual", prefetchExcludeOrigins="session:")
        try:
            self._full(prov)
            block = prov.prefetch("Zebrawort")
            assert "DELEGATION-Prompt" in block
            assert "SESSION-Rauschen" not in block
        finally:
            prov.shutdown()

    def test_leerer_block_bei_nur_gefilterten_treffern(self, tmp_path):
        prov = _prov(tmp_path)
        try:
            store = prov._store_instance()
            store.add("Quetzal SESSION-Noise Bezeichner", source="manual",
                      origin="session:nur", scope="session")
            assert prov.prefetch("Quetzal") == ""
        finally:
            prov.shutdown()
