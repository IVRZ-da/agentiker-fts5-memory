"""Regressionstests Bug-Hunt Runde 3 (0.1.12).

Jeder Test entspricht einem Finding aus BUGHUNT-2026-11-21-runde3.md und schlaegt
ohne den jeweiligen Fix fehl.
"""
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from fts5_memory import Fts5MemoryProvider  # noqa: E402

import importer  # noqa: E402
from store import _QUERY_ERROR_HINTS, Store  # noqa: E402


class TestGeschrumpfteQuelle:
    """P1: Datei liefert null Chunks -> alte Eintraege muessen verschwinden."""

    def test_geschrumpfte_datei_verliert_ihren_index_anteil(self, tmp_path, monkeypatch):
        skill = tmp_path / "skills" / "demo" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("# Demo\n\n## A\n\nPort 8081 gehoert zu SearXNG.\n", encoding="utf-8")
        (tmp_path / "memories").mkdir()
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "skills"))
        monkeypatch.setattr(importer, "MEMORIES",
                            [str(tmp_path / "memories" / "MEMORY.md")])
        store = Store(str(tmp_path / "s.db"))
        importer.import_all(store)
        assert store.search("SearXNG"), "Vorbedingung: Inhalt ist indexiert"

        skill.write_text("# Demo\n\n## Nur noch Ueberschrift\n", encoding="utf-8")
        result = importer.import_all(store)

        assert store.search("SearXNG") == [], "alter Chunk lebt weiter"
        # Seit 0.1.21 (Supersession) wird die Fassung geschlossen statt geloescht: sie ist
        # aus der Suche verschwunden, bleibt aber als Historie nachschlagbar.
        assert result["superseded"] == 1
        assert result["removed"] == 0
        assert store.search("SearXNG", include_superseded=True)

    def test_unlesbare_datei_behaelt_ihren_anteil_weiter(self, tmp_path, monkeypatch):
        """Der Schutz aus Runde 1 (unlesbare Datei) darf nicht verloren gehen."""
        a, b = tmp_path / "A.md", tmp_path / "B.md"
        a.write_text("Inhalt A\n", encoding="utf-8")
        b.write_text("Inhalt B\n", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(a), str(b)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "keine"))
        store = Store(str(tmp_path / "u.db"))
        importer.import_all(store)

        echt = importer._lies

        def kaputt(path):
            if path == str(b):
                raise PermissionError("kein Zugriff")
            return echt(path)

        monkeypatch.setattr(importer, "_lies", kaputt)
        importer.import_all(store)
        assert {r["content"] for r in store.list_recent(limit=10)} == {"Inhalt A", "Inhalt B"}


class TestOeffnenMutiertNicht:
    """P2: kein DDL bei jedem Start; P3: teure Pruefung nur bei Bedarf."""

    def test_zweites_oeffnen_aendert_die_schema_version_nicht(self, tmp_path):
        db = str(tmp_path / "v.db")
        Store(db).close()
        vorher = sqlite3.connect(db).execute("PRAGMA schema_version").fetchone()[0]
        Store(db).close()
        nachher = sqlite3.connect(db).execute("PRAGMA schema_version").fetchone()[0]
        assert nachher == vorher, "Oeffnen hat das Schema veraendert"

    def test_zweites_oeffnen_ueberspringt_die_teure_pruefung(self, tmp_path, monkeypatch):
        db = str(tmp_path / "p.db")
        s = Store(db)
        s.add("Fakt fuer den Stempel")
        s.close()

        rufe = []
        echt = Store.integrity_check

        def zaehlend(self, rebuild_on_failure=False, rank=True):
            # Der billige Struktur-Check (rank=False) darf laufen — teuer ist nur die
            # Docsize-Pruefung ueber jede Zeile.
            if rank or rebuild_on_failure:
                rufe.append(1)
            return echt(self, rebuild_on_failure=rebuild_on_failure, rank=rank)

        monkeypatch.setattr(Store, "integrity_check", zaehlend)
        Store(db).close()
        assert rufe == [], "teure Integritaetspruefung lief ohne Anlass erneut"


class TestRebuildLeiche:
    """P2: Reste eines abgebrochenen Rebuilds duerfen den Store nicht toeten."""

    def test_rebuild_leiche_wird_aufgeraeumt(self, tmp_path):
        db = str(tmp_path / "l.db")
        conn = sqlite3.connect(db)
        conn.executescript("""
            CREATE TABLE entries (
              id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT 'manual', origin TEXT NOT NULL DEFAULT '',
              scope TEXT NOT NULL DEFAULT '', skill TEXT NOT NULL DEFAULT '',
              content TEXT NOT NULL, hash TEXT NOT NULL UNIQUE);
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE entries_rebuild (id INTEGER);
        """)
        conn.execute(
            "INSERT INTO entries(id, created_at, source, origin, scope, skill, content, hash) "
            "VALUES(1,'2026-01-01T00:00:00','skill','skills/a/a/SKILL.md','a','a','Bestand','h1')")
        conn.commit()
        conn.close()

        store = Store(db)  # fruehher: OperationalError "table entries_rebuild already exists"
        assert [r["content"] for r in store.list_recent(limit=5)] == ["Bestand"]
        assert store.search("Bestand"), "FTS traegt den migrierten Bestand nicht"
        assert Store._has_global_hash_unique(store._connect()) is False
        store.close()


class TestToolArgumente:
    """P2: content=null darf kein Fakt "None" werden; P3: null heisst Default."""

    def test_add_content_none_ist_ein_fehler(self, tmp_path):
        prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "t.db")})
        out = json.loads(prov.handle_tool_call("fts5_memory_add", {"content": None}))
        assert out["added"] is False
        assert "error" in out
        assert prov._store_instance().stats()["entries"] == 0
        prov.shutdown()

    def test_add_mit_string_funktioniert(self, tmp_path):
        prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "t2.db")})
        out = json.loads(prov.handle_tool_call(
            "fts5_memory_add", {"content": "Port 8081 gehoert zu SearXNG"}))
        assert out["added"] is True
        prov.shutdown()

    def test_null_limit_nimmt_den_default(self, tmp_path):
        prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "t3.db")})
        prov._store_instance().add("Port 8081 gehoert zu SearXNG", origin="tool")
        out = json.loads(prov.handle_tool_call(
            "fts5_memory_search", {"query": "Port", "limit": None}))
        assert len(out["results"]) == 1
        prov.shutdown()

    def test_forget_mit_kaputter_id_bleibt_ein_fehler(self, tmp_path):
        prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "t4.db")})
        out = json.loads(prov.handle_tool_call("fts5_memory_forget", {"id": "keine-zahl"}))
        assert "error" in out
        prov.shutdown()


class TestSessionLog:
    """P3: prefetch() muss die uebergebene Session-ID loggen."""

    def test_prefetch_schreibt_die_uebergebene_session(self, tmp_path):
        prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "q.db")})
        store = prov._store_instance()
        store.add("Port 8081 gehoert zu SearXNG", origin="tool")
        prov.prefetch("Port 8081", session_id="sess-123")
        row = store._connect().execute(
            "SELECT session_id FROM query_log ORDER BY id DESC LIMIT 1").fetchone()
        assert row[0] == "sess-123"
        prov.shutdown()


class TestFehlerklassifikation:
    """P3: Schemafehler duerfen nicht als erwartbarer Query-Fehler gelten."""

    def test_no_such_column_ist_kein_query_fehler(self):
        assert "no such column" not in _QUERY_ERROR_HINTS
