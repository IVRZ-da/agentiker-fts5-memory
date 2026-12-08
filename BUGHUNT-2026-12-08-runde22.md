# Bug-Hunt Runde 22 — fts5-memory

- Datum: 2026-12-08
- Objekt: `/home/jo/dev/plugins/fts5_memory` (Werkstatt), Git `b0c58ad`, alle vier Versionsstellen `0.1.56`
- Hunt-Session: `f45e70c1-fbb` (Scout), 533 Findings gesamt, davon 500 Auto-Scan-Artefakte (triagiert) und **33 echte Befunde**
- Baseline: `pytest tests -q --no-cov` → 759 Tests grün (rc=0, 222 s)
- Methode: Diff-first (0.1.54/0.1.55/0.1.56), drei parallele Tiefenanalysen in je eigenem Prozess
  (frische Scratch-DBs, Live-DB nur `mode=ro`, Repo unverändert), Mutationstests auf Repo-Kopien,
  Dateninvarianten auf read-only Backup. A1 und A2 vom Auftraggeber **selbst nachgemessen**,
  B4/B8 stichprobenartig bestätigt.
- **Keine Fixes ausgeführt** — dieser Report schlägt vor, er ändert nichts.

## Bilanz

| Severity | Anzahl | Kurzform |
|---|---|---|
| P0 | 1 | A1 — `close()` killt den Prozess per SIGSEGV |
| P1 | 2 | A2 — `close()` committet/verwirft fremde Transaktionen; L1 — Live-Vorfall WAL-Verlust |
| P2 | 8 | A3 A4 A5 A6, B1 B2 B4 B5 |
| P3 | 18 | A7 A8 A9 A10, B3 B6 B7 B8 B9 B10 B11 B12 B13 B14 B15 B19, C1 C2 |
| INFO | 4 | B16 B17 B18, C3 |
| **Summe** | **33** | |

Mutationstests: **12 von 13 bewertbaren Mutanten getötet = 92,3 %** (14 Mutanten, M07 nachweislich äquivalent).
Die Suite ist gut, aber blind für Nebenläufigkeit, echte Prozessabrisse und Pool-Truncation beim Ranking.

---

## 0. AKUT — L1: Live-Vorfall, Gateway seit 10:54:17 schreibunfähig

**Symptom.** `fts5_memory_stats` → `{"error": "disk I/O error"}`; im System-Prompt stand
„GEDAECHTNIS AUSGEFALLEN: OperationalError: disk I/O error". Jeder `add`/`search`/`stats` im
Gateway scheitert, auch nach „Verbindung verworfen, neuer Versuch" und
„Strukturprüfung nach disk I/O error nicht möglich".

**Befund.** Ein externer Prozess (PID 1409486, `python3`, inzwischen beendet) öffnete die Live-DB,
schrieb 86.552 B in die WAL und schloss sie. Dabei wurde `memory.db-wal` gelöscht, während der
Gateway (PID 975477) 6–10 Handles auf `memory.db` hielt. Journal: `WAL-Inode gewechselt
(25833866 -> None)`. `wal_watch.log`: `DELETE memory.db-wal` um 10:54:48 und 10:55:16, jeweils bei
6 offenen Gateway-Handles.

**Die DB ist gesund.** Frischprozess gegen dieselbe Datei: 28.169 Einträge, `PRAGMA quick_check` = ok.
Kaputt ist nur der Prozess: Die Selbstheilung verwirft die eigene Verbindung, kann aber die
Verbindungen der anderen Threads nicht schließen — und darf es nach A1 auch nicht.

**Einordnung.** Das ist der 0.1.55-Vorfall in neuer Form: Die WAL-Generation ist prozessübergreifend
nicht abgesichert (Laborbeleg A5). Wer den ersten 0.1.56-Open um 10:51:43 ausgelöst hat (Backfill
`skill_backfill_version: 2 -> 3`, 1.471 Unterordner-Skills `-> 0`), ist nicht abschließend belegt;
das Zeitfenster deckt sich mit den Analyse-Kindprozessen.

