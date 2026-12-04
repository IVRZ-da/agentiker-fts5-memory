# Bug-Hunt Runde 20 — fts5_memory

**Datum:** 03.12.2026 · **Scout-Session:** `6e17b2fe-408` · **Commit:** 238ef62 (0.1.50)
**Datenbasis:** Produktions-DB 25.712 Einträge (25.168 offen), 41,6 MB, Snapshot 23:22 per
`sqlite3.backup()` aus einer `mode=ro`-Quelle. Alle Proben auf Kopien; die Live-DB wurde
ausschließlich read-only geöffnet.
**Baseline:** `pytest tests -q --no-cov` → Exit 0; Coverage `--cov-fail-under=90` → 95,63 %
(__init__.py 97 %, importer.py 94 %, store.py 94 %). `ruff`/Pre-Commit nicht erneut gelaufen
(kein Code geändert).

## Vorgehen

1. Invarianten-SQL gegen die Arbeitskopie (Doppelpositionen, tote Zeiger, FTS-Drift, Ketten).
2. Diff-first-Review der Fixwelle 0.1.48–0.1.50 (Transaktionsmuster, Positionsfixpunkt,
   Kettenprüfung).
3. Drei parallele Tiefenanalysen (Transaktionen, Tool-Fuzzing, DB-Forensik) mit je eigenem
   Bericht; jeder P1 aus den Berichten wurde anschließend **selbst** nachgestellt.
4. Triage in der Hunt-Session (14 Findings), Reparaturweg der Live-DB auf einer frischen
   Kopie belegt.

---

## P1

| ID | Ort | Mechanismus | Beleg |
|---|---|---|---|
| **R20-01** | store.py:1957-1960 (`optimize`), 2127-2146 (`log_query`) | `INSERT …; conn.commit()` liegt in einem `except sqlite3.OperationalError` bzw. `except (sqlite3.Error, ValueError, TypeError)` **ohne `rollback()`**. Scheitert der COMMIT (SQLITE_FULL/IOERR/BUSY), bleibt die Transaktion offen. Der nächste Schreibpfad liest `conn.in_transaction == True` und hält sie über `_betrete_schreib_tx` (121-128) für **fremd**: er setzt nur einen SAVEPOINT und RELEASEd ihn. Committet wird nie wieder — alle weiteren Writes des Threads sind still verloren. | Selbst reproduziert (subA/probe_g): `optimize()` scheitert am COMMIT → `in_transaction True`; `replace_origins()` meldet `added=1`, sichtbar aus zweiter Verbindung 0, nach Verbindungsende 0. |
| **R20-02** | Live-DB, `query_log` (root 6866); store.py:2109-2146 | Baum ist **seitenweise** gemischt: zwei Zellen tragen FTS5-`_data`-Payload (9 B Structure-Record, 62 B Segment-Blob) mit `query = NULL` trotz `NOT NULL`, 98 Index-Einträge fehlen, `Rowid 445 out of order`. Über SQL nicht erzeugbar (`NOT NULL` wirft), also ein fremdes Seitenbild im Tabellenbaum. Folge: `miss_report.py --days 30` bricht mit `database disk image is malformed` ab; jeder weitere INSERT vergrößert die Indexinkonsistenz (50 Inserts → 50 zusätzliche Meldungen). | `PRAGMA integrity_check` auf Live-DB und Kopie; `ids 1,10` nur im Full-Scan; Zeitachse: Backups 02.12. 04:31 und 03.12. 04:30 ok, 03.12. 19:04 und 23:12 korrupt. |
| **R20-03** | store.py:761-834 (`_connect`), 728-759 (`_wal_besitz_pruefen`) | Mehrere kurzlebige Prozesse (`hermes -z`, Cron, Tools) öffnen dieselbe Datei; wer als letzter schließt, checkpointet und **löscht die `-wal`**. Eine parallel laufende Instanz hält den gelöschten Inode weiter und schreibt hinein; nach dem Reconnect entsteht eine neue WAL-Generation, während im Pager noch alte Seiten liegen → gemischte Generationen. Genau die Klasse, die `query_log` zerstört hat. | `~/.hermes/logs/agent.log`: `WAL-Inode gewechselt` 17:25:57 (`-> None`), 17:28:40, 17:39:49, 17:40:15, 18:37:08 — dazu `disk I/O error` 17:34–17:39 bei `add`, `forget_content`, `stats`. Und weiter im Betrieb: 23:32:32 und 23:37:59 (`25822197 -> 25904506`). |

