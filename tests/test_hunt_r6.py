"""Regressionstests fuer Bug-Hunt-Runde 6 (R6-1 .. R6-11).

Jeder Test entspricht einem gefileten Befund (Session f9f8208e-0b9) und faellt auf dem
Stand 0.1.14 durch. Die Messwerte stehen im Report BUGHUNT-2026-11-22-runde6.md.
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
from fts5_memory import DEFAULTS, Fts5MemoryProvider
from fts5_memory.store import SCHEMA_VERSION, Store

PLUGIN = pathlib.Path(__file__).resolve().parent.parent
HOOK = PLUGIN / ".githooks" / "pre-commit"
# Kein echtes Secret: nur ein Muster, das das Gate erkennen MUSS.
TOKEN = "ghp_" + "A" * 36


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _repo_mit_hook(tmp_path, name="repo"):
    """Temp-Repo mit dem Hook an seinem echten Ort (``.githooks/pre-commit``).

    Der Hook leitet ROOT aus ``__file__`` ab; in ``.git/hooks/`` kopiert waere ROOT das
    ``.git``-Verzeichnis und alle git-Aufrufe liefen im falschen Kontext.
    """
    repo = tmp_path / name
    (repo / ".githooks").mkdir(parents=True)
    _git(repo, "init", "-q")
    for key, value in (("user.email", "t@e.invalid"), ("user.name", "T"),
                       ("core.hooksPath", ".githooks")):
        _git(repo, "config", key, value)
    ziel = repo / ".githooks" / "pre-commit"
    ziel.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    ziel.chmod(ziel.stat().st_mode | stat.S_IEXEC)
    return repo


def _commit(repo, message="x"):
    return subprocess.run(["git", "-C", str(repo), "commit", "-m", message],
                          capture_output=True, text=True)


# ---------------------------------------------------------------------------- R6-1
class TestR6PreCommitIndex:
    def test_r6_1_umlaut_pfad_wird_geprueft(self, tmp_path):
        """R6-1: git quotet 'täst.py' zu '"t\\303\\244st.py"', 'git show' scheitert,
        alle Gates uebersprangen die Datei — Token UND Syntaxfehler gingen mit Exit 0 durch."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "täst.py").write_text(f'API_KEY = "{TOKEN}"\ndef x(:\n', encoding="utf-8")
        _git(repo, "add", "-A")

        ergebnis = _commit(repo)

        assert ergebnis.returncode != 0, "Nicht-ASCII-Pfad wurde durchgelassen"
        text = ergebnis.stdout + ergebnis.stderr
        assert "täst.py" in text or "st.py" in text

    def test_r6_1_ascii_pfad_bleibt_geprueft(self, tmp_path):
        """Kontrolle: derselbe Inhalt mit ASCII-Namen wurde schon vorher gefangen."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "ok.py").write_text(f'API_KEY = "{TOKEN}"\n', encoding="utf-8")
        _git(repo, "add", "-A")

        assert _commit(repo).returncode != 0

    def test_r6_1_ruff_prueft_den_index(self, tmp_path):
        """R6-1 (gleiche Klasse): ruff lief auf der Arbeitskopie, ein gestagter F401
        war unsichtbar, sobald der Editor ihn behoben hatte."""
        import shutil

        if shutil.which("ruff") is None and not (pathlib.Path.home() / ".local" /
                                                 "bin" / "ruff").is_file():
            pytest.skip("ruff nicht installiert")
        repo = _repo_mit_hook(tmp_path)
        datei = repo / "lint.py"
        datei.write_text("import os\n", encoding="utf-8")      # F401, gestagt
        _git(repo, "add", "-A")
        datei.write_text("x = 1\n", encoding="utf-8")          # Arbeitskopie saeuber

        assert _commit(repo).returncode != 0, "gestagter F401 wurde nicht geprueft"

    def test_r6_1_sauberer_commit_geht_durch(self, tmp_path):
        repo = _repo_mit_hook(tmp_path)
        (repo / "ok.md").write_text("nur text\n", encoding="utf-8")
        _git(repo, "add", "-A")
        assert _commit(repo).returncode == 0


# --------------------------------------------------------------------- R6-2 / R6-11
def _import(home: pathlib.Path, db: pathlib.Path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES")}
    env["HERMES_HOME"] = str(home)
    return subprocess.run([sys.executable, str(PLUGIN / "importer.py"), "--db", str(db)],
                          env=env, capture_output=True, text=True)


def _origins(db: pathlib.Path) -> set[str]:
    conn = sqlite3.connect(db)
    try:
        return {row[0] for row in conn.execute("SELECT DISTINCT origin FROM entries")}
    finally:
        conn.close()


class TestR6PurgeGrenze:
    def test_r6_2_profil_origin_ueberlebt_default_home_lauf(self, tmp_path):
        """R6-2: 'under' war ein Praefix auf HERMES_HOME — Profile liegen darunter,
        ein Default-Home-Lauf loeschte ihren Bestand."""
        home = tmp_path / "home"
        profil = home / "profiles" / "bench"
        for d in (home / "memories", home / "skills" / "demo", profil / "memories"):
            d.mkdir(parents=True)
        (home / "memories" / "MEMORY.md").write_text("Fakt im Default-Home\n", encoding="utf-8")
        (home / "memories" / "USER.md").write_text("Nutzer\n", encoding="utf-8")
        (home / "skills" / "demo" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
        (profil / "memories" / "MEMORY.md").write_text("Fakt im Profil\n", encoding="utf-8")
        db = tmp_path / "mem.db"

        _import(profil, db)
        profil_origin = str(profil / "memories" / "MEMORY.md")
        assert profil_origin in _origins(db), "Profil-Origin wurde nicht indiziert"

        lauf = _import(home, db)

        assert profil_origin in _origins(db), "Default-Home-Lauf hat den Profil-Origin geloescht"
        assert "1 verwaist" not in lauf.stdout

    def test_r6_2_echt_verwaister_eigener_origin_wird_weiter_geloescht(self, tmp_path):
        """Gegenprobe: die Grenze darf das Aufraeumen echter Loeschungen nicht abschalten."""
        home = tmp_path / "home"
        (home / "memories").mkdir(parents=True)
        (home / "skills").mkdir(parents=True)
        store = Store(str(tmp_path / "s.db"))
        weg_origin = str(home / "memories" / "MEMORY.md")
        store.replace_origins({weg_origin: [{"content": "alter Fakt", "source": "memory"}]})

        # keep enthaelt jetzt auch eine Datei, die es unter memories/ noch GIBT: seit
        # R7 bleibt der Bestand einer Wurzel stehen, unter der der Lauf nichts gesehen
        # hat (leerer/teilrestaurierter Baum). Ohne diesen Eintrag waere memories/
        # "leer" und der verwaiste MEMORY.md-Origin ueberlebte - was der Test nicht meint.
        (home / "memories" / "USER.md").write_text("aktueller Fakt\n", encoding="utf-8")
        entfernt = store.purge_missing_origins(
            {str(home / "memories" / "USER.md"), str(home / "skills" / "x" / "SKILL.md")},
            under=[str(home / "memories"), str(home / "skills")])

        assert entfernt == 1
        store.close()

    def test_r6_11_nicht_posix_origins_bleiben(self, tmp_path):
        """R6-11: os.path.isabs() hielt Windows-/relative/~-Pfade fuer 'nicht absolut'
        und loeschte sie unabhaengig von der Grenze."""
        store = Store(str(tmp_path / "s.db"))
        fremd = ["C:\\Users\\x\\MEMORY.md", "../fremd/MEMORY.md", "~/alt/MEMORY.md"]
        store.replace_origins({**{o: [{"content": f"Fakt {i}", "source": "memory"}]
                                 for i, o in enumerate(fremd)},
                               "/home/ich/memories/MEMORY.md":
                                   [{"content": "eigener Fakt", "source": "memory"}]})

        entfernt = store.purge_missing_origins({"/home/ich/memories/MEMORY.md"},
                                               under="/home/ich/memories")

        assert entfernt == 0, f"Nicht-POSIX-Origins wurden geloescht (entfernt={entfernt})"
        assert set(fremd) <= _origins_from(store)
        store.close()


def _origins_from(store) -> set[str]:
    return {row[0] for row in store._connect().execute("SELECT DISTINCT origin FROM entries")}


# --------------------------------------------------------------------- R6-3 / R6-4
class TestR6IndexPruefung:
    def test_r6_3_uebersprungene_pruefung_wird_nicht_gestempelt(self, tmp_path):
        """R6-3: checked=False wurde als 'geprueft' gestempelt — danach uebersprang jeder
        Start die Pruefung und der kaputte Index blieb fuer immer unsichtbar."""
        db = str(tmp_path / "s1.db")
        store = Store(db)
        for i in range(20):
            store.add(f"Fakt {i} ueber Port {7000 + i}", origin="/o/a.md")
        store.close()
        os.remove(db + ".fts-check")          # Zustand unbekannt -> naechster Start prueft
        roh = sqlite3.connect(db)
        roh.execute("INSERT INTO entries_fts(entries_fts) VALUES('delete-all')")
        roh.commit()
        roh.close()

        sperre = sqlite3.connect(db, timeout=0.1, isolation_level=None)
        sperre.execute("BEGIN EXCLUSIVE")
        unter_sperre = Store(db)
        assert unter_sperre.integrity_check(rebuild_on_failure=True)["checked"] is False
        unter_sperre.close()
        sperre.execute("ROLLBACK")
        sperre.close()

        assert not os.path.exists(db + ".fts-check"), \
            "uebersprungene Pruefung wurde als bestanden gestempelt"

        sauber = Store(db)
        assert len(sauber.search("Fakt", limit=50)) == 20, \
            "Index wurde nicht geprueft/repariert"
        sauber.close()

    def test_r6_4_init_alarm_verschwindet_nach_erfolgreicher_suche(self, tmp_path):
        """R6-4: der SUCHINDEX-Alarm aus einer blockierten Schema-Init blieb fuer die
        gesamte Prozess-Lebensdauer stehen."""
        db = str(tmp_path / "s2.db")
        store = Store(db)
        store.add("Fakt ueber SearXNG Port 8081", origin="/o/b.md")
        store.close()
        roh = sqlite3.connect(db)
        roh.execute("DROP TRIGGER entries_au")   # Schema unvollstaendig -> executescript
        roh.commit()
        roh.close()

        sperre = sqlite3.connect(db, timeout=0.1, isolation_level=None)
        sperre.execute("BEGIN EXCLUSIVE")
        blockiert = Store(db)
        assert blockiert.last_error and blockiert.last_error.startswith("SUCHINDEX")
        sperre.execute("ROLLBACK")
        sperre.close()

        assert len(blockiert.search("SearXNG")) >= 1
        assert blockiert.last_error is None, "Alarm klebt trotz erfolgreicher Suche"
        blockiert.close()

    def test_r6_4_prefetch_liefert_fakten_statt_banner(self, tmp_path):
        """Der eigentliche Schaden: prefetch() gab bei gesetztem Alarm einen Banner
        zurueck statt der Erinnerung — fuer die ganze Prozess-Laufzeit."""
        db = str(tmp_path / "s3.db")
        store = Store(db)
        store.add("Fakt ueber SearXNG Port 8081", origin="/o/c.md")
        store.close()
        roh = sqlite3.connect(db)
        roh.execute("DROP TRIGGER entries_au")
        roh.commit()
        roh.close()

        provider = Fts5MemoryProvider({**DEFAULTS, "dbPath": db})
        sperre = sqlite3.connect(db, timeout=0.1, isolation_level=None)
        sperre.execute("BEGIN EXCLUSIVE")
        provider._store_instance()          # Store entsteht UNTER der Sperre
        sperre.execute("ROLLBACK")
        sperre.close()

        block = provider.prefetch("SearXNG Port", session_id="x")

        assert "SearXNG" in block
        assert "SUCHINDEX" not in block
        provider.shutdown()


# ---------------------------------------------------------------------------- R6-5
class TestR6PrefetchReihenfolge:
    def test_r6_5_min_score_normiert_nach_dem_quellenfilter(self, tmp_path):
        """R6-5: minScore normierte gegen den besten Treffer ALLER Quellen; der wurde
        danach weggefiltert und die verbleibenden fielen unter die Schwelle."""
        db = str(tmp_path / "p.db")
        store = Store(db)
        # memory-Treffer mit hoher Termfrequenz dominieren bm25, fallen aber weg.
        store.add("Port Port Port Port Port Port SearXNG Konfiguration",
                  source="memory", origin="m", scope="memory")
        store.add("Port Port Port Port Port SearXNG zweite Notiz",
                  source="memory", origin="m2", scope="memory")
        store.add("Am Rande erwaehnt: Port", source="skill", origin="k", scope="skill")
        store.add("Nebenbei ein Port im Text", source="skill", origin="k2", scope="skill")
        store.close()

        def lauf(**cfg):
            provider = Fts5MemoryProvider({**DEFAULTS, "dbPath": db, **cfg})
            ergebnis = provider.prefetch("Port", session_id="x")
            provider.shutdown()
            return ergebnis

        nur_skill = lauf(includeSources="skill")
        mit_schwelle = lauf(includeSources="skill", minScore=0.7)

        assert "Port" in nur_skill
        assert mit_schwelle, "minScore 0.7 hat trotz vorhandener skill-Treffer alles verworfen"
        assert "[skill]" in mit_schwelle
        assert "[memory]" not in mit_schwelle


# ---------------------------------------------------------------------------- R6-6
class TestR6UnlesbaresVerzeichnis:
    def test_r6_6_unlesbare_wurzel_wird_gemeldet_und_nicht_gepurged(self, tmp_path):
        """R6-6: os.walk uebersprang ein unlesbares Verzeichnis stumm, purge wertete
        dessen Eintraege als geloescht (gemessen: 1 Eintrag weg, 0 Warnungen)."""
        home = tmp_path / "home"
        for d in ("memories", "skills/a", "skills/b"):
            (home / d).mkdir(parents=True)
        (home / "memories" / "MEMORY.md").write_text("Fakt\n", encoding="utf-8")
        (home / "memories" / "USER.md").write_text("Nutzer\n", encoding="utf-8")
        (home / "skills" / "a" / "SKILL.md").write_text("# A\n\nInhalt A\n", encoding="utf-8")
        (home / "skills" / "b" / "SKILL.md").write_text("# B\n\nInhalt B\n", encoding="utf-8")
        db = tmp_path / "mem.db"
        _import(home, db)
        # Fremdes Home -> Origin traegt den Home-Namen als Praefix (R7-8/R8-14): sonst
        # kollidiert derselbe Relativpfad mit dem Default-Home.
        a_origin = f"{home.name}/skills/a/SKILL.md"
        assert a_origin in _origins(db)

        gesperrt = home / "skills" / "a"
        os.chmod(gesperrt, 0o000)
        try:
            lauf = _import(home, db)
        finally:
            os.chmod(gesperrt, 0o755)

        assert a_origin in _origins(db), "Index-Anteil des unlesbaren Verzeichnisses wurde geloescht"
        assert "verwaist entfernt (0" in lauf.stdout or "0 verwaist" in lauf.stdout
        assert "WARNUNG" in lauf.stderr, "unlesbares Verzeichnis blieb still"

    def test_r6_6_geloeschter_skill_wird_weiter_gepurged(self, tmp_path):
        """Gegenprobe zur relativen Aufloesung: ein wirklich geloeschter Skill
        (Origin ``skills/b/SKILL.md``) muss aus dem Index verschwinden."""
        home = tmp_path / "home"
        for d in ("memories", "skills/a", "skills/b"):
            (home / d).mkdir(parents=True)
        (home / "memories" / "MEMORY.md").write_text("Fakt\n", encoding="utf-8")
        (home / "memories" / "USER.md").write_text("Nutzer\n", encoding="utf-8")
        (home / "skills" / "a" / "SKILL.md").write_text("# A\n\nInhalt A\n", encoding="utf-8")
        (home / "skills" / "b" / "SKILL.md").write_text("# B\n\nInhalt B\n", encoding="utf-8")
        db = tmp_path / "mem.db"
        _import(home, db)
        b_origin = f"{home.name}/skills/b/SKILL.md"
        assert b_origin in _origins(db)

        import shutil
        shutil.rmtree(home / "skills" / "b")
        lauf = _import(home, db)

        assert b_origin not in _origins(db), "geloeschter Skill blieb im Index"
        assert "1 verwaist" in lauf.stdout


# --------------------------------------------------------------------- R6-7 / R6-10
class TestR6VersionUndSymlinks:
    def test_r6_7_user_version_bleibt_bei_neuerer_db(self, tmp_path):
        """R6-7: executescript setzte den Stempel einer neueren DB auf 3 zurueck.

        Die Test-DB bekommt bewusst SCHEMA_VERSION + 1: der Fall heisst "neuere DB",
        nicht "Version 4".
        """
        db = str(tmp_path / "neu.db")
        store = Store(db)
        store.add("Fakt ueber Port 4711", origin="/o/a.md")
        store.close()
        roh = sqlite3.connect(db)
        roh.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
        roh.commit()
        roh.close()

        store = Store(db)
        assert store._db_version() == SCHEMA_VERSION + 1, \
            "neuere Schema-Version wurde ueberschrieben"
        assert store.search("Port 4711"), "Store blieb unbenutzbar"
        store.close()
        assert Store(db)._db_version() == SCHEMA_VERSION + 1

    def test_r6_7_alt_db_bekommt_den_stempel(self, tmp_path):
        """Die zweite Haelfte: eine vollstaendige Alt-DB (user_version 0) wurde nie
        gestempelt und konnte von einem spaeteren Schema-Bump nicht invalidiert werden."""
        db = str(tmp_path / "alt.db")
        store = Store(db)
        store.add("Fakt ueber Port 4712", origin="/o/a.md")
        store.close()
        roh = sqlite3.connect(db)
        roh.execute("PRAGMA user_version=0")
        roh.commit()
        roh.close()

        store = Store(db)
        store.close()

        roh = sqlite3.connect(db)
        assert roh.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION, \
            "Alte DB ohne Stempel bekam nicht die aktuelle Schema-Version"
        roh.close()

    def test_r6_10_symlink_datei_wird_nicht_indiziert(self, tmp_path):
        """R6-10: nur Verzeichnis-Symlinks fielen raus; ein Link unter references/ auf
        eine Datei ausserhalb des Baums wurde indiziert."""
        home = tmp_path / "home"
        for d in ("memories", "skills/demo/references", "outside"):
            (home / d).mkdir(parents=True)
        (home / "memories" / "MEMORY.md").write_text("Fakt\n", encoding="utf-8")
        (home / "memories" / "USER.md").write_text("Nutzer\n", encoding="utf-8")
        (home / "skills" / "demo" / "SKILL.md").write_text("# Demo\n\nInhalt\n", encoding="utf-8")
        (home / "outside" / "geheim.md").write_text("GEHEIMER INHALT 4711\n", encoding="utf-8")
        os.symlink(str(home / "outside" / "geheim.md"),
                   str(home / "skills" / "demo" / "references" / "link.md"))
        db = tmp_path / "mem.db"

        lauf = _import(home, db)

        assert lauf.returncode == 0, lauf.stderr
        conn = sqlite3.connect(db)
        treffer = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE content LIKE '%GEHEIMER%'").fetchone()[0]
        conn.close()
        assert treffer == 0, "Inhalt ausserhalb des Baums wurde indiziert"


# --------------------------------------------------------------------- R6-8 / R6-9
class TestR6ToolBudget:
    def _provider(self, tmp_path, **cfg):
        db = str(tmp_path / "t.db")
        store = Store(db)
        for i in range(60):
            store.add(f"Eintrag {i} ueber Port {6000 + i} mit etwas Text",
                      origin="y", scope="s")
        store.close()
        return Fts5MemoryProvider({**DEFAULTS, "dbPath": db, **cfg})

    def test_r6_8_tool_max_chars_ist_eine_obergrenze(self, tmp_path):
        """R6-8: max(200, min(...)) machte aus toolMaxChars=100 eine Antwort mit 191
        Zeichen — die Untergrenze stand aussen und gewann gegen die Konfiguration."""
        provider = self._provider(tmp_path, toolMaxChars=100)
        antwort = provider.handle_tool_call("fts5_memory_search",
                                           {"query": "Eintrag", "limit": 20})
        assert len(antwort) <= 100, f"Antwort war {len(antwort)} Zeichen bei Cap 100"
        provider.shutdown()

    def test_r6_9_list_ist_gedeckelt(self, tmp_path):
        """R6-9: limit=100000 lieferte 33.595 Zeichen, waehrend search() gedeckelt war."""
        provider = self._provider(tmp_path)
        antwort = provider.handle_tool_call("fts5_memory_list", {"limit": 100000})
        assert len(antwort) <= 6200, f"list lieferte {len(antwort)} Zeichen"
        daten = json.loads(antwort)
        assert daten.get("omitted", 0) > 0
        provider.shutdown()

    def test_r6_9_context_ist_gedeckelt(self, tmp_path):
        """R6-9: span=5 + snippet=0 lieferte sechs Volltexte (54.518 Zeichen)."""
        provider = self._provider(tmp_path)
        erste = json.loads(provider.handle_tool_call("fts5_memory_search",
                                                    {"query": "Eintrag", "limit": 1}))
        ziel = erste["results"][0]["id"]
        antwort = provider.handle_tool_call("fts5_memory_context",
                                           {"id": ziel, "span": 5, "snippet": 0})
        assert len(antwort) <= 6200, f"context lieferte {len(antwort)} Zeichen"
        provider.shutdown()
