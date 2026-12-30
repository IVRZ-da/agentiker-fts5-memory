"""Tests fuer den Provider: ABC-Vertrag, Budget-Cap, Tool-Dispatch, on_memory_write."""
import json
import os
import shutil
import sqlite3

import fts5_memory as plugin
import pytest
from fts5_memory import DEFAULTS, Fts5MemoryProvider

FAKTEN = [
    ("Firecrawl API laeuft auf Port 3002", "firecrawl-monitor", "skill"),
    ("Der Storefront liegt in /home/jo/ivory-green-poc/apps/storefront", "ivory-green-prod", "skill"),
    ("honcho-api.service und honcho-deriver.service sind aktiv", "ivory-green-prod", "skill"),
    ("Versionierung in 0.00.01-Schritten, keine Major-Spruenge", "memory:2", "memory"),
]


@pytest.fixture()
def provider(tmp_path):
    settings = dict(DEFAULTS)
    settings.update({"dbPath": os.path.join(tmp_path, "p.db"), "prefetchTokens": 400})
    prov = Fts5MemoryProvider(settings)
    prov.initialize("test-session")
    for content, scope, source in FAKTEN:
        prov.handle_tool_call("fts5_memory_add",
                              {"content": content, "scope": scope, "source": source})
    yield prov
    prov.shutdown()


@pytest.fixture()
def leer(tmp_path):
    settings = dict(DEFAULTS)
    settings["dbPath"] = os.path.join(tmp_path, "leer.db")
    prov = Fts5MemoryProvider(settings)
    prov.initialize("empty")
    yield prov
    prov.shutdown()


@pytest.fixture(autouse=True)
def _home_grenze_neutral(monkeypatch):
    """backup_paths() vergleicht gegen HERMES_HOME; hier liegt tmp_path selbst darin.

    Mit einer kuenstlichen Home-Basis ist jeder tmp-Pfad "ausserhalb" und wird
    deklariert. Die In-Home-Regel testet gezielt
    tests/test_hunt_r4.py::test_r48_backup_paths_nur_ausserhalb_home.
    """
    monkeypatch.setattr(plugin, "_hermes_home", lambda: "/hermes-home-unter-test")


class TestAbcVertrag:
    def test_name(self, provider):
        assert provider.name == "fts5_memory"

    def test_is_available(self, provider):
        assert provider.is_available() is True

    def test_disabled_ist_nicht_verfuegbar(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "x.db"), "enabled": False})
        prov = Fts5MemoryProvider(settings)
        assert prov.is_available() is False
        assert prov.prefetch("irgendwas") == ""

    def test_identity_signature(self, provider):
        sig = provider.identity_signature()
        assert sig["provider"] == "fts5_memory" and sig["version"] == plugin.PLUGIN_VERSION

    def test_tool_schemas(self, provider, monkeypatch):
        # 0.1.70: fts5_memory_pending ist nur bei aktivem memory.write_approval im Schema
        # (eager Provider-Tools kosten jeden Turn; gemessen 106,8 Tok/Turn, 0 Calls in 30d).
        monkeypatch.setattr(plugin, "_write_approval_aktiv", lambda: False)
        names = {s["name"] for s in provider.get_tool_schemas()}
        assert names == {"fts5_memory_search", "fts5_memory_add", "fts5_memory_list",
                         "fts5_memory_forget", "fts5_memory_stats", "fts5_memory_doctor",
                         "fts5_memory_context"}
        monkeypatch.setattr(plugin, "_write_approval_aktiv", lambda: True)
        names = {s["name"] for s in provider.get_tool_schemas()}
        assert names == {"fts5_memory_search", "fts5_memory_add", "fts5_memory_list",
                         "fts5_memory_forget", "fts5_memory_stats", "fts5_memory_doctor",
                         "fts5_memory_context", "fts5_memory_pending"}
        for schema in provider.get_tool_schemas():
            assert schema["parameters"]["type"] == "object"

    def test_sync_turn_ist_harmlos(self, provider):
        provider.sync_turn("user text", "assistant text")
        assert provider.prefetch("Port") != ""


class TestPromptBlock:
    def test_leerer_store_kein_block(self, leer):
        assert leer.system_prompt_block() == ""

    def test_block_nennt_anzahl_und_bleibt_klein(self, provider):
        block = provider.system_prompt_block()
        # R26-B16: "suchbar" heisst gueltige Zeilen (ohne geschlossene Fassungen).
        assert "4 suchbare Eintraege" in block
        assert len(block) < 400


