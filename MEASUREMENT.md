# Messung agentiker-fts5-memory

> Zwei Suiten: das **kuratierte Set** (45 Fragen, unten) und das **erweiterte Set**
> (88 Fragen, `tests/fixtures/questions-extended.json`, ab 0.1.6). Die Zahlen zu den
> 45 Fragen sind der Stand 0.1.4/0.1.5 und bleiben als Verlauf stehen.
> Bei 88 Fragen ist eine Frage 1,14 pp — Entscheidungen brauchen deshalb den
> Bootstrap-Vergleich, nicht den Prozentpunkt.

## Plugin-Ökonomie — Log-Origins im Prefetch (0.1.71, 2026-12-30)

Replay 40 echter Prefetch-Queries (DB-Kopie, 34.964 Eintraege): 198 Top-5-Treffer, davon
skills 131, session: 33, delegation:/plan_follow/ 20, memories 4, tool 1 — 53/198 = 27 %
Log-Rauschen; eine Pfad-Query lieferte 5/5 session-Treffer.

| Suite | alt (leer) | neu (Default exclude) | Misses |
|---|---|---|---|
| 45er | 97,8 % | 97,8 % | K07 (beide) |
| 88er | 92,0 % | 92,0 % | K07 U12 F17 F18 F21 F22 F27 (beide) |

Live-Replay (gleiche 40 Queries): 20/40 Bloecke aendern sich; Blockgroesse 1.125 → 1.142 chars
avg (gefilterte Slots fuellen sich mit echten Treffern), Log-Origin-Anteil Top-5 53/200 → 0.
Default: `prefetchExcludeOrigins = "session:,delegation:,plan_follow/"`; Tool-Suche ungefiltert.

## Plugin-Ökonomie — Eager-Tool-Fläche (0.1.70, 2026-12-30)

Messung am letzten Tool-Prompt (system_prompts rowid 686, 40 Tools, 77.127 chars ≈ 19.281 Tok):

| Tool | Tok/Turn | Calls 30d | Kosten-Nutzen |
|---|---|---|---|
| fts5_memory_search | 203,2 | 109 | Hauptpfad |
| fts5_memory_add | 152,5 | 67 | |
| fts5_memory_context | 136,2 | 5 | |
| fts5_memory_list | 115,5 | 3 | |
| fts5_memory_pending | 106,8 | 0 | tote Flaeche ohne Gate |
| fts5_memory_doctor | 75,2 | 8 | |
| fts5_memory_forget | 60,2 | 6 | |
| fts5_memory_stats | 53,2 | 28 | |
| **Summe eager** | **903** | 224 | 4,7 % des Tool-Prompts |

- Root-Cause Eager: `agent/memory_manager_tools.py::inject_memory_provider_tools` haengt
  die Provider-Schemas direkt an `agent.tools`; Gate ist nur das Toolset `memory`, kein
  `tool_search`-Deferral (Plugin-Tools werden deferrt, Provider-Tools nicht).
- Prefetch-Block daneben: 1.215 chars ≈ 304 Tok (26/26 Calls seit 12-28 liefern einen Block,
  Budget 350 = Cap 1.368 chars); `system_prompt_block` 167 chars ≈ 42 Tok.
- Entscheidung 0.1.70: `fts5_memory_pending` nur bei aktivem `memory.write_approval` im
  Schema (−106,8 Tok/Turn, kein Verhaltens-Diff bei aktivem Gate).

## Welle B — Such-Dedupe (0.1.69, 2026-12-28)

Befund (DB-Kopie 34.311 Eintraege, 88er-Bench):
- `search()` dedupliziert textidentische Treffer seit R26-B7 (normalisierter content,
  `gesehen_text`, store.py:3346-3368), vor dem limit-Schnitt.
- 88 Queries: alle liefern 5 Treffer, 0 Duplikatzeilen im Pool (pool_cap 24).
- Bestand: 44 Gruppen (178 Zeilen, 134 extra), 19.203 Bytes extra von 15.761.595 Bytes
  content (0,12 %); scout 19 Gruppen, skills 15, memory-tool/'' 5, session/delegation 5.
