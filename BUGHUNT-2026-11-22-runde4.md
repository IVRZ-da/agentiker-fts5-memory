# Bug-Hunt Report: /home/jo/.hermes/plugins/fts5_memory

- **Session:** `dbc62b35-818`
- **Scope:** comprehensive
- **Status:** open
- **Started:** 2026-11-22T13:09:10.556841+00:00
- **Findings:** 8

## Fix-Plan Runde 4

| # | Sev | Fix | Verify |
|---|-----|-----|--------|
| R4-1 | P1 | `_all_conns` von Liste auf `{thread_ident: conn}` umstellen und in `_connect()` die Verbindungen beendeter Threads schliessen (`threading.enumerate()` als Lebendliste). Alternative: fester Pool mit Lock. | 50 Threads × `search()` → `len(_all_conns) <= 3`, FDs flach |
| R4-2 | P2 | `_store_instance()` mit `threading.Lock` und Double-Checked Locking. | 12 Threads an einer `Barrier` → genau 1 Instanz-ID |
| R4-3 | P2 | `last_error` bei erfolgreicher Suche auf `None` zuruecksetzen (store.py) und in `prefetch()`, `system_prompt_block()` und im Tool-Ergebnis als Warnzeile ausgeben. | `entries_fts` droppen → Ausgabe enthaelt "SUCHINDEX"; nach Heilung wieder leer |
| R4-4 | P2 | Ersten Wortrest nur verwerfen, wenn `flat[best]` kein Leerzeichen ist. | Brute-Force limit 12..60 gegen Referenztext → 0 fehlende Woerter |
| R4-5 | P3 | `log_query` im Tool-Pfad nach der Schleife mit `len(results)` und dem besten Score der ausgelieferten Treffer. | `max_chars=420, limit=6` → `query_log.hits == len(results)` |
| R4-6 | P3 | In `_bind_profile()` den alten Store vor `self._store = None` schliessen. | Nach Rebind wirft die alte Connection `ProgrammingError` |
| R4-7 | P3 | `[\w./@-]{6,}` auf `{6,120}` begrenzen (Pfade und URLs sind nie laenger als eine Zeile). | 80.000-Zeichen-URL unter 20 ms statt 9.062 ms |
| R4-8 | INFO | `backup_paths()` nur deklarieren, wenn `dbPath` ausserhalb `HERMES_HOME` liegt (In-Home wird ohnehin mitgesichert), dabei die Profil-Bindung beruecksichtigen. | Test mit `profileIsolation=true` → Profil-DB im Ergebnis |

Reihenfolge: R4-1 → R4-2 (gleiche Stelle, beide Ressourcen) → R4-3 → R4-4 → R4-5..R4-8.
Danach VERSION 0.1.13, CHANGELOG, `pytest` + Ruff-Gate, Commit.

## Fix-Nachtrag (0.1.13, Commit 04c0bd7)

Alle acht Befunde umgesetzt, je ein Regressionstest in `tests/test_hunt_r4.py`.
Suite 249 Tests grün, Coverage 98 %, Ruff sauber, Pre-Commit-Gate bestanden.

| # | Status | Fix | Nachmessung |
|---|--------|-----|-------------|
| R4-1 | gefixt | `_conn_owner` (Thread-Objekt je Verbindung) + `_reap_dead_threads()` beim Anlegen der nächsten Verbindung; `close()` räumt beides | 60 Turns: 61 → 2 Verbindungen, +120 → +3 FDs |
| R4-2 | gefixt | Double-Checked Locking über `_store_lock` | 12 Threads an einer Barrier → genau 1 Instanz |
| R4-3 | gefixt | `last_error = None` bei erfolgreicher Suche; Warnblock in `prefetch()`, `hint`/`warnung` im Tool, GESTOERT-Zeile im System-Prompt | nach `DROP TABLE entries_fts`: alle drei Ausgaben melden SUCHINDEX, nach Heilung schweigen sie |
| R4-4 | gefixt | Kante entscheidet über `flat[best]` **und** `flat[best-1]`, analog rechts über `flat[end]`/`flat[end-1]` | Brute-Force limit 12..60: 0 verlorene Wörter (vorher 6) |
| R4-5 | gefixt | `log_query` nach der Schleife mit `len(results)` und dem besten ausgelieferten Score; Miss-Pfad loggt 0 | `max_chars=420, limit=6`: Log 2, ausgeliefert 2 (vorher Log 6) |
| R4-6 | gefixt | `self._store.close()` vor dem Verwerfen in `_bind_profile()` | alte Connection wirft nach dem Rebind `ProgrammingError` |
| R4-7 | gefixt | `[\w./@-]{6,120}` | 30k-Zeichen-URL: 1.053 ms → ~20 ms |
| R4-8 | INFO→gefixt | `backup_paths()` meldet nur Pfade außerhalb `_hermes_home()` | In-Home-Pfad → `[]`; Pfad außerhalb → gemeldet |

