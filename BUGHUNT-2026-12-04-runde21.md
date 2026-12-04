# Bug-Hunt Runde 21 — fts5_memory 0.1.53

Datum: 2026-12-04
Basis: Commit 6ea5bd0 (0.1.53, Welle 3 aus Runde 20)
Session: 3727e659-c8e
Testbasis: `pytest tests -q --no-cov` grün (361 Tests, RC=0)

## Fokus dieser Runde

Runden 1–20 haben store.py überwiegend auf Transaktions-, WAL- und
Nebenläufigkeitsfehler geprüft. Runde 21 nimmt deshalb:

1. den jüngsten, noch ungeprüften Code — der WAL-Anker aus 0.1.52/0.1.53,
2. die Tool-/Config-Schicht (`__init__.py`) und
3. die Hilfsskripte (`tools/`, `importer.py`, `miss_report.py`, `verify.sh`),
4. die fachliche Logik (Skill-Zuordnung, relink, purge, query_log).

Bilanz: 34 Findings — P2 = 9, P3 = 16, INFO (P4) = 9.
16 davon selbst nachgemessen, 18 aus Subagenten-Repros übernommen.

## Die zwei wichtigsten Ergebnisse

**Der WAL-Anker (R20-03, 0.1.52) hat zwei neue Fehlerklassen erzeugt:**

- R21-01: Er entwertet den Clean-Shutdown-Stempel dauerhaft. Jede
  Store-Initialisierung auf dem Live-Bestand zahlt gemessen 390–865 ms
  FTS-Integritätsprüfung statt 4–5 ms.
- R21-02: Er hält nach externem Verlust von `-wal`/`-shm` die gelöschten Inodes.
  Danach liefert jede andere Verbindung im Prozess — auch ein frisches
  `sqlite3.connect` — permanent `disk I/O error`, und die Selbstheilung aus
  R13-01/R14-01 kann nicht mehr greifen. Vor dem Anker heilte ein Reconnect.

Beides ist die Kehrseite einer ansonsten richtigen Korrektur; der Anker selbst
verhindert weiterhin den Generationsverlust. Fixes siehe unten.

## Findings

| ID | Sev | Datei:Zeile | Titel | Status |
|---|---|---|---|---|
| R21-01 | P2 | store.py:650 | WAL-Anker entwertet Clean-Shutdown-Stempel → FTS-Vollprüfung bei jedem Start | verified |
| R21-02 | P2 | store.py:664 | Anker hält gelöschte WAL/SHM-Inodes → Prozess dauerhaft `disk I/O error` | verified |
| R21-07 | P2 | store.py:482 | skill_from_origin nimmt Unterordner als Skill (1780 Zeilen, 13 falsche Skills) | verified |
| R21-08 | P2 | store.py:2470 | relink überschreibt 38 funktionierende Zeiger auf fremde Absätze | verified |
| R21-16 | P2 | store.py:925 | `#` im Pfad killt `mode=ro` (URI ohne pathname2url), Phantom-Datei | verified |
| R21-17 | P2 | importer.py:431 | Lock-Datei vor `makedirs` → neues Zielverzeichnis scheitert | verified |
| R21-18 | P2 | tools/v11_diagnose.py:129 | Exit 0 + Fehldiagnose bei fehlender DB | verified |
| R21-20 | P2 | verify.sh:100 | Index-Alter und Cron-Zeit werden zugesagt, aber nie geprüft | verified |
| R21-21 | P2 | tools/relink_superseded.py:60 | „offen danach: 0" + Exit 0 trotz offener Kettenenden | verified |
| R21-03 | P3 | store.py:2867 | close() lässt `busy_timeout_vorher` stehen | verified |
| R21-04 | P3 | store.py:2699 | DB-STRUKTUR-Alarm wird von der nächsten Suche gelöscht | verified |
| R21-05 | P3 | store.py:664 | Anker-Erzeugung unsynchronisiert → N−1 verwaiste Anker (3 FDs je) | verified |
| R21-06 | P3 | tools/wal_ursache.py:12 | behauptet Selbstheilung, vermischt Ursache und Folge | verified |
| R21-09 | P3 | store.py:2028 | purge-Klippe: 19 Origins → 18 gelöscht, 20 → 0 | verified |
| R21-19 | P3 | tools/relink_superseded.py:51 | Dry-Run ist nicht schreibfrei | verified |
| R21-22 | P3 | tools/relink_superseded.py:48 | `~` im --db wird nicht expandiert | triaged |
| R21-23 | P3 | miss_report.py:87 | fehlende query_log-Tabelle → Traceback | triaged |
| R21-24 | P3 | tools/gate_messung.py:127 | ohne questions.json Traceback + Store leakt | triaged |
| R21-25 | P3 | verify.sh:131 | prüft Live-Install, meldet Workspace-Version | triaged |
| R21-26 | P3 | restart-and-verify.sh:24 | Substring-Gate matcht den Prompt-Text | triaged |
| R21-27 | P3 | __init__.py:1315 | snippetAnchor/answerTypeAnchor sind tote Config-Keys | verified |
| R21-28 | P3 | __init__.py:974 | is_available() True bei readOnly + fehlender DB | triaged |
| R21-29 | P3 | __init__.py:1746 | scope/skill/source per `str()` in den Index | triaged |
| R21-30 | P3 | __init__.py:1291 | Quellenfilter im Prefetch case-sensitiv | triaged |
| R21-31 | P3 | __init__.py:882 | dbPath mit Lone-Surrogat bricht den Transport (R20-09 nur halb) | triaged |
| R21-10 | INFO | store.py:1638 | add() legt Dokument-Origins doppelt auf Position 0 | triaged |
| R21-11 | INFO | store.py:1433 | _backfill_skill(force) korrigiert Nicht-Skill-Origins nicht | triaged |
| R21-12 | INFO | store.py:2280 | query_log-Rollover nach id-Schwelle überlöscht | triaged |
| R21-13 | INFO | store.py:2270 | log_query kappt vor der Gruppierung (300 Zeichen) | triaged |
| R21-14 | INFO | store.py:2378 | neighbors() mischt Versionen bei Sekundenstempel-Gleichheit | triaged |
| R21-15 | INFO | store.py:2545 | forget_origin("") löscht Default-Origin | triaged |
| R21-32 | INFO | __init__.py:989 | agent_context ignoriert → Writes aus cron/subagent | triaged |
| R21-33 | INFO | __init__.py:984 | unavailable_reason() fest verdrahtet | triaged |
| R21-34 | INFO | __init__.py:882 | read_config_fields liefert Defaults als gespeichert | triaged |