class TestPrefetch:
    def test_leerer_store_kein_kontext(self, leer):
        assert leer.prefetch("Firecrawl Port") == ""

    def test_ohne_treffer_kein_kontext(self, provider):
        assert provider.prefetch("Quantenphysik Wurmloch") == ""

    def test_treffer_im_budget(self, provider):
        block = provider.prefetch("Auf welchem Port laeuft die Firecrawl API?")
        assert "<fts5-memory>" in block and "</fts5-memory>" in block
        assert "3002" in block

    def test_budget_cap_wird_eingehalten(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "b.db"), "prefetchTokens": 40,
                         "maxHits": 10})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("x")
        for i in range(10):
            prov.handle_tool_call("fts5_memory_add",
                                  {"content": f"Port {3000 + i} gehoert zu Dienst Nummer {i} " * 3,
                                   "scope": "s"})
        block = prov.prefetch("Port Dienst")
        assert len(block) / 4 <= 60  # 40 Tokens Budget plus Tag-Overhead
        prov.shutdown()

    def test_budget_null_schaltet_ab(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "z.db"), "prefetchTokens": 0})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("x")
        prov.handle_tool_call("fts5_memory_add", {"content": "Port 3002"})
        assert prov.prefetch("Port") == ""
        prov.shutdown()

    def test_snippet_wird_gekuerzt(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "s.db"), "snippetChars": 50})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("x")
        prov.handle_tool_call("fts5_memory_add", {"content": "Port 3002 " + "fuellwort " * 80})
        block = prov.prefetch("Port")
        assert len(block) < 400
        prov.shutdown()

    def test_recall_status(self, provider):
        provider.prefetch("Firecrawl Port")
        status = provider.recall_status()
        if status is not None:  # im Standalone fehlt agent.memory_provider
            assert status.provider_label == "FTS5"


class TestTools:
    def test_search(self, provider):
        out = json.loads(provider.handle_tool_call("fts5_memory_search", {"query": "Storefront"}))
        assert out["results"] and "storefront" in out["results"][0]["content"]

    def test_search_ohne_treffer(self, provider):
        out = json.loads(provider.handle_tool_call("fts5_memory_search", {"query": "Wurmloch"}))
        assert out["results"] == [] and "hint" in out

    def test_add_idempotent(self, provider):
        args = {"content": "neuer Fakt zum Testen", "scope": "test"}
        first = json.loads(provider.handle_tool_call("fts5_memory_add", args))
        second = json.loads(provider.handle_tool_call("fts5_memory_add", args))
        assert first["added"] is True and second["added"] is False

    def test_list(self, provider):
        out = json.loads(provider.handle_tool_call("fts5_memory_list", {"limit": 2}))
        assert len(out["entries"]) == 2

    def test_forget(self, provider):
        hit = json.loads(provider.handle_tool_call("fts5_memory_search", {"query": "Storefront"}))
        entry_id = hit["results"][0]["id"]
        assert json.loads(provider.handle_tool_call("fts5_memory_forget", {"id": entry_id}))["deleted"]
        after = json.loads(provider.handle_tool_call("fts5_memory_search", {"query": "Storefront"}))
        assert after["results"] == []

    def test_stats(self, provider):
        out = json.loads(provider.handle_tool_call("fts5_memory_stats", {}))
        assert out["entries"] == 4 and "db_bytes" in out

    def test_unbekanntes_tool(self, provider):
        out = json.loads(provider.handle_tool_call("gibt_es_nicht", {}))
        assert "error" in out


