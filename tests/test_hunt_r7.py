"""Regressionstests fuer Bug-Hunt-Runde 7 (R7-1 .. R7-18).

Jeder Test entspricht einem gefileten Befund (Session 8d36562b-82e) und faellt auf dem
Stand 0.1.15 durch. Messwerte und verworfene Kandidaten stehen in
BUGHUNT-2026-11-22-runde7.md.

R7-5 hat keinen Verhaltenstest: das Test-Gate des Hooks laeuft in einem Mini-Repo immer
in das Coverage-Gate (90 %), damit waere "blockiert" nicht vom richtigen Grund
unterscheidbar. Der Befund wurde manuell gemessen (Datei im Arbeitsbaum -> exit 1,
Datei geloescht -> exit 0) und wird hier strukturell gegen Rueckfall gesichert.
"""
from __future__ import annotations

import json
import os
import pathlib
import stat
import subprocess

import pytest
from fts5_memory import Fts5MemoryProvider, _budget_texte, _cap_rows, _truncate
from fts5_memory.store import Store

PLUGIN = pathlib.Path(__file__).resolve().parent.parent
HOOK = PLUGIN / ".githooks" / "pre-commit"
TOKEN = "ghp_" + "A" * 36


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def _repo_mit_hook(tmp_path, name="repo"):
    repo = tmp_path / name
    (repo / ".githooks").mkdir(parents=True)
    _git(repo, "init", "-q")
    for key, value in (("user.email", "t@e.invalid"), ("user.name", "T"),
                       ("core.hooksPath", ".githooks")):
        _git(repo, "config", key, value)
    ziel = repo / ".githooks" / "pre-commit"
    ziel.write_text(HOOK.read_text(encoding="utf-8"), encoding="utf-8")
    ziel.chmod(ziel.stat().st_mode | stat.S_IEXEC)
    # ruff.toml im Repo: sonst prueft ruff mit Default-Regeln und die Faelle sind nicht
    # mehr zuordenbar.
    (repo / "ruff.toml").write_text('select = ["E", "F", "W", "I"]\n', encoding="utf-8")
    (repo / "basis.py").write_text("def g():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", "basis")
    return repo


def _commit(repo, message="x"):
    return subprocess.run(["git", "-C", str(repo), "commit", "-m", message],
                          capture_output=True, text=True)


