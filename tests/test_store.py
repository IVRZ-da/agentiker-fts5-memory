"""Tests fuer den FTS5-Store: Schema, Dedupe, BM25-Ranking, Query-Aufbereitung."""
import contextlib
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

    def test_kaputter_index_wird_gemeldet_und_geloggt(self, store, caplog):
        """Ein Infrastrukturfehler darf nicht wie 'keine Treffer' aussehen."""
        store._connect().execute("DROP TABLE entries_fts")
        with caplog.at_level("WARNING"):
            store.search("Port 3002")
        assert store.last_error is not None
        assert "no such table" in store.last_error.lower()
        assert any("SUCHINDEX" in r.message for r in caplog.records), \
            "Infrastrukturfehler wurde nicht geloggt"

    def test_fts_syntaxfehler_bleibt_still(self, store):
        """Ein kaputter MATCH-Ausdruck ist erwartbar und darf kein Alarm sein."""
        store.add("Port 3002 gehoert zu Firecrawl")
        assert store._run_match('"unbalanced', 10) == []
        assert store.last_error is None

    def test_erfolgreiche_suche_laesst_last_error_leer(self, store):
        store.add("Port 3002 gehoert zu Firecrawl")
        assert store.search("Port 3002")
        assert store.last_error is None

    def test_query_terms_ohne_toten_zweig(self):
        from store import query_terms

        assert query_terms("Port 3002") == ["port", "3002"]
        assert query_terms("a b c") == []  # einstellige Terme fallen ueber MIN_TOKEN raus
        assert query_terms("") == []
        assert query_terms(None) == []

    def test_close_schliesst_verbindungen_aller_threads(self, tmp_path):
        """close() muss auch die Verbindung eines Worker-Threads schliessen."""
        import threading

        from store import Store

        store = Store(str(tmp_path / "threads.db"))
        gesehen = {}

        def worker():
            store.add("Fakt aus dem Worker-Thread")
            gesehen["conn"] = store._connect()

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join()
        worker_conn = gesehen["conn"]
        store.close()
        assert store._all_conns == []
        # Eine geschlossene Connection wirft beim Benutzen ProgrammingError
        with pytest.raises(Exception):
            worker_conn.execute("SELECT 1")

    def test_list_recent_mit_scope(self, store):
        store.add("Fakt im Scope skill", source="skill", scope="skill")
        store.add("Fakt im Scope memory", source="memory", scope="memory")
        treffer = store.list_recent(limit=5, scope="skill")
        assert len(treffer) == 1
        assert treffer[0]["scope"] == "skill"
        assert store.list_recent(limit=5) != []


ALT_SCHEMA = """
CREATE TABLE entries (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT    NOT NULL,
  source     TEXT    NOT NULL DEFAULT 'manual',
  origin     TEXT    NOT NULL DEFAULT '',
  scope      TEXT    NOT NULL DEFAULT '',
  content    TEXT    NOT NULL,
  hash       TEXT    NOT NULL UNIQUE
);
CREATE VIRTUAL TABLE entries_fts USING fts5(
  content, scope, content='entries', content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);
CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
END;
CREATE TRIGGER entries_au AFTER UPDATE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, content, scope)
    VALUES('delete', old.id, old.content, old.scope);
  INSERT INTO entries_fts(rowid, content, scope) VALUES (new.id, new.content, new.scope);
END;
"""

ALT_EINTRAEGE = [
    # (content, origin, scope) — so wie der alte Importer sie geschrieben hat
    ("Firecrawl API laeuft auf Port 3002", "skills/ivory-green/demo-skill/references/api.md",
     "references"),
    ("honcho-api.service laeuft nicht mehr", "skills/devops/demo-skill/SKILL.md", "demo-skill"),
    ("MEMORY.md Block ohne Skill", "/home/jo/.hermes/memories/MEMORY.md", "memory:1"),
]


def _alte_db(path):
    """Legt einen Store im Schema von 0.1.2 an (ohne skill-Spalte)."""
    import hashlib
    import sqlite3

    conn = sqlite3.connect(path)
    conn.executescript(ALT_SCHEMA)
    for content, origin, scope in ALT_EINTRAEGE:
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, content, hash) "
            "VALUES('2026-01-01T00:00:00', 'skill', ?, ?, ?, ?)",
            (origin, scope, content, hashlib.sha1(content.encode()).hexdigest()))
    conn.commit()
    return conn