**Abhilfe.** Nur ein Prozess-Neustart des Gateways räumt die Alt-Handles ab. Vorher Arbeit sichern
(dieser Report ist die Sicherung). Danach ist die Memory sofort wieder schreibfähig — die DB
braucht keine Reparatur.

---

## 1. P0

### A1 — `close()` schließt Fremd-Thread-Verbindungen im Betrieb → SIGSEGV
`store.py:3135-3139` (Crash-Frame 3137), betroffen `store.py:978/1077`

`close()` schließt die Verbindungen **aller** Threads. Läuft in einem dieser Threads gerade
`_conn_usable()`/`execute()` auf derselben Connection, gibt `conn.close()` den sqlite3-Handle unter
dem laufenden Statement frei → **SIGSEGV des ganzen Prozesses**. Der Kommentar in `_connect`
(996-999) behauptet, das Flag erlaube „nur das Schließen, nicht paralleles Arbeiten" —
`_set_clean_flag`/`_conn_usable` tun genau das Gegenteil. `close()` läuft nicht nur beim
Prozessende: `__init__.py:1080` (`_bind_profile`, Profilwechsel) und `__init__.py:1212` (`shutdown`)
treffen laufende Prefetch-/Turn-Threads. Dieselbe Klasse wie der 0.1.26-Vorfall (Kommentar 690-699).

Messung: `p8c_ein_close` (1 Store, 1 Suchthread, 1 `close()`): **1 von 20 Läufen exit 139**
(Speicherzugriffsfehler), vom Auftraggeber unabhängig reproduziert; Subagent maß 3/20, `p8b_crash`
3/3. faulthandler: Thread A `close` → `store.py:3137`, Thread B `search`.

Fix: `close()` darf fremde Verbindungen nur *markieren* (Close-Request pro Verbindung, vom
Besitzer-Thread ausgeführt) oder muss vor dem Schließen ein Statement-Level-Lock je Verbindung
nehmen. Ohne diesen Umbau bleibt jeder Profilwechsel ein Crash-Kandidat.

## 2. P1

### A2 — `_set_clean_flag` committet fremde laufende Transaktionen
`store.py:1181-1183`, aufgerufen aus `close()` 3134

`_set_clean_flag` nimmt `kandidaten[0]` — die **älteste** Connection, häufig die eines anderen
Threads — und führt dort `INSERT OR REPLACE` + `commit()` aus. Ist auf dieser Connection eine fremde
Transaktion offen, **committet `close()` fremde halbfertige Arbeit**; die Transaktionen aller anderen
Connections werden von `conn.close()` still zurückgerollt. Wer gewinnt, entscheidet die
Listenreihenfolge; der Besitzer-Thread erfährt nichts (sein `ROLLBACK` scheitert danach mit
`Cannot operate on a closed database`).

Messung (selbst nachgefahren): `p4_fremde_tx init-im-schreiber` →
`HALBFERTIGE ZEILE persistiert: (1,)`, `clean_shutdown='1'`, Owner-`ROLLBACK` →
`ProgrammingError: Cannot operate on a closed database`. Die zweite Variante
(`init-im-hauptthread`) verwirft dieselbe Zeile spurlos — beide Male `'1'`.

Fix: Flag-Write ausschließlich auf einer **eigenen** Verbindung (nicht aus `_all_conns`), mit
kurzem `busy_timeout`; fremde Transaktionen nie committen, sondern deren Zustand melden.

### L1 — Live-Vorfall (siehe Abschnitt 0)

## 3. P2

### A3 — `_dirty_marked` ist ein Prozess-Latch ohne Reset
`store.py:1156`, 1162-1163

