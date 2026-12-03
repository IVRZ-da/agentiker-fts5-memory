"""R18-Vorschlaege: Tests, die die in R18 ueberlebenden Mutanten toeten.

Uebernommen aus der Mutationsanalyse (Gegenprobe: jeder Test macht genau seinen
Mutanten rot). Deckt S02/S07/S08, S13, S15, S20, S23, S25, S29/S30, I01-I03, I11, I16.
"""
import sqlite3

import pytest

import __init__ as FM
import store as S
from store import Store


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "r18.db")


def _gueltig(store, origin):
    return [dict(r) for r in store._connect().execute(
        "SELECT id, position, content, superseded_by FROM entries "
        "WHERE origin=? AND valid_until='' ORDER BY position", (origin,))]


def _fake_config(monkeypatch):
    import sys
    import types
    gespeichert: dict = {}
    fake = types.ModuleType("hermes_cli.config")
    fake.load_config = lambda: {}
    fake.load_config_readonly = lambda: {}
    fake.save_config = lambda cfg, **kw: gespeichert.update(cfg)
    pkg = types.ModuleType("hermes_cli")
    pkg.config = fake
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake)
    return gespeichert


# ---------------------------------------------------------------- S02/S07/S08
def test_retry_pausen_wachsen_linear(monkeypatch):
    """Der Backoff ist Teil des Vertrags: 0,5 s nach Versuch 1, 1,0 s nach Versuch 2."""
    pausen = []
    monkeypatch.setattr(S.time, "sleep", lambda s: pausen.append(s))

    class Ziel:
        @S._heilt_io_fehler
        def schreib(self):
            raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        Ziel().schreib()
    assert pausen, "vor dem Retry wird gewartet"
    assert pausen[0] > 0, "kein Retry ohne Pause"
    assert pausen[1] == 2 * pausen[0], f"Backoff waechst je Versuch: {pausen}"


# ---------------------------------------------------------------------- S13
def test_add_many_gleicher_hash_an_gleicher_position_aktualisiert_scope(db):
    """row[-1] ist der Hash: derselbe Chunk auf derselben Position ist KEIN Konflikt."""
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "CHUNK A", "source": "skill",
                                     "scope": "alt"}]})
    n = store.add_many([{"content": "CHUNK A", "source": "skill", "origin": origin,
                         "scope": "neu"}])
    assert n == 0
    zeile = store._connect().execute(
        "SELECT scope FROM entries WHERE origin=? AND content='CHUNK A'", (origin,)).fetchone()
    assert zeile[0] == "neu", "derselbe Text darf nicht als Konflikt gelten"
    store.close()


# ---------------------------------------------------------------------- S15
def test_add_many_sammeltopf_zwei_aufrufe_gleiche_position(db):
    """Jeder add_many-Aufruf beginnt bei Position 0 — tool-Fakten sind trotzdem alle gueltig."""
    store = Store(db)
    assert store.add_many([{"content": "TOOL-FAKT A", "origin": "tool"}]) == 1
    assert store.add_many([{"content": "TOOL-FAKT B", "origin": "tool"}]) == 1
    assert {r["content"] for r in _gueltig(store, "tool")} == {"TOOL-FAKT A", "TOOL-FAKT B"}
    store.close()


# ---------------------------------------------------------------------- S20
def test_add_reaktivierung_loescht_superseded_by(db):
    store = Store(db)
    store.add("FAKT X", origin="tool")
    conn = store._connect()
    conn.execute("UPDATE entries SET valid_until='2026-01-01T00:00:00', superseded_by=999 "
                 "WHERE content='FAKT X'")
    conn.commit()
    assert store.add("FAKT X", origin="tool") is not None
    zeile = conn.execute("SELECT valid_until, superseded_by FROM entries "
                         "WHERE content='FAKT X'").fetchone()
    assert zeile[0] == ""
    assert zeile[1] == 0, "reaktivierte Zeile darf nicht auf eine alte Fassung zeigen"
    store.close()