class TestSkill:
    """skill-Spalte: Filter fuer references-Chunks, ohne das BM25-Ranking zu verschieben."""

    def test_skill_from_origin(self):
        from store import skill_from_origin

        # Mit Kategorieordner
        assert skill_from_origin("skills/ivory-green/medusa-v2/SKILL.md") == "medusa-v2"
        assert skill_from_origin("skills/devops/nginx/references/x.md") == "nginx"
        # Ohne Kategorieordner: frueher "SKILL.md" bzw. "references"
        assert skill_from_origin("skills/yuanbao/SKILL.md") == "yuanbao"
        assert skill_from_origin("skills/yuanbao/references/api.md") == "yuanbao"
        assert skill_from_origin("skills/admin-ui-shared-components/SKILL.md") == \
            "admin-ui-shared-components"
        # Keine Skill-Quelle
        assert skill_from_origin("/home/jo/.hermes/memories/MEMORY.md") == ""
        assert skill_from_origin("tool") == ""
        assert skill_from_origin("") == ""

    def test_backfill_korrigiert_falsche_skill_namen(self, tmp_path):
        """Regression: Bestandszeilen mit skill='SKILL.md' werden beim Oeffnen korrigiert."""
        import sqlite3 as sq

        from store import Store

        db = str(tmp_path / "alt.db")
        # Alt-Stand simulieren: Schema vorhanden, skill-Werte falsch, KEIN Backfill-Marker
        # (so sieht ein Store aus, der zuletzt mit 0.1.3 geschrieben wurde).
        Store(db).close()
        conn = sq.connect(db)
        conn.execute("DELETE FROM meta WHERE key='skill_backfill_version'")
        for content, origin, falsch in [
            ("Chunk eins aus yuanbao", "skills/yuanbao/SKILL.md", "SKILL.md"),
            ("Chunk zwei aus yuanbao", "skills/yuanbao/references/api.md", "references"),
            ("Chunk drei mit Kategorie", "skills/devops/nginx/SKILL.md", "nginx"),
        ]:
            conn.execute(
                "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
                "VALUES('2026-01-01T00:00:00','skill',?,?,?,?,?)",
                (origin, "", falsch, content, content))
        conn.commit()
        conn.close()

        neu = Store(db)  # Migration laeuft beim Oeffnen
        namen = {(r["origin"], r["skill"]) for r in neu.list_recent(limit=10)}
        neu.close()
        assert ("skills/yuanbao/SKILL.md", "yuanbao") in namen
        assert ("skills/yuanbao/references/api.md", "yuanbao") in namen
        assert ("skills/devops/nginx/SKILL.md", "nginx") in namen
        assert all(s != "SKILL.md" and s != "references" for _, s in namen)

    def test_backfill_laeuft_nur_einmal(self, tmp_path):
        """Der Versionsmarker verhindert wiederholte Full-Scans."""
        import sqlite3 as sq

        from store import SKILL_BACKFILL_VERSION, Store

        db = str(tmp_path / "marker.db")
        Store(db).close()
        conn = sq.connect(db)
        conn.execute("DELETE FROM meta WHERE key='skill_backfill_version'")
        conn.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
            "VALUES('2026-01-01T00:00:00','skill','skills/yuanbao/SKILL.md','','SKILL.md','x','h1')")
        conn.commit()
        conn.close()

        Store(db).close()  # erster Lauf nach dem Versionsbump korrigiert + setzt Marker
        conn = sq.connect(db)
        marker = conn.execute(
            "SELECT value FROM meta WHERE key='skill_backfill_version'").fetchone()
        skill = conn.execute("SELECT skill FROM entries WHERE hash='h1'").fetchone()[0]
        conn.close()
        assert marker is not None and str(marker[0]) == SKILL_BACKFILL_VERSION
        assert skill == "yuanbao"

        # Zweiter Lauf darf nicht erneut schreiben: Wert bleibt, Marker bleibt.
        Store(db).close()
        conn = sq.connect(db)
        skill2 = conn.execute("SELECT skill FROM entries WHERE hash='h1'").fetchone()[0]
        conn.close()
        assert skill2 == "yuanbao"

    def test_add_setzt_skill_aus_origin(self, store):
        store.add("Fakt aus einer Referenz", origin="skills/cat/mein-skill/references/r.md")
        row = store.get(1)
        assert row is not None
        assert row["skill"] == "mein-skill"
        assert row["scope"] == ""  # scope bleibt, was der Aufrufer setzt

    def test_skill_filter_findet_references_chunks(self, store):
        store.add("Port 3002 gehoert zu Firecrawl", scope="references",
                  origin="skills/a/ziel-skill/references/api.md")
        store.add("Port 3002 gehoert zu was anderem", scope="references",
                  origin="skills/a/anderer-skill/references/api.md")
        treffer = store.search("Port 3002", skill="ziel-skill")
        assert len(treffer) == 1
        assert treffer[0]["skill"] == "ziel-skill"
        # gleicher Filter ueber scope liefert weiterhin beide (scope ist nicht der Skill)
        assert len(store.search("Port 3002", scope="references")) == 2

    def test_skill_column_migration_backfill(self, tmp_path):
        path = os.path.join(tmp_path, "alt.db")
        conn = _alte_db(path)
        conn.close()

        store = Store(path)  # Migration laeuft hier
        rows = {r["origin"]: r for r in store.list_recent(limit=10)}
        ref = rows["skills/ivory-green/demo-skill/references/api.md"]
        assert ref["skill"] == "demo-skill"
        assert ref["scope"] == "references"  # Ranking-Anker bleibt unangetastet
        assert rows["skills/devops/demo-skill/SKILL.md"]["skill"] == "demo-skill"
        assert rows["/home/jo/.hermes/memories/MEMORY.md"]["skill"] == ""
        assert store.stats()["by_skill"]["demo-skill"] == 2
        store.close()

        # zweiter Start: idempotent, kein Backfill mehr
        store2 = Store(path)
        assert store2.stats()["entries"] == 3
        assert store2.get(1)["skill"] == "demo-skill"
        store2.close()

    def test_ranking_snapshot_unchanged(self, tmp_path):
        """Kernbeweis: die Migration verschiebt die Rangfolge nicht.

        Vorher zwei Indexspalten (content, scope), nachher drei (+ fold mit Gewicht 0.0).
        Die Gewichte halten den Beitrag der fold-Spalte bei null, aber FTS5 normiert
        bm25 ueber die Dokumentlaenge ALLER Spalten — content + fold sind fast identisch,
        also waechst dl und die absoluten Scores driften leicht. Geprueft wird deshalb
        die Reihenfolge (das ist das Ranking) plus eine enge Score-Toleranz.
        """
        path = os.path.join(tmp_path, "snapshot.db")
        conn = _alte_db(path)
        query = '"port"* OR "firecrawl"* OR "honcho"*'

        def snapshot(c, mit_fold):
            gewichte = ", 1.0, 1.0, 0.0" if mit_fold else ""
            return [(r[0], round(r[1], 6)) for r in c.execute(
                f"SELECT e.id, bm25(entries_fts{gewichte}) FROM entries_fts JOIN entries e "
                "ON e.id = entries_fts.rowid WHERE entries_fts MATCH ? "
                "ORDER BY 2, 1", (query,))]

        vorher = snapshot(conn, False)
        conn.close()
        assert vorher, "Fixture muss Treffer liefern"

        store = Store(path)  # Migration laeuft hier
        nachher = snapshot(store._connect(), True)
        store.close()

        assert [i for i, _ in nachher] == [i for i, _ in vorher], "Rangfolge verschoben"
        for (i_a, s_a), (_, s_b) in zip(vorher, nachher):
            assert abs(s_a - s_b) < 0.1 * abs(s_a), (i_a, s_a, s_b)

    def test_add_many_mit_leerem_content_und_ohne_rows(self, store):
        assert store.add_many([]) == 0
        assert store.add_many([{"content": ""}, {"content": "   "}]) == 0
        assert store.stats()["entries"] == 0

    def test_list_recent_mit_skill(self, store):
        store.add("Referenzfakt im Skill", scope="references",
                  origin="skills/a/mein-skill/references/r.md")
        store.add("Fakt in anderem Skill", scope="references",
                  origin="skills/a/fremd-skill/references/r.md")
        treffer = store.list_recent(limit=5, skill="mein-skill")
        assert len(treffer) == 1
        assert treffer[0]["skill"] == "mein-skill"

    def test_update_trigger_synct_content_aber_nicht_skill(self, store):
        entry_id = store.add("alter Text zum Suchen", origin="skills/a/b/SKILL.md")
        conn = store._connect()

        conn.execute("UPDATE entries SET skill='neuer-skill' WHERE id=?", (entry_id,))
        conn.commit()
        assert store.search("alter") != []  # FTS unberuehrt, Treffer bleibt

        conn.execute("UPDATE entries SET content='voellig neuer Text' WHERE id=?", (entry_id,))
        conn.commit()
        assert store.search("alter") == []
        assert store.search("voellig") != []



