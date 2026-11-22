# Bug-Hunt Runde 7 — Regressionen im R6-Fix-Code

**Projekt:** `~/.hermes/plugins/fts5_memory` (Hermes-Memory-Provider, SQLite-FTS5)
**Stand bei Beginn:** HEAD `db73c5d`, Version 0.1.15, Tree sauber
**Baseline:** 290 Tests grün, Ruff sauber, Coverage 97 %
**Session:** `8d36562b-82e` (17 Findings)
**Methode:** Runde 6 hat 792 Zeilen in 8 Dateien geändert. Diese Runde jagt zuerst diesen
frischen Fix-Code. Drei Subagenten (Budget/Cap · Pre-Commit-Hook · Purge-Grenze) lieferten
27 Kandidaten; **jeder P0/P1/P2-Claim wurde selbst nachgemessen**, der Rest mit Messwert
verworfen.

## Befunde

| ID | Sev | Ort | Befund | Messwert |
|---|---|---|---|---|
| R7-3 | **P1** | `.githooks/pre-commit:105` | `--diff-filter=ACM` wirft Renames (`R`) und Typechanges (`T`) aus der Liste. `git mv` + kleine Änderung ist ein Rename; `main()` bricht bei leerer Liste mit `return 0` ab — **alle** Gates übersprungen. | `git mv r_täst.py r_neu.py` + eine Zeile zu `ghp_…` → `--diff-filter=ACM` **leer**, ohne Filter `r_neu.py`; Commit `exit 0`, `git show HEAD:r_neu.py \| grep -c ghp_` = **1**. Gleiches mit Syntaxfehler und `import os`. |
| R7-4 | **P1** | `store.py:922` | Der Leer-Guard prüft nur „keep komplett leer". Lesbares `memories/` + **leeres** `skills/` füllt keep und räumt den gesamten Skill-Bestand. Der Docstring nennt „leerer Skill-Baum" wörtlich als geschützt. | Prod-Kopie, `HERMES_HOME` mit 2 Memory-Blöcken und leerem `skills/`: **23.983 → 30 Zeilen**, `added=2`, keine Exception, eine Log-Zeile. |
| R7-1 | P2 | `__init__.py:950` | `Store()` wirft auf korrupter DB `DatabaseError`. `_store_instance()` ohne `try`; `prefetch()` → `""`, `system_prompt_block()` → `total=0` → `""`. Der Agent sieht „nichts gespeichert" statt „kaputt". | Seite 2 von 3.000 Zeilen überschrieben → `prefetch` **0 Zeichen**, `block` **0 Zeichen**, `handle_tool_call` → `{"error": "database disk image is malformed"}` (war schon sichtbar). |
| R7-5 | P2 | `.githooks/pre-commit:261` | Die pytest-Stufe filtert `p.suffix == ".py" and p.is_file()` — also gegen den **Arbeitsbaum**. Gestagte `.py` ohne Arbeitsdatei → Teststufe entfällt still. | A) Datei da, Test bricht → exit 1. B) identischer Index, `rm mod.py` nach `git add` → **exit 0**, „pre-commit ok (3 Dateien)", Blob im Commit = `return 2`. |
| R7-6 | P2 | `.githooks/pre-commit:89` | `out.decode("utf-8", "replace")` ignoriert PEP-263. Gültige latin-1-Datei wird als Syntaxfehler abgelehnt (False Positive blockiert Arbeit). | latin-1-Cookie-Datei: `py_compile` OK, Hook **exit 1** „invalid character U+FFFD" + ruff `invalid-syntax`. |
| R7-9 | P3 | `__init__.py:255` | `_cap_rows`: Reserve 80 Zeichen < realer JSON-Rahmen (260–330); der Wrapper `{"entries":…,"chars":…}` gar nicht gezählt. | content 9.000 / Budget 6.000 → **+180**; content 50.000 / Budget 20.000 → **+181**; mit langem Origin **+276**. |
| R7-10 | P3 | `__init__.py:276` | `je = max(40, budget // n)` koppelt die Untergrenze nicht an `budget`; der JSON-Rahmen von `context` (~91 je Eintrag) wird nicht mitgezählt. | n=11, budget=100 → **440** (+340); `context` mit `snippet=0` → **6.995** bei Budget 6.000. |
| R7-11 | P3 | `__init__.py:237` | `_truncate` kollabiert auf das erste Wort, wenn nach dem ersten Leerzeichen keins mehr folgt (Code/Base64/Minified). | `'chunk 5' + 9.000 Zeichen` → **8 Zeichen** (`'chunk 5…'`). Bestand: **0 von 12.962** Chunks > 500 Zeichen betroffen → latent. |
| R7-12 | P3 | `.githooks/pre-commit:114` | `if name.strip()` verwirft Dateinamen aus reinem Whitespace — für alle Gates unsichtbar. | Datei `' '` mit `ghp_`-Token → `filter` liefert `' \|'`, Commit **exit 0**, Token drin. |
| R7-13 | P3 | `.githooks/pre-commit:88` | `git show f":{rel}"` deutet `1:foo.py` als Stage-1-Blob von `foo.py` → exit 128, Datei nie committbar. | `git add '1:foo.py'` → **exit 1**, 4× „Index-Inhalt nicht lesbar (git show exit 128)". |
| R7-14 | P3 | `.githooks/pre-commit:147` | Gestagter Symlink auf `*.py` wird als Link-Ziel-Text geparst und gelintet. | `ln -s mod.py link.py` → **exit 1**, `F821 Undefined name 'mod'`, `W292`, dauerhaft. |
| R7-15 | P3 | `importer.py:218` | Symlink-Datei/-Verzeichnis wird ohne Warnung aus dem Index geräumt (nur `chmod` warnt). | Symlink unter `skills/` → `stale=1`, Origin weg, **0 Warnzeilen**. Bestand: 0 Symlinks (2.457 `.md`). |
| R7-16 | P3 | `.githooks/pre-commit:274` | `print()` bricht bei ungültigem UTF-8 im Dateinamen mit `UnicodeEncodeError`; der Traceback ersetzt die Fehlerliste. | Datei `x\xffy.py` → exit 1, aber **Traceback** statt „Secret-Verdacht". |
| R7-17 | P3 | `store.py:899` | `under=""` (Default der öffentlichen Methode) heißt „alles außerhalb keep löschen"; `under=Path(...)` wirft `TypeError` nach `replace_origins`. | Prod-Kopie mit `keep` = 2 Memory-Origins → **23.983 → 28**; `under=Path` → `TypeError: 'PosixPath' object is not iterable`. |
| R7-18 | P3 | `store.py:906` | Ein Fremdpfad in `unterbrochen` zieht `commonpath` nach oben (`/home`) und schaltet das Aufräumen global und still ab. | `unterbrochen=["/tmp/fremd"]` → `basis=/home` → **deleted=0** bei 2 löschbaren Origins; String statt Liste (`"SK"`) iteriert Zeichen → ebenfalls 0. |
| R7-2 | P3 | `store.py:495` | `user_version > SCHEMA_VERSION` setzt `_migrated=True` ohne Strukturprüfung; `last_error` bleibt `None`, nur `logger.warning`. | `user_version=99`: Suche 5 Treffer, `add` ok, `user_version` bleibt 99 (R6-7 hält), kein Stempel. Mit fehlender Spalte: `search` setzt Alarm (sichtbar), `list_recent` wirft (vom Tool gefangen). |
| R7-8 | P3 | `importer.py:272` | Relative Skill-Origins (`skills/<kat>/<skill>/SKILL.md`) kollidieren zwischen zwei Homes: fremder Lauf **ersetzt** den Inhalt statt zu schützen. | Zwei `HERMES_HOME`, gleicher Relativpfad → `removed=1 added=1`, Inhalt A (Port 1111) → B (Port 2222). 145 gleiche Pfade in `~/.hermes/profiles/benchmark`; kein Cron dort → latent. |

