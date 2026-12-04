"""Fixwelle Runde 21, Welle 3 — Alarm-Persistenz, query_log, Lauf-Stempel, forget_origin."""

import pytest
from fts5_memory import store as S
from fts5_memory.store import Store


def _aufraeumen(pfad):
    S._anker_freigeben(str(pfad))


# ---------------------------------------------------------------- R21-04
def test_r21_04_db_struktur_alarm_ueberlebt_eine_suche(tmp_path):
    """Ein Strukturbefund wird nicht von der naechsten erfolgreichen Suche geloescht (R21-04)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.add("suchbarer fakt", origin="tool")
        st.last_error = "DB-STRUKTUR: *** in table entries: Page 5 is never used"
        assert st.search("suchbarer") , "Suche muss Treffer liefern"
        assert st.last_error and st.last_error.startswith("DB-STRUKTUR")
        st.close()
    finally:
        _aufraeumen(pfad)


def test_r21_04_erfolgreicher_quick_check_widerruft_den_alarm(tmp_path):
    """Nur ein sauberer quick_check raeumt den Strukturalarm weg (R21-04)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.add("fakt", origin="tool")
        st.last_error = "DB-STRUKTUR: Page 5 is never used"
        befund = st.integrity_check()
        assert befund["db_ok"] is True
        assert st.last_error is None
        st.close()
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-12
def test_r21_12_rollover_loescht_nach_anzahl(tmp_path):
    """Der Rollover haelt den Cap auch bei Luecken im id-Raum (R21-12)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.query_log_max_rows = 3
        conn = st._connect()
        conn.execute("INSERT INTO query_log(id, created_at, channel, query, hits, best_score, "
                     "session_id) VALUES(1,'2026-12-04T00:00:00','prefetch','alt eins',0,0,'')")
        conn.execute("INSERT INTO query_log(id, created_at, channel, query, hits, best_score, "
                     "session_id) VALUES(2,'2026-12-04T00:00:00','prefetch','alt zwei',0,0,'')")
        conn.execute("INSERT INTO query_log(id, created_at, channel, query, hits, best_score, "
                     "session_id) VALUES(100,'2026-12-04T00:00:00','prefetch','alt drei',0,0,'')")
        conn.commit()
        st.log_query("neue frage", hits=0)
        ids = [z[0] for z in conn.execute("SELECT id FROM query_log ORDER BY id")]
        st.close()
        assert len(ids) == 3, f"Cap 3 verletzt: {ids}"
        assert ids == [2, 100, 101], f"falsche Zeilen geloescht: {ids}"
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-13
def test_r21_13_lange_queries_verschmelzen_nicht(tmp_path):
    """Zwei Anfragen, die sich erst hinter dem Zeichen-Cap unterscheiden, bleiben getrennt (R21-13)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.log_query("K" * 400, hits=0)
        st.log_query("K" * 399 + "Z", hits=0)
        gruppen = st._connect().execute(
            "SELECT COUNT(*) FROM (SELECT query, channel FROM query_log GROUP BY query, channel)"
        ).fetchone()[0]
        st.close()
        assert gruppen == 2, f"{gruppen} Gruppen — Queries verschmolzen"
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-14
def test_r21_14_zwei_laeufe_in_derselben_sekunde_bleiben_getrennt(tmp_path):
    """neighbors() mischt keine Versionen, wenn zwei Laeufe in dieselbe Sekunde fallen (R21-14)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        doc = "skills/x/dok.md"
        st.replace_origins({doc: [{"content": "v1-erst"}, {"content": "v1-zweit"}]})
        st.replace_origins({doc: [{"content": "v2-erst"}, {"content": "v2-zweit"}]})
        conn = st._connect()
        alt = conn.execute("SELECT id, valid_until FROM entries WHERE origin=? "
                           "AND content='v1-erst'", (doc,)).fetchone()
        nachbarn = st.neighbors(alt[0], span=1)
        st.close()
        assert [n["content"] for n in nachbarn] == ["v1-zweit"], (
            f"Nachbar aus falscher Fassung: {[n['content'] for n in nachbarn]}")
    finally:
        _aufraeumen(pfad)


# ---------------------------------------------------------------- R21-15
def test_r21_15_forget_origin_leer_wird_abgelehnt(tmp_path):
    """``forget_origin('')`` loescht keine Default-Origin-Fakten mehr (R21-15)."""
    pfad = str(tmp_path / "memory.db")
    try:
        st = Store(pfad)
        st.add("fakt eins")                       # origin=''
        with pytest.raises(ValueError):
            st.forget_origin("")
        assert st.stats()["entries"] == 1
        st.close()
    finally:
        _aufraeumen(pfad)
