"""R27-B17: Eine Anfrage ohne suchbare Terme muss den richtigen Grund nennen.

Befund (Runde 22/23, `fcae0cf7`): ``MIN_TOKEN=2`` verwirft 'C', 'R', 'C++' — der
MATCH-Ausdruck bleibt leer. Das Tool antwortete mit "kein Treffer", obwohl nie gesucht
wurde; der Agent schloss daraus, der Fakt sei unbekannt.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from fts5_memory import Fts5MemoryProvider  # noqa: E402
from fts5_memory.store import Store  # noqa: E402


def _provider(tmp_path: Path) -> Fts5MemoryProvider:
    db = tmp_path / "q.db"
    st = Store(str(db))
    try:
        st.add("Die Sprache C++ hat Templates", source="manual", origin="o/1", scope="t")
    finally:
        st.close()
    p = Fts5MemoryProvider()
    p._settings.update({"dbPath": str(db), "enabled": True})
    return p


def test_symbolanfrage_meldet_den_grund(tmp_path: Path) -> None:
    p = _provider(tmp_path)
    roh = p.handle_tool_call("fts5_memory_search", {"query": "C++"})
    antwort = json.loads(roh)
    assert antwort["results"] == []
    assert "keine suchbaren Begriffe" in antwort.get("hint", ""), antwort


def test_kurze_tokens_melden_den_grund(tmp_path: Path) -> None:
    """'C,C' ist lang genug fuer MIN_QUERY_CHARS, hat aber keine 2-Zeichen-Terme."""
    p = _provider(tmp_path)
    antwort = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "C,C"}))
    assert "keine suchbaren Begriffe" in antwort.get("hint", ""), antwort


def test_einzelbuchstabe_meldet_zu_kurz(tmp_path: Path) -> None:
    p = _provider(tmp_path)
    antwort = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "R"}))
    assert "zu kurz" in antwort.get("hint", ""), antwort


def test_normale_anfrage_bleibt_unberuehrt(tmp_path: Path) -> None:
    p = _provider(tmp_path)
    antwort = json.loads(p.handle_tool_call("fts5_memory_search", {"query": "Templates Sprache"}))
    assert antwort.get("results"), antwort
