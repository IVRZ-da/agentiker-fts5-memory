# Bug-Hunt Runde 14 — agentiker-fts5-memory 0.1.35

Datum: 2026-12-02 · Session `327859f7-e0e` · Scope: comprehensive
Ausgangsstand: `67d3dc1` (0.1.35), Arbeitsbaum clean, 498 Tests grün.
Hunt-Session: `/home/jo/.hermes/cache/scratch/r14/` (Proben p1–p6, alle auf Temp- oder Kopie-DBs).

## Auftrag dieser Runde

Nach dem Fix-Block 0.1.33/0.1.34/0.1.35 galt Regel 65b: **der eigene Fix-Code wird zuerst gejagt**, danach die offenen Punkte aus Runde 13. Drei Subagenten liefen parallel (Provider-Schicht, Store-Pfade, Betriebsskripte), alle Befunde wurden ohne Live-DB-Zugriff auf Kopien/Temp-DBs erzeugt. P0/P1 habe ich selbst nachgemessen.

## Status: alle 22 geschlossen (0.1.36 – 0.1.38)

| Welle | Release | Commit | Befunde |
|---|---|---|---|
| 1 — Ehrlichkeit/WAL | 0.1.36 | `b22e1bf` | R14-01, -02, -03, -04, -10, -11, -12, -13, -14 (9) |
| 2 — Store-Identitaet | 0.1.37 | `597f3d0` | R14-05, -06, -07 (3) |
| 3 — Tool-Semantik/P3 | 0.1.38 | `c09d861` | R14-08, -09 + alle acht P3 (10) |

Nachweise: 555 Tests grün, Coverage 94,88 %, Pre-Commit-Hook grün (kein `--no-verify`).
Wirkung auf den Live-Daten wurde auf Kopien der Produktions-DB gemessen: Welle 2 und 3
greifen heute nur präventiv (kein Origin mit gemischten Quellen außer dem geschützten
`tool`; 85 Zeilen in Sitzungs-Origins, Retention 90 Tage greift bei keiner).

Zwei Befunde waren beim Fixen größer als im Report beschrieben: der Quellenfilter in
`purge_missing_origins` stand an ZWEI Stellen (Kandidatenliste **und** `DELETE`), und der
`valid_until`-Filter in `konflikt_inventur` fehlte an VIER (Zeilenliste, `duplikate_hash`,
`by_source`, `session_origins`). Beide wurden erst durch rote Tests sichtbar.

## Ergebnis

| Sev | Anzahl | Kern |
|---|---|---|
| P0 | 0 | ein Subagenten-P0 hielt der Gegenprobe nicht stand (siehe unten) |
| P1 | 2 | WAL-Schutz wirkungslos im Normalfall; verify.sh immer Exit 0 |
| P2 | 12 | Datenpfade, Betriebsskripte, Tool-Semantik |
| P3 | 8 | Genauigkeit, Budget, Diagnose |

## P1

### R14-01 · P1 · `store.py:519` · WAL-Schutz greift nur nach `add()`
`_wal_besitz_pruefen()` steigt bei `erwartet is None` sofort aus. Den Stempel setzt nur `add()` (`:1119`). Bei einer frisch geöffneten DB existiert die `-wal` im Moment des Verbindungsaufbaus noch nicht → Stempel `None` → Prüfung **dauerhaft aus**. `add_many`, `set_meta`, `log_query`, `forget`, `forget_content`, `replace_origins` setzen ihn nie.
Folge nach WAL-Besitzverlust: Schreiben landet im gelöschten Inode, die Methode meldet „ok", und ein fremder Prozess bekommt `disk I/O error`.

```
Methode          Modus      Stempel   Ergebnis   neueWAL   fremd
set_meta         blind      None      ok         False     KAPUTT disk I/O error
log_query        blind      None      ok         False     KAPUTT disk I/O error
forget_content   blind      None      ok         False     KAPUTT disk I/O error
forget           blind      None      ok         False     KAPUTT disk I/O error
(alle vier)      Kontrolle  gesetzt   ok         True      lesbar
```

