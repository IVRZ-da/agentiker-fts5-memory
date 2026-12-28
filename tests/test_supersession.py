"""Tests fuer die Supersession (0.1.21).

Eine geaenderte Datei loescht ihre alte Fassung nicht mehr, sondern schliesst sie
(``valid_until``). Der Suchpfad sieht nur gueltige Zeilen, der Audit sieht beide.

Hintergrund und Messung: KONFLIKTE-2026-11-30.md — es gibt keine Fakten-Widersprueche
im Korpus (firecrawl 3002 API / 8081 MCP / 9222 CDP sind gleichzeitig wahr), aber
Datei-Versionen sind ein echter Supersessions-Fall.
"""
import os
import sqlite3

import pytest

from store import Store

ORIGIN = "skills/demo/SKILL.md"


@pytest.fixture()
def store(tmp_path):
    st = Store(os.path.join(str(tmp_path), "s.db"))
    yield st
    st.close()


def _replace(st, texte):
    return st.replace_origins({ORIGIN: [
        {"content": t, "source": "skill", "position": i} for i, t in enumerate(texte)]})


def _zeilen(st):
    return st._connect().execute(
        "SELECT id, content, valid_until, superseded_by FROM entries WHERE origin=? "
        "ORDER BY id", (ORIGIN,)).fetchall()


# --------------------------------------------------------------- Migration
def test_migration_ergaenzt_spalten_in_alter_db(tmp_path):
    """Eine DB im Stand vor 0.1.21 wird ohne Datenverlust migriert."""
    pfad = os.path.join(str(tmp_path), "alt.db")
    conn = sqlite3.connect(pfad)
    conn.executescript("""
    CREATE TABLE entries (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      created_at TEXT NOT NULL,
      source TEXT NOT NULL DEFAULT 'manual',
      origin TEXT NOT NULL DEFAULT '',
      scope TEXT NOT NULL DEFAULT '',
      skill TEXT NOT NULL DEFAULT '',
      position INTEGER NOT NULL DEFAULT 0,
      content TEXT NOT NULL,
      hash TEXT NOT NULL,
      UNIQUE(hash, origin)
    );
    INSERT INTO entries(created_at, source, origin, scope, skill, position, content, hash)
      VALUES('2026-01-01T00:00:00','skill','skills/a/SKILL.md','','a',0,
             'Firecrawl laeuft auf Port 3002','h-alt');
    """)
    conn.commit()
    conn.close()

    st = Store(pfad)
    spalten = {r[1] for r in st._connect().execute("PRAGMA table_info(entries)")}
    assert {"valid_until", "superseded_by"} <= spalten
    zeile = st._connect().execute(
        "SELECT content, valid_until, superseded_by FROM entries").fetchone()
    assert zeile[0] == "Firecrawl laeuft auf Port 3002"   # Inhalt unangetastet
    assert zeile[1] == "" and zeile[2] == 0               # bestehende Zeile gilt weiter
    assert st.search("Firecrawl Port 3002")               # und ist auffindbar


# --------------------------------------------------------------- Schreibpfad
def test_geaenderte_datei_schliesst_alte_fassung(store):
    _replace(store, ["Firecrawl laeuft auf Port 3002"])
    neu = _replace(store, ["Firecrawl laeuft auf Port 3999"])
    assert neu["superseded"] == 1
    zeilen = _zeilen(store)
    assert len(zeilen) == 2                      # nichts geloescht
    alt, neu_zeile = zeilen
    assert alt[2] != ""                          # geschlossen
    assert neu_zeile[2] == ""                    # gueltig
    assert alt[3] == neu_zeile[0]                # superseded_by zeigt auf die neue Fassung


def test_unveraenderter_lauf_schreibt_nichts(store):
    _replace(store, ["Port 3002", "Port 8081"])
    ergebnis = _replace(store, ["Port 3002", "Port 8081"])
    assert ergebnis == {"added": 0, "removed": 0, "superseded": 0, "reactivated": 0}
    assert len(_zeilen(store)) == 2