Das Flag wird gesetzt, **bevor** der INSERT versucht wird, und nie zurückgesetzt — weder nach einem
Fehlschlag noch in `close()`. (a) Scheitert der erste Versuch an einer Sperre, entwertet der nächste
erfolgreiche Write den Marker nie. (b) Hat der Prozess vor `close()` geschrieben (Normalfall), steht
das Flag auf True — jeder Write **nach** `close()` (der Store bleibt laut Docstring benutzbar)
schreibt ohne `'0'`. Messung: `p5_latch` → nach Retry `flag='1'`, nächster Store prüft 0×
`integrity_check`; `p15_close_dann_write` ebenso.

Fix: Flag erst nach erfolgreichem Write setzen und in `close()` zurücksetzen; alternativ Marker
direkt in derselben Transaktion wie der Write schreiben (kein Latch).

### A4 — `clean_shutdown` ist global pro DB, `close()` pro Store
`store.py:3132-3134`

Schließt ein Store sauber, während ein zweiter Store im selben Prozess weiter schreibt, steht `'1'`
in der DB, obwohl der Prozess weiterläuft. Messung `p3a_zwei_stores`/`p3b_reopen`: `flag='1'` nach
`os._exit(11)`, Reopen `integrity_aufrufe=0`.

Fix: Marker nur setzen, wenn dieser Store der einzige Schreiber auf dem Pfad ist (Registry wie
`_ANKER`), sonst `'0'` lassen.

### A5 — Sauberer `close()` überschreibt das `'0'` eines abgestürzten Schreibers
`store.py:3132`

Dasselbe Problem zwischen Prozessen: Prozess P schließt sauber und überschreibt das `'0'` von Q, das
nach P's letztem Write gestorben ist. Realistisch, weil der Cron-`importer.py` als eigener Prozess
schreibt. Messung `p7_treiber`: R prüft nicht, sieht Q's Write trotzdem (kein Datenverlust, aber
fehlende Prüfung). **Genau dieser Mechanismus hat den Live-Vorfall L1 ermöglicht.**

Fix: Marker an eine Writer-Identität binden (`pid:startzeit`, beim Öffnen auf `'0'` setzen, nur der
letzte Schließer hebt ihn) oder WAL-Frames mitprüfen.

### A6 — `close()` hinterlässt eine lebende Verbindung, wenn der Flag-Write scheitert
`store.py:3153 → _write_stamp 1194 → _stamp_token 1111-1113`

Scheitert der Flag-Write, ist `_stamp_schema=None`; `_write_stamp()` öffnet über
`_stamp_token(None)` eine **neue** Connection im Thread-Local. `close()` hinterlässt damit eine
lebende Connection samt WAL-Handle. Messung `p6_close_leck`: `all_conns=1`, Stempeldatei geschrieben,
`SELECT COUNT(*)` auf der „geschlossenen" Verbindung = 1.

### B1 — Fehlende/vertippte DB gilt im RW-Modus als verfügbar
`__init__.py:1014-1033`, `store.py:834-843`, `__init__.py:1260`

`is_available()` prüft nur im readOnly-Zweig; RW legt Datei samt Schema an. `db_neu_angelegt` wird
gesetzt, aber nur in `stats()` exponiert. Der Agent sieht „nichts gespeichert" statt „falscher Pfad".
Messung: `dbPath=.../missing.db` → `is_available()=True`, Prompt leer, `prefetch` leer, `search`
„kein Treffer", Datei 4096 B.

### B2 — Config-Lesefehler fällt still auf DEFAULTS zurück (readOnly fail-open)
`__init__.py:435`

Kein `logger.warning`; ein konfiguriertes `readOnly: true` wird zu `False` — der Provider schreibt
in eine DB, die der Betreiber schreibgeschützt haben wollte. Im Hermes-venv real reproduzierbar
(`import hermes_cli.config` scheitert an `hermes_yaml`).

### B4 — ß↔ss wird nicht gefaltet
`store.py:541-550`, 523-538

