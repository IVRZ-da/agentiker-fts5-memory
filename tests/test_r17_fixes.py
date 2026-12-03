"""Regressionstests Bug-Hunt Runde 17 — Wellen 1 (0.1.44).

R17-07: ein Lock-Timeout + ein Lesezugriff machte die Verbindung dauerhaft
schreibunfaehig (in_transaction blieb offen -> SQLITE_BUSY_SNAPSHOT bei jedem Write).
R17-15: add_many zaehlte fremde Commits aus dem Fenster zwischen den beiden COUNT(*) mit.
"""
import json
import os
import sqlite3
import sys

import pytest

import store as S
from store import WRITE_RETRIES, Store


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "r17.db")


@pytest.fixture()
def geschwind(monkeypatch):
    """Retry-Pausen ueberspringen — die Tests sollen nicht sekundenlang schlafen."""
    monkeypatch.setattr(S.time, "sleep", lambda *_a, **_k: None)


# ----------------------------------------------------------------- Klassifikation
def test_transiente_sperre_nur_locked_und_busy():
    assert S._ist_transiente_sperre(sqlite3.OperationalError("database is locked"))
    assert S._ist_transiente_sperre(sqlite3.OperationalError("database table is locked"))
    assert S._ist_transiente_sperre(sqlite3.OperationalError("database is busy"))
    # Diese wiederholt man nicht: sie loesen sich nicht von selbst.
    assert not S._ist_transiente_sperre(sqlite3.OperationalError("attempt to write a readonly database"))
    assert not S._ist_transiente_sperre(sqlite3.OperationalError("database or disk is full"))
    assert not S._ist_transiente_sperre(sqlite3.OperationalError("unable to open database file"))
    assert not S._ist_transiente_sperre(sqlite3.OperationalError("disk I/O error"))
    assert not S._ist_transiente_sperre(sqlite3.OperationalError("no such table: entries"))
    assert not S._ist_transiente_sperre(ValueError("database is locked"))   # falscher Typ


# -------------------------------------------------------------------- Retry-Bahn
class Dummy:
    """Nur so viel Store, wie der Decorator anfasst."""

    def __init__(self):
        self.verworfen = 0
        self.gerollt = 0

    def _verbindung_verwerfen(self):
        self.verworfen += 1


class FakeConn:
    in_transaction = True

    def __init__(self, zaehler):
        self._z = zaehler

    def rollback(self):
        self._z.gerollt += 1
        FakeConn.in_transaction = False


def test_lock_wird_wiederholt_und_gelingt(geschwind):
    stand = {"aufrufe": 0}

    class Ziel(Dummy):
        @S._heilt_io_fehler
        def schreib(self):
            stand["aufrufe"] += 1
            if stand["aufrufe"] < WRITE_RETRIES:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

    z = Ziel()
    assert z.schreib() == "ok"
    assert stand["aufrufe"] == WRITE_RETRIES, "genau WRITE_RETRIES Versuche"
    assert z.verworfen == 0, "eine Sperre ist kein Verbindungsfehler"


def test_lock_retry_ist_begrenzt(geschwind):
    stand = {"aufrufe": 0}

    class Ziel(Dummy):
        @S._heilt_io_fehler
        def schreib(self):
            stand["aufrufe"] += 1
            raise sqlite3.OperationalError("database is locked")

    z = Ziel()
    with pytest.raises(sqlite3.OperationalError):
        z.schreib()
    assert stand["aufrufe"] == WRITE_RETRIES
    assert z.verworfen == 0


def test_nicht_transiente_sperre_rollt_zurueck_ohne_retry():
    """readonly/disk full: kein Retry — aber die offene Transaktion MUSS weg."""
    stand = {"aufrufe": 0}

    class Ziel(Dummy):
        def __init__(self):
            super().__init__()
            self._local = type("L", (), {})()
            self._local.conn = FakeConn(self)

        @S._heilt_io_fehler
        def schreib(self):
            stand["aufrufe"] += 1
            raise sqlite3.OperationalError("attempt to write a readonly database")

    FakeConn.in_transaction = True
    z = Ziel()
    with pytest.raises(sqlite3.OperationalError):
        z.schreib()
    assert stand["aufrufe"] == 1, "kein Retry bei nicht-transienten Fehlern"
    assert z.gerollt == 1, "Transaktion zurueckgesetzt, sonst bleibt der Thread schreibunfaehig"


