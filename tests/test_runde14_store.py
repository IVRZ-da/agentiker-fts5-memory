"""Runde 14, R14-06: Ein Fakt, dessen Zeile geschlossen wurde, muss wieder aufleben.

Vorher verschluckte `INSERT OR IGNORE` den Insert gegen die UNIQUE(hash, origin)-Zeile:
`add()` gab None ("war schon da"), `add_many()` meldete 0, und der Fakt blieb aus
search/list_recent/neighbors dauerhaft draussen, obwohl er im Store lag.
"""
import os

from store import Store


def _schliesse(st, origin, inhalt):
    """Den bisherigen Inhalt schliessen, indem die Quelle neu geschrieben wird."""
    st.replace_origins({origin: [{"content": inhalt, "origin": origin}]})


def test_r14_06_add_reaktiviert_eine_geschlossene_zeile(tmp_path):
    """R15-03: gilt fuer Sammeltoepfe — dort ist jeder Fakt eine eigene gueltige Zeile."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    erste_id = st.add("ZZALPHA steckt im Chunk", origin="tool")
    assert erste_id is not None
    # Ein Sammeltopf wird von replace_origins nie angefasst; geschlossen wird die Zeile
    # hier direkt (so wie es prune/cleanup tun).
    st._connect().execute("UPDATE entries SET valid_until='2026-01-01T00:00:00' WHERE id=?",
                          (erste_id,))
    st._connect().commit()
    assert st.search("ZZALPHA") == [], "Vorbedingung: ZZALPHA ist geschlossen"

    wieder = st.add("ZZALPHA steckt im Chunk", origin="tool")
    assert wieder is not None, "add() meldet 'war schon da', obwohl die Zeile geschlossen war"
    assert wieder == erste_id, "die bestehende Zeile wird reaktiviert, keine neue angelegt"
    treffer = st.search("ZZALPHA")
    assert len(treffer) == 1 and "ZZALPHA" in treffer[0]["content"]
    st.close()


def test_r15_03_add_reaktiviert_kein_dokument_origin(tmp_path):
    """Ein Dokument-Origin hat Fassungen: Reaktivierung machte zwei davon gleichzeitig gueltig."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("ZZALPHA stand in der Datei", origin="datei/x.md")
    _schliesse(st, "datei/x.md", "ZZBETA steht jetzt drin")
    assert st.search("ZZALPHA") == []

    assert st.add("ZZALPHA stand in der Datei", origin="datei/x.md") is None, \
        "add() hat eine Zeile in einer geschlossenen Fassung reaktiviert"
    assert st.search("ZZALPHA") == [], "der alte Chunk lebt neben der aktuellen Fassung"
    offen = [r for r in st.list_recent(limit=50) if r["origin"] == "datei/x.md"]
    assert len(offen) == 1 and "ZZBETA" in offen[0]["content"], offen
    st.close()


def test_r14_06_add_bleibt_idempotent_bei_offener_zeile(tmp_path):
    """Eine offene Zeile ist kein Reaktivierungsfall: weiterhin None."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    assert st.add("ZZGAMMA", origin="datei/y.md") is not None
    assert st.add("ZZGAMMA", origin="datei/y.md") is None
    assert len(st.search("ZZGAMMA")) == 1
    st.close()


def test_r14_06_add_many_reaktiviert(tmp_path):
    """R16-01: reaktiviert, solange an der Position keine gueltige Fassung steht.

    Der alte Ablauf (_schliesse mit Ersatztext) hinterlaesst eine gueltige Fassung an
    derselben Position; dort ist Reaktivieren der R15-03-Fall (zwei Antworten) und
    wird seit 0.1.41 unterlassen — siehe test_runde16.py.
    """
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add_many([{"content": "ZZOLD", "origin": "datei/z.md"}])
    st._connect().execute("UPDATE entries SET valid_until='2020-01-01T00:00:00'")
    st._connect().commit()
    assert st.search("ZZOLD") == []

    st.add_many([{"content": "ZZOLD", "origin": "datei/z.md"}])
    assert len(st.search("ZZOLD")) == 1, "add_many hat die geschlossene Zeile nicht reaktiviert"
    st.close()


def test_r14_06_reaktivierung_zaehlt_nicht_als_neuer_eintrag(tmp_path):
    """Der Bestand waechst nicht: es ist dieselbe Zeile."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("ZZDELTA", origin="datei/w.md")
    _schliesse(st, "datei/w.md", "ZZEPS")
    vorher = st.stats()["entries"]
    st.add("ZZDELTA", origin="datei/w.md")
    assert st.stats()["entries"] == vorher, "Reaktivierung hat eine zweite Zeile angelegt"
    st.close()


