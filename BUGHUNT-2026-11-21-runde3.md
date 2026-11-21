# Bug-Hunt Report: /home/jo/.hermes/plugins/fts5_memory

- **Session:** `3d29e958-7c1`
- **Scope:** comprehensive
- **Status:** open
- **Started:** 2026-11-21T17:59:26.005076+00:00
- **Findings:** 10

## Severity Breakdown

- 🟠 **P1:** 1
- 🟡 **P2:** 4
- 🔵 **P3:** 4
- ⚪ **INFO:** 1

## P1 Findings (1)

### 🟠 `[P1]` Quelldatei mit null neuen Chunks behaelt ihre alten Eintraege dauerhaft im Index
- **Pattern:** `STALE-INDEX`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:539`
- **Beschreibung:** replace_origins() bekommt nur Origins mit mindestens einem neuen Chunk. Schrumpft eine Quelldatei auf null Chunks (leer, nur Ueberschriften, oder alle Chunks werden von _nur_ueberschriften gefiltert), fehlt sie im Mapping, wird nicht angefasst - und purge_missing_origins() schuetzt sie, weil sie in seen steht. Die alten Chunks bleiben dauerhaft im Index und werden weiter als gueltige Fakten zurueckgegeben.
- **Evidenz:** `Probe: SKILL.md mit 'Port 8081 gehoert zu SearXNG' -> 1 Chunk. Datei auf '# Demo / ## Nur noch Ueberschrift' geschrieben, import_all() -> added=0 removed=0 stale=0, count=1, search('SearXNG')=1 Treffe...`
## P2 Findings (4)

### 🟡 `[P2]` Jeder Store-Start mutiert das Schema (DROP/CREATE TRIGGER) - read-only DB nicht oeffenbar
- **Pattern:** `DDL-ON-OPEN`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:452`
- **Beschreibung:** _migrate() fuehrt bei jedem Store()-Aufruf unbedingt DROP TRIGGER IF EXISTS entries_au + CREATE TRIGGER aus (plus CREATE INDEX IF NOT EXISTS). Das ist eine Schema-Mutation in sqlite_master bei jedem Start: die WAL waechst, schema_version aendert sich, und eine read-only vorliegende DB (Restore, Verify, Read-Replica) laesst sich gar nicht oeffnen. Der Trigger muss nur ersetzt werden, wenn seine gespeicherte Definition von UPDATE_TRIGGER abweicht.
- **Evidenz:** `Reine Store()-Aufrufe auf einer Kopie der echten DB: WAL 24.752 -> 32.992 Bytes. Trace von _migrate: DROP TRIGGER IF EXISTS entries_au; CREATE TRIGGER entries_au ... (schreibend). chmod 400 auf DB/-wa...`
### 🟡 `[P2]` fts5_memory_add speichert content=null als Fakt "None"
- **Pattern:** `TYPE-COERCION`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/__init__.py:717`
- **Beschreibung:** handle_tool_call wandelt den content-Parameter mit str() um. Ein vom Modell gesendetes null wird damit zum String 'None' und als gueltiger Fakt gespeichert (not text ist False, weil 'None' truthy ist). Zahlen und Listen landen ebenso als '12345' bzw. ['a'] im Gedaechtnis. Diese Eintraege werden danach von der Suche als Fakten zurueckgegeben.
- **Evidenz:** `handle_tool_call('fts5_memory_add', {'content': None}) -> {"added": true, "id": 5}; list_recent zeigt 'None'. Ebenso 12345 -> '12345' und ['a'] -> "['a']". Folgebeleg: search({'query': None}) findet d...`
### 🟡 `[P2]` Leiche einer abgebrochenen Migration (entries_rebuild) macht den Store dauerhaft unoeffenbar
- **Pattern:** `MIGRATION-NOT-RESUMABLE`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:357`
- **Beschreibung:** _migrate_hash_scope() legt die Hilfstabelle mit CREATE TABLE entries_rebuild an (ohne IF NOT EXISTS und ohne vorheriges Aufraeumen). Liegt aus einem frueheren, nicht sauber zurueckgerollten Lauf bereits eine solche Tabelle in der DB, scheitert jedes weitere Store() mit 'table entries_rebuild already exists'. Es gibt keinen Wiederaufnahme- oder Reparaturpfad: der Store ist dauerhaft tot, alle Tools und der Prefetch fallen aus.
- **Evidenz:** `DB mit altem Schema (global UNIQUE(hash)) plus CREATE TABLE entries_rebuild(...) -> Store() wirft OperationalError: table entries_rebuild already exists; zweiter Versuch identisch. Ohne die Leiche mig...`
### 🟡 `[P2]` Test-Suite nach 0.1.11 rot: backup_paths-Test nicht angepasst und nicht hermetisch
- **Pattern:** `RED-SUITE`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/tests/test_provider.py:615`
- **Beschreibung:** Nach dem WAL-Fix in 0.1.11 (backup_paths liefert jetzt auch -wal/-shm) wurde tests/test_provider.py:615 nicht mitgezogen. Die Suite ist rot: test_faellt_ohne_dbpath_auf_default_zurueck vergleicht gegen [memory.db] und bekommt [memory.db, memory.db-wal, memory.db-shm]. Der Test ist zusaetzlich nicht hermetisch: er haengt am realen Dateisystem (~/.hermes/fts5_memory), weil backup_paths nur existierende Dateien listet.
- **Evidenz:** `pytest tests -q: 229 passed, 1 failed, EXIT=1. FAILED TestBackupPaths::test_faellt_ohne_dbpath_auf_default_zurueck - 'Left contains 2 more items, first extra item: .../memory.db-wal'. Der Runde-2-Repo...`
## P3 Findings (4)

### 🟢 `[P3]` Integritaetspruefung bei jedem Start: 23.923 Einzel-SELECTs, 203 ms statt dokumentierter 0,08 s
- **Pattern:** `OPEN-COST`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:448`
- **Beschreibung:** _migrate() ruft integrity_check(rebuild_on_failure=True) bei jeder Store-Instanz auf. 'integrity-check' mit rank=1 prueft die Docsize-Zeile jeder einzelnen Content-Zeile: auf der realen DB (23.923 Eintraege) sind das 23.923 Einzel-SELECTs und 203 ms pro Oeffnen - der Docstring nennt 0,08 s. Der Aufwand skaliert linear mit dem Bestand und liegt auf jedem Agent-Start, obwohl sich seit dem letzten Check meist nichts geaendert hat. Ein Stempel (file_stamp aus _file_stamp) im meta-Table wuerde genuegen.
- **Evidenz:** `Trace von _init_schema auf einer Kopie der echten DB: 23.952 Statements, davon 23.923x 'SELECT sz FROM entries_fts_docsize WHERE id=?'; Dauer 203 ms (zweite Instanz 221 ms). integrity_check allein 203...`
### 🟢 `[P3]` prefetch() verwirft das uebergebene session_id - Miss-Log ohne Session-Zuordnung
- **Pattern:** `DEAD-PARAM`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/__init__.py:531`
- **Beschreibung:** prefetch() nimmt ein session_id-Keyword entgegen, benutzt es aber nie: der Miss-Log-Eintrag schreibt self._session_id (gesetzt nur von on_session_start/on_session_switch). Ruft Hermes den Hook ohne vorherigen Session-Start auf, landet jeder Prefetch mit session_id='' im Log - die Auswertung 'welche Session hatte den Miss' ist dann unmoeglich, obwohl der Aufrufer die ID mitliefert.
- **Evidenz:** `prefetch('Port 8081', session_id='sess-123') -> letzter query_log-Eintrag: session='' channel=prefetch hits=4. grep zeigt: prefetch-Signatur hat session_id, Zeile 531 loggt aber session_id=self._sessi...`
### 🟢 `[P3]` 'no such column' gilt als erwartbarer Query-Fehler - Schemafehler bleiben stumm
- **Pattern:** `MISCLASSIFIED-ERROR`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:125`
- **Beschreibung:** _QUERY_ERROR_HINTS enthaelt 'no such column'. Damit gilt ein Schemafehler (fehlende Spalte, z.B. nach einer halben Migration) als erwartbarer kaputter MATCH-Ausdruck und wird still zu 'keine Treffer' verworfen - ohne last_error, ohne WARN. Der Kommentar direkt darueber sagt, genau das duerfe nicht passieren ('Infrastrukturfehler ... darf nicht als keine Treffer durchgehen').
- **Evidenz:** `sqlite3 wirft OperationalError('no such column: fehlende_spalte'); any(h in meldung for h in _QUERY_ERROR_HINTS) ist True -> der Pfad in _run_match liefert [] und setzt kein last_error. Realer Fall: s...`
### 🟢 `[P3]` optionale Tool-Parameter mit null liefern TypeError statt Default
- **Pattern:** `NONE-PARAM`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/__init__.py:648`
- **Beschreibung:** Tool-Parameter werden mit int(args.get(...)) gelesen. Schickt das Modell explizit null (kommt bei optionalen Feldern regelmaessig vor), wirft int(None) TypeError; der Handler faengt das breit und gibt {"error": "int() argument must be ..."} zurueck, statt den Default zu nehmen. Betroffen: limit bei search (648), limit bei list (724), id bei forget (730).
- **Evidenz:** `search({'query':'Port','limit':None}) -> error int() ... NoneType; forget({'id':None}) und list({'limit':None}) ebenso. Mit fehlendem Feld funktionieren dieselben Aufrufe (Default 6/20).`
## INFO Findings (1)

### ℹ️ `[INFO]` Importer: latin-1 wird zu U+FFFD, BOM bleibt im Chunk, Symlink erzeugt Dubletten
- **Pattern:** `IMPORT-ENCODING`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/importer.py:143`
- **Beschreibung:** Drei Randfaelle im Importer, alle ohne Absturz, aber mit stillem Datenverlust in der Suche: (1) _lies liest mit errors='replace', eine latin-1-Datei wird mit U+FFFD indexiert - Umlaute sind dann nicht mehr auffindbar; (2) ein UTF-8-BOM bleibt im ersten Chunk (encoding='utf-8' statt 'utf-8-sig'), der Chunk beginnt mit U+FEFF; (3) ein Symlink auf eine bereits importierte Datei erzeugt einen zweiten Origin mit denselben Chunks - der Dedupe greift nur pro Origin, also steht der Inhalt doppelt im Index.
- **Evidenz:** `latin-1-Datei 'Port 4711 Gr\\xfc\\xdfe' -> Chunk enthaelt U+FFFD, Suche nach 'Grüße' findet nichts. BOM-Datei -> erster Chunk startet mit '\\ufeff'. Symlink demo2/SKILL.md -> demo/SKILL.md: derselbe I...`