def test_io_fehler_verwirft_weiterhin_die_verbindung():
    class Ziel(Dummy):
        @S._heilt_io_fehler
        def lies(self):
            raise sqlite3.OperationalError("disk I/O error")

    z = Ziel()
    with pytest.raises(sqlite3.OperationalError):
        z.lies()
    assert z.verworfen == 1


# ------------------------------------------------------ R17-07 am echten Store
def test_nach_busy_snapshot_ist_der_store_weiterschreibfaehig(db):
    """R17-07 + R19-10: Der Store heilt keine FREMDE Transaktion mehr.

    Frueher rollte er die Aufrufer-TX bei ``database is locked`` zurueck, wiederholte und
    committete den Write — die Arbeit des Aufrufers war still weg (R19-08-Klasse). Jetzt
    meldet er den Konflikt; der Aufrufer beendet seine TX selbst und ist danach sofort
    wieder schreibfaehig.
    """
    store = Store(db)
    assert store.add("erster Fakt", origin="tool") is not None

    conn = store._connect()
    conn.execute("BEGIN")
    conn.execute("SELECT COUNT(*) FROM entries").fetchone()   # Snapshot festhalten
    assert conn.in_transaction is True

    fremd = sqlite3.connect(db, timeout=5.0)
    try:
        fremd.execute("UPDATE entries SET scope='fremd' WHERE 1")
        fremd.commit()
        with pytest.raises(sqlite3.OperationalError):
            store.add("zweiter Fakt nach fremdem Commit", origin="tool")
        assert conn.in_transaction is True, "die Transaktion gehoert dem Aufrufer"
        conn.rollback()
        neue_id = store.add("zweiter Fakt nach fremdem Commit", origin="tool")
        assert neue_id is not None, "nach dem rollback muss der Write gelingen"
        assert conn.in_transaction is False
        assert any("zweiter Fakt" in h["content"] for h in store.search("zweiter Fakt"))
    finally:
        fremd.close()
        store.close()


def test_busy_snapshot_mehrfach_hintereinander(db, geschwind):
    """Dreimal: der Store bleibt schreibfaehig (kein schleichender Zustand)."""
    store = Store(db)
    store.add("basis", origin="tool")
    for runde in range(3):
        conn = store._connect()
        conn.execute("BEGIN")
        conn.execute("SELECT COUNT(*) FROM entries").fetchone()
        fremd = sqlite3.connect(db, timeout=5.0)
        fremd.execute("UPDATE entries SET scope=? WHERE id=(SELECT MIN(id) FROM entries)", (f"r{runde}",))
        fremd.commit()
        fremd.close()
        with pytest.raises(sqlite3.OperationalError):
            store.add(f"fakt {runde}", origin="tool")
        conn.rollback()
        assert store.add(f"fakt {runde}", origin="tool") is not None
    store.close()


# ------------------------------------------------------- R17-15: Zaehlung in der TX
def test_add_many_zaehlt_nur_eigene_zeilen(db):
    """Waehrend der Transaktion haelt der Store den Schreiblock — kein fremder Commit im Fenster."""
    store = Store(db)
    echt = Store._insert_rows
    fremd_scheitert = {"ja": False}

    def zwischen(self, conn, rows):
        fremd = sqlite3.connect(db, timeout=0.2)
        try:
            fremd.execute(
                "INSERT INTO entries(created_at, source, origin, scope, skill, position, "
                "content, hash) VALUES('2026-01-01T00:00:00','manual','tool','','',0,'fremd','fremdhash')")
            fremd.commit()
        except sqlite3.OperationalError as exc:
            fremd_scheitert["ja"] = "locked" in str(exc).lower()
        finally:
            fremd.close()
        return echt(self, conn, rows)

    Store._insert_rows = zwischen
    try:
        n = store.add_many([{"content": "eigener Fakt", "origin": "tool"}])
    finally:
        Store._insert_rows = echt

    assert n == 1, "genau eine eigene Zeile gezaehlt"
    assert fremd_scheitert["ja"], "die Transaktion haelt den Schreiblock (kein Fenster fuer fremde Commits)"
    assert len(store.list_recent(limit=10)) == 1
    store.close()


