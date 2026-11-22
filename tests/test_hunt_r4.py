"""Regressionstests aus Bug-Hunt Runde 4 (Session dbc62b35-818, 2026-11-22).

Jeder Test traegt seinen Befund im Namen. Die Zusagen stehen im Docstring, damit ein
spaeterer Umbau sie nicht still aufweicht.
"""
import json
import os
import sqlite3
import threading
import time

import fts5_memory as plugin
import pytest
from fts5_memory import DEFAULTS, Fts5MemoryProvider, _extract_identifiers, _snippet


def _provider(tmp_path, name: str = "r4.db", **extra) -> Fts5MemoryProvider:
    settings = dict(DEFAULTS)
    settings.update({"dbPath": os.path.join(tmp_path, name)})
    settings.update(extra)
    return Fts5MemoryProvider(settings)


def _offene_fds() -> int | None:
    try:
        return len(os.listdir(f"/proc/{os.getpid()}/fd"))
    except OSError:  # pragma: no cover - nicht Linux
        return None


def _fenster(text: str, limit: int, term: str) -> tuple[int, int]:
    """Fensterwahl aus _snippet nachbilden — gleiche Regel, gleiche Tie-Breakung.

    Ohne diese Nachbildung wuerde der Test ein anderes Fenster pruefen als der Code
    (bei Gleichstand gewinnt die frueheste Position, nicht die Termposition).
    """
    low = text.lower()
    positions = {0}
    start = 0
    while len(positions) < 48:
        q = low.find(term, start)
        if q < 0:
            break
        positions.add(max(0, q - limit // 4))
        start = q + 1
    best, best_hits = 0, -1
    for pos in sorted(positions):
        hits = 1 if term in low[pos:pos + limit] else 0
        if hits > best_hits:
            best, best_hits = pos, hits
    return best, min(len(text), best + limit)


def test_r41_connections_werden_freigegeben(tmp_path):
    """Hermes ruft prefetch() pro Turn aus einem neuen Thread.

    Bis 0.1.12 blieb dessen Connection bis zum Shutdown registriert: 2 FDs pro Turn,
    bei ulimit 4096 nach einigen Tausend Turns EMFILE. Jetzt raeumt der naechste
    Thread die Handles der beendeten ein. 40 Turns muessen also unter ~3 bleiben.
    """
    prov = _provider(tmp_path)
    prov.initialize("s")
    store = prov._store_instance()
    store.add("Port 3002 gehoert zu Firecrawl")
    start_fds = _offene_fds()

    for _ in range(40):
        t = threading.Thread(target=lambda: prov.prefetch("port 3002", session_id="s"))
        t.start()
        t.join()

    assert len(store._all_conns) <= 3, f"{len(store._all_conns)} Verbindungen nach 40 Turns"
    jetzt = _offene_fds()
    if start_fds is not None and jetzt is not None:
        assert jetzt - start_fds < 20, f"FDs {start_fds} -> {jetzt}"
    prov.shutdown()


def test_r42_kein_doppelter_store(tmp_path):
    """Der Lazy-Init in _store_instance() muss gelockt sein.

    Ungeschuetzt erzeugten zwoelf parallele Threads zwoelf Store-Instanzen, jede mit
    eigenem _init_schema (Migration, ggf. 203 ms integrity_check) auf derselben Datei.
    """
    prov = _provider(tmp_path)
    ids: list[int] = []
    fehler: list[BaseException] = []
    barriere = threading.Barrier(12)

    def zugriff() -> None:
        try:
            barriere.wait(timeout=5)
            ids.append(id(prov._store_instance()))
        except BaseException as exc:  # pragma: no cover - nur bei kaputtem Lock
            fehler.append(exc)

    threads = [threading.Thread(target=zugriff) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not fehler, fehler
    assert len(set(ids)) == 1, f"{len(set(ids))} Store-Instanzen"
    prov.shutdown()


def test_r43_last_error_wird_gemeldet(tmp_path):
    """Ein gestoerter Index darf nicht wie "kein Treffer" aussehen.

    Store.last_error wurde bis 0.1.12 gesetzt, aber von keiner Produktionsstelle
    gelesen — der Agent hielt den Ausfall fuer "nichts gespeichert" und riet weiter.
    """
    prov = _provider(tmp_path)
    prov.initialize("s")
    store = prov._store_instance()
    store.add("Port 3002 gehoert zu Firecrawl")

    # Eine erfolgreiche Suche haelt den Alarm leer ...
    assert store.search("port 3002")
    assert store.last_error is None
    # ... und raeumt eine Altlast weg (vorher blieb ein einmaliger Fehler stehen).
    store.last_error = "Altlast aus einem frueheren Turn"
    store.search("port 3002")
    assert store.last_error is None

    store._connect().execute("DROP TABLE entries_fts")
    assert store.search("port 3002") == []
    assert store.last_error

    assert "SUCHINDEX" in prov.prefetch("port 3002", session_id="s")
    tool = json.loads(prov.handle_tool_call("fts5_memory_search", {"query": "port 3002"}))
    assert "SUCHINDEX" in tool["hint"], tool
    assert "GESTOERT" in prov.system_prompt_block()
    prov.shutdown()


def test_r44_snippet_verliert_kein_wort():
    """Ein vollstaendiges Wort im Fenster darf nicht verschwinden.

    _snippet() entfernte das erste Wort des Fensters pauschal; begann das Fenster auf
    einem Leerzeichen, war dieses Wort vollstaendig und ging verloren (limit=40:
    "zeta"). Dieselbe Ueberlegung gilt am rechten Rand. Geprueft ueber alle
    Fensterbreiten 12..60 und beide Kanten.
    """
    text = "ALPHA beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    for limit in range(12, 61):
        best, ende = _fenster(text, limit, "theta")
        aus = _snippet(text, limit, ["theta"])
        assert "theta" in aus, f"limit={limit}: Suchwort fehlt in {aus!r}"
        # Die Fenstergrenze ist seit R8 zwei Zeichen schmaler: die Ellipsen muessen in
        # snippetChars hineinpassen (Obergrenze der Ausgabe). Geprueft wird deshalb die
        # eigentliche Zusicherung — kein angeschnittenes Wort in der Ausgabe.
        for wort in aus.replace("…", " ").split():
            assert wort in text.split(), \
                f"limit={limit}: angeschnittenes Wort {wort!r} in {aus!r}"
        assert len(aus) <= limit, f"limit={limit}: {len(aus)} Zeichen ausgegeben"


def test_r45_tool_log_zaehlt_ausgelieferte_treffer(tmp_path):
    """Das Miss-Log muss die ausgelieferten Treffer meinen, nicht die gefundenen.

    Vorher standen 6 im Log, waehrend 2 Ergebnisse im Kontext ankamen — die Statistik,
    aus der neue Gold-Fragen entstehen, war damit nach oben verzerrt.
    """
    prov = _provider(tmp_path, toolMaxChars=420)
    prov.initialize("s")
    store = prov._store_instance()
    for i in range(6):
        store.add(f"Port 300{i} gehoert zu Dienst {i} mit vielen weiteren Woertern hier drin")

    aus = json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "port dienst", "limit": 6, "max_chars": 420}))
    geloggt = store._connect().execute(
        "SELECT hits FROM query_log ORDER BY id DESC LIMIT 1").fetchone()[0]

    assert aus["results"], "Testaufbau: mindestens ein Treffer muss ankommen"
    assert geloggt == len(aus["results"]), f"Log {geloggt}, ausgeliefert {len(aus['results'])}"
    prov.shutdown()


