"""Regressionstests fuer Bug-Hunt-Runde 5 (R5-1 .. R5-20).

Jeder Test entspricht einem gefileten Befund und faellt auf dem Stand 0.1.13 durch.
Gemessen wurde im Hunt selbst (Reproduktionen unter ~/.hermes/cache/scratch/r5/);
hier stehen die verkuerzten Fassungen davon.
"""
from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import stat
import subprocess
import sys

import pytest
from fts5_memory import DEFAULTS, Fts5MemoryProvider, _chunk_text, _extract_identifiers
from fts5_memory.importer import _iter_md_unter, _lies
from fts5_memory.store import Store

PLUGIN = pathlib.Path(__file__).resolve().parent.parent
HOOK = PLUGIN / ".githooks" / "pre-commit"
# Kein echtes Secret: nur ein Muster, das das Secret-Gate erkennen MUSS.
TOKEN = "ghp_" + "A" * 36


def _store(tmp_path, name="r5.db"):
    return Store(str(tmp_path / name))


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _repo_mit_hook(tmp_path):
    """Temp-Repo mit dem Hook an SEINEM echten Ort (``.githooks/pre-commit``).

    Der Hook leitet ROOT aus ``__file__`` ab. In ``.git/hooks/`` kopiert waere ROOT das
    ``.git``-Verzeichnis und alle git-Aufrufe liefen im falschen Kontext.
    """
    repo = tmp_path / "repo"
    (repo / ".githooks").mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "core.hooksPath", ".githooks")
    ziel = repo / ".githooks" / "pre-commit"
    ziel.write_text(HOOK.read_text(), encoding="utf-8")
    ziel.chmod(ziel.stat().st_mode | stat.S_IEXEC)
    return repo


def _commit(repo, message="test"):
    return subprocess.run(["git", "-C", str(repo), "commit", "-m", message],
                          capture_output=True, text=True)


