# Bug-Hunt Runde 23 — fts5-memory

- Datum: 2026-12-10
- Objekt: `/home/jo/dev/plugins/fts5_memory` (Werkstatt), Git `46028c2`, VERSION 0.1.58 — identisch
  mit Live (`~/.hermes/plugins/fts5_memory`, `diff -rq` bis auf `tests/`)
- Hunt-Session: Scout `4ceea6f7-69f`
- Baseline: `pytest tests -q --no-cov` → **rc=0, 769 Tests** (R22 dokumentierte 835 — zu klären)
- Methode: Bestand der 18 offenen R22-Befunde gegen den Code geprüft; Diff-first
  (`b0c58ad..HEAD`); drei parallele Tiefenanalysen in je eigenem Prozess (Scratch-DBs,
  Live-DB nur `mode=ro`, Repo unverändert, `git status` leer); 160 Regressionproben;
  eigene `/proc`-Messung am laufenden Gateway.
- **Keine Fixes ausgeführt** — dieser Report schlägt vor, er ändert nichts.

## Bilanz

| Severity | Anzahl | Kern |
|---|---|---|
| P0 | 0 | — |
| P1 | 0 | — |
| P2 | 2 | **N1** lebende RW-Handles auf die ersetzte DB; **B4** ß/ss-Recallloch |
| P3 | 18 | 14 aus R22 (B3 B6 B7 B8 B9 B10 B11 B12 B13 B14 B15 A9 C2-Test B19) + N2 N3 N4 N5 |
| INFO | 3 | B16, B18, C3 |
| **Summe offen** | **23** | |

Die beiden Fixwellen aus Runde 22 halten: **160 Probeläufe, 0× SIGSEGV, 0 fremd committete
Halbzeilen.** Kein P0/P1 mehr offen — der einzige verbliebene Weg zurück in den Live-Ausfall
ist N1 (Handles auf die alte Inode) und er verschwindet mit einem Gateway-Neustart.

## 1. P2

### N1 — 17 schreibfähige Handles auf eine seit sechs Tagen ersetzte Datenbank

`store.py:1079` (`_reap_dead_threads`), Mechanik aus 0.1.57 (`close()`-Protokoll)

Der Gateway (PID 975477) hält **18 Handles auf `memory.db.alt-20261204-181810`** (17× `O_RDWR`,
1× `O_RDONLY`), während `fts5_memory_doctor` nur **2** registrierte Verbindungen meldet. Dazu
9 Handles auf `memory.db` und 12 auf die WAL. Die Alt-Datei (43 MB) ist damit nicht löschbar;
`~/.hermes/fts5_memory` belegt 374 MB.

Der aktuelle Code leckt nicht — Gegenprobe im Frischprozess (`n1_fdprobe.py`): 60 Suchen aus
eigenen Threads → stabil **6 Handles / 2 Verbindungen**, nach `close()` **0**. Die 26 Handles
sind Altlast aus der Zeit vor dem Close-Protokoll bzw. aus dem Datei-Swap am 04.12:
`_reap_dead_threads()` schließt nur Verbindungen **beendeter** Threads, und Pool-Threads leben.

Dass über diese Inode geschrieben wurde, belegt `alt-…-wal` mtime **08.12. 10:51** — genau der
L1-Vorfall. Seitdem nicht mehr.

**Restrisiko:** `_wal_besitz_pruefen` vergleicht nur den WAL-Inode, nicht ob die eigene
Verbindung noch auf `self.db_path` zeigt. Ein Schreibpfad auf einem Pool-Thread mit alter
Verbindung landet in der Alt-Datei (stiller Verlust, A5/L1-Klasse).
**Abhilfe:** Gateway-Neustart (löst Handles und Datei), danach Alt-Backups aufräumen; zusätzlich
beim `_connect()` `(st_dev, st_ino)` der Datei gegen die der Verbindung prüfen.

### B4 — ß↔ss wird nicht gefaltet (aus R22, jetzt als P2 geführt)

`store.py:580` — `.replace("ss", "s")` läuft in die **falsche Richtung**: „Strasse" erzeugt die
Variante `strase`, die live **0 Zeilen** trifft. Messung auf der Live-DB: `straße` 11 vs
`strasse` 5, `schließen` 61 vs `schliessen` 57, `fuß` 3 vs `fuss` 0; 921 Zeilen enthalten ß.
Für einen deutschsprachigen Korpus ist das ein echter Recall-Verlust (R22 stufte P3, hier P2).

