# Bug-Hunt Report: /home/jo/.hermes/plugins/fts5_memory — Runde 5

- **Session:** `b05c0418-d40`
- **Scope:** comprehensive (Plugin 0.1.13, HEAD `ad7e2fc`)
- **Datum:** 2026-11-22
- **Findings:** 20 (1× P1, 7× P2, 12× P3) + 20 geprüfte und verworfene Verdachtsfälle
- **Baseline:** 249 Tests grün, Coverage 97,86 %, Ruff sauber, Recall (`bench.py --k 4`) 86,7 % unverändert

## Kurzfassung

Runde 4 hat die Ressourcen (FDs, Races) beruhigt. Runde 5 sitzt an den **Rändern**: dort, wo das
Plugin mit seiner Umgebung einen Vertrag eingeht und ihn nicht einhält.

Drei Muster wiederholen sich:

1. **Pfad-Annahmen.** `dbPath` wird nicht expandiert, der Importer leitet die Quellen aus
   `HERMES_HOME` ab, die DB aber nicht, und `--dry-run` schreibt. Alle drei führen dazu, dass
   Daten an einer Stelle liegen, an der niemand sie erwartet.
2. **Prüfungen am falschen Objekt.** Das Secret-Gate liest den Arbeitsbaum statt den Index (P1),
   `staged_files()` macht bei git-Fehlern alle Gates still aus, und `actions`/`limit`-Filter
   greifen nach der Begrenzung statt davor (Recall leer trotz Treffer).
3. **Stille Ausfälle.** Ein ungeschützter `rebuild` macht den Store unbenutzbar (read-only/Lock),
   ein gescheiterter Init schreibt den „sauber beendet"-Stempel, und eine erfolgreiche Suche löscht
   den Index-Alarm. Zusammen: das Gedächtnis kann leer sein, ohne dass irgendwo etwas steht.

Der Kern (Chunker, Snippet, Suche, Transaktionen, Idempotenz) ist sauber: 0 Zeichenverlust, 0
Wortverluste im Snippet-Sweep, 0 Exceptions im Tool-Fuzzing (7 Tools × 23 Müll-Fälle), 0 Treffer für
SQL-Interpolation/`eval`/`subprocess`, und der Importer ist auf Zeilenebene bei 100 % Coverage
nachweislich idempotent.

## Fix-Plan

