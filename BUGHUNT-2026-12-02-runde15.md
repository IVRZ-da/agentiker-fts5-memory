# Bug-Hunt Runde 15 — agentiker-fts5-memory

- **Datum:** 2026-12-02
- **Version:** 0.1.38 (HEAD b99deb9), 538 Tests grün
- **Session:** `5b18d844-4e8` (comprehensive)
- **Ansatz:** Diff-first auf `67d3dc1..HEAD` (die drei R14-Fixwellen, 1333 Zeilen) plus
  dynamische Proben gegen eine **Kopie** der Produktions-DB (40 MB, 24.612 Zeilen).
  Produktions-DB nie direkt geöffnet; read-only-Werkzeuge über `mode=ro`.

**Ergebnis: 8 Befunde (0×P0, 0×P1, 2×P2, 4×P3, 2×INFO), 7 Scan-Treffer als false positive
verworfen.** Die R14-Fixwellen halten ihren Zweck: WAL-Schutz, Purge-Sicherheit, read_only
gegen den Halter und die ehrlichen Exit-Codes sind mit Gegenproben bestätigt.

**Status: alle 8 gefixt.** R15-01/02 in **0.1.39** (Commit `4a74170`), R15-03 bis R15-08 in
**0.1.40** (Commit `6b669f2`). Suite 568 grün, Coverage 95,01 %, unabhängiges
unit-test-Review je Welle 8/8 PASS, `verify.sh` Exit 0, Forgejo + GitHub gepusht.
Zusatzbefund bei R15-04: `_insert_rows` blockierte mit `WHERE valid_until <> ''` auch den
Positions-Update einer **offenen** Zeile — nach dem Umsortieren einer Datei standen zwei
Chunks auf `position 1` (`neighbors()` falsche Umgebung). Klausel entfernt (0.1.40).

## Befunde

| ID | Sev | Datei:Zeile | Kern |
|---|---|---|---|
| R15-01 | P2 | `__init__.py:336` (+DEFAULTS 32) | `readOnly` fehlt in DEFAULTS → `memory.fts5Memory.readOnly` wird still verworfen, Provider öffnet immer RW |
| R15-02 | P2 | `store.py:2091` / `verify.sh:75` | `stats.by_skill`/`by_scope` hart auf 15 gekappt, ohne Gesamtzahl — verify meldet „Skills: 15" bei 175 |
| R15-03 | P3 | `store.py:1172` | `add()` reaktiviert eine geschlossene Fassung, ohne die gültige zu schließen → zwei gültige Fassungen |
| R15-04 | P3 | `store.py:1138` | Reaktivierung übernimmt `scope/skill/source/position/created_at` der alten Zeile nicht |
| R15-05 | P3 | `store.py:1833` | `prune_session_fakten` hinterlässt tote `superseded_by`-Verweise (R14-P3 nur in `forget()`) |
| R15-06 | P3 | `store.py:605` | `Store(":memory:", read_only=True)` → OperationalError, `abspath` macht daraus Dateiname `:memory:` im CWD |
| R15-07 | INFO | `tools/v11_diagnose.py:150` | `store.close()` nicht im `finally` |
| R15-08 | INFO | `verify.sh:54` | Plugin-Zeile hängt am Tabellenformat von `hermes plugins list`, '?' ohne `defekt` |

### R15-01 (P2) — `readOnly` ist als Config-Option wirkungslos

`_load_settings()` übernimmt nur Keys, die in `DEFAULTS` stehen (`if key not in cfg: continue`).
`readOnly` steht dort nicht, wird aber in `_store_instance()` gelesen:
`bool(self._settings.get("readOnly"))` → immer `False`. Ein `readOnly: true` in der
config.yaml wird still ignoriert, während CHANGELOG 0.1.36 (Z. 87-88) sagt: „`provider` kennt
`readOnly`". Beleg `p7_config.py`: mit gefakter Config kommt `prefetchTokens: 111` und
`snippetChars: 0` an, `readOnly` fehlt komplett.