class TestMemoryWriteSpiegelung:
    def test_add_wird_gespiegelt(self, provider):
        provider.on_memory_write("add", "memory", "Gespiegelter Fakt ueber Port 4711")
        hits = json.loads(provider.handle_tool_call("fts5_memory_search", {"query": "4711"}))
        assert hits["results"] and hits["results"][0]["source"] == "memory"

    def test_replace_ersetzt_alte_fassung(self, provider):
        """Ein memory-tool-patch kommt als action=replace; der alte Fakt muss verschwinden."""
        alt, neu = "Der Kennwert alpha lautet 8123", "Der Kennwert alpha lautet 8124"
        provider.on_memory_write("add", "memory", alt)
        provider.on_memory_write("replace", "memory", neu, {"previous_content": alt})
        inhalte = [r["content"] for r in provider._store_instance().search("Kennwert", limit=20)]
        assert any("8124" in c for c in inhalte)
        assert not any("8123" in c for c in inhalte)

    def test_remove_loescht_den_fakt(self, provider):
        provider.on_memory_write("add", "memory", "Ein Fakt der wieder verschwindet")
        provider.on_memory_write("remove", "memory", "",
                                 {"previous_content": "Ein Fakt der wieder verschwindet"})
        assert provider._store_instance().search("verschwindet", limit=20) == []

    def test_remove_ohne_previous_content_aendert_nichts(self, provider):
        """Ohne previous_content gibt es keine Identitaet — dann darf nichts geloescht werden."""
        provider.on_memory_write("add", "memory", "Ein Fakt der bleibt")
        provider.on_memory_write("remove", "memory", "")
        assert provider._store_instance().search("bleibt", limit=20)

    def test_unbekannte_action_aendert_nichts(self, provider):
        vorher = provider._store_instance().stats()["entries"]
        provider.on_memory_write("irgendwas_neues", "memory", "sollte ignoriert werden")
        assert provider._store_instance().stats()["entries"] == vorher

    def test_add_mit_datei_twin_wird_nicht_gespiegelt(self, provider):
        """Welle B/T4 (0.1.69): Datei-Origin ist Master — kein memory-tool-Dublett."""
        store = provider._store_instance()
        text = "Fakt der schon in MEMORY.md steht und gespiegelt wuerde"
        store.add(text, source="memory", origin="/home/jo/.hermes/memories/MEMORY.md",
                  scope="memory:7")
        vorher = store.stats()["entries"]
        provider.on_memory_write("add", "memory", text)
        assert store.stats()["entries"] == vorher
        zeilen = store._connect().execute(
            "SELECT count(*) FROM entries WHERE origin='memory-tool'").fetchone()[0]
        assert zeilen == 0

    def test_replace_mit_datei_twin_spiegelt_nicht(self, provider):
        alt = "Kalter Fakt 7711"
        neu = "Neuer Fakt 7712 steht in USER.md"
        provider.on_memory_write("add", "memory", alt)
        store = provider._store_instance()
        store.add(neu, source="user", origin="/tmp/x/memories/USER.md", scope="user:1")
        provider.on_memory_write("replace", "memory", neu, {"previous_content": alt})
        zeilen = store._connect().execute(
            "SELECT count(*) FROM entries WHERE origin='memory-tool' AND hash IN "
            "(SELECT hash FROM entries WHERE content=?)", (neu,)).fetchone()[0]
        assert zeilen == 0

    def test_memory_tool_fakt_ueberlebt_den_reindex(self, provider):
        """Regression: origin=memory-tool muss in PROTECTED_ORIGINS stehen.

        Vorher loeschte purge_missing_origins() jeden gespiegelten Fakt, weil der
        Origin weder geschuetzt noch eine Importer-Quelldatei war.
        """
        provider.on_memory_write("add", "memory", "Fakt der den Reindex ueberleben muss")
        store = provider._store_instance()
        store.replace_origins({"skills/x/SKILL.md": [
            {"content": "Ein Skill-Chunk mit ausreichend Text fuer den Index.",
             "source": "skill", "origin": "skills/x/SKILL.md", "scope": "x", "skill": "x"}]})
        store.purge_missing_origins({"skills/x/SKILL.md"})
        assert store.search("ueberleben", limit=20), "gespiegelter Fakt wurde vom Purge geloescht"

    def test_replace_laesst_dateiimport_unberuehrt(self, provider):
        """forget_content darf nur den memory-tool-Origin loeschen, nicht die Quelldatei."""
        store = provider._store_instance()
        geteilt = "Identischer Fakt aus Datei und memory-Tool"
        store.replace_origins({"skills/y/SKILL.md": [
            {"content": geteilt, "source": "skill", "origin": "skills/y/SKILL.md",
             "scope": "y", "skill": "y"}]})
        provider.on_memory_write("add", "memory", geteilt)
        provider.on_memory_write("remove", "memory", "", {"previous_content": geteilt})
        treffer = [r for r in store.search("Identischer Fakt", limit=20)
                   if r["origin"] == "skills/y/SKILL.md"]
        assert treffer, "Datei-Import wurde durch forget_content mitgeloescht"


class TestRegister:
    def test_register_ruft_ctx(self):
        class Ctx:
            def __init__(self):
                self.provider = None

            def register_memory_provider(self, provider):
                self.provider = provider

        ctx = Ctx()
        plugin.register(ctx)
        assert isinstance(ctx.provider, Fts5MemoryProvider)


