# Changelog

Alle nennenswerten Änderungen an diesem Plugin. Format: Keep a Changelog.
Versionierung in 0.00.01-Schritten.

## [0.1.2] — 2026-11-18

### Added
- `tests/test_importer.py` (24 Tests): `split_blocks`, `chunk_markdown`, `iter_sources`,
  `import_all` (dry-run, Dedupe, Idempotenz) und `main()` — importer.py von 0 % auf 100 %.
- `tests/test_provider_edges.py` (24 Tests): Settings-Pfade (Config, Env-Override, kaputte
  Config), `_truncate`/`_snippet`-Fenster, `minScore`-/`includeSources`-Filter, Budget-Grenze,
  `unavailable_reason`, `recall_status` (mit `agent`-Stub), Fehler-JSON in `handle_tool_call`,
  `create_provider`.
- `TestStoreRandfaelle`: Suche bei gedropptem FTS-Index (OperationalError → leere Liste) und
  `list_recent` mit Scope.
  Gesamt-Coverage **68,3 % → 100,0 %** (432 Statements, 0 Miss, 98 Tests).
- `.coveragerc`: Messbereich nur Produktivcode (tests/ omitted), `fail_under = 90`.
- Pre-Commit-Hook: **Ruff (E,F,I,W) blockierend** auf geänderte `.py`, **Coverage-Gate
  ≥ 90 % blockierend** (`--cov=. --cov-fail-under=90` im selben pytest-Lauf), Timeouts
  (pytest 900 s, ruff 120 s), klare Warnung wenn `pytest-cov`/`ruff` fehlen.
- `[tool.ruff]` in pyproject.toml: `line-length = 110`, `select = [E,F,I,W]`.

### Fixed
- `importer.split_blocks()`: das `\s*` um das `§` schluckte auch Zeilenumbrüche — zwei
  aufeinanderfolgende Trenner verschmolzen Blöcke, der Folgeblock begann mit `§`.
  Trennung läuft jetzt zeilenweise (`^[ \t]*§[ \t]*$`).
- `__init__.py`: ungenutzter Import `build_match_query` entfernt (Ruff F401).

### Verified
- Gate negativ: `COVERAGE_MIN = 100` bei 98 % Code → Commit blockiert (Exit 1, „Required
  test coverage of 100% not reached"), positiv: 90 → grün mit `✓ TOTAL 432 0 100%`.
- Messung identisch mit `/usr/bin/python3` und Hermes-venv (kein umgebungsabhängiger Pfad).

## [0.1.1] — 2026-11-18

### Fixed
- `prefetch` zeigte nur den Kopf eines Chunks: stand der gesuchte Port, Pfad oder Unit-Name
  ab Zeichen 300, fehlte er im Kontext. `_snippet()` gleitet jetzt mit einem Fenster über den
  Chunk und nimmt die term-dichteste Stelle (Standard 400 statt 300 Zeichen).
- `search()` brach nach dem AND-Pool ab, sobald `limit` Treffer da waren — der OR-Pool wurde
  dann nie befragt. Beide Pools werden jetzt voll ausgeschöpft (`pool_cap = max(limit*3, 24)`),
  dedupliziert und nach (Priorität, bm25) gemischt.
- Query-Terme wurden nicht auf die Index-Konvention gefaltet: „Plaene“ traf nie auf das als
  `plane` gespeicherte „Pläne“. Deutsche Umschrift wird jetzt zusätzlich expandiert
  (`ae→a`, `oe→o`, `ue→u`, `ss→s`), nie als Ersatz.
- `tests/bench.py` macht die Recall-Messung reproduzierbar (Top-k, echter prefetch-Block,
  always-on, Kombination, Prefetch-Varianten, `--assert-min` als Regressionsschwelle).

### Changed
- Defaults: `maxHits: 4`, `snippetChars: 400` (vorher 6 / 300) — gemessen die beste
  Kombination im 400-Token-Budget.

### Removed
- Versuch mit atomaren Bezeichner-Einträgen (Units, Pfade, Ports als eigene Kurz-Einträge)
  wieder verworfen: 12.036 zusätzliche Einträge, +5 MB, Quote unverändert.

### Measured
- 45-Fakten-Suite, 400-Token-Budget: prefetch-Block **86,7 %** (vorher 75,6 %),
  Top-4-Rohchunks 88,9 %, always-on allein 35,6 %, Kombination 93,3 %.
- Budget-Kurve: 600 Tok → 88,9 %, 800 Tok → 91,1 %, 1000 Tok → 93,3 %.

## [0.1.0] — 2026-11-18

### Added
- `Fts5MemoryProvider` als Hermes-`MemoryProvider` mit `prefetch`, `system_prompt_block`,
  `on_memory_write`, `recall_status` und fünf Tools (`fts5_memory_search`, `_add`, `_list`,
  `_forget`, `_stats`)
- `store.Store`: SQLite-Schema mit externer FTS5-Tabelle, Triggern und SHA-1-Dedupe
- Zweistufige Suche: AND über alle Terme, dann OR zum Auffüllen
- `importer.py`: idempotenter Import von MEMORY.md, USER.md, SKILL.md und allen
  `references/*.md` in 800-Zeichen-Chunks mit Überschriften-Präfix
- 48 pytest-Tests inkl. Threading-Regression und Budget-Cap
- Design- und Messdokumentation (`DESIGN.md`, `MEASUREMENT.md`)

### Measured
- 45-Fakten-Suite: 90,0 % bei Top-4 (vorher mit reinem OR: 72,5 %)
- Latenz 5,3 ms im Mittel, 14,9 ms Maximum
- 0 LLM-Calls beim Schreiben und Lesen, keine Laufzeitabhängigkeiten

### Fixed
- `SQLite objects created in a thread can only be used in that same thread`: Verbindungen
  sind jetzt thread-lokal (`threading.local`). Hermes ruft `prefetch()` und Tool-Handler
  aus verschiedenen Threads auf.
- Komposita in Fragen (`SearXNG-JSON-API`) wurden als ein Token gesucht und fanden nichts;
  die Query wird jetzt an `-_./:` zerlegt.

### Known limitations
- Lexikalische Suche findet keine Paraphrasen. Vier der 40 Fragen bleiben offen, weil die
  Frage andere Wörter nutzt als der Bestand (`plans` vs. „Plaene", „2 Minuten" vs.
  „Aufwandsgrenze").
- Mehrzahl- und Flexionsformen brauchen Präfix-Treffer; deutsche Komposita in der Frage
  werden nicht automatisch zerlegt.
