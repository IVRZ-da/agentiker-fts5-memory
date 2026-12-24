# agentiker-fts5-memory

A Hermes Agent memory provider built on SQLite FTS5 and BM25. **Zero LLM calls on write,
zero LLM calls on read, no network, no API keys, no cloud.** One SQLite file.

Built for the case that made embeddings look bad: exact operational facts. Ports, file paths,
systemd unit names, credential locations, standing rules. A vector store answers "what is
semantically similar"; BM25 answers "where does 3002 appear".

## Why

Measured on a 45-question facts suite (40 scorable, 5 negative) against the same corpus:

| Source | Accuracy | Latency | Tokens per turn |
|---|---|---|---|
| Always-on memory files | 100 % | 0 ms | ~2,300 |
| **FTS5 top-4 (this provider)** | **90.0 %** | **5.3 ms** | 0 (≤400 with hits) |
| FTS5 top-10 | 92.5 % | 5.5 ms | 0 |
| Hosted memory service, hybrid retrieval | 5.0 % | 150 ms | ~1,300 first turn |
| Hosted memory service, dialectic | 25.0 % | 31 s | — |

Background: Zero-Mem (arXiv 2607.29377) reports 0 memory tokens per query at +10 % F1;
arXiv 2606.06448 shows plain BM25 (55.8 %) beating HippoRAG v2 (47.4 %) on MemoryAgentBench
at a fraction of the construction cost.

## Install

```bash
# 1. copy or clone into your plugins directory
git clone https://git.agentiker.de/johannes/agentiker-fts5-memory.git \
  ~/.hermes/plugins/fts5_memory

# 2. let Hermes validate and enable it
hermes plugins validate ~/.hermes/plugins/fts5_memory
hermes plugins enable fts5_memory

# 3. index the existing corpus (memory files, skills, references)
cd ~/.hermes/plugins/fts5_memory && python3 importer.py

# 4. make it the active provider
hermes config set memory.provider fts5_memory
```

Restart the gateway afterwards (`hermes gateway restart` from a shell outside the gateway) —
Python modules of a running gateway are cached, so a fresh import needs a process restart.

## Configuration

```yaml
memory:
  provider: fts5_memory
  fts5Memory:
    enabled: true
    prefetchTokens: 350    # hard budget for the injected block
    maxHits: 5             # hits per turn (0.1.67: 4 -> 5, Messung in MEASUREMENT.md)
    minScore: 0.0          # RELATIVE Schwelle 0..1 gegen den besten Treffer (bm25 ist
                           # negativ; ein absoluter Cutoff wie 0.5 verwirft alles)
    snippetChars: 250      # truncation per hit
    dbPath: ~/.hermes/fts5_memory/memory.db
    includeSources: ""     # comma list: manual,skill,reference,memory,user
    queryNormalize: true   # strip system blocks (cron/background/skill) from the query
```

Environment overrides: `FTS5_MEMORY_DB`, `FTS5_MEMORY_TOKENS`, `FTS5_MEMORY_MAX_HITS`.

### Profiles and profile isolation

Hermes gives every profile its own home (`~/.hermes/profiles/<name>/`) and its own
`config.yaml`; memory is meant to be per profile. This plugin ships with
`profileIsolation: false` by default: all profiles keep writing to the one shared store
(`dbPath`, default `~/.hermes/fts5_memory/memory.db`), so a search in one profile can
return facts and skills recorded under another profile. The default is deliberate —
`importer.py` and `~/.hermes/scripts/fts5_reindex.py` only know the default path, so a
freshly isolated profile database starts empty until it is indexed.

```yaml
memory:
  fts5Memory:
    profileIsolation: true   # default false: shared store across profiles
```