**Fix:** `"readOnly": False` in `DEFAULTS`; die Typkonvertierung (Z. 344-352) liest auch
`"false"` als `False`. Danach README ergänzen: readOnly = nur lesende Instanz (Tools `add`/
`forget` antworten dann mit „attempt to write a readonly database").

### R15-02 (P2) — `stats()` kappt by_skill/by_scope auf 15, verify.sh meldet daraus „Skills: 15"

`store.py:2087-2096`: `by_scope` und `by_skill` mit `ORDER BY 2 DESC LIMIT 15`, ohne
Gesamtzahl daneben. Nur `by_source` bekam in R14-P3 ein `sources`-Feld. Live: 175 distinkte
Skills, 211 scopes, `stats()['by_skill']` hat 15 Einträge. `verify.sh:75` druckt
`len(stats['by_skill'])` → „Skills: 15". Eine halb importierte DB (10 Skills) sieht damit
genauso aus wie eine vollständige — genau der Bestandseinbruch, den der Check zeigen soll,
bleibt unsichtbar. Beleg `p9_stats_prune.py` (300 Skills → 15 Einträge, 780 Zeichen JSON).

**Fix:** `skills_gesamt`/`scopes_gesamt` analog `sources` ergänzen, `verify.sh` auf die
Gesamtzahl umstellen. Kappen bleibt (Budget), aber messbar statt still.

### R15-03 (P3) — `add()` reaktiviert, ohne die aktuelle Fassung zu schließen

`store.py:1172-1174`:
`ON CONFLICT(hash, origin) DO UPDATE SET valid_until='', superseded_by=0 … RETURNING id`.
Ist die Zeile eine **geschlossene alte Fassung**, wird sie wieder gültig, während die neue
gültige Fassung offen bleibt (nur `replace_origins` schließt sie). Ergebnis: zwei gültige
Fassungen im selben Origin, beide in `search()`; die reaktivierte Zeile behält
`superseded_by=<neue Fassung>` und ist gleichzeitig gültig. Beleg `p6_store.py`:
`offene Zeilen [(1,'A Inhalt'), (2,'B Inhalt')]`, „ANZAHL gültiger Fassungen: 2".

Erreichbarkeit: `fts5_memory_add` setzt `origin="tool"` fest (live 0 geschlossene tool-Zeilen),
aber `Store.add`/`add_many` sind dokumentierte API und `on_memory_write` schreibt mit
`origin="memory-tool"`.

**Fix:** Bei Reaktivierung die offenen Zeilen desselben Origins mit anderem Hash schließen;
oder `add()` nur für Sammeltöpfe reaktivieren lassen.

### R15-04 (P3) — Reaktivierung übernimmt geänderte Metadaten nicht

Dasselbe `DO UPDATE` (1138-1154 `_insert_rows`, 1172-1174 `add`) setzt nur
`valid_until`/`superseded_by`. `scope`, `skill`, `source`, `position`, `created_at` bleiben
die der alten Zeile. Bei `replace_origins` verschiebt sich der Chunk im Dokument → `position`
bleibt alt → `neighbors()` liefert die Nachbarn in falscher Reihenfolge. Beleg `p6_store.py`:
`X1` blieb `source='project'`, obwohl der Lauf `source='reference'` übergab.

**Fix:** `DO UPDATE SET …, scope=excluded.scope, skill=excluded.skill, source=excluded.source,
position=excluded.position` (created_at bewusst behalten: „seit wann existiert dieser Text").

### R15-05 (P3) — `prune_session_fakten` hinterlässt tote `superseded_by`-Verweise

`store.py:1833ff` löscht alte Sitzungszeilen per DELETE. Den Verweis-Reparaturpfad, den
R14-P3 für `forget()` eingebaut hat, hat prune nicht. Beleg `p9_stats_prune.py`: nach prune
`{'id': 602, 'superseded_by': 601}`, Ziel gelöscht → Verweis tot. Wirkung: nur
Diagnose/Historie, kein Suchverlust.

**Fix:** Wie in `forget()`: `UPDATE entries SET superseded_by=0 WHERE superseded_by IN (…)`
vor dem DELETE.

### R15-06 (P3) — `Store(":memory:", read_only=True)` bricht und kann eine Fremddatei lesen

`store.py:605` baut `"file:" + os.path.abspath(db_path) + "?mode=ro"`. Mit `":memory:"` wird
daraus `file:/<cwd>/:memory:?mode=ro` — eine gewöhnliche Datei im Arbeitsverzeichnis. Fehlt
sie: `OperationalError: unable to open database file`; existiert eine Datei dieses Namens,
liest der Store **sie** statt einer leeren In-Memory-DB. Beleg `p1_readonly.py` Fall D.

**Fix:** `if self.read_only and self.db_path == ":memory:": raise ValueError(...)`.

### R15-07 (INFO) — `v11_diagnose.py` schließt den Store nur im Erfolgsfall

Der R14-14-Fix hängt `store.close()` hinter die JSON-Ausgabe, nicht in ein `finally`. Bricht
`diagnose()` ab, bleibt die read-only-Verbindung bis zum Prozessende offen.

### R15-08 (INFO) — `verify.sh` leitet die Plugin-Zeile aus dem Tabellenformat ab

`grep -o 'fts5_memory  *│ [a-z]*'` — bei geänderter Tabelle steht dort `?`, ohne `defekt`.
Der harte Check bleibt `memory.provider`; kosmetisch grün.

## Widerlegt / kein Befund

- **R14-01 WAL-Schutz hält.** `p3_walrace.py`: WAL unlinken, dann `stats()` → Verbindungen
  werden verworfen, `add` danach für eine fremde Verbindung sichtbar (301/301).
- **Kein Datenverlust im Prüf-Fenster.** `p4_fenster.py` (WAL wird per Patch genau nach
  `_wal_besitz_pruefen` gelöscht): SQLite legt die WAL neu an, der Fakt ist lesbar (2/2).
  Der bedingungslose Stempel am Ende des Decorators schadet nicht.
- **read_only schädigt den Halter nicht.** `p2_halter.py`, 3 Runden + 5 Leser unter
  Schreiblast: WAL-Inode stabil, kein Checkpoint, Halter schreibt weiter.
- **R14-07 Purge ungefährlich.** `importer.py --db live_kopie.db`: 214 neu, 56 geschlossen,
  **0 gelöscht**. `_origin_pfad` schützt `tool`, `memory-tool`, `session:…`, absolute Pfade.
- **FTS bleibt konsistent.** Trigger `entries_ai/ad/au` vorhanden (external content); DELETE
  (prune/forget) räumt den Index mit, UPDATE von `valid_until` fasst ihn bewusst nicht an.
- **Tool-Budget hält.** `max_chars` 1/5/50 → ehrliches Fehler-JSON („minChars 161"),
  199 → 199 Zeichen, `10^9` → 1699; `snippet` 0/1/250/5000/-3 alle gültig.
- **`_load_settings` typisiert Bools korrekt** (String „false" → `False`) — der Fehler in
  R15-01 ist die fehlende DEFAULTS-Zeile, nicht die Konvertierung.
- **read_only-Provider funktioniert**: `prefetch` (mit queryLog) liefert Blöcke,
  `add`/`forget` antworten ehrlich, `on_memory_write` wirft nicht.
- **Live-Daten konsistent**: 0 offene Zeilen mit `superseded_by<>0`, 0 tote Verweise,
  0 doppelte offene Inhalte je Origin.
- **verify.sh**: Exit 0 im Normalzustand, Exit 1 bei fehlendem HOME/DB, Abschnitt 2/3 nur auf
  der Kopie (R14-02/03 halten). `restart-and-verify.sh` prüft `PROBLEM=` und `id=` (R14-11).

## Scan-Triage (7 Treffer, alle false positive)

- `S021` 3× `tools/konflikt_inventur.py` (Z. 71/115/120): konkateniert werden zwei interne
  Konstanten (`" WHERE valid_until=''"`, `" AND valid_until=''"`), gebaut aus
  `PRAGMA table_info` — kein Argument, keine Platzhalter möglich.
- `S024` 4× (`importer.py:10`, `store.py:185`, `store.py:1157`, `tests/test_store.py:280`):
  SHA1 ist der Dedupe-Schlüssel über den eigenen Inhalt, kein Passwort-Hash. Eine Kollision
  würde einen Fakt als Duplikat verwerfen — theoretisches Restrisiko, keine Sicherheitsgrenze.

## Artefakte

`/home/jo/.hermes/cache/scratch/r15/`: baseline.md, store.md, tools.md, scripts.md,
proben.md, findings.md, p1–p9*.py, live_kopie.db, baseline_pytest.log, verify_normal.log,
verify_sandbox.log, diff_store.py.diff, diff_rest.py.diff.

## Empfohlene Reihenfolge

1. R15-01 + R15-02 (P2, kleine Diffs, beide in `DEFAULTS`/`stats()`): 0.1.39.
2. R15-03/04 zusammen (gleiche SQL-Stelle in `add`/`_insert_rows`).
3. R15-05 + R15-06 + R15-07 + R15-08 als P3-Paket (0.1.40).
