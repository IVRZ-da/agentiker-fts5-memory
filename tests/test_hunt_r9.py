"""Regressionstests fuer Bug-Hunt-Runde 9 (R9-1 .. R9-4).

Schwerpunkt: 0.1.18 hat die Home-Tags eingefuehrt (R7-8) und dabei zwei Zusicherungen
wieder geoeffnet, die R6-2/R7-4 schon geschlossen hatten. Beide Befunde sitzen an der
Grenze zwischen ``_origin_ohne_home`` (Wurzelpruefung) und ``_norm_pfad`` (Keep-Abgleich).

Gemessen auf 0.1.18 (vor dem Fix):
  R9-1  Default-Lauf, DB mit ``benchmark/skills/x/SKILL.md`` -> deleted=1, Profil-Eintrag weg.
  R9-2  Profil-Lauf, 90 eigene Skills in keep -> "nur 0 von 92 ... (0.0 %)", deleted=0.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest
from fts5_memory import store as _store_mod

Store = _store_mod.Store
# Die beiden Pfad-Helfer entstehen erst mit dem R9-Fix. Auf dem alten Stand laufen nur
# die Verhaltens-Tests — genau die muessen dort durchfallen.
_origin_heimat = getattr(_store_mod, "_origin_heimat", None)
_origin_pfad = getattr(_store_mod, "_origin_pfad", None)
ohne_fix = pytest.mark.skipif(_origin_heimat is None, reason="Pfad-Helfer erst ab 0.1.19")

PLUGIN = pathlib.Path(__file__).resolve().parent.parent


def _import(home: pathlib.Path, db: pathlib.Path):
    """Import als Subprozess: nur so bekommt der Importer ein echtes HERMES_HOME."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES")}
    env["HERMES_HOME"] = str(home)
    return subprocess.run([sys.executable, str(PLUGIN / "importer.py"), "--db", str(db)],
                          env=env, capture_output=True, text=True)


def _origins(db: pathlib.Path) -> set[str]:
    with sqlite3.connect(str(db)) as conn:
        return {r[0] for r in conn.execute("SELECT DISTINCT origin FROM entries")}


def _home(basis: pathlib.Path, skills: list[str], memories: bool = True) -> pathlib.Path:
    for s in skills:
        (basis / "skills" / s).mkdir(parents=True, exist_ok=True)
        (basis / "skills" / s / "SKILL.md").write_text(f"# {s}\n\nInhalt {s}\n",
                                                       encoding="utf-8")
    if memories:
        (basis / "memories").mkdir(parents=True, exist_ok=True)
        (basis / "memories" / "MEMORY.md").write_text("Fakt\n", encoding="utf-8")
    return basis


# ------------------------------------------------------------------ Pfad-Heimat

@ohne_fix
@pytest.mark.parametrize("origin, erwartet", [
    ("skills/a/SKILL.md", ""),                     # Default-Home
    ("skills/a/references/x.md", ""),
    ("benchmark/skills/a/SKILL.md", "benchmark"),  # fremdes Home
    ("benchmark/skills/a/references/x.md", "benchmark"),
    ("/home/x/.hermes/skills/a/SKILL.md", None),   # absolut: nicht tagbar
    ("~/skills/a/SKILL.md", None),
    ("memories/MEMORY.md", None),                  # kein Skill-Origin
    ("", None),
])
def test_r9_origin_heimat(origin, erwartet):
    assert _origin_heimat(origin) == erwartet


@ohne_fix
def test_r9_origin_pfad_trennt_homes(tmp_path):
    basis = tmp_path / "benchmark"
    eigen = _origin_pfad("benchmark/skills/a/SKILL.md", "benchmark", str(basis))
    assert eigen == os.path.join(str(basis), "skills", "a", "SKILL.md")
    # Default-Origin in einem Profil-Lauf: fremdes Home -> nicht bewertbar.
    assert _origin_pfad("skills/a/SKILL.md", "benchmark", str(basis)) is None
    # Getaggter Origin in einem Default-Lauf: fremdes Home -> nicht bewertbar.
    assert _origin_pfad("benchmark/skills/a/SKILL.md", "", str(basis)) is None