| # | Sev | Fundort | Fix | Verify |
|---|-----|---------|-----|--------|
| R5-1 | P1 | `.githooks/pre-commit:51-66` | `check_secrets`/`check_conflicts`/Syntax-Check lesen den **Index** (`git show :pfad`) statt `path.read_text()`; gelöschte Dateien überspringen | Token stagen, Arbeitsbaum bereinigen, Hook → Exit 1 |
| R5-2 | P2 | `store.py:816` | `rebuild` in `try/except sqlite3.Error`; bei Fehler `ok=False`, `detail="rebuild fehlgeschlagen: …"`, `last_error="SUCHINDEX: …"`, kein `raise`. Zusätzlich `readonly`/`locked` nicht als Korruption setzen | DB 444 + Index gedroppt → `Store()` öffnet, `system_prompt_block()` nennt SUCHINDEX, `search` = `[]` |
| R5-3 | P2 | `__init__.py:541` | Quellenfilter an `search()` durchreichen (`include_sources`) oder bei aktivem Filter `limit` vervielfachen und erst **nach** dem Filtern auf `maxHits` schneiden | 4×memory + 3×skill, `maxHits=4`, `includeSources="skill"` → prefetch nicht leer |
| R5-4 | P2 | `__init__.py:558` | `minScore` auf 0…1 normalisieren (bester Treffer = 1.0) **oder** als Perzentil-Schwelle definieren; bei Rohwerten > 1e-4 warnen | 6 Fakten: `minScore=0.5` liefert weiter Treffer, `1.0` nur den besten |
| R5-5 | P2 | `store.py:230` (+ `__init__.py:851`) | `os.path.expanduser` zentral in `Store.__init__`; `dbPath` nur als `str` akzeptieren (kein `type(DEFAULTS[key])(value)`) | `Store("~/x/memory.db")` → `/home/jo/x/memory.db`, kein Verzeichnis `~` im CWD |
| R5-6 | P2 | `importer.py:272` | Im Dry-Run Store nur lesend öffnen (`file:…?mode=ro`) oder Existenz der DB verlangen | `--dry-run --db /tmp/neu.db` → Datei existiert **nicht** |
| R5-7 | P2 | `importer.py:145` | Encoding-Kette `utf-8-sig → utf-8 → utf-16 → latin-1` mit `WARNUNG` pro Datei; NUL-Bytes → Datei überspringen | latin-1-Käse und UTF-16-Jörg → beide auffindbar **oder** je eine Warnzeile |
| R5-8 | P2 | `importer.py:33` + `store.py:18` | `DEFAULT_DB` aus `HERMES_HOME` ableiten (wie `importer.py`) oder im Import nur Origins unterhalb des aktiven Home purgen | Zwei Läufe mit `HERMES_HOME=A`/`=B` → beide Bestände bleiben, `purge` löscht 0 fremde |
| R5-9 | P3 | `store.py:255-259` | Stempel nur im Erfolgspfad schreiben (`close(write_stamp=True)` / Flag bei Fehler) | Init zum Scheitern bringen → `.fts-check` fehlt, nächster Start prüft |
| R5-10 | P3 | `store.py:1032` | Strukturellen Alarm (`SUCHINDEX`) getrennt von transienten Fehlern führen; nur letztere beim Erfolg löschen | `last_error="SUCHINDEX: …"`, `search()` mit Treffern → Alarm bleibt |
| R5-11 | P3 | `importer.py:183` | Besuchte `os.path.realpath` je Verzeichnis merken, Zyklen überspringen | Symlink-Loop auf den Skills-Root → 1 Origin statt 43 |
| R5-12 | P3 | `__init__.py:718` | `limit = min(limit, 50)`, `max_chars = min(max_chars, toolMaxChars)` | `limit=100000, max_chars=1e9` → Antwort ≤ 6000 Zeichen |
| R5-13 | P3 | `store.py:754` | `optimize` + Checkpoint wie den VACUUM-Zweig abfangen (Warnung, `optimized=False`) | `BEGIN EXCLUSIVE` in 2. Verbindung → `optimize()` wirft nicht |
| R5-14 | P3 | `miss_report.py:31,61` | Rubrik „Mit Treffern" auf `hits>0` filtern; `stats(days=…)` durchreichen | 2×0 Treffer + 1×3 Treffer → nur der 3er in „Mit Treffern"; `--days 7` blendet die alte Zeile aus |
| R5-15 | P3 | `store.py:694-699` | Nach dem Diff alle Positionen je Origin neu durchnummerieren; `UPDATE` auch auf `scope` | `A,B` → `X,A,B` ⇒ Positionen 0,1,2 |
| R5-16 | P3 | `__init__.py:579` | Ersten Treffer auf Restbudget kürzen, erst ab dem zweiten `break` | 1 Treffer ~400 Z., `prefetchTokens=100` → nicht leer |
| R5-17 | P3 | `__init__.py:121` | Früh abbrechen, Muster nach Wertigkeit (Port → Unit → Pfad) | 12 Pfade + `Port: 5432` → 5432 enthalten |
| R5-18 | P3 | `.githooks/pre-commit:52` | Bei `returncode != 0` hart abbrechen statt leere Liste | Plugin ohne `.git` → Exit ≠ 0 mit Meldung |
| R5-19 | P3 | `__init__.py:140` | `size = max(1, int(size))` | `_chunk_text("abc def", 0)` terminiert |
| R5-20 | P3 | `fts5_reindex.py:71` | Backup erzeugen (`sqlite3.Connection.backup()` nach Checkpoint) **oder** `rotate_backups` samt Zusage entfernen | Nach einem Lauf existiert `memory.db.bak-<datum>`, Rotation hält 2 |

