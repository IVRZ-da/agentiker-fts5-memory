# Bug-Hunt Runde 9 — fts5_memory 0.1.18 → 0.1.19

- **Datum:** 2026-11-22
- **Session:** `b026dbba-823`
- **Scope:** comprehensive
- **Baseline:** 338 Tests grün, Arbeitsbaum clean, Coverage 96,85 %, ruff sauber
- **Ergebnis:** 4 Befunde behoben (1× P1, 1× P2, 2× P3), 1× INFO dokumentiert
- **Neu:** 17 Tests in `tests/test_hunt_r9.py`, Gesamt 355 Tests

Schwerpunkt war der Code, den 0.1.18 selbst eingeführt hat (Home-Tags aus R7-8). Beide
Datenverlust-Zusicherungen aus R6/R7 waren dadurch wieder offen — dieselbe Klasse wie in
Runde 8, eine Ebene tiefer.

## Befunde

| ID | Sev | Datei:Zeile | Titel | Status |
|----|-----|-------------|-------|--------|
| R9-1 | **P1** | `store.py:1014` (`purge`) | Default-Lauf löscht getaggte Origins fremder Homes | fixed |
| R9-2 | P2 | `store.py:995`, `1038` | Anteilsprüfung rechnet ohne Tag-Strip → 0 % im Profil | fixed |
| R9-3 | P3 | `__init__.py:986` | Tool-Antwort bricht `max_chars` (Rahmen geschätzt) | fixed |
| R9-4 | P3 | `__init__.py:893` | Schema sagt `limit` default 6, Code liefert 4 | fixed |
| — | INFO | `__init__.py:552`, `96` | `on_profile_renamed` ohne Isolation-Guard; toter Check | dokumentiert |

### R9-1 (P1) — Default-Lauf löscht Origins fremder Homes

**Ursache.** `_unter_pfad()` entfernt seit 0.1.18 das Home-Präfix (`_origin_ohne_home`).
`purge_missing_origins()` prüfte die Keep-Mitgliedschaft dagegen mit `_norm_pfad(origin,
basis)` **ohne** Strip und löste den Origin anschließend über `_unter_pfad()` gegen die
eigene Wurzel auf. Damit galt `benchmark/skills/onlyprofile/SKILL.md` als
`<default>/skills/onlyprofile/SKILL.md`, stand im Default-Home nicht in `keep` und wurde
gelöscht.

**Messung** (`h9_purge_home.py`, echter Store, Default-Lauf):

    DB: skills/a/SKILL.md + benchmark/skills/onlyprofile/SKILL.md
    keep: Default-Dateien
    -> deleted = 1, verbleibend nur ['skills/a/SKILL.md']   (Profil-Eintrag weg)

**Fix.** Ein Origin gehört dem Home, das sein Tag nennt (`""` = Default-Home).
`store._origin_heimat()` klassifiziert, `store._origin_pfad()` liefert den Vergleichspfad
nur für Origins des eigenen Homes, sonst `None`. `purge_missing_origins(home_tag=…)`
bekommt den Tag vom Importer (`HOME_TAG`). Fremde Origins werden weder gelöscht noch in
der Anteilsprüfung mitgezählt.

**Nachmessung:** A Profil-Lauf räumt seine eigene Leiche (`deleted=1`), lässt Default-Origins
stehen; B Default-Lauf lässt den Profil-Origin stehen (`deleted=0`); C Default-Lauf räumt
seine eigene Leiche (`deleted=1`) — die Funktion ist nicht stillgelegt.

### R9-2 (P2) — Anteilsprüfung rechnet mit einer anderen Pfadform

**Ursache.** Für getaggte Origins lieferten die beiden Normalisierungen verschiedene
Pfade (`<home>/skills/x` vs. `<profil>/benchmark/skills/x`). Die Anteilsprüfung sah
deshalb 0 % statt ~97 % und sperrte jede Profil-Wurzel still.

**Messung** (`h9_purge_home.py`, Fall A vor dem Fix):

    nur 0 von 92 bekannten Origins unter .../profiles/benchmark/skills stehen noch
    in keep (0.0 %) — diese Wurzel wird NICHT aufgeraeumt

