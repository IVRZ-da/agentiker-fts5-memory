#!/usr/bin/env python3
"""Recall-Messung fuer agentiker-fts5-memory gegen die Fakten-Suite.

Misst vier Konfigurationen mit derselben Rubric (score_one aus evaluate.py):

  fts5_topk     - Top-K-Chunks vollstaendig als Antwort (Obergrenze des Retrievals)
  fts5_prefetch - der echte prefetch-Block, den das Modell sieht (Snippet + Budget)
  always_on     - MEMORY.md + USER.md komplett (das, was ohne FTS5 im Prompt steht)
  both          - prefetch-Block plus always-on

Die Differenz always_on vs. fts5_prefetch beantwortet die Frage, ob der
always-on-Block noch noetig ist: was immer_on allein findet und fts5 nicht,
ist der Preis der 2.100 Tokens pro Turn.

Aufruf:
  python3 tests/bench.py                       # Tabelle fuer K=4,6,10
  python3 tests/bench.py --k 4 --json out.json # eine K, Maschinenausgabe
  python3 tests/bench.py --k 4 --assert-min 95 # exit 1, wenn prefetch-Quote < 95
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from typing import Optional

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PLUGIN_DIR not in sys.path:
    sys.path.insert(0, PLUGIN_DIR)

from store import DEFAULT_DB, Store  # noqa: E402

BENCH_DIR = os.path.expanduser("~/.hermes/cache/memory-benchmark")
MEM_DIR = os.path.expanduser("~/.hermes/memories")
QUESTIONS = os.path.join(BENCH_DIR, "questions.json")
EVALUATE = os.path.join(BENCH_DIR, "evaluate.py")


def _load_module(name: str, path: str):
    if not os.path.exists(path):
        raise SystemExit(f"fehlt: {path}")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensiv
        raise SystemExit(f"nicht ladbar: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_suite(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    questions = data["questions"] if isinstance(data, dict) else data
    if not questions:
        raise SystemExit(f"keine Fragen in {path}")
    return questions


def always_on_text() -> str:
    parts = []
    for name in ("MEMORY.md", "USER.md"):
        p = os.path.join(MEM_DIR, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                parts.append(fh.read())
    return "\n".join(parts)


def measure(ev, questions: list[dict], answerer, *, warmup_store: Store | None = None) -> dict:
    scores: list[float] = []
    misses: list[str] = []
    lat: list[float] = []
    for q in questions:
        t0 = time.perf_counter()
        try:
            answer = answerer(q) or ""
        except Exception as exc:  # pragma: no cover - Fehler sichtbar machen
            answer = ""
            print(f"  !! {q.get('id')}: {type(exc).__name__}: {exc}", file=sys.stderr)
        lat.append((time.perf_counter() - t0) * 1000.0)
        if q.get("negative") and not answer.strip():
            # Negative Frage ohne injizierten Kontext: es gibt nichts zu halluzinieren.
            scores.append(1.0)
            continue
        score, _verdict = ev.score_one(q, answer)
        scores.append(score)
        if score < 1.0:
            misses.append(q.get("id", "?"))
    n = len(scores)
    per_cat: dict[str, str] = {}
    cats: dict[str, list[float]] = {}
    for q, s in zip(questions, scores):
        cats.setdefault(q.get("category", "?"), []).append(s)
    for cat, vals in sorted(cats.items()):
        per_cat[cat] = f"{int(sum(1 for v in vals if v == 1.0))}/{len(vals)}"
    return {
        "n": n,
        "hits": int(sum(1 for s in scores if s == 1.0)),
        "quote": round(100.0 * sum(scores) / n, 1) if n else 0.0,
        "misses": misses,
        "per_category": per_cat,
        "lat_avg_ms": round(sum(lat) / len(lat), 2) if lat else 0.0,
        "lat_max_ms": round(max(lat), 2) if lat else 0.0,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=QUESTIONS)
    ap.add_argument("--db", default=os.environ.get("FTS5_MEMORY_DB", DEFAULT_DB))
    ap.add_argument("--k", type=int, default=0, help="nur dieses K messen (Default: 4,6,10)")
    ap.add_argument("--json", default="", help="Ergebnis als JSON schreiben")
    ap.add_argument("--assert-min", type=float, default=None,
                    help="exit 1, wenn die prefetch-Quote unter diesem Wert liegt")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--variants", default="",
                    help="Prefetch-Varianten als hits x snippet, z.B. '6x300,4x400,3x500,2x800'")
    args = ap.parse_args()

    ev = _load_module("memory_bench_evaluate", EVALUATE)
    plugin = _load_module("fts5_memory_plugin", os.path.join(PLUGIN_DIR, "__init__.py"))
    questions = load_suite(args.questions)
    ks = [args.k] if args.k else [4, 6, 10]
    store = Store(args.db)
    base_text = always_on_text()

    out: dict = {"suite": args.questions, "db": args.db, "entries": store.stats()["entries"],
                 "always_on_chars": len(base_text), "kcases": {}}

    def topk_answerer(k: int):
        return lambda q: "\n".join(h["content"] for h in store.search(q["question"], limit=k))

    def prefetch_answerer(k: int, snippet: Optional[int] = None, tokens: int = 400):
        snippet = int(plugin.DEFAULTS["snippetChars"]) if snippet is None else snippet
        provider = plugin.Fts5MemoryProvider({
            "enabled": True, "prefetchTokens": tokens, "maxHits": k,
            "snippetChars": snippet, "minScore": 0.0, "includeSources": "",
            # Der Bench darf das Miss-Log nicht fluten: 88 Fragen x Varianten wuerden die
            # Auswertung des echten Bedarfs unbrauchbar machen.
            "queryLog": False,
        })
        provider._store = store  # gleiche DB, keine zweite Instanz
        return lambda q: provider.prefetch(q["question"])

    for k in ks:
        case = {
            "fts5_topk": measure(ev, questions, topk_answerer(k)),
            "fts5_prefetch": measure(ev, questions, prefetch_answerer(k)),
            "always_on": measure(ev, questions, lambda q: base_text),
        }
        case["both"] = measure(
            ev, questions,
            lambda q: prefetch_answerer(k)(q) + "\n" + base_text)
        out["kcases"][f"k{k}"] = case

    if args.variants:
        out["variants"] = {}
        print("\nPrefetch-Varianten (Budget 400 Tokens, harte Obergrenze 1600 Zeichen):")
        print(f"{'hits x snippet':>16}  {'quote':>7}  {'misses':>7}  {'chars avg':>9}  {'chars max':>9}")
        for spec in args.variants.split(","):
            spec = spec.strip()
            if not spec:
                continue
            hits_s, _, snip_s = spec.partition("x")
            k, snip = int(hits_s), int(snip_s or "300")
            fn = prefetch_answerer(k, snip)
            m = measure(ev, questions, fn)
            blocks = [len(fn(q)) for q in questions]
            out["variants"][spec] = {
                **m,
                "block_chars_avg": round(sum(blocks) / len(blocks), 1),
                "block_chars_max": max(blocks),
                "block_tokens_max": round(max(blocks) / 4),
            }
            print(f"{spec:>16}  {m['quote']:>6.1f}%  {len(m['misses']):>7}  "
                  f"{out['variants'][spec]['block_chars_avg']:>9.1f}  {max(blocks):>9}")

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)

    if not args.quiet:
        print(f"Suite: {args.questions}  ({len(questions)} Fragen, Store {out['entries']} Eintraege)")
        print(f"always-on: {len(base_text)} Zeichen (~{len(base_text)//4} Tokens)\n")
        head = f"{'K':>3}  {'topk':>7}  {'prefetch':>9}  {'always':>7}  {'both':>6}  {'lat avg':>8}"
        print(head)
        print("-" * len(head))
        for k in ks:
            c = out["kcases"][f"k{k}"]
            print(f"{k:>3}  {c['fts5_topk']['quote']:>6.1f}%  {c['fts5_prefetch']['quote']:>8.1f}%  "
                  f"{c['always_on']['quote']:>6.1f}%  {c['both']['quote']:>5.1f}%  "
                  f"{c['fts5_prefetch']['lat_avg_ms']:>6.2f}ms")
        for k in ks:
            c = out["kcases"][f"k{k}"]
            print(f"\nK={k} prefetch-Misses ({len(c['fts5_prefetch']['misses'])}): "
                  f"{', '.join(c['fts5_prefetch']['misses']) or '-'}")
            print(f"      always-on-Misses ({len(c['always_on']['misses'])}): "
                  f"{', '.join(c['always_on']['misses']) or '-'}")
            only_always = [m for m in c["always_on"]["misses"] if m not in c["fts5_prefetch"]["misses"]]
            only_fts5 = [m for m in c["fts5_prefetch"]["misses"] if m not in c["always_on"]["misses"]]
            print(f"      nur always-on findet: {', '.join(only_always) or '-'}")
            print(f"      nur fts5 findet:      {', '.join(only_fts5) or '-'}")

    if args.assert_min is not None:
        kk = ks[0]
        quote = out["kcases"][f"k{kk}"]["fts5_prefetch"]["quote"]
        if quote < args.assert_min:
            print(f"FAIL: prefetch-Quote K={kk} ist {quote}% < {args.assert_min}%", file=sys.stderr)
            print("Misses: " + ", ".join(out["kcases"][f"k{kk}"]["fts5_prefetch"]["misses"]),
                  file=sys.stderr)
            return 1
        print(f"OK: prefetch-Quote K={kk} = {quote}% >= {args.assert_min}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