---

## P2

| ID | Ort | Mechanismus | Beleg |
|---|---|---|---|
| **R20-04** | store.py:547-561 vs. 571-576 | Der IO-Zweig des Retry-Dekorators ruft `_verbindung_verwerfen()` **vor** jeder `fremde_tx`-Prüfung: offene Aufrufer-TX ist weg, der Retry läuft auf einer neuen Verbindung ohne TX (`eigene_tx=True`) und gibt „ok" zurück. R19-08 gilt nur im Sperr-Zweig. | Selbst reproduziert (subA/probe_f): `set_meta ok`, Aufrufer-Arbeit sichtbar 0, `rollback()` → `ProgrammingError: closed database`. |
| **R20-05** | store.py:2028-2100 | `integrity_check()` prüft ausschließlich den FTS-Rückindex (`INSERT … 'integrity-check'`), nie `PRAGMA integrity_check`/`quick_check`. `verify.sh` meldet deshalb **„Integritaet: ok"**, obwohl die DB seit 03.12. 17:xx strukturell kaputt ist — das Gate lügt grün. | verify.sh:104-109 + Live-Messung (R20-02). |
| **R20-06** | store.py:2453 (`forget_content`) | Einziger Schreibpfad ohne das neue Muster: unbedingtes `conn.commit()`; eine offene Aufrufer-TX wird mitcommittet, ihr `rollback()` ist wirkungslos. Im CHANGELOG 0.1.49 als „bleibt beim eigenen Abschluss" bewusst belassen, widerspricht aber dem im Modul behaupteten Vertrag (store.py:1615-1617). | subA/probe_a: `fremde_arbeit_ueberlebt_rollback: 1`. |
| **R20-07** | __init__.py:333, store.py:650 | `dbPath` in ein nicht existierendes Verzeichnis: `makedirs` legt still eine leere DB an, `add` meldet Erfolg, `search` findet später nichts Altes. Ein Tippfehler im Pfad erzeugt ein Phantom-Gedächtnis ohne jede Warnung. | Selbst gemessen: Store legt 4-KB-Datei an, `add` → 1, `search` findet. |
| **R20-08** | store.py:531-602 | `_heilt_io_fehler` verwirft bei `SQLITE_IOERR` die Verbindung und wiederholt einmal — ohne `quick_check`, ohne lautes Ausfall-Banner. Der Zustand „Datei ist seitenweise kaputt" bleibt unsichtbar, solange SQLite nicht selbst wirft (17:34–17:38 im Log). | subC/subC.md P1-3 + agent.log. |

---

## P3

| ID | Ort | Mechanismus |
|---|---|---|
| R20-09 | store.py:2666/2017 | `stats`/`doctor` geben `db_path` in `json.dumps(ensure_ascii=False)`; ein Lone-Surrogat im Pfad macht die Antwort dauerhaft nicht UTF-8-serialisierbar (subB B1). |
| R20-10 | store.py:176, 179-181, 162-164, 2300, 135 | Fehler- und Fremd-TX-Zweige der neuen Helfer sind ungetestet (Coverage-Miss). R19-15 schloss „SAVEPOINT-Rollback" nur für `add_many`. |
| R20-11 | store.py:2118-2122 vs. 2108 | `log_query`-Docstring begründet ausführlich „Deshalb KEIN `_heilt_io_fehler`" — der Dekorator ist gesetzt, und weil der Body alle `sqlite3.Error` fängt, sieht der Dekorator ohnehin nie einen Fehler. |
| R20-12 | tools/relink_superseded.py:26-39 | Vierter RW-Schreiber auf der Live-DB ohne `Store`, ohne `_wal_besitz_pruefen`, ohne `busy_timeout`, ohne `mode=ro`; kann als „letzter Schließer" die `-wal` löschen. |
| R20-13 | `~/.hermes/fts5_memory/memory.db-wal.bak-pre-migration` | 47,3 MB WAL einer alten Generation liegt im DB-Verzeichnis (19.11.). Wird sie je zurückbenannt, bietet sie eine fremde Generation an. |
| R20-14 | store.py:105-116 | `busy_timeout_vorher` bleibt bei Verbindungswechsel stehen (`local.conn is None` → `return`); bei extern gesetzten Timeouts stiller Konfigurationsverlust. |