class TestSearchToolBudget:
    """Das Tool liefert Snippets mit Budget statt roher Chunks (bis 9 KB pro Treffer)."""

    def test_search_tool_budget(self, provider):
        import json

        store = provider._store_instance()
        for i in range(8):
            store.add(f"Port 3002 Fakt {i} " + "details " * 100)
        out = provider.handle_tool_call("fts5_memory_search",
                                        {"query": "Port 3002", "limit": 10})
        data = json.loads(out)
        assert len(out) <= 6500, f"{len(out)} Zeichen Antwort"
        assert data["results"], "es muss Treffer geben"
        assert all(len(r["content"]) <= 401 for r in data["results"])

    def test_search_tool_snippet_null_gibt_vollen_chunk(self, provider):
        import json

        provider._store_instance().add("Port 3002 " + "y" * 900)
        out = provider.handle_tool_call("fts5_memory_search",
                                        {"query": "Port 3002", "snippet": 0})
        inhalt = json.loads(out)["results"][0]["content"]
        assert len(inhalt) > 800

    def test_search_tool_max_chars_begrenzt_trefferzahl(self, provider):
        import json

        store = provider._store_instance()
        for i in range(10):
            store.add(f"Port 3002 Eintrag {i} " + "z" * 500)
        out = provider.handle_tool_call("fts5_memory_search",
                                        {"query": "Port 3002", "limit": 10, "max_chars": 1000})
        data = json.loads(out)
        # Budget ist hart: auch der erste Treffer wird gekuerzt statt durchgereicht.
        assert data["chars"] <= 1000
        assert len(out) < 2600
        assert all(len(r["content"]) <= 401 for r in data["results"])


class TestAnswerTypeBoost:
    """Antworttyp-Regel: Port-Frage -> Zahl im Chunk, Unit-Frage -> .service im Chunk."""

    def test_erkennt_port_und_unit_fragen(self):
        assert plugin.answer_type("Auf welchem Port laeuft die Honcho-API?") == "port"
        assert plugin.answer_type("Wie heisst die systemd-Unit fuer Dovecot?") == "unit"
        assert plugin.answer_type("Welche .service betreibt IMAP?") == "unit"

    def test_pfad_fragen_bekommen_typen(self):
        # Historie: eine breite Datei-Regel kostete im 88er-Set 2 Fragen und wurde
        # deshalb NICHT umgesetzt. V11 (01.12.2026) hat sie neu gebaut — zusammen mit
        # dem Fenster-Anker: der Typ sortiert nicht nur um, er zentriert das Snippet
        # auf den Pfad. Gemessen: 39/45 (86,7 %) -> 41/45 (91,1 %), Rauschen
        # 15/15 Kombinationen unveraendert >= 86 %. Ohne Anker kostete dieselbe Regel
        # F07/U04 — die Umsortierung allein war das Problem, nicht der Typ.
        assert plugin.answer_type("Wo liegt die Honcho-Config?") == "pfad"
        assert plugin.answer_type("In welcher Datei steht das Passwort?") == "pfad"
        assert plugin.answer_type("") == ""

    def test_unit_treffer_werden_nach_vorn_sortiert(self):
        hits = [{"id": 1, "content": "Dovecot laeuft als Dienst"}, {"id": 2, "content": "dovecot.service"}]
        sortiert = plugin.prefer_answer_type("unit", hits)
        assert [h["id"] for h in sortiert] == [2, 1]

    def test_port_treffer_werden_nach_vorn_sortiert(self):
        hits = [{"id": 1, "content": "irgendwas ohne Ziffern"}, {"id": 2, "content": "lauscht auf 8891"}]
        assert [h["id"] for h in plugin.prefer_answer_type("port", hits)] == [2, 1]

    def test_ohne_passenden_treffer_bleibt_die_liste_unveraendert(self):
        hits = [{"id": 1, "content": "kein Dienst"}, {"id": 2, "content": "auch keiner"}]
        assert [h["id"] for h in plugin.prefer_answer_type("unit", hits)] == [1, 2]
        assert plugin.prefer_answer_type("", hits) == hits
        assert plugin.prefer_answer_type("port", []) == []

    def test_prefetch_bevorzugt_die_unit_und_laesst_sich_abschalten(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "q.db"), "prefetchTokens": 400,
                         "maxHits": 1, "snippetChars": 200})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("test")
        store = prov._store_instance()
        # Der bm25-beste Chunk nennt die Unit NICHT beim Namen, der zweite schon.
        store.add("Die systemd-Unit fuer Honcho laeuft stabil", scope="a")
        store.add("honcho-api.service ist aktiv", scope="b")
        boost = prov.prefetch("Wie heisst die systemd-Unit fuer Honcho?")
        assert "honcho-api.service" in boost
        prov._settings["answerTypeBoost"] = False
        ohne = prov.prefetch("Wie heisst die systemd-Unit fuer Honcho?")
        assert "honcho-api.service" not in ohne
        assert "systemd-Unit fuer Honcho" in ohne
        prov.shutdown()