## 2. Neue P3

| Nr | Befund | Datei | Messung |
|---|---|---|---|
| N2 | `_DIRTY_STORES` wird nur in `close()` abgemeldet. Ein Store, der ohne `close()` vom GC fällt, lässt seinen Eintrag für die Prozesslaufzeit stehen — der nächste `close()` setzt dann kein `1`, jeder Start prüft (447,7 ms) | store.py:103/1233/3247 | 20/20 Eintrag überlebt, Marker bleibt `0:<pid>` |
| N3 | Nach `os._exit` bleibt `0:<tote PID>`; `close()` hebt nur die eigene PID auf `1`. Ein danach nur lesender Prozess lässt den Marker dauerhaft stehen — jeder Start zahlt `integrity_check`, ohne dass es je ausheilt | store.py:1269 | 20/20, `reopen_integrity=[1]`, Marker unverändert |
| N4 | `is_available()` sagt `True` für eine **0-Byte-Datei** (legt dabei Schema + 170 KB WAL an) und für eine **0444-DB**, deren `add()` dann je Aufruf scheitert; der Banner meldet nach einer Suche wieder „aktiv" (R6-4 löscht den Init-Alarm) | __init__.py:1038-1050, store.py:3067 | 0 B → 4096 B + `-wal`/`-shm`; `add` → `attempt to write a readonly database` |
| N5 | `.reindex.lock` wird nie gelöscht (0 Byte, ohne PID). Absturz ist harmlos (flock), aber: unwritable Datei → jeder Import dauerhaft rc=1; Lock-Identität ist der Pfad, nicht der Inode (Symlink = zweiter Lock, gleichzeitig haltbar) | importer.py:444, fts5_reindex.py:133 | `lock_nur_lesbar` rc=1, `lock_symlink` beide Locks gleichzeitig |

## 3. Bestand aus Runde 22 (Welle 3, unverändert offen)

**store.py:** B7 (Dedupe nur per `id`, 3 Slots für identischen Text) · B8 (`sha1(content.strip())`
ohne NFC/Collapse; `add()` ignoriert neuen scope, `add_many()` überschreibt) · B15 (Pfadsegment
mit `.` → falsche Skill-Attribution statt leer) · C2 (Code korrekt, **Testlücke**: Mutant
`ORDER BY rank DESC` überlebt alle 769 Tests) · A9 (`integrity_check(rebuild=True)` entwertet
den Marker nicht → kaputter Index mit Marker `1` wird nie geprüft) · C3 (INFO, 3 Zeilen mit
punktierter Sekunde, Ursache `_lauf_stempel` → `created_at`).

**Provider/Werkzeuge:** B3 (`write_config_fields` erreicht den laufenden Provider nicht) ·
B6 (`prefetchTokens` ≤ 22 → `""`, Grenze exakt 23) · B16 (Prompt zählt 29204 statt 27020
suchbare) · B18 (Treffer mitten im Token abgeschnitten) · B12 (readOnly+queryLog still,
`miss_report` nennt falschen Grund) · B9 (cp1252 als latin-1 → 0x80/0x84) · B10 (`--apply` Exit 0
nur im Kettenenden-Fall) · B11 (`gate_messung` Exit 1 + Traceback statt 2) · B13 (`--limit -5`
unbegrenzt, `--days -1` falsch beschriftet) · B14 (`konflikt_inventur` Exit 1 statt 2) ·
B19 (README `minScore` als absoluter bm25-Cutoff).

Details je Befund mit Datei:Zeile und Repro: `~/.hermes/cache/scratch/r23/sA/findings.md`
(zuletzt Teil A und B: `sB/findings.md`).

## 4. Widerlegt / bestätigt

**Bestätigt (Regression):** `p8c_ein_close` 20/20 exit 0 ohne SIGSEGV, Suchthread unversehrt ·
`p4_fremde_tx` 2×20/20 ohne persistierte Halbzeile, Owner-Rollback ok · `prefetch` parallel zu
`close()` 20/20 · `doppel_close` + Weiterbenutzung 20/20 · zwei Stores/Threads: Registry hebt
erst beim letzten Close auf (20/20).

**Widerlegt:** „Der Store leckt Handles pro Turn" — 60 Threads → 6 Handles, `close()` → 0.
**Widerlegt:** „`.reindex.lock` blockiert nach einem Absturz" — flock fällt mit dem Prozess,
die Live-Datei hält niemand.