# ---------------------------------------------------------------------------- R7-3
class TestR7RenameBypass:
    def test_r7_3_rename_mit_secret_wird_blockiert(self, tmp_path):
        """R7-3: `git mv` + kleine Aenderung ist ein R; --diff-filter=ACM liess den
        Eintrag weg, damit lief der Commit an ALLEN Gates vorbei (Token im Commit)."""
        repo = _repo_mit_hook(tmp_path)
        alt = repo / "r_täst.py"
        alt.write_text("\n".join(f"v{i} = {i}" for i in range(20)) + "\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "--no-verify", "-m", "pre")

        _git(repo, "mv", "r_täst.py", "r_neu.py")
        zeilen = [f"v{i} = {i}" for i in range(20)]
        zeilen[3] = f'TOKEN = "{TOKEN}"'
        (repo / "r_neu.py").write_text("\n".join(zeilen) + "\n", encoding="utf-8")
        _git(repo, "add", "-A")

        lauf = _commit(repo)

        assert lauf.returncode != 0, "Rename-Bypass: Commit ging durch"
        assert "Secret" in lauf.stdout + lauf.stderr

    def test_r7_3_reiner_rename_bleibt_moeglich(self, tmp_path):
        """Gegenprobe: die Grenze darf einen harmlosen Rename nicht blockieren."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "a.py").write_text("x = 1\ny = 2\nz = 3\nw = 4\n", encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "--no-verify", "-m", "pre")

        _git(repo, "mv", "a.py", "b.py")
        lauf = _commit(repo)

        assert lauf.returncode == 0, lauf.stdout + lauf.stderr


# ---------------------------------------------------------------------------- R7-4
class TestR7LeereWurzel:
    def test_r7_4_leere_scan_wurzel_loescht_keinen_bestand(self, tmp_path, caplog):
        """R7-4: memories/ lesbar + skills/ LEER loeschte 23.955 von 23.983 Zeilen.
        Der Docstring nennt 'leerer Skill-Baum' ausdruecklich als geschuetzten Fall."""
        mem = tmp_path / "memories"
        skills = tmp_path / "skills"
        mem.mkdir()
        skills.mkdir()
        store = Store(str(tmp_path / "s.db"))
        store.add("Skill-Fakt", source="skill", origin=str(skills / "a" / "SKILL.md"))
        store.add("Memory-Fakt", source="memory", origin=str(mem / "MEMORY.md"))

        with caplog.at_level("WARNING"):
            weg = store.purge_missing_origins({str(mem / "MEMORY.md")},
                                              under=[str(mem), str(skills)])

        assert weg == 0, f"leere Wurzel hat {weg} Zeilen geloescht"
        assert store.search("Skill-Fakt", limit=5), "Skill-Bestand ist weg"
        assert any("ohne Quellen" in r.message for r in caplog.records)
        store.close()

    def test_r7_4_leere_wurzel_raeumt_die_echte_wurzel_weiter(self, tmp_path):
        """Gegenprobe: eine GEFUELLTE Wurzel raeumt weiterhin auf."""
        mem = tmp_path / "memories"
        skills = tmp_path / "skills"
        mem.mkdir()
        skills.mkdir()
        (mem / "MEMORY.md").write_text("da\n", encoding="utf-8")
        store = Store(str(tmp_path / "s.db"))
        store.add("weg", source="memory", origin=str(mem / "ALT.md"))

        weg = store.purge_missing_origins({str(mem / "MEMORY.md")},
                                         under=[str(mem), str(skills)])

        assert weg == 1
        store.close()


# ------------------------------------------------------------------------- R7-17/18
class TestR7PurgeGrenze:
    def test_r7_17_ohne_wurzel_wird_nichts_geloescht(self, tmp_path):
        """R7-17: under='' hiess "alles ausserhalb keep loeschen" (23.983 -> 28)."""
        store = Store(str(tmp_path / "s.db"))
        store.add("Fakt", source="skill", origin="skills/a/SKILL.md")

        assert store.purge_missing_origins({"skills/b/SKILL.md"}) == 0
        assert store.search("Fakt", limit=5)
        store.close()

    def test_r7_17_path_objekt_wirft_kein_typeerror(self, tmp_path):
        """R7-17: list(Path) warf TypeError - nach replace_origins, halb fertiger Lauf."""
        store = Store(str(tmp_path / "s.db"))
        store.add("Fakt", source="skill", origin="skills/a/SKILL.md")

        assert store.purge_missing_origins({"skills/b/SKILL.md"}, under=tmp_path) == 0
        store.close()

    def test_r7_18_fremdpfad_in_unterbrochen_kippt_basis_nicht(self, tmp_path):
        """R7-18: ein Pfad ausserhalb zog commonpath nach oben und schaltete das
        Aufraeumen global ab (deleted=0 statt 1)."""
        mem = tmp_path / "memories"
        skills = tmp_path / "skills"
        mem.mkdir()
        skills.mkdir()
        (mem / "MEMORY.md").write_text("da\n", encoding="utf-8")
        store = Store(str(tmp_path / "s.db"))
        store.add("weg", source="memory", origin=str(mem / "ALT.md"))

        weg = store.purge_missing_origins(
            {str(mem / "MEMORY.md")}, under=[str(mem), str(skills)],
            unterbrochen=["/tmp/fremd", "nur-relativ"])

        assert weg == 1, "Fremdpfad in unterbrochen hat das Aufraeumen abgeschaltet"
        store.close()


# ---------------------------------------------------------------------------- R7-1
class TestR7StoreAusfall:
    def test_r7_1_kaputte_db_wird_gemeldet(self, tmp_path):
        """R7-1: Store() warf DatabaseError, prefetch()/system_prompt_block() gaben
        still "" zurueck - der Agent sah "nichts gespeichert" statt "kaputt"."""
        db = tmp_path / "corrupt.db"
        store = Store(str(db))
        for i in range(200):
            store.add(f"Hetzner Port {8000 + i} Fakt {i} " + "x" * 60, source="skill",
                      origin=f"/tmp/o{i}.md")
        store.close()
        # Header zerstoeren statt eine Stelle in der Mitte zu patchen: ein Patch in der
        # Mitte trifft je nach Seitenlayout Daten- oder Indexseiten und wird mal sofort,
        # mal erst beim Lesen bemerkt — der Test war dadurch flaky (gemessen: 1 von 30
        # Laeufen kam bis zur Suche durch). Ein kaputter Header ist immer ein
        # DatabaseError beim Oeffnen, also deterministisch.
        roh = db.read_bytes()
        db.write_bytes(b"XXXXXXXXXXXXXXX" + roh[15:])

        prov = Fts5MemoryProvider({"dbPath": str(db)})

        assert "AUSGEFALLEN" in prov.system_prompt_block()
        assert "AUSGEFALLEN" in prov.prefetch("Hetzner Port")
        # Der Tool-Pfad war schon immer sichtbar und muss es bleiben.
        assert "error" in prov.handle_tool_call("fts5_memory_search", {"query": "Hetzner"})


# ----------------------------------------------------------------------- R7-9/10/11
class TestR7Budgets:
    pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

    @pytest.mark.parametrize("content_len,budget", [(9000, 6000), (50000, 20000),
                                                    (300, 6000), (9000, 1000)])
    def test_r7_9_cap_rows_haelt_das_budget(self, content_len, budget):
        """R7-9: die Reserve 80 war kleiner als der echte JSON-Rahmen (260-330)."""
        row = {"id": 1, "content": "x" * content_len, "source": "skill",
               "origin": "/home/jo/.hermes/skills/ivory-green/ivory-green/references/"
                         "deployment-workflow/xyz.md",
               "scope": "references", "skill": "ivory-green",
               "created_at": "2026-11-22T17:00:00+00:00"}
        rows, used, omitted = _cap_rows([row], budget)
        payload = {"entries": rows, "chars": used}
        if omitted:
            payload["omitted"] = omitted
        aus = json.dumps(payload, ensure_ascii=False)
        assert len(aus) <= budget, f"{len(aus)} > {budget}"

    @pytest.mark.parametrize("n,budget", [(6, 100), (11, 100), (6, 6000), (2, 80)])
    def test_r7_10_budget_texte_haelt_die_summe(self, n, budget):
        """R7-10: die Untergrenze 40 war nicht an budget gekoppelt (n=11, budget=100 -> 440)."""
        texte = _budget_texte(["y" * 20000 for _ in range(n)], budget)
        assert sum(len(t) for t in texte) <= budget
        assert all(len(t) >= 1 for t in texte)

    def test_r7_11_truncate_kollabiert_nicht_auf_ein_wort(self):
        """R7-11: 'chunk 5' + 9.000 Zeichen ohne weiteres Leerzeichen -> 'chunk 5…'."""
        text = "chunk 5" + "A" * 9000
        aus = _truncate(text, 400)
        assert len(aus) >= 300, f"Snippet kollabierte auf {len(aus)} Zeichen: {aus!r}"
        assert aus.endswith("…")


# --------------------------------------------------------------------- R7-5/6/12-16
class TestR7PreCommit:
    def test_r7_5_teststufe_haengt_nicht_am_arbeitsbaum(self):
        """R7-5: `p.suffix == ".py" and p.is_file()` prueft den ARBEITSBAUM; eine
        gestagte .py ohne Arbeitsdatei liess die Teststufe entfallen (exit 0).

        Verhalten manuell gemessen (siehe Modul-Docstring); hier nur der Rueckfall-Schutz.
        """
        quelle = HOOK.read_text(encoding="utf-8")
        zeile = next(z for z in quelle.splitlines() if 'if any(p.suffix == ".py"' in z)
        assert "is_file()" not in zeile, f"Teststufe haengt wieder am Arbeitsbaum: {zeile}"

    def test_r7_6_latin1_datei_wird_nicht_abgelehnt(self, tmp_path):
        """R7-6: utf-8/replace machte aus einer gueltigen latin-1-Datei einen Syntaxfehler."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "latin1.py").write_bytes(
            "# -*- coding: latin-1 -*-\ngrüße = 1\n".encode("latin-1"))
        _git(repo, "add", "-A")
        lauf = _commit(repo)
        assert lauf.returncode == 0, lauf.stdout + lauf.stderr

    def test_r7_12_dateiname_aus_whitespace_wird_geprueft(self, tmp_path):
        """R7-12: `if name.strip()` warf die Datei ' ' aus allen Gates."""
        repo = _repo_mit_hook(tmp_path)
        (repo / " ").write_text(f'TOKEN = "{TOKEN}"\n', encoding="utf-8")
        _git(repo, "add", " ")
        lauf = _commit(repo)
        assert lauf.returncode != 0, "Datei aus Whitespace ging ungeprueft durch"
        assert "Secret" in lauf.stdout + lauf.stderr

    def test_r7_13_pfad_mit_stage_syntax_ist_committbar(self, tmp_path):
        """R7-13: 'git show :1:foo.py' las Stage 1 von foo.py -> exit 128, nie committbar."""
        repo = _repo_mit_hook(tmp_path)
        (repo / "1:foo.py").write_text("x = 1\n", encoding="utf-8")
        _git(repo, "add", "1:foo.py")
        lauf = _commit(repo)
        assert lauf.returncode == 0, lauf.stdout + lauf.stderr

    def test_r7_14_symlink_auf_py_wird_nicht_gelintet(self, tmp_path):
        """R7-14: der Link-Zieltext wurde als Quelltext geparst (F821/W292)."""
        repo = _repo_mit_hook(tmp_path)
        os.symlink("basis.py", repo / "link.py")
        _git(repo, "add", "link.py")
        lauf = _commit(repo)
        assert lauf.returncode == 0, lauf.stdout + lauf.stderr

    def test_r7_16_ungueltiges_utf8_im_namen_erzeugt_keinen_traceback(self, tmp_path):
        """R7-16: print() des Dateinamens warf UnicodeEncodeError statt der Fehlerliste."""
        repo = _repo_mit_hook(tmp_path)
        # Path / bytes geht nicht: den Pfad als Bytes zusammensetzen.
        roh = os.fsencode(repo) + b"/x\xffy.py"
        with open(roh, "wb") as fh:
            fh.write(f'TOKEN = "{TOKEN}"\n'.encode())
        _git(repo, "add", "-A")
        lauf = _commit(repo)
        assert lauf.returncode != 0
        assert "Traceback" not in lauf.stdout + lauf.stderr
        assert "Secret" in lauf.stdout + lauf.stderr