class TestMissLogVerdrahtung:
    """prefetch und Suchtool schreiben eine Zeile ins query_log."""

    def _prov(self, tmp_path, **extra):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "ml.db")})
        settings.update(extra)
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s-live")
        prov._store_instance().add("Firecrawl laeuft auf Port 3002", scope="fc")
        return prov

    def test_prefetch_loggt(self, tmp_path):
        prov = self._prov(tmp_path)
        prov.prefetch("Port 3002")
        zeilen = prov._store_instance().query_log(limit=5)
        assert zeilen and zeilen[0]["channel"] == "prefetch"
        assert zeilen[0]["query"] == "Port 3002" and zeilen[0]["max_hits"] >= 1
        prov.shutdown()

    def test_tool_loggt(self, tmp_path):
        prov = self._prov(tmp_path)
        prov.handle_tool_call("fts5_memory_search", {"query": "Port 3002"})
        zeilen = prov._store_instance().query_log(limit=5)
        assert any(z["channel"] == "tool" for z in zeilen)
        prov.shutdown()

    def test_abschaltbar(self, tmp_path):
        prov = self._prov(tmp_path, queryLog=False)
        prov.prefetch("Port 3002")
        prov.handle_tool_call("fts5_memory_search", {"query": "Port 3002"})
        assert prov._store_instance().query_log_stats()["queries"] == 0
        prov.shutdown()

    def test_miss_wird_als_leer_gezaehlt(self, tmp_path):
        prov = self._prov(tmp_path)
        prov.prefetch("voelliger unsinn qwertzuiop")
        st = prov._store_instance().query_log_stats()
        assert st["queries"] == 1 and st["without_hits"] == 1
        prov.shutdown()