class TestStatsCache:
    """stats() laeuft in system_prompt_block() in JEDEM Turn — es muss billig sein."""

    def test_stats_cache_hits_under_1ms(self, store):
        import time

        store.add("Fakt fuer den Cache", source="manual")
        store.stats()  # Cache fuellen
        start = time.perf_counter()
        for _ in range(20):
            store.stats()
        pro_aufruf = (time.perf_counter() - start) / 20
        assert pro_aufruf < 0.001, f"{pro_aufruf * 1000:.3f} ms pro gecachtem Aufruf"

    def test_stats_freshness_after_external_write(self, store):
        vorher = store.stats()
        assert vorher["entries"] >= 0
        # zweite Store-Instanz = zweiter Prozess (Cron-Reindex) auf derselben Datei
        zweiter = Store(store.db_path)
        zweiter.add("Fakt aus einem anderen Prozess")
        zweiter.close()

        nachher = store.stats()
        assert nachher["entries"] == vorher["entries"] + 1
        assert nachher["newest_entry"] >= vorher["newest_entry"]

    def test_stats_liefert_last_indexed_aus_meta(self, store):
        store.add("irgendein Fakt")
        store.set_meta("last_index_run", "2026-11-18T04:30:00")
        assert store.stats()["last_indexed"] == "2026-11-18T04:30:00"
        assert store.get_meta("gibt-es-nicht", "fallback") == "fallback"

    def test_file_stamp_ohne_dateien(self, tmp_path):
        s = Store.__new__(Store)  # nur der Pfad zaehlt, kein Schema noetig
        s.db_path = os.path.join(tmp_path, "gibtsnicht.db")
        assert s._file_stamp() == (0, 0, 0, 0)


class TestAndPool:
    """AND-Pool nur bei kurzen Queries: ab 6 Termen laeuft er ins Leere, kostet aber Zeit.

    Schwelle 5 statt 4, weil Frage P01 der Bench-Suite genau fuenf Terme hat und ohne den
    AND-Pool aus dem 400-Token-Block faellt (gemessen: Schwelle 4 -> 84,4 %, 5 -> 86,7 %).
    """

    def test_and_pool_skipped_above_5_terms(self, store, monkeypatch):
        from store import AND_MAX_TERMS

        assert AND_MAX_TERMS == 5
        gesehen = []
        original = store._run_match

        def spion(match, limit, scope="", skill="", include_superseded=False):
            gesehen.append(match)
            return original(match, limit, scope, skill, include_superseded)

        monkeypatch.setattr(store, "_run_match", spion)
        store.add("alpha beta gamma delta epsilon zeta")

        store.search("alpha beta gamma delta epsilon zeta")
        assert gesehen, "Suche muss mindestens den OR-Pool absetzen"
        assert not any(" AND " in m for m in gesehen), "6 Terme: kein AND-Pool"

        gesehen.clear()
        store.search("alpha beta gamma delta epsilon")
        assert any(" AND " in m for m in gesehen), "5 Terme: AND-Pool zuerst"


class TestReconciliation:
    """Der Importer ersetzt pro Quelldatei; ein Abbruch darf NICHTS loeschen."""

    def test_replace_origins_ersetzt_je_datei(self, store):
        store.add_many([
            {"content": "alter Chunk eins", "origin": "skills/a/x/SKILL.md", "source": "skill",
             "scope": "x"},
            {"content": "alter Chunk zwei", "origin": "skills/a/x/SKILL.md", "source": "skill",
             "scope": "x"},
            {"content": "unberuehrt andere Datei", "origin": "skills/a/y/SKILL.md",
             "source": "skill", "scope": "y"},
        ])
        result = store.replace_origins({"skills/a/x/SKILL.md": [
            {"content": "neuer Chunk", "origin": "skills/a/x/SKILL.md", "source": "skill",
             "scope": "x"}]})
        # Seit 0.1.21 werden die zwei alten Chunks geschlossen (superseded) statt
        # geloescht; list_recent zeigt nur gueltige, der Audit sieht beide.
        assert result == {"added": 1, "removed": 0, "superseded": 2, "reactivated": 0}
        inhalte = {r["content"] for r in store.list_recent(limit=10)}
        assert inhalte == {"neuer Chunk", "unberuehrt andere Datei"}

    def test_replace_origins_ignoriert_leeren_und_tool_origin(self, store):
        store.add("manueller Fakt ohne origin", source="manual", origin="")
        store.add("Fakt aus dem Tool", source="manual", origin="tool")
        store.replace_origins({"": [{"content": "boese", "source": "skill"}],
                               "tool": [{"content": "auch boese", "source": "skill"}]})
        inhalte = {r["content"] for r in store.list_recent(limit=10)}
        assert "manueller Fakt ohne origin" in inhalte
        assert "Fakt aus dem Tool" in inhalte

    def test_replace_origins_rollback_laesst_alte_eintraege_stehen(self, store, monkeypatch):
        store.add_many([
            {"content": "datei A alt", "origin": "skills/a/a/SKILL.md", "source": "skill"},
            {"content": "datei B alt", "origin": "skills/a/b/SKILL.md", "source": "skill"},
        ])
        aufrufe = {"n": 0}
        original = store._insert_rows

        def kaputt(conn, rows):
            aufrufe["n"] += 1
            if aufrufe["n"] == 2:
                raise RuntimeError("Simulierter Abbruch mitten im Batch")
            return original(conn, rows)

        monkeypatch.setattr(store, "_insert_rows", kaputt)
        with pytest.raises(RuntimeError):
            store.replace_origins({
                "skills/a/a/SKILL.md": [{"content": "datei A neu", "source": "skill"}],
                "skills/a/b/SKILL.md": [{"content": "datei B neu", "source": "skill"}],
            })
        monkeypatch.undo()

        inhalte = {r["content"] for r in store.list_recent(limit=10)}
        assert "datei A alt" in inhalte, "Rollback muss den bereits geloeschten Origin zurueckholen"
        assert "datei B alt" in inhalte
        assert "datei A neu" not in inhalte

    def test_purge_missing_origins_entfernt_geloeschte_dateien(self, store):
        store.add_many([
            {"content": "datei eins", "origin": "skills/a/x/SKILL.md", "source": "skill"},
            {"content": "datei zwei", "origin": "skills/a/gone/SKILL.md", "source": "skill"},
            {"content": "manuell", "source": "manual", "origin": "tool"},
        ])
        # under="/": dieser Test prueft das Aufraeumen selbst, nicht die Grenze. Ohne
        # Wurzel loescht purge seit R7 nichts mehr (under="" war "alles loeschen").
        weg = store.purge_missing_origins({"skills/a/x/SKILL.md"}, under="/")
        assert weg == 1
        inhalte = {r["content"] for r in store.list_recent(limit=10)}
        assert "datei zwei" not in inhalte
        assert {"datei eins", "manuell"} <= inhalte

    def test_optimize_haelt_den_index_funktionsfaehig(self, store):
        store.add("Port 3002 gehoert zu Firecrawl")
        result = store.optimize()
        assert {"busy", "log_frames", "checkpointed", "vacuumed"} <= set(result)
        assert store.search("Port 3002")

    def test_optimize_vacuumt_bei_viel_freien_seiten(self, store):
        for i in range(300):
            store.add(f"Fakt Nummer {i} mit etwas Text zum Fuellen")
        store._connect().execute("DELETE FROM entries")
        store._connect().commit()
        result = store.optimize(vacuum_freelist_pct=1.0)
        assert result["vacuumed"] is True
        assert result["freelist_pages"] >= 0

    def test_integrity_check_meldet_ok(self, store):
        store.add("Port 3002 gehoert zu Firecrawl")
        result = store.integrity_check()
        assert result["ok"] is True
        assert result["detail"] == "ok"
        assert result["rebuilt"] is False

    def test_integrity_check_erkennt_fehlenden_indexeintrag_und_rebuildet(self, store):
        store.add("Port 3002 gehoert zu Firecrawl")
        rid = store._connect().execute("SELECT id FROM entries").fetchone()[0]
        # Indexeintrag direkt entfernen: der Trigger haengt an `entries`, nicht an der
        # FTS-Tabelle. Genau der Zustand, den ein abgebrochener Schreibvorgang hinterlaesst.
        with store._connect() as conn:
            conn.execute("DELETE FROM entries_fts WHERE rowid=?", (rid,))
        kaputt = store.integrity_check()
        assert kaputt["ok"] is False
        assert kaputt["rebuilt"] is False
        geheilt = store.integrity_check(rebuild_on_failure=True)
        assert geheilt["rebuilt"] is True
        assert geheilt["ok"] is True          # nach dem Rebuild ist der Index wieder gesund
        assert store.search("3002")