---

## Widerlegt (geprüft, kein Befund)

- **R17-07 „Thread nach Lock-Timeout dauerhaft schreibunfähig"** — hält. Nach 15,5 s Timeout
  `in_transaction False`, nächster Write in 0,00 s (subA/probe_d, eigene Probe).
- **R19-08 „BUSY im SAVEPOINT committet fremde Arbeit"** — hält; `add` wirft sofort, Aufrufer-TX
  bleibt lesbar und rückrollbar (subA/probe_i).
- **R19-13 busy_timeout-Restore** — hält (extern 30000 bleibt 30000).
- **`fremde_tx`-Leak nach Aufrufer-Commit** — nicht erreichbar, jeder Schreibpfad setzt den
  Status über `_betrete_schreib_tx` neu (eigene Probe in `diffreview.md`).
- **Doppelter Hash im selben `add_many`-Batch** — Batch wird vorher dedupliziert (eigene Probe).
- **Rollback-Journal über WAL-DB (meine Arbeitshypothese)** — ausgeschlossen: `journal_mode=DELETE`
  scheitert mit offenem Leser (`database is locked`), nie eine `-journal` im Verzeichnis; die
  Seitenmischung kam über eine zweite **WAL**-Generation.
- **VACUUM/DDL im Tatfenster** — `page_count` monoton, `freelist` unter der 15-%-Schwelle,
  `schema_version` konstant; `_backup_vor_migration` verweigert auf der kaputten Datei sogar die
  Migration (`RuntimeError: Migrationssicherung nicht integer`), d. h. die Reissleine greift.
- **Freelist-/Doppelvergabe** — `dbstat`: 0 Seiten mit mehreren Besitzern.
- **Testhilfen schreiben in die Live-DB** — alle Byte-Patches (`tests/test_hunt_r7.py`,
  `test_provider.py`) liegen in `tmp_path`; die Korruption ist nicht testgemacht.
- **`meta._probe`** — `prune_session_fakten` entfernt es korrekt; es belegt nur einen
  Fremdschreiber nach 04:30 (eigene Probe).
- **Inventur „1 toter Verweis / 1 Selbstzeiger"** — Messfehler der `NOT IN`-Abfrage
  (`superseded_by=0` zählt mit); echt: 0 tote Zeiger, 0 Selbstzeiger (subA).
- **Fuzzing:** ~5.458 Fälle über alle sieben Tools — 0 Exceptions, 0 unerwartete Zeilen-/
  Schema-Änderungen an der Kopie (subB K1/K3).

---

## Reparaturweg der Live-DB (auf frischer Kopie belegt, `repair2.db`)

```
0  count 395          ic = Tree 6866 … Rowid 445 out of order
1  REINDEX query_log_created_idx                  -> ic weiterhin rot (Zellfehler)
2  DELETE FROM query_log WHERE typeof(created_at)<>'text' OR query IS NULL  -> ic = ok
3  DELETE FROM query_log WHERE length(created_at) < 10                       -> ok
4  DELETE FROM query_log (Rest)                                              -> ok
5  INSERT Probezeile                                                          -> ic ok, quick_check ok
```

Die Reihenfolge ist entscheidend: **erst REINDEX, dann DELETE**. Ohne REINDEX sucht das DELETE
über den kaputten Index und bricht mit `database disk image is malformed` ab (so bei subC
gesehen). `query_log` ist reines Miss-Log (max. 5.000 Zeilen) — es geht kein Wissensbestand
verloren, nur Telemetrie. Kein VACUUM, kein Restore, keine Datei-Umschreibung nötig.

