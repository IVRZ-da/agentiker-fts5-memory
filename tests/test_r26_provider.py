"""R26-B3/B6/B12/B16/B18: Provider-Ausgaben.

- B16: Der System-Prompt zaehlte `entries` (inkl. geschlossener Fassungen) als "suchbar".
- B6: Bei prefetchTokens 21/22 blieb der Block leer, obwohl Treffer da waren (Fallback
  hing an `rest > 60`).
- B18: Der gekuerzte Treffer endete mitten im Token ("…Unit ivory-shop.serv…").
- B3: `write_config_fields` erreichte den laufenden Provider nicht.
- B12: readOnly + queryLog schrieb still ins Leere.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fts5_memory import Fts5MemoryProvider  # noqa: E402
from fts5_memory.store import Store  # noqa: E402


def _db(tmp_path: Path) -> Path:
    db = tmp_path / "p.db"
    st = Store(str(db))
    try:
        for i in range(4):
            st.add(f"Dienst Nummer {i} hoert auf Port {7000 + i} im Betrieb",
                   source="manual", origin=f"o/{i}", scope="t")
        # eine geschlossene Fassung: zaehlt nicht als "suchbar"
        st.add("Alter Fakt zum Port 7000", source="manual", origin="doc/x", scope="t")
        st.replace_origins({"doc/x": [{"content": "Neuer Fakt zum Port 7000",
                                       "source": "manual"}]})
    finally:
        st.close()
    return db


def _provider(db: Path, **extra) -> Fts5MemoryProvider:
    p = Fts5MemoryProvider()
    p._settings.update({"dbPath": str(db), "enabled": True, **extra})
    return p


def test_prompt_zaehlt_nur_suchbare(tmp_path: Path) -> None:
    db = _db(tmp_path)
    st = Store(str(db), read_only=True)
    try:
        zahlen = st.stats()
    finally:
        st.close()
    assert zahlen["entries"] > zahlen["valid"], "Fixture muss eine geschlossene Fassung haben"

    block = _provider(db).system_prompt_block()
    assert f"{zahlen['valid']} suchbare" in block, block
    assert f"{zahlen['entries']} " not in block


def test_prefetch_mit_kleinem_budget_bleibt_nicht_leer(tmp_path: Path) -> None:
    db = _db(tmp_path)
    for tokens in (21, 22, 23):
        p = _provider(db, prefetchTokens=tokens)
        text = p.prefetch("Port 7001")
        assert text.strip(), f"prefetchTokens={tokens} lieferte nichts, obwohl Treffer da sind"


def test_gekuerzter_treffer_endet_an_der_wortgrenze(tmp_path: Path) -> None:
    db = tmp_path / "k.db"
    st = Store(str(db))
    try:
        st.add("alpha bravo charlie delta echo foxtrot golf hotel india juliett kilo lima",
               source="manual", origin="k/1", scope="t")
    finally:
        st.close()
    # Budget so klein, dass der Treffer sicher gekuerzt wird.
    text = _provider(db, prefetchTokens=24).prefetch("alpha bravo charlie")
    assert "…" in text, text
    vor = text.split("…")[0].split()[-1]
    assert vor in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf",
                   "hotel", "india", "juliett", "kilo", "lima"), \
        f"mitten im Token abgeschnitten: {vor!r}"


def test_write_config_fields_wirkt_auf_die_instanz(tmp_path: Path, monkeypatch) -> None:
    db = _db(tmp_path)
    gespeichert: dict = {}
    fake = types.ModuleType("hermes_cli.config")
    fake.load_config = lambda: {"memory": {"fts5Memory": {}}}
    fake.save_config = lambda cfg: gespeichert.update(cfg)
    pkg = types.ModuleType("hermes_cli")
    pkg.config = fake
    monkeypatch.setitem(sys.modules, "hermes_cli", pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake)

    p = _provider(db)
    assert p._store is not None or p.is_available()
    p.write_config_fields({"prefetchTokens": 300}, "")
    assert p._settings.get("prefetchTokens") == 300, "Instanz behielt den alten Wert"
    assert gespeichert.get("memory", {}).get("fts5Memory", {}).get("prefetchTokens") == 300


def test_read_only_schreibt_kein_query_log(tmp_path: Path) -> None:
    db = _db(tmp_path)
    p = _provider(db, readOnly=True, queryLog=True)
    p.prefetch("Port 7002")
    st = Store(str(db), read_only=True)
    try:
        n = st._connect().execute("SELECT count(*) FROM query_log").fetchone()[0]
    finally:
        st.close()
    assert n == 0