## Korrektur an Runde 6

R6 (Report Zeile 35) hatte notiert: *„Rename umgeht das Secret-Gate … mit geändertem
Inhalt erkennt git `D`+`A`, das Gate prüft `A` → exit 1, Secret gefangen. Nicht
ausnutzbar."* Das gilt nur für Änderungen über der Ähnlichkeitsschwelle. Bei **einer**
von 20 geänderten Zeilen meldet git `R` (75–93 %), der Pfad fehlt in `--diff-filter=ACM`
und **kein** Gate läuft. Aus dem verworfenen Kandidaten wurde R7-3 (P1).

## Geprüft und verworfen (mit Messwert)

| Kandidat | Warum verworfen |
|---|---|
| `-z`-Parsing für Leerzeichen/Zeilenumbruch/Quote/Backslash im Namen | `täst.py`, `mit leerzeichen.py`, `neu\nzeile.py`, `qu"ote\back:x.py` → jeweils exit 1, Treffer korrekt gemeldet. Nur Whitespace-only (R7-12) fiel durch. |
| Index vs. Arbeitskopie generell | Secret gestagt / Arbeitsdatei clean → exit 1 (richtig); umgekehrt → exit 0 und Secret **nicht** im Commit. R7-5 betrifft nur die Teststufe. |
| ruff-`--stdin`-Verdrahtung | Shim-Nachweis: genau ein Prozess pro Datei, genau ein stdin-Strom, `--stdin-filename` relativ; `per-file-ignores`, `select` und `target-version` greifen. Kein Befund. |
| Exclude-Bypass über `build/`/`tests/` | Mit `--stdin-filename` und ohne `--force-exclude` greift der Default-Exclude nicht — Datei wird geprüft. Kein Bypass. |
| Exit-Codes aller Hook-Pfade | Jeder Fehlerpfad endet `!= 0`; kein `set -e`/Pipe-Problem (reines Python, `sys.exit(main())`). |
| `git commit -a`, Partial commit, `git add -N` | `-a` prüft korrekt; Partials prüfen nur die committeten Pfade; `-N` verweigert git selbst. |
| `commonpath`-`ValueError` im Produktivpfad | Alle Argumente laufen durch `abspath`; gemischt absolut/relativ ist unmöglich, leere Sequenz ist gegardet. Bleibt Windows-Restrisiko (nicht gefiled). |
| Symlink-`HERMES_HOME` → Datenverlust | Beide Richtungen: `stale=0`. Es entstehen Duplikate/Leichen, nichts wird gelöscht. |
| `basis=dirname` lässt relative Origins fälschlich „darunter" fallen | `under=[SK, SK/references]` → `basis` weiter oben → `deleted=0` (Leiche, kein Fehl-löschen). |
| `_unter_pfad`-Ausbruch mit `..` | `skills/../b`, `skills/../skills-alt` korrekt klassifiziert. |
| `_cap_rows` ohne `content`-Feld | Nicht erreichbar: `list_recent` selektiert `content` immer, einziger Aufrufer. |
| `budget = 0` | `or 6000` fängt die 0 ab; nur negative Werte kommen durch (`max(1, -5)` = 1). |
| `_budget_texte` bei leerer Liste | `if not texte: return texte` — korrekt. |
| Ungültiges UTF-8 durch den Schnitt | `str`-Slicing erzeugt keinen invaliden Bytestrom; nur Glyph-Layout (INFO, nicht gefiled). |
| `origin="tool"` mit `source='memory'/'skill'` (7 Zeilen) | Datenaltlast, kein Grenzfehler; in `PROTECTED_ORIGINS` und damit unsterblich — bewusst. |
| Doppelte Warnzeilen bei zwei `_iter_md_unter`-Läufen | Funktional harmlos (INFO); die neue Symlink-Warnung kann ebenfalls doppelt erscheinen. |
| Fehlende `ruff`/`tests/` → Gate entfällt (fail-open) | In der Hook-Doku als gewollt beschrieben; kein Befund. |

