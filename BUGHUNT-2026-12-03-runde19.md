# Bug-Hunt Runde 19 — fts5_memory 0.1.47 (03.12.2026)

**Auftrag:** neuer Bug-Hunt aufs fts5-memory-Plugin, Anschluss an Runde 18 (Fixstand 0.1.47, Commit 66a0944).
**Scout-Session:** `400c01f5-318` (project `/home/jo/dev/plugins/fts5_memory`)
**Datenbasis:** Produktions-DB 25.603 Zeilen (25.106 offen / 497 geschlossen), Snapshot 20:34, alle Messungen auf Kopien mit `mode=ro`.
**Baseline:** `pytest tests -q --no-cov` rc=0, `ruff check .` sauber, VERSION/plugin.yaml/pyproject 0.1.47, Live == Werkstatt.

## Vorgehen

1. Diff-first: `git diff 5ed43dd..HEAD -- store.py __init__.py` (3 Commits, 323 neue Zeilen der Wellen R18-15/16/18/21) gelesen, jede Änderung gegen Erwartung geprüft.
2. Drei parallele Tiefenanalysen (Schreibpfade/TX · Provider/Config · Mutationstests+Dateninvarianten), jeder Befund mit Frischprozess-Repro.
3. **Jeden P2-Selbstbericht der Subagenten selbst nachgemessen** — ein gemeldeter P2 (Commit bei leerer Kandidatenliste) war ein Mutant, kein Live-Bug und ist hier als Testlücke geführt.

## Befunde

### P2 — stiller Datenverlust / falsche Daten

| ID | Ort | Befund | Messung |
|----|-----|--------|---------|
| **R19-01** | store.py:2191-2192 | `relink_superseded` committet eine fremde offene Transaktion (`if conn.in_transaction: conn.commit()`); `rollback()` des Aufrufers danach wirkungslos. Reproduziert. | `in_transaction danach False`, fremde Zeile überlebt `rollback()`. |
| **R19-02** | store.py:1504-1505 | `replace_origins` hat dasselbe Muster, ungefixt. **R18-16 wurde nur an einer von drei Stellen umgesetzt** (add_many ✓, replace_origins ✗, relink ✗, add ✗ → R19-10). | identischer Repro: Caller-Zeile nach `rollback()` = 1. |
| **R19-09** | store.py:2162-2177 | `endet_gueltig()` bricht nach 10 Durchläufen ab (Startzeile mitgezählt). Echte Ketten mit 10–19 Gliedern gelten als Lücke. `relink_superseded(ketten=True, dry_run=False)` hängt dann den Kopf direkt ans Kettenende und überspringt alle Zwischenglieder. | Prod: 63 Kandidaten = **62 intakte Ketten** (10–19 Glieder, überwiegend `plan_follow/*`) + 1 echter Defekt. Auf einer Prod-Kopie: 63 Änderungen, davon 62 schädlich. Kette-12-Test: `kopf_zeigt_auf 13` statt 2. |
| **R19-07** | store.py:1315-1327 | `_ohne_belegte_positionen` gibt eine Position frei, sobald ihr Hash irgendwo im Batch steht — auch wenn die Batch-Zeile selbst übersprungen wird. Die nächste neue Zeile belegt die freigegebene Position: **zwei gültige Fassungen je (origin,position)**, beide in `search`. Regression aus R18-09. | `A@0,B@1` + `add_many([B,C])` → `B@1` **und** `C@1`; `search('Block')` liefert beide. 12/60 Fuzz-Läufe, auch im realistischen Pfad (Datei geschrumpft + neuer Chunk). |
| **R19-08** | store.py:1427-1461 | Der SAVEPOINT-Zweig von `add_many` nimmt keine Schreibsperre. Bei `SQLITE_BUSY_SNAPSHOT` rollt `_heilt_io_fehler` die **gesamte Verbindung** zurück — also die fremde Transaktion des Aufrufers. Der Retry läuft als eigene TX und committet den Batch. R18-16 hält nur im fehlerfreien Fall. | `{rc:2, fehler:null, in_transaction_danach:false, batch_durable:1}` — Aufrufer-TX still weg, keine Exception. |

### P3 — falsches Verhalten in Randfällen / Irreführung

