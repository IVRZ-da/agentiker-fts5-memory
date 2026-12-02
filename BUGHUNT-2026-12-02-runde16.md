# Bug-Hunt Runde 16 — fts5_memory 0.1.40 → 0.1.41

Datum: 2026-12-02 · Session: f72deb81-af8 · Scope: comprehensive (Diff-first + Mutationen)
Ausgangsstand: b99deb9 (R15-Basis), Arbeitskopie sauber, 568 Tests grün.

## Vorgehen

1. Baseline: pytest, Ruff, Coverage (95,01 %), Host-ABC-Abgleich, Git-Stand.
2. Diff-Review der R15-Wellen (b99deb9..HEAD, 726 Zeilen).
3. Statische 8-Punkte-Checkliste (silent catches, subprocess, logging, Registrierung,
   Version-Drift, Contract-Drift, Collectors).
4. Dynamische Proben gegen eine Konsistenzkopie der Produktions-DB (24.701 Zeilen):
   Dateninvarianten, WAL-Heilung, readOnly, Tool-Fuzzing, FTS-Konsistenz.
5. Drei parallele Subagenten: store.py/Supersession, Provider+Tools, Mutations-Suite.
6. Jeder P0/P1/P2 selbst reproduziert; nicht reproduzierbare Behauptungen verworfen.

## Ergebnis

16 erfasste Befunde (Session f72deb81-af8), nach eigener Prüfung:

| Nr | Sev | Befund | Status |
|----|-----|--------|--------|
| R16-01 | P2 | `add_many` reaktiviert geschlossene Dokument-Fassung → zwei gültige Antworten | gefixt |
| R16-02 | P2 | `REINDEX_LOCK` hing an der Produktions-DB statt am `--db`-Ziel | gefixt |
| R16-03 | P2 | Lazy-Connect-Fehler im readOnly-Modus blieben stumm (`prefetch ''`, `is_available True`) | gefixt |
| R16-05 | P2 | `OverflowError` (`.inf`) in `_load_settings` verwarf die restliche Config | gefixt |
| R16-04 | P2 | Mutations-Kill-Quote 50 % (6 zentrale Invarianten ohne Test) | Tests ergänzt |
| R16-06 | P3 | `forget_content` hinterließ tote `superseded_by`-Verweise | gefixt |
| R16-07 | P3 | Reaktivierung über `replace_origins` ließ `skill` stehen | gefixt |
| R16-08 | P3 | Ausfall-Banner sprengte das Token-Budget (183 bei 160) | gefixt |
| R16-09 | P3 | `system_prompt_block` schwieg bei Diagnosefehler (Zweig unerreichbar) | gefixt |
| R16-10 | P3 | `'IP'` → „Anfrage bestand nur aus einem System-Block" | gefixt |
| R16-11 | P3 | `args=None` → roher AttributeError; `forget {}` → `deleted:false` | gefixt |
| R16-12 | P3 | `context` ohne Hinweis bei leerem Origin | gefixt |
| R16-13 | P3 | `wal_ursache` rief `fuser` ohne timeout | gefixt |
| R16-14 | P3 | Snippet-Default 250 vs. Schema „400" | gefixt |
| R16-15 | P3 | `import_all` meldete reparierte tote Verweise nicht | gefixt |
| R16-16 | P3 | `superseded_by` verlinkt ersatzlos verschwundene Chunks | gefixt (0.1.42) |
| R16-17 | P3 | Rollback A→B→A lässt B ohne Ablöse-Zeiger | gefixt (0.1.42) |
| R16-18 | P3 | Provider erbt nicht von `MemoryProvider` → kein `get_config_schema` | gefixt (0.1.43) |

## Nicht bestätigt (verworfen)

- **„P1: Migrationssicherung unvollständig"**: Code prüft Integrität, Zeilenzahl und
  benennt atomar um (`store.py:798-834`). Es fehlte der Test, nicht die Prüfung → in R16-04.
- **stats()-Cache veraltet**: `_file_stamp` über `mtime_ns` von DB und WAL, nachgemessen.
- **prune_superseded / forget_origin hinterlassen tote Verweise**: Kettenprobe, 0 tote.
- **readOnly bricht Turn-Pfade**: Hooks fangen; einziger echter Fall war der stille Ausfall
  (R16-03).
- **I/O-Retry, WAL-Heilung, Rollback ungetestet**: Mutanten sterben dort deterministisch.
- **Hook-Signaturen weichen ab**: 26 Host-Methoden, keine Abweichung; Live-WAL-Heilung
  (WAL+SHM unter laufendem Store gelöscht) heilt und bleibt integer.

## Datenlage (Produktionskopie, vor den Fixes)

```
entries 24.701 / gültig 24.515      0 doppelte (origin,position)
0 tote superseded_by                0 FTS-Drift (entries == entries_fts)
0 Dubletten (hash,origin)           0 leere created_at/position
```

## Artefakte

- `tests/test_runde16.py` (20 Tests), angepasst: `test_runde14_store.py` (R14-06),
  `test_provider_edges.py` (system_prompt_block), `test_runde14_p3.py` (Lock-Patch).
- Rohbelege: `~/.hermes/cache/scratch/r16/proben.md`, `findings.md`, `findings_eigen.md`,
  `memory_copy.db` (Konsistenzkopie), `repro/` (Subagenten-Repros).
- Nebenbefund Infrastruktur: code_intel war erneut ohne tree-sitter (Env-Rebuild);
  nachinstalliert in der aktiven Runtime-venv.

## Nachtrag 0.1.42

R16-16 und R16-17 sind im Nachtrag gefixt (Commit 8d6eaf9): Das Link-UPDATE läuft über
die in diesem Lauf tatsächlich geschlossenen Hashes statt über die Position, der
`zurueck`-Zweig verlinkt die reaktivierte Fassung. Helfer `_verlinke_abgeloeste()` statt
zweier Kopien des UPDATEs. 5 Tests in `tests/test_runde17.py`. R16-18 folgt in 0.1.43
(siehe Nachtrag 2).

## Nachtrag 2 — 0.1.43

R16-18 ist geschlossen: `Fts5MemoryProvider` erbt von `agent.memory_provider.MemoryProvider`
(Standalone-Fallback `object`), `get_config_schema()` liefert die 13 Felder aus `DEFAULTS`
plus `CONFIG_FELDER` (Typ, Grenzen, Beschreibung), `read_config_fields()` die effektiven
Werte, `write_config_fields()` typisiert/löscht/weist Müll mit `ValueError` ab,
`save_config()` delegiert. Host-Ladepfad geprüft:
`plugins.memory.load_memory_provider("fts5_memory")` liefert den Provider mit 13 Feldern.
7 Tests in `tests/test_runde18.py`.

Damit ist Runde 16 vollständig abgearbeitet: 18 Befunde, 18 gefixt, 0 offen.

## Gates

pytest 600 grün · Coverage 95,62 % (Gate 90) · Ruff „All checks passed" ·
`verify.sh` Exit 0 (Provider aktiv, Index < 24 h, Tool-Antwort < 6000 Zeichen).
