# Bug-Hunt Runde 18 — agentiker-fts5-memory 0.1.44

Datum: 2026-12-03 · Commit-Basis: `5ed43dd` (Runde 17) · bughunt-Session: `f727978c-d27`

## Vorgehen

- **Baseline:** Testsuite grün (623 Tests), `ruff check` sauber, Coverage-Gate 90 % unberührt.
- **Diff-first:** `git show 5ed43dd -- store.py __init__.py` (R17-Fixwelle, +357 Zeilen) ist die
  jüngste ungeprüfte Fläche; jede Änderung wurde gegen ihren Zweck geprüft, nicht als Ganzes.
- **Drei parallele Tiefenanalysen** (Schreibpfade/Transaktionen, Provider/Tool/Config,
  Mutationstests + Produktionsdaten) plus eigene dynamische Proben gegen tmp-DBs.
- Alle Befunde sind gemessen, nicht gelesen. Reproduktionen unter
  `~/.hermes/cache/scratch/r18/` (`proben2.py`, `proben_lock2.py`, `repro_fund1.py`, `s1/`, `s2/`, `s3/`).
- Produktions-DB nur `mode=ro` + `backup()`, kein Schreibzugriff. Repo unverändert.

**Ergebnis: 22 Befunde — 0×P0, 1×P1 (Testlücke), 8×P2, 9×P3, 4×INFO/P4.**

## Befunde

