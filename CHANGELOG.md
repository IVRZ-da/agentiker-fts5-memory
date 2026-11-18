# Changelog

Alle nennenswerten Änderungen an diesem Plugin. Format: Keep a Changelog.
Versionierung in 0.00.01-Schritten.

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