# ------------------------------------------------------------------ R9-1

def test_r9_1_default_lauf_laesst_profil_origins_stehen(tmp_path):
    """Ein Lauf im Default-Home darf fremde Profil-Eintraege nicht als verwaist werten.

    Auf 0.1.18: purge loeste ``benchmark/`` ab, fand den Skill im Default-Home nicht in
    keep und loeschte ihn (deleted=1).
    """
    default = _home(tmp_path / "home", ["a", "b"])
    profil = _home(default / "profiles" / "benchmark", ["px"], memories=False)
    db = tmp_path / "gemeinsam.db"

    assert _import(default, db).returncode == 0
    assert _import(profil, db).returncode == 0

    namen = _origins(db)
    assert "benchmark/skills/px/SKILL.md" in namen, "Profil-Origin vom Default-Lauf geloescht"
    # Der Tag ist der Verzeichnisname des Homes (hier "home"), weil nur das echte
    # ~/.hermes ungetaggt bleibt.
    assert f"{default.name}/skills/a/SKILL.md" in namen, \
        "Default-Origin vom Profil-Lauf geloescht"

    # Und andersherum: der Default-Lauf nach dem Profil-Lauf darf nichts fremdes anfassen.
    assert _import(default, db).returncode == 0
    namen = _origins(db)
    assert "benchmark/skills/px/SKILL.md" in namen
    assert f"{default.name}/skills/a/SKILL.md" in namen


def test_r9_1_purge_unit_fremdes_home_bleibt(tmp_path):
    store = Store(str(tmp_path / "m.db"))
    store.add("default-a", source="skill", origin="skills/a/SKILL.md")
    store.add("profil-x", source="skill", origin="benchmark/skills/onlyprofile/SKILL.md")
    home = tmp_path / "home"
    keep = {os.path.join(str(home), "memories", "MEMORY.md"),
            os.path.join(str(home), "skills", "a", "SKILL.md")}
    deleted = store.purge_missing_origins(
        keep, under=[os.path.join(str(home), "memories"),
                     os.path.join(str(home), "skills")])
    assert deleted == 0
    assert {r[0] for r in store._connect().execute("SELECT origin FROM entries")} == {
        "skills/a/SKILL.md", "benchmark/skills/onlyprofile/SKILL.md"}
    store.close()


# ------------------------------------------------------------------ R9-2

def test_r9_2_profil_lauf_raeumt_geloeschten_skill_auf(tmp_path):
    """Im Profil muss Aufraeumen wirken, nicht still gesperrt sein.

    Auf 0.1.18 sah die Anteilspruefung 0 % (Tag-Strip fehlte im Keep-Abgleich) und
    uebersprang jede Profil-Wurzel: der geloeschte Skill blieb im Index.
    """
    home = tmp_path / "benchmark"
    _home(home, [f"s{i:02d}" for i in range(30)])
    db = tmp_path / "m.db"
    assert _import(home, db).returncode == 0
    assert "benchmark/skills/s00/SKILL.md" in _origins(db)

    shutil.rmtree(home / "skills" / "s00")
    lauf = _import(home, db)
    assert lauf.returncode == 0
    assert "benchmark/skills/s00/SKILL.md" not in _origins(db), \
        "geloeschter Skill blieb im Index (Anteilspruefung blockte still)"
    # Genau einer weg, die anderen 29 stehen.
    assert "benchmark/skills/s01/SKILL.md" in _origins(db)


def test_r9_2_anteilspruefung_zaehlt_fremde_origins_nicht_mit(tmp_path, caplog):
    """Fremde Origins duerfen den Anteil nicht verwaessern.

    Auf 0.1.18 zaehlten die 40 Default-Origins mit, der Anteil fiel auf 38 % und die
    Wurzel wurde als verdaechtig gesperrt (Meldung "nur 25 von 65").
    """
    store = Store(str(tmp_path / "m.db"))
    for i in range(25):
        store.add(f"profil-{i}", source="skill",
                  origin=f"benchmark/skills/p{i:02d}/SKILL.md")
    for i in range(40):
        store.add(f"default-{i}", source="skill", origin=f"skills/d{i:02d}/SKILL.md")
    home = tmp_path / "benchmark"
    keep = {os.path.join(str(home), "memories", "MEMORY.md")}
    keep |= {os.path.join(str(home), "skills", f"p{i:02d}", "SKILL.md") for i in range(25)}
    with caplog.at_level(logging.WARNING, logger="fts5_memory.store"):
        deleted = store.purge_missing_origins(
            keep, under=[os.path.join(str(home), "memories"),
                         os.path.join(str(home), "skills")],
            home_tag="benchmark")
    assert deleted == 0
    assert not [r for r in caplog.records if "stehen noch" in r.getMessage()], \
        "Anteilspruefung hat fremde Origins mitgezaehlt"
    store.close()


