"""Regressionstests Bug-Hunt Runde 18 — Fixwelle 1+2 (0.1.45).

R18-06: add_many verwarf neue Chunks, wenn ein Batch-Kollege ihre Zielposition freimachte.
R18-07: Skip-Abfrage lag vor BEGIN IMMEDIATE (TOCTOU).
R18-08: Positionen liefen ueber alle Origins statt je Origin.
R18-09: reine Umsortierung eines Dokuments wurde komplett verworfen.
R18-10: drei volle busy_timeouts blockierten den Turn 31,5 s.
R18-11: der IO-Zweig wiederholte inline und klassifizierte den zweiten Fehler nicht.
R18-16: add_many committete fremde Vorarbeit.
"""
import sqlite3

import pytest

import store as S
from store import Store


@pytest.fixture()
def st(tmp_path):
    return Store(str(tmp_path / "r18.db"))


@pytest.fixture()
def geschwind(monkeypatch):
    monkeypatch.setattr(S.time, "sleep", lambda *_a, **_k: None)


def stand(store, origin):
    return [[r["position"], r["content"]] for r in store._connect().execute(
        "SELECT position, content FROM entries WHERE origin=? AND valid_until='' "
        "ORDER BY position, id", (origin,))]


# ------------------------------------------------------------------ R18-06
def test_batch_move_verliert_keinen_neuen_chunk(st):
    doc = "skills/a/dok.md"
    st.replace_origins({doc: [{"content": "A"}]})
    # A wandert 0 -> 1, die Zielposition von C (0) wird dadurch frei.
    n = st.add_many([{"content": "C-NEU", "origin": doc}, {"content": "A", "origin": doc}])
    assert n == 1
    assert stand(st, doc) == [[0, "C-NEU"], [1, "A"]]


def test_zweiter_lauf_ist_idempotent(st):
    doc = "skills/a/dok.md"
    st.replace_origins({doc: [{"content": "A"}]})
    st.add_many([{"content": "C-NEU", "origin": doc}, {"content": "A", "origin": doc}])
    assert st.add_many([{"content": "C-NEU", "origin": doc},
                        {"content": "A", "origin": doc}]) == 0
    assert len(stand(st, doc)) == 2


# ------------------------------------------------------------------ R18-09
def test_reine_umsortierung_wird_geschrieben(st):
    doc = "skills/b/dok.md"
    st.replace_origins({doc: [{"content": "M0"}, {"content": "M1"}]})
    st.add_many([{"content": "M1", "origin": doc}, {"content": "M0", "origin": doc}])
    assert stand(st, doc) == [[0, "M1"], [1, "M0"]]


# --------------------------------------------------- R16-01 bleibt bestehen
def test_echter_konflikt_bleibt_konflikt(st, caplog):
    doc = "skills/c/dok.md"
    st.replace_origins({doc: [{"content": "ALT"}]})
    assert st.add_many([{"content": "NEU", "origin": doc}]) == 0
    assert stand(st, doc) == [[0, "ALT"]]
    assert "nicht geschrieben" in caplog.text


def test_keine_doppelbelegung_nach_move(st):
    doc = "skills/c/dok.md"
    st.replace_origins({doc: [{"content": "A"}, {"content": "B"}]})
    st.add_many([{"content": "B", "origin": doc}, {"content": "A", "origin": doc},
                 {"content": "X", "origin": doc}])
    zeilen = st._connect().execute(
        "SELECT position, COUNT(*) FROM entries WHERE origin=? AND valid_until='' "
        "GROUP BY position", (doc,)).fetchall()
    assert all(n == 1 for _pos, n in zeilen)


# ------------------------------------------------------------------ R18-08
def test_positionen_zaehlen_je_origin(st):
    st.add_many([{"content": "DOK1-CHUNK0", "origin": "dok1.md"},
                 {"content": "DOK2-CHUNK0", "origin": "dok2.md"},
                 {"content": "DOK1-CHUNK1", "origin": "dok1.md"}])
    assert stand(st, "dok1.md") == [[0, "DOK1-CHUNK0"], [1, "DOK1-CHUNK1"]]
    assert stand(st, "dok2.md") == [[0, "DOK2-CHUNK0"]]


# ------------------------------------------------------------------ R18-16
def test_fremde_transaktion_wird_nicht_committet(st):
    conn = st._connect()
    conn.execute("INSERT INTO entries(created_at, source, origin, scope, skill, position, "
                 "content, hash) VALUES('2026-01-01','manual','','','',0,'VORARBEIT','h-vor')")
    assert conn.in_transaction is True
    assert st.add_many([{"content": "BATCH", "origin": "dok/x.md"}]) == 1
    # Der Batch gehoert zur fremden Transaktion — ein Rollback nimmt ihn mit.
    conn.rollback()
    assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0


# ------------------------------------------------------- R18-01 (Rollback)
def test_add_many_fehler_laesst_keine_offene_transaktion(st, monkeypatch):
    def boom(_conn, _rows):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(st, "_insert_rows", boom)
    with pytest.raises(RuntimeError):
        st.add_many([{"content": "X"}])
    assert st._connect().in_transaction is False
    monkeypatch.undo()
    assert st.add("danach") is not None


# ------------------------------------------------------------- R18-11
def test_io_fehler_dann_sperre_wird_wiederholt(geschwind):
    class Fake:
        def __init__(self, fehler):
            self.fehler = list(fehler)
            self.aufrufe = 0
            self.verworfen = 0

        def _verbindung_verwerfen(self):
            self.verworfen += 1

    @S._heilt_io_fehler
    def probe(self):
        self.aufrufe += 1
        if self.fehler:
            raise self.fehler.pop(0)
        return "ok"

    fake = Fake([sqlite3.OperationalError("disk I/O error"),
                 sqlite3.OperationalError("database is locked")])
    assert probe(fake) == "ok"
    assert (fake.aufrufe, fake.verworfen) == (3, 1)