class TestHashScope:
    """Dedupe pro (hash, origin): derselbe Text in zwei Dateien darf nicht kollidieren."""
    def test_gleicher_inhalt_in_zwei_dateien_bleibt_zweimal(self, store):
        geteilt = "Identischer Absatz in SKILL.md und in references/ derselben Skill."
        store.replace_origins({
            "skills/a/skillx/SKILL.md": [{"content": geteilt, "source": "skill"}],
            "skills/a/skillx/references/r.md": [{"content": geteilt, "source": "reference"}],
        })
        treffer = [r for r in store.list_recent(limit=10) if r["content"] == geteilt]
        assert len(treffer) == 2, "globales UNIQUE(hash) verschluckt die zweite Quelle"

    def test_loeschen_der_erstdatei_erhaelt_den_inhalt(self, store):
        geteilt = "Inhalt der in Datei A und Datei B steht und A ueberleben soll."
        store.replace_origins({
            "skills/a/a/SKILL.md": [{"content": geteilt, "source": "skill"}],
            "skills/b/b/SKILL.md": [{"content": geteilt, "source": "skill"}],
        })
        store.purge_missing_origins({"skills/b/b/SKILL.md"})
        assert store.search("ueberleben", limit=5), "Inhalt aus Datei B ist mit A verschwunden"

    def test_reindex_zaehlt_deduplizierte_chunks_korrekt(self, store):
        geteilt = "Absatz der in beiden Dateien vorkommt und nur einmal je Quelle zaehlt."
        stats = store.replace_origins({
            "skills/a/a/SKILL.md": [{"content": geteilt, "source": "skill"}],
            "skills/a/b/SKILL.md": [{"content": geteilt, "source": "skill"}],
        })
        assert stats["added"] == 2
        assert store.stats()["entries"] == 2

    def test_mehrfach_import_ist_idempotent(self, store):
        mapping = {"skills/a/a/SKILL.md": [{"content": "Stabiler Absatz fuer den Idempotenztest.",
                                           "source": "skill"}]}
        store.replace_origins(mapping)
        zweite = store.replace_origins(mapping)
        assert zweite["added"] == 0
        assert store.stats()["entries"] == 1

    def test_migration_baut_alten_store_um(self, tmp_path):
        """Ein 0.1.3-Store (globales UNIQUE) wird beim Oeffnen umgebaut."""
        import sqlite3 as sq

        from store import Store

        db = str(tmp_path / "alt.db")
        conn = sq.connect(db)
        conn.executescript("""
            CREATE TABLE entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              created_at TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT 'manual',
              origin TEXT NOT NULL DEFAULT '',
              scope TEXT NOT NULL DEFAULT '',
              skill TEXT NOT NULL DEFAULT '',
              content TEXT NOT NULL,
              hash TEXT NOT NULL UNIQUE
            );
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE VIRTUAL TABLE entries_fts USING fts5(
              content, scope, content='entries', content_rowid='id',
              tokenize="unicode61 remove_diacritics 2");
            CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
              INSERT INTO entries_fts(rowid, content, scope)
                VALUES (new.id, new.content, new.scope); END;
            CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
              INSERT INTO entries_fts(entries_fts, rowid, content, scope)
                VALUES('delete', old.id, old.content, old.scope); END;
        """)
        conn.execute(
            "INSERT INTO entries(id, created_at, source, origin, scope, skill, content, hash) "
            "VALUES(1,'2026-01-01T00:00:00','skill','skills/a/a/SKILL.md','a','a',"
            "'Alter Bestandseintrag mit Text','h-alt-1')")
        conn.commit()
        conn.close()

        neu = Store(db)  # Migration laeuft im __init__
        # Zweiter Origin mit identischem Inhalt ist jetzt erlaubt
        neu.add("Alter Bestandseintrag mit Text", source="skill",
                origin="skills/a/b/SKILL.md")
        assert neu.stats()["entries"] == 2
        # Bestandsdaten und FTS-Index sind intakt
        assert neu.get(1)["content"] == "Alter Bestandseintrag mit Text"
        assert neu.search("Bestandseintrag", limit=5)
        # Trigger funktionieren nach dem Rebuild
        neu.add("Neuer Eintrag nach der Migration", source="manual")
        assert neu.search("Migration", limit=5)
        # Zweiter Oeffnen-Vorgang ist ein No-Op
        neu.close()
        wieder = Store(db)
        assert wieder.stats()["entries"] == 3
        wieder.close()

    def test_migration_rollt_bei_fehler_zurueck(self, tmp_path):
        """Bricht der Rebuild ab, bleibt der alte Store vollstaendig intakt.

        Genau das ist der gefaehrliche Fall: eine halb umgebaute Tabelle ohne Trigger
        waere ein stiller Totalausfall der Suche. Ausloeser hier sind Reste eines
        frueheren, abgebrochenen Rebuilds (entries_rebuild existiert noch).
        """
        import sqlite3 as sq

        from store import Store

        db = str(tmp_path / "kaputt.db")
        conn = sq.connect(db)
        conn.executescript("""
            CREATE TABLE entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT 'manual', origin TEXT NOT NULL DEFAULT '',
              scope TEXT NOT NULL DEFAULT '', skill TEXT NOT NULL DEFAULT '',
              content TEXT NOT NULL, hash TEXT NOT NULL UNIQUE);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            -- View statt Tabelle: DROP TABLE IF EXISTS laesst sie stehen, CREATE
            -- TABLE scheitert -> der Rebuild bricht mitten in der Transaktion ab.
            CREATE VIEW entries_rebuild AS SELECT 1 AS x;
        """)
        conn.execute(
            "INSERT INTO entries(id, created_at, source, origin, scope, skill, content, hash) "
            "VALUES(1,'2026-01-01T00:00:00','skill','skills/a/a/SKILL.md','a','a','Bestand','h1')")
        conn.commit()
        conn.close()

        with pytest.raises(sq.OperationalError):
            Store(db)

        # Nichts darf verloren sein, der alte Constraint muss noch stehen
        pruef = sq.connect(db)
        inhalt = pruef.execute("SELECT content FROM entries").fetchall()
        assert inhalt == [("Bestand",)]
        assert Store._has_global_hash_unique(pruef) is True, \
            "Rollback hat den Rebuild nicht zurueckgedreht"
        pruef.close()

    def test_forget_content_ohne_origin_und_leer(self, store):
        store.add("Fakt zum Loeschen", origin="skills/a/a/SKILL.md")
        assert store.forget_content("") == 0
        assert store.forget_content("   ") == 0
        assert store.forget_content("gibt es nicht") == 0
        assert store.forget_content("Fakt zum Loeschen") == 1
        assert store.stats()["entries"] == 0

    def test_close_ist_idempotent(self, store):
        store.add("irgendwas")
        store.close()
        store.close()  # zweiter Aufruf darf nicht werfen

    def test_close_toleriert_bereits_geschlossene_verbindung(self, store):
        """Eine von aussen geschlossene Verbindung darf close() nicht sprengen."""
        conn = store._connect()
        conn.close()
        store.close()  # darf nicht werfen

    def test_migration_erhaelt_ids_und_fts(self, tmp_path):
        """Der Rebuild darf keine Zeile verlieren und keine rowid verschieben."""
        import sqlite3 as sq

        from store import Store

        db = str(tmp_path / "ids.db")
        conn = sq.connect(db)
        conn.executescript("""
            CREATE TABLE entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT 'manual', origin TEXT NOT NULL DEFAULT '',
              scope TEXT NOT NULL DEFAULT '', skill TEXT NOT NULL DEFAULT '',
              content TEXT NOT NULL, hash TEXT NOT NULL UNIQUE);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE VIRTUAL TABLE entries_fts USING fts5(
              content, scope, content='entries', content_rowid='id',
              tokenize="unicode61 remove_diacritics 2");
            CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
              INSERT INTO entries_fts(rowid, content, scope)
                VALUES (new.id, new.content, new.scope); END;
            CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN
              INSERT INTO entries_fts(entries_fts, rowid, content, scope)
                VALUES('delete', old.id, old.content, old.scope); END;
        """)
        for i in range(1, 51):
            conn.execute(
                "INSERT INTO entries(id, created_at, source, origin, scope, skill, content, hash) "
                "VALUES(?, '2026-01-01T00:00:00','skill','skills/a/a/SKILL.md','a','a',?,?)",
                (i, f"Bestandszeile Nummer {i} mit Inhalt", f"h{i}"))
        conn.commit()
        conn.close()

        neu = Store(db)
        ids = [r["id"] for r in neu.list_recent(limit=100)]
        assert sorted(ids) == list(range(1, 51))
        assert neu.stats()["entries"] == 50
        # FTS-Rebuild hat alle Zeilen erfasst
        roh = neu._connect().execute("SELECT COUNT(*) FROM entries_fts").fetchone()[0]
        assert roh == 50
        assert neu.search("Bestandszeile", limit=100)
        neu.close()