Reihenfolge: **R5-1** (P1, unabhängig) → **R5-2** (größter Ausfallpfad, Voraussetzung für R5-9) →
R5-3…R5-8 (je eigener Test) → R5-9…R5-20.
Danach VERSION 0.1.14, CHANGELOG, `pytest` + Ruff-Gate, Commit.

## Verifikationsgrad

| Kategorie | Befunde |
|---|---|
| **Selbst gemessen** (Repro-Skript, Messwert im Befund) | R5-1 … R5-20 — alle 20 |
| **Nur Code-Read, nicht separat gemessen** | siehe „Weitere Beobachtungen" (D5-5…D5-8, D7, D8, D11, D12, D15, D16, I8, I12…I21) |

## Severity Breakdown

- 🟠 **P1:** 1
- 🟡 **P2:** 7
- 🔵 **P3:** 12
- ⚪ **INFO:** 0 (in „Weitere Beobachtungen" geführt)

## P1 — Details

### 🟠 `[P1]` Pre-Commit Secret-Gate prüft den Worktree statt den Index
- **Fundort:** `.githooks/pre-commit:51-66` (`staged_files` → `path.read_text()`)
- **Root-Cause:** `staged_files()` liefert nur die *Pfade*; gelesen wird die Datei auf der Platte.
  Committet wird aber der **Index**. Weicht der Arbeitsbaum ab, prüft das Gate einen Inhalt, der
  nicht in den Commit geht.
- **Repro:** Temp-Repo, `leak.py` mit `ghp_…` stagen, Arbeitsdatei auf `x = 1` überschreiben,
  `python3 .githooks/pre-commit` → **EXIT 0**; `git show :leak.py` enthält den Token.
- **Reichweite:** kein konstruierter Angriff nötig — „Datei stagen, Token im Editor entfernen, ohne
  erneut zu stagen, committen" ist der Normalfall, in dem ein Entwickler glaubt, das Gate habe
  geprüft.
- **Fix:** Inhalte über `git show :<pfad>` lesen (und `--diff-filter=ACM` beibehalten, damit
  gelöschte Dateien nicht als leer durchgehen).

## P2 — Details

| # | Kern | Messwert |
|---|------|----------|
| R5-2 | `rebuild` außerhalb des `try`; ein Fehler macht `Store()` unbrauchbar | read-only: `system_prompt_block()` = `''`, `prefetch()` = `''`, Tool meldet `attempt to write a readonly database` bei einer **Lese**-Anfrage; Fremd-Lock: 20,0 s Blockade, danach fälschlich `SUCHINDEX` |
| R5-3 | `includeSources` filtert nach `limit` | 4 memory + 3 skill, `maxHits=4`, `includeSources="skill"` → `prefetch()` = `''`; mit `maxHits=20` → 133 Zeichen |
| R5-4 | `minScore` gegen `-bm25` (Rohskala 1e-6) | bm25 = −2,0e-06; `minScore=0.001` → 0 Zeichen, `0.01`/`0.1`/`1.0`/`5.0` → 0 Zeichen |
| R5-5 | `dbPath` ohne `expanduser` | `Store("~/mymem/memory.db")` → Pfad wörtlich, Verzeichnis `~` im CWD, `backup_paths()` zeigt auf nicht existierenden Pfad; `dbPath=123` → `"123"` |
| R5-6 | `--dry-run` öffnet einen echten Store | 69.632 Bytes, 9 Tabellen, `meta(skill_backfill_version=2)`, `.fts-check` |
| R5-7 | nur `utf-8-sig` + `errors="replace"` | latin-1 „Käse/Kühlschrank" → 0/0 Treffer, 2 Ersatzzeichen; UTF-16 „Jörg" → 0 Treffer; **kein** stderr |
| R5-8 | Quellen folgen `HERMES_HOME`, DB nicht | `HERMES_HOME=A` → 2 Einträge; danach `=B` → wieder 2, die A-Einträge sind gelöscht |

## P3 — Details

| # | Fundort | Befund | Messwert |
|---|---------|--------|----------|
| R5-9 | `store.py:255` | Init-Abbruch schreibt „sauber beendet"-Stempel | `.fts-check` existiert danach, nächster Start `stamp_match=True`, Index leer, `search`=0, kein Alarm |
| R5-10 | `store.py:1032` | erfolgreiche Suche löscht Struktur-Alarm | `SUCHINDEX: …` → nach `search()` mit 3 Treffern `None` |
| R5-11 | `importer.py:183` | `glob(recursive)` folgt Symlink-Zyklen | 1 Datei (30 B) → 43 Einträge/43 Origins, Pfadtiefe 82 |
| R5-12 | `__init__.py:718` | kein Cap für `limit`/`max_chars` | 300 Einträge, `limit=100000/max_chars=1e9` → 41.715 Zeichen (Default 6000) |
| R5-13 | `store.py:754` | `optimize` ohne `try` | Fremd-Lock → `database is locked` nach 10,0 s, Arbeit war schon committet |
| R5-14 | `miss_report.py:31` | „Mit Treffern" ohne `hits>0`; `--days` nur auf Listen | 2×0 + 1×3 Treffer → Rubrik listet beide Null-Treffer, den 3er nicht; `--days 7` ändert den Kopf nicht |
| R5-15 | `store.py:694` | Position/Scope werden nicht nachgezogen | `A,B` → `X,A,B`: Positionen (A,0),(X,0),(B,1) statt 0,1,2 |
| R5-16 | `__init__.py:579` | erster Treffer wird verworfen statt gekürzt | `prefetchTokens=100` → `''`; `=200` → 430 Zeichen |
| R5-17 | `__init__.py:121` | Limit greift nach allen Mustern, Port zuletzt | 12 Pfade + 4 Units + `Port: 5432` → 12 Treffer, 5432 fehlt |
| R5-18 | `.githooks/pre-commit:52` | git-Fehler → alle Gates still aus | Repo ohne `.git` → `exit 0`, keine Ausgabe |
| R5-19 | `__init__.py:140` | `_chunk_text(size<=0)` terminiert nie | Timeout nach 6 s; produktiv nicht erreichbar (Aufrufer nutzen 800/1200) |
| R5-20 | `fts5_reindex.py:71` | Rotation ohne Erzeuger | keine datierten Backups vorhanden; 47-MB-WAL-Leiche vom 19.11. liegt daneben |

## Weitere Beobachtungen (Code-Read oder Subagenten-Messung, nicht doppelt nachgemessen)

| ID | Sev | Fundort | Befund | Fixidee |
|----|-----|---------|--------|---------|
| D5-5 | P3 | `store.py:506,514` vs `542-547` | skill-Backfill läuft **vor** der Trigger-Verengung: 2295 ms breit vs 282 ms eng (8,1×) beim Upgrade | Verengung vor den Backfill ziehen |
| D5-6 | P3 | `store.py:1065` | `stats()`-Cache greift produktiv nie, weil `log_query` jeden Turn schreibt (kalt 7,96 / warm 0,02 ms, Trefferquote 0) | Cache an In-Process-Schreibzähler hängen |
| D5-7 | P3 | `store.py:277-294` | wirft zwischen `connect()` und `self._local.conn = conn` etwas anderes als `OperationalError`, bleibt die Verbindung ungeschlossen (40 Fehlschläge → +31 FDs bis `gc`) | `except` um den Aufbau, `conn.close()` |
| D5-8 | P3 | `store.py:605-622` | `add()` setzt `position` nie (Default 0) → `neighbors()` liefert für `tool`-Einträge fremde Fakten als „Nachbarn derselben Datei" | laufende `position` je Origin |
| D7 | P3 | `__init__.py:754,770` | `chars`-Budget ist Schätzung (`len+120`): 432 gemeldet / 371 real, Treffer fallen raus, die passen würden | gegen serialisierte Länge rechnen |
| D8 | P3 | `__init__.py:572,598` | `</fts5-memory>` wird im Budget nicht mitgezählt (40 → 50 Zeichen, 44 → 50) | Schließzeile vorab reservieren |
| D11 | P3 | `__init__.py:167-195` | ein unkonvertierbarer Wert bricht die übrige Config still ab (`OverflowError` nur im äußeren `except: pass`) | inneres `except Exception` + `isinstance`-Check |
| D12 | P3 | `__init__.py:815-818` | `add` prüft nur `content`; `scope`/`source`/`skill` gehen durch `str()` (`"['ops']"`, `"{'art': 'skill'}"` landen im Index) | `str`-Guard für alle drei |
| D15 | INFO | `__init__.py:798` | `neighbors()` läuft vor der Existenzprüfung (1 Query für eine ID, die es nicht gibt) | Reihenfolge tauschen |
| D16 | INFO | `__init__.py:269` | `_snippet` liefert bei einem einzigen überlangen Token `limit+1` Zeichen (Sweep 1…119: 265× genau +1) | Längenprüfung nach `rpartition` |
| D6 | P3 | `__init__.py:767` | `score` auf 3 Stellen gerundet → bei bm25 ≈ 1e-6 immer `-0.0` | `round(…, 9)` oder normalisiert |
| D5 | P3 | `__init__.py:519-553` | `recall_status()` bleibt nach Disabled-/Fehlerpfad auf dem alten Zähler (`count=1` bei `prefetch=''`) | `_last_hits=0` in jedem frühen Return |
| I8 | P2* | `verify.sh:10,13,55` | kein `set -e`, harte Pfade: Abschnitt 3 crasht (`ModuleNotFoundError`), Exit trotzdem 0 | Sammelstatus, `$PLUGIN_DIR`-relativer Import |
| I12 | P3 | `importer.py:112-134` | `_split_long` quadratisch (`rest=rest[..]`): 0,4 MB 0,004 s → 6,4 MB 1,735 s (4× Daten = 29× Zeit) | Index-Slicing |
| I13 | P3 | `importer.py:47` | `§`-Trenner bei CRLF unerkannt (`A\r\n§\r\nB` → 1 Block) | `\r?\n` im Muster |
| I14 | P3 | `importer.py:226-232` | Dry-Run-`unique` dedupliziert über Origins, der Store pro (origin, hash): `unique=1` vs `added=2` | `len({(origin, hash)})` |
| I15 | P3 | `importer.py:231` | `added` zählt INSERT-Erfolge, nicht Kandidaten (`candidates=5243` → `added=2`) | `skipped` mit ausgeben |
| I16 | P3 | `importer.py:51-60` | Binärinhalt (NUL) wird indiziert; `length()` bricht am NUL (Chunk gemeldet 10, real 40 NUL) | `"\x00" in text` → überspringen + WARNUNG |
| I17/I18 | P3 | `tests/test_importer.py:239`, `tests/test_store.py:474` | Tautologien (`>= 0`) als Wächter — können nie fehlschlagen und deckten R5-6 nicht auf | echte Assertion (`assert not db.exists()`) |
| I19 | P3 | `restart-and-verify.sh:10,19` | `set -e`+`pipefail` bricht vor dem Hinweisblock ab (`EXIT=7`, „Bei PROBLEM" fehlt) | `PIPESTATUS` auswerten |
| I20 | INFO | `tests/test_store.py:467`, `tests/test_hunt_r4.py:199` | Wanduhr-Schwellen (117× bzw. 7,8× Luft, aktuell stabil) | relative Schwellen |
| I21 | INFO | `tests/` | 100 % Coverage, aber 0 Tests für Symlink/Encoding/CRLF/`HERMES_HOME`/leerer `keep` | je Fall ein Test mit den Messwerten oben |

\* I8 wäre nach Wirkung P2 (ein Diagnose-Skript, das bei kaputtem Setup „ok" meldet), wird aber nicht
vom Plugin im Betrieb ausgeführt → nachrangig.

## Geprüft und verworfen

| Verdacht | Ergebnis |
|---|---|
| **`purge_missing_origins` mit leerem `keep` löscht nichts** (Subagenten-Befund I2, P2) | **Kein Bug.** Der Guard `if not keep: return 0` ist Absicht und kommentiert (`store.py:722-730`): ein Lauf ohne Quellen ist ein kaputter Import, kein „alles gelöscht". Die reale Folge (letzte Quelldatei gelöscht → Fakten bleiben) steht als R5-8-Umfeld im Report, nicht als eigener Befund. |
| **Fehlende ABC-Hooks** (`queue_prefetch`, `on_turn_start`, `get_config_schema`, `read/write_config_fields`) | **Kein Bug.** Alle haben no-op-Defaults in `agent/memory_provider.py`; `prefetch()` wird vom Manager direkt aufgerufen (`memory_manager.py:377,385`). |
| `sync_turn(self, *args, **kwargs)` weicht vom ABC ab | Kein Fehler — VAR_POSITIONAL; `turn_author` wird per Signaturprüfung korrekt weggelassen |
| `patch`-Action erreicht den Provider unbehandelt | `memory_manager.py:845-854` spiegelt `patch` als `replace`; `__init__.py:642-644` behandelt es zusätzlich defensiv |
| SQL-Injection / Interpolation | 0 Treffer, alle Statements parametrisiert |
| FTS5-Syntax-Injection (`"`, `*`, `NEAR(`, `OR`, `-x`, `((`) | alle neutralisiert, `store.search()` wirft nie |
| Tool-Oberfläche mit Müll-Argumenten | 7 Tools × 23 Fälle: 0 Exceptions, alles `{"error": …}`; `add(None/Liste)` → `content muss ein String sein` |
| Schema/Handler-Drift der Tool-Parameter | deckungsgleich (`id`, `query/limit/scope/skill/snippet/max_chars`) |
| `_snippet`-Wortverlust (R4-4-Regression) | Sweep `limit` 4…79 × 12 Terme: 0 Verluste |
| `_chunk_text`-Invarianten | 0…30.000 Zeichen: nur Whitespace an Blockkanten, max. Blockgröße exakt |
| Negative/riesige `limit`-Werte in `search`/`list_recent` | werden auf `max(1,…)` geklemmt (R5-12 betrifft nur die Obergrenze) |
| `forget_origin` ohne PROTECTED-GUARD | nur aus Tests erreichbar, kein Tool/Hook ruft es |
| `forget_content(origin=None)` cross-origin | einziger Aufrufer übergibt `TOOL_ORIGIN` |
| `_migrate_hash_scope` verliert `position` | unerreichbar (Rebuild nur bei globalem `UNIQUE(hash)`, also vor Einführung von `position`) |
| Version-Drift | `plugin.yaml`/`pyproject.toml`/`PLUGIN_VERSION` = 0.1.13 konsistent; nur die **Git-Tags** stehen bei v0.1.0/v0.1.2 |
| Recall-Regression | `bench.py --k 4`: prefetch 86,7 % (unverändert), Ø 6,56 ms |
| Live-DB | 23.983 Einträge, 37 MB, Integrität ok, WAL 8 KB, prefetch 1.214 Zeichen (~303 Tokens) |

## Hinweise zur Umsetzung

- **R5-2 und R5-9 hängen zusammen.** R5-2 erzeugt den Init-Abbruch, R5-9 macht ihn dauerhaft.
  Wer nur R5-2 fixt, hat den Ausfallpfad geschlossen; R5-9 bleibt ein eigener Weg (jede
  Init-Störung, nicht nur der Rebuild).
- **R5-3 und R5-4 sind Konfigurations-Fallen, keine Suchfehler.** Beide betreffen nur gesetzte
  Optionen (`includeSources`, `minScore`). Im Default (`""`, `0.0`) ist der Recall unverändert —
  deshalb fiel es im Gold-Set nie auf.
- **R5-8 ist der einzige Befund mit Datenverlust im Bestand.** Die Reproduktion ist eine
  Kommandozeile mit fremdem `HERMES_HOME`; im Normalbetrieb (Default-Home) tritt er nicht auf.
- **R5-20 ist keine Code-Reparatur, sondern eine Entscheidung:** entweder ein echtes Backup
  einbauen oder die Zusage aus dem Modul-Docstring streichen. Der aktuelle Zustand verspricht
  einen Schutz, der nicht existiert.


---

## Umsetzung — alle 20 Befunde in 0.1.14 behoben

Reihenfolge wie geplant: R5-1 → R5-2 (Voraussetzung fuer R5-9) → Rest. Jeder Fix wurde am
selben Repro gemessen, das den Befund erzeugt hat, und hat einen Test in
`tests/test_hunt_r5.py` (22 Tests: 20 Befunde + 3 Gegenproben, zwei Befunde teilen sich
einen Testblock).

| ID | Fix | Nachmessung |
|---|---|---|
| R5-1 | `staged_text()` liest `git show :<pfad>` | Token gestagt, Worktree bereinigt -> Commit scheitert |
| R5-2 | `rebuild` im `try`, `OperationalError` != Korruption, `rank`-Param | Rebuild-Fault: Store oeffnet, `ok=False`, `search` = [] |
| R5-3 | Suchpool `limit*8` bei aktivem Quellenfilter | `includeSources=skill`, `maxHits=4` -> 133 Zeichen |
| R5-4 | `minScore` relativ zum besten Treffer | `minScore=0.5` -> Treffer statt leer |
| R5-5 | `expanduser` im Store, Nicht-String ignoriert | `~/mymem` -> `/home/jo/mymem`, kein `~` im CWD |
| R5-6 | Dry-Run ohne Store-Konstruktion | keine DB-Datei angelegt |
| R5-7 | BOM-Erkennung, latin-1-Fallback, NUL = binaer | "Kaese"/"Kuehlschrank"/"Joerg"/3002 alle gefunden |
| R5-8 | `purge(under=HERMES_HOME)` | A- und B-Lauf: beide Bestaende bleiben |
| R5-9 | `close(write_stamp=False)` im Abbruchpfad | naechster Start `stamp_match=False` |
| R5-10 | `SUCHINDEX` ueberlebt Treffer | Alarm bleibt nach erfolgreicher Suche |
| R5-11 | `os.walk(followlinks=False)` statt `glob(**)` | 1 Datei -> 1 Origin |
| R5-12 | `limit<=50`, `max_chars<=toolMaxChars` | 300 Treffer -> 4.643 Zeichen, 42 Treffer |
| R5-13 | `optimize()` mit try/Warnung | Lock -> `optimized=False`, kein Abbruch |
| R5-14 | `with_hits_only` (HAVING) + Fensterzeile | Miss- und Trefferliste disjunkt |
| R5-15 | Position **und** Scope im UPDATE | `(X,0),(A,1,neu),(B,2)`, Folgelauf schreibfrei |
| R5-16 | erster Treffer wird gekuerzt | `prefetchTokens=100` -> 401 statt 0 Zeichen |
| R5-17 | Ports zuerst, Abbruch am Limit | "Port: 5432" enthalten |
| R5-18 | `staged_files()` bricht bei git-Fehler ab | Aufruf ohne `.git` -> Exit != 0 |
| R5-19 | `size=max(1,size)` | terminiert |
| R5-20 | `create_backup()` per `sqlite3.backup` | `.bak-2026…`, Rotation keep=2 -> 2 entfernt |

Baseline nach der Fixwelle: **271 Tests gruen**, Ruff sauber, Recall `bench.py --k 4`
**86,7 %** (unveraendert), Coverage-Gate des Hooks (>= 90 %) erfuellt.

### Nicht als Fix umgesetzt (bewusst)

- **Read-only-DB vollstaendig unterstuetzen.** Der Hunt hat gezeigt, dass schon
  `PRAGMA synchronous`, `PRAGMA journal_mode` und `executescript(SCHEMA)` auf einer
  schreibgeschuetzten Datei scheitern (WAL braucht die `-shm`). Die Pragma-Fehler werden
  jetzt als Tuning-Fehler behandelt statt zu werfen, aber der volle Lesebetrieb braucht
  eine `file:...?mode=ro&immutable=1`-URI. Das ist ein Feature, kein Bugfix — als
  offener Punkt notiert.
