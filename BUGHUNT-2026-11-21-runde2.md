# Bug-Hunt Report: /home/jo/.hermes/plugins/fts5_memory

- **Session:** `51e7528a-a24`
- **Scope:** comprehensive
- **Status:** closed
- **Started:** 2026-11-21T16:53:54.564874+00:00
- **Findings:** 11

> **Nachtrag (nach dem Hunt):** Alle sieben echten Findings sind in **0.1.11**
> gefixt — Commit `435aecb`, 230 Tests grün, Coverage 99 %, Pre-Commit-Hook
> sauber. Reindex danach: +1.487 / −7, Bestand 23.923, referenzierte
> verschachtelte `references/`-Dateien sind jetzt über `fts5_memory_search`
> auffindbar (Stichprobe `deployment-workflow` liefert Treffer).
> Die vier `S024`-Treffer (SHA1) sind False Positives (Dedupe-Hash mit
> `UNIQUE(hash, origin)`, kein Secret) und als solche triagiert.

## Summary

Runde 2 auf fts5_memory: 7 echte Findings, alle empirisch verifiziert (Pruefskripte unter ~/.hermes/cache/scratch/fts5_*.py). 4 S024-SHA1-Treffer als False Positive triagiert (Dedupe-Hash, kein Secret). Schwerpunkt Datenintegritaet: backup_paths() liefert nur die DB-Datei ohne -wal (Backup ist im WAL-Modus leer, nicht nur veraltet) — P1. integrity_check() committet fremde offene Transaktionen (P2). Importer uebersieht 140 verschachtelte references/*/*.md-Dateien (P2). Dazu 3xP3 (Miss-Log vor Budget-Cut, stats.db_bytes ohne WAL, optimize/VACUUM ohne try) und 1xINFO (Docstring/Code-Divergenz in log_query). Keine Fixes in dieser Runde. Ein Kandidat (backup_paths ignorierte Profilbindung) hat sich beim Nachlesen als nichtig erwiesen, weil _bind_profile in dieselbe Settings-Dict schreibt.

## Severity Breakdown

- 🟠 **P1:** 1
- 🟡 **P2:** 6
- 🔵 **P3:** 3
- ⚪ **INFO:** 1

## P1 Findings (1)

### 🟠 `[P1]` backup_paths() ignoriert die WAL-Datei — Backup ist leer statt veraltet
- **Pattern:** `DATA-LOSS-BACKUP`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/__init__.py:429`
- **Beschreibung:** backup_paths() liefert nur den Pfad der DB-Datei. Der Store laeuft im WAL-Modus (PRAGMA journal_mode=WAL in _connect), also liegen committete Transaktionen bis zum naechsten Checkpoint in memory.db-wal. Ein Backup, das der Pfadliste folgt, kopiert eine DB ohne ihre WAL. Verifiziert: Store mit 20 Eintraegen angelegt (1.030.032 Bytes in -wal), nur die Hauptdatei kopiert -> die Kopie hat nicht einmal die Tabelle entries ("no such table: entries"). Das Backup ist also nicht nur veraltet, sondern leer.
- **Evidenz:** `-wal: 1030032 Bytes | backup_paths(): ['k2.db'] | Original: 20 Eintraege | Kopie nur der DB-Datei: Tabelle fehlt komplett (no such table: entries)`
## P2 Findings (6)

### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/importer.py:10`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:131`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `hashlib.sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:500`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/tests/test_store.py:280`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `hashlib.sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` integrity_check() committet die offene Transaktion des Aufrufers
- **Pattern:** `TX-IMPLICIT-COMMIT`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:655`
- **Beschreibung:** integrity_check() ruft conn.commit() ohne zu pruefen, ob der Aufrufer eine offene Transaktion hat. Damit committet es fremde, noch nicht abgeschlossene Arbeit. Konkreter Aufrufer: _migrate() ruft integrity_check(rebuild_on_failure=True) mitten in einer Sequenz aus skill-Backfill-UPDATEs und dem Marker INSERT OR REPLACE INTO meta(skill_backfill_version), die erst danach committed werden sollen. Der Commit macht den Marker vorzeitig persistent: schlaegt der Rest der Migration fehl, gilt der Backfill als erledigt und laeuft nie wieder. Verifiziert: offene Transaktion (in_transaction=True), integrity_check(), rollback() -> die eingefuegte Zeile ueberlebt den Rollback.
- **Evidenz:** `Transaktion offen vorher: True | Zeile ueberlebt rollback(): True`
### 🟡 `[P2]` Importer erfasst keine verschachtelten references/ — Skill-Doku bleibt unsichtbar
- **Pattern:** `IMPORT-GLOB-SHALLOW`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/importer.py`
- **Beschreibung:** importer.iter_sources sammelt Referenzdateien mit dem Glob SKILLS_ROOT/**/references/*.md. Dieses Muster erfasst nur direkt unter references/ liegende Dateien, keine Unterordner. Real vorhanden sind aber verschachtelte Ordner wie ivory-green/references/deployment-workflow/*.md. Diese Dateien werden nie importiert und sind damit fuer fts5_memory_search unsichtbar — obwohl sie zum dokumentierten Skill-Bestand gehoeren. Anmerkung: purge_missing_origins loescht sie nicht (sie waren nie im Index), es ist ein Vollstaendigkeits-, kein Datenverlust-Bug.
- **Evidenz:** `Glob: os.path.join(SKILLS_ROOT, \"**\", \"references\", \"*.md\") | real vorhanden: skills/ivory-green/ivory-green/references/deployment-workflow/*.md (mehrere Dateien)`
## P3 Findings (3)

### 🟢 `[P3]` Miss-Log zaehlt Treffer vor der Budget-Kuerzung — Log und Block widersprechen sich
- **Pattern:** `LOG-BEFORE-FILTER`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/__init__.py:495`
- **Beschreibung:** prefetch() loggt den Miss-Log-Eintrag mit len(hits) nach minScore/includeSources, aber VOR der Budget-Kuerzung. Der Kommentar an der Log-Stelle behauptet "geloggt wird, was der Agent wirklich zu sehen bekam" — das stimmt nur fuer die Filter, nicht fuer das Token-Budget. Verifiziert bei vier Treffern und prefetchTokens 40/30/25: der Agent bekam 3 bzw. 2 Treffer im Block, das Log behauptet 4. Folge: Das Gold-Set wird aus einer Statistik gebaut, die Treffer zaehlt, die nie im Kontext ankamen. Derselbe Fehlertyp wie in Runde 1 (minScore/includeSources), nur eine Stufe spaeter.
- **Evidenz:** `budget=40 | im Block: 3 | im Log (hits): 4 — budget=30 | im Block: 2 | im Log (hits): 4`
### 🟢 `[P3]` stats().db_bytes misst nur die Hauptdatei — bei WAL sind es 4 KB statt 1 MB
- **Pattern:** `STATS-IGNORES-WAL`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:923`
- **Beschreibung:** stats() meldet db_bytes als Groesse der Hauptdatei. Im WAL-Modus liegt der aktuelle Bestand aber in memory.db-wal, bis ein Checkpoint laeuft. Verifiziert: db_bytes=4096 gemeldet, -wal=1.030.032 Bytes — 100% des Bestands liegen im WAL. Wer aus der Stats-Ausgabe auf den Speicherbedarf schliesst (oder ein Backup-Volumen plant), sieht 4 KB statt 1 MB.
- **Evidenz:** `db_bytes (gemeldet): 4096 | -wal Bytes: 1030032 | WAL-Anteil am Bestand: 100%`
### 🟢 `[P3]` optimize() faengt VACUUM-Fehler nicht ab — Reindex meldet Fehler nach erfolgreichem Import
- **Pattern:** `CRON-FAIL-AFTER-COMMIT`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:636`
- **Beschreibung:** optimize() ruft conn.execute("VACUUM") ohne try/except. VACUUM braucht exklusiven Zugriff und wirft bei parallelem Leser/Schreiber "database is locked". Aufrufpfad: import_all() -> store.optimize() nach dem Reindex. Der Import ist zu diesem Zeitpunkt bereits committet; die Exception bricht trotzdem den ganzen Lauf ab, der Cron-Job meldet einen Fehler und der naechste Lauf startet mit falschem Zustand (last_index_run gesetzt, optimize nie gelaufen).
- **Evidenz:** `optimize() enthaelt try/except: False (inspect.getsource) — VACUUM ohne Fehlerbehandlung`
## INFO Findings (1)

### ℹ️ `[INFO]` log_query(): Docstring beschreibt die alte Rollover-Logik, Code macht das Gegenteil
- **Pattern:** `DOC-CODE-DIVERGENCE`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:689`
- **Beschreibung:** Der Docstring von log_query() sagt "der Rollover wird nur bei jeder 100. Zeile geprueft". Der Code direkt darunter macht bei JEDEM Insert ein SELECT COUNT(*) und begruendet das im Kommentar ausdruecklich als bewusste Entscheidung ("Rollover exakt statt ungefaehr"). Zwei widersprechende Aussagen im selben Block: der Docstring beschreibt das alte Verhalten. Wer den Code spaeter optimiert, orientiert sich am Docstring und baut die Modulo-Pruefung wieder ein.
- **Evidenz:** `Docstring: "der Rollover wird nur bei jeder 100. Zeile geprueft" | Code: SELECT COUNT(*) bei jedem Insert, Kommentar "Rollover exakt statt ungefaehr"`