class TestMissLog:
    """query_log: eine Zeile pro Suche, Rollover, Auswertung."""

    def _store(self, tmp_path):
        import store as store_mod
        return store_mod.Store(os.path.join(tmp_path, "q.db"))

    def test_loggt_und_gruppiert(self, tmp_path):
        s = self._store(tmp_path)
        s.log_query("Port 3002", 3, -18.5, channel="tool", session_id="s1")
        s.log_query("Port 3002", 1, -3.0, channel="tool", session_id="s1")
        s.log_query("nix", 0, 0.0, channel="prefetch", session_id="s1")
        zeilen = s.query_log(limit=10)
        assert len(zeilen) == 2
        port = next(z for z in zeilen if z["query"] == "Port 3002")
        assert port["n"] == 2 and port["leer"] == 0
        nix = next(z for z in zeilen if z["query"] == "nix")
        assert nix["leer"] == 1
        s.close()

    def test_misses_only_filtert(self, tmp_path):
        s = self._store(tmp_path)
        s.log_query("treffer", 2, -5.0)
        s.log_query("leer", 0, 0.0)
        assert [z["query"] for z in s.query_log(misses_only=True)] == ["leer"]
        s.close()

    def test_leere_query_und_kuerzung(self, tmp_path):
        s = self._store(tmp_path)
        s.log_query("   ", 0)
        assert s.query_log_stats()["queries"] == 0
        s.log_query("x" * 500, 1)
        zeile = s.query_log(limit=1)[0]
        # R21-13: Der gespeicherte Text ist der Gruppierungsschluessel; gekappte Queries
        # tragen ein Hash-Kuerzel, damit zwei lange Fragen nicht zu einer Zeile verschmelzen.
        assert zeile["query"].startswith("x" * s.QUERY_LOG_MAX_CHARS)
        assert "…" in zeile["query"]
        assert len(zeile["query"]) <= s.QUERY_LOG_MAX_CHARS + 9
        s.close()

    def test_stats(self, tmp_path):
        s = self._store(tmp_path)
        s.log_query("a", 1)
        s.log_query("b", 0)
        st = s.query_log_stats()
        assert st["queries"] == 2 and st["without_hits"] == 1
        assert st["share_without_hits"] == 50.0
        s.close()

    def test_rollover_haelt_die_tabelle_klein(self, tmp_path):
        s = self._store(tmp_path)
        s.query_log_max_rows = 50
        for i in range(140):
            s.log_query(f"q{i}", 0)
        assert s.query_log_stats()["queries"] <= 50
        s.close()

    def test_leere_tabelle_liefert_null_werte(self, tmp_path):
        s = self._store(tmp_path)
        st = s.query_log_stats()
        assert st["queries"] == 0 and st["share_without_hits"] == 0.0
        assert s.query_log() == []
        s.close()