`_umlaut_variant` kennt ae/oe/ue/ss→s, aber nicht ß→ss; `remove_diacritics=2` faltet ß ebenfalls
nicht. Selbst gemessen: `search("strasse")` findet „Die Straße ist lang" **nicht**,
`search("Straße")` findet „Hauptstrasse" nicht. Für einen deutschen Korpus ein Recall-Loch.

### B5 — `importer.py` ignoriert `FTS5_MEMORY_DB`
`importer.py:411`, 29

Provider, `miss_report`, `v11_diagnose`, `bench` lesen die Env-Variable; der Importer nutzt
`store.DEFAULT_DB`. Wer per Env auf eine andere DB zeigt, importiert in die falsche Datei.
`gate_messung.py`, `konflikt_inventur.py`, `relink_superseded.py` haben dasselbe Loch.

## 4. P3 (Kurzform)

| Nr | Datei:Zeile | Befund | Fix |
|---|---|---|---|
| A7 | store.py:3153, 1015-1017 | Stempelpfad legt nach weggeschobener DB eine leere **Phantom-DB** an (`db_neu_angelegt=False`, 0 Tabellen) | `_write_stamp` ohne DB-Zugriff; Open nur auf existierende Datei |
| A8 | store.py:1181 | Flag-Write blockiert `close()` bis zu **10 s** (voller busy_timeout), gemessen 10,07 s | eigenes 200–500 ms-Timeout für den Shutdown-Write |
| A9 | store.py:2413 | `integrity_check(rebuild)` entwertet den Marker nicht; Abbruch während Rebuild bleibt ungeprüft | `_mark_dirty` im Rebuild-Zweig |
| A10 | tests/test_r22_cleanflag.py:42-57 | Tests simulieren den Abriss mit `close(write_stamp=False)` — kein Prozessabriss, keine zwei Stores, kein laufender Thread. Deshalb sind A1–A5 offen | `os._exit` im Subprozess, zweiter Store, Subprozess-Schreiber, `close()` bei aktivem Suchthread |
| B3 | __init__.py:927-990 | `write_config_fields` aktualisiert den laufenden Provider nicht; `dbPath`-Wechsel wirkungslos bis Neustart, ohne Hinweis | Settings neu laden; bei `dbPath`/`readOnly` Store schließen |
| B6 | __init__.py:1419 | `prefetchTokens` 1–22 liefert trotz Treffern `""` (Guard `rest > 60`; T=23 → 91 Zeichen) | Untergrenze ~20 oder mindestens gekürzten Treffer zeigen |
| B7 | store.py:2898-2906, __init__.py:1408-1426 | Gleicher Inhalt unter mehreren Origins belegt mehrere Treffer-Slots (Dedupe nur per `id`) | zusätzlich per `hash` deduplizieren |
| B8 | store.py:365-370, 1813-1836 | Hash nur `sha1(content.strip())`: doppelte Leerzeichen/NFC-NFD erzeugen Dubletten; Re-Add mit anderem `scope` ändert nichts. **Selbst gemessen**: `"Dedupe-Probe Straße 42"` → id 3, mit zwei Leerzeichen → id 4 | NFC + Whitespace normalisieren; `DO UPDATE SET scope/skill` |
| B9 | importer.py:213 | cp1252 wird als latin-1 gelesen → `€`=U+0080, `„`=U+0084; nur stderr-Warnung (im Cron unsichtbar) | erst `cp1252`, dann `latin-1`, mit Trefferzähler |
| B10 | tools/relink_superseded.py:96-108 | `--apply` meldet Exit 0 „nichts zu tun" bei 98 offenen Kandidaten | Early-Return auf `geprüft + nicht_angefasst == 0` |
| B11 | tools/gate_messung.py:133 | Fehlende DB → Traceback statt Exit 2 (v11_diagnose macht es richtig) | Existenzprüfung übernehmen |
| B12 | __init__.py:1430-1439, store.py:2518-2520 | `readOnly + queryLog` protokolliert still nichts; `miss_report` erklärt das leere Log falsch | einmalig warnen / `query_log_active=false` melden |
| B13 | miss_report.py:91-92 | `--limit -5` = unbegrenzt (358 Gruppen), `--days -1` nur falsch beschriftet | `nonneg_int` + effektiven Wert im Header |
| B14 | tools/konflikt_inventur.py:62-63 | Exit 1 bei fehlender DB, Nachbartools liefern 2 | `return 2` |
| B15 | store.py:513 | Jedes Pfadsegment mit „." beendet die Skill-Erkennung (`skills/beta.dotted/` → `skill=""`) | nur Dateinamen ausschließen |
| B19 | README.md:56 | README beschreibt `minScore` als absoluten bm25-Cutoff, Code nutzt relative 0..1 | README korrigieren |
| C1 | store.py:1510 | Backups tragen `scope_backfill_version=1` + `skill_backfill_version=2` — Kombination stammt aus keinem Release; Marker wurde out-of-band gesetzt | Marker nicht blind vertrauen (`force`-Vergleich wie `_backfill_skill`) |
| C2 | store.py:2927 | Mutant `ORDER BY rank DESC` überlebt die Gesamtsuite; Reihenfolge wird erst bei Pool-Truncation sichtbar (40 Dokumente: BASE [40,39,38] vs. Mutant [24,23,22]) | Test mit > `pool_cap` Treffern |
| C3 | store.py:1792 | 2 Zeilen mit Dezimal-Sekunde (`2026-12-04T20:02:56.2`) verletzen das ISO-Format | Format beim Schreiben prüfen, Zeilen normalisieren |