**Fix.** `bekannt` (aus `keep`) und `known` (aus der DB) laufen beide über
`_origin_pfad()`; `keep` darf Origins und absolute Pfade enthalten. Wurzel- und
Sperrprüfung nutzen `_unter_pfad_norm()` auf demselben Vergleichspfad.

**Einschränkung, ehrlich:** Im normalen Importer-Pfad ist `keep` selbst getaggt, dort war
die Rechnung symmetrisch falsch und fiel nicht auf (`profil_lauf_raeumt_auf` läuft auch auf
0.1.18 durch). Der Fehler wirkte bei absoluten `keep`-Pfaden — Aufrufer außerhalb des
Importers und Tests. Die Inkonsistenz zweier Normalisierungen war trotzdem die Wurzel von
R9-1 und ist jetzt beseitigt.

### R9-3 (P3) — Tool-Antwort bricht `max_chars`

**Ursache.** `size = len(text) + 120` schätzte den JSON-Rahmen. Er hängt aber an `skill`
und `source`; der Wrapper `{"results":…,"chars":…,"omitted":…}` fehlte ganz.

**Messung** (`h9_budget.py`, Provider mit `skill` = 300 Zeichen):

| Budget | snippet | Antwort | Ergebnis |
|--------|---------|---------|----------|
| 300 | 100 | 523 | +223 |
| 600 | 400 | 642 | +42 |
| 1000 | 4000 | 1043 | +43 |

**Fix.** Deckelung am fertigen Payload über `_kuerze_json(..., behalte_ersten=True)` —
misst exakt, kürzt Treffer statt sie zu verwerfen. `chars` ist jetzt die Summe der
ausgelieferten Content-Längen; geloggt wird die tatsächlich ausgelieferte Trefferzahl.

**Nachmessung:** 12 Kombinationen (600/1000/3000/6000 × 100/400/4000) alle ≤ Budget.
Budget 200 < Rahmen liefert `{"error": "toolMaxChars zu klein fuer dieses Tool"}` (83
Zeichen).

### R9-4 (P3) — Schema-Doku vs. Code

`DEFAULTS['maxHits'] = 4`, das Schema sagte „default 6". Gemessen: 6 passende Einträge,
Aufruf ohne `limit` → 4 Treffer. Die Beschreibung wird jetzt aus `DEFAULTS['maxHits']` und
`TOOL_LIMIT_MAX` gebildet.

## Geprüft ohne Befund

- **S024 ×4 (SHA1)** — Dedupe-Hashes über Inhalte, kein Krypto-Kontext. Falschtreffer wie
  in Runde 1–8.
- **`snippet=0`/`-1` liefert den vollen Chunk** — im Schema dokumentiert („0 = voller
  Chunk"), Verhalten korrekt; die Deckelung greift über `max_chars`.
- **`limit="viele"`** — kein stiller Default: `_int_arg` wirft, `handle_tool_call` fängt
  und liefert `{"error": …}`.
- **`chunk_markdown` / `_split_long` / `_nur_ueberschriften`** — Fortschritt garantiert,
  `max_chars` wird auch für einen 10-kB-Absatz ohne Trenner eingehalten.
- **`optimize()`** — `VACUUM` nur bei Freelist ≥ Schwelle, Lock wird geloggt statt zu
  werfen; `integrity_check` committet keine fremde Transaktion.
- **`replace_origins()`** — Reconciliation mit `seen` für Dateien, die auf null Chunks
  schrumpfen; Rollback getestet.
- **`miss_report.py`** — nur Lesezugriff; `--limit=-1` wäre in SQLite „unbegrenzt", der
  Log ist aber über `QUERY_LOG_MAX_ROWS` begrenzt (INFO, kein Befund).

## Verifikation

    python -m pytest tests -q --cov=. --cov-report=term-missing --cov-fail-under=90
    -> 355 Tests, Coverage 96,85 %, Gate 90 % erreicht
    ruff check .  -> All checks passed

Gegenprobe in einem `git worktree` auf 0.1.18 (`853b2bc`): 3 Verhaltens-Tests aus
`test_hunt_r9.py` fallen dort durch (R9-1 Integration, R9-1 Unit, R9-2 Anteilsprüfung).