class TestSessionEnd:
    def test_retten_bezeichner_am_ende(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "se.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("ende-1")
        prov.on_session_end([{"role": "user", "content": "nginx.service auf Port 8443"}])
        treffer = prov._store_instance().search("nginx.service")
        assert treffer and treffer[0]["origin"] == "session:ende-1"
        assert "am Ende" in treffer[0]["content"]
        # ohne Bezeichner kein Eintrag
        prov.on_session_end([{"role": "user", "content": "nur gequatsche"}])
        assert prov._store_instance().query_log_stats()["queries"] == 0
        prov.shutdown()


class TestProfileBinding:
    """Jedes Profil bekommt seine eigene Store-Datei, das Default-Profil bleibt unberuehrt."""

    def test_default_profil_behaelt_den_pfad(self):
        assert plugin._profile_db_path(os.path.expanduser("~/.hermes")) == plugin.DEFAULT_DB

    def test_anderes_profil_bekommt_eigene_db(self, tmp_path):
        home = str(tmp_path / "profiles" / "benchmark")
        assert plugin._profile_db_path(home) == os.path.join(home, "fts5_memory", "memory.db")

    def test_leeres_home_liefert_leeren_pfad(self):
        assert plugin._profile_db_path("") == ""

    def test_initialize_bindet_das_profil(self, tmp_path):
        home = str(tmp_path / "profiles" / "benchmark")
        settings = dict(DEFAULTS)
        settings["profileIsolation"] = True
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s1", hermes_home=home)
        assert prov._settings["dbPath"] == os.path.join(home, "fts5_memory", "memory.db")
        prov.shutdown()

    def test_ohne_isolation_bleibt_die_gemeinsame_db(self, tmp_path):
        # Default: importer/fts5_reindex.py kennen nur den Default-Pfad — eine isolierte DB
        # bliebe leer, deshalb bleibt es ohne Opt-in bei der geteilten Datei.
        settings = dict(DEFAULTS)
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s1", hermes_home=str(tmp_path / "profiles" / "benchmark"))
        assert prov._settings["dbPath"] == plugin.DEFAULT_DB
        prov.on_profile_created("benchmark", str(tmp_path / "profiles" / "neu"))
        assert not (tmp_path / "profiles" / "neu" / "fts5_memory").exists()
        prov.shutdown()

    def test_expliziter_dbpath_gewinnt(self, tmp_path):
        settings = dict(DEFAULTS)
        settings["dbPath"] = str(tmp_path / "eigene.db")
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s1", hermes_home=str(tmp_path / "profiles" / "x"))
        assert prov._settings["dbPath"] == str(tmp_path / "eigene.db")
        prov.shutdown()

    def test_profil_anlegen_und_umbenennen(self, tmp_path):
        settings = dict(DEFAULTS)
        settings["profileIsolation"] = True
        prov = Fts5MemoryProvider(settings)
        alt_home = str(tmp_path / "profiles" / "alt")
        prov.on_profile_created("alt", alt_home)
        alt_db = os.path.join(alt_home, "fts5_memory", "memory.db")
        assert os.path.isdir(os.path.dirname(alt_db))
        with open(alt_db, "wb") as fh:
            fh.write(b"SQLite format 3\x00")
        with open(alt_db + "-wal", "wb") as fh:
            fh.write(b"wal")
        neu_home = str(tmp_path / "profiles" / "neu")
        prov.on_profile_renamed("alt", "neu", neu_home)
        assert os.path.exists(os.path.join(neu_home, "fts5_memory", "memory.db"))
        assert os.path.exists(os.path.join(neu_home, "fts5_memory", "memory.db-wal"))
        assert not os.path.exists(alt_db)
        prov.shutdown()

    def test_umbenennen_ueberschreibt_kein_ziel(self, tmp_path):
        settings = dict(DEFAULTS)
        prov = Fts5MemoryProvider(settings)
        alt_home = str(tmp_path / "profiles" / "alt")
        neu_home = str(tmp_path / "profiles" / "neu")
        for home, inhalt in ((alt_home, b"alt"), (neu_home, b"neu")):
            os.makedirs(os.path.join(home, "fts5_memory"), exist_ok=True)
            with open(os.path.join(home, "fts5_memory", "memory.db"), "wb") as fh:
                fh.write(inhalt)
        prov.on_profile_renamed("alt", "neu", neu_home)
        with open(os.path.join(neu_home, "fts5_memory", "memory.db"), "rb") as fh:
            assert fh.read() == b"neu"
        prov.shutdown()


class TestDelegationHook:
    def _prov(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "d.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s1")
        return prov

    def test_schreibt_ergebnis_mit_origin(self, tmp_path):
        prov = self._prov(tmp_path)
        prov.on_delegation("Pruefe Ports", "Der Dienst laeuft auf Port 8891.", child_session_id="c1")
        hits = prov._store_instance().search("Port 8891", limit=3)
        assert hits and hits[0]["origin"] == "delegation:c1"
        assert "Pruefe Ports" in hits[0]["content"]
        prov.shutdown()

    def test_leeres_ergebnis_schreibt_nichts(self, tmp_path):
        prov = self._prov(tmp_path)
        prov.on_delegation("egal", "   ")
        assert prov._store_instance().stats()["entries"] == 0
        prov.shutdown()

    def test_idempotent_und_gekuerzt(self, tmp_path):
        prov = self._prov(tmp_path)
        text = "\n".join(f"Zeile {i} mit Inhalt und etwas Text" for i in range(400))
        prov.on_delegation("lang", text, child_session_id="c2")
        erste = prov._store_instance().stats()["entries"]
        prov.on_delegation("lang", text, child_session_id="c2")
        assert prov._store_instance().stats()["entries"] == erste
        gesamt = sum(len(h["content"]) for h in
                     prov._store_instance().search("Zeile", limit=50)
                     if h["origin"] == "delegation:c2")
        assert gesamt <= plugin.MAX_DELEGATION_CHARS + 400
        prov.shutdown()


class TestPreCompressHook:
    def test_liefert_leeren_string_und_retten_bezeichner(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "p.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("sess-42")
        messages = [{"role": "user",
                     "content": "dovecot.service auf Port 8891, Config /etc/dovecot/dovecot.conf"}]
        assert prov.on_pre_compress(messages) == ""
        eintraege = prov._store_instance().search("dovecot.service")
        assert eintraege
        inhalt = eintraege[0]["content"]
        assert "dovecot.service" in inhalt and "8891" in inhalt
        assert eintraege[0]["origin"] == "session:sess-42"
        prov.shutdown()

    def test_parts_liste_im_content(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "p2.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s2")
        prov.on_pre_compress([{"role": "user",
                               "content": [{"type": "text",
                                            "text": "redis-server.service laeuft"}]}])
        assert prov._store_instance().search("redis-server.service")
        prov.shutdown()

    def test_ohne_bezeichner_kein_eintrag(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "p3.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s3")
        assert prov.on_pre_compress([{"role": "user", "content": "nur prose, keine fakten"}]) == ""
        assert prov._store_instance().stats()["entries"] == 0
        prov.shutdown()

    def test_lange_zeile_und_fremde_messages(self):
        assert plugin._chunk_text("x" * 2500, 1000)
        assert all(len(b) <= 1000 for b in plugin._chunk_text("x" * 2500, 1000))
        assert plugin._chunk_text("") == []
        assert plugin._messages_text(["kein dict", {"content": None}, {"content": [{"kein": "text"}]}]) == ""
        assert plugin._extract_identifiers("") == []


class TestSessionSwitch:
    def test_setzt_zaehler_zurueck(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "s.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("alt")
        prov._store_instance().add("Ein Fakt ueber Port 8891 laeuft", scope="x")
        prov.prefetch("Port 8891")
        assert prov._last_hits >= 1
        prov.on_session_switch("neu", parent_session_id="alt", reset=True, rewound=False)
        assert prov._session_id == "neu" and prov._last_hits == 0
        prov.shutdown()


class TestContextTool:
    def _prov(self, tmp_path):
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "c.db")})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s1")
        store = prov._store_instance()
        ids = [store.add(f"Abschnitt {i}: Detail {i}", source="reference",
                         origin="/tmp/datei.md", scope="ref") for i in range(3)]
        return prov, ids

    def test_schema_enthalten(self, tmp_path):
        prov, _ = self._prov(tmp_path)
        namen = {s["name"] for s in prov.get_tool_schemas()}
        assert "fts5_memory_context" in namen
        prov.shutdown()

    def test_liefert_nachbarn(self, tmp_path):
        prov, ids = self._prov(tmp_path)
        payload = json.loads(prov.handle_tool_call("fts5_memory_context",
                                                  {"id": ids[1], "span": 1}))
        assert payload["parent"]["id"] == ids[1]
        assert {n["id"] for n in payload["neighbors"]} == {ids[0], ids[2]}
        assert payload["origin"] == "/tmp/datei.md"
        prov.shutdown()

    def test_unbekannte_id_und_fehlende_id(self, tmp_path):
        prov, _ = self._prov(tmp_path)
        assert "error" in json.loads(prov.handle_tool_call("fts5_memory_context", {}))
        assert "error" in json.loads(prov.handle_tool_call("fts5_memory_context", {"id": 999999}))
        prov.shutdown()

    def test_eintrag_ohne_origin_hat_keine_nachbarn(self, tmp_path):
        prov, _ = self._prov(tmp_path)
        store = prov._store_instance()
        solo = store.add("Fakt ohne Quelldatei", source="manual", origin="")
        assert store.neighbors(solo) == []
        assert store.neighbors(999999) == []
        prov.shutdown()