**Nicht** empfohlen: `VACUUM` auf der kaputten Datei, Migration anstoßen, `DELETE` ohne vorheriges
`REINDEX`.

## Fix-Empfehlung (drei Wellen, nach Freigabe)

**Welle 1 — Datenverlust und Sichtbarkeit (P1/P2)**
1. `log_query`/`optimize`: COMMIT in eigenes `try`, bei Fehler `conn.rollback()`;
   `log_query` behält „Fehler brechen die Suche nie" (kein Werfen), aber räumt auf.
2. `_transaktion_zuruecksetzen` nach jedem gefangenen `sqlite3.Error` im Body aufrufen.
3. `integrity_check()` um `PRAGMA quick_check` erweitern (`db_check`-Feld), verify.sh gibt ihn aus.
4. IO-Zweig des Dekorators: `fremde_tx` **vor** `_verbindung_verwerfen` prüfen und die Methode
   mit Fehler beenden statt „ok" zu melden.

**Welle 2 — Betriebssicherheit der WAL**
5. Ein Schreiber pro DB: kurzlebige Prozesse (`hermes -z`, Cron, Werkzeuge) gehen über eine
   IPC/Socket-Schnittstelle oder öffnen `read_only`; `relink_superseded.py` auf `Store` umstellen.
6. `journal_mode=WAL` nur setzen, wenn er nicht schon gesetzt ist; WAL-Verlust (Inode `None`)
   als lautes Ausfall-Banner + `quick_check`.