# ------------------------------------------------------------------ R9-3 / R9-4

def _provider(tmp_path, **settings):
    from fts5_memory import Fts5MemoryProvider

    p = Fts5MemoryProvider({"dbPath": str(tmp_path / "m.db"), "queryLog": False,
                            **settings})
    p.initialize("r9")
    return p


def test_r9_3_tool_budget_haelt_bei_langem_skill_namen(tmp_path):
    """Der JSON-Rahmen wurde mit 120 Zeichen geschaetzt und war bei langem Skill-Namen
    zu klein: 523 Zeichen bei Budget 300, 642 bei Budget 600."""
    p = _provider(tmp_path, snippetChars=400, maxHits=4)
    store = p._store_instance()
    store.add("alpha " * 120, source="skill", origin="skills/lang/SKILL.md",
              skill="S" * 300)
    for budget in (600, 1000):
        out = p.handle_tool_call("fts5_memory_search",
                                 {"query": "alpha", "max_chars": budget})
        assert len(out) <= budget, f"{len(out)} Zeichen bei Budget {budget}"
        assert json.loads(out)["results"], "Treffer wurde verworfen statt gekuerzt"
    p.shutdown()


def test_r9_3_budget_unter_rahmen_meldet_ehrlich(tmp_path):
    """Passt nicht einmal der Rahmen ins Budget, kommt eine Meldung — keine Sprengung."""
    p = _provider(tmp_path, toolMaxChars=200)
    store = p._store_instance()
    store.add("alpha " * 120, source="skill", origin="skills/lang/SKILL.md",
              skill="S" * 300)
    out = p.handle_tool_call("fts5_memory_search", {"query": "alpha"})
    assert len(out) <= 200
    payload = json.loads(out)
    assert not payload.get("results")
    assert "error" in payload or "hint" in payload
    p.shutdown()


def test_r9_4_schema_doku_nennt_echten_limit_default(tmp_path):
    """Das Schema sagte "default 6", der Code liefert maxHits (4)."""
    p = _provider(tmp_path, maxHits=4)
    store = p._store_instance()
    for i in range(6):
        store.add(f"gamma{i} " * 4, source="manual", origin="tool")
    props = [t for t in p.get_tool_schemas() if t["name"] == "fts5_memory_search"][0]
    doku = props["parameters"]["properties"]["limit"]["description"]
    zahl = int(re.search(r"default (\d+)", doku).group(1))
    treffer = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "gamma"}))
    assert zahl == len(treffer["results"]), \
        f"Doku verspricht {zahl} Treffer, geliefert werden {len(treffer['results'])}"
    p.shutdown()


def test_r9_gegenprobe_eigene_leiche_wird_gepurged(tmp_path):
    """Der Fix darf Aufraeumen nicht generell stilllegen."""
    store = Store(str(tmp_path / "m.db"))
    store.add("default-a", source="skill", origin="skills/a/SKILL.md")
    store.add("leiche", source="skill", origin="skills/weg/SKILL.md")
    home = tmp_path / "home"
    keep = {os.path.join(str(home), "memories", "MEMORY.md"),
            os.path.join(str(home), "skills", "a", "SKILL.md")}
    deleted = store.purge_missing_origins(
        keep, under=[os.path.join(str(home), "memories"),
                     os.path.join(str(home), "skills")])
    assert deleted == 1
    assert "skills/weg/SKILL.md" not in {
        r[0] for r in store._connect().execute("SELECT origin FROM entries")}
    store.close()
