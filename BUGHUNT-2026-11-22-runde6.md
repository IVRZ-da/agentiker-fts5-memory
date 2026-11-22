# Bug-Hunt Runde 6 — Regressionen im R5-Fix-Code

**Projekt:** `~/.hermes/plugins/fts5_memory` (Hermes-Memory-Provider, SQLite-FTS5)
**Stand bei Beginn:** HEAD `e7b173b`, Version 0.1.14, Tree sauber
**Baseline:** 271 Tests grün, Ruff sauber, Coverage 97 %, Recall `bench.py --k 4` 86,7 %
**Session:** `f9f8208e-0b9` (11 Findings, alle `verified`)
**Methode:** Runde 5 hat 1107 Zeilen in 12 Dateien geändert. Diese Runde jagt gezielt den
frischen Fix-Code. Drei Subagenten (Store / Provider / Importer+Pre-Commit) lieferten
47 Kandidaten; **11 davon habe ich selbst nachgemessen und gefiled**, der Rest wurde mit
Messwert verworfen.

## Befunde

| ID | Sev | Ort | Befund | Messwert |
|---|---|---|---|---|
| R6-1 | **P1** | `.githooks/pre-commit:79` | `staged_files()` liest `git diff --cached --name-only` ohne `-z`. Git quotet Nicht-ASCII-Pfade (`"t\303\244st.py"`), `staged_text()` bekommt exit 128 und gibt `None` — **alle** Gates überspringen die Datei still. | `täst.py` mit `ghp_…`-Token **und** Syntaxfehler → `git commit` exit **0**, „✓ pre-commit ok", Token committet. Kontrolle `ok_ascii.py` → exit 1, Secret gefangen. |
| R6-2 | P2 | `store.py:758` | `purge(under=HERMES_HOME)` ist ein Präfix auf Home-Ebene; Profile liegen physisch darunter. Ein Default-Home-Lauf löscht die Origins eines Profil-Laufs. | Lauf mit `HERMES_HOME=<home>/profiles/bench` legt den Origin an; Lauf mit `<home>` meldet „1 verwaist entfernt", Origin weg. Real: 5 Profile vorhanden, 0 Profil-Origins (latent). |
| R6-3 | P2 | `store.py:615` | `_migrate()` wertet `integrity_check()` nur auf `rebuilt` aus, nicht auf `checked`. Eine **übersprungene** Prüfung wird von `close()` als „sauber geprüft" gestempelt. | 100 Chunks, Index geleert → unter Sperre geöffnet (`checked=False`) → Stempel; sauberer Neustart: `stamp_matches=True`, `search`=**0 Treffer**, `last_error=None`, `integrity_check(rank=1)=False`. |
| R6-4 | P2 | `__init__.py:590` | Der `SUCHINDEX`-Alarm aus einer gescheiterten Schema-Init fällt unter die steckenden Alarme; `prefetch()` liefert bei gesetztem `last_error` einen Banner statt Treffern. | Store **unter** der Sperre angelegt (Provider-Init während des 04:30-Reindex) → danach 3 Suchen mit je 1 Treffer, `last_error` unverändert, `integrity_check` ok — `prefetch` liefert **146 Zeichen Banner, 0 Fakten**, für die restliche Prozess-Laufzeit. |
| R6-5 | P2 | `__init__.py:589` | `minScore` wird **vor** `includeSources` berechnet und gegen den besten Treffer aller Quellen normiert. Der Referenztreffer wird danach weggefiltert → die beiden R5-Fixes heben sich auf. | `includeSources="skill"` → 98 Zeichen; `+minScore 0.6` → 98; `+0.7` → **0**; `+0.8` → **0**. |
| R6-6 | P2 | `importer.py:176` | `os.walk` überspringt unlesbare Verzeichnisse stumm; `purge` wertet sie als gelöscht. | `skills/a` (1 Eintrag) `chmod 000` + Lauf → „0 neu, 0 ersetzt, **1 verwaist entfernt**", **0 Zeilen stderr**, Eintrag weg. Unlesbare Einzeldatei bleibt erhalten (Asymmetrie). |
| R6-7 | P3 | `store.py:452` | `_schema_aktuell()` erkennt `user_version > SCHEMA_VERSION` korrekt als „nicht meine", `_init_schema` schreibt danach aber bedingungslos `user_version=3`. | DB mit `user_version=4` → nach Öffnen **3**, danach `_schema_aktuell()=True`. Zusatz: `user_version` 0 (jede DB vor 0.1.14) wird nie gestempelt. |
| R6-8 | P3 | `__init__.py:790` | `budget = max(200, min(wert, budget_max))` — die Untergrenze steht außen und überschreibt eine kleinere Konfiguration. | `toolMaxChars=100`, 20 Treffer → **191 Zeichen** (Cap 100 erwartet). |
| R6-9 | P3 | `__init__.py:868` | R5-12 deckelte nur `search`. `fts5_memory_list` und `fts5_memory_context` haben keine Obergrenze. | 200 Einträge: `search limit=100000` → 4834 Zeichen (gedeckelt), **`list limit=100000` → 33.595 Zeichen**. |
| R6-10 | P3 | `importer.py:186` | Nur Symlink-**Verzeichnisse** werden gefiltert. Ein Symlink unter `references/` auf eine Datei außerhalb des Baums wird verfolgt und indiziert; der Origin ist der Link-Pfad und damit von `purge` geschützt. | `<home>/outside/geheim.md` („GEHEIMER INHALT 4711") → Symlink nach `skills/demo/references/link.md` → **1 Eintrag** mit „GEHEIMER" im Index. |
| R6-11 | P3 | `store.py:763` | Die Purge-Grenze prüft `os.path.isabs(origin)`; Nicht-POSIX-Origins gelten als „nicht absolut" und werden unabhängig von `under` immer gelöscht. | `purge(... under="/home/ich")` entfernt 3 von 5: `C:\Users\x\MEMORY.md`, `../fremd/MEMORY.md`, `~/alt/MEMORY.md`. |

## Geprüft und verworfen (mit Messwert)

| Kandidat | Warum verworfen |
|---|---|
| FTS5-Query-Syntax (Subagent + eigener Scan) | 31 Eingaben (Quotes, `*`, `NEAR`, `AND`, `^`, `--`, SQL-Injection, NUL, Emoji, CJK, 5000 Zeichen, nur Stoppwörter): **0 Exceptions**, `entries`/`entries_fts` danach 6/6, `last_error=None`. `query_terms()` whitelistet alphanumerisch, bevor etwas in MATCH geht. |
| FD-Leak über Thread-Turns | 50 Turns aus je einem frischen Thread: **+3** Deskriptoren, `close()` räumt ab (30 → 33 → 27). |
| `close(write_stamp=False)` maskiert die Original-Exception | `ValueError: Originalfehler-Marker` kommt auch bei gehaltener EXCLUSIVE-Sperre unverändert an (0,0 s). |
| Rename umgeht das Secret-Gate (`--diff-filter=ACM` schließt `R` aus) | Mit geändertem Inhalt erkennt git `D`+`A`, das Gate prüft `A` → exit 1, Secret gefangen. Nicht ausnutzbar. |
| Symlink außerhalb ohne `references/` | Eine beliebige `.md` in einem Skill-Verzeichnis wird gar nicht importiert (nur `SKILL.md` und `references/**/*.md`) — deshalb greift R6-10 nur im `references/`-Pfad. |
| `_ist_sperre()`-Matrix | 14 konstruierte Meldungen korrekt klassifiziert; kein Migrations-/Datenverlustfehler geht als Sperre durch. |
| Halbfertiges Schema / einzeln fehlende Objekte | 30/30 Varianten heilen zu einem konsistenten Index (auch gedroppte `entries_fts`). |
| `replace_origins` mit doppelten Hashes | Der `soll`-Dict kollabiert Duplikate, der Impact ist aber nicht messbar (identischer Text) → INFO, nicht gefiled. |
| Test-Suite öffnet die Produktions-DB | **Verworfen**: alle `Fts5MemoryProvider`-Fixtures setzen `dbPath` auf `tmp_path`. Die beobachtete WAL-Änderung stammt von der laufenden Plugin-Instanz dieser Session, nicht von pytest. |

## Muster dieser Runde

**Sechs der elf Befunde sind Regressionen aus Runde 5** (R6-1, R6-2, R6-3, R6-4, R6-5, R6-11),
R6-6/R6-10 sind alte Klassen, die erst durch den neuen Walk sichtbar wurden. Der Fix-Marathon
hat mehr Oberfläche erzeugt, als er geschlossen hat — und drei davon (R6-3, R6-4, R6-5) sind
genau die Stellen, an denen zwei Fixes gegeneinander arbeiten:

- R6-5: Filter vor Normierung → beide Fixes neutralisieren sich.
- R6-3: „nicht prüfbar" wurde als `ok=False` korrigiert, aber niemand liest das Flag.
- R6-4: der neue Fehlertext landet in der Alarm-Klasse, die nie geräumt wird.

## Empfohlene Fix-Reihenfolge

1. **R6-1** zuerst (P1, einziger Weg in einen Commit an allen Gates vorbei) — `-z` plus
   `b"\0"`-Split in `staged_files()`, dazu `staged_text()` bei `code != 0` nicht mehr
   stillschweigend überspringen, sondern den Commit abbrechen.
2. **R6-2/R6-11** zusammen (beide `purge`-Grenze): `under` durch die tatsächlich gescannten
   Wurzeln ersetzen und alles außerhalb behalten statt löschen.
3. **R6-3** (Stempel nur bei `checked=True`) — verhindert den dauerhaft unsichtbaren
   Indexschaden, ist Voraussetzung für R6-4.
4. **R6-4/R6-5** (Alarm-Klasse und Reihenfolge Filter→Normierung).
5. **R6-6** (Walk meldet unlesbare Verzeichnisse an `purge`, statt sie als gelöscht zu werten).
6. Rest (R6-7 … R6-10) als Sammelcommit.

## Nebenbefund, nicht gefiled

`integrity_check(rank=False)` meldet `ok=True` auf einem komplett leeren FTS-Index (nur die
Docsize-Prüfung `rank=1` merkt es). Das ist dokumentiertes Verhalten („Vorprüfung"), aber ein
Aufrufer, der `rank=False` als Gate nutzt, bekommt eine falsche Freigabe. Als INFO notiert.
