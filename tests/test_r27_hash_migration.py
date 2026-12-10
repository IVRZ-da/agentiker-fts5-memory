"""R27-B8: Hash-Normalisierung mit Migration.

Vorher war der Idempotenz-Hash ``sha1(content.strip())``. Derselbe Fakt mit zwei Leerzeichen
oder in NFD-Form galt damit als neu (gemessen in Runde 23: 3 Varianten → 3 ids, 3 Slots).

Die Migration muss zwei Dinge gleichzeitig schaffen:
- alle Hashes auf die normalisierte Form bringen, damit ``add()`` den Bestand wiederfindet;
- Zeilen, die sich NUR in Leerzeichen/Unicode-Form unterscheiden, zusammenführen, ohne an
  UNIQUE(hash, origin) zu scheitern (deshalb die Zwischenform ``tmp-migr-<id>``).
"""
from __future__ import annotations

import hashlib
import sys
import unicodedata
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from store import HASH_NORM_VERSION, Store, _norm_hash  # noqa: E402


def _alt_hash(text: str) -> str:
    """Hash nach der alten Regel (0.1.61 und davor)."""
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()


def test_norm_hash_ist_normalisiert() -> None:
    basis = _norm_hash("Probe Strasse 42")
    assert _norm_hash("Probe  Strasse 42") == basis
    assert _norm_hash("  Probe Strasse 42\n") == basis
    assert _norm_hash(unicodedata.normalize("NFD", "Probe Strässe 42")) == \
        _norm_hash("Probe Strässe 42")


def test_migration_fuehrt_dubletten_zusammen(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    st = Store(str(db))
    try:
        st.add("Probe Strasse 42", source="manual", origin="n/1", scope="t")
        con = st._connect()
        # Altzustand: dieselbe Aussage mit zwei Leerzeichen, Hash nach alter Regel.
        con.execute(
            "INSERT INTO entries(created_at, source, origin, scope, skill, content, hash) "
            "VALUES(?,?,?,?,?,?,?)",
            ("2026-12-01T00:00:00", "manual", "n/1", "t", "", "Probe  Strasse 42",
             _alt_hash("Probe  Strasse 42")))
        con.execute("DELETE FROM meta WHERE key='hash_norm_version'")
        con.commit()
    finally:
        st.close()

    st = Store(str(db))            # Migration laeuft hier
    try:
        zeilen = st._connect().execute(
            "SELECT id, hash, valid_until FROM entries ORDER BY id").fetchall()
        gueltig = [z for z in zeilen if not z[2]]
        assert len(gueltig) == 1, f"Dublette nicht zusammengefuehrt: {zeilen}"
        assert gueltig[0][1] == _norm_hash("Probe Strasse 42")
        assert len(st.search("Strasse 42", 5)) == 1

        marker = st._connect().execute(
            "SELECT value FROM meta WHERE key='hash_norm_version'").fetchone()
        assert marker and marker[0] == HASH_NORM_VERSION

        # Kein Doppel-Eintrag beim naechsten add() derselben Aussage.
        assert st.add("Probe  Strasse 42", source="manual", origin="n/1", scope="t") is None
        assert st._connect().execute(
            "SELECT count(*) FROM entries WHERE valid_until=''").fetchone()[0] == 1
    finally:
        st.close()


def test_migration_ist_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "i.db"
    st = Store(str(db))
    try:
        st.add("Fakt fuer die Idempotenz", source="manual", origin="i/1")
    finally:
        st.close()

    def stand():
        st = Store(str(db))
        try:
            return st._connect().execute(
                "SELECT count(*), sum(length(hash)) FROM entries").fetchone()
        finally:
            st.close()

    vorher = stand()
    nachher = stand()
    assert tuple(nachher) == tuple(vorher)


def test_hash_spalte_hat_keine_zwischenform_mehr(tmp_path: Path) -> None:
    db = tmp_path / "z.db"
    st = Store(str(db))
    try:
        st.add("Fakt gegen Zwischenform", source="manual", origin="z/1")
    finally:
        st.close()
    st = Store(str(db))
    try:
        reste = st._connect().execute(
            "SELECT count(*) FROM entries WHERE hash LIKE 'tmp-migr-%'").fetchone()[0]
        assert reste == 0
    finally:
        st.close()