def test_wiederkehrender_inhalt_wird_reaktiviert(store):
    _replace(store, ["Port 3002"])
    _replace(store, ["Port 3999"])               # 3002 geschlossen
    assert all(z[2] == "" for z in _zeilen(store) if z[1] == "Port 3999")
    zurueck = _replace(store, ["Port 3002"])     # Datei zurueckgerollt
    assert zurueck["reactivated"] == 1
    assert len(_zeilen(store)) == 2              # keine dritte Zeile, UNIQUE greift nicht
    gueltig = [z for z in _zeilen(store) if z[2] == ""]
    assert [z[1] for z in gueltig] == ["Port 3002"]


def test_geschlossene_zeile_zaehlt_nicht_zweimal(store):
    _replace(store, ["A"])
    _replace(store, ["B"])                       # A geschlossen
    zweite = _replace(store, ["C"])              # A ist schon zu, B wird geschlossen
    assert zweite["superseded"] == 1
    assert len([z for z in _zeilen(store) if z[2] != ""]) == 2


def test_leere_datei_schliesst_die_fassung(store):
    """Eine geleerte Datei ist auch ein Versionsfall: die Fassung gilt nicht mehr."""
    _replace(store, ["Port 3002"])
    ergebnis = _replace(store, [])
    assert ergebnis["superseded"] == 1
    assert ergebnis["removed"] == 0
    assert store.search("Port 3002") == []          # nicht mehr durchsuchbar
    assert store.search("Port 3002", include_superseded=True)   # aber im Audit sichtbar


# --------------------------------------------------------------- Lesepfad
def test_suche_liefert_nur_gueltige_fassung(store):
    _replace(store, ["Firecrawl laeuft auf Port 3002"])
    _replace(store, ["Firecrawl laeuft auf Port 3999"])
    treffer = store.search("Firecrawl Port", limit=5)
    assert [h["content"] for h in treffer] == ["Firecrawl laeuft auf Port 3999"]
    assert all(h["valid_until"] == "" for h in treffer)


def test_include_superseded_zeigt_die_historie(store):
    _replace(store, ["Firecrawl laeuft auf Port 3002"])
    _replace(store, ["Firecrawl laeuft auf Port 3999"])
    alle = store.search("Firecrawl Port", limit=5, include_superseded=True)
    inhalte = {h["content"] for h in alle}
    assert inhalte == {"Firecrawl laeuft auf Port 3002", "Firecrawl laeuft auf Port 3999"}
    assert any(h["valid_until"] for h in alle)   # die alte Fassung traegt ihr Enddatum


def test_list_recent_zeigt_nur_gueltige(store):
    _replace(store, ["Firecrawl laeuft auf Port 3002"])
    _replace(store, ["Firecrawl laeuft auf Port 3999"])
    assert [e["content"] for e in store.list_recent()] == ["Firecrawl laeuft auf Port 3999"]


def test_stats_trennt_gueltig_und_ueberholt(store):
    _replace(store, ["Port 3002"])
    _replace(store, ["Port 3999"])
    s = store.stats()
    assert s["entries"] == 2
    assert s["valid"] == 1
    assert s["superseded"] == 1


# --------------------------------------------------------------- Deckel
def test_prune_superseded_entfernt_nur_alte_ueberholte(store):
    _replace(store, ["Port 3002"])
    _replace(store, ["Port 3999"])
    # Frisch geschlossen: 90 Tage Deckel laesst sie stehen.
    assert store.prune_superseded(max_days=90) == 0
    store._connect().execute(
        "UPDATE entries SET valid_until='2000-01-01T00:00:00' WHERE valid_until<>''")
    store._connect().commit()
    assert store.prune_superseded(max_days=90) == 1
    assert [z[1] for z in _zeilen(store)] == ["Port 3999"]


def test_prune_superseded_null_schaltet_ab(store):
    _replace(store, ["Port 3002"])
    _replace(store, ["Port 3999"])
    assert store.prune_superseded(max_days=0) == 0
    assert len(_zeilen(store)) == 2