## Details der P2-Befunde

### R21-01 — Anker entwertet den Clean-Shutdown-Stempel
`_stamp_token()` enthält die WAL-Größe; `close()` schreibt den Stempel, solange der
Anker die WAL hält. Beim Prozessende löscht der atexit-Anker die WAL, der nächste
Start rechnet mit WAL-Größe 0 und findet den Stempel nie mehr passend → `integrity_check`
läuft bei jedem Start.

Messung (Live-Kopie, 26.567 Einträge, je 4 frische Prozesse):
```
mit Anker : 595 / 428 / 431 / 865 ms, stamp_matches=False (alle)
ohne Anker: 390 /   5 /   4 /   5 ms, stamp_matches=True (ab Lauf 2)
Live-Stempel: ...|4173592  (WAL-Größe ungleich 0)
```
Fix: in `close()` vor `_write_stamp()` ein `PRAGMA wal_checkpoint(TRUNCATE)` versuchen
(busy-tolerant) — oder die WAL-Größe aus dem Stempel nehmen und stattdessen
`PRAGMA data_version`/Frame-Zähler verwenden. Der Anker selbst bleibt.

### R21-02 — Anker hält gelöschte WAL/SHM-Inodes
Repro:
```python
st = S.Store(db); st.add("B")          # Anker entsteht (Datei existiert)
os.remove(db + "-wal"); os.remove(db + "-shm")
st.add("C")      # OperationalError: disk I/O error (4 Versuche)
sqlite3.connect(db).execute("PRAGMA quick_check")   # ebenfalls disk I/O error
S._ANKER[db].execute("PRAGMA quick_check")          # ok — der Anker lügt Gesundheit
```
Nach `S._ANKER.pop(db)` + `ank.close()` + `_verbindung_verwerfen()` arbeitet derselbe
Prozess sofort wieder. Ohne Anker (Monkeypatch) heilt der Reconnect von allein.
Das Labortool `tools/wal_ursache.py --labor` zeigt denselben Zustand
(„Halter blind geworden").

Fix: wenn `_wal_besitz_pruefen()` einen Inode-Wechsel auf `None` sieht (oder in
`_verbindung_verwerfen()`), den Anker dieser DB schließen und neu setzen. Ein Anker
muss die Generation, die er schützt, selbst prüfen.

### R21-07 — skill_from_origin bei verschachtelten references/
```
skills/creative/ascii-art/references/video/shaders.md        -> 'video'              (soll ascii-art)
skills/ivory-green/references/deployment-workflow/rollback.md -> 'deployment-workflow' (soll ivory-green)
```
Live: 1.780 Zeilen betroffen, falsche Skills u. a. `video` 557, `archive` 314,
`layouts` 191, `styles` 167, `components` 161, `tones` 81; `skills_gesamt` 175 statt ~162.
Folge: `search(skill="ascii-art")` findet 2 statt 12 Treffer für „shader".

Fix: am Segment `references` abschneiden (`parts = parts[:parts.index("references")]`),
`SKILL_BACKFILL_VERSION` bumpen, `_backfill_skill(force=True)` laufen lassen.

### R21-08 — relink überschreibt funktionierende Zeiger
```
relink_superseded(dry_run=False) -> {'fremde_pos': 38, 'geaendert': 38}
altes Ziel war gültig: 38/38   (Zeiger zeigte auf lebende Fassung)
Beispiel id=68349 pos=12: Ziel 91895 -> 68345
```
Ursache: nach einem Reorder in `replace_origins` bleibt die `position` der geschlossenen
Zeile stehen; der Zeiger ist semantisch richtig, verletzt aber `e.position = n.position`.
`relink_superseded` deutet das als Defekt. `tools/relink_superseded.py --apply` wäre
auf dem Live-Bestand datenschädigend.

Fix: `fremde_pos` nur anfassen, wenn das Ziel fehlt oder geschlossen ist.

### R21-16 — `#` im Pfad killt `mode=ro`
`"file:" + os.path.abspath(self.db_path) + "?mode=ro"` ohne `pathname2url`: `#`
beginnt ein URI-Fragment, der Pfad wird abgeschnitten und `mode=ro` fällt weg.
Gemessen: read_only-Store auf `.../dir#hash/m.db` legt die Datei `.../dir` an und
meldet danach `no such table: entries_fts`. Dieselbe Konstruktion in
`tools/konflikt_inventur.py:63` und `miss_report.py:87`.

Fix: `"file:" + pathname2url(os.path.abspath(p)) + "?mode=ro"` an allen Stellen
(`relink_superseded.backup()` macht es seit 0.1.53 schon richtig).

### R21-17 — importer: Lock vor makedirs
`open(lock_pfad, "w")` (Zeile 431) läuft vor `Store(args.db)` (Zeile 450), das die
Elternverzeichnisse anlegt. `--db .../neu/sub/memory.db` endet mit
„Lock-Datei nicht schreibbar ... No such file or directory" und diagnostiziert Rechte
statt fehlender Verzeichnisse.

### R21-18 — v11_diagnose: Exit 0 und Fehldiagnose
`--db <nicht vorhanden>` → Exit 0, 40 Zeilen Klassifikation
(„Gold nicht in Top 200 -> Index/Tokenisierung"), stderr nur ein `SUCHINDEX FEHLER`.

### R21-20 — verify.sh prüft zwei eigene Zusagen nicht
`last_indexed` wird nur gedruckt (Zeile 100), der Cron-Check ist `grep -qi fts5`
(Zeile 179). Die Erwartungszeile (206–208) verspricht „letzter Index < 24 h" und
„Reindex-Cron täglich 04:30". Gemessen: `last_index_run=2020-01-01` → „Ergebnis : OK".

### R21-21 — relink meldet Erfolg trotz Kettenlücken
`nicht_angefasst` (2 Kettenenden) wird weder gedruckt noch im Exit-Code gewertet;
nach `--apply` steht „offen danach: 0" bei Exit 0.

## Fix-Reihenfolge (Vorschlag)

1. **R21-02** (Datenverfügbarkeit, blockiert den Prozess) + **R21-01** (420 ms je Start).
2. **R21-08** vor jedem weiteren `relink_superseded --apply` — sonst 38 Zeiger Schaden.
3. **R21-07** + Backfill-Bump — 1.780 Zeilen sind falsch verschlagwortet.
4. **R21-16**, **R21-17** (Pfad-/URI-Klasse, führt zu Phantom-Dateien).
5. **R21-20**, **R21-21**, **R21-18** — Gates, die grün melden, ohne zu prüfen.
6. Rest als Sammelwelle (P3/INFO).

## Geprüft ohne Befund (Auszug)

- **Multiprozess/WAL:** A hält Store, B schreibt 200 Einträge und schließt, C liest —
  Zähler konsistent (210), WAL lebt, `db_ok` ok. Kein Generationsverlust mehr.
- **Query-/Content-Fuzz:** `"`, `*`, `-`, `(`, `AND OR NOT NEAR`, NUL, Lone-Surrogat,
  1 MB-Query, Emoji — keine Exception außer dem bekannten `UnicodeEncodeError` bei
  Surrogat-Content (Tool liefert das als sauberen Fehler, Store bleibt nutzbar).
- **`_heilt_io_fehler`-Retry-Kette** inkl. `quick_check` (~290 ms auf Live-Kopie).
- **add_many/replace_origins-Idempotenz** (40 Zufallssequenzen): 0 doppelte gültige
  Positionen, 0 verlorene Chunks; Zähler stimmen mit `SELECT`-Deltas.
- **Migration v0 → v4, Trigger-Sync, verwaiste FTS-Zeilen nach Löschpfaden:** sauber.
- **`stats()` gegen `COUNT(*)`** (Live-Kopie): 26.567 / 25.705 / 862 exakt.
- **Tool-Fuzz (__init__.py):** 2.597 Aufrufe über alle 7 Tools mit falschen Typen,
  Extremwerten, Surrogaten — 0 Exceptions, 0 nicht-UTF-8-Antworten.
- **Budgettreue** der Tool-Antworten (≤ toolMaxChars), `_snippet`-Invariante.

## Artefakte

- Probes Runde 21: `/home/jo/.hermes/cache/scratch/r21/` (probe1–probe12, verify_sub.py,
  verify_relink.py, verify_scripts.py, qc.py)
- Subagent-Probes: `/home/jo/.hermes/cache/scratch/p1_config.py`, `p2_tools.py`,
  `p3_readonly.py`, `p4_misc.py`, `p5_fuzz.py`, `p8_setupui.py`
- Skript-Detailreport des Subagenten: `BUGHUNT-2026-12-04-skripte.md` (unversioniert)
- Live-DB in dieser Runde nur lesend geöffnet (`mode=ro` bzw. `sqlite3.backup`).

## Abschluss — Fixwelle 0.1.55 (04.12.2026)

31 von 34 Findings behoben, 2 als Design abgelehnt, 1 offen. Commits `8dbf461` (0.1.54),
`4d21cf9` (0.1.55). Suite 743 Tests grün, Coverage 93,8 %, Pre-Commit grün.
Live: `fts5_memory` 0.1.55, `verify.sh` OK, Skill-Backfill v3 gelaufen (13 falsche Skills
entfernt, `skills_gesamt` 175 → 162).

**Vorfall beim Live-Ausrollen (wichtig für die nächste Runde).** Der R21-01-Fix aus 0.1.54
(`wal_checkpoint(TRUNCATE)` in `close()`) hat die Produktion kurzzeitig lahmgelegt: Die
Migrationsöffnung leerte die WAL, während der Gateway eine Lesetransaktion hielt. Danach
bekam JEDER neue Connect im laufenden Gateway `disk I/O error` — der 0.1.53-Anker hielt die
alte WAL-Generation (exakt R21-02, live reproduziert). Ein Gateway-Neustart war nicht
nötig: Der Austausch der Hauptdatei auf einen neuen Inode (`memory.db` neu aus einer
`quick_check`-sauberen Kopie, Original als `memory.db.alt-20261204-181810`) heilte den
Prozess sofort — im Labor vorher verifiziert. Lehren:
- Ein Checkpoint aus einem Fremdprozess ist nicht sicher, auch wenn er `busy` meldet.
- **Die Live-DB darf während des Betriebs nicht von einem zweiten Prozess RW geöffnet
  werden** — auch nicht "nur kurz zum Migrieren". Migrationen gehören in den Cron/importer
  oder in ein Wartungsfenster.
- Datei-Swap ist der Notausgang für einen Prozess mit totem Anker (Anker überlebt, neue
  Verbindungen arbeiten wieder).

**Offen:** R21-01 (Stempel vs. Anker, Optionen im Finding), R21-35 (scope-Spalte trägt
weiter die Unterordner — neu, nach der Migration in `by_scope` sichtbar).

## Nachtrag 0.1.56 (04.12.2026) — R21-01 und R21-35 gelöst

- **R21-01**: Stempel ist jetzt `meta.clean_shutdown` (close=1, erster echter Write=0) plus
  `.fts-check` im Format `v2:<schema_version>`. Der TRUNCATE-Checkpoint bleibt verworfen.
  Gemessen auf einer Live-Kopie: Open 1 = 811 ms (Backfill + Prüfung), Open 2/3 = 1 ms.
- **R21-35**: `scope_from_origin()` → `references`; Bench K=4 91,1 % → 91,1 % (neutral),
  Scope=Skillname 88,9 % (verworfen). Kopie: 1.780 Zeilen in 651 ms korrigiert.
- Commit `4e95456`, live 0.1.56, `verify.sh` OK.

**Wichtig für den Betrieb:** Der laufende Gateway hält noch den alten Modulstand (0.1.53/55).
Solange beide Versionen abwechselnd die DB öffnen, schreibt die ALTE `SKILL_BACKFILL_VERSION`
(2) die Skill-Spalte wieder auf ihre fehlerhafte Logik zurück (live beobachtet:
`skills_gesamt` 162 → 175, `by_skill` wieder `video 557`). Die Daten sind dabei nicht kaputt,
aber erst nach einem **Gateway-Neustart** bleibt der korrigierte Stand stabil. Backfills
niemals von Hand in einem zweiten Prozess nachziehen (siehe Vorfall oben).