# ------------------------------------------- R17-08/09: add_many auf Dokument-Origins
def _gueltig(store, origin):
    return [dict(r) for r in store._connect().execute(
        "SELECT id, position, content, superseded_by FROM entries "
        "WHERE origin=? AND valid_until='' ORDER BY position", (origin,))]


def test_add_many_erzeugt_keine_zweite_fassung_an_belegter_position(db, caplog):
    """R17-08: neuer Hash auf belegter Position -> keine zweite gueltige Fassung.

    Die gueltige Fassung des letzten Reindex gewinnt (R16-01-Regel); der eintreffende
    Chunk wird nicht geschrieben. Entscheidend ist, dass der Skip nicht mehr STILL ist.
    """
    import logging
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "ABSCHNITT A port 1111", "source": "skill"}]})
    with caplog.at_level(logging.WARNING, logger="store"):
        n = store.add_many([{"content": "ABSCHNITT C port 3333", "source": "skill", "origin": origin}])

    offen = _gueltig(store, origin)
    assert n == 0
    assert len(offen) == 1, f"pro Position nur eine gueltige Fassung: {offen}"
    assert offen[0]["position"] == 0
    assert offen[0]["content"] == "ABSCHNITT A port 1111", "die aktuelle Fassung gewinnt"
    assert any("nicht geschrieben" in r.getMessage() for r in caplog.records), \
        "der Skip muss im Log stehen, nicht still sein"
    store.close()


def test_add_many_verliert_verschobenen_chunk_nicht(db):
    """R17-09: geschlossener Chunk wandert auf eine FREIE Position — vorher still verworfen.

    Ausgangslage: [ALPHA, BETA] -> [ALPHA, GAMMA] (BETA ist an Position 1 geschlossen).
    Der Batch bringt BETA an Position 2 (frei) zurueck. Die alte Skip-Liste sah nur
    "BETA ist geschlossen, Position 1 ist belegt" und warf ihn weg.
    """
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "CHUNK ALPHA", "source": "skill"},
                                    {"content": "CHUNK BETA", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "CHUNK ALPHA", "source": "skill"},
                                    {"content": "CHUNK GAMMA", "source": "skill"}]})
    assert {r["content"] for r in _gueltig(store, origin)} == {"CHUNK ALPHA", "CHUNK GAMMA"}

    n = store.add_many([{"content": "CHUNK ALPHA", "source": "skill", "origin": origin},
                        {"content": "CHUNK GAMMA", "source": "skill", "origin": origin},
                        {"content": "CHUNK BETA", "source": "skill", "origin": origin}])

    offen = {r["content"]: r["position"] for r in _gueltig(store, origin)}
    assert n == 0, "BETA war schon da (Reaktivierung schreibt keine neue Zeile)"
    assert offen == {"CHUNK ALPHA": 0, "CHUNK GAMMA": 1, "CHUNK BETA": 2}, \
        f"BETA darf nicht verloren gehen: {offen}"
    treffer = [h["content"] for h in store.search("BETA")]
    assert treffer == ["CHUNK BETA"], f"der verschobene Chunk muss auffindbar sein: {treffer}"
    store.close()