| Nr | Sev | Datei:Zeile | Befund | Messung |
|----|-----|-------------|--------|---------|
| R18-01 | **P1** | store.py:1378 | **Testlücke:** `add_many`-Rollback ungetestet. Mutant ohne `conn.rollback()` überlebt die komplette Suite; ein Fehler in der Transaktion ließe `in_transaction=True` zurück — dieselbe BUSY_SNAPSHOT-Blockade wie R17-07, nur über `add_many`. Code ist korrekt, der Schutz ist nur nicht abgesichert. | Mutant S25, 0 Tests rot |
| R18-02 | **P2** | __init__.py:1136 | `includeSources` als YAML-Liste wird per `str()` zu `"['skill', 'memory']"`; der Filter splittet an `,` und trifft nie → **0 Treffer, dauerhaft leeres prefetch, keine Warnung**. Gleiches `str()` im Writer (speichert kaputte Config mit 200). | 77/142 Zeichen bei `skill`/`skill,memory`, **0** bei Liste |
| R18-03 | P3 | __init__.py:358 | `bool` ist `int`: `prefetchTokens: true` → 1, `minScore: true` → 1.0. `_ganzzahl` weist bool ab, `_zahl` nicht. R17-01-Klasse offen. | `_load_settings` → 1 / 1.0 |
| R18-04 | **P2** | store.py:1333 | `add()`-Reaktivierung: Test schließt die Zeile ohne Zeiger, der `superseded_by=0`-Zweig ist damit ungetestet. Real behält eine reaktivierte Zeile ihren alten Zeiger → „gültig, aber als abgelöst markiert". | Mutant S20 überlebt |
| R18-05 | **P2** | store.py:1243 | Sammeltopf-Ausnahme (`tool`, `memory-tool`) nur innerhalb EINES Aufrufs getestet. Realistisch beginnt jeder `add_many`-Aufruf bei Position 0 — zwei Aufrufe auf `origin=tool` müssten beide schreiben. Ungetestet. | Mutant S15 überlebt |
| R18-06 | **P2** | store.py:1248 | **Regression aus R17:** `add_many` verwirft einen NEUEN Chunk, dessen Zielposition ein Chunk **desselben Batches** durch Verschieben frei macht. `belegt_cache` wird nur aus dem DB-Vorzustand gebaut (1248-1252) und nicht fortgeschrieben. Gemessen: `[A@0]` + `add_many([C,A])` → **C fehlt, A@1, Pos 0 leer, Rückgabe 0**. 6/6 Sweep-Fälle „Dokument wächst oben" verlieren beim ersten Lauf; der zweite Lauf repariert, `replace_origins` ist korrekt. | `repro_fund1.py` |
| R18-07 | P3 | store.py:1359 | Skip-Abfrage läuft **vor** `BEGIN IMMEDIATE` (1372): TOCTOU zwischen Entscheidung und Schreibsperre. Zwei Prozesse können zwei verschiedene Hashes auf dieselbe Position schreiben — genau die Doppelbelegung, die R17-08 verhindern soll. | Codebeweis, kein Repro (Race) |
| R18-08 | P3 | store.py:1188 | `_rows_for` zählt Positionen über die **gesamte** items-Liste. `add_many([dok1, dok2, dok1])` → dok1 bekommt 0 und 2, dok2 bekommt 1. `neighbors()`/Skip rechnen falsch. Standard-Importer (`replace_origins`, pro Origin) nicht betroffen. | `proben2.json` |
| R18-09 | P3 | store.py:1255 | Reine **Umsortierung** eines Dokuments (gleiche Chunks, andere Reihenfolge) wird komplett verworfen: an jeder Zielposition steht ein anderer Hash → alle Zeilen „Konflikt", Rückgabe 0, alte Reihenfolge bleibt. Inhalt bleibt suchbar, `neighbors()` dauerhaft falsch. | Rückgabe 0, M0@0/M1@1 |
| R18-10 | **P2** | store.py:443 | **Retry verdreifacht die Blockade:** 45-s-Fremdsperre → `add()` blockiert **31,5 s** (3 × 10 s busy_timeout + 1,5 s Pausen) vor `database is locked`. Vorher 10 s. Danach sofort schreibfähig (R17-07 wirkt, 0,0 s). 12-s-Sperre → Erfolg nach 12,0 s. | `proben_lock2.py` |
| R18-11 | P3 | store.py:438 | IO-Zweig des Dekorators ruft die Methode inline erneut und bricht ab: wirft der Wiederholungsaufruf eine Sperre, propagiert sie roh (kein Reset, kein Retry). | Versuch 1 `disk I/O error`, Versuch 2 `database is locked` → Ausnahme |
| R18-12 | P3 | __init__.py:389 | **Env-Overrides umgehen alle Grenzen:** `FTS5_MEMORY_TOKENS=-5` → prefetch dauerhaft `""` ohne Banner/Log; `MAX_HITS=999999` → Pool ~8 Mio; `FTS5_MEMORY_DB=relativ.db` → DB im CWD. | `s2/probe1.json` |
| R18-13 | P3 | __init__.py:818 | `dbPath`-Writer akzeptiert Verzeichnisse (`/tmp`, `/`) und `:memory:` (200) → danach jeder Turn „GEDÆCHTNIS AUSGEFALLEN". Loader/Env prüfen nur `isinstance(str)`: relativ, Verzeichnis, Leerzeichen. | `s2/probe1/2.json` |
| R18-14 | **P2** | tests/ | **Testlücken der Fixwelle:** Mutationstest 52 Mutanten, Kill-Quote **65,4 %** (34/52), 15 echte Löcher (S13, S15, S20, S23, S25, S29, S30, S02/S07/S08, I01-I03, I11, I16). Mit 10 vorgeschlagenen Tests (gegengeprüft rot) erreichbar: **94,2 %**. `minScore=nan` fällt durch jede Grenzprüfung (`nan < min` und `nan > max` sind False) und würde gespeichert. | `s3/findings.md`, `results.json` |
| R18-15 | **P2** | (Daten) | **Altzeiger:** 426 `superseded_by`-Zeiger, 0 tot, 0 Zyklen. **48 zeigen auf andere Position** — alle vor dem R17-Commit entstanden (R17-Report: 36 = Datenwachstum). In 48/48 existiert an der eigenen Position eine gültige Zeile. 1 Kette endet auf geschlossener Zeile (91848 → 92210). Reparatur per einmaligem Re-Link gefahrlos, bewusst nicht ausgeführt. | `s3/prod_copy.db` |
| R18-16 | **P2** | store.py:1370 | `if conn.in_transaction: conn.commit()` committet **fremde** Aufrufer-Transaktion; ein späteres `rollback()` des Aufrufers kann das nicht zurücknehmen. Pre-existing, in-Repo nicht verschachtelt → latent. Ungetestet (S23). | `s1/repro/repro3`, `repro6` |
| R18-17 | **P2** | store.py:72/453 | Backoff nirgends geprüft: `WRITE_RETRY_DELAY` und die Multiplikation überleben als Mutanten; die `geschwind`-Fixture ersetzt auch die Argumente. | S02/S07/S08 |
| R18-18 | P3 | __init__.py:1380 | `_banner` misst nur den Rahmen. Kurzform ist selbst zu groß: 43 Zeichen (SUCHINDEX) / 50 (GEDÆCHTNIS) → bei `prefetchTokens=10` real 50 bei Budget 40. | `proben2.json` |
| R18-19 | P3 | store.py:1259 | Vergleich gegen `r[6]` (content) statt `r[-1]` (hash) überlebt: Fall „derselbe Chunk, gleiche Position, neuer scope" fehlt (kein Konflikt, sondern Update). | S13 |
| R18-20 | P3 | store.py:1495 | R16-16-Guard (`if bestand[h][0] in neue_pos`) ist ungetestet: der bestehende Test hat im dritten Lauf `weg == ∅`, der Zweig läuft nie. | S29/S30 |
| R18-21 | P3 | __init__.py:854 | `_zahl` ohne `isfinite`: `minScore=nan` wird gespeichert (Recall still aus). Dazu `_int_arg` nur gegen Python-`float` (`"2.9"` → 2, `Decimal`/`np.float32` still), `10**400` endet in einer SQLite-Meldung, unhashbarer `tool_name` wirft TypeError vor dem try, Out-of-range → Default statt Klemmen (`toolMaxChars:100` → 6000). | `s3` I11/I16, `s2` 18B-08/09/10 |
| R18-22 | INFO | store.py:1253 | Tote Zweige: `entries.position` ist `NOT NULL DEFAULT 0`, Produktion hat 0 NULLs. Die `is None`-Pfade sind unerreichbar, der Docstring („add() schreibt NULL") ist falsch. | `s3` Abschnitt 4 |

## Widerlegt (gemessen, in Ordnung)

- **`_transaktion_zuruecksetzen` ist kein No-op** — `_local.conn` existiert, offene TX wird
  `True → False` zurückgesetzt. R17-07 wirkt; nach 45-s-Lock ist der Store sofort schreibfähig.
- **Retry führt keine Schreibmethode doppelt aus** — `add`/`add_many`/`replace_origins` sind
  transaktional bzw. Hash-Upsert; Lock nach dem Schreiben → genau 1 Zeile.
- **`replace_origins`-Zyklus `[A,B] → [C,D] → [A,B]`** verlinkt korrekt (C→A, D→B).
- **4096 Dreischritt-Folgen** ohne Bruch von INV-A (≤1 gültig je Position), INV-B (offene Zeile
  hat Zeiger 0), INV-C (kein Zeiger ins Leere).
- **Produktionsdaten:** 0 Doppelbelegungen bei Dokument-Origins (86 Dup-Gruppen nur in
  `session:`/`delegation:` — dort erlaubt). Der R17-Fix hält.
- **`add()`-Duplikat** hinterlässt keine offene Transaktion.
- **`_banner`-Rahmenrechnung** exakt (Budget 100 → 100 Zeichen), kein halbes UTF-8, nicht injizierbar.
- **`_ganzzahl`** hält den 400-Vertrag (`'2.9'`, `inf`, `nan`, `10**400`, `{}` → ValueError).
- **`write_config_fields`** verliert keine fremden Keys und leakt keine `${ENV}`-Secrets.
- **Tool-Fuzzing:** 86 Aufrufe, 85 sauberes JSON, kein Hänger (max 21 ms), Riesen-Zahlen geklemmt.

## Fixplan (Vorschlag, nach Freigabe)

**Welle 1 — Datenrichtigkeit im Batch-Pfad (P2):** R18-06 (Zielbelegung des Batches simulieren),
R18-09 (Move eines offenen Hashes als Verschiebung statt Konflikt), R18-07 (Skip in die
IMMEDIATE-Transaktion), R18-08 (Position je Origin oder API auf einen Origin begrenzen).

**Welle 2 — Turn-Latenz und Robustheit:** R18-10 (Gesamtbudget/Deadline statt 3 voller
Timeouts, zielwert ~12 s), R18-11 (`continue` statt inline-Retry im IO-Zweig), R18-16
(SAVEPOINT statt Voll-Commit bei fremder Transaktion).

**Welle 3 — Config-Klasse schließen:** R18-02 (Liste → Komma-String, Warnung bei kaputtem
Token), R18-03 + R18-21 (`bool`/`nan`/`isfinite` einheitlich, `_int_arg` über `numbers.Real`,
Klemmen statt Default), R18-12 + R18-13 (gemeinsame `_pruefe_dbpfad`/`_grenzen` für Loader,
Env und Writer), R18-18 (Kurzform messen oder Schema-Minimum auf 13 Tokens).

**Welle 4 — Tests und Daten:** R18-01/04/05/14/17/19/20 (die 10 verifizierten Tests aus
`s3/test_r18_proposals.py` übernehmen → Kill-Quote 94 %), R18-15 (einmaliges Re-Link der 48
Altzeiger), R18-22 (tote Zweige + Docstring).

Offen aus R17 (nicht neu bewertet): R17-11 (kalter Reindex), R17-12 (hermes_home ignoriert —
im CHANGELOG als bewusst offen deklariert), R17-13.

## Fixstand 0.1.45 (2026-12-03)

Gefahren wurde Welle 1 (Batch-Pfad) und Welle 2 (Latenz/Robustheit); Welle 3 (Config-Klasse)
und Welle 4 (Datenreparatur) stehen.

| Befund | Status | Nachweis |
|--------|--------|----------|
| R18-06 add_many Batch-Verlust | **gefixt** | Sweep 6/6 → 0/6; `test_batch_move_verliert_keinen_neuen_chunk` |
| R18-09 Umsortierung verworfen | **gefixt** | `[M0,M1]` → `[M1,M0]`; `test_reine_umsortierung_wird_geschrieben` |
| R18-07 Skip vor BEGIN IMMEDIATE | **gefixt** | Abfrage in der Transaktion; `add_many` |
| R18-08 Positionen über alle Origins | **gefixt** | dok1 0/1, dok2 0; `test_positionen_zaehlen_je_origin` |
| R18-16 Fremd-Commit | **gefixt** | SAVEPOINT, Rollback des Aufrufers nimmt den Batch mit |
| R18-10 Retry 31,5 s | **gefixt** | 45-s-Sperre: 31,5 s → **15,5 s**, danach 0,0 s schreibfähig |
| R18-11 IO-Zweig ohne Klassifikation | **gefixt** | IO→Sperre wird wiederholt (3 Aufrufe), zweiter IO-Fehler propagiert |
| R18-01 add_many-Rollback ungetestet | **Test ergänzt** | `test_add_many_fehler_laesst_keine_offene_transaktion` |

## Fixstand 0.1.46 (2026-12-03)

Welle 3 (Config-Klasse) und Welle 4 (Tests, Altzeiger, tote Zweige) sind gefahren.

| Befund | Status | Nachweis |
|--------|--------|----------|
| R18-02 includeSources-Liste | **gefixt** | Liste → `skill,memory`; kaputter Altbestand heilt im Filter (prefetch liefert wieder) |
| R18-03 bool als Zahl | **gefixt** | Loader + `_zahl` weisen bool ab |
| R18-12 Env ohne Grenzen | **gefixt** | `TOKENS=-5/999999`, `MAX_HITS=999999` → Default |
| R18-13 dbPath | **gefixt** | Verzeichnis/relativ/`:memory:` → 400 bzw. Default |
| R18-18 Banner-Kurzform | **gefixt** | 0 = aus, Kurzform gekürzt, Budget in beiden Zweigen gehalten |
| R18-21 `_int_arg`/`_zahl` | **gefixt** | Decimal, 10**400, unhashbarer Name, bool |
| R18-22 tote Zweige | **entfernt** | position NOT NULL belegt per Test |
| R18-14 Testlücken | **10 Tests übernommen** | `tests/test_r18_proposals.py` (Kill-Quote 94,2 %) |
| R18-15 Altzeiger | **48 repariert** | `tools/relink_superseded.py` (Backup + Dry-Run + Kontrolle). Datenlage: 48 fremde Position, 0 tot, **183 Kettenenden** auf geschlossene Zeilen — als R18-15b dokumentiert, bewusst nicht umgeschrieben (Re-Link wuerde Zwischenglieder ueberspringen; nur mit `--ketten`) |

Offen: R18-04/05/17/19/20 (in den übernommenen Tests adressiert, sofern dort abgedeckt),
R18-21-Rest (Out-of-range bleibt bewusst Default + Warnung, R17-01-Regel).