class TestHuntRegressionen:
    """Regressionen aus dem Bug-Hunt 2026-11-21 (Belege: BUGHUNT-2026-11-21.md)."""

    def test_purge_ohne_keep_loescht_nichts(self, store, caplog):
        """P1: ein Reindex ohne Quellen ist ein kaputter Import, kein Massenloeschen."""
        store.add("Fakt aus Datei eins", source="reference", origin="skills/a.md")
        store.add("Fakt aus Datei zwei", source="reference", origin="skills/b.md")
        store.add("Manueller Fakt", source="manual", origin="tool")
        vorher = store.stats()["entries"]
        with caplog.at_level("WARNING"):
            assert store.purge_missing_origins(set()) == 0
        assert store.stats()["entries"] == vorher
        assert any("ohne keep-Liste" in r.message for r in caplog.records)

    def test_purge_mit_teilweiser_keep_liste_loescht_den_rest(self, store):
        """Gegenprobe: der Leer-Guard darf das normale Aufraeumen nicht abschalten."""
        store.add("Fakt aus Datei eins", source="reference", origin="skills/a.md")
        store.add("Fakt aus Datei zwei", source="reference", origin="skills/b.md")
        assert store.purge_missing_origins({"skills/a.md"}, under="/") == 1
        assert [e["origin"] for e in store.list_recent(10)] == ["skills/a.md"]

    def test_query_log_score_best_ist_der_kleinste_bm25(self, store):
        """bm25 ist negativ (kleiner = besser): score_best muss das MINIMUM sein."""
        store.log_query("port", 2, -0.5)
        store.log_query("port", 1, -3.0)
        zeile = store.query_log(limit=5)[0]
        assert zeile["score_best"] == -3.0
        assert zeile["score_worst"] == -0.5

    def test_close_erlaubt_weiterarbeit_im_anderen_thread(self, tmp_path):
        """P2: close() schliesst fremde Verbindungen; der Thread muss neu verbinden."""
        import threading

        from store import Store

        s = Store(str(tmp_path / "reconnect.db"))
        s.add("Fakt 8081 aus dem Store", source="manual", origin="tool")
        bereit, weiter = threading.Event(), threading.Event()
        ergebnis: dict[str, object] = {}

        def worker():
            s.search("Fakt")  # Verbindung in diesem Thread anlegen
            bereit.set()
            weiter.wait(5)
            try:
                ergebnis["hits"] = len(s.search("Fakt"))
            except Exception as exc:  # noqa: BLE001 - der Test will den Typ sehen
                ergebnis["fehler"] = f"{type(exc).__name__}: {exc}"

        thread = threading.Thread(target=worker)
        thread.start()
        assert bereit.wait(5)
        s.close()  # schliesst ALLE Verbindungen, auch die des Workers
        weiter.set()
        thread.join(5)
        assert "fehler" not in ergebnis, ergebnis.get("fehler")
        assert ergebnis["hits"] == 1
        s.close()

    def test_database_error_wird_gemeldet_und_geloggt(self, store, caplog, monkeypatch):
        """P2: 'malformed' kommt als DatabaseError, nicht als OperationalError."""
        import sqlite3

        class Kaputt:
            def execute(self, *args, **kwargs):
                raise sqlite3.DatabaseError("database disk image is malformed")

        store.add("Port 3002 gehoert zu Firecrawl")
        monkeypatch.setattr(store, "_connect", lambda: Kaputt())
        with caplog.at_level("WARNING"):
            assert store.search("Port 3002") == []
        assert store.last_error and "malformed" in store.last_error
        assert any("SUCHINDEX" in r.message for r in caplog.records)

    def test_neighbors_folgen_der_dateireihenfolge(self, store):
        """P3: nach einem Teil-Update liegen die Chunks verstreut im globalen ID-Raum."""
        eintraege = [{"content": f"Kapitel {i} mit Fakt {i}", "source": "reference",
                      "origin": "skills/z/doc.md", "scope": "z", "skill": "z"}
                     for i in range(1, 6)]
        store.replace_origins({"skills/z/doc.md": eintraege})
        geaendert = [dict(e) for e in eintraege]
        geaendert[1]["content"] = "Kapitel 2 GEAENDERT mit Fakt NEU"
        store.replace_origins({"skills/z/doc.md": geaendert})
        mitte = [e for e in store.list_recent(20) if "GEAENDERT" in e["content"]][0]
        nachbarn = {n["content"] for n in store.neighbors(mitte["id"], 1)}
        assert nachbarn == {"Kapitel 1 mit Fakt 1", "Kapitel 3 mit Fakt 3"}

    def test_integrity_check_macht_den_ausfall_in_last_error_sichtbar(self, store):
        """P3: ein inkonsistenter Index liefert stumm null Treffer — der Befund muss bleiben."""
        store.add("Port 8081 gehoert zu SearXNG")
        store._connect().execute("INSERT INTO entries_fts(entries_fts) VALUES('delete-all')")
        store._connect().commit()
        befund = store.integrity_check()
        assert befund["ok"] is False
        assert store.last_error and "SUCHINDEX" in store.last_error

    def test_query_log_stats_nutzt_das_instanz_limit(self, store):
        store.query_log_max_rows = 7
        assert store.query_log_stats()["max_rows"] == 7

    def test_conn_usable_haelt_verbindung_bei_fremdem_fehler(self):
        """Ein busy-/korrupt-Fehler heisst nicht 'geschlossen' — sonst ginge die Verbindung verloren."""
        import sqlite3

        class Busy:
            def execute(self, *args, **kwargs):
                raise sqlite3.OperationalError("database is locked")

        assert Store._conn_usable(Busy()) is True  # type: ignore[arg-type]

    def test_inkonsistenter_index_wird_beim_oeffnen_repariert(self, tmp_path):
        """P3-Haertung: ein leerer Index laesst jeden Write scheitern — der Store heilt sich."""
        db = str(tmp_path / "heilen.db")
        s = Store(db)
        s.add("Fakt eins", source="manual", origin="tool")
        s.add("Fakt zwei", source="manual", origin="tool")
        s._connect().execute("INSERT INTO entries_fts(entries_fts) VALUES('delete-all')")
        s._connect().commit()
        assert s.integrity_check()["ok"] is False  # der Zustand ist real
        s.close()
        # Crash-Aequivalent: ein abgebrochener Rebuild laesst keinen "sauber beendet"-
        # Stempel zurueck. Ohne diese Bedingung wuerde der Store den Schaden fuer
        # "unveraendert seit dem letzten Lauf" halten (bewusste Aenderung in 0.1.12:
        # der taegliche Reindex prueft ohnehin mit rank=1 und rebuildet).
        # R22-02: Der Stempel kann FEHLEN, weil close() die offene Transaktion dieses
        # Tests nicht mehr committet (frueher schrieb der Flag-Write sie mit). Genau
        # dieser Zustand ist hier gewollt — also nur loeschen, wenn er existiert.
        with contextlib.suppress(FileNotFoundError):
            os.remove(db + ".fts-check")

        s2 = Store(db)  # Oeffnen erkennt den fehlenden Stempel und rebuildet
        assert s2.integrity_check()["ok"] is True
        assert len(s2.search("Fakt")) == 2, "der Index muss wieder gefuellt sein"
        s2.forget_origin("tool")  # Writes gehen wieder (Trigger + Index konsistent)
        s2.add("Fakt drei", source="manual", origin="tool")
        assert len(s2.search("Fakt")) == 1
        s2.close()