**Vertragsdetail:** Nach `close()` ist die alte eigene Verbindung tot; ein Owner-`ROLLBACK`
scheitert dann mit `ProgrammingError` (kein Datenverlust). Der Docstring „danach weiter
benutzbar" gilt nur über eine neue Verbindung.

## 5. Fixwellen (Vorschlag, keine Freigabe erteilt)

1. **Welle 1 — Betrieb (kein Code):** Gateway neu starten (löst N1, gibt 43 MB frei), danach
   `~/.hermes/fts5_memory` aufräumen (5 Alt-Backups + verwaiste `-shm`/`-wal`-Reste, ~374 MB).
   Eine Rückholaktion für verwaiste Handles gibt es bewusst nicht.
2. **Welle 2 — P2-Mechanik:** N1-Härtung: beim `_connect()` `(st_dev, st_ino)` der Datei gegen
   die der Verbindung prüfen (nicht nur den WAL-Inode) → eine ersetzte DB wird erkannt, bevor
   geschrieben wird. B4 (ß-Faltung) als eigener Plan mit Migration (R22-Entscheidung bleibt).
3. **Welle 3 — Marker-Randfälle:** N2 (`weakref.finalize` statt nur `close()`), N3 (Marker an
   `pid:startzeit` binden und beim Öffnen aufheben), N4 (0-Byte- und Schreibtest),
   N5 (Lock mit PID-Inhalt, Datei beim Start löschen, Inode statt Pfad).
4. **Welle 4 — Werkzeuge/Doku/Tests:** B10–B14, B19, B3, B6, B12, B16, B18, B7/B8/B15, A9,
   C2-Regressionstest (> `pool_cap` Treffer), C3-Normalisierung.

## 6. Reproduktion

| Was | Ort |
|---|---|
| Bestand (18 R22-Befunde + Status) | `~/.hermes/cache/scratch/r23/offen.md` |
| Regression 0.1.56–0.1.58 | `~/.hermes/cache/scratch/r23/regression.md` |
| Eigene Proben (N1–N5) | `~/.hermes/cache/scratch/r23/proben.md` |
| Analyse A (store.py, 7 Befunde) | `~/.hermes/cache/scratch/r23/sA/findings.md`, `probe.py`, `mutroot/` |
| Analyse B (Provider/Tools, 11 Befunde) | `~/.hermes/cache/scratch/r23/sB/findings.md`, `probe1-3.py` |
| Analyse C (Regression, 4 neue) | `~/.hermes/cache/scratch/r23/sC/proben.md`, `runner.py`, `crashtest.py` |
| fd-Probe | `~/.hermes/cache/scratch/r23/n1_fdprobe.py` |
| Baseline-Log | `~/.hermes/cache/scratch/r23/baseline.log` |

## 7. Umsetzung

### Welle 1 (N1, betrieblich) — erledigt 2026-12-10

- Gateway-Neustart: keine Handles mehr auf `memory.db.alt-20261204-181810` (vorher 18);
  der Prozess hält nur noch die Live-Datei (10× db, 8× wal, 1× shm).
- `~/.hermes/fts5_memory` aufgeräumt: **373 MB → 134 MB**. Entfernt: die ersetzte
  `alt-20261204`, `bak-migr-20261201`, `bak-pre-v9`, `bak-r20-repair`, beide `bak-relink`,
  alle verwaisten `-shm`/`-wal`-Reste und der tote `.reindex.lock`. Geblieben sind die zwei
  neuesten Tagesbackups (Rotation `bak-2*`, keep=2) plus die Migrationssicherung.

### Welle 2 (0.1.59) — erledigt 2026-12-10, Commit `aa02894`, Tag `v0.1.59`

- **N1 gehärtet.** Repro ergab ein anderes Bild als hier vermutet: kein stiller Totalverlust,
  aber die Verbindung sitzt nach einem Datei-Swap nachweislich auf einer `(deleted)`-Inode,
  und weil die `-wal` überlebt, treffen ihre Frames die NEUE Datei — gemessen jeder Treffer
  doppelt (2 statt 1), `quick_check` grün. Neu: `_datei_identitaet()` merkt `(st_dev, st_ino)`
  je Verbindung, `_datei_identitaet_pruefen()` prüft sie in `_connect()` vor dem Schreiben.
  Die WAL-Inode-Prüfung bleibt als erste Linie; sie fängt die Fälle ab, in denen sich auch
  die WAL ändert (v2/v3 der Probe).