class TestBackupPaths:
    """backup_paths() muss ohne initialize() funktionieren — Hermes ruft es beim Backup."""

    def test_zeigt_auf_die_konfigurierte_db(self, provider, tmp_path):
        """Erster Pfad ist immer die DB; -wal/-shm folgen nur, wenn sie existieren."""
        pfade = provider.backup_paths()
        assert pfade[0] == os.path.abspath(os.path.join(tmp_path, "p.db"))

    def test_funktioniert_ohne_initialize_und_ohne_datei(self, tmp_path):
        settings = dict(DEFAULTS)
        settings["dbPath"] = os.path.join(tmp_path, "gibtsnochnicht.db")
        prov = Fts5MemoryProvider(settings)
        assert prov.backup_paths() == [os.path.abspath(os.path.join(tmp_path, "gibtsnochnicht.db"))]

    def test_faellt_ohne_dbpath_auf_default_zurueck(self, monkeypatch):
        """Ohne dbPath wird der Default deklariert (hier: kuenstliche Home-Basis).

        Die autouse-Fixture _home_grenze_neutral setzt HERMES_HOME auf einen Pfad, der
        den Default nicht enthaelt — deshalb gilt er als "ausserhalb" und wird gemeldet.
        Dass der echte Default (in HERMES_HOME) NICHT doppelt deklariert wird, prueft
        tests/test_hunt_r4.py::test_r48.

        Hermetisch: os.path.exists wird gepatcht, sonst haengt das Ergebnis davon ab,
        ob auf dieser Maschine gerade eine echte DB mit WAL liegt.
        """
        default = os.path.abspath(os.path.expanduser(DEFAULTS["dbPath"]))
        monkeypatch.setattr(os.path, "exists", lambda p: p == default)
        prov = Fts5MemoryProvider({})
        assert prov.backup_paths() == [default]


class TestBackupWAL:
    """P1 aus BUGHUNT-2026-11-21-runde2.md: ein Backup ohne -wal ist leer.

    Der Store laeuft im WAL-Modus. Vorher lieferte backup_paths() nur die
    Hauptdatei; eine Kopie enthielt bei einem frischen Store nicht einmal die
    Tabelle entries.
    """

    def test_backup_enthaelt_die_wal_datei(self, tmp_path):
        db = os.path.join(tmp_path, "w.db")
        prov = Fts5MemoryProvider({"dbPath": db})
        prov.initialize("test")
        prov.handle_tool_call("fts5_memory_add", {"content": "Ein Fakt" * 20, "source": "manual"})
        try:
            pfade = prov.backup_paths()
            assert os.path.abspath(db) in pfade
            assert any(p.endswith("-wal") for p in pfade), f"WAL fehlt: {pfade}"
        finally:
            prov.shutdown()

    def test_kopie_aller_pfade_ist_lesbar_und_vollstaendig(self, tmp_path):
        """Ende-zu-Ende: was backup_paths() nennt, ergibt eine lesbare Kopie."""
        db = os.path.join(tmp_path, "w2.db")
        prov = Fts5MemoryProvider({"dbPath": db})
        prov.initialize("test")
        for i in range(5):
            prov.handle_tool_call("fts5_memory_add",
                                  {"content": f"Fakt Nummer {i} " + "y" * 80, "source": "manual"})
        erwartet = prov._store_instance().stats()["entries"]

        ziel = tmp_path / "kopie"
        ziel.mkdir()
        for pfad in prov.backup_paths():
            shutil.copy2(pfad, ziel / os.path.basename(pfad))
        prov.shutdown()

        conn = sqlite3.connect(str(ziel / "w2.db"))
        try:
            anzahl = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        finally:
            conn.close()
        assert anzahl == erwartet