# ---------------------------------------------------------------------- S23
def test_add_many_mit_offener_vorarbeit(db):
    """Eine offene Transaktion des Threads darf add_many nicht sprengen."""
    store = Store(db)
    store.add("alt", origin="tool")
    conn = store._connect()
    conn.execute("INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
                 "VALUES('2026-01-01T00:00:00', 'manual', 'tool', '', '', 'VORARBEIT', 'h-vor')")
    n = store.add_many([{"content": "NEU", "origin": "tool"}])
    assert n == 1
    assert conn.execute("SELECT COUNT(*) FROM entries WHERE content='VORARBEIT'").fetchone()[0] == 1
    store.close()


# ---------------------------------------------------------------------- S25
def test_add_many_rollt_bei_fehler_zurueck(db, monkeypatch):
    store = Store(db)
    store.add("vorher", origin="tool")

    def kaputt(conn, rows):
        raise sqlite3.IntegrityError("boom")

    monkeypatch.setattr(store, "_insert_rows", kaputt)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_many([{"content": "NEU", "origin": "tool"}])
    assert store._connect().in_transaction is False, \
        "offene Transaktion macht den Thread schreibunfaehig (BUSY_SNAPSHOT)"
    monkeypatch.undo()
    assert store.add("nachher", origin="tool") is not None
    store.close()


# ------------------------------------------------------------------ S29/S30
def test_kein_link_wenn_chunk_verschwindet_und_position_fremd_belegt_ist(db):
    """B faellt ersatzlos weg, C rutscht auf seine Position: B darf NICHT auf C zeigen.

    X ist in demselben Lauf neu (ohne diesen neuen Chunk laeuft der Verlinkungszweig
    gar nicht an — der Test waere dann wirkungslos).
    """
    store = Store(db)
    origin = "/home/jo/skills/x/SKILL.md"
    store.replace_origins({origin: [{"content": "INHALT A", "source": "skill"},
                                    {"content": "INHALT B", "source": "skill"},
                                    {"content": "INHALT C", "source": "skill"}]})
    store.replace_origins({origin: [{"content": "INHALT A", "source": "skill"},
                                    {"content": "INHALT C", "source": "skill"},
                                    {"content": "INHALT X", "source": "skill"}]})
    b = store._connect().execute(
        "SELECT position, superseded_by FROM entries WHERE origin=? AND content='INHALT B'",
        (origin,)).fetchone()
    assert b[0] == 1
    assert b[1] == 0, "B wurde nicht ersetzt, sondern ist verschwunden"
    store.close()


# ------------------------------------------------------------------ I01/I02/I03
def test_banner_kurzform_grenze_bei_rest_acht():
    b = FM.Fts5MemoryProvider._banner
    # rest = 4*1 - 0 = 4  < 8  -> Kurzform
    assert b("{g}", "abcdefgh", 1, "KURZ") == "KURZ"
    # rest = 4*2 = 8     -> Rahmen, exakt auf 8 Zeichen gekuerzt
    assert b("{g}", "abcdefgh", 2, "KURZ") == "abcdefgh"
    # 4 Zeichen je Token, nicht 3
    assert b("{g}", "x" * 100, 3, "KURZ") == "x" * 12


# ---------------------------------------------------------------------- I11
def test_config_writer_weist_nan_bei_fliesstyp_ab(monkeypatch, tmp_path):
    _fake_config(monkeypatch)
    p = FM.Fts5MemoryProvider({**FM.DEFAULTS})
    with pytest.raises(ValueError):
        p.write_config_fields({"minScore": float("nan")}, str(tmp_path))


# ---------------------------------------------------------------------- I16
def test_int_arg_weist_kommazahl_string_ab():
    with pytest.raises(ValueError):
        FM.Fts5MemoryProvider._int_arg({"limit": "2.9"}, "limit", 10)