- **B4 gelöst.** `entries.fold` als generierte VIRTUAL-Spalte (`replace(content,'ß','ss')`)
  und dritte FTS-Spalte, Query-Faltung ß→ss statt ss→s, `bm25(entries_fts, 1.0, 1.0, 0.0)`
  mit entsprechend gewichteter Sortierung. `content` bleibt originaltreu. Schema 5 mit
  `_migrate_fold` (ALTER, FTS-Neubau, `rebuild`, eine Transaktion); der Tabellen-Rebuild in
  `_migrate_hash_scope` nimmt fold mit.
- **Ranking:** die zusätzliche Spalte wächst in die Dokumentlänge, über die FTS5 bm25
  normiert — Rangfolge unverändert, Scores driften < 10 % (`test_ranking_snapshot_unchanged`
  prüft beides). `ORDER BY rank` musste der gewichteten Sortierung weichen (6,05 statt
  4,51 ms je Query).
- **Live** (Migration in einem Frischprozess, weil der Gateway den alten Modulstand hielt):
  `user_version` 5, 29.327 Einträge, `integrity_check ok`, `strasse` 8 → **17**,
  `fuss` 1 → **4**, `schliessen` 37 → **50**.
- Tests: `test_r24_n1_datei_identitaet.py` (5), `test_r24_b4_scharfes_s.py` (6, inkl.
  Migration einer v4-DB). Suite **780 grün**. Angepasst: zwei R6-Versionstests (binden an
  `SCHEMA_VERSION` statt an die Zahl 4), `test_ranking_snapshot_unchanged`.
- Scout-Session `4ceea6f7-69f`: `8fc13fcf` (N1) und `e9ae1c26` (B4) auf `fixed` gesetzt.

### Welle 3 (0.1.60) — erledigt 2026-12-10, Commit `4adb016`, Tag `v0.1.60`

Alle sechs Befunde vorher gegen 0.1.59 nachgemessen (`scratch/r25/welle3_repro.md`, sechs
`REPRO-`-Abschnitte), dann gefixt:

- **`ed4742d8` + `211954ce`** `is_available()` prüfte nur die Existenz und lief über
  `_store_instance()` (RW): eine 0444-DB galt als verfügbar (danach scheiterte jedes `add()`),
  eine 0-Byte-Datei wuchs beim Prüfen auf 4096 Byte. Jetzt: Schreibrecht vorab (nicht bei
  `readOnly`), für vorhandene Dateien nur eine `mode=ro`-Probe auf `sqlite_master`, fehlende
  `entries`-Tabelle → „DB ohne Schema (N Byte)".
- **`15afe93b`** `_DIRTY_STORES` hielt `id(store)` ohne Weakref; ein ohne `close()`
  gestorbener Store hinterließ eine Id, die CPython wiedervergibt. `weakref.finalize` meldet
  beim GC ab, `close()` detacht den Finalizer.
- **`506b69b2`** `clean_shutdown='0:<tote PID>'` blieb für immer stehen → jeder Start zahlte
  den `integrity_check`. Auf einer Kopie der Live-DB gemessen: **1012 ms / 770 ms** pro Start.
  Der nächste `close()` übernimmt den toten Marker; `0:` einer lebenden fremden PID bleibt
  tabu (R22-A4 gilt weiter).
- **`00848824`** `_lock_pfad` nutzt jetzt `realpath` — ein Import über einen Symlink bekam
  eine eigene Lock-Datei (gemessen: zwei Pfade, `realpath` identisch). Die 0-Byte-Lock-Datei
  bleibt bewusst liegen; sie beim Start zu löschen wäre ein Inode-Race und würde den
  Ausschluss aushebeln.
- **`50ebce8c` (INFO)** `close()` bei fremder Schreibsperre: 302 ms, Deckel
  `CLEAN_FLAG_TIMEOUT_S = 0.3` s. Gewollt (R22-08: vorher 10 s) und per Test festgehalten.
- Tests: `test_r25_is_available.py` (6), `test_r25_marker.py` (5), `test_r25_lock.py` (3),
  `test_r25_close.py` (2). Suite **798 grün**. Live-Anker: `is_available()` True ohne
  Dateiänderung, `user_version` 5.

