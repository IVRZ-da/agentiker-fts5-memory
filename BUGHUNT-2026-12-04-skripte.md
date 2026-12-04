# BUGHUNT 2026-12-04 — Hilfsskripte (tools/*.py, importer.py, miss_report.py, verify.sh, restart-and-verify.sh)

Alle Repros auf Kopien unter `/home/jo/.hermes/cache/scratch/fts5hunt/`
(`livecopy.db` = `sqlite3.backup` aus `mode=ro`-Quelle). Live-DB nur lesend benutzt.
Aufruf immer `env -u PYTHONPATH /usr/bin/python3 …` bzw. `bash …` aus
`/home/jo/dev/plugins/fts5_memory`.

## F1 (P2) relink: „offen danach: 0" + Exit 0, obwohl Kettenlücken bleiben

`tools/relink_superseded.py:60-68` — `geprueft` zählt nur *anfassbare* Kandidaten;
`kette`-Lücken werden zwar in `nicht_angefasst` gezählt, aber nie ausgegeben; der
Exit-Code vergleicht nur `nachher["geprueft"]`.

Repro:
```
cp livecopy.db relink.db
python3 tools/relink_superseded.py --db .../relink.db --apply
  Kandidaten: 38 (tot 0, fremde Position 38, Kettenenden 2)
  geaendert: 38, offen danach: 0        <- EXIT=0
python3 tools/relink_superseded.py --db .../relink.db
  Kandidaten: 0 (tot 0, fremde Position 0, Kettenenden 2)
```
Fix: `ergebnis["nicht_angefasst"]` mitdrucken und in den Exit-Code aufnehmen
(`return 0 if nachher["geprueft"] + nachher["nicht_angefasst"] == 0 else 1`).

## F2 (P2) konflikt_inventur: `#` im Pfad killt `?mode=ro` und legt eine Datei an

`tools/konflikt_inventur.py:63` — `f"file:{args.db}?mode=ro"` ohne `pathname2url`;
`#` beginnt ein URI-Fragment, der Pfad wird abgeschnitten, `mode=ro` fällt weg.

Repro:
```
python3 tools/konflikt_inventur.py --db '.../dir#hash/m.db'
  sqlite3.OperationalError: no such table: entries   (EXIT=1)
ls -la .../dir   ->  0-Byte-Datei neu angelegt
```
Dieselbe Ursache in `store.py:925` (nur `abspath`, kein `pathname2url`), sichtbar über
`miss_report.py`: existierender `dir3#x/m.db` → legt `dir3` an, dann
`no such table: query_log`.
Fix: `pathname2url` wie in `relink_superseded.backup()` (Zeile 30) — `"file:" +
pathname2url(os.path.abspath(p)) + "?mode=ro"`.

## F3 (P2) importer: `--db` in ein neues Verzeichnis scheitert am Lock

`importer.py:428-436` öffnet `.reindex.lock` bevor `Store` (Zeile 450) die Eltern-
Verzeichnisse anlegt. Meldung diagnostiziert fälschlich „nicht schreibbar".

Repro:
```
python3 importer.py --db .../neu/sub/memory.db
  FEHLER: Lock-Datei nicht schreibbar (...): [Errno 2] No such file or directory
  EXIT=1, Verzeichnis nicht angelegt
```
Fix: vor `open(lock_pfad,"w")` ein `os.makedirs(dirname, exist_ok=True)` (oder `Store`
vor dem Lock konstruieren).

## F4 (P2) verify.sh: „letzter Index < 24 h" und „Cron täglich 04:30" werden nie geprüft

`verify.sh:100` druckt `last_indexed` nur; `:178-183` prüft den Cron nur per
`grep -qi fts5`; `:206-208` behauptet beide Kriterien.

Repro (Kopie des Skripts, DB auf `stale.db` mit `last_index_run=2020-01-01`):
```
Letzter Index: 2020-01-01T00:00:00
Ergebnis : OK        (EXIT=0)
```
Fix: `last_indexed` gegen `now-24h` vergleichen (`defekt` bei älter) und im
Cron-Output `04:30`/`30 4 * * *` prüfen.

## F5 (P2) v11_diagnose: nicht öffenbare DB → Exit 0 und falsche Diagnose

`tools/v11_diagnose.py:129-153` — `read_only`-Store schluckt den Open-Fehler,
`search()` liefert `[]`; kein Existenz-Check; `main` gibt immer 0 zurück.