| ID | Ort | Befund |
|----|-----|--------|
| R19-06 | __init__.py:1478-1481 | `abs(zahl) > 2**63-1` lehnt `-2**63` ab (gültiger SQLite-INTEGER). |
| R19-03 | store.py:2184-2186 | `kette` wird bei `ketten=False` nicht gezählt: Dry-Run meldet „Kettenenden 0", real 63. Operator liest „nichts zu tun". |
| R19-04 | store.py:2144-2147 | Docstring nennt „183 Zeiger" für `kette`; gemessen sind es 63 Kettenlücken. |
| R19-05 | __init__.py:461 | Env-Grenzverstoß loggt „Default bleibt", tatsächlich bleibt der Config-Wert (200 statt Default 350). |
| R19-10 | store.py:1395 | `add()` committet per `with conn:` ebenfalls fremde Arbeit (dritte Stelle der Klasse). |
| R19-11 | __init__.py:397-399 | `includeSources` wird nicht gegen bekannte Quellen validiert; `true`/`Skill`/Tippfehler → `allowed`-Set ohne Treffer → dauerhaft leeres prefetch, keine Warnung. Der bool-Guard in Zeile 399 wird durch die Normalisierung in 398 umgangen. |
| R19-12 | __init__.py:1245/1503 | `includeSources` wirkt nur im prefetch; `fts5_memory_search` ignoriert die Freigabe (kein `source`-Arg). |
| R19-15 | tests/ | Mutation der R18-Flächen: **21/32 = 65,6 %**, 11 Überlebende (2 äquivalent). Echte Lücken: M10 Hash-Vergleich, M16/M17 `ist_sammeltopf`, M25 `2**63`, M31 `mode=memory`, M18/M19 Kettenzweige, M21 `not kandidaten`. Ungetestet: `_setze_busy_timeout`-Fehlerzweig, SAVEPOINT-Rollback (1456-1466), leere Eingaben, inf/nan-Config. |

### INFO — Kosmetik / Vorsorge

| ID | Ort | Befund |
|----|-----|--------|
| R19-13 | store.py:88-103 | `_setze_busy_timeout(None)` schreibt hart 10 s; ein extern gesetztes 30-s-Timeout ist nach dem Retry weg. Heute folgenlos, weil `_connect` selbst 10 s setzt. |
| R19-14 | __init__.py:353-368 | `_quellen_liste` strippt Whitespace vor den Quotes: `[ 'skill' , 'memory' ]` → `'skill,memory'` mit Quote → 0 Treffer. |
| R19-16 | DB | 1 echter Kettenabbruch id 91848 (Pos 7, 01.12.) — Altlast vor dem Fix. `plan_follow/*` (257 Zeilen, alle position=0) ist faktisch Sammeltopf, wird von `ist_sammeltopf` nicht erkannt. |
| R19-17 | __init__.py:834-880, 1502 | `read_config_fields(hermes_home)` ignoriert den Parameter (Multi-Profil-UI); Store wird vor der Argumentprüfung angelegt (`query: null` → DB-Fehler statt Argumentfehler); unbekannte Keys/unparsbare Bools werden still verworfen. |

## Widerlegt / gehalten (keine Befunde)

- **Rotation und Umsortierung** in `add_many` funktionieren: `[A,B,C] → [C,A,B] → [B,C,A]` korrekt übernommen, keine Doppelbelegung, `added=0` ist bei reiner Permutation richtig.
- **Positionen je Origin** (`_rows_for`): `dA 0,1 · dB 0` — korrekt.
- **SAVEPOINT-Fehlerpfad im Erfolgs-/Fehlerfall**: Exception → fremde TX bleibt offen, Batch nicht geschrieben, Aufrufer-`rollback()` räumt alles weg. Saubere Umsetzung — nur der BUSY-Zweig (R19-08) fällt raus.
- **`relink --ketten` ist idempotent**: 63 → 0 in einem Lauf, zweiter Dry-Run 0. (Die 63 sind aber größtenteils falsch klassifiziert, siehe R19-09.)
- **88 doppelt belegte (origin,position) in der Prod-DB sind ausschließlich Sammeltöpfe** (`tool`, `memory-tool`, `session:*`, `delegation:*`) — dort ist die Position bedeutungslos, kein Befund.
- **config.yaml-Grenzen**: Der Config-Zweig prüft `_grenzen` (Zeile 424) — kein Loch.
- **Fremd-Commit bei leerer Kandidatenliste** (S3-F1): widerlegt, `if dry_run or not kandidaten: return` steht vor dem Commit. Es ist eine Testlücke (M21), kein Live-Bug.
- **`_pruefe_dbpfad`** lehnt `:memory:` und `?mode=memory` ab; Symlink auf Verzeichnis ist `isdir` und damit zulässig.

## Fix-Empfehlung (drei Wellen)