def test_add_many_sammeltopf_bleibt_mehrzeilig(db):
    """Mutationsloch S06: die Sammeltopf-Ausnahme darf nicht verschwinden."""
    store = Store(db)
    n = store.add_many([{"content": "TOOL-FAKT A", "origin": "tool"},
                        {"content": "TOOL-FAKT B", "origin": "tool"}])
    assert n == 2
    assert {r["content"] for r in _gueltig(store, "tool")} == {"TOOL-FAKT A", "TOOL-FAKT B"}
    store.close()


def test_reaktivierung_setzt_superseded_by_und_scope_zurueck(db):
    """Mutationsloecher S08/S09: UPSERT muss superseded_by=0 setzen und den scope uebernehmen."""
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "FASSUNG A", "source": "skill", "scope": "alt"}]})
    store.replace_origins({origin: [{"content": "FASSUNG B", "source": "skill", "scope": "alt"}]})
    zeile = store._connect().execute(
        "SELECT superseded_by FROM entries WHERE origin=? AND content='FASSUNG A'",
        (origin,)).fetchone()
    assert zeile[0] > 0, "A ist abgeloest und zeigt auf B"

    store.replace_origins({origin: [{"content": "FASSUNG A", "source": "skill", "scope": "neu"}]})
    offen = _gueltig(store, origin)
    assert [r["content"] for r in offen] == ["FASSUNG A"], "Rollback oeffnet A wieder"
    assert offen[0]["superseded_by"] == 0, "eine gueltige Fassung zeigt auf niemanden (S08)"
    scope = store._connect().execute(
        "SELECT scope FROM entries WHERE origin=? AND content='FASSUNG A'", (origin,)).fetchone()[0]
    assert scope == "neu", "scope der reaktivierten Zeile folgt dem Aufrufer (S09)"
    store.close()


# --------------------------------------------------- R17-10: Nachfolger nach Reorder
def test_verlinkung_nach_reorder_zeigt_auf_die_richtige_zeile(db):
    """R17-10: [A,B] -> [C,B] -> [B,A] — C muss auf B zeigen, nicht auf A."""
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "INHALT A", "source": "skill"},
                                    {"content": "INHALT B", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "INHALT C", "source": "skill"},
                                    {"content": "INHALT B", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "INHALT B", "source": "skill"},
                                    {"content": "INHALT A", "source": "skill"}]})

    conn = store._connect()
    ids = {r["content"]: r["id"] for r in conn.execute(
        "SELECT id, content FROM entries WHERE origin=?", (origin,))}
    c = conn.execute("SELECT superseded_by, position FROM entries WHERE origin=? AND content='INHALT C'",
                     (origin,)).fetchone()
    auf_pos0 = conn.execute(
        "SELECT content FROM entries WHERE origin=? AND position=0 AND valid_until=''",
        (origin,)).fetchone()[0]
    assert auf_pos0 == "INHALT B"
    assert c[0] == ids["INHALT B"], f"C zeigt auf {c[0]}, erwartet B={ids['INHALT B']}"
    store.close()


def test_verlinkung_bei_wegfallendem_chunk_bleibt_leer(db):
    """R17-10 (zweiter Fall): [A,B] -> [C,B] -> [C,A] — B verschwindet, kein falscher Zeiger."""
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "INHALT A", "source": "skill"},
                                    {"content": "INHALT B", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "INHALT C", "source": "skill"},
                                    {"content": "INHALT B", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "INHALT C", "source": "skill"},
                                    {"content": "INHALT A", "source": "skill"}]})

    conn = store._connect()
    b = conn.execute("SELECT superseded_by, position FROM entries WHERE origin=? AND content='INHALT B'",
                     (origin,)).fetchone()
    offen = {r["content"]: r["position"] for r in _gueltig(store, origin)}
    assert offen == {"INHALT C": 0, "INHALT A": 1}, offen
    # B wurde durch A an Position 1 ersetzt -> gueltiger Nachfolger, kein toter Zeiger
    nachfolger = conn.execute("SELECT content FROM entries WHERE id=?", (b[0],)).fetchone()
    assert b[0] == 0 or (nachfolger and nachfolger[0] == "INHALT A"), \
        f"Zeiger von B ist falsch: {b[0]}"
    store.close()