class TestIntegrityCheckTransaktion:
    """P2 aus BUGHUNT-2026-11-21-runde2.md.

    integrity_check() committete die offene Transaktion des Aufrufers. Im
    Migrationspfad wurde damit der skill-Backfill-Marker vorzeitig persistent.
    """

    def test_committet_keine_fremde_transaktion(self, store):
        store.add("Basis", source="manual", origin="tx")
        conn = store._connect()
        conn.execute(
            "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash) "
            "VALUES('2026-11-21T00:00:00','manual','tx-rollback','','',0,'ROLLBACK-TEST','h-tx')")
        assert conn.in_transaction is True

        store.integrity_check()

        conn.rollback()
        ueberlebt = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE content='ROLLBACK-TEST'").fetchone()[0]
        assert ueberlebt == 0, "integrity_check hat die fremde Transaktion committet"

    def test_committet_weiterhin_ohne_fremde_transaktion(self, store):
        store.add("Basis", source="manual", origin="tx2")
        assert store._connect().in_transaction is False

        befund = store.integrity_check()

        assert befund["ok"] is True
        assert store._connect().in_transaction is False


class TestStatsDbBytes:
    """P3 aus BUGHUNT-2026-11-21-runde2.md: db_bytes ignorierte das WAL.

    Gemessen vor dem Fix: 4096 Bytes gemeldet, 1 MB lag im -wal.
    """

    def test_db_bytes_enthaelt_die_wal_datei(self, store):
        store.add("Fakt " + "x" * 200, source="manual", origin="stats")
        wal = store.db_path + "-wal"
        erwartet = os.path.getsize(store.db_path)
        if os.path.exists(wal):
            erwartet += os.path.getsize(wal)

        assert store.stats()["db_bytes"] == erwartet

    def test_db_bytes_waechst_mit_dem_wal(self, store):
        store.add("Erster Fakt " + "x" * 400, source="manual", origin="stats2")
        vorher = store.stats()["db_bytes"]
        for i in range(30):
            store.add(f"Fakt {i} " + "y" * 400, source="manual", origin=f"stats2-{i}")

        assert store.stats()["db_bytes"] > vorher


def test_replace_origins_schliesst_auch_default_quelle(tmp_path):
    """Ein zweiter Lauf mit Default-source darf keine zweite gueltige Fassung anlegen.

    `_rows_for` schreibt ohne Angabe source="manual"; der Bestands-SELECT kannte nur
    ('memory','user','skill','reference') und sah die eigenen Zeilen deshalb nie
    (gemessen 01.12.2026: zwei gueltige Zeilen fuer denselben origin, auch sequenziell).
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.replace_origins({"skills/x.md": [{"content": "FASSUNG A mit Inhalt", "position": 0}]})
    st.replace_origins({"skills/x.md": [{"content": "FASSUNG B mit Inhalt", "position": 0}]})

    conn = st._connect()
    gueltig = conn.execute(
        "SELECT COUNT(*), GROUP_CONCAT(substr(content,1,9)) FROM entries "
        "WHERE origin='skills/x.md' AND valid_until=''").fetchone()
    gesamt = conn.execute(
        "SELECT COUNT(*) FROM entries WHERE origin='skills/x.md'").fetchone()[0]
    st.close()

    assert gueltig[0] == 1, f"genau eine gueltige Fassung, war: {gueltig}"
    assert "FASSUNG B" in (gueltig[1] or ""), "die neue Fassung ist die gueltige"
    assert gesamt == 2, "die alte Fassung bleibt als Historie erhalten"


def test_replace_origins_ist_idempotent(tmp_path):
    """Derselbe Inhalt zweimal: keine neue Zeile, keine Schliessung."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    items = {"skills/y.md": [{"content": "unveraenderter Inhalt", "position": 0}]}
    st.replace_origins(items)
    st.replace_origins(items)
    conn = st._connect()
    n = conn.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/y.md'").fetchone()[0]
    offen = conn.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/y.md' "
                         "AND valid_until=''").fetchone()[0]
    st.close()
    assert (n, offen) == (1, 1)


def test_stats_by_skill_zaehlt_nur_gueltige(tmp_path):
    """Geschlossene Fassungen sind Historie, nicht Bestand (24.401 vs 24.241 gemessen)."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.replace_origins({"skills/a.md": [{"content": "alte Fassung", "position": 0,
                                         "skill": "a-skill"}]})
    st.replace_origins({"skills/a.md": [{"content": "neue Fassung", "position": 0,
                                         "skill": "a-skill"}]})
    s = st.stats()
    st.close()
    assert s["by_skill"]["a-skill"] == 1, s["by_skill"]
    assert s["superseded"] == 1


def test_forget_content_findet_whitespace_variante(tmp_path):
    """Ein replace mit abweichender Formatierung darf keine zweite Fassung stehen lassen."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Firecrawl laeuft auf Port 3002", source="memory", origin="memory-tool")
    # Dieselbe Aussage, andere Formatierung: Hash passt nicht, Inhalt schon.
    n = st.forget_content("Firecrawl laeuft\nauf  Port 3002", origin="memory-tool")
    st.close()
    assert n == 1, "die alte Fassung muss verschwinden"


