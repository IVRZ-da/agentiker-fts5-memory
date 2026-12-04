#!/usr/bin/env python3
"""Miss-Report: welche Anfragen findet das FTS5-Gedaechtnis nicht?

Liest das Miss-Log (Tabelle ``query_log``) und zeigt, was am haeufigsten ohne Treffer
blieb. Genau daraus entstehen neue Gold-Fragen — statt sie sich auszudenken.

    python3 miss_report.py                     # 30 Tage, 30 Zeilen
    python3 miss_report.py --days 7 --limit 50
    python3 miss_report.py --json              # maschinenlesbar
    python3 miss_report.py --db /pfad/memory.db

Die Auswertung ist absichtlich dumm: sie liefert Anfrage, Haeufigkeit, Trefferzahl und
bm25-Score (negativer = besser). Ob daraus eine Gold-Frage wird, entscheidet ein Mensch —
automatisch erzeugte Erwartungen sind im Bench nachweislich unbrauchbar.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from store import DEFAULT_DB, Store  # noqa: E402


def report(store: Store, days: int = 30, limit: int = 30) -> dict[str, Any]:
    """Misses und Treffer der letzten ``days`` Tage als ein Dict.

    R21-23: Eine DB ohne ``query_log`` (alte Installation, Teilrestore) brach mit einem
    Traceback ab. Der read-only-Store legt das Schema nicht an, also wird der fehlende
    Teil hier als "leeres Log" gemeldet — dieselbe Aussage wie bei 0 Zeilen.
    """
    try:
        misses = store.query_log(limit=limit, days=days, misses_only=True)
        # Die Treffer-Liste braucht nur_with_hits: sonst enthaelt sie dieselben Null-Treffer
        # wie die Miss-Liste (gemessen: deckungsgleiche Abschnitte im Report).
        treffer = store.query_log(limit=limit, days=days, with_hits_only=True)
        stats = store.query_log_stats()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
        stats = {"queries": 0, "without_hits": 0, "share_without_hits": 0.0,
                 "first": None, "last": None, "max_rows": 0}
        misses, treffer = [], []
    return {"days": days, "stats": stats, "misses": misses, "hits": treffer}


def _zeile(entry: dict[str, Any]) -> str:
    score = entry.get("score_best")
    score_txt = f"{score:7.2f}" if isinstance(score, (int, float)) else "   -   "
    return (f"  {entry['n']:>4}x  {score_txt}  [{entry.get('channel', '')}] "
            f"{entry['query']}")


def render(data: dict[str, Any]) -> str:
    stats = data["stats"]
    zeilen = []
    if not stats["queries"]:
        return ("Miss-Log ist leer. Es fuellt sich, sobald der Provider Prefetch oder das\n"
                "Suchtool benutzt (queryLog muss an sein).")
    zeilen.append(f"Miss-Log: {stats['queries']} Anfragen, "
                  f"{stats['without_hits']} ohne Treffer "
                  f"({stats['share_without_hits']} %), "
                  f"{stats['first']} .. {stats['last']} "
                  f"(Rollover bei {stats['max_rows']})")
    # Der Zeitraum oben ist der des GESAMTEN Logs. Die Listen darunter sind gefiltert —
    # ohne diese Zeile las sich "--days 7" wie ein wirkungsloser Schalter.
    zeilen.append(f"Gefiltert: letzte {data.get('days', 30)} Tage")
    zeilen.append("")
    zeilen.append("Ohne jeden Treffer — hier fehlt Wissen oder Wortlaut:")
    if data["misses"]:
        zeilen.extend(_zeile(e) for e in data["misses"])
    else:
        zeilen.append("  (keine)")
    zeilen.append("")
    zeilen.append("Mit Treffern — Kandidaten fuer schwache Fragen (Score: negativer = besser):")
    if data["hits"]:
        zeilen.extend(_zeile(e) for e in data["hits"])
    else:
        zeilen.append("  (keine)")
    return "\n".join(zeilen)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Miss-Report des FTS5-Gedaechtnisses")
    p.add_argument("--db", default=os.environ.get("FTS5_MEMORY_DB") or DEFAULT_DB)
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true", help="Rohdaten als JSON")
    args = p.parse_args(argv)

    pfad = os.path.abspath(os.path.expanduser(args.db))
    if not os.path.exists(pfad):
        print(f"keine DB unter {pfad}", file=sys.stderr)
        return 2
    store = Store(pfad, read_only=True)
    try:
        daten = report(store, days=args.days, limit=args.limit)
    finally:
        store.close()
    print(json.dumps(daten, ensure_ascii=False, indent=2) if args.json else render(daten))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