# ------------------------------------------------------ R17-17: Mutationsloch S25
def test_stats_vertauscht_scopes_und_skills_nicht(db):
    store = Store(db)
    store.add("fakt eins", scope="s1", origin="tool")
    store.add("fakt zwei", scope="s2", origin="tool")
    store.add("fakt drei", skill="k1", origin="tool")
    store.add("fakt vier", skill="k2", origin="tool")
    store.add("fakt fuenf", skill="k3", origin="tool")
    s = store.stats()
    assert s["scopes_gesamt"] == 2, s["scopes_gesamt"]
    assert s["skills_gesamt"] == 3, s["skills_gesamt"]
    store.close()


# ============================================================ Welle 3 (0.1.46)
import fts5_memory as FM  # noqa: E402


def _prov(**extra):
    return FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": ":memory:", **extra})


def _fake_config(monkeypatch, loader):
    import types
    gespeichert: dict = {}
    fake = types.ModuleType("hermes_cli.config")
    fake.load_config = loader
    fake.load_config_readonly = loader
    fake.save_config = lambda cfg, **kw: gespeichert.update(cfg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake)
    return gespeichert


def test_config_writer_haelt_die_grenzen_ein(monkeypatch, tmp_path):
    """R17-01: minScore=7 / prefetchTokens=-5000 / maxHits=999 duerfen nicht durchrutschen."""
    _fake_config(monkeypatch, lambda: {})
    p = _prov()
    try:
        for werte in ({"maxHits": 999}, {"prefetchTokens": -5000}, {"minScore": 7},
                      {"toolMaxChars": 10}, {"maxHits": 0}):
            with pytest.raises(ValueError):
                p.write_config_fields(dict(werte), str(tmp_path))
        p.write_config_fields({"maxHits": 20, "minScore": 1.0,
                               "prefetchTokens": 0}, str(tmp_path))   # Grenzen selbst sind erlaubt
    finally:
        p.shutdown()


def test_config_writer_meldet_inf_als_valueerror(monkeypatch, tmp_path):
    """R17-04: int(float('inf')) warf OverflowError -> 500 statt 400."""
    _fake_config(monkeypatch, lambda: {})
    p = _prov()
    try:
        for werte in ({"prefetchTokens": float("inf")}, {"maxHits": float("nan")},
                      {"minScore": float("inf")}, {"maxHits": True}, {"maxHits": 2.9}):
            with pytest.raises(ValueError):
                p.write_config_fields(dict(werte), str(tmp_path))
    finally:
        p.shutdown()


def test_config_writer_prueft_dbpath(monkeypatch, tmp_path):
    """R17-14: dbPath=123 wurde zu "123" und legte eine DB im CWD an."""
    gespeichert = _fake_config(monkeypatch, lambda: {})
    p = _prov()
    try:
        for kaputt in (123, "", "relativ.db", None.__class__):
            with pytest.raises(ValueError):
                p.write_config_fields({"dbPath": kaputt}, str(tmp_path))
        p.write_config_fields({"dbPath": "~/mem/m.db"}, str(tmp_path))
        assert gespeichert["memory"]["fts5Memory"]["dbPath"] == os.path.expanduser("~/mem/m.db")
    finally:
        p.shutdown()


def test_load_settings_verwirft_unplausible_werte(monkeypatch, caplog):
    """R17-01 zweite Haelfte: auch eine handgeschriebene config.yaml wird geprueft."""
    import logging
    _fake_config(monkeypatch, lambda: {"memory": {"fts5Memory": {
        "minScore": 7, "prefetchTokens": -5000, "maxHits": 3, "maxHits2": 1}}})
    with caplog.at_level(logging.WARNING, logger="fts5_memory"):
        werte = FM._load_settings()
    assert werte["maxHits"] == 3, "gueltiger Wert bleibt"
    assert werte["minScore"] == FM.DEFAULTS["minScore"], "unplausibler Wert faellt auf Default"
    assert werte["prefetchTokens"] == FM.DEFAULTS["prefetchTokens"]
    assert any("Minimum" in r.getMessage() for r in caplog.records), "der Verstoss wird geloggt"