def test_forget_content_loescht_alle_fassungen(tmp_path):
    """R27-B8: Mit normalisiertem Hash trifft forget_content jede Fassung.

    Vorher verfehlte eine Whitespace-Variante den Hash (Rueckgabe 0) und der alte Fakt
    blieb stehen — das war ein Fehler, keine Vorsicht (der Test pruefte den Hash-Miss).
    Wer nur EINEN Origin entfernen will, uebergibt ihn; ``on_memory_write`` tut das.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Fakt mit zwei Leerzeichen", source="memory", origin="origin-a")
    st.add("Fakt mit zwei Leerzeichen", source="memory", origin="origin-b")
    n = st.forget_content("Fakt mit zwei Leerzeichen")
    rest = st._connect().execute(
        "SELECT count(*) FROM entries WHERE content LIKE 'Fakt mit zwei%'").fetchone()[0]
    st.close()
    assert n == 2
    assert rest == 0


def test_forget_content_mit_origin_laesst_fremde_quelle_stehen(tmp_path):
    """Der Origin-Filter schuetzt den Datei-Import (Vertrag von on_memory_write)."""
    db = os.path.join(str(tmp_path), "o.db")
    st = Store(db)
    st.add("Fakt mit zwei Leerzeichen", source="memory", origin="memory-tool")
    st.add("Fakt mit zwei Leerzeichen", source="skill", origin="skills/x/SKILL.md")
    n = st.forget_content("Fakt mit zwei Leerzeichen", origin="memory-tool")
    rest = st._connect().execute(
        "SELECT origin FROM entries WHERE content LIKE 'Fakt mit zwei%'").fetchall()
    st.close()
    assert n == 1
    assert [r[0] for r in rest] == ["skills/x/SKILL.md"]


def test_whitespace_varianten_sind_ein_fakt(tmp_path):
    """R27-B8: Der frueher mehrdeutige Fall ist jetzt genau ein Eintrag."""
    db = os.path.join(str(tmp_path), "w.db")
    st = Store(db)
    st.add("Fakt mit   zwei Leerzeichen", source="memory", origin="memory-tool")
    zweiter = st.add("Fakt mit zwei  Leerzeichen", source="memory", origin="memory-tool")
    zeilen = st._connect().execute(
        "SELECT count(*) FROM entries WHERE valid_until=''").fetchone()[0]
    st.close()
    assert zweiter is None
    assert zeilen == 1


# --- Welle B/T3 (0.1.69): Such-Dedupe ueber Origin-Grenzen ----------------------------

def test_suche_dedupliziert_identischen_text_aus_zwei_origins(tmp_path):
    """R26-B7: derselbe Absatz in MEMORY.md und einer SKILL.md belegt EINEN Treffer."""
    db = os.path.join(str(tmp_path), "d.db")
    st = Store(db)
    text = "Firecrawl laeuft auf Port 3002 und ist nur lokal erreichbar"
    assert st.add(text, source="memory", origin="memory-tool") is not None
    assert st.add(text, source="skill", origin="skills/x/SKILL.md") is not None
    treffer = st.search("Firecrawl Port 3002", limit=5)
    st.close()
    assert len(treffer) == 1
    assert treffer[0]["content"] == text


def test_suche_fuellt_limit_trotz_duplikaten_auf(tmp_path):
    """Dedupe darf das limit nicht verkuerzen: 5 unique Treffer, keine < limit-Rueckgabe."""
    db = os.path.join(str(tmp_path), "f.db")
    st = Store(db)
    for i in range(5):
        st.add(f"Port 3002 Dienst Nummer {i} laeuft auf dem Hetzner Host", source="skill",
               origin=f"skills/dienst-{i}/SKILL.md")
    st.add("Port 3002 Dienst Nummer 0 laeuft auf dem Hetzner Host", source="memory",
           origin="memory-tool")
    treffer = st.search("Port 3002 Hetzner", limit=5)
    st.close()
    inhalte = [t["content"] for t in treffer]
    assert len(treffer) == 5
    assert len(set(inhalte)) == 5


def test_suche_dedupe_laesst_keinen_prio_schluessel_stehen(tmp_path):
    """Die interne Pool-Prioritaet (_prio) darf nicht in der Rueckgabe landen."""
    db = os.path.join(str(tmp_path), "p.db")
    st = Store(db)
    st.add("Firecrawl laeuft auf Port 3002")
    st.add("Firecrawl Port 3002 am lokalen Host")
    treffer = st.search("Firecrawl Port 3002", limit=5)
    st.close()
    assert treffer
    assert all("_prio" not in t for t in treffer)
    assert [t["score"] for t in treffer] == sorted(t["score"] for t in treffer)


# --- Welle B/T4 (0.1.69): Memory-Spiegel (Datei-Origin ist Master) --------------------

def test_has_file_twin_erkennt_memory_datei_zeile(tmp_path):
    db = os.path.join(str(tmp_path), "h.db")
    st = Store(db)
    st.add("Fakt mit Datei", source="memory", origin="/home/x/.hermes/memories/USER.md",
           scope="user:1")
    twin = st.has_file_twin("Fakt   mit Datei")
    fremd = st.has_file_twin("Fakt anderes")
    st.close()
    assert twin is True
    assert fremd is False


def test_drop_tool_duplicates_entfernt_nur_datei_twins(tmp_path):
    db = os.path.join(str(tmp_path), "t.db")
    st = Store(db)
    datei = "/x/memories/MEMORY.md"
    st.add("Fakt doppelt", source="memory", origin=datei, scope="memory:1")
    st.add("Fakt doppelt", source="memory", origin="memory-tool", scope="memory")
    st.add("Fakt nur tool", source="memory", origin="memory-tool", scope="memory")
    trocken = st.drop_tool_duplicates([datei], dry_run=True)
    echt = st.drop_tool_duplicates([datei])
    rest = [r[0] for r in st._connect().execute(
        "SELECT content FROM entries WHERE valid_until='' AND origin='memory-tool'")]
    st.close()
    assert trocken == 1
    assert echt == 1
    assert rest == ["Fakt nur tool"]