**Welle 1 (P2, muss):** R19-09 (Deckel raus, Zyklus über `seen`) · R19-07 (Freigabe erst nach echtem Schreiben, Fixpunkt/2. Durchlauf) · R19-08 (im Savepoint-Zweig `ROLLBACK TO` statt `conn.rollback()`, Schreibsperre vor dem Skip).
**Welle 2 (P2/P3):** R19-01/02/10 einheitlich auf `eigene_tx`-Flag + SAVEPOINT · R19-03/04 Zähler und Doku · R19-05 Log-Wert.
**Welle 3 (P3/INFO):** R19-11/12/14 Quellenvalidierung · R19-06/13/17 · R19-15 Tests (M10/M16/M17/M25/M31, Savepoint-Rollback, busy-Fehlerzweig).

**Vor jedem `--ketten --apply` auf Produktion:** R19-09 muss gefixt sein, sonst werden 62 intakte Ketten flachgehängt. Aktueller Stand der Prod-DB ist unverändert (nur Kopien beschrieben).

## Status

17 Findings in Session `400c01f5-318` (5 × P2, 8 × P3, 4 × INFO).

## Fix-Status

**Welle 1 (P2) — gefixt in 0.1.48, Commit 3a4104b, deployed.**

| Finding | Umsetzung | Beleg |
|---|---|---|
| R19-09 | `endet_gueltig()` ohne 10-Glieder-Deckel, Zyklus über besuchte ids | `--ketten` auf Prod-Kopie: 63 → 1 echter Kandidat; Test mit 12/15-gliedriger Kette |
| R19-07 | Fixpunkt in `_ohne_belegte_positionen`: Position erst frei, wenn der Batch-Kollege sie wirklich räumt | `[A@0,B@1]`+`add_many([B,C])` → rc=0, keine Doppelbelegung; Tausch und Wachstumsfall bleiben grün |
| R19-08 | `_local.fremde_tx` + kein Rollback/Retry bei fremder TX | echter `SQLITE_BUSY_SNAPSHOT`: Aufrufer-TX bleibt offen, Batch nicht dauerhaft |

Kennzahlen Welle 1: 7 neue Tests (`tests/test_r19_fixes.py`), gegen den alten Stand 4× rot; Deploy + `verify.sh` + E2E über `hermes -z` OK.

**Welle 2 — gefixt in 0.1.49, Commit edb1024.**

| Finding | Umsetzung |
|---|---|
| R19-01/02/10 | Ein Transaktionsmuster für alle Schreibpfade: `_betrete_schreib_tx` / `_beende_schreib_tx` / `_brich_schreib_tx_ab` / `_in_schreib_tx`. relink_superseded, replace_origins, add sowie forget, forget_origin, prune_*, purge_missing_origins, set_meta committen keine fremde TX mehr. |
| R19-03 | `kette` wird immer gezählt, `nicht_angefasst` im Ergebnis. |
| R19-04 | Docstring 183 → 63 (gemessen). |
| R19-05 | Env-Log nennt den bleibenden Config-Wert. |

Vertragsänderung: Eine Aufrufer-Transaktion wird gemeldet, nicht geheilt (R19-08-Klasse). R17-07 gilt weiter für die vom Store selbst hängengelassene TX. R17-Tests angepasst. 8 neue Tests in `tests/test_r19_welle2.py`.

**Welle 3 — gefixt in 0.1.50.**

| Finding | Umsetzung |
|---|---|
| R19-11/14 | `_quellen_liste` säubert iterativ; `_erlaubte_quellen` validiert gegen die sechs bekannten Quellen und warnt. Leer = alle Quellen. |
| R19-12 | `fts5_memory_search` respektiert `includeSources` (Pool ×8, dann filtern). |
| R19-06 | `_int_arg` akzeptiert `-2**63`. |
| R19-13 | `busy_timeout` wird auf den vorher gelesenen Wert zurückgesetzt. |
| R19-16 | `plan_follow/` ist Sammeltopf; der eine echte Kettenabbruch (id 91848) ist mit Backup repariert (`memory.db.bak-relink-20261203-231211`). |
| R19-17 | Argumentprüfung vor dem Store-Aufbau; unbekannte Config-Keys warnen. `read_config_fields(hermes_home)` bleibt global (Host-API ohne Pfad) — dokumentierte Grenze. |
| R19-15 | Testlücken geschlossen (M10, M16/M17, M25, M31, Savepoint-Rollback, busy-Fehlerzweig, leere Eingaben, nan-Config). |

17 neue Tests in `tests/test_r19_welle3.py`. Alle 17 Findings der Runde sind damit abgearbeitet; R19-17(a) ist eine dokumentierte Grenze (`wont_fix`).