With isolation on, each non-default profile binds to
`<hermes_home>/fts5_memory/memory.db` (the default `~/.hermes` home keeps the historical
path); `on_profile_created` / `on_profile_renamed` create and move that directory, and
`backup_paths` reports the active profile file. Point `importer.py` /
`fts5_reindex.py` at each profile's database (for example
`FTS5_MEMORY_DB=~/.hermes/profiles/<name>/fts5_memory/memory.db`) so the index is
filled. When a session for a non-default profile starts without isolation, the plugin
logs a warning naming the shared store file and the profile path it would otherwise use.

### Query normalisation

The core prepends system blocks to the user's question: cron assignments, background-process
notifications, skill invocations, plan boxes. Passed straight through they cost most of the
recall — measured on the 45-question suite, **86.7 % clean against 6.7–26.7 % with a preamble**,
regardless of whether it sits before, after or inside the question. The cause is term mass
(30 terms instead of 3): `bm25()` sums per term, and from six terms on `store.search()` can no
longer build its AND pool (`AND_MAX_TERMS = 5`).

`normalize_query()` drops blocks that start with a core marker (`[IMPORTANT: Background
process `, `[ASYNC DELEGATION`, `[OUT-OF-BAND`, `[IMPORTANT: The user has invoked the `,
`[CONTEXT COMPACTION`, `Cronjob Response:`, our own `[PLAN]`/`[SCOUT]`/`<memory-context>`) or
carry a tool header (`Command:`, `Output:`, `exit code`). Everything else passes byte for byte.
The normalisation runs **before** `answer_type()`, otherwise a preamble word like "systemd
unit" turns a port question into a unit question. Set `queryNormalize: false` to disable.

Regression gate (15 preamble × position combinations plus four negative controls):

```bash
python3 tests/bench.py --k 4 --noise all --assert-noise-min 86
```

## Supersession

A changed file no longer deletes its previous version — it closes it. `entries` carries
`valid_until` (empty = valid) and `superseded_by` (the replacement at the same document
position). The search path only sees valid rows, so a rewritten skill cannot answer with two
contradicting values; `search(include_superseded=True)` returns the history for auditing
("since when does this port apply, what was there before").

Deliberately **not** built: merging facts across origins. An inventory of the corpus found no
fact conflicts at all — `firecrawl` naming 3002 (API), 8081 (MCP server) and 9222 (CDP bridge)
is three true statements, not a contradiction. Resolving those against each other would
destroy correct knowledge. See `KONFLIKTE-2026-11-30.md`.

Closed versions are capped by `prune_superseded(max_days=90)`; the nightly reindex calls it
(`FTS5_PRUNE_DAYS`, `0` disables). Without a cap the store would grow with every skill edit.

## Migrations

Before any schema work (`executescript`, `_migrate`) the store copies itself to
`<db>.bak-migr-<timestamp>` using SQLite's backup API (which sees the committed WAL state,
unlike `cp`). If that copy fails, the store does **not** migrate: it refuses to start with a
`RuntimeError` instead of leaving a half-converted schema behind. A full disk should be
loud, not dangerous.

Only stores with rows are backed up — a fresh store has nothing to lose, an unreadable one is
backed up all the more. The two newest `bak-migr` files are kept (`MIGRATION_BACKUP_KEEP`);
the nightly rotation's glob stays narrow on purpose.

## Context budget

The injected block is capped at `prefetchTokens` (350 by default). That value is measured, not
guessed: over 40 positive gold questions, 400 tokens with 400-char snippets scored 85.0 % at
342 tokens per turn; **350 tokens with 250-char snippets score the same 85.0 % at 259 tokens**
(−24 % context). Below 350 the recall drops (300 → 82.5 %), above 250 the snippet length
stops mattering.

A per-turn gate ("only inject when there is a fact demand") was measured and rejected: BM25
scores do **not** separate questions from noise (AUC 0.652 — long cron preambles score
*higher* than short real questions), term coverage does not separate at all (AUC 0.525), and
0 of 45 top hits duplicate the always-on block. See `ANALYSE-2026-11-30.md`, section 11, and
`tools/gate_messung.py`.

