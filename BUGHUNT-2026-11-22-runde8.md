# Bug-Hunt Runde 8 — agentiker-fts5-memory 0.1.16 → 0.1.17

**Datum:** 2026-11-22
**Session:** `067db38c-2c0` (comprehensive)
**Stand vorher:** 0.1.16, Tree sauber, 313 Tests grün
**Ergebnis:** 17 Befunde — 2x P1, 5x P2, 10x P3. Alle P1/P2 nachgemessen und behoben.
**Stand nachher:** 0.1.17, 333 Tests, Coverage 96,69 %

## Vorgehen

Runde 7 hatte 389 Zeilen Fix-Code in 8 Dateien hinterlassen. Diese Runde jagt zuerst
diesen Code — die Erfahrung aus R7: Befunde sitzen bevorzugt in dem Code, der den
letzten Befund schließen sollte. Drei der fünf P1/P2-Befunde bestätigen das.
Zusätzlich 3 Subagenten mit Messpflicht (Hook, purge, Budget); jeder P1/P2-Claim wurde
danach selbst nachgemessen, ein Subagent-Claim fiel dabei durch (siehe unten).

## Befunde

### R8-1 — P1 — `store.py:947` — purge löscht 88,9 % bei fremdem HERMES_HOME

Die DB-Origins sind **relativ** (`skills/admin-ui.../SKILL.md`): 2.013 von 2.015. Nur
`memories/MEMORY.md` und `USER.md` sind absolut. Relative Origins werden gegen
`basis` = gemeinsame Scan-Wurzel aufgelöst — es gibt keinen Home-Tag.

Ein Lauf mit fremdem `HERMES_HOME` (Profil `benchmark`, 87 statt 231 Skills) relativiert
damit alle DB-Origins gegen die **fremde** Wurzel, findet in `keep` nur die dort
vorhandenen Dateien und wertet den Rest als gelöscht.

```
DB-Kopie, keep/under des Profils benchmark:
rows:    23983 -> 2667    deleted=21316   (-88,9 %)
origins:  2015 -> 148
```

Der `leer`-Guard griff nicht, weil `benchmark/skills` 379 keep-Einträge liefert.
Kein automatischer Aufrufer (`fts5_reindex.py` setzt `HERMES_HOME` nicht), aber
`importer.py` ist als CLI dokumentiert und `HERMES_HOME` wird von Profil-Prozessen
gesetzt — eine Zeile genügt.

**Fix:** Anteilsprüfung je Wurzel. Steht weniger als die Hälfte
(`MIN_KEEP_ANTEIL = 0.5`) der dort bekannten Origins noch in `keep`, wird die Wurzel
nicht aufgeräumt; Warnung nennt Wurzel, Anteil und HERMES_HOME. Unter
`MIN_BESTAND_FUER_ANTEIL = 20` bekannten Origins ist der Anteil statistisch wertlos —
dort kein Eingriff (Tests mit kleinen Fixtures bleiben unberührt).

| Fall | vorher | nachher |
|---|---|---|
| fremdes Home (benchmark) | deleted=21.316 | **deleted=0** |
| teilrestauriert, 1 von 231 Skills | deleted=23.927 | **deleted=0** |
| legitim: eine Kategorie gelöscht | — | **deleted=2.138** (läuft) |

### R8-2 — P1 — `.githooks/pre-commit:226` — Teststufe prüft den Arbeitsbaum

Dieselbe Fehlerklasse, die R6-1 (Secret) und R7 (Ruff) geschlossen haben; die
Teststufe wurde nicht mitgezogen. `python -m pytest tests` läuft mit `cwd=ROOT`, also
gegen die Platte.

```
index mod.py = "x = 2"   worktree mod.py = "x = 1"
pytest  -> 1 passed      commit -> EXIT=0      git show HEAD:mod.py -> "x = 2"
```

Umgekehrt blockierte die R7-Änderung (entferntes `is_file()`) einen korrekten Commit:
Datei nach `git add` gelöscht → `ModuleNotFoundError`, exit 1.

**Fix:** `git checkout-index -a --prefix=<tmp>/`, dann pytest im Export mit
`cwd=<tmp>`. Nachgemessen: `FAILED tests/test_mod.py::test_x - assert 2 == 1`, exit 1.

### R8-3 — P2 — `__init__.py:247`/`:946` — Budget in Rohzeichen, Ausgabe ist JSON

