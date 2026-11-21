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
- `on_delegation(task, result, child_session_id=…)` — schreibt das Ergebnis eines Subagenten
  in den Index (`source="manual"`, `origin="delegation:<child>"`, `scope="delegation"`),
  gekürzt auf 4.000 Zeichen und an Zeilengrenzen gestückelt. Nach dem Turn ist das Wissen
  sonst weg. `source="manual"` ist Pflicht: `purge_missing_origins()` räumt nur
  `memory|user|skill|reference` ab, Delegationen haben keine Quelldatei.
- `on_pre_compress(messages)` — rettet Bezeichner (Units, Dateipfade, Ports) aus dem
  Transcript in den Index (`origin="session:<id>"`), **bevor** verdichtet wird. Rückgabe ist
  bewusst `""`: der Hook-Text landet im Summary-Prompt und kostet dort Tokens; die Fakten
  sind stattdessen nachschlagbar. Die Messages kommen bereits secret-gescrubbt an.
- `on_session_switch()` — rebindet Session-ID und setzt den Treffer-Zähler zurück, damit
  `recall_status()` nicht die Treffer der Vorgängersession meldet.
- `on_profile_created()` / `on_profile_renamed()` — Profil-Store anlegen bzw. db + `-wal`
  + `-shm` gemeinsam mitnehmen (ein vorhandenes Ziel wird nie überschrieben).
  Die Trennung ist **opt-in** (`profileIsolation`, Default `false`): `initialize()` bindet den
  Store an `hermes_home`, dann bekommt jedes Profil `profiles/<name>/fts5_memory/memory.db`,
  das Default-Profil bleibt `~/.hermes/fts5_memory/memory.db`, ein expliziter `dbPath` gewinnt
  immer. Ohne Opt-in bleibt es bei der gemeinsamen Datei, weil `importer.py` (feste
  `SKILLS_ROOT`/`MEMORIES`) und `fts5_reindex.py` nur den Default-Pfad kennen — eine isolierte
  DB bliebe leer. Für echtes Einschalten müssen beide erst profilfähig werden.
- **Bewusst nicht implementiert: `queue_prefetch()`.** Der Hook liefert die Query des
  abgeschlossenen Turns, nicht die des nächsten — bei 5,9 ms Suchlatenz gibt es nichts zu
  verstecken, und ein Thread nur für eine Vermutung wäre Komplexität ohne Nutzen.
- **Bewusst nicht implementiert: `on_turn_start()`-Gating.** Ein Prefetch-Verzicht müsste
  messbar Tokens sparen, ohne Fakten zu kosten; diese Messung gibt es nicht.
- `shutdown()` — alle Verbindungen schließen (nicht nur die des aufrufenden Threads).

## Tools

| Tool | Zweck |
|---|---|
| `fts5_memory_search` | Volltextsuche mit bm25-Ranking, optional Scope |
| `fts5_memory_add` | Eintrag manuell hinzufügen (idempotent über Hash) |
| `fts5_memory_list` | letzte Einträge chronologisch |
| `fts5_memory_forget` | Eintrag per ID löschen |
| `fts5_memory_stats` | Anzahl, Quellen, DB-Größe |
| `fts5_memory_context` | Nachbar-Abschnitte eines Treffers (`span` 1–5) — wenn der Treffer den Fakt nur anreißt |

## ABC-Hooks — vollständige Inventur

`agent/memory_provider.py` definiert 25 Methoden. Keine davon bleibt unbeantwortet: was
nicht implementiert ist, ist hier mit Grund vermerkt, damit die Lücke eine Entscheidung ist
und kein Versehen.

| ABC-Methode | Status | Grund / Wirkung |
|---|---|---|
| `name` | genutzt | `fts5_memory` |
| `is_available` | genutzt | DB-Verzeichnis beschreibbar |
| `unavailable_reason` | genutzt | Klartext, wenn die DB nicht öffnet |
| `initialize` | genutzt | Store öffnen (WAL), Profil binden (nur mit `profileIsolation`) |
| `system_prompt_block` | genutzt | max. 300 Zeichen, läuft in jedem Turn mit |
| `prefetch` | genutzt | BM25 + Budget, Antworttyp-Regel, Miss-Log |
| `queue_prefetch` | **nicht** | bekommt die Query des abgeschlossenen Turns, nicht die des nächsten; 5,9 ms brauchen keine Vorberechnung |
| `recall_status` | genutzt | Trefferzahl der letzten Suche |
| `sync_turn` | **leer** | Turn-Texte sind Rauschen; Fakten gehen über `on_pre_compress`/`on_session_end` |
| `get_tool_schemas` | genutzt | 6 Tools |
| `handle_tool_call` | genutzt | 6 Tools |
| `shutdown` | genutzt | alle Verbindungen aller Threads |
| `on_turn_start` | **nicht** | Gating ohne Messung würde Fakten riskieren; kein belegter Token-Gewinn |
| `identity_signature` | genutzt | Provider, Version, Indikator |
| `on_session_end` | genutzt | Bezeichner retten, wenn keine Kompression lief |
| `on_session_switch` | genutzt | Session-ID rebinden, Zähler zurücksetzen |
| `on_pre_compress` | genutzt | Bezeichner retten, Rückgabe `""` (kein Token-Kosten) |
| `on_delegation` | genutzt | Subagent-Ergebnis in den Index |
| `get_config_schema` | **nicht** | `config.yaml` deckt die Einstellungen ab |
| `save_config` | **nicht** | dito |
| `on_memory_write` | genutzt | MEMORY.md-Writes spiegeln (`add`/`replace`/`remove`) |
| `backup_paths` | genutzt | Hermes-Backup nimmt die DB mit |
| `on_profile_created` | genutzt | nur mit `profileIsolation` |
| `on_profile_renamed` | genutzt | db + `-wal` + `-shm` gemeinsam |
| `read_config_fields` / `write_config_fields` | **nicht** | dito (Dashboard-Panel) |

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
