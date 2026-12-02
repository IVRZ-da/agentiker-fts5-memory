"""Regressionen aus Bug-Hunt Runde 12 (0.1.32): die drei verbliebenen P3.

1. purge_missing_origins raeumte Origins nie, deren Zeilen alle geschlossen waren.
2. prune_superseded verglich Lokalzeit-Strings ohne DST-Puffer.
3. log_query konnte den Turn-Pfad mit einer Ausnahme beenden.
"""
from __future__ import annotations

import os
import time

from store import Store


def test_purge_raeumt_origin_mit_nur_geschlossenen_zeilen(tmp_path):
    """Ein Origin, dessen Datei geschrumpft ist, muss aufgeraeumt werden.

    Er hat keine gueltige Zeile mehr; die Kandidatenliste kam aber aus `SELECT ...
    AND valid_until=''`, also war der Origin unsichtbar und blieb fuer immer stehen.
    """
    skills = tmp_path / "skills"
    skills.mkdir()
    (skills / "neu.md").write_text("# neu\nInhalt", encoding="utf-8")

    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.replace_origins({"skills/alt.md": [{"content": "alter Inhalt im alten Skill",
                                           "position": 0}]})

    conn = st._connect()
    conn.execute("UPDATE entries SET valid_until='2026-01-01T00:00:00' "
                 "WHERE origin='skills/alt.md'")
    conn.commit()
    offen = conn.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/alt.md' "
                         "AND valid_until=''").fetchone()[0]
    assert offen == 0, "Vorbedingung: keine gueltige Zeile mehr"

    geloescht = st.purge_missing_origins(
        keep={"skills/neu.md"}, under=[str(skills)], unterbrochen=())
    rest = conn.execute("SELECT COUNT(*) FROM entries WHERE origin='skills/alt.md'"
                        ).fetchone()[0]
    st.close()

    assert geloescht >= 1, "der geschlossene Origin muss geloescht werden"
    assert rest == 0


def test_purge_verschont_noch_vorhandene_origins(tmp_path):
    """Die Erweiterung darf keine Quelle loeschen, die es noch gibt."""
    skills = tmp_path / "skills"
    skills.mkdir()
    for name in ("a.md", "b.md"):
        (skills / name).write_text("# " + name + "\nInhalt", encoding="utf-8")

    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.replace_origins({
        "skills/a.md": [{"content": "Inhalt von A", "position": 0}],
        "skills/b.md": [{"content": "Inhalt von B", "position": 0}],
    })
    geloescht = st.purge_missing_origins(
        keep={"skills/a.md", "skills/b.md"}, under=[str(skills)], unterbrochen=())
    rest = st._connect().execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    st.close()
    assert geloescht == 0
    assert rest == 2


def test_prune_superseded_laesst_grenznahe_fassungen_stehen(tmp_path):
    """Eine Fassung, die noch keine max_days alt ist, darf der DST-Puffer nicht kosten.

    Der Puffer muss die Grenze FRUEHER legen; eine spaetere Grenze wuerde bei einer
    Zeitumstellung Fassungen loeschen, die noch innerhalb der Frist liegen.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.replace_origins({"skills/a.md": [{"content": "alte Fassung", "position": 0}]})
    st.replace_origins({"skills/a.md": [{"content": "neue Fassung", "position": 0}]})

    # Die geschlossene Zeile auf "vor 24,5 Stunden" setzen.
    vor_24_5h = time.strftime("%Y-%m-%dT%H:%M:%S",
                              time.localtime(time.time() - int(24.5 * 3600)))
    conn = st._connect()
    conn.execute("UPDATE entries SET valid_until=? WHERE valid_until!=''", (vor_24_5h,))
    conn.commit()

    # max_days=1: die Fassung ist juenger als 24 h + Puffer -> bleibt.
    assert st.prune_superseded(max_days=1) == 0

    # Klar aelter als die Frist: wird geloescht.
    alt = time.strftime("%Y-%m-%dT%H:%M:%S",
                        time.localtime(time.time() - int(30 * 3600)))
    conn.execute("UPDATE entries SET valid_until=? WHERE valid_until!=''", (alt,))
    conn.commit()
    assert st.prune_superseded(max_days=1) == 1
    st.close()


def test_log_query_wirft_nicht_wenn_tabelle_fehlt(tmp_path):
    """Ein fehlendes query_log darf den Suchpfad nicht mit einer Ausnahme beenden."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("Fakt fuer den Suchpfad")
    conn = st._connect()
    conn.execute("DROP TABLE query_log")
    conn.commit()

    # Darf nicht werfen — weder sqlite3.Error noch sonst etwas aus dem Log-Pfad.
    st.log_query("eine Frage", hits=1, best_score=0.5)

    assert st.search("Fakt fuer den Suchpfad"), "die Suche laeuft weiter"
    st.close()


def test_log_query_schreibt_normal(tmp_path):
    """Gegenprobe: im gesunden Zustand landet der Eintrag."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.log_query("gesunde Frage", hits=2, best_score=1.25, channel="tool")
    zeilen = st.query_log(limit=5)
    st.close()
    assert len(zeilen) == 1
    assert zeilen[0]["query"] == "gesunde Frage"