class TestMissLogNachBudget:
    """P3 aus BUGHUNT-2026-11-21-runde2.md: das Log zaehlte vor dem Budget-Cut.

    Gemessen vor dem Fix: Log 4 Treffer, im Block standen 2. Das Gold-Set wird
    aus dieser Statistik gebaut, deshalb muss sie zeigen, was der Agent sah.
    """

    def test_log_zaehlt_nur_gezeigte_treffer(self, tmp_path):
        db = os.path.join(tmp_path, "log.db")
        prov = Fts5MemoryProvider({"dbPath": db, "prefetchTokens": 30,
                                   "maxHits": 4, "snippetChars": 60})
        prov.initialize("test")
        for i in range(4):
            prov.handle_tool_call("fts5_memory_add",
                                  {"content": f"Port {8000 + i} gehoert zu Dienst {i}",
                                   "source": "manual"})

        block = prov.prefetch("Port")
        im_block = len([z for z in block.splitlines() if z.startswith("- [")])
        try:
            roh = prov._store_instance()._connect().execute(
                "SELECT hits FROM query_log ORDER BY id DESC LIMIT 1").fetchone()
            geloggt = roh[0] if roh else None
        finally:
            prov.shutdown()

        assert im_block > 0, "Testaufbau: mindestens ein Treffer muss sichtbar sein"
        assert geloggt == im_block, f"Log sagt {geloggt}, sichtbar waren {im_block}"


class TestHuntRegressionen:
    """Regressionen aus dem Bug-Hunt 2026-11-21 (Belege: BUGHUNT-2026-11-21.md)."""

    def test_prefetch_bricht_bei_kaputten_settings_nicht(self, tmp_path):
        """P2: prefetchTokens: 'viel' warf ValueError in jedem Turn."""
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "kaputt.db"),
                         "prefetchTokens": "viel", "minScore": "hoch"})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s")
        prov.handle_tool_call("fts5_memory_add", {"content": "Port 3002 gehoert zu Firecrawl"})
        treffer = prov.prefetch("Port 3002")  # darf nicht werfen
        assert "3002" in treffer, "Default-Budget muss trotz kaputter Settings greifen"
        prov.shutdown()

    def test_snippet_null_liefert_den_vollen_text(self):
        """INFO: _snippet(text, 0) lieferte '…' statt des Inhalts."""
        assert plugin._snippet("Ein Fakt mit Port 3002", 0) == "Ein Fakt mit Port 3002"

    def test_miss_log_zaehlt_nur_was_im_block_steht(self, tmp_path):
        """P3: minScore filterte alles weg, das Log meldete trotzdem Treffer."""
        settings = dict(DEFAULTS)
        settings.update({"dbPath": os.path.join(tmp_path, "log.db"), "minScore": 99.0})
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s")
        prov.handle_tool_call("fts5_memory_add", {"content": "Port 3002 gehoert zu Firecrawl"})
        assert prov.prefetch("Port 3002") == ""
        zeilen = prov._store_instance().query_log(limit=5)
        assert zeilen and zeilen[0]["max_hits"] == 0, \
            "das Log darf keine unsichtbaren Treffer zaehlen"
        prov.shutdown()

    def test_erster_treffer_wird_aufs_budget_gekuerzt(self, tmp_path):
        """P3: der erste Treffer sprengte max_chars unbegrenzt (100 -> 9127 Zeichen)."""
        settings = dict(DEFAULTS)
        settings["dbPath"] = os.path.join(tmp_path, "budget.db")
        prov = Fts5MemoryProvider(settings)
        prov.initialize("s")
        prov.handle_tool_call("fts5_memory_add", {"content": "RIESEN " + "y" * 9000})
        daten = json.loads(prov.handle_tool_call(
            "fts5_memory_search", {"query": "RIESEN", "max_chars": 500, "snippet": 0}))
        assert daten["chars"] <= 500
        assert len(daten["results"]) == 1
        assert daten["results"][0]["content"].endswith("…")
        prov.shutdown()