## Muster dieser Runde

**Drei P1/P2-Befunde sitzen genau in dem Code, der den letzten Befund schließen sollte:**

- R7-3 schließt R6-1 (stiller Datei-Skip) — und öffnet dieselbe Lücke über `R`/`T`.
- R7-4 schließt R6-2/R6-6 (Purge-Grenze) — und lässt den im Docstring versprochenen
  „leeren Skill-Baum" offen, mit dem größten Schaden der Runde (99,9 %).
- R7-1 ist die Fortsetzung von R6-3/R6-4 (Alarm statt Stille) auf der Ebene davor:
  wenn der Store gar nicht öffnet, greift keine der beiden Schutzmeldungen.

Dazu ein Muster über die Runden hinweg: **Runde 6 hat einen verworfenen Kandidaten
(Rename-Bypass) mit einem Testfall begründet, der nur die halbe Bedingung abdeckte.**
Verworfene Kandidaten brauchen denselben Messaufwand wie gefilete.

## Fix-Stand

Alle P1/P2 und die billigen P3 sind behoben (Commit folgt): `--diff-filter=d`, Wurzel-Leer-Schutz
pro Wurzel, `_store_fehler`-Meldung, `is_file()`-Entkopplung, `decode_source`, echte
Rahmenreserve, budget-gekoppelte Textverteilung, Truncate-Kollaps, `if name`, `":./"`,
Symlink-Modus, Symlink-Warnung, `stdout`-reconfigure, `under`-Guard + `PathLike`,
`gesperrt`-Filter, `normpath` in `_unter_pfad`.

**Offen:** R7-8 (relative Skill-Origins zwischen Homes) — braucht einen Home-Tag im
Origin-Key und eine Migration der 2.012 relativen Origins. Eigene Runde.

## Tests

313 (290 → 313), Coverage 97 %, Ruff sauber. Neu: `tests/test_hunt_r7.py` (23 Tests).
Drei bestehende Tests kodierten das alte Verhalten und wurden umgestellt:
`test_purge_missing_origins_entfernt_geloeschte_dateien`,
`test_purge_mit_teilweiser_keep_liste_loescht_den_rest` (beide jetzt `under="/"`) und
`test_r6_2_echt_verwaister_eigener_origin_wird_weiter_geloescht` (keep enthält jetzt eine
existierende Datei unter `memories/`).
