"""Regressionstests fuer Bug-Hunt-Runde 8 (R8-1 .. R8-17).

Jeder Test entspricht einem gefileten Befund (Session 067db38c-2c0) und faellt auf dem
Stand 0.1.16 durch. Messwerte und verworfene Kandidaten stehen in
BUGHUNT-2026-11-22-runde8.md.

Schwerpunkt: die drei P1/P2-Befunde sitzen in Code, der einen frueheren Befund
schliessen sollte — darum pruefen die Tests die ZUSICHERUNG, nicht die Umsetzung.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import stat
import subprocess

import pytest
from fts5_memory import Fts5MemoryProvider, _cap_rows, _snippet
from fts5_memory.store import MIN_BESTAND_FUER_ANTEIL, Store

PLUGIN = pathlib.Path(__file__).resolve().parent.parent
HOOK = PLUGIN / ".githooks" / "pre-commit"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True)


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
    # Kein pytest/Coverage in den Mini-Repos: sonst entscheidet das Coverage-Gate, nicht
    # das gepruefte Gate, und "blockiert" waere nicht vom richtigen Grund zu trennen.
    (repo / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n",
                                         encoding="utf-8")
    # Bewusst KEIN tests/-Verzeichnis: ohne es ueberspringt der Hook die Teststufe, und
    # "blockiert" ist dann eindeutig dem geprueften Gate zuzuordnen. Mit tests/ wuerde
    # das Coverage-Gate (90 %) jeden Commit abbrechen.
    return repo


def _commit(repo, msg="x", env=None):
    umgebung = dict(os.environ, **(env or {}))
    return subprocess.run(["git", "-C", str(repo), "commit", "-qm", msg],
                          capture_output=True, text=True, env=umgebung)


# --------------------------------------------------------------- Store / purge

def _store_mit_origins(tmp_path, anzahl: int, name="p.db") -> Store:
    """Kleiner Store mit ``anzahl`` relativen Skill-Origins aus EINER Wurzel."""
    store = Store(str(tmp_path / name))
    for i in range(anzahl):
        store.add(f"inhalt {i}", source="skill", origin=f"skills/s{i:03d}/SKILL.md",
                  skill=f"s{i:03d}")
    return store


def test_r8_1_fremdes_home_loescht_nichts(tmp_path):
    """R8-1 (P1): fremdes HERMES_HOME loeschte 88,9 % des Bestands.

    Die DB-Origins sind relativ (``skills/...``); ein Lauf mit fremder Wurzel loest sie
    gegen diese Wurzel auf, findet in ``keep`` nur die eigenen Dateien und wertet den
    Rest als geloescht. Gemessen auf der echten DB: 23.983 -> 2.667 Zeilen.
    """
    store = _store_mit_origins(tmp_path, 60)
    vor = store.stats()["entries"]
    fremd = tmp_path / "fremdes_home"
    (fremd / "skills" / "s000").mkdir(parents=True)
    (fremd / "skills" / "s000" / "SKILL.md").write_text("x", encoding="utf-8")
    (fremd / "memories").mkdir()
    (fremd / "memories" / "MEMORY.md").write_text("y", encoding="utf-8")
    keep = {"skills/s000/SKILL.md", str(fremd / "memories" / "MEMORY.md")}
    deleted = store.purge_missing_origins(
        keep, under=[str(fremd / "memories"), str(fremd / "skills")])
    assert deleted == 0, "fremde Wurzel darf den Bestand nicht als verwaist werten"
    assert store.stats()["entries"] == vor
    store.close()


def test_r8_2_teilrestaurierter_baum_loescht_nichts(tmp_path):
    """R8-2 (P2): EIN verbliebener Skill genuegte, um 23.927 Zeilen zu loeschen."""
    store = _store_mit_origins(tmp_path, 60)
    vor = store.stats()["entries"]
    wurzel = tmp_path / "skills"
    (wurzel).mkdir()
    (wurzel / "s000").mkdir()
    (wurzel / "s000" / "SKILL.md").write_text("x", encoding="utf-8")
    deleted = store.purge_missing_origins({"skills/s000/SKILL.md"}, under=[str(wurzel)])
    assert deleted == 0
    assert store.stats()["entries"] == vor
    store.close()


def test_r8_2_legitimes_loeschen_laeuft(tmp_path):
    """Gegenprobe: einzelne geloeschte Quellen muessen weiter aufgeraeumt werden."""
    store = _store_mit_origins(tmp_path, 60)
    wurzel = tmp_path / "skills"
    keep = []
    for i in range(60):
        if i < 3:            # diese drei gelten als geloescht
            continue
        pfad = wurzel / f"s{i:03d}"
        pfad.mkdir(parents=True)
        (pfad / "SKILL.md").write_text("x", encoding="utf-8")
        keep.append(f"skills/s{i:03d}/SKILL.md")
    deleted = store.purge_missing_origins(keep, under=[str(wurzel)])
    assert deleted == 3
    store.close()


def test_r8_2_kleiner_bestand_bleibt_ungeschuetzt(tmp_path):
    """Unter MIN_BESTAND_FUER_ANTEIL ist der Anteil statistisch wertlos (kein Eingriff)."""
    store = _store_mit_origins(tmp_path, MIN_BESTAND_FUER_ANTEIL - 1)
    wurzel = tmp_path / "skills"
    (wurzel / "s000").mkdir(parents=True)
    (wurzel / "s000" / "SKILL.md").write_text("x", encoding="utf-8")
    deleted = store.purge_missing_origins({"skills/s000/SKILL.md"}, under=[str(wurzel)])
    assert deleted == MIN_BESTAND_FUER_ANTEIL - 2
    store.close()


# --------------------------------------------------------- Provider / Budget

def _zeile(content, **extra):
    row = {"id": 1, "source": "skill", "origin": "SKILL.md", "scope": "",
           "skill": "x", "created_at": "2026-11-22T00:00:00", "content": content}
    row.update(extra)
    return row


def test_r8_3_cap_rows_haelt_budget_bei_escaping():
    """R8-3 (P2): Steuerzeichen wurden zu ``\\u0001`` — 12.175 Zeichen bei Budget 6.000."""
    for inhalt in ("\x01" * 2000, '"' * 2000, "\\" * 2000, "🚀" * 1000):
        rows, used, _ = _cap_rows([_zeile(inhalt)] * 3, 6000)
        aus = json.dumps({"entries": rows, "chars": used}, ensure_ascii=False)
        assert len(aus) <= 6000, f"{inhalt[:1]!r}: {len(aus)} Zeichen"


def test_r8_3_cap_rows_haelt_budget_bei_kleinen_budgets():
    for budget in (200, 500, 1000, 6000):
        rows, used, _ = _cap_rows([_zeile("a" * 5000)] * 5, budget)
        aus = json.dumps({"entries": rows, "chars": used}, ensure_ascii=False)
        assert len(aus) <= budget, f"budget={budget}: {len(aus)} Zeichen"


def test_r8_3_context_haelt_tool_max_chars(tmp_path):
    """R8-3 (P2): context lieferte 10.044 Zeichen bei Budget 6.000."""
    prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "c.db"), "prefetchTokens": 1500,
                               "queryLog": False, "toolMaxChars": 6000})
    store = prov._store_instance()
    ids = [store.add('"' * 5000 + f" {i}", source="manual", origin="tool", scope="s")
           for i in range(6)]
    mitte = ids[3]
    for budget in (6000, 1000, 2000):
        prov._settings["toolMaxChars"] = budget
        raw = prov.handle_tool_call("fts5_memory_context",
                                    {"id": str(mitte), "span": 5, "snippet": 0})
        assert len(raw) <= budget, f"budget={budget}: {len(raw)} Zeichen"
        assert json.loads(raw)["parent"]["id"] == mitte


def test_r8_3_list_haelt_tool_max_chars(tmp_path):
    prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "l.db"), "queryLog": False,
                               "toolMaxChars": 6000})
    store = prov._store_instance()
    for i in range(40):
        store.add('"' * 2000, source="manual", origin="tool", scope="s")
    for budget in (6000, 1500):
        prov._settings["toolMaxChars"] = budget
        raw = prov.handle_tool_call("fts5_memory_list", {"limit": 40})
        assert len(raw) <= budget, f"budget={budget}: {len(raw)} Zeichen"


def test_r8_3_context_unter_mindestantwort_meldet_ehrlich(tmp_path):
    """toolMaxChars unter ~120: der Parent-Rahmen ist die Mindestantwort.

    Vorher wurde die Form mit leerem Inhalt ausgeliefert (119 Zeichen bei Budget 100).
    Jetzt eine kurze Meldung, die ins Budget passt und die Ursache nennt.
    """
    prov = Fts5MemoryProvider({"dbPath": str(tmp_path / "s.db"), "queryLog": False})
    store = prov._store_instance()
    eid = store.add("irgendein Inhalt", source="manual", origin="tool", scope="s")
    prov._settings["toolMaxChars"] = 100
    raw = prov.handle_tool_call("fts5_memory_context", {"id": str(eid), "span": 3})
    assert len(raw) <= 100, f"{len(raw)} Zeichen"
    daten = json.loads(raw)
    assert "toolMaxChars" in daten.get("error", ""), raw
    assert daten["minChars"] > 100


def test_r8_5_snippet_ist_obergrenze():
    """R8-5 (P3): limit=40 lieferte 41 Zeichen, limit=1 zwei."""
    text = "kopfzeile " * 15 + "Port 8081 ist belegt " + "fuelltext " * 15
    for limit in (1, 2, 3, 5, 12, 20, 40, 45, 80, 200):
        aus = _snippet(text, limit, ["port", "8081"])
        assert len(aus) <= limit, f"limit={limit}: {len(aus)} Zeichen ({aus!r})"


def test_r8_8_ausfall_banner_bleibt_klein(tmp_path):
    """R8-8 (P3): Banner trug den vollen DB-Pfad (501 Zeichen bei Grenze 160)."""
    tiefer = tmp_path.joinpath(*["sehr-langer-verzeichnisname"] * 8)
    tiefer.mkdir(parents=True)
    # dbPath ist ein VERZEICHNIS: sqlite kann die Datei nicht oeffnen -> echter Ausfall
    prov = Fts5MemoryProvider({"dbPath": str(tiefer), "prefetchTokens": 40,
                               "queryLog": False})
    banner = prov.system_prompt_block()
    assert "AUSGEFALLEN" in banner
    assert len(banner) <= 400, f"{len(banner)} Zeichen: {banner!r}"
    assert str(tiefer) not in banner, "voller Pfad im Banner"


# ---------------------------------------------------------------------- Hook

def test_r8_4_secret_gate_findet_sk_proj(tmp_path):
    """R8-4 (P2): ``sk-[A-Za-z0-9]{20,}`` brach am ersten Bindestrich ab."""
    repo = _repo_mit_hook(tmp_path)
    (repo / ".env").write_text("OPENAI_API_KEY=sk-proj-" + "A" * 40 + "\n",
                               encoding="utf-8")
    _git(repo, "add", ".env")
    proc = _commit(repo, "env")
    assert proc.returncode != 0, "Secret ging durch"
    assert "Secret-Verdacht" in proc.stdout + proc.stderr


def test_r8_4_secret_gate_findet_unquoted_passwort(tmp_path):
    repo = _repo_mit_hook(tmp_path)
    # zusammengesetzt, damit das erweiterte Muster nicht die TESTDATEI selbst meldet
    (repo / "conf.py").write_text("PASSWORD=" + "hunter2" * 3 + "\n", encoding="utf-8")
    _git(repo, "add", "conf.py")
    proc = _commit(repo, "pw")
    assert proc.returncode != 0


def _secret_patterns():
    """Die SECRET_PATTERNS des Hooks laden (er ist keine importierbare .py-Datei)."""
    quelle = HOOK.read_text(encoding="utf-8")
    block = quelle[quelle.index("SCHLUESSEL ="):quelle.index("CONFLICT =")]
    raum: dict = {}
    exec(block, raum)  # noqa: S102 - eigener Quelltext des Repos
    return raum["SECRET_PATTERNS"]


@pytest.mark.parametrize("zeile", [
    'password = os.environ["PW"]',
    "token = get_token()",
    "api_key: str | None = None",
    "send_token(token, user)",
    "self.password = password",
    'x = "sk-kurz"',
])
def test_r8_4_secret_gate_keine_false_positives(zeile):
    """Erweiterte Muster duerfen normales Umgehen mit Token/PASSWORT nicht melden."""
    muster = _secret_patterns()
    treffer = [label for pattern, label in muster if re.search(pattern, zeile)]
    assert not treffer, f"False Positive fuer {zeile!r}: {treffer}"


def test_r8_6_kaputtes_encoding_wird_blockiert(tmp_path):
    """R8-6 (P2): der decode_source-Fallback war fail-open (Commit ging mit exit 0 durch)."""
    repo = _repo_mit_hook(tmp_path)
    (repo / "cook.py").write_bytes(b'# -*- coding: utf-8 -*-\ns = "t\xe4st"\n')
    _git(repo, "add", "cook.py")
    proc = _commit(repo, "cookie")
    assert proc.returncode != 0, "nicht importierbare Datei wurde committet"
    assert "dekodierbar" in proc.stdout + proc.stderr


def test_r8_7_dateiname_mit_bindestrich_blockiert_nicht(tmp_path):
    """R8-7 (P2): ruff parste ``--stdin-filename -x.py`` als Option, Commit dauerhaft zu."""
    repo = _repo_mit_hook(tmp_path)
    (repo / "-x.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", "--", "-x.py")
    proc = _commit(repo, "namen")
    assert proc.returncode == 0, f"{proc.stdout}{proc.stderr}"


# ------------------------------------------------- R7-8: Origin-Kollision Homes

def test_r8_14_gleicher_relativpfad_aus_zwei_homes_kollidiert_nicht(tmp_path):
    """R7-8: ein Lauf im Profil ersetzte den Inhalt des Default-Homes.

    Gemessen vorher: ``replace_origins`` meldete removed=1 added=1 fuer denselben
    Pfad — der Inhalt A wurde durch B ersetzt. Mit Home-Praefix sind es zwei Origins.
    """
    store = Store(str(tmp_path / "k.db"))
    home_a = "skills/creative/ascii-art/SKILL.md"
    home_b = "benchmark/skills/creative/ascii-art/SKILL.md"

    store.replace_origins({home_a: [{"content": "Inhalt aus main", "source": "skill",
                                     "origin": home_a, "scope": "ascii-art",
                                     "skill": "ascii-art"}]})
    ergebnis = store.replace_origins({home_b: [{"content": "Inhalt aus benchmark",
                                                "source": "skill", "origin": home_b,
                                                "scope": "ascii-art",
                                                "skill": "ascii-art"}]})
    assert ergebnis["removed"] == 0, "Inhalt des Default-Homes wurde ueberschrieben"
    conn = store._connect()
    inhalt = dict(conn.execute("SELECT origin, content FROM entries").fetchall())
    assert inhalt[home_a] == "Inhalt aus main"
    assert inhalt[home_b] == "Inhalt aus benchmark"
    store.close()


def test_r8_14_skill_from_origin_erkennt_home_praefix():
    """Die Skill-Spalte darf fuer Profil-Eintraege nicht leer bleiben."""
    from fts5_memory.store import skill_from_origin
    for origin in ("skills/creative/ascii-art/SKILL.md",
                   "benchmark/skills/creative/ascii-art/SKILL.md",
                   "/home/jo/.hermes/profiles/benchmark/skills/creative/ascii-art/SKILL.md",
                   "skills/ascii-art/SKILL.md"):
        assert skill_from_origin(origin) == "ascii-art", origin


def test_r8_14_home_tag_nur_fuer_fremde_homes(tmp_path, monkeypatch):
    """Default-Home bleibt untagged — sonst braeuchten 2.013 Origins eine Migration."""
    from fts5_memory import importer as imp
    from fts5_memory.store import DEFAULT_DB

    def tag(home):
        return imp._home_tag(home)

    default = os.path.dirname(os.path.dirname(DEFAULT_DB))
    assert tag(default) == ""
    assert tag(os.path.join(default, "profiles", "benchmark")) == "benchmark"
    assert tag(str(tmp_path / "home")) == "home"


def test_r8_14_purge_eines_homes_laesst_das_andere_stehen(tmp_path):
    """Ein Profil-Lauf darf die Origins des Default-Homes nicht als verwaist werten."""
    store = Store(str(tmp_path / "p2.db"))
    for i in range(30):
        store.add(f"main {i}", source="skill",
                  origin=f"skills/s{i:03d}/SKILL.md", skill=f"s{i:03d}")
    for i in range(5):
        store.add(f"bench {i}", source="skill",
                  origin=f"benchmark/skills/b{i:03d}/SKILL.md", skill=f"b{i:03d}")
    wurzel = tmp_path / "profiles" / "benchmark" / "skills"
    keep = set()
    for i in range(5):
        pfad = wurzel / f"b{i:03d}"
        pfad.mkdir(parents=True)
        (pfad / "SKILL.md").write_text("x", encoding="utf-8")
        keep.add(f"benchmark/skills/b{i:03d}/SKILL.md")
    deleted = store.purge_missing_origins(keep, under=[str(wurzel)])
    conn = store._connect()
    main_origins = conn.execute(
        "SELECT COUNT(DISTINCT origin) FROM entries WHERE origin LIKE 'skills/%'").fetchone()[0]
    assert main_origins == 30, "Default-Home-Origins wurden von einem Profil-Lauf angefasst"
    assert deleted == 0
    store.close()