- Ein Index-Eingriff (Zeilen loeschen) spart nichts Messbares und wuerde den
  skill-Filter-Recall gefaehrden → verworfen. Neu nur Regressionstests (test_store.py).

## Welle B — Follow-up-Whitelist (0.1.68, 2026-12-26)

Anlass: Welle-B-Audit — kurze Bestaetigungen wie „hab ich gemacht“ (15 Zeichen, hits=5,
best_score -12.0) und „ja mach den plan“ liefen als normaler Prefetch durch.

Replay `query_log` (DB-Kopie, 1177 Zeilen channel prefetch/prefetch+norm, 30 Tage):

| Stand | gated Zeilen | Anteil | marginal |
|---|---|---|---|
| alte Liste (27 Woerter) | 258 | 21,9 % | — |
| erweiterte Liste (+52 Woerter) | 286 | 24,3 % | +28 Zeilen / 26 distinct |

Alle 26 marginal neu geskippten Queries haben negativen `best_score` (-5,9 bis -12,9),
keine Inhaltsfrage darunter. Negativ-Tests unveraendert negativ („wie gehts weiter?“,
„Port 3002“, „mach code intel commit“, „ja aber wo steht der port“).
Wörter mit Ziffern (v11, p3, 15) bleiben aussen vor — Tokens mit Ziffern blockieren weiter.

## Welle A — 5 Treffer bei 250 Zeichen (0.1.67, 2026-12-24)

Anlass: Welle-A-Audit vom 24.12. — `maxHits` 4 → 5 bei `snippetChars` 250 und
unveraendert `prefetchTokens` 350. Messung auf DB-Kopie (34.311 Eintraege, Schema v7),
paariger Bootstrap (4000 Resamples), `tests/bench.py` + eigenes Skript
(`t3_bench_bootstrap.py`).

| Set | Config | Quote | Misses | Diff zur Basis (CI95) |
|---|---|---|---|---|
| 45er | 4×250 (alt) | 95,6 % (43/45) | K07, C01 | — |
| 45er | 5×250 | 97,8 % (44/45) | K07 | +1 (C01) [+0, +3] |
| 45er | 6×250 | 97,8 % (44/45) | K07 | +1 (C01) |
| 88er | 4×250 (alt) | 89,8 % (79/88) | K07 C01 U12 F16 F17 F18 F21 F22 F27 | — |
| 88er | 5×250 | 92,0 % (81/88) | K07 U12 F17 F18 F21 F22 F27 | +2 (C01, F16) [+0, +5] |
| 88er | 6×250 | 92,0 % (81/88) | wie 5×250 | +2 |

- Blockgroesse im 350-Token-Budget (Cap 1.400 Zeichen): 5×250 avg 1.208 / max 1.380;
  6×250 avg 1.260 / max 1.383.
- CI schliesst 0 ein (kleine n, paarig) — befuerwortet, nicht bewiesen; beide Suiten
  zeigen denselben Gewinn ohne Verlust. Entscheidung: `maxHits` 5, `snippetChars` 250
  bleibt. 6×250 verworfen (gleiche Quote, mehr Zeichen).
- 0.1.67 gehoert in denselben Zweig wie 0.1.66; 0.1.66 (query_log `chars_in`/`skip_reason`
  + Skip-Zeilen) aendert am Ranking nichts.

## Erweiterte Messbasis (0.1.6, 2026-11-21)

88 Fragen (45 kuratiert + 44 einzeln geprüft, 5 negativ), Store 21.090 Einträge,
Budget 400 Tokens / 4 Treffer / 400 Zeichen Snippet.

| Metrik | Wert |
|---|---|
| `fts5_topk` (K=4) | 89,8 % |
| `fts5_prefetch` (K=4) | **87,5 %** (nach Antworttyp-Regel; vorher 85,2 %) |
| `always_on` allein | 19,3 % (8.763 Zeichen ≈ 2.190 Tokens) |
| `both` | 90,9 % |
| Latenz prefetch | 5,89 ms |

Offene Misses (11): U03, U08, K03, K07, C01, U12, U18, F17, F18, F20, F27 —
überwiegend Chunks, in denen das Wort der Frage fehlt (`unit`, `dokumentiert`), plus die
zwei semantischen Fälle (K03 Regel vs. Befehl, K07 „Aufwandsgrenze" vs. „2 Minuten").

