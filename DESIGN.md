# agentiker-fts5-memory — Design

Stand: 2026-11-18, v0.1.0

## Zweck

Ein Hermes-Memory-Provider, der **ohne jeden LLM-Call** arbeitet — beim Schreiben nicht
und beim Lesen nicht. Grundlage: Zero-Mem (arXiv 2607.29377, 0 Memory-Tokens/Query bei
+10 % F1) und die Beobachtung aus arXiv 2606.06448, dass reines BM25 lexikalische Suche
die teuren agentischen Speicher schlägt (55,8 % vs. 47,4 % bei HippoRAG v2).

Der Provider **ersetzt den externen Provider** (Honcho), nicht die built-in MEMORY.md.
MEMORY.md bleibt der always-on Kern; FTS5 macht den großen Bestand (Skills, references,
frühere Fakten) on-demand durchsuchbar.

## Warum FTS5 und nicht Embeddings

| | FTS5/BM25 | Embeddings (Honcho) | LLM-Extraktion (mem0) |
|---|---|---|---|
| Tokens beim Schreiben | 0 | 0 (lokal) | 1 Call pro Ingestion |
| Tokens beim Lesen | 0 | 0 | 0–1 Call |
| Latenz | 1–5 ms | 50–150 ms | 200 ms–31 s |
| Deterministisch | ja | nein | nein |
| Findet exakte Strings (Ports, Pfade, Units) | ja | schlecht | mittel |
| Findet Synonyme/Paraphrasen | nein | ja | ja |

Für Betriebsfakten (Ports, Pfade, Unit-Namen, Regeln) ist der exakte String-Treffer das
Kriterium. Gemessene Honcho-Quote für genau diese Fakten: 5 % (Retrieval) / 25 % (Dialektik).
FTS5 ist die passende Waffe, Embeddings sind es nicht.

## Schema

```sql
CREATE TABLE entries (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT NOT NULL,
  source     TEXT NOT NULL,              -- memory | user | skill | reference | manual
  origin     TEXT NOT NULL DEFAULT '',   -- Dateipfad, "tool" oder "memory-tool"
  scope      TEXT NOT NULL DEFAULT '',   -- z.B. Skill-Name
  skill      TEXT NOT NULL DEFAULT '',   -- eigener Skill-Name (nicht im FTS-Index)
  content    TEXT NOT NULL,
  hash       TEXT NOT NULL,              -- sha1(content) für Idempotenz
  UNIQUE(hash, origin)                   -- Dedupe PRO Quelle, nicht global
);

CREATE VIRTUAL TABLE entries_fts USING fts5(
  content,
  scope,
  content='entries', content_rowid='id',
  tokenize="unicode61 remove_diacritics 2"
);
-- Trigger entries_ai / entries_ad / entries_au halten entries_fts synchron
```

Externe Inhalte (`content='entries'`) statt einer eigenständigen FTS-Tabelle: kein doppelter
Speicher, und der Originaltext bleibt in `entries` lesbar.

`remove_diacritics 2` macht „Fakten" und „fakten", „Umlaute/ü" durchsuchbar, ohne dass die
Umlaute im gespeicherten Text verloren gehen.

## Query-Aufbereitung

1. Query normalisieren, Tokens auf `[a-z0-9äöüß_.:-]` reduzieren.
2. Stoppwörter entfernen (welcher, laeuft, wo, ist, der, die, das, …) — nur deutsche+englische
   Funktionswörter, keine Fachbegriffe.
3. Jeder Token wird als Präfix-Term `token*` OR-verknüpft. OR statt AND, weil eine Frage
   typischerweise 3–5 Suchbegriffe hat und AND bei einem Tippfehler alles killt; das Ranking
   (bm25) sortiert die Treffer danach, wie viele Terme passen.
4. Kein Treffer → leerer String (kein Kontext injiziert).

## Budget und Schwellen

| Parameter | Default | Bedeutung |
|---|---|---|
| `fts5Memory.prefetchTokens` | 400 | hartes Budget des injizierten Blocks (≈ chars/4) |
| `fts5Memory.maxHits` | 6 | max. Treffer pro Turn |
| `fts5Memory.minScore` | 0.0 | bm25-Grenzwert; 0 = alles, was matched |
| `fts5Memory.enabled` | true | Not-Aus |

Der Block wird bei `budget_chars = tokens * 4` abgeschnitten, an Wortgrenzen, jeder Treffer
auf 300 Zeichen gekürzt. Kein Treffer = kein Block = 0 Tokens.

## Lebenszyklus

- `initialize()` — Store öffnen (idempotent, WAL), nichts weiter. Kein Netz, keine Lampe.
- `system_prompt_block()` — max. 300 Zeichen: „Du hast ein FTS5-Gedächtnis mit N Einträgen …"
  plus Tool-Hinweis. Bewusst klein, weil es in jedem Turn mitläuft.
- `prefetch(query)` — BM25-Suche, Budget-Cap, fertig.
- `sync_turn()` — bewusst leer. Turn-Texte sind Rauschen; was persistiert werden soll, geht
  über `on_memory_write` (MEMORY.md-Writes des built-in Tools) oder `fts5_memory_add`.
- `on_memory_write()` — spiegelt Schreibvorgänge des built-in `memory`-Tools in den Index,
  damit MEMORY.md und FTS5 nicht auseinanderlaufen. Vertrag: `add | replace | remove`
  mit `metadata["previous_content"]`; bei `replace`/`remove` wird die alte Fassung über
  `forget_content()` entfernt. Origin ist `memory-tool`, geschützt in
  `Store.PROTECTED_ORIGINS`, damit der Reindex die Fakten nicht als verwaiste Quelle löscht.
- `shutdown()` — alle Verbindungen schließen (nicht nur die des aufrufenden Threads).

## Tools

| Tool | Zweck |
|---|---|
| `fts5_memory_search` | Volltextsuche mit bm25-Ranking, optional Scope |
| `fts5_memory_add` | Eintrag manuell hinzufügen (idempotent über Hash) |
| `fts5_memory_list` | letzte Einträge chronologisch |
| `fts5_memory_forget` | Eintrag per ID löschen |
| `fts5_memory_stats` | Anzahl, Quellen, DB-Größe |

## Abgrenzung

- Kein Ersatz für MEMORY.md: was in jedem Turn gebraucht wird, bleibt dort (2,5 KB).
- Kein Ersatz für Skills: Skills sind kuratierte Prozeduren, FTS5 ist der Index darüber.
- Kein Netzwerk, keine API-Keys, keine Cloud. Eine SQLite-Datei unter
  `~/.hermes/fts5_memory/memory.db`.

## Erfolgskriterien (aus der Roadmap)

- ≥ 90 % der 45 Fakten-Fragen über den Store beantwortbar
- ≤ 500 Tokens pro Turn Prefetch
- ≤ 30 ms Latenz pro Query
- 0 LLM-Calls beim Schreiben und Lesen (messbar: keine API-Keys im Modul)