Anmerkungen aus der Umsetzung: `_bind_profile()` greift nur, wenn `dbPath` noch der
Default ist — der Rebind passiert also höchstens einmal pro Provider. Der Leak war
damit seltener als im Befund angenommen (nur wenn der Store schon vor `initialize()`
existierte), aber real. Und: `tmp_path` liegt auf dieser Maschine selbst in
HERMES_HOME, deshalb setzt `test_provider.py` eine künstliche Home-Basis.

## Severity Breakdown

- 🟠 **P1:** 1
- 🟡 **P2:** 3
- 🔵 **P3:** 3
- ⚪ **INFO:** 1

## P1 Findings (1)

### 🟠 `[P1]` Connection-/FD-Leak: eine SQLite-Verbindung pro Prefetch-Thread, Freigabe nur beim Shutdown
- **Fundort:** `store.py:285`
- **Beschreibung:** Store._connect() legt pro Thread eine sqlite3-Verbindung an und haengt sie dauerhaft an self._all_conns. Hermes startet pro Prefetch-Turn einen frischen Thread (memory_manager._prefetch_provider -> spawn_context_thread), also waechst die Liste um 1 Connection pro Turn. Freigegeben wird nur in close() beim Shutdown. Gemessen: 60 simulierte Turns -> 61 Connections, +120 offene FDs (2 pro Connection: db + wal). ulimit -n ist 4096, ein langlebiger Gateway/TUI-Prozess kippt damit nach ca. 2000 Prefetch-Turns in EMFILE; danach schlaegt jede Suche fehl, und wegen R4-3 unsichtbar.
- **Evidenz:** `60 Threads x prefetch() -> len(_all_conns)=61, FDs 7->127. store.py:239 (_all_conns), 284-285 (append, kein pop), 1068-1090 (close = einziger Freigabepfad).`
## P2 Findings (3)

### 🟡 `[P2]` _store_instance() ohne Lock: parallele Threads erzeugen 12 Store-Instanzen samt 12-facher Schema-/Integritaetspruefung
- **Fundort:** `__init__.py:764`
- **Beschreibung:** _store_instance() ist ein ungeschuetzter Lazy-Init: if self._store is None: self._store = Store(...). Bei parallelem Zugriff (prefetch-Thread + Tool-Call + Hook) erzeugen mehrere Threads gleichzeitig eigene Store-Instanzen; die letzte Zuweisung gewinnt, die uebrigen werden verworfen. Gemessen: 12 Threads mit Barrier -> 12 verschiedene Instanz-IDs. Folge: jede Instanz fuehrt _init_schema() aus (executescript, Migration, ggf. integrity_check rank=1 = 203 ms bei 23.923 Zeilen) auf derselben Datei; bei gleichzeitigem _migrate_hash_scope (BEGIN IMMEDIATE) droht "database is locked".
- **Evidenz:** `12 Threads mit threading.Barrier -> set(ids) hat 12 Elemente, 0 Fehler. __init__.py:763-766.`
### 🟡 `[P2]` last_error erreicht den Agenten nie — kaputter Index sieht aus wie "kein Treffer"
- **Fundort:** `__init__.py:670`
- **Beschreibung:** Store.last_error wird bei Infrastrukturfehlern gesetzt (store.py:995 in _run_match, 781 in integrity_check) und in Tests geprueft, aber von keiner Produktionsstelle gelesen: prefetch(), handle_tool_call() und system_prompt_block() greifen nicht darauf zu. Bei kaputtem FTS-Index liefert search() [], prefetch() "" und das Tool {"results": [], "hint": "kein Treffer"} — der Agent haelt den Ausfall fuer "nichts gespeichert" und raet. Genau der Zustand, den der Kommentar bei _QUERY_ERROR_HINTS als verboten bezeichnet.
- **Evidenz:** `entries_fts gedroppt -> last_error="OperationalError: no such table: entries_fts"; prefetch() und handle_tool_call() enthalten keinen Hinweis. grep last_error: nur store.py + tests.`
### 🟡 `[P2]` _snippet verwirft ein komplettes Wort, wenn das Fenster auf einem Leerzeichen beginnt
- **Fundort:** `__init__.py:255`
- **Beschreibung:** _snippet() schneidet ein Fenster um die term-dichteste Stelle und entfernt danach pauschal das erste Wort: piece.split(" ", 1)[-1]. Die Annahme "der Schnitt liegt mitten im Wort" stimmt nicht immer — bei position = p - limit//4 landet der Fensterstart regelmaessig auf einem Leerzeichen. Dann ist das erste Wort vollstaendig und wird trotzdem verworfen. Gemessen mit limit=40: Ausgabe "…eta theta iota kappa lambda mu", "zeta" fehlt, obwohl es komplett im Fenster lag. Betrifft ~1/6 aller Snippets und damit prefetch wie Suchtool.
- **Evidenz:** `Brute-Force ueber limit=12..60: 6 Faelle mit vollstaendigem Wort im Fenster, das in der Ausgabe fehlte (u.a. limit=40, "zeta").`
## P3 Findings (3)