7. `forget_content` auf `_in_schreib_tx` umstellen (Vertrag „kein Commit auf fremder Arbeit").

**Welle 3 — Haushalt (P3)**
8. dbPath-Anlage: Warnung „neue DB angelegt, 0 Einträge" + `stats`-Feld.
9. Testlücken R20-10 (Fehlerpfade `_in_schreib_tx`, toter Nachfolger), Doku-Drift R20-11,
   Surrogat-JSON R20-09, `-wal`-Altlast R20-13 aus dem DB-Verzeichnis entfernen,
   `busy_timeout_vorher` beim Verbindungsverwerfen löschen.

## Status

15 Findings (3× P1, 5× P2, 7× P3 — R20-15 kam beim Fixen hinzu: derselbe COMMIT-Defekt steckte
auch in add, add_many, replace_origins und relink).

**Behoben in 0.1.51 (Commit 8f123f0, deployt, `verify.sh` → Ergebnis OK):**
- **R20-01 / R20-15** `_beende_schreib_tx` rollt einen gescheiterten COMMIT zurück; `log_query`
  und `optimize` laufen über `_in_schreib_tx`. Belegt mit einer Connection-Klasse, deren
  `commit()` „database or disk is full" wirft: vorher `in_transaction` True und der Folge-Write
  unsichtbar, danach False und sichtbar. 6 Tests in `tests/test_r20_fixes.py`.
- **R20-04** Der IO-Zweig prüft `fremde_tx` und wirft, statt auf einer neuen Verbindung „ok" zu
  melden. Zwei Alt-Tests (test_io_retry, test_r17_fixes) deckten dabei auf, dass die Verbindung
  doppelt verworfen wurde — mitkorrigiert.
- **R20-05** `integrity_check()` liefert `db_ok`/`db_detail` aus `PRAGMA quick_check`;
  `verify.sh` meldet „DB-Struktur". Auf der kaputten Kopie: FTS-Check `ok`, `db_ok` False mit
  der echten Fehlermeldung — genau die Lücke, die das Gate vorher grün ließ. Live jetzt:
  `Integritaet: ok · DB-Struktur: ok`.
- **R20-06** `forget_content` committet keine fremde Arbeit mehr.

**Datenreparatur (04.12. 10:10):** `query_log`-Baum per `REINDEX` + `DELETE` der zwei
Blob-Zeilen im laufenden Betrieb repariert (0,01 s), Sicherung
`memory.db.bak-r20-repair-20261204-101006` (43 MB, 26.363 Einträge, Zeilenzahl vor/nach gleich).
`integrity_check` ok, `quick_check` ok, `miss_report.py --days 30` läuft wieder (402 Anfragen).
Korrektur zur ersten Fassung: die „138 kaputten created_at-Werte" waren Phantom-Zellen des
defekten B-Trees — nach dem Reindex sind alle 402 Restzeilen regulär, die Telemetrie ist
vollständig.

**Welle 2 — behoben in 0.1.52 (Commit 0f6d5ba, deployt, `verify.sh` → OK):**
- **R20-03** Die Messung hat die Annahme widerlegt: nicht fremde Prozesse, sondern der eigene
  Prozess. `lsof`/`/proc` zeigten nur den Gateway; ein kurzlebiger RW-Store änderte den
  WAL-Inode in 60 s nicht. Im `agent.log` folgt jeder der sieben Wechsel 130 ms nach
  `reason=agent close`/`memory trim`: `Store.close()` schließt alle Verbindungen, SQLite löscht
  beim letzten Close die `-wal`, andere Agenten bauen lazy auf — in der Lücke hält niemand die
  Datei, der nächste `_connect()` legt eine neue Generation an, während ein Thread noch auf dem
  alten Pager steht. Fix: `_anker_halten()` hält eine dauerhafte Verbindung pro DB-Pfad
  (Modul-Ebene, `atexit`), damit gibt es keinen letzten Close mehr. Nur für bestehende Dateien.
- **R20-08** Nach einem IO-Fehler läuft `PRAGMA quick_check`; ein Schaden wird als
  `DB-STRUKTUR: …` in `last_error` und im ERROR-Log gemeldet statt still wiederholt.
- **R20-07** Ein `dbPath` ohne Bestand wird gemeldet (Warnung + `db_neu_angelegt` in `stats`).
- 6 neue Tests in `tests/test_r20_welle2.py`, Suite grün, Coverage 95,33 %.

**Welle 3 — behoben in 0.1.53:**
- **R20-09** `stats`/`doctor` entschaerfen `db_path` per `_pfad_anzeigbar()` (`backslashreplace`)
  — ein Lone-Surrogat aus `os.fsdecode` machte die Tool-Antwort dauerhaft nicht transportfaehig.
- **R20-14** `busy_timeout_vorher` wird mit der Verbindung geloescht; vorher schrieb der naechste
  Retry den alten Wert auf die neue Verbindung und verwarf ein extern gesetztes Timeout.
- **R20-12** `relink_superseded.py:backup()` liest die Live-DB per `mode=ro`-URI; die RW-
  Rohverbindung war der vierte Schreiber ohne Buchfuehrung. Das Werkzeug selbst nutzte schon
  den Store.
- **R20-13** Die 47,3-MB-`memory.db-wal.bak-pre-migration` (19.11., Inode 25834675, fremde
  Generation) wurde verschoben, nicht geloescht: `~/.hermes/cache/scratch/r20c/alt-wal/`.
- **R20-10** Fehler- und Fremd-TX-Zweige der Helfer getestet (Commit-Fehler mit Rollback,
  bereits verworfene TX, eigene und fremde TX plus Exception) — 9 Tests.
- **R20-11** war bereits in 0.1.51 erledigt (Docstring beschreibt den R20-01-Rahmen korrekt).

**Offen:** nichts aus Runde 20. Beobachtung: WAL-Inode 25843093 unveraendert, 7 Wechsel im Log
gesamt; der Live-Beweis fuer den Anker bleibt das Ausbleiben weiterer Wechsel beim naechsten
Agent-Ende.

## Artefakte

`~/.hermes/cache/scratch/r20/`:
`memory-r20.db` (Arbeitskopie) · `invarianten.txt` · `diffreview.md` · `analysen.md` ·
`befunde.md` · `coverage.txt` · `repair2.db` (Reparaturbeleg) · `subA.md` + `subA/probe_*.py` ·
`subB.md` · `subC.md` + `subC/exp*.py` + `subC/repair.py`