# --------------------------------------------------------------- R5-1 / R5-18
class TestPreCommitGate:
    def test_secret_gate_prueft_den_index_nicht_die_arbeitskopie(self, tmp_path):
        """R5-1: Token gestagen, Worktree bereinigt — der Commit muss trotzdem scheitern."""
        repo = _repo_mit_hook(tmp_path)
        datei = repo / "leak.md"
        datei.write_text(f'TOKEN = "{TOKEN}"\n', encoding="utf-8")
        _git(repo, "add", "-A")
        datei.write_text("x = 1\n", encoding="utf-8")  # Arbeitskopie "sauber"

        ergebnis = _commit(repo)

        assert ergebnis.returncode != 0, "Token im Index wurde durchgelassen"
        assert "leak.md" in (ergebnis.stdout + ergebnis.stderr)

    def test_saubere_datei_geht_durch(self, tmp_path):
        """R5-1 Gegenprobe: der Fix darf normale Commits nicht blockieren."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "ok.md").write_text("x = 1\n", encoding="utf-8")
        _git(repo, "add", "-A")
        assert _commit(repo).returncode == 0

    def test_git_fehler_bricht_ab_statt_alle_gates_zu_ueberspringen(self, tmp_path):
        """R5-18: ohne .git lieferte das Gate Exit 0 und gar keine Ausgabe."""
        skript = tmp_path / "pre-commit"
        skript.write_text(HOOK.read_text(), encoding="utf-8")
        skript.chmod(skript.stat().st_mode | stat.S_IEXEC)

        ergebnis = subprocess.run([str(skript)], cwd=str(tmp_path),
                                  capture_output=True, text=True)

        assert ergebnis.returncode != 0, "kein .git wurde als Erfolg gemeldet"


# --------------------------------------------------------------------- R5-2
class TestRebuildFehler:
    def test_rebuild_fehler_toetet_den_store_nicht(self, tmp_path, monkeypatch):
        """R5-2: 'rebuild' stand ausserhalb des try — Store() starb auf read-only/disk full."""
        db = str(tmp_path / "kaputt.db")
        s = _store(tmp_path, "kaputt.db")
        s.add("Der Port von SearXNG ist 8081", origin="/o/a.md")
        s.close()
        roh = sqlite3.connect(db)
        roh.execute("DROP TABLE entries_fts")
        roh.commit()
        roh.close()

        echt = Store._connect

        class Fault:
            def __init__(self, conn):
                self._c = conn

            def execute(self, sql, *args):
                if "VALUES('rebuild')" in sql:
                    raise sqlite3.OperationalError("database or disk is full")
                return self._c.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._c, name)

        monkeypatch.setattr(Store, "_connect", lambda self: Fault(echt(self)))
        s2 = Store(db)          # darf nicht werfen
        bericht = s2.integrity_check(rebuild_on_failure=True)

        assert bericht["ok"] is False
        assert bericht["rebuilt"] is False
        assert "rebuild" in bericht["detail"].lower()
        assert s2.search("SearXNG") == []      # leer, nicht Exception
        s2.close()

    def test_optimize_unter_lock_wirft_nicht(self, tmp_path, monkeypatch):
        """R5-13: optimize() lief ohne try in 'database is locked' (10 s Wartezeit)."""
        s = _store(tmp_path)
        s.add("Fakt ueber Port 4711")
        echt = Store._connect

        class Fault:
            def __init__(self, conn):
                self._c = conn

            def execute(self, sql, *args):
                if "optimize" in sql:
                    raise sqlite3.OperationalError("database is locked")
                return self._c.execute(sql, *args)

            def __getattr__(self, name):
                return getattr(self._c, name)

        monkeypatch.setattr(Store, "_connect", lambda self: Fault(echt(self)))
        ergebnis = s.optimize()

        assert ergebnis["optimized"] is False
        assert ergebnis["busy"] is None
        s.close()


# --------------------------------------------------------------- R5-9 / R5-10
class TestStempelUndAlarm:
    def test_gescheiterte_init_schreibt_keinen_stempel(self, tmp_path, monkeypatch):
        """R5-9: close() stempelte auch nach gescheiterter Migration 'sauber geprueft'."""
        db = str(tmp_path / "stamp.db")
        s = _store(tmp_path, "stamp.db")
        s.add("Fakt ueber Port 4711", origin="/o/b.md")
        s.close()
        roh = sqlite3.connect(db)
        roh.execute("DROP TABLE entries_fts")   # DB ist jetzt inkonsistent
        roh.commit()
        roh.close()

        def kaputt(self):
            raise RuntimeError("Migration simuliert fehlgeschlagen")

        monkeypatch.setattr(Store, "_init_schema", kaputt)
        with pytest.raises(RuntimeError):
            Store(db)
        monkeypatch.undo()

        s2 = Store(db)
        assert s2._stamp_matches() is False, "kaputter Zustand wurde als geprueft gestempelt"
        s2.close()

    def test_struktureller_alarm_ueberlebt_erfolgreiche_suche(self, tmp_path):
        """R5-10: eine MATCH-Query setzte last_error=None und loeschte den SUCHINDEX-Alarm."""
        s = _store(tmp_path)
        s.add("Fakt ueber SearXNG Port 8081", origin="/o/a.md")
        s.last_error = "SUCHINDEX: DatabaseError: malformed"
        assert s.search("SearXNG"), "Vorbedingung: Suche mit Treffern"
        assert s.last_error.startswith("SUCHINDEX")

        s.last_error = "OperationalError: database is locked"
        s.search("SearXNG")
        assert s.last_error is None, "transienter Alarm muss verschwinden"
        s.close()


# -------------------------------------------------------------------- R5-15
class TestPositionUndScope:
    def test_position_und_scope_werden_angeglichen(self, tmp_path):
        """R5-15: neuer Block am Dateianfang liess Positionen stehen (0,0,1)."""
        s = _store(tmp_path)

        def block(*paare):
            return [{"content": c, "scope": sc, "source": "skill"} for c, sc in paare]

        s.replace_origins({"/o/d.md": block(("A", "memory"), ("B", "memory"))})
        s.replace_origins({"/o/d.md": block(("X", "memory"), ("A", "neu"), ("B", "memory"))})

        zeilen = [(r["content"], r["position"], r["scope"]) for r in s._connect().execute(
            "SELECT content, position, scope FROM entries WHERE valid_until='' "
            "ORDER BY position")]
        assert zeilen == [("X", 0, "memory"), ("A", 1, "neu"), ("B", 2, "memory")]

        vorher = s._connect().total_changes
        s.replace_origins({"/o/d.md": block(("X", "memory"), ("A", "neu"), ("B", "memory"))})
        assert s._connect().total_changes == vorher, "unveraenderter Lauf muss schreibfrei sein"
        s.close()


# --------------------------------------------------------------------- R5-5
class TestDbPath:
    def test_tilde_wird_expandiert(self, tmp_path, monkeypatch):
        """R5-5: '~/x/memory.db' legte ein Verzeichnis '~' im Arbeitsverzeichnis an."""
        monkeypatch.chdir(tmp_path)
        s = Store("~/mymem/memory.db")
        assert s.db_path == os.path.expanduser("~/mymem/memory.db")
        assert not (tmp_path / "~").exists()
        s.close()

    def test_nicht_string_wird_ignoriert(self, monkeypatch):
        """R5-5: type(str)(123) machte aus 123 ein '123' — DB-Datei im CWD."""
        import types

        pkg = types.ModuleType("hermes_cli")
        pkg.__path__ = []  # type: ignore[attr-defined]
        cfg = types.ModuleType("hermes_cli.config")
        cfg.load_config_readonly = lambda: {"memory": {"fts5Memory": {"dbPath": 123}}}  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
        monkeypatch.setitem(sys.modules, "hermes_cli.config", cfg)
        monkeypatch.delenv("FTS5_MEMORY_DB", raising=False)

        from fts5_memory import _load_settings
        assert _load_settings()["dbPath"] == DEFAULTS["dbPath"]


# --------------------------------------------------------------------- R5-11
class TestSymlinkZyklus:
    def test_zyklus_wird_nicht_mehrfach_indiziert(self, tmp_path):
        """R5-11: glob folgte dem Symlink — 1 Datei wurde zu 43 Origins."""
        root = tmp_path / "skills"
        (root / "demo").mkdir(parents=True)
        (root / "demo" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
        (root / ".archive" / "alt").mkdir(parents=True)
        (root / ".archive" / "alt" / "SKILL.md").write_text("# Alt\n", encoding="utf-8")
        os.symlink(str(root), str(root / "demo" / "zurueck"))

        treffer = list(_iter_md_unter(str(root)))

        # Versteckte Verzeichnisse bleiben draussen (.archive = 71 ausgemusterte Skills,
        # die glob() frueher ebenfalls nicht indiziert hat).
        assert treffer == [str(root / "demo" / "SKILL.md")]


# --------------------------------------------------------------------- R5-7
class TestEncoding:
    def test_latin1_und_utf16_bleiben_lesbar(self, tmp_path, capsys):
        """R5-7: errors='replace' machte aus Umlauten Ersatzzeichen, ohne Warnung."""
        latin = tmp_path / "latin.md"
        latin.write_bytes("Käse und Kühlschrank, Port 3002".encode("latin-1"))
        utf16 = tmp_path / "utf16.md"
        utf16.write_bytes("Nutzer heisst Jörg".encode("utf-16"))

        assert "Käse" in _lies(str(latin))
        assert "Kühlschrank" in _lies(str(latin))
        assert "Jörg" in _lies(str(utf16))
        # R26-B9: cp1252 wird jetzt vor latin-1 versucht und gelingt fuer deutsche
        # Windows-Dateien — die Warnung entfaellt fuer diesen Fall.
        assert capsys.readouterr().err == ""
        # Ein Byte, das cp1252 nicht kennt (0x81), faellt weiter auf latin-1 zurueck.
        kaputt = tmp_path / "cp1252-grenze.md"
        kaputt.write_bytes(b"Text \x81 mit undefiniertem Byte")
        assert "undefiniertem" in _lies(str(kaputt))
        assert "latin-1" in capsys.readouterr().err

    def test_binaerdatei_wird_uebersprungen(self, tmp_path, capsys):
        datei = tmp_path / "bin.md"
        datei.write_bytes(b"\x00\x01\x02" * 100)
        assert _lies(str(datei)) == ""
        assert "Binaerinhalt" in capsys.readouterr().err


# --------------------------------------------------------------- R5-6 / R5-8
class TestImporterCli:
    def test_dry_run_legt_keine_db_an(self, tmp_path):
        """R5-6: --dry-run erzeugte 69.632 Bytes mit 9 Tabellen."""
        ziel = tmp_path / "neu" / "memory.db"
        ziel.parent.mkdir()
        umgebung = {k: v for k, v in os.environ.items() if not k.startswith("HERMES")}
        umgebung["HERMES_HOME"] = str(tmp_path)
        ergebnis = subprocess.run(
            [sys.executable, str(PLUGIN / "importer.py"), "--dry-run", "--db", str(ziel)],
            cwd=str(PLUGIN), env=umgebung, capture_output=True, text=True)

        assert ergebnis.returncode == 0, ergebnis.stderr
        assert not ziel.exists(), "Dry-Run hat den Zustand veraendert"

    def test_purge_respektiert_fremdes_home(self, tmp_path):
        """R5-8: ein Lauf mit fremdem HERMES_HOME loeschte die Origins des anderen."""
        s = _store(tmp_path)
        s.replace_origins({
            "/home/andere/memories/MEMORY.md": [{"content": "Fremder Fakt",
                                                 "source": "memory"}],
            "/home/ich/memories/MEMORY.md": [{"content": "Eigener Fakt",
                                              "source": "memory"}],
        })

        weg = s.purge_missing_origins({"/home/ich/memories/MEMORY.md"},
                                      under="/home/ich")

        assert weg == 0
        assert s.search("Fremder") , "fremdes Home wurde geloescht"
        s.close()


# -------------------------------------------------------------------- R5-3/4
class TestPrefetchFilter:
    @pytest.fixture()
    def provider(self, tmp_path):
        db = str(tmp_path / "filter.db")
        s = Store(db)
        for i in range(4):
            s.add(f"memory Fakt {i} ueber Port 900{i}", source="memory", origin="x",
                  scope="memory")
        for i in range(3):
            s.add(f"skill Fakt {i} ueber Port 800{i}", source="skill", origin="k", scope="skill")
        s.close()
        p = Fts5MemoryProvider({**DEFAULTS, "dbPath": db})
        yield p
        p.shutdown()

    def test_include_sources_filtert_vor_dem_limit(self, provider):
        """R5-3: Filter lief nach limit — maxHits=4 + includeSources=skill ergab ''."""
        provider._settings.update({"includeSources": "skill", "maxHits": 4})
        ausgabe = provider.prefetch("Port", session_id="x")
        assert "skill Fakt" in ausgabe
        assert "memory Fakt" not in ausgabe

    def test_min_score_ist_relativ(self, provider):
        """R5-4: absoluter Schwellwert auf bm25-Rohwerten (~1e-6) leerte jede Antwort."""
        provider._settings.update({"minScore": 0.5, "maxHits": 4})
        assert provider.prefetch("Port", session_id="x"), "minScore 0.5 darf nicht alles filtern"


# ------------------------------------------------------------------- R5-12/16
class TestBudgetUndCaps:
    def test_tool_limit_ist_gedeckelt(self, tmp_path):
        """R5-12: limit=100000/max_chars=1e9 zog den ganzen Index in den Kontext."""
        db = str(tmp_path / "cap.db")
        s = Store(db)
        for i in range(300):
            s.add(f"Eintrag {i}: Port {7000 + i}", origin="y", scope="s")
        s.close()
        p = Fts5MemoryProvider({**DEFAULTS, "dbPath": db})
        roh = p.handle_tool_call("fts5_memory_search",
                                 {"query": "Eintrag", "limit": 100000, "max_chars": 10 ** 9})
        daten = json.loads(roh)
        assert len(daten["results"]) <= 50
        assert len(roh) < 8000
        p.shutdown()

    def test_kleines_budget_kuerzt_statt_zu_verwerfen(self, tmp_path):
        """R5-16: prefetchTokens=100 verwarf den einzigen Treffer komplett."""
        db = str(tmp_path / "klein.db")
        s = Store(db)
        s.add("Port 3002 " + "x" * 380, origin="z", scope="ops")
        s.close()
        p = Fts5MemoryProvider({**DEFAULTS, "dbPath": db, "prefetchTokens": 100})
        ausgabe = p.prefetch("Port 3002", session_id="x")
        assert ausgabe, "einziger Treffer wurde verworfen"
        assert len(ausgabe) <= 100 * 4
        p.shutdown()


# --------------------------------------------------------------- R5-17/19/20
class TestKleineFehler:
    def test_port_hat_vorrang_vor_pfaden(self):
        """R5-17: 12 Pfade fuellten MAX_IDENTIFIERS, der Port fehlte."""
        text = " ".join(f"/opt/pfad{i}/datei{i}.md" for i in range(12)) + " Port: 5432"
        assert "5432" in _extract_identifiers(text)

    def test_chunk_text_terminiert_bei_groesse_null(self):
        """R5-19: _chunk_text(text, 0) lief in eine Endlosschleife."""
        assert _chunk_text("abc", 0)

    def test_reindex_erzeugt_backup_und_rotiert(self, tmp_path):
        """R5-20: rotate_backups() hatte keinen Erzeuger — es gab nie Sicherungen."""
        skripte = pathlib.Path(os.path.expanduser("~/.hermes/scripts"))
        sys.path.insert(0, str(skripte))
        try:
            import fts5_reindex as ri
        except ImportError:  # pragma: no cover
            pytest.skip("Reindex-Skript nicht vorhanden")
        db = str(tmp_path / "memory.db")
        s = Store(db)
        s.add("Fakt ueber Port 2222")
        s.close()
        ri.DEFAULT_DB = db
        ri.DB_DIR = str(tmp_path)

        sicherung = ri.create_backup()
        assert sicherung.startswith(f"{db}.bak-2")
        assert pathlib.Path(sicherung).read_bytes()[:15] == b"SQLite format 3"
        for i in range(3):
            (tmp_path / f"memory.db.bak-2026-11-2{i}-000000").write_bytes(
                pathlib.Path(sicherung).read_bytes())
        entfernt = ri.rotate_backups(keep=2)
        assert len(entfernt) == 2
        rest = sorted(p.name for p in tmp_path.glob("memory.db.bak-*"))
        assert len(rest) == 2
