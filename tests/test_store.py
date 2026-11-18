"""Tests fuer den FTS5-Store: Schema, Dedupe, BM25-Ranking, Query-Aufbereitung."""
import os

import pytest

from store import STOPWORDS, Store, build_match_query


@pytest.fixture()
def store(tmp_path):
    s = Store(os.path.join(tmp_path, "test.db"))
    yield s
    s.close()


class TestMatchQuery:
    def test_stopwords_werden_entfernt(self):
        q = build_match_query("Auf welchem Port laeuft die Firecrawl API?")
        assert "port" in q and "firecrawl" in q and "api" in q
        for stop in ("welchem", "laeuft", "die", "auf"):
            assert f'"{stop}"' not in q

    def test_praefix_or_verknuepfung(self):
        assert build_match_query("honcho api") == '"honcho"* OR "api"*'

    def test_sonderzeichen_werden_entschaerft(self):
        q = build_match_query('FTS5 "MATCH" (foo) NEAR/2 bar:')
        # Anfuehrungszeichen und Klammern duerfen die FTS5-Syntax nicht aufbrechen
        assert q.count('"') == 2 * len(q.split(" OR "))
        assert "(" not in q.split(" OR ")[0] and ")" not in q.split(" OR ")[0]
        assert '"match"' in q  # Query wird kleingeschrieben

    def test_nur_stopwords_ergibt_leer(self):
        assert build_match_query("wo ist der die das was") == ""

    def test_leere_eingabe(self):
        assert build_match_query("") == ""
        assert build_match_query(None) == ""

    def test_duplikate_werden_zusammengefasst(self):
        assert build_match_query("port port PORT") == '"port"*'


class TestStore:
    def test_add_und_dedupe(self, store):
        assert store.add("Firecrawl API auf Port 3002") == 1
        assert store.add("Firecrawl API auf Port 3002") is None
        assert store.add("Firecrawl API auf Port 3002  ") is None  # nur Whitespace anders
        assert store.stats()["entries"] == 1

    def test_leerer_inhalt_wird_ignoriert(self, store):
        assert store.add("") is None
        assert store.add("   ") is None
        assert store.stats()["entries"] == 0

    def test_search_findet_exakten_string(self, store):
        store.add("Firecrawl API laeuft auf Port 3002", source="skill")
        store.add("Der Storefront liegt unter /opt/storefront", source="skill")
        hits = store.search("Port 3002")
        assert len(hits) == 1
        assert "3002" in hits[0]["content"]

    def test_ranking_best_treffer_zuerst(self, store):
        store.add("Honcho ist ein Dienst")
        store.add("honcho-api.service und honcho-deriver.service laufen auf dem Server")
        hits = store.search("honcho service unit")
        assert len(hits) >= 2
        assert hits[0]["score"] <= hits[-1]["score"]  # bm25 ist negativ
        assert "honcho-api.service" in hits[0]["content"]

    def test_scope_filter(self, store):
        store.add("Port 3002 ist Firecrawl", scope="firecrawl")
        store.add("Port 3002 ist auch sonst wo", scope="anderes")
        assert len(store.search("Port 3002", scope="firecrawl")) == 1

    def test_limit(self, store):
        for i in range(10):
            store.add(f"Treffer Nummer {i} zum Thema Port")
        assert len(store.search("Port", limit=3)) == 3

    def test_forget(self, store):
        entry_id = store.add("Wieder zu loeschen")
        assert store.forget(entry_id) is True
        assert store.forget(entry_id) is False
        assert store.stats()["entries"] == 0

    def test_forget_origin(self, store):
        store.add("A", origin="skills/x.md")
        store.add("B", origin="skills/x.md")
        store.add("C", origin="skills/y.md")
        assert store.forget_origin("skills/x.md") == 2
        assert store.stats()["entries"] == 1

    def test_list_recent_chronologisch(self, store):
        store.add("erster")
        store.add("zweiter")
        rows = store.list_recent(limit=5)
        assert rows[0]["content"] == "zweiter"

    def test_stats(self, store):
        store.add("A", source="skill", scope="s1")
        store.add("B", source="memory", scope="s2")
        stats = store.stats()
        assert stats["entries"] == 2
        assert stats["by_source"]["skill"] == 1
        assert stats["db_bytes"] > 0

    def test_add_many(self, store):
        added = store.add_many([{"content": "x1"}, {"content": "x2"}, {"content": "x1"}])
        assert added == 2

    def test_get(self, store):
        entry_id = store.add("nachschlagen")
        row = store.get(entry_id)
        assert row["content"] == "nachschlagen"
        assert store.get(9999) is None

    def test_kaputte_query_kein_crash(self, store):
        store.add("irgendwas")
        assert store.search("!!!(((***") == []

    def test_umlaut_toleranz(self, store):
        store.add("Das Buero liegt in der Naehe der Kueche")
        assert store.search("Büro") != [] or store.search("buero") != []

    def test_persistenz_ueber_instanzen(self, tmp_path):
        path = os.path.join(tmp_path, "persist.db")
        s1 = Store(path)
        s1.add("bleibt erhalten")
        s1.close()
        s2 = Store(path)
        assert s2.stats()["entries"] == 1
        s2.close()

    def test_stopword_liste_hat_keine_fachbegriffe(self):
        for fachbegriff in ("port", "pfad", "systemd", "medusa", "honcho", "nginx", "skill"):
            assert fachbegriff not in STOPWORDS

    def test_store_ist_threaduebergreifend_nutzbar(self, tmp_path):
        """Regression: Hermes ruft prefetch() und Tools aus verschiedenen Threads auf."""
        import threading

        store = Store(os.path.join(tmp_path, "threads.db"))
        store.add("Firecrawl API laeuft auf Port 3002", source="skill")
        errors = []

        def worker(q):
            try:
                if not store.search(q):
                    errors.append(f"kein Treffer fuer {q}")
                store.add(f"neuer Fakt aus Thread zu {q}", source="manual")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=worker, args=(f"thread{i} Port 3002",)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == [], errors
        assert store.stats()["entries"] >= 5
        store.close()


class TestStoreRandfaelle:
    def test_search_bei_kaputtem_fts_index_gibt_leere_liste(self, store):
        # FTS-Tabelle weg -> sqlite3.OperationalError, Suche darf nicht crashen
        store._connect().execute("DROP TABLE entries_fts")
        assert store.search("Port 3002") == []

    def test_list_recent_mit_scope(self, store):
        store.add("Fakt im Scope skill", source="skill", scope="skill")
        store.add("Fakt im Scope memory", source="memory", scope="memory")
        treffer = store.list_recent(limit=5, scope="skill")
        assert len(treffer) == 1
        assert treffer[0]["scope"] == "skill"
        assert store.list_recent(limit=5) != []
