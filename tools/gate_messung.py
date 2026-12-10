#!/usr/bin/env python3
"""Messung fuer V10 (Demand-Gating) — entscheidet, ob es ein Gate geben darf.

Frage 1: Trennt der BM25-Score eine echte Faktenfrage von Rauschen (Auftrag, Praeambel)?
Frage 2: Trennt die Term-COVERAGE (Anteil der Query-Terme im Treffer) besser als der Score?
Frage 3: Wie viel des Blocks steht schon im always-on (MEMORY.md/USER.md) im System-Prompt?

Ausgabe ist eine Tabelle; die Gate-Regel folgt daraus, sie steht vorher nicht fest.
Keine Schreibvorgaenge: search() loggt nicht, das Skript liest nur.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store import Store  # noqa: E402

DB = os.path.expanduser(os.environ.get("FTS5_MEMORY_DB")
                        or "~/.hermes/fts5_memory/memory.db")
GOLD = os.path.expanduser("~/.hermes/cache/memory-benchmark/questions.json")
NOISE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests",
                     "fixtures", "noise.json")

# Typische Nicht-Fragen aus dem Betrieb: Auftraege, Zustimmung, Folgeschritte.
AUFTRAEGE = [
    "leg los", "mach weiter", "ja bitte", "ok", "danke", "und dann?", "weiter",
    "starte den build", "zeig mir den diff", "nimm den letzten commit",
    "kannst du das nochmal", "mach v10", "stop", "nein", "ja",
]


def _terms(text):
    return [t for t in re.findall(r"[a-zA-Z0-9_.\-]{3,}", (text or "").lower())]


def _coverage(query, content):
    qt = set(_terms(query))
    if not qt:
        return 0.0
    ct = set(_terms(content))
    return len(qt & ct) / len(qt)


def _auc(pos, neg):
    """Anteil der Paare (pos, neg) mit pos > neg — 0.5 = kein Signal, 1.0 = perfekt."""
    if not pos or not neg:
        return 0.0
    s = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                s += 1.0
            elif p == n:
                s += 0.5
    return s / (len(pos) * len(neg))


def _quantile(werte, q):
    if not werte:
        return 0.0
    w = sorted(werte)
    i = min(len(w) - 1, max(0, int(round(q * (len(w) - 1)))))
    return w[i]


def _messe(store, queries):
    """Pro Query: bester Score (Gut) und beste Term-Coverage des Top-Treffers."""
    out = []
    for q in queries:
        hits = store.search(q, limit=4)
        if not hits:
            out.append((q, None, 0.0, 0))
            continue
        best = hits[0]
        gut = -float(best["score"])          # bm25 negativ -> positiv = besser
        out.append((q, gut, _coverage(q, best["content"]), len(hits)))
    return out


def _match(block, expected):
    b = " ".join((block or "").lower().split())
    return any(" ".join(e.lower().split()) in b for e in expected)


def budget_kurve(mod, store, gold):
    """Wie viel Budget braucht der Block wirklich? Quote je prefetchTokens-Wert."""
    pos = [g for g in gold if not g.get("negative") and g.get("expected")]
    print(f"\nBUDGET-KURVE (maxHits=4, {len(pos)} positive Fragen)")
    print("  tokens  snippet   quote   Zeichen/Turn  ~Tokens/Turn  misses")
    basis = None
    for tok, snip in ((200, 400), (250, 400), (300, 400), (350, 400), (400, 400),
                      (500, 400), (350, 300), (350, 250), (400, 300), (350, 500)):
        p = mod.Fts5MemoryProvider({
            "enabled": True, "prefetchTokens": tok, "maxHits": 4, "snippetChars": snip,
            "minScore": 0.0, "includeSources": "", "queryLog": False,
            "queryNormalize": True, "answerTypeBoost": True,
        })
        p._store = store
        treffer, misses, chars = 0, [], 0
        for g in pos:
            block = p.prefetch(g["question"])
            chars += len(block)
            if _match(block, g["expected"]):
                treffer += 1
            else:
                misses.append(g["id"])
        n = len(pos)
        quote = treffer / n * 100
        if tok == 400 and snip == 400:
            basis = chars / n
        print(f"  {tok:6d}  {snip:7d}  {quote:5.1f}%  {chars / n:12.0f}  {chars / n / 4:12.0f}  "
              f"{','.join(misses)}")
    if basis:
        print(f"  (Zeichen/Turn bei 400 = {basis:.0f}; kleinere Budgets sparen "
              f"{'direkt' if basis else ''} Kontext)")


def main():
    # R14-10: Der Docstring sagt "Keine Schreibvorgaenge", der Code oeffnete die
    # Produktions-DB aber RW (Schema-Init, Stempel, Checkpoint beim Schliessen). Jetzt
    # read-only und mit --db auf eine Kopie umlenkbar.
    import argparse
    ap = argparse.ArgumentParser(description="Gate-Messung (nur lesend)")
    ap.add_argument("--db", default=DB, help="Pfad zur DB (Standard: Produktions-DB, read-only)")
    args = ap.parse_args()
    # R21-24: Gold-Datei VOR dem Store pruefen und den Store in try/finally halten.
    # Vorher brach ein fehlendes questions.json mit FileNotFoundError ab und liess die
    # read-only-Verbindung offen (Exit 1 ohne erkennbare Ursache).
    if not os.path.exists(GOLD):
        print(f"Gold-Datei fehlt: {GOLD}", file=sys.stderr)
        return 2
    # R26-B11: Fehlende DB ergab OperationalError + Traceback mit Exit 1. Eine fehlende
    # Datei ist ein Aufruffehler (2), kein Messfehler.
    if not os.path.exists(os.path.expanduser(args.db)):
        print(f"DB fehlt: {args.db}", file=sys.stderr)
        return 2
    store = Store(args.db, read_only=True)
    try:
        return _lauf(store, args)
    finally:
        store.close()


def _lauf(store, args) -> int:
    gold = json.load(open(GOLD, encoding="utf-8"))["questions"]
    fragen = [g["question"] for g in gold]

    rausch = list(AUFTRAEGE)
    if os.path.exists(NOISE):
        for name, text in json.load(open(NOISE, encoding="utf-8")).items():
            rausch.append(text)

    g = _messe(store, fragen)
    r = _messe(store, rausch)

    print("=" * 78)
    print("V10 GATE-MESSUNG  (Korpus:", store.stats()["valid"], "gueltige Eintraege)")
    print("=" * 78)

    def zeile(label, rows):
        treffer = [x for x in rows if x[1] is not None]
        score = [x[1] for x in treffer]
        cov = [x[2] for x in treffer]
        print(f"\n{label}: n={len(rows)}, mit Treffern={len(treffer)}")
        for name, w in (("Score(Gut)", score), ("Coverage", cov)):
            print(f"  {name:11} p10={_quantile(w, .1):8.4f} p25={_quantile(w, .25):8.4f} "
                  f"p50={_quantile(w, .5):8.4f} p75={_quantile(w, .75):8.4f} "
                  f"p90={_quantile(w, .9):8.4f}")
        return score, cov

    gs, gc = zeile("GOLD-FRAGEN", g)
    rs, rc = zeile("RAUSCHEN", r)

    # Die 8 Gold-Fragen, die der Prefetch ohnehin nicht traegt, wuerden jede
    # Trennschaerfe-Aussage verzerren: sie haben keinen beitragenden Treffer.
    print(f"\nScore-AUC     {_auc(gs, rs):.3f}   (0.5 = kein Signal)")
    print(f"Coverage-AUC  {_auc(gc, rc):.3f}   (0.5 = kein Signal)")

    print("\nSchwellen-Analyse (Coverage des Top-Treffers >= S -> Block einblenden):")
    print("  S    Gold behalten   Rausch gegatet")
    for s in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        behalten = sum(1 for x in g if x[1] is not None and x[2] >= s)
        gegatet = sum(1 for x in r if x[1] is not None and x[2] < s)
        mit = sum(1 for x in r if x[1] is not None)
        print(f"  {s:.1f}   {behalten:3d}/{len(g):<3d}        {gegatet:3d}/{mit:<3d}")

    # Redundanz: steht der Top-Treffer schon im always-on-Block?
    import importlib.util
    always_on = ""
    try:
        spec = importlib.util.spec_from_file_location(
            "fts5mod", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                    "__init__.py"))
        if spec is None or spec.loader is None:
            raise ImportError("Provider-Modul nicht ladbar")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["fts5mod"] = mod
        spec.loader.exec_module(mod)
        budget_kurve(mod, store, gold)
        # R14-10: der Provider oeffnete mit {"queryLog": False} einen zweiten Store auf
        # DEFAULT_DB (RW) und schloss ihn nie. Jetzt auf dieselbe DB, read-only, und
        # danach sauber heruntergefahren.
        provider = mod.Fts5MemoryProvider({"dbPath": args.db, "queryLog": False,
                                           "readOnly": True})
        try:
            always_on = (provider.system_prompt_block() or "").lower()
        finally:
            provider.shutdown()
    except Exception as exc:                       # pragma: no cover
        print(f"\n(always-on nicht ladbar: {exc})")

    if always_on:
        treffer = [x for x in g if x[1] is not None]
        drin = 0
        for q, *_rest in treffer:
            hits = store.search(q, limit=1)
            if not hits:
                continue
            kern = " ".join(_terms(hits[0]["content"]))[:120]
            if kern and kern in " ".join(_terms(always_on)):
                drin += 1
        print(f"\nRedundanz: {drin}/{len(treffer)} Top-Treffer stehen wortgleich im always-on")

    # Entscheidungszeile, auf die das Plan-Gate prueft.
    bester_schnitt = _auc(gc, rc)
    print("\nTRENNSCHAERFE: Coverage-AUC=%.3f Score-AUC=%.3f -> %s"
          % (bester_schnitt, _auc(gs, rs),
             "Gate ueber Score/Coverage TRAGFAEHIG" if bester_schnitt >= 0.70
             else "Score/Coverage trennen NICHT — Gate muss auf Prompt-Typ oder Redundanz"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