## 5. INFO

- **B16** `__init__.py:1260` — Prompt zählt geschlossene Fassungen mit: 28.069 statt 26.502 suchbar (−5,6 %).
- **B17** `store.py:533` — Queries aus 1-Zeichen-/Symbol-Termen (`C++`, `a-b`) werden still zu „kein Treffer".
- **B18** `__init__.py:1419-1420` — erster Prefetch-Treffer wird mitten im Wort abgeschnitten (`… vermeiden Auf dem D…`).
- **C3** siehe P3-Tabelle.

## 6. Widerlegt (geprüft und verworfen)

**A (Clean-Flag-Mechanik).** `'0'` überlebt einen echten `os._exit` (p2a/p2b); der Marker wird
atomar mit dem Write geschrieben (`_mark_dirty` nach `_betrete_schreib_tx`, kein Fenster innerhalb
einer Transaktion); ein Rollback des Aufrufers rollt den Marker mit zurück; readOnly-Store schreibt
ihn nicht kaputt; Doppel-`close()` legt keine neue WAL an; `set_meta`/`log_query`/`optimize` müssen
ihn nicht entwerten; die Stempeldatei allein täuscht nichts vor (`_stamp_matches` verlangt Token
**und** `'1'`); ein `schema_version`-Wechsel von außen macht den Stempel ungültig.

**B (Provider/Suche).** FTS5-Injection und Sanitizing: alle Terme werden auf `isalnum` gefiltert und
als `"term"*` gequotet — keine Syntaxfehler. Leere/Stopwort-Queries sauber abgefangen. Budget-Deckel
für Prefetch und Tools exakt eingehalten (`len(block) <= 4·T`; `entries+omitted == limit`).
`snippet`-Länge, `limit`-Caps, `minScore`-Semantik, Ranking/BM25/AND-vor-OR, Queries bis 2000 Terme
(28.886-Zeichen-MATCH ohne Fehler), DB fehlt im readOnly-Modus, Schema fehlt, Tool-Fehlerpfade,
`_int_arg`-Randfälle, Importer-Idempotenz, Chunking (≤797 Zeichen), Path-Normalisierung
(`~`, `#`, Symlinks), SQL-Interpolation (nur `PRAGMA`/`SAVEPOINT` mit festen Namen): kein Befund.