# ------------------------------------------------- R14-05: Origin ist die Einheit
def test_r14_05_zeile_aus_fremder_quelle_wird_mitgeschlossen(tmp_path):
    """Ein Lauf schliesst jede Zeile des Origins, nicht nur die seiner eigenen Quelle."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("ZZFREMD stand in der alten Datei", origin="datei/m.md", source="project")
    st.add("ZZEIGEN steht noch drin", origin="datei/m.md", source="manual")
    st.replace_origins({"datei/m.md": [{"content": "ZZEIGEN steht noch drin",
                                        "origin": "datei/m.md"}]})
    assert st.search("ZZFREMD") == [], "Fremdquelle blieb als zweite gueltige Fassung stehen"
    assert len(st.search("ZZEIGEN")) == 1
    st.close()


def test_r14_05_geschlossene_fremdzeile_wird_reaktiviert(tmp_path):
    """Kommt der Inhalt zurueck, lebt die Zeile wieder — unabhaengig von ihrer Quelle."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("ZZWIEDER", origin="datei/n.md", source="project")
    _schliesse(st, "datei/n.md", "ZZANDERS")
    assert st.search("ZZWIEDER") == []
    st.replace_origins({"datei/n.md": [{"content": "ZZWIEDER", "origin": "datei/n.md"}]})
    assert len(st.search("ZZWIEDER")) == 1, "Fremdzeile blieb dauerhaft unauffindbar"
    st.close()


def test_r14_05_geschuetzter_origin_bleibt_unberuehrt(tmp_path):
    """tool/memory-tool sind keine Dokumente: kein Lauf fasst sie an."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    st.add("ZZTOOL bleibt", origin="tool", source="manual")
    st.replace_origins({}, seen={"tool"})
    assert len(st.search("ZZTOOL")) == 1, "geschuetzter Origin wurde angefasst"
    st.close()


# ------------------------------------------- R14-07: Quellenfilter in purge
def test_r14_07_origin_aus_fremder_quelle_wird_gepurgt(tmp_path):
    """Eine Zeile mit source='project' war fuer purge unsichtbar und damit unsterblich."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    skills = tmp_path / "skills"
    for name in ("da", "db"):
        (skills / name).mkdir(parents=True)
        (skills / name / "SKILL.md").write_text("x", encoding="utf-8")
    st.add("ZZPROJECT lag in einer geloeschten Datei", origin="skills/weg/SKILL.md",
           source="project")
    st.add("ZZDA lebt", origin="skills/da/SKILL.md", source="skill")
    st.add("ZZDB lebt", origin="skills/db/SKILL.md", source="skill")

    geloescht = st.purge_missing_origins(
        keep={"skills/da/SKILL.md", "skills/db/SKILL.md"}, under=str(skills))
    assert geloescht >= 1, "der Origin wurde nicht gepurgt"
    assert st.search("ZZPROJECT") == [], "unsterbliche Zeile aus fremder Quelle"
    assert len(st.search("ZZDA")) == 1, "ein lebender Origin wurde mitgeloescht"
    st.close()


def test_r14_07_origin_ohne_dateibezug_bleibt_stehen(tmp_path):
    """tool/memory-tool/session sind keine Dateien und werden nie gepurgt."""
    db = os.path.join(str(tmp_path), "m.db")
    st = Store(db)
    skills = tmp_path / "skills"
    (skills / "da").mkdir(parents=True)
    (skills / "da" / "SKILL.md").write_text("x", encoding="utf-8")
    st.add("ZZSESSION bleibt", origin="session:abc123", source="manual")
    st.add("ZZDA lebt", origin="skills/da/SKILL.md", source="skill")
    st.purge_missing_origins(keep={"skills/da/SKILL.md"}, under=str(skills))
    assert len(st.search("ZZSESSION")) == 1, "ein Nicht-Datei-Origin wurde gepurgt"
    st.close()