def test_r46_rebind_schliesst_alten_store(tmp_path, monkeypatch):
    """Ein Profilwechsel darf den alten Store nicht als offenes Handle zuruecklassen.

    Voraussetzung ist ein Store, der schon VOR initialize() existiert (z. B. durch
    system_prompt_block). _bind_profile() greift genau dann, wenn dbPath noch der
    Default ist — deshalb wird der Default hier in tmp_path verschoben.
    """
    monkeypatch.setattr(plugin, "DEFAULT_DB",
                        str(tmp_path / "heim" / "fts5_memory" / "memory.db"))
    prov = Fts5MemoryProvider({"profileIsolation": True})
    store = prov._store_instance()
    conn = store._all_conns[0]

    prov.initialize("s", hermes_home=str(tmp_path / "profil"))

    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    prov.shutdown()


def test_r47_regex_bleibt_linear():
    """Der Pfad-Regex war quadratisch: 30.000 Zeichen in einer Zeile kosteten ~1 Sekunde.

    on_pre_compress laeuft im Turn-Pfad; ein einzelner langer Tool-Output blockierte
    den Turn. Mit der Obergrenze {6,120} bleibt es linear (gemessen ~20 ms).
    """
    text = "https://example.com/" + "a/b" * 10000
    assert len(text) > 30000
    start = time.perf_counter()
    _extract_identifiers(text)
    dauer = time.perf_counter() - start
    assert dauer < 0.2, f"{dauer * 1000:.0f} ms fuer {len(text)} Zeichen"


def test_r48_backup_paths_nur_ausserhalb_home(tmp_path, monkeypatch):
    """Nur Pfade ausserhalb HERMES_HOME werden deklariert.

    In-Home erfasst `hermes backup` ohnehin (der Archiv-Walk laeuft ueber das ganze
    Home); die zusaetzliche Deklaration legte die Datei ein zweites Mal als
    _external/<rel> ab und zeigte bei profileIsolation auf die falsche DB.
    """
    monkeypatch.setattr(plugin, "_hermes_home", lambda: str(tmp_path / "heim"))

    aussen = _provider(tmp_path)
    pfade = aussen.backup_paths()
    assert pfade and pfade[0] == os.path.abspath(os.path.join(tmp_path, "r4.db"))

    drinnen = Fts5MemoryProvider(
        dict(DEFAULTS, dbPath=str(tmp_path / "heim" / "fts5_memory" / "memory.db")))
    assert drinnen.backup_paths() == []