### Welle 4 (0.1.61) — erledigt 2026-12-10, Commit `c963f1b`, Tag `v0.1.61`

Vorher alle 15 Befunde gegen 0.1.60 nachgemessen (`scratch/r26/welle4_repro.md`). Dabei zwei
Korrekturen am Bild: B6 lag am Fallback (`rest > 60`), nicht an der Grenze 23 — bei freiem
Snippet genügte schon `prefetchTokens=21`; und C2 ließ sich als Mutant sauber belegen
(`ORDER BY bm25(...) DESC` überlebte alle 798 Tests).

- **B7** `search()` dedupliziert zusätzlich über den normalisierten Text (3 Origins → 1 Slot).
- **B8** `add()` zieht scope/skill/source nach wie `add_many()`, ohne die Fassung zu
  reaktivieren. Die Hash-Normalisierung ist **bewusst offen**: sie ändert jeden bestehenden
  Hash und würde ohne Migration den Bestand beim nächsten Import verdoppeln.
- **B15** `skill_from_origin` liest ein Punkt-Segment als Verzeichnis; Backfill-Version 4.
- **A9** `integrity_check(rebuild=True)` markiert dirty (mit Commit) und stempelt den Close
  nicht; `close()` schreibt `1` nur noch bei `_index_geprueft`.
- **C2** Regressionstest mit 60 Treffern — der DESC-Mutant stirbt jetzt.
- **B3/B6/B12/B16/B18** Provider: Config wirkt auf die Instanz, Fallback ab 8 Zeichen,
  Wortgrenze, `valid` statt `entries`, kein stilles queryLog bei readOnly.
- **B9/B10/B11/B14** Werkzeuge: cp1252, Exit 1 bei offenen Kettenenden, Exit 2 bei fehlender
  DB. **B13 gegenstandslos** (`tools/miss_report.py` existiert nicht mehr).
- **B19/C3** README (`minScore` relativ), `created_at` ohne Lauf-Stempel-Suffix.
- Tests: 22 neue; `test_provider`/`test_hunt_r5` an den neuen Text angepasst. Hook grün
  (Coverage-Gate 90 % musste mit den Happy-Path-Tests der Werkzeuge gehalten werden).
- Live: `start+Backfill 1,60 s`, `entries 29.438 / valid 27.076`, `last_error None`,
  Prompt „27076 suchbare Eintraege", `is_available` True.

### Restarbeiten (0.1.62) — erledigt 2026-12-10, Commits `b369825` + `bead0eb`, Tag `v0.1.62`

- **B8 vollständig.** `_norm_hash` normalisiert (Unicode-NFC + Whitespace-Collapse). Die
  Migration `_migrate_hash_norm` (Marker `hash_norm_version`) bringt bestehende Stores auf
  die neue Form und führt echte Dubletten zusammen: pro `(hash, origin)` gewinnt die gültige
  Zeile, die übrigen werden geschlossen und behalten ihren alten Hash; eine Zwischenform
  (`tmp-migr-<id>`) verhindert die UNIQUE-Kollision. Spalten-defensiv (alte Stores ohne
  `valid_until`) und idempotent. Verhaltenswechsel: `forget_content()` ohne `origin` löscht
  jetzt alle Fassungen eines Fakts (vorher verfehlte eine Whitespace-Variante den Hash).
  Live-Migration: **1,72 s**, 28 Dubletten zusammengeführt, 27.080/29.470 gültig,
  `hash_norm_version=1`, keine Zwischenform-Reste, `last_error None`.
- **B17.** Anfragen aus lauter Ein-Zeichen-Termen (`C++`, `C,C`) melden „keine suchbaren
  Begriffe" statt „kein Treffer".
- **C1.** Marker `skill=2 / scope=1` in den Tagesbackups stammt aus den Reparaturtagen
  (Marker zweimal manuell zurückgesetzt), nicht aus einem Release; Live-DB marker-konform.
  Als `false_positive` geschlossen, Messung in `scratch/r27/c1_befund.md`.
- **A10.** `tests/test_r27_abriss.py` prüft den echten Abriss (Subprozess + `os._exit`, kein
  `close`/`atexit`): dirty-Marker bleibt, der nächste Start prüft und heilt ihn; dazu zwei
  echte Prozesse auf derselben DB ohne Verlust.

### Offen

Nichts aus Runde 23. Alle Befunde der Session `f45e70c1-fbb` sind `fixed` oder
`false_positive`.
