#!/usr/bin/env python3
"""V11-Diagnose: Warum fehlen genau diese Fragen im Prefetch-Block?

Misst je Frage drei Dinge, statt zu raten:

1. **Rang im Volltext** — wo steht der erste Chunk, der einen erwarteten Term enthaelt
   (Suche mit limit=200, nicht 4)?
2. **Snippet-Position** — steht der Term innerhalb der ersten ``snippetChars`` Zeichen
   des Treffers? Ein Treffer auf Rang 1 nuetzt nichts, wenn das Snippet ihn abschneidet.
3. **Term-Abdeckung** — welche Woerter der Frage kommen im Gold-Chunk vor? Zeigt
   Term-Mismatch (Fragewort existiert im Text nicht) gegen Tokenisierung.

Aufruf:  python3 tools/v11_diagnose.py [--db ...] [--ids F10,U03]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
QUESTIONS = os.path.expanduser("~/.hermes/cache/memory-benchmark/questions.json")
DEFAULT_DB = os.path.expanduser("~/.hermes/fts5_memory/memory.db")

sys.path.insert(0, PLUGIN_DIR)
from store import Store  # noqa: E402


def _load_plugin():
    spec = importlib.util.spec_from_file_location("fts5_memory_plugin",
                                                  os.path.join(PLUGIN_DIR, "__init__.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _norm(s: str) -> str:
    return s.lower().replace("\u00e4", "a").replace("\u00f6", "o").replace("\u00fc", "u") \
            .replace("\u00df", "ss")


STOP = {"wo", "liegen", "die", "der", "das", "wie", "heisst", "ist", "ab", "welcher", "muss",
        "ein", "eine", "einen", "fuer", "und", "den", "dem", "was", "gibt", "es", "von",
        "mit", "auf", "bei", "im", "in", "zu", "wird", "werden", "kann", "man", "sich",
        "welche", "welches", "wieviel", "wie", "viele", "sind", "hat", "haben"}


def woerter(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9_.:\-/]+", _norm(text)) if len(w) > 1 and w not in STOP]


def diagnose(store: Store, plugin, fragen: list[dict], nur: set[str]) -> list[dict[str, Any]]:
    snip = int(plugin.DEFAULTS["snippetChars"])
    k = int(plugin.DEFAULTS["maxHits"])
    provider = plugin.Fts5MemoryProvider({
        "enabled": True, "prefetchTokens": plugin.DEFAULTS["prefetchTokens"],
        "maxHits": k, "snippetChars": snip, "minScore": 0.0, "includeSources": "",
        "queryLog": False,
    })
    provider._store = store

    zeilen: list[dict[str, Any]] = []
    for q in fragen:
        if nur and q["id"] not in nur:
            continue
        exp = [e for e in q.get("expected", []) if e]
        if not exp:
            continue          # Negativfrage: erwartet gerade KEINEN Treffer
        block = provider.prefetch(q["question"]) or ""
        im_block = any(_norm(e) in _norm(block) for e in exp)

        # Volltext: erster Chunk, der einen erwarteten Term traegt
        voll = store.search(q["question"], limit=200)
        rang, snippet_ok, chunk_snip = None, False, ""
        for i, h in enumerate(voll, start=1):
            if any(_norm(e) in _norm(h["content"]) for e in exp):
                rang = i
                # steht der Term im gekuerzten Snippet?
                gekuerzt = h["content"][:snip * 3]      # Prefetch kuerzt je Chunk
                snippet_ok = any(_norm(e) in _norm(gekuerzt) for e in exp)
                pos = min((_norm(h["content"]).find(_norm(e)) for e in exp
                           if _norm(e) in _norm(h["content"])), default=-1)
                chunk_snip = f"pos={pos} scope={h.get('scope','')} :: {h['content'][:110]}"
                break

        # Term-Abdeckung im besten Volltext-Chunk (nicht nur Gold) und im Gold-Chunk
        gold = voll[rang - 1]["content"] if rang else ""
        qw = woerter(q["question"])
        abdeckung = sum(1 for w in qw if w in _norm(gold)) / len(qw) if qw and gold else 0.0

        zeilen.append({
            "id": q["id"], "frage": q["question"], "erwartet": exp,
            "im_block": im_block, "rang": rang, "rang_von": len(voll),
            "snippet_ok": snippet_ok, "abdeckung": round(abdeckung, 2),
            "gold_chunk": chunk_snip, "block_chars": len(block),
        })
    return zeilen


def klass(z: dict[str, Any]) -> str:
    if z["rang"] is None:
        return "A: Gold nicht in Top 200 -> Index/Tokenisierung"
    if z["snippet_ok"] is False:
        return f"B: Rang {z['rang']} ok, aber Term ausserhalb des Snippets"
    if z["rang"] <= 4:
        return "C: Rang <=4, Term aber nicht im Block -> Formulierung/Snippet-Grenze"
    if z["rang"] <= 10:
        return f"D: knapp verfehlt (Rang {z['rang']})"
    return f"E: weit hinten (Rang {z['rang']})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("FTS5_MEMORY_DB", DEFAULT_DB))
    ap.add_argument("--questions", default=QUESTIONS)
    ap.add_argument("--ids", default="", help="nur diese IDs, Komma-getrennt")
    ap.add_argument("--all", action="store_true", help="alle 45 statt nur Misses")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    plugin = _load_plugin()
    # R21-18: Existenz vor dem Oeffnen pruefen. Ein read-only-Store schluckt den
    # Open-Fehler, search() liefert [] und das Werkzeug meldete fuer eine fehlende Datei
    # 40 Zeilen Fehldiagnose ("Index/Tokenisierung") mit Exit 0.
    pfad = os.path.abspath(os.path.expanduser(args.db))
    if not os.path.exists(pfad):
        print(f"DB fehlt: {args.db}", file=sys.stderr)
        return 2
    if not os.path.exists(args.questions):
        print(f"Fragen-Datei fehlt: {args.questions}", file=sys.stderr)
        return 2
    # R14-14: nur lesend — ein RW-Open checkpointet beim Schliessen die WAL des
    # laufenden Gateways (R13-09), obwohl die Diagnose nichts schreibt.
    store = Store(pfad, read_only=True)
    try:
        fragen = json.load(open(args.questions, encoding="utf-8"))["questions"]
        nur = {i.strip() for i in args.ids.split(",") if i.strip()}
        zeilen = diagnose(store, plugin, fragen, nur)
        if store.last_error:
            print(f"DB nicht lesbar: {store.last_error}", file=sys.stderr)
            return 2

        if not args.all:
            # Standard: nur die Fragen, die im Block scheitern
            zeilen = [z for z in zeilen if not z["im_block"]] or zeilen

        print(f"DB {args.db} | maxHits={plugin.DEFAULTS['maxHits']} "
              f"snippetChars={plugin.DEFAULTS['snippetChars']} | {len(zeilen)} Zeilen\n")
        print(f"{'id':<5} {'block':<6} {'rang':<9} {'snip':<5} {'abd':<4} klassierung")
        for z in zeilen:
            rang = f"{z['rang']}/{z['rang_von']}" if z["rang"] else "-"
            print(f"{z['id']:<5} {'JA' if z['im_block'] else 'NEIN':<6} {rang:<9} "
                  f"{'ok' if z['snippet_ok'] else 'nein':<5} {z['abdeckung']:<4} {klass(z)}")
            print(f"      {z['frage']}")
            print(f"      erwartet={z['erwartet']}  {z['gold_chunk']}")

        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(zeilen, fh, ensure_ascii=False, indent=1)
            print(f"\nJSON -> {args.json}")
        return 0
    finally:
        # R14-14/R15-07: der Store wurde nur im Erfolgsfall geschlossen. Bricht schon
        # json.load (fehlende questions.json) oder diagnose() ab, blieb die read-only
        # Verbindung bis zum Prozessende offen — genau der fd-Leak, den der Fix meinte.
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
