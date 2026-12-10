#!/usr/bin/env python3
"""Konflikt-Inventur fuer den FTS5-Memory-Store.

Beantwortet vor dem Bau von V9 (Supersession) die Frage, ob es ueberhaupt
Widersprueche im Korpus gibt — und wenn ja, wo.

Gemessen wird:
  1. Subjekt-Konflikte: ein technischer Begriff (z. B. "firecrawl"), der in
     verschiedenen Chunks mit verschiedenen Port-Nummern auftaucht.
  2. Pfad-Konflikte: derselbe Begriff mit verschiedenen absoluten Pfaden.
  3. Duplikate: identischer Inhalt (Hash) in mehreren Origins.
  4. Session-Origins: Anzahl, Alter, wie viele Bezeichner sich wiederholen.
  5. Chunks je Origin (Verteilung) — Basis fuer "invalidieren statt loeschen".

Aufruf:  python3 tools/konflikt_inventur.py [--db PFAD] [--json AUSGABE]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import time
from urllib.request import pathname2url

STOPWORDS = {
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "eines",
    "und", "oder", "aber", "ist", "sind", "war", "waren", "wird", "werden", "wurde",
    "hat", "haben", "hatte", "kann", "soll", "muss", "darf", "nicht", "kein", "keine",
    "auch", "noch", "nur", "schon", "mehr", "wie", "was", "wer", "wo", "wann", "warum",
    "fuer", "von", "vom", "zum", "zur", "mit", "ohne", "nach", "vor", "ueber", "unter",
    "auf", "aus", "bei", "bis", "in", "im", "am", "um", "seit", "durch", "gegen", "als",
    "wenn", "dass", "weil", "damit", "dort", "hier", "diese", "dieser", "dieses", "the",
    "and", "for", "with", "from", "that", "this", "are", "was", "were", "has", "have",
    "python", "dann", "auch", "bereits", "immer", "muss", "sollte", "wird", "sind",
}
PORT_RE = re.compile(r"(?i)\bport\s*[:=]?\s*(\d{2,5})\b|:(\d{4,5})\b")
PATH_RE = re.compile(r"(?<![\w/])(/(?:home|mnt|opt|srv|etc|var|usr)/[\w./-]{3,})")
TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._-]{3,}")


def _ports(text: str) -> set[str]:
    out = set()
    for m in PORT_RE.finditer(text):
        value = m.group(1) or m.group(2)
        if value and 1 <= int(value) <= 65535:
            out.add(value)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("FTS5_MEMORY_DB")
                    or os.path.expanduser("~/.hermes/fts5_memory/memory.db"))
    ap.add_argument("--json", default="")
    ap.add_argument("--min-chunks", type=int, default=2,
                    help="Term muss in so vielen Chunks vorkommen, um als Subjekt zu zaehlen")
    args = ap.parse_args()

    if not os.path.exists(os.path.expanduser(args.db)):
        # R26-B14: SystemExit(str) ergibt Exit-Code 1 und keine stderr-Zeile. Eine fehlende
        # DB ist ein Aufruffehler (2) — wie in den anderen Werkzeugen.
        print(f"keine DB: {args.db}", file=sys.stderr)
        return 2
    # R21-16/22: '~' expandieren und den Pfad fuer die URI kodieren. Ohne pathname2url
    # begann ein '#' ein Fragment, mode=ro fiel weg und SQLite legte eine Phantom-Datei an.
    pfad = os.path.abspath(os.path.expanduser(args.db))
    conn = sqlite3.connect("file:" + pathname2url(pfad) + "?mode=ro", uri=True)
    # R14-09: nur gueltige Fassungen zaehlen. Vorher lief die Inventur ueber die
    # Historie: eine geschlossene Fassung erzeugte denselben Port-Konflikt wie die
    # offene und blies duplikate_hash/by_source auf. Der Spaltencheck haelt alte DBs
    # (Schema < v5) am Laufen, die noch kein valid_until kennen.
    _spalten = {r[1] for r in conn.execute("PRAGMA table_info(entries)")}
    _wo = " WHERE valid_until=''" if "valid_until" in _spalten else ""
    _und = " AND valid_until=''" if "valid_until" in _spalten else ""
    rows = conn.execute(
        "SELECT id, source, origin, scope, content FROM entries" + _wo).fetchall()
    total = len(rows)

    # 1) Subjekt -> Ports
    subjekt_ports: dict[str, dict[str, set[str]]] = collections.defaultdict(
        lambda: collections.defaultdict(set))
    subjekt_paths: dict[str, dict[str, set[str]]] = collections.defaultdict(
        lambda: collections.defaultdict(set))
    for _id, _src, origin, _scope, content in rows:
        text = content or ""
        ports = _ports(text)
        paths = set(PATH_RE.findall(text))
        if not ports and not paths:
            continue
        tokens = {t.lower().strip("._-") for t in TOKEN_RE.findall(text)}
        tokens = {t for t in tokens if t not in STOPWORDS and len(t) >= 4}
        for tok in tokens:
            for p in ports:
                subjekt_ports[tok][p].add(origin)
            for p in paths:
                subjekt_paths[tok][p].add(origin)

    port_konflikte = [
        {"subjekt": tok, "werte": len(map_),
         "beispiele": [{"wert": w, "origins": sorted(os_)[:3]}
                       for w, os_ in sorted(map_.items())[:4]]}
        for tok, map_ in subjekt_ports.items()
        if len(map_) > 1
        and sum(len(v) for v in map_.values()) >= args.min_chunks
    ]
    port_konflikte.sort(key=lambda d: (-d["werte"], d["subjekt"]))

    pfad_konflikte = [
        {"subjekt": tok, "werte": len(map_),
         "beispiele": [{"wert": w, "origins": sorted(os_)[:3]}
                       for w, os_ in sorted(map_.items())[:4]]}
        for tok, map_ in subjekt_paths.items()
        if len(map_) > 1
        and sum(len(v) for v in map_.values()) >= args.min_chunks
    ]
    pfad_konflikte.sort(key=lambda d: (-d["werte"], d["subjekt"]))

    # 2) Duplikate (gleicher Hash, mehrere Origins)
    dup = conn.execute(
        "SELECT hash, COUNT(DISTINCT origin) o, COUNT(*) n FROM entries" + _wo +
        " GROUP BY hash HAVING o > 1 ORDER BY o DESC LIMIT 20").fetchall()

    # 3) Origins je Quelle
    by_source = conn.execute(
        "SELECT source, COUNT(*), COUNT(DISTINCT origin) FROM entries" + _wo +
        " GROUP BY source").fetchall()

    # 4) Session-Origins
    sessions = conn.execute(
        "SELECT origin, COUNT(*), MIN(created_at), MAX(created_at) FROM entries "
        "WHERE origin LIKE 'session:%'" + _und + " GROUP BY origin ORDER BY 2 DESC").fetchall()

    # 5) Chunks je Origin (Verteilung)
    chunks_per_origin = conn.execute(
        "SELECT COUNT(*) FROM (SELECT origin, COUNT(*) c FROM entries GROUP BY origin)").fetchone()[0]
    multim = conn.execute(
        "SELECT COUNT(*) FROM (SELECT origin, COUNT(*) c FROM entries GROUP BY origin HAVING c > 1)"
    ).fetchone()[0]

    ergebnis = {
        "db": args.db,
        "entries": total,
        "origins": chunks_per_origin,
        "origins_mit_mehreren_chunks": multim,
        "by_source": [{"source": s, "chunks": c, "origins": o} for s, c, o in by_source],
        "port_konflikte": port_konflikte[:25],
        "port_konflikte_gesamt": len(port_konflikte),
        "pfad_konflikte": pfad_konflikte[:15],
        "pfad_konflikte_gesamt": len(pfad_konflikte),
        "duplikate_hash": [{"hash": h[:12], "origins": o, "zeilen": n} for h, o, n in dup],
        "session_origins": [{"origin": o, "chunks": n, "von": a, "bis": b}
                            for o, n, a, b in sessions],
        "stand": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(ergebnis, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in ergebnis.items()
                      if k not in ("port_konflikte", "pfad_konflikte")},
                     ensure_ascii=False, indent=1)[:3000])
    print(f"\nPort-Konflikte: {len(port_konflikte)} Subjekte")
    for d in port_konflikte[:10]:
        print(f"  {d['subjekt']:24} {d['werte']} Werte -> "
              + ", ".join(b["wert"] for b in d["beispiele"]))
    print(f"\nPfad-Konflikte: {len(pfad_konflikte)} Subjekte")
    for d in pfad_konflikte[:6]:
        print(f"  {d['subjekt']:24} {d['werte']} Werte -> "
              + ", ".join(b["wert"] for b in d["beispiele"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
