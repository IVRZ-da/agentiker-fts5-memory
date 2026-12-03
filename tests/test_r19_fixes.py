"""Regressionstests Bug-Hunt Runde 19 — Fixwelle 1 (0.1.48).

R19-07: _ohne_belegte_positionen gab eine Position frei, deren Batch-Raeumer
        anschliessend selbst uebersprungen wurde -> zwei gueltige Fassungen je Position.
R19-08: Der SAVEPOINT-Zweig verlor bei SQLITE_BUSY_SNAPSHOT die fremde Transaktion
        und committete den Batch eigenstaendig.
R19-09: endet_gueltig() brach nach 10 Durchlaeufen ab; intakte Ketten mit 10-19
        Gliedern galten als Luecke und wurden von --ketten flachgehaengt.
"""
import sqlite3

import pytest

import store as S
from store import Store


@pytest.fixture()
def st(tmp_path):
    return Store(str(tmp_path / "r19.db"))


@pytest.fixture()
def geschwind(monkeypatch):
    monkeypatch.setattr(S.time, "sleep", lambda *_a, **_k: None)


def stand(store, origin):
    return [[r["position"], r["content"]] for r in store._connect().execute(
        "SELECT position, content FROM entries WHERE origin=? AND valid_until='' "
        "ORDER BY position, id", (origin,))]


def kette(st, doc, glieder, ende_gueltig):
    """Baut eine Kette: glieder geschlossene Zeilen, optional ein gueltiges Ende."""
    conn = st._connect()
    ids = []
    for i in range(glieder):
        cur = conn.execute(
            "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash,"
            "valid_until,superseded_by) VALUES('2026-01-01','skill',?,'','',?,?,?,?,0)",
            (doc, 0, "C%d" % i, "hk%d" % i, "2026-01-01T00:00:00"))
        ids.append(cur.lastrowid)
    for i in range(glieder - 1):
        conn.execute("UPDATE entries SET superseded_by=? WHERE id=?", (ids[i + 1], ids[i]))
    if ende_gueltig:
        cur = conn.execute(
            "INSERT INTO entries(created_at,source,origin,scope,skill,position,content,hash,"
            "valid_until,superseded_by) VALUES('2026-01-01','skill',?,'','',0,'ENDE','hende','',0)",
            (doc,))
        conn.execute("UPDATE entries SET superseded_by=? WHERE id=?", (cur.lastrowid, ids[-1]))
    conn.commit()
    return ids


# ------------------------------------------------------------------ R19-07
def test_r19_07_uebersprungene_batch_zeile_gibt_ihre_position_nicht_frei(st, caplog):
    doc = "skills/r19/dok.md"
    st.replace_origins({doc: [{"content": "A"}, {"content": "B"}]})
    # B soll auf 0 (dort steht A, das nicht wandert) und wird deshalb uebersprungen.
    # B raeumt Position 1 damit NICHT — C darf dort nicht landen.
    n = st.add_many([{"content": "B", "origin": doc}, {"content": "C", "origin": doc}])
    assert n == 0
    assert stand(st, doc) == [[0, "A"], [1, "B"]]
    assert "nicht geschrieben" in caplog.text
    doppelt = st._connect().execute(
        "SELECT position, COUNT(*) FROM entries WHERE origin=? AND valid_until='' "
        "GROUP BY position HAVING COUNT(*)>1", (doc,)).fetchall()
    assert doppelt == []


def test_r19_07_tausch_bleibt_moeglich(st):
    doc = "skills/r19/tausch.md"
    st.replace_origins({doc: [{"content": "A"}, {"content": "B"}]})
    assert st.add_many([{"content": "B", "origin": doc},
                        {"content": "A", "origin": doc}]) == 0
    assert stand(st, doc) == [[0, "B"], [1, "A"]]


def test_r19_07_batch_kollege_raeumt_zielposition_weiterhin(st):
    doc = "skills/r19/wachs.md"
    st.replace_origins({doc: [{"content": "A"}]})
    # A wandert 0 -> 1, die Zielposition von C (0) wird dadurch wirklich frei.
    assert st.add_many([{"content": "C-NEU", "origin": doc},
                        {"content": "A", "origin": doc}]) == 1
    assert stand(st, doc) == [[0, "C-NEU"], [1, "A"]]


# ------------------------------------------------------------------ R19-09
def test_r19_09_intakte_kette_ueber_zehn_gliedern_ist_kein_kandidat(st):
    doc = "skills/r19/kette12.md"
    kette(st, doc, 12, ende_gueltig=True)
    dry = st.relink_superseded(dry_run=True, ketten=True)
    assert dry["kette"] == 0
    assert dry["geprueft"] == 0


def test_r19_09_echte_luecke_bleibt_kandidat(st):
    doc = "skills/r19/luecke.md"
    # Drei Glieder, das letzte zeigt auf 0: die Kette endet nirgends gueltig.
    # Der Kandidaten-SELECT verlangt superseded_by<>0, deshalb sind es 2 Zeilen.
    kette(st, doc, 3, ende_gueltig=False)
    dry = st.relink_superseded(dry_run=True, ketten=True)
    assert dry["kette"] == 2


def test_r19_09_apply_kuerzt_lange_intakte_kette_nicht(st):
    doc = "skills/r19/kette15.md"
    ids = kette(st, doc, 15, ende_gueltig=True)
    st.relink_superseded(dry_run=False, ketten=True)
    kopf = st._connect().execute(
        "SELECT superseded_by FROM entries WHERE id=?", (ids[0],)).fetchone()[0]
    assert kopf == ids[1]


# ------------------------------------------------------------------ R19-08
def test_r19_08_busy_im_savepoint_laesst_fremde_transaktion_stehen(st, geschwind):
    doc = "skills/r19/sp.md"
    conn = st._connect()
    conn.execute("BEGIN")
    # Nur LESEN: eine eigene Schreibabsicht wuerde den fremden Commit blockieren,
    # dann entsteht kein BUSY_SNAPSHOT und der Test misst nichts.
    conn.execute("SELECT COUNT(*) FROM entries").fetchone()   # Snapshot + SHARED
    assert conn.in_transaction

    fremd = sqlite3.connect(st.db_path, timeout=5.0)
    fremd.execute("INSERT INTO entries(created_at,source,origin,scope,skill,content,hash) "
                  "VALUES('2026-01-02','manual','fremd','','','FREMD','hfremd')")
    fremd.commit()
    fremd.close()

    with pytest.raises(sqlite3.OperationalError):
        st.add_many([{"content": "BATCH-0", "origin": doc},
                     {"content": "BATCH-1", "origin": doc}])

    # Der Aufrufer behaelt seine Transaktion. Schreiben geht darin nicht mehr
    # (der Snapshot ist ungueltig), aber er kann sie selbst zuruecknehmen.
    assert conn.in_transaction is True
    conn.rollback()
    probe = sqlite3.connect(st.db_path, timeout=5.0)
    assert probe.execute(
        "SELECT COUNT(*) FROM entries WHERE origin='fremd'").fetchone()[0] == 1
    assert probe.execute("SELECT COUNT(*) FROM entries WHERE content='BATCH-1'").fetchone()[0] == 0
    probe.close()