Repro:
```
python3 tools/v11_diagnose.py --db .../gibtsnicht.db
  stderr: SUCHINDEX FEHLER — unable to open database file
  stdout: alle Fragen "A: Gold nicht in Top 200 -> Index/Tokenisierung"
  EXIT=0
```
Fix: wie `miss_report.py:84` (`os.path.exists` → 2) plus `store.last_error` prüfen und
bei Öffnungsfehler mit Exit 2 abbrechen.

## F6 (P2) relink: Dry-Run ist nicht schreibfrei

`tools/relink_superseded.py:51` öffnet `Store(args.db)` RW auch im Dry-Run
(Docstring: „aendert nichts"; R20-12-Kommentar will genau den vierten Schreiber
vermeiden). Dadurch `journal_mode=WAL`, Checkpoint beim Schließen und ein neues
`<db>.fts-check`; `backup()` (Zeile 63) sichert damit einen bereits angefassten Stand.

Repro:
```
cp livecopy.db dry.db; rm -f dry.db.fts-check
md5sum dry.db           -> 4e5353fc…
python3 tools/relink_superseded.py --db .../dry.db      # Dry-Run
md5sum dry.db           -> 1992ddc2…   (Datei geändert)
ls dry.db.fts-check     -> neu angelegt
```
Fix: im Dry-Run `Store(args.db, read_only=True)`; Backup vor dem RW-Open ziehen.

## F7 (P2) wal_ursache: gescheiterter Kandidat wird als „widerlegt" gemeldet

`tools/wal_ursache.py:136-155` — eine Exception im Kandidaten landet nur als Text in
`beschreibung`; ohne WAL-Änderung gilt der Kandidat als widerlegt, obwohl er nie lief.

Repro (2× reproduziert):
```
python3 tools/wal_ursache.py --labor
  KANDIDAT widerlegt    journal_delete_und_zurueck
      Kandidat selbst scheiterte: OperationalError: database is locked
```
Fix: dritten Zustand `nicht getestet` einführen und im Fazit von „widerlegt" trennen.

## F8 (P3) relink/konflikt: `~` wird nicht expandiert

`relink_superseded.py:48` und `konflikt_inventur.py:61` prüfen `os.path.exists` auf dem
rohen String; `miss_report.py:83` und `Store` expandieren dagegen.

Repro:
```
python3 tools/relink_superseded.py --db '~/.hermes/.../relink.db'
  DB fehlt: ~/.hermes/...        EXIT=2
python3 tools/konflikt_inventur.py --db '~/.../livecopy.db'
  keine DB: ~/...                EXIT=1
```
Fix: `os.path.expanduser` vor `exists`/Connect (einheitlich wie `miss_report`).

## F9 (P3) verify.sh prüft die Live-Installation, meldet aber die Workspace-Version

`verify.sh:14` `PLUGIN_DIR` = Skriptverzeichnis (nur für `plugin.yaml`), `:83`/`:131`
importieren fest aus `~/.hermes/plugins/fts5_memory` bzw. `~/.hermes/plugins`.

Repro:
```
mkdir plugtest; echo 'version: "9.9.9"' > plugtest/plugin.yaml; cp verify.sh plugtest/
bash plugtest/verify.sh
  Plugin  : fts5_memory enabled 0.1.53
  Version : "9.9.9"          <- aus dem Skriptverzeichnis
python3 -c "… sys.path.insert(0,'~/.hermes/plugins/fts5_memory'); import store; print(store.__file__)"
  /home/jo/.hermes/plugins/fts5_memory/store.py
```
Fix: `sys.path.insert(0, PLUGIN_DIR)` (per Env an das Python-Blöcke übergeben) statt
des Live-Pfads.

## F10 (P3) restart-and-verify: Substring-Gate matcht den Prompt-Text

`restart-and-verify.sh:24,29` sucht `PROBLEM=` und `id=` im gesamten Output; der Prompt
enthält beide Marker wörtlich (`id=<id>`, `PROBLEM=<Fehlertext>`).

Repro (`gate_demo.sh` mit exakt dieser Logik):
```
Fall A: "… PROBLEM=<Fehlertext> schreiben …"  -> FEHLER (obwohl kein Fehler)
Fall B: "Kein Treffer; id=unbekannt."         -> OK (obwohl kein Tool-Ergebnis)
```
Fix: auf ein strukturiertes Ergebnis prüfen (z. B. `id=\d+` plus `text=` und
`tools_used`-Feld aus `--json`), Marker aus dem Prompt entfernen.