`_cap_rows` kürzte `content` auf `platz - 1` **Rohzeichen**; `fts5_memory_context` zog
pauschal `45 + 91·n` ab. Escaping zählt aber mit: `"` → `\"` (2), `\x01` → `\u0001` (6).

```
_cap_rows(3x 2000x \x01, budget 6000)        -> 12.175 Zeichen  (+6.175)
context (5000x ", snippet=0, budget 6000)    -> 10.044 Zeichen  (+4.044)
```

**Fix:** `_kuerze_zeile()` bisektiert auf `len(json.dumps(...))`;
`_kuerze_json()` misst die fertige Antwort und kürzt von hinten
(`behalte_ersten` schützt den gesuchten Eintrag).

| Fall | vorher | nachher |
|---|---|---|
| `\x01` × 2000, budget 6000 | 12.175 | **5.995** |
| `"` × 5000 context, 6000 | 10.044 | **5.999** |
| `"` × 5000 context, 1000 | 1.771 | **999** |
| list 50×2000 `"`, 6000 | 11.814 | **4.157** |

Rest: `toolMaxChars: 100` → 119 Zeichen. Der Parent-Eintrag
(`id`/`source`/`scope`/`skill`) ist die Mindestantwort; darunter ist keine sinnvolle
Antwort möglich. Dokumentiert, nicht weggekürzt.

### R8-4 — P2 — `.githooks/pre-commit:34` — Secret-Gate blind für aktuelle Key-Formate

`sk-[A-Za-z0-9]{20,}` bricht am ersten Bindestrich ab; quoted-Zwang übersieht
`.env`-Zeilen.

```
OPENAI_API_KEY=sk-proj-<40x A>
PASSWORD=<21 Zeichen, unquoted>
-> "  ✓ pre-commit ok (1 Dateien)"  EXIT=0
```

**Fix:** `sk-[A-Za-z0-9_-]{20,}`, `gh[pousr]_`, und ein zweites Muster für unquoted
Zuweisungen mit `(?im)`. Nachgemessen: 6/6 Angriffsfälle gefangen, 6/6 legitime
Konstrukte (`os.environ["PW"]`, `get_token()`, `api_key: str | None`) unauffällig.

### R8-5 — P2 — `.githooks/pre-commit:96` — decode-Fallback war fail-open

```
'# -*- coding: utf-8 -*-' + Byte \xe4
python3 -c "import cook" -> SyntaxError
hook                     -> "✓ pre-commit ok"  EXIT=0
```

Der Code-Kommentar behauptete „dann meldet das Syntax-Gate den Fehler — fail-closed wie
vorher"; `utf-8/replace` macht daraus U+FFFD, und `ast.parse` gelingt.
**Fix:** `IndexUnlesbar("... Quelltext nicht dekodierbar")`.

### R8-6 — P2 — `.githooks/pre-commit:210` — ruff-Argument mit führendem `-`

```
Datei -x.py -> "ruff-Befunde in -x.py: error: unexpected argument '-x' found"
             -> EXIT=1, Commit dauerhaft blockiert
ruff check --stdin-filename=-x.py -   -> exit 0
```

**Fix:** `f"--stdin-filename={_rel(path)}"`.

### R8-7 — P3 — `.githooks/pre-commit:31` — ROOT aus `__file__`

`Path(__file__).resolve().parent.parent` stimmt nur in `.githooks/`. Nach
`cp pre-commit .git/hooks/` ist das Ergebnis `<repo>/.git`, alle git-Aufrufe laufen mit
`cwd=.git`:

```
4x "Index-Inhalt nicht lesbar (mod.py: git show exit 128)"  EXIT=1
```

**Fix:** `git rev-parse --show-toplevel` mit `cwd=Path.cwd()`, sonst `SystemExit`.

### R8-8 … R8-13 — P3

| ID | Ort | Befund | Fix |
|---|---|---|---|
| R8-8 | `store.py:933` | `leer`-Guard griff nur bei exakt null Quellen; 1 Skill → 23.927 Zeilen weg | durch R8-1-Anteilsprüfung abgedeckt |
| R8-9 | Hook | 4x identische „Index nicht lesbar"-Zeile | Dedupe über `msg not in errors` |
| R8-10 | Hook | `git diff --check`-Fehler als „Whitespace" etikettiert | exit 2 = Befund, sonst git-Fehler |
| R8-11 | Hook | `check_versions` las den Arbeitsbaum | über `staged_text()` aus dem Index |
| R8-12 | Hook | `ast.parse` bei NUL-Bytes: `lineno=None` | `exc.lineno or '?'` |
| R8-13 | `__init__.py:368`/`:1086` | `_snippet` lieferte `limit+1`; Banner 501 Zeichen bei Grenze 160 | Markierungen zählen gegen `snippetChars`; Pfad auf `~`, Fehlertext 120 |

