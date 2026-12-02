"""Runde 14, P3-Paket: sieben Einzelbefunde an der Tool-Oberflaeche.

Jeder Test entspricht einem Befund aus BUGHUNT-2026-12-02-runde14.md.
"""
import json
import sys

from fts5_memory import DEFAULTS, Fts5MemoryProvider
from fts5_memory.store import Store


def _prov(db, **cfg):
    return Fts5MemoryProvider({**DEFAULTS, "dbPath": db, "queryLog": False, **cfg})


# ------------------------------- max_chars: ausdrueckliche Angabe wird respektiert
def test_p3_max_chars_kleiner_200_wird_nicht_aufgeblaeht(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.add("MESSWERT Alpha Beta Gamma " * 20, origin="datei/a.md")
    st.close()
    p = _prov(db)
    try:
        klein_roh = p.handle_tool_call(
            "fts5_memory_search", {"query": "MESSWERT", "max_chars": 50})
        gross_roh = p.handle_tool_call(
            "fts5_memory_search", {"query": "MESSWERT", "max_chars": 3000})
    finally:
        p.shutdown()
    assert len(klein_roh) < len(gross_roh), \
        f"max_chars=50 lieferte {len(klein_roh)} Zeichen, max_chars=3000 {len(gross_roh)}"


# ------------------------------- snippetChars=0 bedeutet "voller Chunk", nicht 400
def test_p3_snippet_chars_null_bleibt_null(tmp_path):
    db = str(tmp_path / "m.db")
    lang = "VOLLTEXT " + "x" * 900
    st = Store(db)
    st.add(lang, origin="datei/lang.md")
    st.close()
    p = _prov(db, snippetChars=0)
    try:
        aus = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "VOLLTEXT"}))
    finally:
        p.shutdown()
    assert len(aus["results"][0]["content"]) == len(lang), "snippetChars=0 wurde auf 400 gekappt"


# ------------------------------- chars heisst in search und list dasselbe
def test_p3_chars_ist_in_search_und_list_die_inhaltslaenge(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.add("KURZER FAKT", origin="datei/k.md")
    st.close()
    p = _prov(db)
    try:
        suche = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "KURZER"}))
        liste = json.loads(p.handle_tool_call("fts5_memory_list", {"limit": 5}))
    finally:
        p.shutdown()
    assert suche["chars"] == len("KURZER FAKT") == liste["chars"], \
        "search und list messen 'chars' unterschiedlich"


# ------------------------------- stats: by_source gedeckelt, Gesamtzahl daneben
def test_p3_stats_by_source_hat_ein_limit(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    for i in range(30):
        st.add(f"FAKT Nummer {i}", origin=f"datei/{i}.md", source=f"quelle{i:02d}")
    st.close()
    p = _prov(db)
    try:
        stats = json.loads(p.handle_tool_call("fts5_memory_stats", {}))
    finally:
        p.shutdown()
    assert len(stats["by_source"]) == 25, "by_source ist ungedeckelt"
    assert stats["sources"] == 30, "die Gesamtzahl der Quellen fehlt"


# ------------------------------- neighbors einer geschlossenen Fassung
def test_p3_neighbors_funktionieren_fuer_eine_alte_fassung(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.replace_origins({"skills/x/SKILL.md": [
        {"content": f"ALT-CHUNK-{i}", "origin": "skills/x/SKILL.md"} for i in range(3)]})
    alt = [r[0] for r in st._connect().execute(
        "SELECT id FROM entries WHERE origin='skills/x/SKILL.md' ORDER BY position, id")]
    st.replace_origins({"skills/x/SKILL.md": [
        {"content": f"NEU-CHUNK-{i}", "origin": "skills/x/SKILL.md"} for i in range(3)]})
    nachbarn = st.neighbors(alt[1], 1)
    st.close()
    assert {n["id"] for n in nachbarn} == {alt[0], alt[2]}, \
        "eine geschlossene Fassung liefert keine Nachbarn"


# ------------------------------- forget laesst keinen toten Zeiger zurueck
def test_p3_forget_raeumt_superseded_by(tmp_path):
    db = str(tmp_path / "m.db")
    st = Store(db)
    st.replace_origins({"datei/d.md": [{"content": "FASSUNG EINS", "origin": "datei/d.md"}]})
    alt = st._connect().execute(
        "SELECT id FROM entries WHERE origin='datei/d.md'").fetchone()[0]
    st.replace_origins({"datei/d.md": [{"content": "FASSUNG ZWEI", "origin": "datei/d.md"}]})
    neu = st._connect().execute(
        "SELECT id FROM entries WHERE origin='datei/d.md' AND valid_until=''").fetchone()[0]
    zeiger = st._connect().execute(
        "SELECT superseded_by FROM entries WHERE id=?", (alt,)).fetchone()[0]
    assert zeiger == neu, "Vorbedingung: alter Zeiger zeigt auf die neue Fassung"

    assert st.forget(neu) is True
    rest = st._connect().execute(
        "SELECT superseded_by FROM entries WHERE id=?", (alt,)).fetchone()[0]
    st.close()
    assert rest == 0, "toter superseded_by-Zeiger auf eine geloeschte id"


# ------------------------------- Importer: Rechteproblem ist kein "laeuft bereits"
def test_p3_importer_lock_fehler_ist_kein_skip(tmp_path, monkeypatch):
    from fts5_memory import importer as imp
    # Ein Verzeichnis als Lock-Pfad: open() scheitert mit IsADirectoryError (OSError),
    # flock() wird nie erreicht. Vorher galt das als "anderer Import laeuft".
    # R16-04: der Lock haengt seit 0.1.41 an der Ziel-DB, also wird die Pfad-Funktion
    # gepatcht (vorher die Konstante REINDEX_LOCK).
    monkeypatch.setattr(imp, "_lock_pfad", lambda db: str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["importer.py", "--db", str(tmp_path / "m.db")])
    assert imp.main() == 1, "Rechteproblem wurde als laufender Import gemeldet"


# ------------------------------- unbekanntes Tool verdeckt keinen Store-Fehler
def test_p3_unbekanntes_tool_meldet_nicht_den_store(tmp_path):
    kaputt = tmp_path / "keindb"          # ein Verzeichnis: der Store kann nicht oeffnen
    kaputt.mkdir()
    p = _prov(str(kaputt))
    try:
        aus = json.loads(p.handle_tool_call("gibtsnicht", {}))
    finally:
        p.shutdown()
    assert "unbekanntes Tool" in aus["error"], \
        f"Store-Fehler statt Tool-Name: {aus['error'][:80]}"