## F11 (P3) miss_report: DB ohne `query_log` → Traceback

`miss_report.py:87` öffnet `read_only` (kein Schema-Init), `report()` ruft
`query_log_stats()` ohne Guard.

Repro:
```
DROP TABLE query_log (Kopie); python3 miss_report.py --db noqlog.db
  sqlite3.OperationalError: no such table: query_log   EXIT=1
```
Fix: `sqlite3.OperationalError` um `report()` fangen und die vorhandene
„Miss-Log ist leer"-Meldung ausgeben.

## F12 (P3) gate_messung: fehlende `questions.json` → Traceback, Store leakt

`tools/gate_messung.py:127-128` (Store vor `json.load`, kein `try/finally`; `store.close()`
erst Zeile 213). `GOLD` liegt außerhalb des Repos.

Repro:
```
HOME=.../fakehome python3 tools/gate_messung.py --db .../livecopy.db
  FileNotFoundError: .../memory-benchmark/questions.json   EXIT=1
```
Fix: `try/finally` um alles ab `store = Store(...)`; `GOLD` auf Existenz prüfen und
mit klarer Meldung (Exit 2) abbrechen.

## F13 (P3) wal_ursache `--labor` ohne Live-DB → Traceback

`tools/wal_ursache.py:119` verbindet ungeprüft; fehlende Datei → roher Traceback.

Repro: `W.LIVE_DB=<fehlt>; W.labor()` → `OperationalError: unable to open database file`,
Exit 1 ohne Meldung. Fix: Existenz-Check + `pathname2url`.

## P4-Kleinigkeiten

- **F14** `relink_superseded.py:26`: Backupname nur auf Sekunde → 15 Aufrufe = 1 Name,
  14 Kollisionen (überschreiben sich); zusätzlich keine Rotation/kein
  `integrity_check` des Backups (43 MB pro Lauf).
- **F15** `miss_report.py:79` + `store.py:2320`: `--limit -1` → SQLite `LIMIT -1` =
  unbegrenzt (gemessen 260 statt 5 Zeilen). `--limit < 0` ablehnen.
- **F16** `konflikt_inventur.py:130-131`: `origins` zählt ALLE Zeilen, `entries` nur
  gültige. Gemessen nach Schließen eines Ein-Chunk-Origins: `entries=25704`,
  `origins=2356`, tatsächlich gültige Origins `2355`. `_wo` auch hier anwenden.
- **F17** `konflikt_inventur.py`: `conn` wird nie geschlossen (kein `close()` in der Datei).
- **F18** `gate_messung.py:207-217`: Entscheidung nur Text, Exit immer 0 — auch bei
  „TRENNSCHAERFE … NICHT" (gemessen EXIT=0).
- **F19** `restart-and-verify.sh:14`: festes `sleep 8` ohne Readiness-Schleife;
  „activating" nach >8 s wird als Fehler gemeldet.

## Geprüft ohne Befund

- `importer.py` Idempotenz: 2. Lauf `0 neu, 0 geloescht, 0 geschlossen` (25112 Bestand).
- `importer.py` reconcile/purge: unlesbare Datei behält Bestand, Purge auf `seen`.
- `importer.py`: 25119 Kandidaten → 25112 Zeilen = `UNIQUE(hash, origin)` (gewollt).
- `miss_report.py`: fehlende DB → Exit 2 + Meldung; misses/hits korrekt getrennt.
- `relink_superseded.py`: Idempotenz (2. `--apply` = 0 Änderungen); Backup-Quelle
  `mode=ro` + `pathname2url`; Rollback über SAVEPOINT/BEGIN IMMEDIATE im Store.
- `konflikt_inventur.py`: `valid_until`-Filter und Schema-Guard für alte DBs; relativer
  Pfad und Leerzeichen im Pfad funktionieren.
- `verify.sh`: arbeitet auf `sqlite3.backup`-Kopie (kein RW-Open der Live-DB);
  Kopierfehler → Exit 2; provider/plugin/honcho/Budget-Checks greifen.
- `wal_ursache.py`: `inventur()` fängt `fuser`-Timeout und `PermissionError`.
- `gate_messung.py`: read-only Store + `--db`-Umlenkung wirken.
- `v11_diagnose.py`: `finally: store.close()` schließt auch im Fehlerpfad.
- Keine unquotierten Variablen in `verify.sh` / `restart-and-verify.sh` gefunden.
- `references/` existiert im Plugin nicht.