Repro: `r14/p5_r13_repro.py`. Kontrolle: `r14/p4_wal_verlust.py`.
Fix: `_wal_besitz_pruefen` adoptiert eine neu entstandene WAL (`erwartet is None and jetzt is not None` → `erwartet = jetzt`), **und** `_heilt_io_fehler` setzt nach erfolgreichem Lauf den Stempel zentral — dann deckt ein Ort alle neun Pfade statt nur `add`.
Testlücke: `test_wal_besitz_ohne_vorherigen_schreibvorgang` (`tests/test_io_retry.py:155`) beschreibt „der erste Schreibvorgang setzt ihn", prüft aber ausschließlich `add`.

### R14-02 · P1 · `verify.sh:10` · Exit-Code ist immer 0
`set -uo pipefail` ohne `-e`, letzte Anweisung ist ein `echo`, kein Prüfergebnis wird eingesammelt. Messung in HOME-Sandbox ohne DB: Abschnitt 2 meldet „FEHLT", Abschnitt 3 bricht mit `ModuleNotFoundError` ab, das Skript endet **EXITCODE=0** und druckt die Erfolgserwartung.
Fix: `fehler=0`-Zähler, jede Abweichung setzt ihn, am Ende `exit $fehler`.

## P2

- **R14-03 · `verify.sh:73`** — Abschnitt 3 fällt ohne `FTS5_VERIFY_DB` auf `create_provider({})` → `DEFAULTS["dbPath"]` = Produktions-DB; der Backup-Zweig prüft seinen Exit-Code nicht. Fix: `FTS5_VERIFY_DB` immer setzen, ohne Kopie abbrechen.
- **R14-04 · `tools/wal_ursache.py:116`** — `sqlite3.connect(LIVE_DB)` im RW-Modus, Docstring behauptet „die Live-DB wird nie angefasst". Eigene Messung mit laufendem Halter: WAL überlebt, Store heilt sich (`WAL-Inode gewechselt … neu aufgebaut`), Gateway schreibt weiter. Risiko bleibt für den Fall einer toten Halter-Verbindung (= der reale R13-09-Fall). Fix: `?mode=ro`, wie `konflikt_inventur.py:63` es richtig macht.
- **R14-05 · `store.py:1190`** — `replace_origins`: Diff-Basis nach `source` gefiltert, Identität ist `UNIQUE(hash, origin)` und quellenlos. Zeilen desselben Origins aus anderer Quelle werden nie geschlossen, nie reaktiviert, bleiben als zweite gültige Fassung oder als Leiche liegen. Der `seen`-Zweig (R13-06) verhält sich gegensätzlich.
- **R14-06 · `store.py:1114`** — `add`/`add_many` gegen eine **geschlossene** Zeile: `INSERT OR IGNORE` schluckt den Insert, Rückgabe `None`/`0` („war schon da"), der Fakt ist dauerhaft unauffindbar. Fix: `ON CONFLICT(hash, origin) DO UPDATE SET valid_until=''`.
- **R14-07 · `store.py:1390`** — Quelle außerhalb `{memory,user,skill,reference,manual}` (per `fts5_memory_add` frei setzbar) ist für `purge_missing_origins` und den `replace_origins`-Rückfall unsichtbar → unsterbliche Zeile.
- **R14-08 · `__init__.py:1288`** — `fts5_memory_context` matcht nur `origin`; `add()` setzt `position` nie, und `tool`/`memory-tool` sind globale Sammeltöpfe. Das Tool liefert fremde Fakten als „Nachbar-Abschnitte", obwohl das Schema „gleiche Datei" verspricht.
- **R14-09 · `tools/konflikt_inventur.py:65` + `verify.sh:51`** — zählen geschlossene Fassungen als gültig; ein geänderter Port erscheint als aktiver Konflikt.
- **R14-10 · `tools/gate_messung.py:176`** — öffnet die Produktions-DB RW und hält eine zweite Verbindung offen, die nie geschlossen wird; Docstring sagt „liest nur".
- **R14-11 · `restart-and-verify.sh:19`** — E2E-Ausgabe wird nur `tail -3` angezeigt, nie auf `PROBLEM=` geprüft; Exit 0 trotz Fehlschlag.
- **R14-12 · `~/.hermes/scripts/fts5_reindex.py:204`** — kaputter Index, dessen Rebuild scheitert, endet mit Exit 0.
- **R14-13 · `.githooks/pre-commit:291`** — Coverage-Gate fällt offen aus (Warnung statt Fehler).
- **R14-14 · `miss_report.py:77`, `tools/v11_diagnose.py:119`** — RW-Open; `v11_diagnose` schließt den Store nie und liefert bei blockierter Schema-Init trotzdem eine Tabelle mit Exit 0.

## P3

`max_chars` 1–199 wird still auf 200 gezogen (Untergrenze nicht im Schema) · `snippetChars=0` wird im Tool-Pfad zu 400, im Prefetch korrekt · `chars` misst in `search` Zeichen, in `list` Bytes · `stats`/`doctor` ohne Budgetdeckel, `by_source` ohne `LIMIT` (400 Quellen → 7.463 Zeichen) · `neighbors()` liefert für eine geschlossene Fassung `[]` · `forget()` hinterlässt `superseded_by` auf gelöschte id · Importer meldet jeden `OSError` beim Lock als „läuft bereits" · unbekannter Tool-Name meldet den Store-Fehler statt „unbekanntes Tool" · `verify.sh:103` „Lock vorhanden" ist nach dem ersten Lauf immer wahr · `stats.entries` (Zahl) vs. `list.entries` (Liste) · Datenmodell: 26 `session:`/`delegation:`-Origins (62 Zeilen) werden nie geräumt · `meta._probe` ohne Setzer im Code.

## Der P0, der keiner war

Subagent 3 meldete P0: `--labor` lösche die WAL der Live-DB. Gegenprobe (`r14/p6_p0_labor.py`, Sandbox-HOME, laufender Store als Halter): die WAL **überlebt**, der Store heilt den Inode-Wechsel, der Gateway schreibt danach weiter. Der Subagent hatte in seiner Sandbox keinen Halter — dort war die „Live-DB" eine Datei ohne offene Verbindung, und genau dann löscht SQLite die WAL beim Schließen. Ursache (RW-Open, falscher Docstring) bleibt als R14-04, die Folge ist widerlegt.

## Was gehalten hat

1. **`replace_origins` unter Nebenläufigkeit** — zwei parallele Läufe auf zwei Store-Instanzen: `BEGIN IMMEDIATE` serialisiert, Kette `1→2→3` lücken- und duplikatfrei.
2. **Atomarität** — ein kaputtes Item im zweiten Origin rollt alle Origins zurück; zwei identische Läufe ergeben `added=0`.
3. **`purge_missing_origins`-Schutz** — leere `keep`, fehlende Scan-Wurzel, unlesbare Verzeichnisse und die 50-%-Anteilsprüfung greifen unabhängig (gemessen: 1,1 % → „diese Wurzel wird NICHT aufgeraeumt").
4. **Provider-Nebenläufigkeit** — 16 Threads × 5 Runden `prefetch`/`search`/`list`/`system_prompt_block`: 0 Exceptions, genau eine Store-Instanz; `shutdown()` mitten im Lastbetrieb sauber.
5. **Tool-Randfälle** — `None`/`""`/negativ/`bool`/`10**9`/FTS-Sonderzeichen (`NEAR(`, `'; DROP TABLE`, 5000 Zeichen) liefern immer gültiges JSON; `limit` hart auf 50 gedeckelt, Budget 6000 bei `search`/`list`/`context` exakt eingehalten.

## Empfohlene Fix-Reihenfolge

1. R14-01 (P1, Datenverfügbarkeit) — Adoption + zentraler Stempel in `_heilt_io_fehler`; Test für alle neun Pfade, nicht nur `add`.
2. R14-02, R14-03 (P1/P2, falsches Grün) — `verify.sh` muss scheitern können.
3. R14-04, R14-10, R14-14 — alle Werkzeuge auf `?mode=ro` bzw. Kopie; Vorbild ist `konflikt_inventur.py:63`.
4. R14-06, R14-05, R14-07 — Store-Identität: Origin als Einheit, Quellenfilter nur beim INSERT.
5. R14-08, R14-09 — Kontext und Inventur filtern auf gültige Fassungen.
6. R14-11, R14-12, R14-13 — Skripte müssen ihren Exit-Code ehrlich melden.
7. P3 gesammelt mit dem nächsten regulären Release.