def test_banner_haelt_das_budget_in_beiden_zweigen():
    """R17-03: der SUCHINDEX-Zweig war ungedeckelt, der except-Zweig erst ab ~31 Tokens.

    R18-18: auch die Kurzform ist jetzt gedeckelt — bei Budgets unter 43 Zeichen wird sie
    gekuerzt, statt das Budget zu sprengen. Der Inhalt ("SUCHINDEX") steht nur, wenn er
    hineinpasst.
    """
    rahmen = "<fts5-memory>SUCHINDEX-FEHLER: {g} — die Suche ist ausgefallen, nicht leer.</fts5-memory>"
    lang = "OperationalError: unable to open database file " * 20
    for tokens in (5, 10, 40, 160, 400):
        text = FM.Fts5MemoryProvider._banner(rahmen, lang, tokens,
                                            "<fts5-memory>SUCHINDEX-FEHLER</fts5-memory>")
        assert len(text) <= tokens * 4, f"ueber Budget {tokens*4}: {len(text)} Zeichen"
        assert text, "ein positives Budget liefert nie ein leeres Banner"
        if len(text) >= 43:
            assert "SUCHINDEX" in text
    # 0 heisst AUS (R18-18), nicht "Kurzform in Minimalform".
    assert FM.Fts5MemoryProvider._banner(rahmen, lang, 0, "kurz") == ""
    knapp = FM.Fts5MemoryProvider._banner(rahmen, "kaputt", 400, "kurz")
    assert len(knapp) <= 1600 and "kaputt" in knapp


def test_prefetch_banner_bleibt_im_budget(db, monkeypatch):
    """R17-03 am echten Pfad: gesetzter last_error darf das Budget nicht sprengen."""
    prov = FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": db, "prefetchTokens": 40})
    try:
        store = prov._store_instance()
        store.last_error = "OperationalError: unable to open database file " * 10
        # Kein Werfen: der Ausfall steht schon in last_error, und die Suche liefert
        # leer. Genau dieser Pfad (R17-03) war ungedeckelt.
        store.search = lambda *_a, **_k: []
        text = prov.prefetch("irgendwas")
        assert "SUCHINDEX" in text
        assert len(text) <= 160, f"{len(text)} Zeichen bei Budget 160"
    finally:
        prov.shutdown()


def test_int_arg_weist_bool_und_kommazahlen_ab():
    """R17-06/R17-19: id=true loeschte Eintrag 1, 2.9 wurde zu 2, inf warf roh."""
    for kaputt in (True, 2.9, float("inf"), float("nan")):
        with pytest.raises(ValueError):
            FM.Fts5MemoryProvider._int_arg({"id": kaputt}, "id", 0)
    assert FM.Fts5MemoryProvider._int_arg({"id": "7"}, "id", 0) == 7
    assert FM.Fts5MemoryProvider._int_arg({"id": 7.0}, "id", 0) == 7
    assert FM.Fts5MemoryProvider._int_arg({}, "id", 0) == 0


def test_list_limit_wird_geklemmt(db):
    """R17-05 (verworfen): limit<=0 heisst Default, und nach oben deckelt TOOL_LIMIT_MAX."""
    st = Store(db)
    for i in range(45):
        st.add(f"fakt {i:02d}", origin="tool")
    st.close()
    prov = FM.Fts5MemoryProvider({**FM.DEFAULTS, "dbPath": db, "toolMaxChars": 200000})
    try:
        for lim in (-1, 0, 10**9):
            roh = json.loads(prov.handle_tool_call("fts5_memory_list", {"limit": lim}))
            assert len(roh["entries"]) <= FM.TOOL_LIMIT_MAX, (lim, len(roh["entries"]))
    finally:
        prov.shutdown()