def test_zweiter_io_fehler_propagiert(geschwind):
    class Fake:
        def __init__(self):
            self.aufrufe = 0

        def _verbindung_verwerfen(self):
            pass

    @S._heilt_io_fehler
    def probe(self):
        self.aufrufe += 1
        raise sqlite3.OperationalError("disk I/O error")

    fake = Fake()
    with pytest.raises(sqlite3.OperationalError):
        probe(fake)
    assert fake.aufrufe == 2


# ------------------------------------------------------------- R18-10
def test_retry_senkt_busy_timeout_und_stellt_ihn_zurueck(st, geschwind):
    gesehen = []

    @S._heilt_io_fehler
    def probe(self):
        gesehen.append(self._connect().execute("PRAGMA busy_timeout").fetchone()[0])
        if len(gesehen) == 1:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    assert probe(st) == "ok"
    assert gesehen == [S.BUSY_TIMEOUT_MS, S.RETRY_BUSY_TIMEOUT_MS]
    assert st._connect().execute("PRAGMA busy_timeout").fetchone()[0] == S.BUSY_TIMEOUT_MS


def test_busy_timeout_nach_erschoepften_versuchen(st, geschwind):
    @S._heilt_io_fehler
    def probe(self):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        probe(st)
    assert st._connect().execute("PRAGMA busy_timeout").fetchone()[0] == S.BUSY_TIMEOUT_MS


# ------------------------------------------------------------------ R18-15
def _altzeiger_bauen(st, doc):
    """Drei Fassungen, dann einen falschen Zeiger wie aus der Zeit vor R17-10."""
    st.replace_origins({doc: [{"content": "ALT-A"}, {"content": "ALT-B"}]})
    st.replace_origins({doc: [{"content": "NEU-A"}, {"content": "ALT-B"}]})
    conn = st._connect()
    alte_id = conn.execute("SELECT id FROM entries WHERE origin=? AND content='ALT-A'",
                           (doc,)).fetchone()[0]
    # Zeiger auf die Zeile an Position 1 statt auf die gueltige an Position 0.
    conn.execute("UPDATE entries SET superseded_by=(SELECT id FROM entries WHERE origin=? "
                 "AND content='ALT-B') WHERE id=?", (doc, alte_id))
    conn.commit()
    return alte_id


def test_relink_dry_run_aendert_nichts(st):
    doc = "skills/d/dok.md"
    alt = _altzeiger_bauen(st, doc)
    vorher = st._connect().execute("SELECT superseded_by FROM entries WHERE id=?",
                                   (alt,)).fetchone()[0]
    ergebnis = st.relink_superseded(dry_run=True, fremde_pos=True)
    assert ergebnis["geprueft"] == 1
    assert ergebnis["geaendert"] == 0
    nachher = st._connect().execute("SELECT superseded_by FROM entries WHERE id=?",
                                    (alt,)).fetchone()[0]
    assert nachher == vorher


def test_relink_setzt_zeiger_auf_dieselbe_position(st):
    doc = "skills/d/dok.md"
    alt = _altzeiger_bauen(st, doc)
    assert st.relink_superseded(dry_run=False, fremde_pos=True)["geaendert"] == 1
    conn = st._connect()
    zeiger = conn.execute("SELECT superseded_by FROM entries WHERE id=?", (alt,)).fetchone()[0]
    ziel = conn.execute("SELECT origin, position, valid_until FROM entries WHERE id=?",
                        (zeiger,)).fetchone()
    quelle = conn.execute("SELECT origin, position FROM entries WHERE id=?", (alt,)).fetchone()
    assert tuple(ziel[:2]) == tuple(quelle)
    assert ziel[2] == ""
    assert st.relink_superseded(dry_run=True)["geprueft"] == 0


def test_relink_laesst_sammeltopf_in_ruhe(st):
    st.add("FAKT EINS", origin="tool")
    conn = st._connect()
    conn.execute("UPDATE entries SET valid_until='2026-01-01T00:00:00', superseded_by=999 "
                 "WHERE content='FAKT EINS'")
    conn.commit()
    assert st.relink_superseded(dry_run=True)["geprueft"] == 0


def test_relink_laesst_kette_in_ruhe(st):
    """Ein geschlossenes Ziel ist eine Kette, kein falscher Zeiger — nur mit ketten=True."""
    doc = "skills/d/dok.md"
    st.replace_origins({doc: [{"content": "A"}]})
    st.replace_origins({doc: [{"content": "B"}]})
    st.replace_origins({doc: [{"content": "C"}]})
    conn = st._connect()
    b_id = conn.execute("SELECT id FROM entries WHERE origin=? AND content='B'",
                        (doc,)).fetchone()[0]
    # Kette kuenstlich kappen: B zeigt auf nichts mehr.
    conn.execute("UPDATE entries SET superseded_by=0 WHERE id=?", (b_id,))
    conn.commit()
    ruhig = st.relink_superseded(dry_run=True)
    # R19-03: Die Luecke wird gezaehlt (kette), aber ohne ketten=True nicht angefasst.
    assert ruhig["kette"] >= 1 and ruhig["geprueft"] == 0
    mit = st.relink_superseded(dry_run=True, ketten=True)
    assert mit["kette"] >= 1