**C (Daten, 28.079 Zeilen).** Keine toten `superseded_by`-Verweise, keine Zyklen, keine
Selbst-/Fremd-Origin-Zeiger, keine exakten Dubletten in derselben Origin, keine NULL/Whitespace-Scopes,
keine Unterordner-Scopes nach dem Backfill, FTS-Index deckungsgleich mit der Tabelle
(`integrity-check rank=1` ok). Doppelte `(origin, position)` gibt es nur in Sammeltöpfen (Design),
Positionslücken sind `prune`-bedingt und für `neighbors()` tolerant.

## 7. Fix-Wellen (Vorschlag, keine Freigabe erteilt)

**Welle 1 — umgesetzt in 0.1.57 (Commit `b6af242`, deployt):** A1 (Close-Protokoll), A2 (eigene
Verbindung für den Flag-Write), dazu A6/A7 (kein Nebenwirkungs-Open im Stempelpfad) und A8
(300 ms statt 10 s). Regressionstests: `tests/test_r22_close_protocol.py` (4). Gegenprobe alter
Repros: `p8c_ein_close` 20 Läufe **0 SIGSEGV** (vorher 1–3), `p4_fremde_tx` ohne persistierte
halbfertige Zeile, Rollback des Besitzers ok. Suite grün (835 Tests, Coverage 94 %).
**Noch offen:** L1 braucht einen Gateway-Neustart — der Plugin-Reload ersetzt die laufenden
Store-Verbindungen nicht.

2. **Welle 2 — umgesetzt in 0.1.58:** A3 (Latch entfernt, Marker in der Nutz-Transaktion),
   A4/A5 (`0:<pid>` + `_DIRTY_STORES`, fremdes `0` bleibt stehen), B1 (fehlender expliziter
   dbPath ist nicht verfügbar), B2 (Config-Fehler laut + `config_error` in stats), B5
   (importer/relink/konflikt_inventur/gate_messung lesen `FTS5_MEMORY_DB`).
   Tests: `tests/test_r22_writer_marker.py` (6). **B4 (ß/ss) bleibt offen:** die Faltung
   muss in den FTS-Index, ändert die Snippets und braucht eine Migration — eigener Plan.
3. **Welle 3 — P3/INFO:** Tool-Exitcodes (B10/B11/B13/B14), README (B19), Dedupe (B7/B8),
   Prefetch-Kanten (B6/B16/B18), C2-Test, C3-Normalisierung.

## 8. Deployment-Hinweis (kein Code-Fix nötig)

Schon belegt: Ein Prozess, der seit dem Update noch mit dem alten Modul läuft, führt den Backfill erst
beim ersten Open mit 0.1.56 aus (10:51:43: `skill_backfill_version 2 -> 3`, 1.471 Unterordner-Skills
`-> 0`, `.fts-check v2:352`). Nach jedem Plugin-Update **Prozess neu starten** — sonst arbeiten Alt-
und Neu-Modul parallel auf derselben DB. Genau daraus entstand L1.

## 9. Reproduktion

| Was | Ort |
|---|---|
| Analyse A (10 Befunde + 11 Widerlegt) | `~/.hermes/cache/scratch/r22/sA/findings.md`, Proben `p1a`…`p15b` |
| Analyse B (19 Befunde + 26 Widerlegt) | `~/.hermes/cache/scratch/r22/sB/findings.md` |
| Analyse C (3 Befunde, 14 Mutanten) | `~/.hermes/cache/scratch/r22/sC/findings.md`, `mutation_results.json` |
| Eigene Stichproben | `~/.hermes/cache/scratch/probe_b4b8/`, `r22/sA/p8c_ein_close`, `r22/sA/p4_fremde_tx` |
| Session | Scout `f45e70c1-fbb` (33 offen, 500 false_positive) |