### Varianten (alle nicht signifikant, Bootstrap 95 %-CI schließt 0 ein)

| Variante | Quote | ±Fragen | CI |
|---|---|---|---|
| 4×400 (Baseline) | 85,2 % | — | — |
| 4×500 | 85,2 % | ±0 | — |
| 4×600 | 85,2 % | ±0 (Block kürzer: 1.352 Zeichen) | — |
| 5×400 | 85,2 % | ±0 | — |
| 6×350 | 86,4 % | +1 (P07−, F17+, F20+) | [−2,3, +4,5] |
| 3×600 | 84,1 % | −1 | — |
| Unit-Boost (nur systemd) | 86,4 % | +1 (U07+, U15−) | [−2,3, +5,7] |
| Antworttyp-Filter Port+Unit | 87,5 % | +2 (U07+, U16+), kein Verlust | [−6,0, +0,0] |

Entscheidung: nur der Antworttyp-Filter wurde Default — mechanisch begründet, gewinnt nur,
kostet 0 Tokens, mit Fallback auf die bm25-Reihenfolge. `snippetChars` bleibt 400.

### Fehlalarme bei Negativfragen

Alle 5 Negativfragen erzeugen einen Block, mit und ohne Antworttyp-Filter. Ihre besten
bm25-Scores liegen mit −14,6 bis −25,2 im Bereich echter Treffer (die Begriffe stehen im
Bestand, nur die Antwort nicht). Ein Score-Schwellwert kann das prinzipiell nicht trennen;
eine relative Schwelle (best/1,3…5,0) und die absolute Schwelle (bis 14) haben es gemessen
nicht verbessert. Option bleibt eine Instruktion im Block („nur antworten, wenn der Fakt
wörtlich passt") — deren Wirkung ist nur end-to-end messbar, nicht per Block-Recall.

---

## Kuratiertes Set (45 Fragen) — Stand 0.1.4/0.1.5, historisch

Suite: 45 Fakten-Fragen (`~/.hermes/cache/memory-benchmark/questions.json`, Phase P0),
40 bewertbar + 5 Negativ-Fragen. Rubric: `evaluate.py` (exact match auf expected-Strings).

Messbarer Aufruf (kein ad hoc mehr): `python3 tests/bench.py`

```
python3 tests/bench.py                               # Tabelle K=4,6,10
python3 tests/bench.py --k 4 --variants "6x300,4x400" # Prefetch-Konfigurationen vergleichen
python3 tests/bench.py --k 4 --assert-min 86         # als Regressionsschwelle
```

## Aufbau

- Store: `~/.hermes/fts5_memory/memory.db`, 21.438 Einträge / 22 MB
- Quellen: MEMORY.md (5 Blöcke), USER.md (9), SKILL.md (4.415), references/*.md (17.015)
- Chunkung: 800 Zeichen, Markdown an `##`-Überschriften, Überschrift bleibt als Präfix
- Suche: AND-Pool **und** OR-Pool werden beide voll ausgeschöpft, dedupliziert und nach
  (Priorität, bm25) gemischt — AND-Treffer zuerst
- Query: lowercase, Stoppwörter entfernt, Komposita an `-_. /:` zerlegt, Präfix-Terme,
  deutsche Umschrift wird auf die Index-Konvention gefaltet (`ae → a`, weil der Index mit
  `remove_diacritics 2` läuft und „Pläne" als `plane` speichert)

## Vier Messgrößen (K=4, Budget 400 Tokens)

| Messgröße | Quote | Bedeutung |
|---|---|---|
| `fts5_topk` | 88,9 % (40/45) | Top-4-Chunks **vollständig** — Obergrenze des Retriebals |
| `fts5_prefetch` | **86,7 % (39/45)** | der Block, den das Modell wirklich sieht (Snippet + Budget) |
| `always_on` | 35,6 % (16/45) | MEMORY.md + USER.md allein, 2.164 Tok/Turn |
| `both` | 93,3 % (42/45) | prefetch-Block + always-on |

Latenz prefetch: 7,2 ms Mittel. Blockgröße: 1.357 Zeichen Mittel, 1.614 Maximum (Budget 400
Tokens = 1.600 Zeichen greift hart).

## Was sich geändert hat (und warum)

Ausgangslage war **75,6 %** im prefetch-Block, nicht 90 %. Die alte 90-%-Zahl aus der
Phase-C-Abnahme galt für Top-4-**Rohchunks**; der Block hatte drei Verlustquellen:

| Ursache | Fälle | Fix |
|---|---|---|
| Snippet war ein Kopf-Abschnitt: stand der Port/Unit-Name ab Zeichen 300 im Chunk, fehlte er im Block | P01, F07, F08, U04, C01, P07 | `_snippet()` gleitet mit einem Fenster über den Chunk und nimmt die term-dichteste Stelle |
| `search()` brach nach dem AND-Pool ab, sobald genug Treffer da waren | Ranking | beide Pools ausschöpfen (`pool_cap = max(limit*3, 24)`), dann mischen |
| Frage schreibt `Plaene`, Index speichert `plane` | F10 | Umlaut-Faltung der Query-Terme (nur zusätzlich, nie als Ersatz) |

Verworfen, weil gemessen ohne Gewinn:

- **Atomare Bezeichner-Einträge** (Units, Pfade, Ports als eigene Kurz-Einträge): 12.036
  zusätzliche Einträge, +5 MB, Quote unverändert 86,7 % — wieder ausgebaut.
- **Kopf + Fenster kombiniert**: 84,4 % bei 400 Zeichen, zusätzlich kippten zwei
  Negativ-Fragen (N01, N03) in Scheinantworten.
- **Kleineres Snippet, mehr Treffer** (6×300, 5×330): 82,2 %.

## Die verbleibenden sechs Lücken

| ID | Frage | Ursache |
|---|---|---|
| U03 | systemd-Unit des lokalen uncensored Modells | Chunk mit `llama-uncensored.service` ist nicht in Top-4; das Fenster zeigt das dichtere „Profil unfiltered"-Chunk |
| U07 | systemd-Unit des Storefront-Prozesses | dito (`storefront.service` rankt nicht) |
| U08 | systemd-Unit für Dovecot/IMAP | `dovecot.service` steht in einem anderen Abschnitt als die rankenden Dovecot-Überschriften |
| K03 | Ist `git push --no-verify` erlaubt? | Chunks mit dem *Befehl* ranken, nicht der Chunk mit der *Regel* („NIEMALS") |
| K07 | Ab welcher Aufwandsgrenze ein Plan? | Frage enthält keines der Antwortwörter („2 Minuten") — semantisch, nicht lexikalisch |
| N05 | IP des Backup-Servers in Falkenstein | Negativ-Frage, aber der Block enthält Rauschen → wird als Scheinantwort gezählt |

Alle sechs sind die Grenze lexikalischer Suche: drei Bezeichner-Ranking-Fälle, zwei
semantische, ein Rauschfall. `fts5_memory_search` mit anders formulierter Query (z. B.
„dovecot service unit") findet sie.

## Budget-Kurve (Was kostet mehr Kontext?)

| Budget | Block Ø | Quote |
|---|---|---|
| 400 Tok / 4 Hits | 1.357 Zeichen | 86,7 % |
| 600 Tok / 6 Hits | 2.123 Zeichen | 88,9 % |
| 800 Tok / 8 Hits | 2.853 Zeichen | 91,1 % |
| 1000 Tok / 10 Hits | 3.590 Zeichen | 93,3 % |

Für +4,6 Prozentpunkte bräuchte es 600 zusätzliche Tokens pro Turn. Der always-on-Block
kostet 2.164 Tokens und liefert allein nur 35,6 % — er ist als **Kontext** teuer, als
**Rückfall** aber der Grund, warum die Kombination bei 93,3 % liegt. Deshalb bleibt er.

## Entscheidung

Defaults: `prefetchTokens: 400`, `maxHits: 4`, `snippetChars: 400`.
Regressionsschwelle für `verify.sh`/CI: **`bench.py --k 4 --assert-min 86`**.