---

## Nachtrag: Verifikation nach dem Fix (0.1.12)

Alle Fixes wurden nach dem Einbau erneut gegen den Code ausgefuehrt, nicht nur gegen die
Tests:

| Finding | Vorher | Nachher |
|---|---|---|
| P1 geschrumpfte Datei | `search('SearXNG')` = 1 Treffer, `removed=0` | 0 Treffer, `removed=1`; unlesbare Datei behaelt ihren Anteil (Test) |
| P2 Schema-Mutation | WAL 24.752 -> 32.992 B, `schema_version` +2 pro Start | WAL unveraendert, `schema_version` 281 -> 281 |
| P2 Rebuild-Leiche | `OperationalError: table entries_rebuild already exists` | Store oeffnet, Bestand migriert, Suche traegt |
| P2 content=null | `{"added": true}`, Fakt "None" | `{"added": false, "error": ...}` |
| P2 rote Suite | 229 passed / 1 failed | 241 passed / 0 failed |
| P3 Startkosten | 196 ms (23.923 Einzel-SELECTs) | 1 ms bei sauberem Lauf, 196 ms nach Crash/Write |
| P3 session_id | `session=''` | `session='sess-123'` |
| P3 no such column | still verschluckt | `last_error` + WARN |
| P3 null-Parameter | TypeError als error | Default (kaputter Typ bleibt Fehler) |
| INFO BOM | Chunk beginnt mit U+FEFF | BOM entfernt |

Coverage: 98 % (`__init__.py` 98, `importer.py` 100, `store.py` 98).

### Korrektur zur Formulierung des P2-Findings

Der Finding-Titel nennt "read-only DB nicht oeffenbar". Richtig ist: das *Oeffnen selbst*
mutiert seit 0.1.12 kein Schema mehr. Eine read-only vorliegende Datei laesst sich
weiterhin nicht oeffnen, weil der Store `query_log` schreibt und der WAL-Modus
Schreibzugriff auf `-wal`/`-shm` braucht. Das ist eine dokumentierte Grenze, kein Fixziel.

### Bewusste Verhaltensaenderung

Die teure Integritaetspruefung laeuft nicht mehr bei jedem Start, sondern nur, wenn der
Stempel neben der DB nicht passt (Absturz oder Write seit dem letzten sauberen Lauf) oder
die Migration selbst umgebaut hat. Ein von aussen manipulierter Index bei sauberem Lauf
wird dadurch nicht mehr beim Oeffnen erkannt; der taegliche Reindex prueft weiterhin mit
`rank=1` und rebuildet bei Schaeden.
