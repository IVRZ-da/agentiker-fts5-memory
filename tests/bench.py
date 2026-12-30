#!/usr/bin/env python3
"""Recall-Messung fuer agentiker-fts5-memory gegen die Fakten-Suite.

Misst vier Konfigurationen mit derselben Rubric (score_one aus evaluate.py):

  fts5_topk     - Top-K-Chunks vollstaendig als Antwort (Obergrenze des Retrievals)
  fts5_prefetch - der echte prefetch-Block, den das Modell sieht (Snippet + Budget)
  always_on     - MEMORY.md + USER.md komplett (das, was ohne FTS5 im Prompt steht)
  both          - prefetch-Block plus always-on

Die Differenz always_on vs. fts5_prefetch beantwortet die Frage, ob der
always-on-Block noch noetig ist: was immer_on allein findet und fts5 nicht,
ist der Preis der 3.021 Tokens pro Turn (12.084 Zeichen always-on, Stand 2026-12-23).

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


# ---------------------------------------------------------------- Rauschmodus
# Eine System-Praeambel in der Suchanfrage kostet bis zu 70 pp Recall: der Core stellt
# Cron-Auftraege, Background-Prozesse und Skill-Aufrufe als eigene Bloecke vor die Frage.
# Gemessen wird hier jede Praeambel-Art an jeder Position, roh (queryNormalize=false)
# gegen bereinigt (true). Anlass und Zahlen: ANALYSE-2026-11-30.md, Abschnitte 9-11.
NOISE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "noise.json")
POSITIONEN = ("vorn", "hinten", "mittendrin")


def load_noise(path: str = NOISE_FILE) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def mit_position(text: str, position: str, frage: str) -> str:
    """Praeambel an die genannte Stelle setzen.

    ``mittendrin`` legt sie zwischen zwei identische Fragen — die Praeambel steht dann
    weder am Anfang noch am Ende, und der Recall wird weiter gegen dieselbe Frage gemessen.
    """
    if position == "vorn":
        return text + frage
    if position == "hinten":
        return frage + "\n\n" + text
    return frage + "\n\n" + text + frage


def noise_matrix(ev, questions, plugin, store, k: int, namen: list[str],
                 positionen: tuple[str, ...], noise: dict) -> list[dict]:
    """Je Praeambel x Position: Quote roh (ohne Bereinigung) und bereinigt."""
    def provider(normalize: bool):
        p = plugin.Fts5MemoryProvider({
            "enabled": True, "prefetchTokens": int(plugin.DEFAULTS["prefetchTokens"]),
            "maxHits": k,
            "snippetChars": int(plugin.DEFAULTS["snippetChars"]), "minScore": 0.0,
            "includeSources": "", "queryLog": False, "queryNormalize": normalize,
        })
        p._store = store
        return p

    roh, sauber = provider(False), provider(True)
    zeilen = []
    for name in namen:
        pre = noise[name]
        for pos in positionen:
            m_roh = measure(ev, questions,
                            lambda q, pre=pre, pos=pos: roh.prefetch(mit_position(pre, pos, q["question"])))
            m_sau = measure(ev, questions, lambda q, p=pre, ps=pos:
                            sauber.prefetch(mit_position(p, ps, q["question"])))
            zeilen.append({"praeambel": name, "position": pos,
                           "roh": m_roh["quote"], "bereinigt": m_sau["quote"],
                           "roh_misses": len(m_roh["misses"]),
                           "bereinigt_misses": len(m_sau["misses"])})
    return zeilen


def negativkontrollen(plugin, questions: list[dict], noise: dict) -> list[dict]:
    """Faelle, in denen eine zu gierige Bereinigung Schaden anrichtet.

    (a) kurze Praeambel + lange Frage — die Praeambel fliegt, die lange Frage bleibt
        vollstaendig stehen. Der "kuerzeste Block"-Ansatz wuerde hier die Praeambel
        waehlen und die Frage loeschen (gemessen 0,0 % Recall).
    (b) zwei echte Fragen in zwei Absaetzen duerfen nicht auf eine gekuerzt werden.
    (c) ein Log-Dump ohne Marker bleibt unangetastet (kein ratender Fallback).
    (d) jede normale Bench-Frage geht Byte fuer Byte unveraendert durch.
    """
    kurz = "[SCOUT] syscheck done\n\n"
    lang = noise["long_frage"]
    a, b = questions[0]["question"], questions[1]["question"]
    dump = noise["log_dump"] + lang
    unveraendert = sum(1 for q in questions
                       if plugin.normalize_query(q["question"]) == q["question"].strip())
    faelle = [
        ("(a) kurze Praeambel + lange Frage", plugin.normalize_query(kurz + lang) == lang),
        ("(b) zwei Fragen in zwei Absaetzen", plugin.normalize_query(a + "\n\n" + b) == a + "\n\n" + b),
        ("(c) Log-Dump ohne Marker unveraendert",
         plugin.normalize_query(dump) == dump.strip()),
        (f"(d) Bench-Fragen unveraendert ({unveraendert}/{len(questions)})",
         unveraendert == len(questions)),
    ]
    return [{"fall": name, "ok": ok} for name, ok in faelle]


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


def nur_miss_gruppen(
    fts5_misses: list[str], always_misses: list[str]
) -> tuple[list[str], list[str]]:
    """Teilt die Miss-Listen in "nur always-on" und "nur fts5" (Befund 2026-12-23).

    Eine Frage, die fts5 verfehlt und always-on loest, findet NUR always-on.
    Eine Frage, die always-on verfehlt und fts5 loest, findet NUR fts5.
    Die fruehere Fassung im main hatte die beiden Differenzen vertauscht.
    """
    nur_always = [m for m in fts5_misses if m not in always_misses]
    nur_fts5 = [m for m in always_misses if m not in fts5_misses]
    return nur_always, nur_fts5


def nur_miss_zeilen(kcase: dict) -> tuple[str, str]:
    """Die zwei Report-Zeilen eines K-Falls (Differenz der Miss-Listen)."""
    nur_always, nur_fts5 = nur_miss_gruppen(
        kcase["fts5_prefetch"]["misses"], kcase["always_on"]["misses"]
    )
    return (
        f"      nur always-on findet: {', '.join(nur_always) or '-'}",
        f"      nur fts5 findet:      {', '.join(nur_fts5) or '-'}",
    )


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
    ap.add_argument("--prefetch-exclude", default=None,
                    help="prefetchExcludeOrigins fuer den Prefetch (Default aus DEFAULTS; "
                         "'off' = Filter aus)")
    ap.add_argument("--noise", default="",
                    help="Rauschmodus: cron,bg,scout,plan,skill (oder all) — Praeambel x Position")
    ap.add_argument("--assert-noise-min", type=float, default=None,
                    help="exit 1, wenn eine bereinigte Rausch-Quote oder eine Negativkontrolle scheitert")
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

    def prefetch_answerer(k: int, snippet: Optional[int] = None, tokens: Optional[int] = None,
                          exclude: Optional[str] = None):
        snippet = int(plugin.DEFAULTS["snippetChars"]) if snippet is None else snippet
        # Budget immer aus DEFAULTS: sonst misst der Bench eine Konfiguration, die so
        # nicht ausgeliefert wird (der 400er-Wert war hier hart verdrahtet).
        tokens = int(plugin.DEFAULTS["prefetchTokens"]) if tokens is None else tokens
        # 0.1.71: Log-Origin-Filter mitmessen (Default aus DEFAULTS; 'off' = leer).
        if exclude is None:
            exclude = str(plugin.DEFAULTS["prefetchExcludeOrigins"])
        elif str(exclude).strip().lower() in ("off", "aus", "none"):
            exclude = ""
        provider = plugin.Fts5MemoryProvider({
            "enabled": True, "prefetchTokens": tokens, "maxHits": k,
            "snippetChars": snippet, "minScore": 0.0, "includeSources": "",
            "prefetchExcludeOrigins": exclude,
            # Der Bench darf das Miss-Log nicht fluten: 88 Fragen x Varianten wuerden die
            # Auswertung des echten Bedarfs unbrauchbar machen.
            "queryLog": False,
        })
        provider._store = store  # gleiche DB, keine zweite Instanz
        return lambda q: provider.prefetch(q["question"])

    for k in ks:
        case = {
            "fts5_topk": measure(ev, questions, topk_answerer(k)),
            "fts5_prefetch": measure(ev, questions, prefetch_answerer(k, exclude=args.prefetch_exclude)),
            "always_on": measure(ev, questions, lambda q: base_text),
        }
        case["both"] = measure(
            ev, questions,
            lambda q: prefetch_answerer(k, exclude=args.prefetch_exclude)(q) + "\n" + base_text)
        out["kcases"][f"k{k}"] = case

    if args.variants:
        out["variants"] = {}
        print(f"\nPrefetch-Varianten (Budget {plugin.DEFAULTS['prefetchTokens']} Tokens, "
              f"harte Obergrenze {plugin.DEFAULTS['prefetchTokens'] * 4} Zeichen):")
        print(f"{'hits x snippet':>16}  {'quote':>7}  {'misses':>7}  {'chars avg':>9}  {'chars max':>9}")
        for spec in args.variants.split(","):
            spec = spec.strip()
            if not spec:
                continue
            hits_s, _, snip_s = spec.partition("x")
            k, snip = int(hits_s), int(snip_s or "300")
            fn = prefetch_answerer(k, snip, exclude=args.prefetch_exclude)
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

    if args.noise:
        noise = load_noise()
        alle = [n for n in ("cron", "bg", "scout", "plan", "skill") if n in noise]
        if args.noise.strip().lower() == "all":
            namen = alle
        else:
            namen = [n.strip() for n in args.noise.split(",") if n.strip()]
            unbekannt = [n for n in namen if n not in noise]
            if unbekannt or not namen:
                raise SystemExit(f"unbekannte Praeambel: {unbekannt or args.noise!r} "
                                 f"(bekannt: {', '.join(alle)})")
        kk = ks[0]
        out["noise"] = noise_matrix(ev, questions, plugin, store, kk, namen, POSITIONEN, noise)
        out["guards"] = negativkontrollen(plugin, questions, noise)
        if not args.quiet:
            print(f"\nRauschen (K={kk}): Praeambel x Position, roh gegen bereinigt")
            print(f"{'Praeambel':>10}  {'Position':>10}  {'roh':>7}  {'bereinigt':>10}")
            for z in out["noise"]:
                print(f"{z['praeambel']:>10}  {z['position']:>10}  "
                      f"{z['roh']:>6.1f}%  {z['bereinigt']:>9.1f}%")
            print("\nNegativkontrollen:")
            for g in out["guards"]:
                print(f"  {'OK  ' if g['ok'] else 'FAIL'} {g['fall']}")

    if args.assert_noise_min is not None:
        if "noise" not in out:
            print("FAIL: --assert-noise-min braucht --noise", file=sys.stderr)
            return 1
        schlecht = [z for z in out["noise"] if z["bereinigt"] < args.assert_noise_min]
        kontrollen_rot = [g for g in out["guards"] if not g["ok"]]
        if schlecht or kontrollen_rot:
            for z in schlecht:
                print(f"FAIL: {z['praeambel']}/{z['position']} bereinigt {z['bereinigt']}% "
                      f"< {args.assert_noise_min}% (roh {z['roh']}%)", file=sys.stderr)
            for g in kontrollen_rot:
                print(f"FAIL: Negativkontrolle {g['fall']}", file=sys.stderr)
            return 1
        print(f"OK: bereinigt >= {args.assert_noise_min}% in allen {len(out['noise'])} "
              f"Kombinationen, {len(out['guards'])} Negativkontrollen gruen")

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
            zeile_always, zeile_fts5 = nur_miss_zeilen(c)
            print(zeile_always)
            print(zeile_fts5)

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