## Answer-type anchored windows (0.1.25)

The question's *answer type* steers the snippet window: a unit question shows the
`.service` name, a location question shows the path, a port question shows the number.
`answer_type()` returns `unit | pfad | port | ""`; the matching regex narrows the
candidate window positions and the term score picks among them (taking the first match
alone cost two questions). Measured on the 45-question set: 39/45 (86.7 %) → 41/45
(91.1 %), noise unchanged. Diagnose with `tools/v11_diagnose.py` — it reports rank,
snippet position and term coverage per question instead of guessing why a hit is missing.

## Resilience

A `disk I/O error` from SQLite is retried **once** with a fresh connection
(`_heilt_io_fehler` on `add`, `search`, `list_recent`, `stats`). This covers the case where
the WAL side files are replaced or deleted under a running process: the connection points at
a dead inode and every query fails, although the database is healthy. A second failure
propagates — and `malformed` or `no such table` are never retried, so real corruption stays
visible instead of being papered over.

## Tools

| Tool | Purpose |
|---|---|
| `fts5_memory_search` | BM25 full-text search, optional scope filter |
| `fts5_memory_add` | Add a fact (idempotent via content hash) |
| `fts5_memory_list` | Recent entries, chronological |
| `fts5_memory_forget` | Delete by id |
| `fts5_memory_stats` | Count, sources, scopes, file size |

## How it works

- **Schema**: `entries` (id, created_at, source, origin, scope, skill, content, hash) with an
  external-content FTS5 table and triggers that keep the index in sync. `UNIQUE(hash, origin)`
  deduplicates per source file, so the same paragraph can live in `SKILL.md` and in
  `references/` without one of them disappearing.
- **Tokenizer**: `unicode61 remove_diacritics 2` — umlauts and plain spellings match the
  same way, the stored text stays untouched.
- **Query**: lowercased, sliced on `-_./:`, stop words and question fillers removed, every
  term becomes a prefix term.
- **Retrieval**: two-stage. First AND over all terms (precise), then OR to fill up. This
  lifted the measured accuracy from 72.5 % to 90.0 % — a single OR pass drowns in documents
  that share one common word. An infrastructure error on the index (missing table, lock,
  corruption) is logged as a warning and surfaced in `Store.last_error` instead of silently
  looking like "no hits".
- **Budget**: the injected block is capped at `prefetchTokens * 4` characters, cut at word
  boundaries, 300 characters per hit. No hits means no block, which means zero tokens.
- **Threading**: one SQLite connection per thread (`threading.local`), WAL, `timeout=10`.
  Hermes calls `prefetch()` and tool handlers from different threads; a shared connection
  raises `SQLite objects created in a thread can only be used in that same thread`.
  Connections are registered so `close()` releases all of them at shutdown.
- **Idempotence**: every entry is hashed (SHA-1 of the stripped content). Re-importing the
  same corpus adds nothing. Chunks consisting only of markdown headings are dropped —
  length is not the criterion, missing content is.

## Cost model

| | Tokens |
|---|---|
| Write (index, add, import) | 0 |
| Read (search, prefetch) | 0 |
| Always-on system prompt | about 300 characters when the store is non-empty, `""` when empty |
| Injected context | ≤ `prefetchTokens`, 0 without hits |

## Development

```bash
cd ~/.hermes/plugins/fts5_memory
python -m pytest tests -q        # 48 tests
python3 importer.py --dry-run    # what would be indexed
```

The plugin has no runtime dependencies. `sqlite3` and FTS5 ship with CPython; both
`3.11` and `3.14` are tested.

## Layout

```
__init__.py    provider (MemoryProvider contract) + register()
store.py       SQLite FTS5 store: schema, query building, BM25 search
importer.py    corpus import (memory files, skills, references), idempotent
tests/         pytest suite
DESIGN.md      design decisions and trade-offs
MEASUREMENT.md measurement against the 45-question suite
```

## License

MIT