### 🟢 `[P3]` Tool-Pfad loggt Trefferzahl vor der Budget-Kuerzung — Miss-Log verfaelscht das Gold-Set
- **Fundort:** `__init__.py:666`
- **Beschreibung:** Im Tool-Pfad wird log_query(query, len(hits), ...) VOR der Budget-Kuerzung aufgerufen; danach bricht die Schleife bei max_chars ab und kann den ersten Treffer sogar kuerzen. Gemessen: limit=6, max_chars=420 -> 2 Ergebnisse ausgeliefert, 6 geloggt (omitted=4). Der Prefetch-Pfad wurde in 0.1.9 genau dafuer korrigiert ("Miss-Log NACH allen Kuerzungen, gemessen Log 4 / Block 2") — der Tool-Pfad hat denselben Bug behalten. Folge: das Miss-Log, aus dem das Gold-Set waechst, ueberzeichnet die Trefferquote des Suchtools.
- **Evidenz:** `handle_tool_call('fts5_memory_search', max_chars=420, limit=6) -> results=2, query_log.hits=6. Code: __init__.py:664-669 vs. Kuerzung ab 686.`
### 🟢 `[P3]` _bind_profile verwirft den alten Store ohne close() — Verbindung und WAL-Handle lecken beim Profilwechsel
- **Fundort:** `__init__.py:320`
- **Beschreibung:** _bind_profile() bindet den Store an ein Profil und setzt dabei self._store = None, ohne den alten Store zu schliessen. Die Verbindungen des alten Stores bleiben offen (verifiziert: SELECT 1 auf seiner Connection funktioniert nach dem Rebind weiter). Bei profileIsolation: true und mehreren Profilen in einem Prozess (Dashboard/Gateway, das initialize() mehrfach sieht) sammelt sich pro Wechsel ein Store mit offenem WAL-Handle an. Korrekt waere self._store.close() vor dem Verwerfen.
- **Evidenz:** `Test: Store angelegt, _bind_profile(anderes Home) -> alte Connection weiter benutzbar (kein ProgrammingError). Code: __init__.py:318-320.`
### 🟢 `[P3]` _extract_identifiers: quadratische Regex auf langen Zeichen-Laeufen blockiert on_pre_compress
- **Fundort:** `__init__.py:111`
- **Beschreibung:** _IDENTIFIER_PATTERNS[1] ist (?:~|/)[\w./@-]{6,}\.(?:md|py|sh|json|toml|conf|yaml|env|htpasswd). Weil Startzeichen (~ oder /) und Zeichenklasse ueberlappen, probiert der Regex an jedem Slash erneut einen Lauf ueber den gesamten Rest — quadratisch in der Laenge eines zusammenhaengenden Pfad-/URL-Laufs. Gemessen: eine 30k-Zeichen-URL -> 1053 ms, 80k -> 9062 ms, waehrend realistische mehrzeilige Transcripts linear bleiben (508k Zeichen in 4000 Zeilen -> 30 ms). on_pre_compress/on_session_end laufen im Turn-Pfad, ein einzelner langer Tool-Output (Log, URL) blockiert den Turn also sekundenlang. Fix: Lauflaenge begrenzen (z. B. {6,120}) oder das Muster mit \b ankern.
- **Evidenz:** `'https://example.com/'+'a/b'*n: n=2000 (6k Zeichen) 41 ms, n=10000 (30k) 1053 ms, 'a/b'*40000 (80k) 9062 ms. Mehrzeilig: 508k Zeichen -> 29.8 ms.`
## INFO Findings (1)

### ℹ️ `[INFO]` backup_paths ignoriert profileIsolation — sichert bei isolierten Profilen die falsche DB
- **Fundort:** `__init__.py:443`
- **Beschreibung:** backup_paths() liest den Pfad aus self._settings["dbPath"] und ruft bewusst kein initialize() auf. Genau dort — in _bind_profile() — wird bei profileIsolation: true der Pfad auf profiles/<name>/fts5_memory/memory.db umgebogen. Ein hermes backup eines isolierten Profils deklariert daher den gemeinsamen Default-Store statt der Profil-DB (und sichert so die falsche Datei, waehrend die richtige fehlt). Zusaetzlich liegt der Default-Pfad innerhalb HERMES_HOME und wird von backup.py ohnehin als home-relativ erfasst — die Deklaration ist dort nur redundant.
- **Evidenz:** `__init__.py:443-449 (Pfad aus Settings), 309-320 (Rebind nur in initialize). backup.py:581-589 speichert auch In-Home-Pfade relativ.`