## Verworfene Kandidaten (gemessen)

| Kandidat | Messwert / warum nicht |
|---|---|
| `Store.optimize()` sei toter Code (Docstring nennt es, `main()` ruft es nicht) | Widerlegt: `importer.py:353` ruft es innerhalb `import_all()`, wenn `geaendert > 0` |
| VACUUM läuft unnötig | Freelist 1.079/9.666 = 11,2 % < 15 % → korrekt übersprungen |
| Reindex-Cronjob kaputt | Lauf 04:30: `+536 -164 stale=312`, Integrität ok, Rotation greift |
| `basis` vor `leer`-Filter zu weit | In der divergenten 3-Wurzel-Konfiguration ist die weite Basis **schützend** (`deleted=0` statt Fehllöschung) |
| `..`-Origins, fremde absolute Origins | fallen nicht unter die eigene Wurzel |
| Rename-Quellpfad fehlt in `--diff-filter=d` | Liste = Zielpfad, Token gefangen (exit 1) |
| Symlink-/Typechange-Fälle | `.py`→Symlink exit 0 (korrekt), Symlink→`.py` exit 1 |
| `_rel()` für Pfade außerhalb | `git diff --cached --name-only -z` liefert nie absolute Pfade |
| `_budget_texte` Division durch Null / negatives Slicing | 0 Fälle in 100 Kombinationen |
| `ausgabe[0]`-IndexError im context | 0/30 Fälle (budget 1…20000 × span 1/3/5) |
| `handle_tool_call` Exception-Leak | 25 Fehlbedienungen → alle valides JSON |
| `_store_fehler`-Reset nach Erfolg | Banner verschwindet korrekt |
| Thread-Lock erzeugt mehrere Stores | 24 Threads → 1 Store |
| Arg-Länge bei vielen Dateien | 300 gestagte `.py` = 4,4 s, linear, kein E2BIG |

**Subagent-Claim, der die Nachmessung nicht überstand:** R8-7/ROOT (Task 1) wurde als
P1 gemeldet, weil ein Symlink-Install den Hook auf ein fremdes Repo zeigt. In dieser
Konfiguration (`core.hooksPath=.githooks`, kein Symlink) ist `ROOT == toplevel` —
eingestuft als P3-Härtung. Der Befund ist real, nur nicht der Auslöser: der scharfe
Fall ist `<repo>/.git` als ROOT bei Installation nach `.git/hooks/`, und der trat auch
in den Mini-Repos der Subagenten auf (`cwd`-Fehler in deren Messungen).

## Nachtrag 0.1.18 — die offenen Punkte sind erledigt

- **R7-8 (Origin-Kollision zwischen Homes)** behoben: `importer._home_tag()` stellt bei
  einem Nicht-Default-Home dessen Verzeichnisnamen voran (`benchmark/skills/...`), das
  Default-Home bleibt untagged — keine Migration der 2.013 Origins nötig.
  `store._origin_ohne_home()` entfernt das Präfix vor jedem Pfadvergleich.
  Nachmessung auf DB-Kopie: Benchmark-Lauf **`removed=0`** (vorher 1 → Inhalt
  überschrieben), 4.920 Zeilen unter `benchmark/`, 2.016 main-Origins unverändert.
- **`toolMaxChars` unter ~120** liefert jetzt eine Meldung, die ins Budget passt
  (83 Zeichen bei Budget 100) statt der entkernten Form mit 119.
- **Flaky Test** `test_hunt_r7.py:186` deterministisch: Header der DB wird zerstört
  statt eine Stelle in der Mitte gepatcht. 12 Läufe grün.

## Offen

Nichts aus dieser Runde. Die drei oben genannten Punkte sind in 0.1.18 erledigt.

Verbleibende Beobachtung ohne Befundcharakter: die gemeinsame DB enthält nach einem
Profil-Lauf beide Sätze (`skills/...` und `benchmark/skills/...`). Das ist gewollt —
eine DB, getrennte Herkunft — kostet aber Platz. Wer das nicht will, setzt für das
Profil `memory.fts5Memory.profileIsolation: true` (eigene Store-Datei pro Profil).
