# Changelog

## [0.1.71] — 2026-12-30

**Plugin-Ökonomie — `prefetchExcludeOrigins`: Log-Origins fliegen aus dem Prefetch.**

- Befund (Replay 40 echter Prefetch-Queries, DB-Kopie): 53/198 Treffer (27 %) kamen aus
  `session:` (33), `delegation:*`/`plan_follow/*` (20) — Session-Bezeichner-Listen,
  Delegations-Prompts, Plan-States; nie eine Faktenantwort, aber 5 Slots im 350-Token-Budget.
  Eine Pfad-Query lieferte 5/5 session-Treffer.
- Neuer Schalter `prefetchExcludeOrigins` (Default `session:,delegation:,plan_follow/`,
  Komma-Liste oder YAML-Liste, `origin.startswith` case-insensitiv, leer = aus). Filter wirkt
  NACH `includeSources`, VOR `minScore`; Pool waechst wie bei `includeSources` auf
  `max(limit*8)` (sonst waere der Block bei Noise an der Spitze leer). Die Tool-Suche
  (`fts5_memory_search`) filtert bewusst NICHT.
- Messung A/B (`tests/bench.py`-Suite, DB-Kopie 34.964 Eintraege): 45er 97,8 % → 97,8 %
  (Miss K07), 88er 92,0 % → 92,0 % (Misses K07 U12 F17 F18 F21 F22 F27) — kein Verlust.
  Replay 40 echte Queries: 20/40 Bloecke aendern sich, Blockgroesse 1.125 → 1.142 chars avg
  (Slots mit echten Treffern neu gefuellt), Log-Origin-Anteil in Top-5 53/200 → 0.
- Config-Schema (`config_schema.py` / `CONFIG_FELDER` / `DEFAULTS`) + Setup-UI-Feld;
  Tests in `tests/test_prefetch_exclude_origins.py` (Normalisierung, Default/leer/YAML-Liste,
  Pool-Bump, Tool bleibt ungefiltert, leerer Block bei nur gefilterten Treffern).

## [0.1.70] — 2026-12-30

**Plugin-Ökonomie — `fts5_memory_pending` nur bei aktivem `memory.write_approval`.**

- Hermes injiziert Memory-Provider-Tools immer eager (`inject_memory_provider_tools`,
  kein Deferral-Seam): 8 Schemas = 3.612 Zeichen ≈ 903 Tok/Turn = 4,7 % des Tool-Prompts
  (40 Tools, 19.281 Tok, 2026-12-30). `fts5_memory_pending` allein kostet 106,8 Tok/Turn
  bei 0 Calls in 30 Tagen (auch all-time 0) — `memory.write_approval` ist false.
- `get_tool_schemas()` haengt das Pending-Schema an `_write_approval_aktiv()`
  (`tools.write_approval.write_approval_enabled("memory")`). Ohne Gate 7 Tools, mit Gate 8;
  fehlendes Host-Modul = Gate aus (gleiche Richtung wie `_hook_gate` — direkt schreiben).
  `handle_tool_call` unveraendert, das Werkzeug bleibt bei aktivem Gate klickbar.
- Tests: `test_provider::test_tool_schemas` deterministisch per monkeypatch (7 ↔ 8),
  `test_write_approval::test_pending_tool_im_schema` positiv + negativ, Fallback-Test ohne
  Hostmodul.

## [0.1.69] — 2026-12-28

**Welle B/T3 — Such-Dedupe: Befund + Regressionstests (kein Verhaltens-Diff).**

- Befund: `search()` dedupliziert textidentische Treffer bereits seit R26-B7
  (`gesehen_text`, store.py:3346-3368); Messung 88er-Bench: alle 88 Queries liefern 5
  Treffer, 0 Duplikatzeilen im Pool. Bestand: 44 Gruppen / 134 extra Zeilen / 19.203
  Bytes von 15,7 MB content (0,12 %) — kein Index-Eingriff (Skill-Filter-Recall).
- Regressionstests in `tests/test_store.py`: Identischer Text aus zwei Origins → ein
  Treffer; limit wird trotz Duplikaten aufgefuellt; kein `_prio` in der Rueckgabe.
- **Welle B/T4 — Memory-Spiegel**: Datei-Origin (memories/MEMORY.md|USER.md) ist Master.
  `Store.has_file_twin()` + `drop_tool_duplicates()`; `on_memory_write` spiegelt
  identische Datei-Fakten nicht mehr, `import_all` raeumt bestehende memory-tool-Dubletten
  auf (`tool_dupes_removed`). Live 5 memory-tool-Dubletten entfernt (Backup
  memory.db.bak-dedupe-20261228-184256, Trockenlauf 5 -> danach 0).
- Testhygiene: Stores in `test_runde16.py`, `test_runde17.py`, `test_supersession.py`
  werden geschlossen (GC-ResourceWarning `unclosed database` brach den Pre-Commit-Pytest
  unter Coverage sporadisch ab).

## [0.1.68] — 2026-12-26

**Welle B/T1 — Follow-up-Whitelist erweitert (Bestaetigungs-/Kommandowoerter).**

- Replay ueber 1177 Prefetch-Zeilen des 30-Tage-`query_log` (Read-only-Kopie):
  Follow-up-Gate greift +28 Zeilen (26 distinct, 21,9 % -> 24,3 %), alle mit negativem
  `best_score` (-5,9 bis -12,9). Referenzfaelle 2026-12-26: „hab ich gemacht“,
  „ja mach den plan“.
- `FOLLOWUP_WORDS` um gemessene Woerter erweitert (`__init__.py`); „wie“ bleibt absichtlich
  aussen, „wie gehts weiter?“ bleibt Inhaltsfrage (Negativ-Test).
- Tests in `tests/test_query_norm.py` um 13 Positiv- und 3 Negativfaelle erweitert.

## [0.1.67] — 2026-12-24

**Welle A/T3 — `maxHits` 4 → 5 bei `snippetChars` 250 (gleiches 350-Token-Budget).**

- **Messung** (DB-Kopie, 34.311 Eintraege, Schema v7, paariger Bootstrap 4000):
  88er-Set 89,8 % → 92,0 % (+2: C01, F16; CI95 [+0, +5]); 45er-Set 95,6 % → 97,8 %
  (+1: C01); keine Verluste. 6×250 identisch in der Quote, aber mehr Zeichen
  (1.260 vs 1.208 avg) → verworfen. Block bleibt unter dem 1.400-Zeichen-Cap
  (5×250 max 1.380). CI schliesst 0 ein → befuerwortet, nicht bewiesen; beide Suiten
  zeigen denselben Gewinn.
- `DEFAULTS["maxHits"]` 4 → 5 (`__init__.py`), README-Defaults-Block, neuer Abschnitt
  in `MEASUREMENT.md`, Test `test_default_maxHits_ist_fuenf_seit_01167` in
  `tests/test_config_schema.py`.
- 0.1.66 (query_log `chars_in`/`skip_reason` + Skip-Zeilen) aendert am Ranking nichts.

## [0.1.66] — 2026-12-24

**Welle A/T1 — query_log-Messlücke: `chars_in` + `skip_reason` + Skip-Zeilen. Der Effekt
der 0.1.64/0.1.65-Gates (Normalizer, Follow-up) war aus dem Log nicht messbar: Skips
schrieben keine Zeile, und der Input vor der Bereinigung fehlte.**

- **Schema v7** (`store.py`): `query_log.chars_in INTEGER NOT NULL DEFAULT 0` (Zeichen der
  Rohanfrage VOR `normalize_query`) und `skip_reason TEXT NOT NULL DEFAULT ''`
  (`''` | `norm_empty` | `followup` | `no_terms`). Migration per ALTER TABLE wie in
  0.1.65 (`ms`/`chars_out`/`tokens_out`), SCHEMA_VERSION 7.
- **log_query**: neue Keyword-Parameter `chars_in`, `skip_reason` (INSERT 11 Spalten).
- **prefetch**: `roh` vor der Bereinigung; die drei bislang stummen Ausstiege schreiben
  jetzt eine Zeile mit hits=0, ms und chars_in — `prefetch+skip:norm` (`norm_empty`),
  `prefetch+skip:followup` (`followup`) und neu `prefetch+skip:no_terms`, wenn
  `build_match_query` leer bleibt (z. B. "C++"). Regulaerer Log-Aufruf traegt `chars_in`.
- **tool**: `_log` um `chars_in` + `channel`/`skip_reason` erweitert (Definition vor die
  Normalisierung gezogen); leerer MATCH-Ausdruck → `tool+skip:empty`/`no_terms`;
  leerer Bereinigungs-Rest → `tool+skip:norm`/`norm_empty`.
- **Miss-Report bleibt sauber**: `query_log()` und `query_log_stats()` filtern
  `channel NOT LIKE '%+skip:%'` — Skip-Zeilen sind Gate-Telemetrie, keine unbeantworteten
  Fragen.
- Tests: `tests/test_query_log_fields.py` um Migration, alle Skip-Kanaele, `chars_in` im
  Normalpfad und den Filter in `query_log()`/`query_log_stats()` erweitert.

## [0.1.65] — 2026-12-24

**Runde 29 — Audit-Nachzug (23.12.): Bench-Report, Normalizer-Reste, query_log-Messfelder,
3 Bench-Misses. Der 0.1.64-Fix (Follow-up-Gate, FOLD-/Notification-Normalizer) aktiviert
sich erst mit dem Gateway-Neustart (Prozess lief seit 21.12. 09:30).**

- **bench.py Report-Labels** (`tests/bench.py`): "nur always-on findet" und "nur fts5 findet"
  waren vertauscht (die List-Comprehensions nahmen die jeweils falsche Miss-Liste). Jetzt
  `nur_miss_gruppen()`/`nur_miss_zeilen()`; Docstring 3.021 Tok/Turn (12.084 Zeichen) statt
  2.100. Quoten selbst unveraendert.
- **Normalizer-Katalog** (`__init__.py`): `SYSTEM_HEAD_HINTS` um die nach 0.1.64 uebrigen
  Koepfe ergaenzt ("blocking checks", "files skipped due to complete coverage", "testsuiten
  erfolgreich") + `_OK_SUMMARY_RE` fuer die "N ok"-Zeile; `FOLLOWUP_WORDS` um "go"/"welle"
  ("go welle 2", "mach welle 3"). 14-d-Simulation: 252 -> 220 uebrige Prefetch-Queries.
- **query_log-Messfelder** (`store.py`, `__init__.py`): `ms`, `chars_out`, `tokens_out`
  (chars//4) je Suche — SCHEMA_VERSION 6, Migration per ALTER (Bestand 0). prefetch: t0 bis
  Blockende; Tool: t_start im fts5_memory_search-Zweig + `_log(..., ausgabe)`.
- **3 Bench-Misses → 43/45 (95,6 %)** (`__init__.py`): U08 ("systemd-Unit Dovecot/IMAP")
  traf dovecot.service nicht. Zwei Ursachen: pool war bei kind limit*3 (=12), die Treffer
  stehen auf Rang 30/37 → jetzt limit*10; in der unit-passt-Gruppe zuerst Treffer, deren
  Unit-Name einen Query-Term (>=4 Zeichen) traegt. K07/C01 bleiben (Antwort nur in
  MEMORY.md/USER.md, always-on) — both 100 %.
- Tests: `tests/test_bench_report_labels.py` (4), `tests/test_query_norm.py` (+7),
  `tests/test_query_log_fields.py` (4), `tests/test_bench_misses.py` (4).

## [0.1.64] — 2026-12-22

**Runde 28 — Query-Normalisierung gegen die heutigen Core-Systemblöcke, Follow-up-Gate.**

- **Befund (14-Tage-query_log, 22.12.):** 196 Prefetch-Queries mit >= 290 Zeichen, davon
  **0** mit einem bekannten Katalog-Präfix. Die heutigen System-Turns heißen anders:
  `[IMPORTANT: N background process results arrived while this session was busy. …]`
  (FOLD-Header, `gateway/session_automation.py:150`), Delegations-Report `Dispatched: <ts> (… ago)`
  (`tools/process_registry_notifications.py:165`), `[INTERNAL NOTIFICATION — generated by the
  Hermes gateway…` (`gateway/run_notifications.py:91`), `[CURRENT RUN TIME: …]` + `## Script
  Output` (pre-run script), Pre-Commit-Report-Boxen. Median best_score dieser Klasse −66,9 vs.
  −17,1 bei sauberen Fragen.
- **Normalizer**: `TURN_BATCH_START_RE` erkennt FOLD-Header und Delegations-Report als Batch-Turns
  (Rest des Textes gehört zum selben synthetischen Notification-Turn → weg). Präfixe
  `[INTERNAL NOTIFICATION — generated…`, `[CURRENT RUN TIME:` ergänzt; Kopf-Hints
  `collected by a pre-run script`, `warnings (non-blocking)`, `-- docs: https://docs.pytest.org`;
  ein dem Systemblock direkt folgender Code-Fence wird mitverworfen.
- **Follow-up-Gate**: `is_followup_only()` (≤ 4 Wörter, geschlossene Floskel-Liste) gatet
  `prefetch()`. 131 von 610 Prefetch-Queries in 14 Tagen waren reine Fortsetzungssignale
  ("leg los" 55, "weiter" 42, …) und injizierten 4 fachfremde Snippets (Probe: best_score −10,5).
  Der Tool-Pfad bleibt ungegated.
- **Replay der 661 Log-Zeilen**: prefetch 611 → 242 mit Suche, 223 leer nach Normalisierung,
  146 Follow-up-Gate; 162 der 196 langen Queries jetzt leer. Tool-Queries unverändert (50).
- **Tests**: `test_query_norm.py` um die Core-Beispiele, Batch-Turns, Fences und das Gate
  erweitert; `bench.py --k 4` 93,3 % (Gate 86 %), Rauschmodus ok.

## [0.1.63] — 2026-12-22

**Hermes-Memory-Konfigurationslücken (Runde 24): Dashboard-Schema, Status, write_approval, Checkpoint v2, Profil-Isolation.**

- **Dashboard/Status**: `config_schema.py` (CONFIG_SCHEMA, storage=STORAGE_PROVIDER, alle 15 Felder)
  fuer das deklarative Hermes-Dashboard-Panel (`surface=declared`); `get_status_config()` fuer
  `hermes memory status` (effektive Werte, ausConfig-Liste, configFehler). Parity-Test zu
  DEFAULTS/CONFIG_FELDER.
- **write_approval**: `memory.write_approval` gilt jetzt auch fuer `fts5_memory_add`/`fts5_memory_forget`
  und die Auto-Writes (`on_pre_compress`, `on_session_end`, `on_delegation`). Staging im eigenen
  `<HERMES_HOME>/pending/fts5_memory/` plus neues Tool `fts5_memory_pending` (list|approve|reject);
  der Host-`/memory approve` kennt nur MEMORY.md/USER.md-Aktionen. Fail-closed bei Staging-Fehlern,
  Gate-Fehler wie im Host fail-open.
- **Checkpoint API v2**: `pre_compress_checkpoint_api_version = 2`; `on_pre_compress` nimmt
  `require_checkpoint` entgegen, schreibt synchron und wirft bei Fehlern —
  `compression.checkpoint_required` bricht die Kompression dann ab. Verhaltenswechsel: Fehler in
  `on_pre_compress` werden nicht mehr still verschluckt.
- **Profile**: Warnung (einmal pro Profil-Home), wenn ein Nicht-Default-Profil ohne
  `profileIsolation` auf der gemeinsamen Store-Datei arbeitet; README-Abschnitt
  "Profiles and profile isolation".
- **Tests**: neu `test_config_schema.py`, `test_write_approval.py`, `test_checkpoint_v2.py`,
  `test_profile_isolation.py`; Tool-Namensliste in `test_provider.py` um `fts5_memory_pending`
  erweitert. Volle Suite gruen (Coverage 93 %).

## [0.1.62] — 2026-12-10

**Runde 23, Restarbeiten: B8 zu Ende (Hash-Normalisierung mit Migration), B17, C1.**

- **R27-B8 (P3, jetzt vollständig)** `_norm_hash` normalisiert den Inhalt (Unicode-NFC +
  jede Whitespace-Folge auf ein Leerzeichen). Damit findet `add()` denselben Fakt auch bei
  doppelten Leerzeichen oder NFD-Form wieder — vorher entstand ein zweiter Eintrag
  (gemessen: 3 Varianten → 3 ids, 3 Slots).
  Die Migration `_migrate_hash_norm` (Marker `hash_norm_version`) bringt bestehende Stores
  auf die neue Form und **führt echte Dubletten zusammen**: pro `(hash, origin)` gewinnt die
  gültige Zeile (sonst die kleinste id), die übrigen werden geschlossen und behalten ihren
  alten Hash. Über eine Zwischenform (`tmp-migr-<id>`) kann der Rehash nicht an
  `UNIQUE(hash, origin)` scheitern. Die Migration ist spalten-defensiv (sehr alte Stores
  ohne `valid_until`) und idempotent.
  Verhaltenswechsel, der dazugehört: `forget_content()` ohne `origin` löscht jetzt **alle**
  Fassungen eines Fakts (vorher verfehlte eine Whitespace-Variante den Hash und der alte
  Eintrag blieb stehen). `on_memory_write` übergibt seinen Origin und bleibt geschützt.
- **R27-B17 (INFO, gelöst)** Eine Anfrage aus lauter Ein-Zeichen-Termen (`C++`, `C,C`) ergab
  einen leeren MATCH-Ausdruck und die Antwort „kein Treffer", obwohl nie gesucht wurde.
  Jetzt: `"hint": "keine suchbaren Begriffe — Terme brauchen mindestens 2 Zeichen"`.
- **R27-C1 (kein Bug)** Die Marker-Kombination `skill=2 / scope=1` in den Tagesbackups vom
  09./10.12. stammt aus den Reparaturtagen (Marker zweimal manuell zurückgesetzt), nicht aus
  einem Release. Live ist marker-konform (`skill=4, scope=1, hash_norm=1`). Befund als
  `false_positive` geschlossen; Messung in `scratch/r27/c1_befund.md`.
- Tests: `test_r27_hash_migration.py` (4), `test_r27_tool_hints.py` (4); `test_store`
  (`forget_content`, Whitespace-Fakt) an das neue Verhalten angepasst. Volle Suite grün.

## [0.1.61] — 2026-12-10

**Runde 23, Welle 4: was der Speicher sucht, zaehlt und ausgibt.**

- **R26-B7 (P3, gelöst)** `search()` deduplizierte nur über `id`. Derselbe Absatz in
  MEMORY.md, einer SKILL.md und references/ belegte drei von vier Kontext-Slots (gemessen:
  3 Origins → 3 Slots). Jetzt zusätzlich über den normalisierten Text.
- **R26-B8 (P3, gelöst)** `add()` liess bei einem bekannten Fakt einen neuen `scope` still
  liegen, `add_many()` überschrieb ihn. `add()` zieht scope/skill/source jetzt nach (ohne die
  Fassung zu reaktivieren, R15-03 gilt), Rückgabe bleibt `None`. Die Hash-Normalisierung
  (NFC/Whitespace) ist **nicht** umgesetzt: sie würde jeden bestehenden Hash ändern und
  ohne Migration den Bestand beim nächsten Import verdoppeln.
- **R26-B15 (P3, gelöst)** `skill_from_origin` las ein Pfadsegment mit Punkt als Dateinamen —
  `skills/cat/beta.dotted/SKILL.md` ergab `skill='cat'` (falscher Elternordner). Nur das
  letzte Segment ist ein Dateiname. `SKILL_BACKFILL_VERSION` 4 lässt bestehende Einträge
  einmalig neu berechnen.
- **R26-A9 (P3, gelöst)** `integrity_check(rebuild=True)` entwertete den Stempel nicht: nach
  einem Rebuild stand `clean_shutdown='1'` weiter, der nächste Start prüfte nicht (gemessen:
  leerer Index → Suche still 0 Treffer, `last_error None`). Rebuild markiert jetzt dirty
  (mit Commit, sonst rollt der Close ihn weg) und stempelt den Close nicht.
- **R26-C2 (Testlücke, geschlossen)** Der Mutant `ORDER BY bm25(...) DESC` überlebte 798
  Tests. Neuer Test mit 60 Treffern (> `pool_cap`); der Mutant stirbt jetzt.
- **R26-B3 (P3, gelöst)** `write_config_fields` endete mit `save_config`: der laufende
  Provider behielt Settings und Store, ein dbPath-Wechsel wirkte erst nach Neustart. Jetzt
  übernimmt die Instanz die Werte und verwirft den Store.
- **R26-B6 (P3, gelöst)** Der Kürzungs-Fallback hing an `rest > 60`; bei `prefetchTokens`
  21/22 blieb der Block leer, obwohl Treffer da waren. Jetzt ab 8 Zeichen.
- **R26-B18 (INFO, gelöst)** Gekürzte Treffer enden an der Wortgrenze statt mitten im Token.
- **R26-B16 (INFO, gelöst)** Der System-Prompt zählt `valid` statt `entries` (live 27.091
  statt 29.367) und sagt „suchbare Eintraege".
- **R26-B12 (P3, gelöst)** `readOnly` + `queryLog` schreibt nicht mehr still ins Leere.
- **R26-B9/B10/B11/B14 (P3, gelöst)** cp1252 vor latin-1 (sonst werden €/„/" Steuerzeichen);
  `relink --apply` meldet offene Kettenenden mit Exit 1; `gate_messung` und
  `konflikt_inventur` geben bei fehlender DB Exit 2 statt Traceback/1.
- **R26-B19 (P3, gelöst)** README: `minScore` ist eine relative Schwelle 0..1, kein
  bm25-Cutoff.
- **R26-C3 (INFO, gelöst)** `created_at` trägt keinen Lauf-Stempel-Suffix mehr (`.2`/`.3`
  gehört in `valid_until`); live standen drei solcher Zeilen.
- **R26-B13 (gegenstandslos)** `tools/miss_report.py` existiert nicht mehr.
- Tests: `test_r26_store_dedupe.py` (5), `test_r26_integrity.py` (3), `test_r26_provider.py`
  (5), `test_r26_tools.py` (5), `test_r26_docs.py` (2). Angepasst: `test_provider`
  (Prompt-Text), `test_hunt_r5` (cp1252-Warnung entfällt). Volle Suite grün.

## [0.1.60] — 2026-12-10

**Runde 23, Welle 3: was der Speicher ueber sich selbst sagt — und wer ihn noch sperrt.**

- **R25-1 (P3, gelöst, `ed4742d8`)** Eine 0444-DB meldete `is_available() = True`; danach
  scheiterte jedes `add()` mit "attempt to write a readonly database" und der Agent bekam
  nur "fts5_memory ist nicht verfuegbar" als Grund. Jetzt wird das Schreibrecht vorab
  geprueft (nicht bei `readOnly`), mit sprechendem Grund.
- **R25-2 (P3, gelöst, `211954ce`)** `is_available()` lief ueber `_store_instance()` (RW) und
  legte auf einer 0-Byte-Datei Schema + WAL an (gemessen 0 → 4096 Byte); eine abgeschnittene
  DB galt danach als verfuegbar. Fuer vorhandene Dateien wird jetzt nur gelesen
  (`mode=ro`, `sqlite_master`-Probe); fehlt `entries`, ist der Grund "DB ohne Schema (N Byte)".
- **R25-3 (P3, gelöst, `15afe93b` + `506b69b2`)** Zwei Marker-Randfaelle:
  `_DIRTY_STORES` hielt `id(store)` ohne Weakref — ein ohne `close()` gestorbener Store
  hinterliess eine Id, die CPython wiedervergibt (spaeterer Store gilt als "anderer
  Schreiber"). Jetzt meldet ein `weakref.finalize` beim GC ab; `close()` detacht ihn.
  Und ein `clean_shutdown='0:<tote PID>'` blieb fuer immer stehen: jeder Start zahlte den
  `integrity_check` (Live-DB gemessen 0,8–1,0 s statt Millisekunden). Ein Marker mit toter
  PID wird jetzt beim naechsten `close()` uebernommen; `0:` einer LEBENDEN fremden PID
  bleibt tabu (R22-A4 gilt weiter).
- **R25-4 (P3, gelöst, `00848824`)** `_lock_pfad` bildete den Reindex-Lock aus `abspath`:
  ein Import ueber einen Symlink bekam eine eigene Lock-Datei, obwohl `realpath` auf
  dieselbe DB zeigt — zwei Importe gleichzeitig. Jetzt `realpath`. Die Lock-Datei bleibt
  bewusst als 0-Byte-Rest liegen: sie beim Start zu loeschen wuerde den Inode tauschen,
  waehrend ein anderer Prozess haelt (Lockfile-Race).
- **R25-5 (INFO, dokumentiert, `50ebce8c`)** `close()` wartet bei fremder Schreibsperre
  hoechstens `CLEAN_FLAG_TIMEOUT_S` (0,3 s) auf den Diagnose-Write — gemessen 302 ms. Die
  Grenze ist gewollt (R22-08: vorher 10 s) und jetzt per Test festgehalten.
- Tests: `test_r25_is_available.py` (6), `test_r25_marker.py` (5), `test_r25_lock.py` (3),
  `test_r25_close.py` (2). Suite **798 gruen**.

## [0.1.59] — 2026-12-10

**Runde 23, Welle 2: die Datei unter dem Prozess — und das ß im Index.**

- **R23-N1 (P2, gelöst)** `_wal_besitz_pruefen` kannte nur den Inode der `-wal`. Wird die
  Hauptdatei ersetzt (Restore, `os.replace`) und die WAL bleibt liegen, ist dieser Inode
  unveraendert: die Verbindung arbeitet auf einer geloeschten Inode (`/proc/self/fd`
  „… (deleted)") und ihre Commits landen in der gemeinsamen WAL, deren Frames auf die
  NEUE Datei angewendet werden. Gemessen 10.12.2026: jeder Treffer doppelt in der Suche
  (2 statt 1) bei korrekter Inhaltstabelle, `quick_check` gruen — ein Schaden, den keine
  Integritaetspruefung sieht. Neu: `_datei_identitaet()` merkt `(st_dev, st_ino)` je
  Verbindung, `_datei_identitaet_pruefen()` vergleicht sie in `_connect()` vor dem
  Schreiben und verwirft die Verbindung bei Abweichung. Kein Fehlalarm im Normalbetrieb
  (Test), Leser erkennen die Ersetzung ebenfalls.
- **R23-B4 (P2, gelöst)** Die Faltung lief in die falsche Richtung: `_umlaut_variant`
  ersetzte `ss` durch `s` („strasse" -> „strase"), waehrend `remove_diacritics 2` ä/ö/ü
  faltet, ß aber stehen laesst. „Straße" und „Strasse" waren damit getrennte Welten —
  live gemessen: `straße` 12 Treffer, `strasse` 8. Neu: `entries.fold` als generierte
  VIRTUAL-Spalte (`replace(content,'ß','ss')`) und dritte FTS-Spalte, Query-Faltung
  ß -> ss statt ss -> s, `bm25(entries_fts, 1.0, 1.0, 0.0)` und entsprechend gewichtete
  Sortierung (der Rang-Pfad entfaellt: 6,05 statt 4,51 ms je Query). Der Originaltext
  bleibt in `content`, „fuss" trifft kein „Fusion" mehr (die alte Variante `fus`*).
- **Schema 5** mit Migration `_migrate_fold`: `ALTER TABLE ... ADD COLUMN fold`
  (generierte Spalten fehlen in `PRAGMA table_info`, daher `table_xinfo`), FTS-Tabelle
  neu aufbauen und `rebuild`, in einer Transaktion; der Tabellen-Rebuild in
  `_migrate_hash_scope` nimmt fold mit. Bestehende Eintraege werden nachgezogen.
- **Ranking:** Die zusaetzliche Spalte waechst in die Dokumentlaenge, ueber die FTS5
  bm25 normiert — die Rangfolge bleibt, die absoluten Scores driften < 10 % (Test
  `test_ranking_snapshot_unchanged` prueft beides).
- Tests: `tests/test_r24_n1_datei_identitaet.py` (5), `tests/test_r24_b4_scharfes_s.py`
  (6, inkl. Migration einer v4-DB). Angepasst: zwei R6-Versionstests (binden jetzt an
  `SCHEMA_VERSION` statt an die Zahl 4), `test_ranking_snapshot_unchanged`.

## [0.1.58] — 2026-12-08

**Runde 22, Welle 2: Wer darf die DB „sauber" nennen — und wann ist ein Speicher leer?**

- **R22-A3 (P2, gelöst)** `_dirty_marked` war ein Prozess-Latch, gesetzt *vor* dem Write und
  nie zurückgesetzt: nach einem Sperr-Fehler oder Rollback schrieben weitere Writes ohne
  Marker, der nächste Start prüfte 0×. Der Latch ist entfallen. Der Marker wird jetzt bei
  jedem Write **in** der Nutz-Transaktion geschrieben (ein `INSERT OR REPLACE` zusätzlich,
  keine eigene Verbindung, kein Commit) — er committet mit und rollt mit zurück.
- **R22-A4/A5 (P2, gelöst)** `clean_shutdown` ist eine Zeile pro DB, `close()` aber pro
  Store/Prozess: der Close eines zweiten Stores überschrieb das `0` eines noch schreibenden
  (Labor: `p3`, `p7`). Der Wert trägt jetzt die PID (`0:<pid>`), und eine prozessweite
  Registry (`_DIRTY_STORES`) verhindert, dass ein zweiter Store im selben Prozess aufhebt.
  `close()` setzt `1` nur bei eigenem `0:<pid>` und leerer Registry; ein fremdes oder altes
  `0` bleibt stehen — der nächste Start prüft.
- **R22-B1 (P2, gelöst)** Ein explizit konfigurierter `dbPath` ohne Datei galt als
  verfügbar; der Store legte eine leere DB an und der Agent sah „nichts gespeichert".
  `is_available()` meldet jetzt `False` mit Grund (`dbPath zeigt auf keine Datei`).
- **R22-B2 (P2, gelöst)** Ein Config-Lesefehler fiel still auf DEFAULTS zurück — ein
  konfiguriertes `readOnly: true` wurde dadurch zu `False` (fail-open). Der Fehler wird
  gemerkt, einmal pro Wechsel gewarnt und in `fts5_memory_stats` als `config_error`
  gemeldet. Bewusst **nicht** fail-closed: ein kaputter Import darf das Plugin nicht
  dauerhaft lesend machen.
- **R22-B5 (P2, gelöst)** `importer.py`, `relink_superseded`, `konflikt_inventur` und
  `gate_messung` respektieren jetzt `FTS5_MEMORY_DB` wie der Provider. Vorher importierte
  ein Lauf mit gesetzter Variable in die Produktions-DB.
- Tests: `tests/test_r22_writer_marker.py` (6) — PID-Marker, zweiter Store, fremde PID,
  Transaktions-Rollback, fehlender dbPath, Config-Fehler.

**B4 (ß/ss) bleibt offen** und ist bewusst nicht in dieser Welle: Die Faltung muss in den
FTS-Index (Suchbegriff und Snippet), nicht in `content`. Das braucht eine Migration und
ändert sichtbar die Snippets („Strasse"), also einen eigenen Plan.

## [0.1.57] — 2026-12-08

**Runde 22, Welle 1: close() tötet keine fremden Threads mehr und committet keine fremden Transaktionen.**

- **R22-01 (P0, gelöst)** `close()` sammelte ALLE Verbindungen ein und schloss sie — auch die
  eines anderen Threads, der gerade in `execute()` stand. CPython beendet den Prozess dann mit
  SIGSEGV (gemessen 08.12.2026: 1/20 Einzel-Close, 3/3 im Rundenlauf; erreichbar über
  `_bind_profile` und `shutdown`, wo Prefetch-/Turn-Threads laufen). Dieselbe Klasse wie 0.1.26.
  Neu: dasselbe kooperative Muster wie `_verbindung_verwerfen` — `close()` erhöht die
  Generation und schließt nur die eigene Verbindung; jeder andere Thread erneuert seine beim
  nächsten `_connect()` selbst. `_abmelden()` hält `_all_conns` dabei sauber.
- **R22-02 (P1, gelöst)** `_set_clean_flag` nahm `kandidaten[0]` aus `_all_conns` — oft die
  Verbindung eines anderen Threads — und `commit()`ete dort dessen offene Transaktion
  (gemessen: halbfertige Zeile persistiert, Rollback danach `ProgrammingError`; die übrigen
  Transaktionen rollte `conn.close()` still zurück). Der Flag-Write öffnet jetzt eine eigene,
  kurzlebige Verbindung mit `mode=rw`.
- **R22-06/07 (P2, mitgelöst)** Scheiterte der Flag-Write, öffnete `_write_stamp` über
  `_stamp_token(None)` eine neue Verbindung: `close()` hinterließ ein lebendes Handle samt WAL
  und legte bei weggeschobener Datei eine leere Phantom-DB an. `_write_stamp` bricht ohne
  Schema-Wert ab.
- **R22-08 (P3, mitgelöst)** Der Shutdown-Write blockierte bis zu 10,07 s im vollen
  `busy_timeout`; jetzt 300 ms (`CLEAN_FLAG_TIMEOUT_S`). Scheitert er, bleibt `0` stehen und
  der nächste Start prüft — Diagnose darf nie den Hauptpfad blockieren.
- Tests: `tests/test_r22_close_protocol.py` (4) — echter Thread-Wechsel beim Close, fremde
  offene Transaktion, weggeschobene Datei, `os._exit`-Abriss im Subprozess.

**Betriebsregel (bestätigt am 08.12.2026):** Ein zweiter Prozess, der die Live-DB RW öffnet und
schließt, löscht die WAL unter dem laufenden Gateway — danach bekommt JEDER neue Connect
`disk I/O error` (Live-Vorfall 10:54, nur per Prozess-Neustart zu beheben; die DB selbst war
gesund). L1 der Runde 22.

## [0.1.56] — 2026-12-04

**Runde-21-Nachlauf: R21-01 gelöst (Startstempel ohne WAL-Groesse), R21-35 gefixt (scope).**

- **R21-01 (P2, gelöst)** Der Startstempel bestand aus mtime/Groesse von DB und `-wal`.
  Seit dem WAL-Anker (0.1.52) hält der Anker die `-wal` am Leben, ihr Löschen beim
  Prozessende änderte die Größe — und der nächste Start prüfte den kompletten FTS-Index
  (gemessen 390–865 ms auf 43 MB, bei jedem Tool-Aufruf im Cron/importer). Der
  TRUNCATE-Checkpoint als Heilung (0.1.54) wurde verworfen, weil er laufende Leser bricht.
  Neuer Stempel:
  * `meta.clean_shutdown` — `close()` setzt `1`, der **erste echte Write** im Prozess `0`
    (`add`, `add_many`, `replace_origins`, `forget*`, `prune_*`, `relink --apply`).
    Ein Absturz lässt die `0` stehen, ein sauberer Lauf die `1`. WAL-Größen sind egal.
  * `.fts-check` enthält nur noch `v2:<schema_version>` (DDL von außen fällt weiter auf,
    Löschen der Datei erzwingt eine Vollprüfung).
  Messung auf einer Live-Kopie: Open 1 = 811 ms (Backfill+Prüfung), Open 2 und 3 = **1 ms**.
- **R21-35 (P3, gelöst)** `scope` trug bei verschachtelten Referenzen den Unterordner
  (`video`, `archive`, `layouts`, `styles`, `components`, `tones`; live 1.773 Zeilen).
  Neu: `scope_from_origin()` → `references` für alles unter `.../references/`, sonst der
  bisherige Wert. Eigener Marker `SCOPE_BACKFILL_VERSION` (getrennt vom Skill-Backfill).
  Gemessen mit `tests/bench.py` (K=4, Live-Kopie): Basis 91,1 % → normalisiert 91,1 %
  (neutral); Scope = Skillname 88,9 % / Prefetch 86,7 % (deshalb NICHT gemacht).
  Auf der Kopie: 1.780 Zeilen in 651 ms korrigiert, `by_scope` danach nur noch `references`.
- Tests: `tests/test_r22_scope.py` (11) und `tests/test_r22_cleanflag.py` (6) —
  inklusive Nachweis, dass ein Leselauf keine Vollprüfung auslöst und ein Absturz sie
  erzwingt. Suite grün (759 Tests, Coverage 93,7 %).

**Betriebsregel (aus dem Vorfall in 0.1.54/0.1.55):** Die Live-DB wird nie aus einem
zweiten Prozess RW geöffnet — auch nicht "kurz zum Migrieren". Backfills laufen im
importer/Cron oder nach einem Gateway-Neustart.

## [0.1.55] — 2026-12-04

**R21-01 zurueckgenommen (TRUNCATE-Checkpoint in `close()`), Befund P2 bleibt offen.**

Der Versuch aus 0.1.54, den Startstempel per `PRAGMA wal_checkpoint(TRUNCATE)` ehrlich zu
machen, ist am 04.12. live gescheitert: Ein Fremdprozess (die Migrationsoeffnung) leerte die
WAL, waehrend der Gateway eine Lesetransaktion hielt. Danach bekam JEDER neue Connect im
Gateway `disk I/O error`, weil dessen Anker die alte WAL-Generation festhielt (genau der
Mechanismus aus R21-02). Lehre: ein Checkpoint aus einem zweiten Prozess ist nicht sicher,
auch wenn er `busy` meldet. Der Fix ist entfernt; der Preis bleibt — ein Starter mit
WAL-Groesse im Stempel prueft den Index einmal (~0,4 s auf 43 MB).

Was bleibt: R21-02 (Anker wird beim Verbindungsverwurf erneuert, sonst ist der Prozess nach
einem WAL-Verlust dauerhaft blind), R21-03, R21-05. `tests/test_r21_welle1.py` haelt den
Zustand fest: die WAL MUSS nach `close()` stehen bleiben.

## [0.1.54] — 2026-12-04

**Bug-Hunt Runde 21: 9 P2, 16 P3, 9 INFO — 30 Fixes, 2 als Design dokumentiert.**

Schwerpunkt 1 — der WAL-Anker aus 0.1.52 hatte zwei neue Fehlerklassen erzeugt:
- **R21-01** (in 0.1.55 zurueckgenommen) Der Anker entwertete den Clean-Shutdown-Stempel:
  `close()` checkpointet nicht mehr, der Stempel trug eine WAL-Groesse, die beim naechsten
  Start nie mehr passte, und `integrity_check()` lief bei JEDEM Start — gemessen auf dem
  Live-Bestand 390–865 ms statt 4–5 ms. Der TRUNCATE-Checkpoint-Fix brach laufende Leser
  (siehe 0.1.55); offen.
- **R21-02** Der Anker hielt nach externem Verlust von `-wal`/`-shm` die geloeschten Inodes
  und meldete Gesundheit (`SELECT 1`, `quick_check` ok), waehrend jede andere Verbindung im
  Prozess dauerhaft `disk I/O error` bekam — auch ein frisches `sqlite3.connect`. Die
  Selbstheilung aus R13-01/R14-01 war damit tot. `_verbindung_verwerfen()` erneuert den
  Anker jetzt; `_anker_halten()` legt nie einen Anker auf eine fehlende Datei.
- **R21-05** Anker-Erzeugung war unsynchronisiert: N Threads oeffneten N Verbindungen, nur
  eine blieb erreichbar. Jetzt `_ANKER_LOCK` (8 Threads → 1 Anker).
- **R21-03** `close()` liess `busy_timeout_vorher` im thread-local stehen (Luecke neben
  dem R20-14-Fix in `_verbindung_verwerfen`).

Schwerpunkt 2 — Datenlogik:
- **R21-08** `relink_superseded` bog Zeiger auf eine GUELTIGE Fassung an fremder Position um.
  Nach einem Reorder ist das kein Defekt: im Live-Bestand traf es 38 von 38 funktionierende
  Zeiger. `fremde_pos` wird jetzt nur gezaehlt; `fremde_pos=True` holt das alte Verhalten
  (und `tools/relink_superseded.py --fremde-pos`).
- **R21-07** `skill_from_origin` filterte das Segment `references` heraus statt dort
  abzuschneiden — bei `references/<unterordner>/x.md` wurde der UNTERORDNER zum Skillnamen
  (1.780 Zeilen, u. a. `video` 557, `archive` 314). `SKILL_BACKFILL_VERSION` 3 rechnet den
  Bestand beim naechsten Open einmalig neu.
- **R21-11** `_backfill_skill(force=True)` korrigiert jetzt auch falsche Skills auf Origins
  ohne Skill-Pfad (2 Zeilen `('tool','bug-hunt-ivory-green')`).

Schwerpunkt 3 — Gates, die gruen meldeten, ohne zu pruefen:
- **R21-20** `verify.sh` prueft jetzt Index-Alter (< 24 h) und Reindex-Cron (`30 4 * * *`);
  beides stand bisher nur in der Erwartungszeile.
- **R21-18** `v11_diagnose.py` bricht bei fehlender DB/Fragen-Datei mit Exit 2 ab, statt
  40 Zeilen Fehldiagnose ("Index/Tokenisierung") mit Exit 0 zu liefern.
- **R21-21** `relink_superseded` meldet offene Kettenenden und gibt Exit 1.
- **R21-19** Der Dry-Run oeffnet nur noch lesend (`Store(read_only=True)`); vorher lief ein
  RW-Store (WAL-Modus, Checkpoint, neuer Stempel) unter dem Label "aendert nichts".
- **R21-26** `restart-and-verify.sh` prueft die ANTWORTZEILE (numerische id + text=) statt
  Substrings im Gesamt-Output, die der Prompt selbst enthaelt.
- **R21-25** `verify.sh` importiert den Store aus dem VERZEICHNIS des Skripts, nicht hart aus
  `~/.hermes/plugins` — vorher pruefte es den Live-Code und meldete die Workspace-Version.

Pfad-/URI-Klasse:
- **R21-16** `'#'` (und `'?'`) im DB-Pfad hob `mode=ro` auf: ohne `pathname2url` begann ein
  URI-Fragment, der Pfad wurde abgeschnitten und SQLite legte eine Phantom-Datei an. Fix in
  `Store`, `tools/konflikt_inventur.py`, `tools/wal_ursache.py`.
- **R21-17** `importer.py` legt das Zielverzeichnis vor der Lock-Datei an (vorher
  "Lock-Datei nicht schreibbar" fuer ein neues Verzeichnis).
- **R21-22** `~` wird in `--db` expandiert (relink, konflikt_inventur).
- **R21-23** `miss_report.py` meldet eine DB ohne `query_log` als leeres Log statt
  abzustuerzen. **R21-24** `gate_messung.py` prueft `questions.json` vor dem Store und haelt
  ihn in try/finally.

Tool-/Config-Schicht:
- **R21-27** `snippetAnchor` und `answerTypeAnchor` standen im Code, aber nicht in DEFAULTS
  und im Schema — `_load_settings` verwarf sie als unbekannt. Jetzt echte Schalter.
- **R21-28** `is_available()` prueft bei `readOnly` wirklich lesend; vorher aktivierte der
  Core den Provider mit fehlender DB und jeder Turn zeigte ein SUCHINDEX-Banner.
- **R21-29** `scope`/`skill`/`source` als Nicht-String werden abgewiesen statt per `str()`
  als Repr in den Index geschrieben.
- **R21-30** Der Quellenfilter im Prefetch vergleicht kleingeschrieben wie `search`
  (`source='Skill'` war im Tool sichtbar, im Kontext nicht).
- **R21-31** `dbPath` mit Lone-Surrogat wird abgelehnt (R20-09 entschaerfte nur die Ausgaben).
- **R21-32** Schreib-Hooks (Delegation, Session-Ende, Pre-Compress, Memory-Write) sind
  ausserhalb des Primaerkontexts stumm (`agent_context`).
- **R21-33** `unavailable_reason()` nennt den echten Fehler statt "nicht beschreibbar".
- **R21-34** `read_config_fields()` liefert nur gespeicherte Keys in `values`, die effektiven
  Werte in `placeholders` (Vertrag: fehlend = unset).

Weitere Logik-Punkte: **R21-04** Der DB-STRUKTUR-Alarm wird nur noch von einem erfolgreichen
`quick_check` widerrufen, nicht von der naechsten Suche. **R21-12** `query_log`-Rollover
loescht nach Anzahl statt nach id-Schwelle. **R21-13** gekappte Queries tragen ein
Hash-Kuerzel als Gruppierungsschluessel. **R21-14** `valid_until`-Lauf-Stempel sind
eindeutig (`…:38.2`), `neighbors()` mischt keine Versionen mehr. **R21-15**
`forget_origin('')` wird verweigert. **R21-06** `tools/wal_ursache.py` unterscheidet
Ursache und Folge und "nicht getestet".

Bewusst NICHT geaendert:
- **R21-09** `purge_missing_origins` schuetzt Bestaende unter 20 Origins absichtlich nicht
  per Anteil (Entscheidung aus Runde 8, `test_r8_2_kleiner_bestand_bleibt_ungeschuetzt`).
- **R21-10** `add()` auf Dokument-Origins vergibt weiter keine Position — der API-Vertrag
  fuer Dokumente ist `add_many`/`replace_origins`; ueber die Tools nicht erreichbar.

18 neue Tests (`tests/test_r21_welle1..6.py`), Suite gruen (743 Tests, Coverage 93,8 %).

## [0.1.53] — 2026-12-04

**Bug-Hunt Runde 20, Welle 3: die P3-Reste (R20-09, R20-10, R20-12, R20-13, R20-14).**

- **R20-09** `stats()` und `doctor()` gaben `db_path` roh zurueck. Ein Lone-Surrogat aus
  `os.fsdecode` ist kein gueltiges UTF-8 — `json.dumps(..., ensure_ascii=False)` liefert dann
  einen str, der beim Transport wirft, und die Tool-Antwort ist dauerhaft kaputt.
  Neu: `_pfad_anzeigbar()` entschaerft per `backslashreplace` (`\udcff`).
- **R20-14** `busy_timeout_vorher` blieb im thread-local stehen, wenn die Verbindung ersetzt
  wurde. Der naechste Retry schrieb den ALTEN Wert auf die neue Verbindung und verwarf ein
  extern gesetztes Timeout, das nie gelesen wurde. `_verbindung_verwerfen()` loescht den
  gemerkten Wert jetzt mit der Verbindung.
- **R20-12** `tools/relink_superseded.py` nutzte den Store, aber `backup()` oeffnete die
  Live-DB als RW-Rohverbindung — der vierte Schreiber ohne Buchfuehrung. Jetzt
  `mode=ro` per URI (`pathname2url` haelt Sonderzeichen aus der URI).
- **R20-13** Die 47,3-MB-`memory.db-wal.bak-pre-migration` (19.11., fremde Generation) lag im
  DB-Verzeichnis und war eine Falle beim Zurueckbenennen. Verschoben, nicht geloescht
  (`~/.hermes/cache/scratch/r20c/alt-wal/`).
- **R20-10** Fehler- und Fremd-TX-Zweige der Helfer getestet: `_beende_schreib_tx` nach
  Commit-Fehler (Rollback, kein Maskieren), `_brich_schreib_tx_ab` bei bereits verworfener TX,
  `_in_schreib_tx` mit eigener und fremder TX plus Exception.
- **R20-11** war bereits in 0.1.51 erledigt (Docstring `log_query` beschreibt den Rahmen jetzt
  korrekt) — im Report nachgetragen.
- 9 neue Tests in `tests/test_r20_welle3.py`, Suite gruen, Coverage 94,57 %.

## [0.1.52] — 2026-12-04

**Bug-Hunt Runde 20, Welle 2: WAL-Generationsverlust (R20-03), stiller IO-Retry (R20-08), Phantom-dbPath (R20-07).**

- **R20-03** Die Ursache der Seitenmischung vom 03.12. liegt im eigenen Prozess: wenn eine
  Agent-Session endet, schloss `Store.close()` alle Verbindungen. War das die letzte auf der
  Datei, loeschte SQLite die `-wal`; andere Agenten bauen ihre Verbindungen lazy auf, also hielt
  in der Luecke niemand die Datei, und der naechste `_connect()` legte eine neue WAL-Generation
  an — waehrend ein Thread noch auf dem alten Pager stand (`disk I/O error`, gemischte Seiten).
  Neu: `_anker_halten()` haelt **eine** dauerhafte Verbindung pro DB-Pfad (Modul-Ebene, `atexit`
  schliesst sie beim Prozessende). Damit gibt es keinen „letzten Close" mehr, die WAL bleibt.
  Nur fuer bereits bestehende Dateien (frisch angelegte Test-DBs bekommen keinen Anker).
  Gemessen: 60-s-Sampler mit kurzlebigem RW-Store → Inode unveraendert; agent.log zeigt jeden
  der sieben Wechsel 130 ms nach `reason=agent close`.
- **R20-08** `_heilt_io_fehler` prueft nach einem IO-Fehler die Seitenstruktur
  (`PRAGMA quick_check`) und meldet einen Schaden laut (`DB-STRUKTUR: …` in `last_error` +
  ERROR-Log), statt still zu wiederholen.
- **R20-07** Ein `dbPath` ohne Bestand wird gemeldet: Warnung beim Anlegen, `db_neu_angelegt`
  in `stats()`. Vorher meldete `add` Erfolg, waehrend das Gedaechtnis dauerhaft leer blieb.
- 6 neue Tests in `tests/test_r20_welle2.py`, Suite gruen, Coverage 95,33 %.

## [0.1.51] — 2026-12-04

**Bug-Hunt Runde 20, Fixwelle 1: gescheiterter COMMIT, DB-Struktur im Gate, IO-Zweig, forget_content (R20-01/04/05/06/15).**

- **R20-01/15** `_beende_schreib_tx` rollt einen gescheiterten COMMIT zurueck. Vorher blieb die
  Transaktion offen; der naechste Schreibpfad hielt sie ueber `_betrete_schreib_tx` fuer FREMDE
  Arbeit, setzte nur noch SAVEPOINTs und committete nie wieder — jeder weitere Write des Threads
  war still verloren (gemessen mit einer commit()-Fehlerklasse: `replace_origins` meldete
  `added=1`, sichtbar 0, nach Verbindungsende 0). Betroffen waren add, add_many, replace_origins,
  relink_superseded, optimize und log_query; der Fix sitzt zentral im Helfer.
- **R20-01** `log_query` und `optimize` laufen jetzt ueber `_in_schreib_tx` statt eigener
  `conn.commit()`-Aufrufe.
- **R20-04** Der IO-Zweig von `_heilt_io_fehler` prueft `fremde_tx`, bevor er die Verbindung
  verwirft. Vorher lief der Retry auf einer neuen Verbindung ohne die Arbeit des Aufrufers und
  meldete „ok"; jetzt propagiert der Fehler mit klarer Logzeile.
- **R20-05** `integrity_check()` meldet zusaetzlich `PRAGMA quick_check` als `db_ok`/`db_detail`;
  `verify.sh` gibt „DB-Struktur" aus und zaehlt sie zu den Problemen. Am 03.12.2026 war
  `query_log` seitenweise zerstoert, waehrend der FTS-Check „ok" meldete und das Gate gruen blieb.
- **R20-06** `forget_content` committet keine fremde Arbeit mehr (letzte Stelle ohne Rahmen).
- 6 neue Tests in `tests/test_r20_fixes.py`, Suite gruen, Coverage 95,62 %.

**Datenreparatur (nicht im Code):** Die Produktions-DB hatte in `query_log` zwei Zellen mit
FTS5-Segment-Payload (`Rowid 445 out of order`, fehlende Indexeintraege). Repariert per
`REINDEX query_log_created_idx` + `DELETE` der beiden Zeilen nach Sicherung
(`memory.db.bak-r20-repair-20261204-101006`); `integrity_check` und `quick_check` sind ok,
`miss_report.py` laeuft wieder.

## [0.1.50] — 2026-12-03

**Bug-Hunt Runde 19, Fixwelle 3: Quellenklasse, Randfaelle, Testluecken (R19-06/11/12/13/14/15/16/17).**

- **R19-11/14** `_quellen_liste` saeubert iterativ — `[ 'skill' , 'memory' ]` verliert jetzt
  auch das innere Leerzeichen hinter der Klammer. Neu `_erlaubte_quellen` validiert gegen die
  sechs bekannten Quellen (manual, memory, skill, reference, user, plan_follow) und warnt bei
  Tippfehlern. Bleibt nichts uebrig, gilt wie bisher "alle Quellen" — ein Tippfehler schaltet
  den Recall damit nicht still ab.
- **R19-12** `fts5_memory_search` respektiert `includeSources` wie der prefetch: groesserer
  Pool, dann filtern. Vorher lieferte das Tool alle Quellen.
- **R19-06** `_int_arg` akzeptiert -2**63 (kleinster gueltiger SQLite-INTEGER).
- **R19-13** `_setze_busy_timeout(None)` schreibt den vorher gelesenen Wert zurueck, statt
  hart 10 s zu setzen.
- **R19-16** `plan_follow/` gilt als Sammeltopf (Produktion: 257 Zeilen, alle position=0).
  Datenreparatur: der eine echte Kettenabbruch (id 91848) ist mit Backup repariert
  (`memory.db.bak-relink-20261203-231211`), `--ketten` meldet danach 0 Kandidaten.
- **R19-17** Die Argumentpruefung von `fts5_memory_search` laeuft vor dem Store-Aufbau
  (kaputte DB verdeckt den Argumentfehler nicht mehr); unbekannte Config-Keys warnen.
  `read_config_fields(hermes_home)` bleibt global — die Host-API `load_config_readonly()`
  nimmt keinen Pfad. Dokumentierte Grenze, kein Multi-Profil-Read.
- **R19-15** Testluecken geschlossen: M10 (Hash-Vergleich), M16/M17 (Sammeltopf-Praefixe),
  M31 (`?mode=memory`), Savepoint-Rollback in fremder TX, busy_timeout-Fehlerzweig, leere
  Eingaben, `nan`-Config.

Tests: `tests/test_r19_welle3.py` (17 Faelle).

## [0.1.49] — 2026-12-03

**Bug-Hunt Runde 19, Fixwelle 2: Transaktionsmuster, relink-Zaehler (R19-01/02/03/04/05/10).**

- **R19-01/02/10** `relink_superseded`, `replace_origins` und `add()` committen keine fremde
  Transaktion mehr. Neue Helfer `_betrete_schreib_tx`, `_beende_schreib_tx`,
  `_brich_schreib_tx_ab` und `_in_schreib_tx` bilden das Muster aus `add_many` zentral ab:
  eigene Transaktion → `BEGIN IMMEDIATE`/`commit()`, fremde → `SAVEPOINT`/`RELEASE` und
  `_local.fremde_tx`. Zusaetzlich umgestellt: `forget`, `forget_origin`,
  `prune_session_fakten`, `prune_superseded`, `purge_missing_origins`, `set_meta`.
  `log_query` und `forget_content` bleiben beim eigenen Abschluss (fire-and-forget,
  kein Aufrufer-Transaktionspfad).
- **R19-03** `relink_superseded` zaehlt Kettenluecken auch ohne `ketten=True`; das Ergebnis
  traegt zusaetzlich `nicht_angefasst`. Vorher meldete der Dry-Run „Kettenenden 0", obwohl
  in der Produktion 63 Luecken liegen.
- **R19-04** Docstring nennt die gemessenen 63 Kettenluecken statt der 183 Zeiger aus dem
  Runde-18-Report.
- **R19-05** Der Env-Grenzverstoss loggt den tatsaechlich bleibenden Config-Wert, nicht
  „Default".
- **Vertragsaenderung:** Der Store heilt eine offene Transaktion des Aufrufers nicht mehr
  (rollback + Retry committete den Batch und verwarf die Aufrufer-Arbeit — R19-08-Klasse).
  Er meldet den Konflikt; der Aufrufer beendet seine Transaktion selbst. R17-07 gilt weiter
  fuer eine vom Store selbst haengengelassene Transaktion (der Dekorator raeumt sie bei
  eigenen Schreibpfaden auf).

Tests: `tests/test_r19_welle2.py` (8 Faelle), `test_r17_fixes.py`/`test_r18_fixes.py` an den
neuen Vertrag angepasst.

## [0.1.48] — 2026-12-03

**Bug-Hunt Runde 19, Fixwelle 1: Positionsfreigabe, Savepoint-BUSY, Kettenlaenge (R19-07/08/09).**

- **R19-07** `_ohne_belegte_positionen` gibt eine Position erst frei, wenn die Batch-Zeile,
  die sie raeumt, wirklich an ihrer Zielposition ankommt (Fixpunkt ueber alle Batch-Zeilen).
  Vorher genuegte es, dass ihr Hash irgendwo im Batch stand: wurde diese Zeile danach
  uebersprungen, blieb sie auf ihrer alten Position und die naechste neue Zeile setzte sich
  daneben — zwei gueltige Fassungen je (origin, position), beide in `search`
  (`[A@0,B@1]` + `add_many([B,C])` -> `B@1` und `C@1`). Umsortierung und Tausch bleiben
  unveraendert moeglich.
- **R19-08** Der SAVEPOINT-Zweig von `add_many` meldet dem Dekorator ueber
  `_local.fremde_tx`, dass die offene Transaktion dem Aufrufer gehoert. Ein
  `SQLITE_BUSY_SNAPSHOT` rollt sie damit nicht mehr weg, und der Retry entfaellt (er kann in
  einem ungueltigen Snapshot nicht gelingen). Vorher war der Batch dauerhaft committet und
  die Aufrufer-Transaktion still verschwunden. Eine eigene Transaktion setzt das Kennzeichen
  wieder zurueck.
- **R19-09** `endet_gueltig()` hat keinen 10-Glieder-Deckel mehr; der Zyklus wird ueber die
  besuchten ids erkannt. Vorher galten intakte Ketten mit 10–19 Gliedern als Luecke — in der
  Produktion 62 von 63 `--ketten`-Kandidaten. Ein `--ketten --apply` haette den Kopf direkt
  ans Kettenende gehaengt und die Zwischenglieder uebersprungen.

Tests: `tests/test_r19_fixes.py` (7 Regressionstests, gegen den alten Stand rot).

## [0.1.47] — 2026-12-03

**R18-15 praezisiert: `relink_superseded` fasst Ketten nicht mehr an.**

Die erste Fassung haette 252 Zeiger umgeschrieben. Die Messung auf der Produktionskopie
zeigt drei verschiedene Dinge:

- `tot` 0 — kein Zeiger ins Leere.
- `fremde_pos` 48 — Ziel an einer ANDEREN Position (Altlast vor R17-10). Das ist der
  belegte Fehler und wird repariert.
- `kette` 183 — Ziel ist geschlossen, die Kette endet aber nicht in einer gueltigen Zeile.
  Das ist eine Kettenluecke, kein falscher Zeiger: ein Re-Link auf die aktuelle Fassung
  wuerde Zwischenglieder ueberspringen und 183 Zeilen Historie umschreiben, ohne einen
  Fakt zu aendern. Nur mit `--ketten` (bzw. `ketten=True`).

`tools/relink_superseded.py` zeigt die Aufschluesselung im Dry-Run, sichert per `backup()`
und kontrolliert nach dem Lauf, dass null Kandidaten offen sind.

## [0.1.46] — 2026-12-03

**Bug-Hunt Runde 18, Fixwelle 3+4: Config-Klasse, Testluecken, Altzeiger (R18-02/03/12/13/18/21/22/15).**

- **R18-02 (P2): `includeSources` als YAML-Liste schaltete den Recall still ab.**
  `str(['skill','memory'])` ergab `"['skill', 'memory']"`, der Filter splittete an `,` und
  traf nie — prefetch dauerhaft leer, keine Warnung. Jetzt normalisiert `_quellen_liste()`
  Listen UND Komma-Strings (auch Klammern/Anfuehrungszeichen) an allen drei Eingaengen;
  ein kaputter Altbestand in config.yaml heilt beim naechsten Turn.
- **R18-03 (P3): `bool` ist `int`.** `prefetchTokens: true` wurde zu 1 (prefetch aus),
  `minScore: true` zu 1.0. Beide Loader-Zweige und `_zahl` weisen bool jetzt ab.
- **R18-12 (P3): Env-Overrides umgingen alle Grenzen.** `FTS5_MEMORY_TOKENS=-5` schaltete
  das prefetch dauerhaft still ab, `MAX_HITS=999999` riss den Suchpool auf. Env-Werte gehen
  jetzt durch dieselbe `_grenzen`-Pruefung wie config.yaml.
- **R18-13 (P3): `dbPath` ohne Benutzbarkeitspruefung.** Ein Verzeichnis (`/tmp`), ein
  relativer Pfad oder `:memory:` wurde gespeichert — danach jeder Turn „GEDÆCHTNIS
  AUSGEFALLEN". Neu `_pruefe_dbpfad()` (expanduser, absolut, kein Verzeichnis, kein
  `:memory:`) fuer Loader, Env und Setup-Writer.
- **R18-18 (P3): Banner-Kurzform sprengte das Budget.** `prefetchTokens=0` heisst jetzt AUS
  (vorher schrieb der Ausfall trotzdem 50 Zeichen), und die Kurzform wird bei kleinen
  Budgets gekuerzt statt gedehnt. Budget in beiden Zweigen exakt eingehalten.
- **R18-21 (P3): `_int_arg` und `_zahl`.** bool ueberall abgewiesen; `Decimal`/`np.float32`
  werden nicht mehr still trunciert; `10**400` meldet „ausserhalb des SQLite-Bereichs"
  statt einer rohen OverflowError; ein nicht-string `tool_name` liefert sauberes JSON statt
  TypeError. Out-of-range in config.yaml bleibt bewusst „Default + Warnung" (R17-01-Regel).
- **R18-22 (INFO): toter Zweig entfernt.** `position` ist `NOT NULL DEFAULT 0`, `add()`
  schreibt 0 und nicht NULL — der `is None`-Zweig in `_ohne_belegte_positionen` war
  unerreichbar (Test belegt es).
- **R18-15 (P2): Altzeiger reparierbar.** Neu `Store.relink_superseded(dry_run=True)`
  und `tools/relink_superseded.py` (Backup + Dry-Run + Kontrolle): setzt `superseded_by` auf
  die gueltige Zeile derselben Position, sonst 0. Sammeltoepfe bleiben unberuehrt.
- **Tests:** +16 in `tests/test_r18_config.py`, +10 uebernommene Mutationstests in
  `tests/test_r18_proposals.py`, +3 Relink-Tests. Die Vorschlaege toeten die in R18
  ueberlebenden Mutanten (Kill-Quote 65,4 % → 94,2 % mit dieser Datei).

## [0.1.45] — 2026-12-03

**Bug-Hunt Runde 18, Fixwelle 1+2: Batch-Pfad und Turn-Latenz (R18-06/07/08/09/16/10/11).**

- **R18-06 (P2): `add_many` verwarf neue Chunks, wenn ein Batch-Kollege ihre Zielposition
  freimachte.** Der Skip-Cache wurde einmal aus der DB gebaut und nicht fortgeschrieben;
  ein Chunk, der im selben Batch auf eine neue Position wanderte, machte die alte Position
  frei — der neue Chunk fiel trotzdem weg, Rückgabe 0 („war schon da"). Gemessen: `[A@0]` +
  `add_many([C,A])` → C fehlte, A@1, Position 0 leer. Jetzt gibt jede Batch-Zeile, deren Hash
  bereits offen steht, ihre alte Position frei, und der Cache wird je behaltener Zeile
  fortgeschrieben (Endzustand statt Vorzustand). Sweep „Dokument wächst oben": 6/6 Verluste
  → 0/6. `replace_origins` war nie betroffen.
- **R18-09 (P3): reine Umsortierung eines Dokuments wurde komplett verworfen.** Dieselbe
  Ursache: jede Zielposition trug einen anderen Hash und galt als Konflikt. Jetzt werden die
  Positionen getauscht (`[M0,M1]` → `[M1,M0]`), ohne Doppelbelegung.
- **R18-07 (P3): Skip-Abfrage lag vor `BEGIN IMMEDIATE`.** Zwischen Entscheidung und
  Schreibsperre konnte ein zweiter Prozess schreiben (TOCTOU) — beide schrieben zwei Fassungen
  auf eine Position. Die Abfrage läuft jetzt IN der Transaktion.
- **R18-08 (P3): Positionen liefen über alle Origins.** `add_many([dok1, dok2, dok1])` gab
  dok1 die Positionen 0 und 2, dok2 die 1; `neighbors()` rechnete falsch. Gezählt wird jetzt
  je Origin (bei `replace_origins`, das je Origin aufruft, unverändert).
- **R18-16 (P2): `add_many` committete fremde Vorarbeit.** `if conn.in_transaction:
  conn.commit()` machte ein späteres `rollback()` des Aufrufers unmöglich. Bei offener
  Transaktion läuft der Batch jetzt als SAVEPOINT darin und wird mit zurückgerollt.
- **R18-10 (P2): der R17-Retry verdreifachte die Write-Blockade.** 45-s-Fremdsperre blockierte
  `add()` gemessen 31,5 s (3 × 10 s busy_timeout + Pausen). Ab dem zweiten Versuch gilt
  `RETRY_BUSY_TIMEOUT_MS=2000`: gemessen 15,5 s, danach sofort schreibfähig (0,0 s). Eine 12-s-
  Sperre wird weiterhin erfolgreich überbrückt.
- **R18-11 (P3): IO-Zweig des Dekorators wiederholte inline.** Der Wiederholungsaufruf lief
  außerhalb der Klassifikation: warf er eine Sperre, propagierte sie roh (kein Reset, kein
  Retry). Jetzt läuft er durch dieselbe Schleife; der zweite IO-Fehler propagiert wie bisher.
- Tests: `tests/test_r18_fixes.py` (12 Fälle) — Batch-Move, Umsortierung, echter Konflikt,
  Position je Origin, fremde Transaktion, Rollback nach Fehler, IO→Sperre, busy_timeout
  (gesenkt und zurückgestellt), Idempotenz.

## [0.1.44] — 2026-12-03

**Bug-Hunt Runde 17: 1×P1, 6×P2, 7×P3 (Diff-first auf die R16-Wellen, eigene Proben,
drei parallele Tiefenanalysen, Mutations-Suite).**

- **R17-07 (P1): Ein Lock-Timeout machte die Verbindung dauerhaft schreibunfähig.**
  `add()` committete am Ende ohne `with`-Block: nach `database is locked` blieb
  `in_transaction=True`; der nächste Lesezugriff (search/prefetch/stats — im Turn der
  Normalfall) machte daraus eine echte offene Transaktion, danach scheiterte JEDER
  Schreibversuch sofort (SQLITE_BUSY_SNAPSHOT, 0,00 s), auch nach Ende der Sperre.
  Messung: 10,0 s Timeout → search() → 0,00 s bei jedem weiteren Write. Jetzt: `add()`
  schreibt in einem `with conn:`; der zentrale Dekorator setzt bei jedem
  `OperationalError` die Transaktion zurück und wiederholt vorübergehende Sperren
  (`locked`/`busy`) bis zu `WRITE_RETRIES=3` mal mit 0,5 s/1,0 s Pause. `readonly`,
  `disk is full` und `I/O error` werden NICHT blind wiederholt.
- **R17-08/R17-09 (P2): `add_many` auf Dokument-Origins.** Die R16-01-Skip-Liste war mit
  `(hash, origin)` verschlüsselt, die Bedingung aber positionsbezogen: ein Chunk, der im
  Dokument nur weiterwanderte, fiel weg (Rückgabe 0 — das heißt sonst „war schon da“).
  Und ein NEUER Hash auf belegter Position wurde gar nicht geprüft, sodass zwei gültige
  Fassungen nebeneinander standen und `search` beide lieferte. Neu:
  `_ohne_belegte_positionen()` prüft die ZIEL-Position des eintreffenden Chunks; die
  gültige Fassung des letzten Reindex gewinnt (R16-01-Regel), und der Skip landet als
  Warnung im Log statt still zu verschwinden. Leerer Origin (Standard von `add()`) und
  Sammeltöpfe bleiben ungeprüft, `position IS NULL` ist keine Position.
- **R17-10 (P2): `superseded_by` zeigte nach Reorder auf die falsche Zeile.**
  `_verlinke_abgeloeste()` lief VOR dem Positionsabgleich und suchte den Nachfolger über
  die alte Position. Gemessen: nach `[A,B] → [C,B] → [B,A]` zeigte C auf A, obwohl auf
  Position 0 B stand; im zweiten Fall fehlte der Zeiger ganz. Die Verlinkung sammelt
  jetzt und läuft nach dem Abgleich.
- **R17-15 (P3): `add_many` zählte fremde Commits mit.** `COUNT(*)` vor und nach der
  Transaktion: ein fremder Commit im Fenster landete in der Differenz (2 gemeldet, 1
  geschrieben) und der Importer übernahm den Wert als `added`. Beide Zählungen laufen
  jetzt INNERHALB einer `BEGIN IMMEDIATE`-Transaktion (wie `replace_origins`), die den
  Schreiblock sofort hält.
- **R17-01/R17-04/R17-14 (P2/P3): Config-Writer ohne Grenzen.** `write_config_fields()`
  prüfte nur Typen: `minScore: 7` oder `prefetchTokens: -5000` schalteten den Recall
  still ab, `maxHits: 999` wurde gespeichert. `int(float('inf'))` warf `OverflowError`
  (500 statt 400 laut ABC-Vertrag), `dbPath: 123` wurde zu `"123"` und legte eine DB im
  Arbeitsverzeichnis an. Jetzt: Grenzen aus `CONFIG_FELDER` werden geprüft (auch beim
  LESEN von config.yaml, mit Warnung und Default), `bool`/`2.9`/`inf`/`nan` werden als
  `ValueError` abgewiesen, `dbPath` muss ein absoluter Pfad sein (`~` wird expandiert).
- **R17-03 (P3): Ausfall-Banner sprengte das Budget.** Die R16-08-Deckelung saß im
  `except`-Zweig, der bei gesetztem `store.last_error` nie erreicht wird — der
  tatsächlich feuernde SUCHINDEX-Zweig war ungedeckelt (169 Zeichen bei Budget 40), und
  die Untergrenze `max(20, …)` sprengte jedes Budget unter ~31 Tokens. Beide Zweige
  benutzen jetzt `_banner()`; passt der Rahmen nicht ins Budget, bleibt die Kurzform.
- **R17-06/R17-19 (P3/INFO): Tool-Argumente.** `id=true` löschte Eintrag 1, `id=2.9`
  wurde zu 2, `snippet=inf` lieferte rohen Python-Text. `_int_arg()` weist `bool` und
  nicht-ganzzahlige Floats mit Feldfehlermeldung ab.
- **R17-02 (P2, außerhalb des Repos):** `create_backup()` im Cron-Reindex öffnete die
  Produktions-DB im RW-Modus (`sqlite3.connect(DEFAULT_DB)`), genau das Muster, das
  R14-04 in `wal_ursache.py`/`verify.sh` auf `mode=ro` gestellt hat. Umgestellt.

Bewusst offen: `read/write_config_fields(hermes_home)` ignorieren den Parameter weiter
(R17-12, heute kein erreichbarer Cross-Profil-Pfad) und es gibt kein
`config_schema.py` (R17-13) — das Dashboard-Panel ist damit noch nicht verdrahtet.

Tests: 23 neue in `tests/test_r17_fixes.py` (Lock-Timeout + Read → Write gelingt,
Retry-Obergrenze, Rollback bei nicht-transienten Fehlern, add_many-Skip/Sammeltopf,
Reorder-Verkettung, Config-Grenzen, Banner-Budget, Argument-Typen). Volle Suite: 623
grün, Coverage 95,3 %, Ruff sauber.


## [0.1.43] — 2026-12-02

**Runde 16, Nachtrag 2: ABC-Vertrag und Setup-UI (R16-18).**

- **R16-18 (P3): `Fts5MemoryProvider` erbte von `object`.** Der Memory-Collector
  akzeptiert Duck-Typing, der allgemeine `PluginContext` nicht: er verwarf die
  Registrierung mit „does not inherit from MemoryProvider", und `hermes memory setup`
  bzw. das Dashboard konnten keine Felder anzeigen (`get_config_schema` fehlte, das ABC
  hätte `[]` geliefert). Die Klasse leitet jetzt von `agent.memory_provider.MemoryProvider`
  ab; standalone (direkter Import ohne Hermes-Prozess) fällt sie auf `object` zurück.
- **Setup-UI:** `get_config_schema()` erzeugt die 13 Felder aus `DEFAULTS` (Typ,
  Grenzen und Beschreibung aus `CONFIG_FELDER`) — ein neuer Schalter erscheint
  automatisch im Schema. `read_config_fields()` liefert die effektiven Werte samt
  `dbPath`-Platzhalter. `write_config_fields()` schreibt nur bekannte Keys nach
  `memory.fts5Memory`, typisiert (`"true"` → `True`, `"500"` → `500`), löscht bei `None`
  und wirft `ValueError` bei Unsinn (das Dashboard zeigt daraus ein 400).
  `save_config()` (CLI-Pfad von `hermes memory setup`) delegiert dorthin.

Grenze, bewusst: `read_config_fields()` liest den globalen Home; die Profil-Isolation
der Werte hängt weiter an `HERMES_HOME`/`profileIsolation` und wird nicht pro Feld
aufgelöst.

Tests: 7 neue in `tests/test_runde18.py` (ABC-Erbe, Schema-Vollständigkeit gegen
DEFAULTS, Feldform, Read/Write-Roundtrip, Müll-Abweisung, save_config-Delegation).
Volle Suite: 600 grün.


## [0.1.42] — 2026-12-02

**Runde 16, Nachtrag: Ablöse-Verweise (`superseded_by`) präzisiert.**

- **R16-16 (P3): `superseded_by` verlinkte ersatzlos verschwundene Chunks.** Das
  Link-UPDATE fasste jede geschlossene Zeile der Position, auch solche aus früheren
  Läufen, deren Chunk ohne Ersatz aus der Datei fiel. README verspricht „the replacement
  at the same document position" — hier hatte es nie einen gegeben. Jetzt kommen nur
  noch Zeilen an den Helfer, die dieser Lauf geschlossen hat und für die es an derselben
  Position neuen Inhalt gibt.
- **R16-17 (P3): Rollback (A→B→A) ließ B ohne Ablöse-Zeiger.** Der `zurueck`-Zweig
  reaktivierte A, schloss B, verlinkte aber nichts — „wodurch wurde B abgelöst" blieb
  genau dann unbeantwortet, wenn die Historie gebraucht wird. Der Zweig setzt den Zeiger
  jetzt auf die reaktivierte Fassung.

Aufgeräumt: das Link-UPDATE stand doppelt (mit und ohne Position) und ist jetzt der
Helfer `_verlinke_abgeloeste()`; die Zuordnung läuft über die in diesem Lauf tatsächlich
geschlossenen Hashes statt über einen sekundengenauen Zeitstempel (zwei Läufe in
derselben Sekunde hätten sich sonst nicht unterscheiden lassen).

Tests: 5 neue in `tests/test_runde17.py` (Normalfall, ersatzlos verschwundener Chunk,
Ersatz im selben Lauf, Rollback, Rollback ohne Vorgänger). Volle Suite: 593 grün.


## [0.1.41] — 2026-12-02

**Bug-Hunt Runde 16: 4×P2, 10×P3 (Diff-Review der R15-Wellen, Mutations-Suite).**

- **R16-01 (P2): `add_many()` reaktivierte geschlossene Dokument-Fassungen.** R15-03
  hatte das nur in `add()` abgestellt; `add_many`/`_insert_rows` setzten weiterhin
  `valid_until=''` ohne Blick auf die Position. Ergebnis: zwei gültige Fassungen
  derselben Stelle, beide in `search`, das Schließdatum gelöscht, Rückgabe `0` obwohl
  der Store sich änderte. Jetzt werden Zeilen übersprungen, deren Position noch eine
  gültige Fassung hat; ohne Konkurrenz reaktiviert `add_many` unverändert (R14-06).
- **R16-02 (P2): Zeiger auf Produktions-DB beim Reindex-Lock.** `REINDEX_LOCK` hing an
  `dirname(DEFAULT_DB)`; ein Import in ein Profil oder eine tmp-DB serialisierte gegen
  die Produktions-DB und endete dort ohne Schreibrecht still mit rc=2. Der Lock liegt
  jetzt neben der Ziel-DB (`_lock_pfad(args.db)`), der Cron-Pfad bleibt gleich.
- **R16-03 (P2): Lazy-Connect-Fehler blieben im Turn unsichtbar.** Bei `readOnly` wird
  der Store erst beim ersten Query verbunden; `prefetch` baute den Ausfall-Banner aber
  nur bei einem Fehler im Konstruktor. Eine fehlende oder kaputte DB lieferte `''`,
  `is_available()` blieb `True`. Jetzt nennt der Banner jede gefangene Ausnahme und
  hält das Token-Budget (R16-08: 183 → 160 Zeichen bei `prefetchTokens=40`).
- **R16-05 (P2): Ein `OverflowError` in `_load_settings` verwarf die restliche Config.**
  YAML `.inf`/`.nan` sind legal, `int(inf)` wirft `OverflowError`, das per-Key-`except`
  fing nur `TypeError`/`ValueError` — das äußere `except` brach die Optionsschleife ab.
  `readOnly` und `dbPath` blieben still auf Default. Jetzt fängt der Key `ArithmeticError`,
  das äußere `try` umfasst nur noch das Laden der Datei.
- **R16-04 (P2, Testsuite): Mutations-Kill-Quote 50 %.** 18 Mutanten, 9 überlebten:
  FTS-Delete-Trigger als No-op, `prune_superseded(0)`, `BEGIN IMMEDIATE` → `BEGIN`,
  Backup-Zeilenzahl, `read_only`-`makedirs`, beide `prune_session_fakten`-Guards.
  Sechs neue Tests schließen die Lücken.
- **R16-06 (P3): `forget_content()` hinterließ tote `superseded_by`-Verweise.**
  Zentraler Helfer `_raeume_tote_verweise()`, benutzt von `forget`, `prune_session_fakten`
  und `forget_content`.
- **R16-07 (P3): `replace_origins`-Reaktivierung ließ `skill` stehen.** Eine Zeile, die
  unter `skills/B` zurückkam, blieb auf `skill=A` und war über `search(skill=...)` sowie
  den prefetch-Filter nicht erreichbar. `skill` folgt jetzt dem Aufrufer — auch im
  `verschoben`-Zweig.
- **R16-09 (P3): `system_prompt_block` schwieg bei Diagnosefehler.** Der `stats()`-Fehler
  setzte `store=None`, danach griff `if not total: return ""`; der GESTOERT-Text war
  unerreichbar. Ein kaputter Index warnt jetzt im System-Prompt genau wie in `prefetch`.
- **R16-10 (P3): Kurzanfragen wurden als System-Block fehldiagnostiziert.** `'IP'`
  meldete „Anfrage bestand nur aus einem System-Block" (Ursache war `MIN_QUERY_CHARS`).
  Eigener Hinweis „Anfrage zu kurz".
- **R16-11 (P3): `args=None` und `forget` ohne `id`.** `None`/Liste/String als `args`
  lieferte `'NoneType' object has no attribute 'get'`; `forget {}` rief `forget(0)` auf
  und meldete `{"deleted": false}`. Jetzt Typ-Guard bzw. `{"error": "id fehlt"}`.
- **R16-12 (P3): `context` ohne Hinweis bei leerem Origin.** `neighbors()` steigt bei
  `origin=''` früh aus, `ist_sammeltopf('')` war `False` — die leere Liste las sich wie
  ein Dokumentende. Der Hinweis greift jetzt auch dort.
- **R16-13 (P3): `tools/wal_ursache.py`** ruft `fuser` mit `timeout=10` auf.
- **R16-14 (P3): Snippet-Default dreifach widersprüchlich** (DEFAULTS 250, Code-Fallback
  400, Schema-Text „default 400"). Fallbacks und Schema-Texte kommen jetzt aus `DEFAULTS`.
- **R16-15 (P3): `import_all` meldet tote Verweise nicht.** Die Hygiene-Zeile nennt jetzt
  `tote_verweise`, und `Store()` liegt innerhalb des `try` (Lock wird auch bei einem
  Konstruktorfehler freigegeben).

Bewusst offen (dokumentiert, nicht gefixt): `superseded_by` verlinkt bei ersatzlos
verschwundenen Chunks die nächste Zeile derselben Position (R16-16); eine Rollback-Fassung
(A→B→A) lässt B ohne Ablöse-Zeiger (R16-17); `Fts5MemoryProvider` erbt nicht von
`MemoryProvider`, daher fehlt `get_config_schema` für eine Setup-UI (R16-18).

Tests: 20 neue in `tests/test_runde16.py`. Angepasst: R14-06 (prüft jetzt den
Reaktivierungsfall ohne Konkurrenz — der alte Ablauf war genau R16-01),
`test_system_prompt_block_bei_store_fehler_leer` (erwartete die stumme Antwort),
`test_p3_importer_lock_fehler_ist_kein_skip` (patcht `_lock_pfad`). Volle Suite: 588 grün,
Coverage 95,59 %, `verify.sh` Exit 0.


## [0.1.40] — 2026-12-02

**Welle 2 aus Bug-Hunt Runde 15: P3/INFO-Paket.**

- **R15-03 (P3): `add()` reaktivierte Zeilen in geschlossenen Fassungen.** Bei einem
  Dokument-Origin gehört eine Zeile zu einer Fassung; die Reaktivierung machte sie neben
  der aktuellen Fassung gültig (gemessen: zwei gültige Fassungen, beide in `search`).
  `add()` reaktiviert jetzt nur noch Sammeltöpfe (`tool`, `memory-tool`, `session:*`,
  `delegation:*`, leerer Origin) — dort ist jeder Fakt eine eigene Zeile, A und B dürfen
  gleichzeitig gelten. Auf einem Dokument-Origin meldet `add()` „war schon da" (`None`);
  der Weg zurück ist `replace_origins`. R14-06 bleibt damit für seinen ursprünglichen
  Fall (Fakt im Sammeltopf) wirksam.
- **R15-04 (P3): Reaktivierung übernahm die alten Metadaten.** `scope`, `skill`, `source`
  und `position` blieben die der geschlossenen Zeile. Jetzt folgen sie dem Aufrufer
  (leere Werte überschreiben nichts, `created_at` bleibt). Zusatzbefund beim Testen:
  `_insert_rows` hatte ein `WHERE valid_until <> ''`, das jeden Metadaten-Update einer
  OFFENEN Zeile blockierte — nach dem Umsortieren einer Datei standen zwei Chunks auf
  derselben `position`, `neighbors()` lieferte die falsche Umgebung. Die Klausel ist weg
  (der Lauf ist die Wahrheit; `add()` bleibt über seinen eigenen Pfad idempotent).
- **R15-05 (P3): `prune_session_fakten` hinterließ tote Verweise.** Zeigte eine gültige
  Zeile per `superseded_by` auf eine gelöschte Sitzungszeile, blieb der Verweis stehen
  (`forget()` repariert das seit R14-P3). Der Lauf räumt jetzt alle toten Verweise und
  meldet sie als `tote_verweise`.
- **R15-06 (P3): `Store(":memory:", read_only=True)` griff ins Arbeitsverzeichnis.**
  `mode=ro` baute den URI mit `os.path.abspath()` — eine Datei namens `:memory:` im CWD
  wurde geöffnet (oder „unable to open database file"). Jetzt `ValueError`.
- **R15-07 (INFO): `tools/v11_diagnose.py`** schließt den Store in einem `finally`; vorher
  blieb die read-only-Verbindung offen, wenn schon `json.load` der Fragen scheiterte.
- **R15-08 (INFO): `verify.sh`** liest `hermes plugins list --json` statt die Rich-Tabelle
  zu grepen und **prüft** den Status: ist `fts5_memory` nicht `enabled`, ist das ein Defekt.

Tests: 11 neue in `tests/test_runde15_p3.py` plus der angepasste R14-06-Test
(`test_r15_03_add_reaktiviert_kein_dokument_origin`). Volle Suite: 568 grün, `verify.sh`
Exit 0. Live-Kopie: `prune` findet 0 abgelaufene Sitzungsfakten und 0 tote Verweise.


## [0.1.39] — 2026-12-02

**Welle 1 aus Bug-Hunt Runde 15: die zwei P2.**

- **R15-01 (P2): `readOnly` war über config.yaml nicht erreichbar.** `_load_settings`
  übernimmt nur Keys, die in `DEFAULTS` stehen (`if key not in cfg: continue`); `readOnly`
  stand dort nicht, `_store_instance()` las den Key aber
  (`bool(settings.get("readOnly"))` → immer `False`). Ein `memory.fts5Memory.readOnly: true`
  wurde still ignoriert, obwohl 0.1.36 „`provider` kennt `readOnly`" versprach. Jetzt mit
  Default `False` in `DEFAULTS`; die Typkonvertierung liest auch `"false"`/`"no"` als `False`.
  Damit ist der read-only-Pfad (`mode=ro`, keine Schema-Init, kein WAL-Besitz-Check)
  tatsächlich nutzbar — `add`/`forget` antworten dann ehrlich mit
  „attempt to write a readonly database".
- **R15-02 (P2): `stats()` meldete 15 Skills, auch wenn 174 existierten.** `by_skill` und
  `by_scope` sind auf 15 gekappt (Budget), aber die Gesamtzahl stand nirgends daneben — nur
  `by_source` hatte seit 0.1.38 ein `sources`-Feld. `verify.sh` druckte
  `len(stats['by_skill'])` als Bestand, ein halb importierter Baum sah wie ein vollständiger
  aus. Neu: `skills_gesamt` und `scopes_gesamt` (gleiche Basis wie die Listen:
  `valid_until=''`, leere Werte zählen nicht). `verify.sh` zeigt beide Gesamtzahlen und
  nennt die Zeilenzahl für `scope='references'` getrennt.

Live gemessen auf einer Kopie (`live_kopie.db`): 174 Skills, 210 Scopes, `stats`-JSON
1.175 Zeichen — die zwei Felder kosten 21 Zeichen, das Tool-Budget bleibt.

Tests: 10 neue in `tests/test_runde15_config_stats.py` (DEFAULTS-Key, Config-Lesen inkl.
String-Bools, readOnly-Provider schreibt nicht, Gesamtzahlen mit geschlossenen Fassungen,
leere Werte, Tool-Budget, verify.sh-Format).


## [0.1.38] — 2026-12-02

**Welle 3 aus Bug-Hunt Runde 14: Tool-Semantik, P3-Paket und Datenhygiene.**

- **R14-08 (P2): `context` lieferte fremde Fakten als Nachbarn.** `neighbors()` matchte nur
  `origin`; die Sammeltöpfe `tool`/`memory-tool`/`session:`/`delegation:` sammeln aber
  beliebige Fakten. Gemessen: ein Infra-Fakt bekam Shop- und Cron-Fakten als „Nachbarn".
  Jetzt liefert ein Sammeltopf `neighbors: []` **plus** `note`, damit das nicht als
  „Dokumentende" missverstanden wird. Echte Dokumente (skills/references) sind unberuehrt.
  Wirkung live: 121 von 24.411 Zeilen (0,5 %).
- **R14-09 (P2): `konflikt_inventur` zählte geschlossene Fassungen mit.** Der Filter fehlte
  an vier Stellen (Zeilenliste, `duplikate_hash`, `by_source`, `session_origins`), nicht
  nur an einer; `entries` ist jetzt die Zahl der gültigen Zeilen, `sources` die der Quellen.
- **P3-Paket:**
  - `max_chars=50` wurde von der Untergrenze 200 auf 200 hochgezogen — eine ausdrückliche
    Angabe gilt jetzt (Deckel bleibt `toolMaxChars`).
  - `snippetChars: 0` (= voller Chunk) wurde durch `or 400` zu 400.
  - `chars` bedeutete in `search` Inhaltszeichen, in `list` Budgetverbrauch inkl. Rahmen;
    jetzt in beiden die Inhaltslänge.
  - `stats.by_source` ohne LIMIT schrieb 7.463 Zeichen (400 Quellen) — jetzt LIMIT 25
    plus `sources` als Gesamtzahl.
  - `neighbors()` einer geschlossenen Fassung war immer leer (Filter fest auf `''`); jetzt
    die Chunks desselben Laufs (gleicher `valid_until`-Stempel).
  - `forget()` liess `superseded_by`-Zeiger auf die gelöschte id stehen.
  - Importer meldete ein Rechteproblem beim `open()` der Lock-Datei als „Import läuft";
    `open` (exit 1) und `flock` (exit 2 bei BlockingIOError) sind getrennt.
  - Unbekannter Tool-Name legte erst den Store an und meldete dessen Fehler; der Name wird
    jetzt vorher geprüft.
- **Datenhygiene:** `session:`/`delegation:`-Fakten laufen nach **90 Tagen** ab
  (`prune_session_fakten`, läuft im Importer-Lauf; Entscheidung 02.12.2026). Importierte
  Dokumente haben kein Ablaufdatum. Die Altlast `meta._probe` (kein Setzer im Code) fällt mit weg.

Gemessen auf einer Kopie der Produktions-DB: 24.411 gültige Zeilen, davon 85 in
Sitzungs-Origins (0,35 %) — die Retention greift heute bei keiner Zeile.


## [0.1.37] — 2026-12-02

**Welle 2 aus Bug-Hunt Runde 14: der Origin ist die Einheit, nicht die Quelle.**

- **R14-06 (P2): Ein Fakt gegen eine geschlossene Zeile verschwand ohne Signal.**
  `add`/`add_many` nutzten `INSERT OR IGNORE`; belegte `UNIQUE(hash, origin)` eine
  Zeile mit `valid_until<>''`, wurde der Insert verschluckt: `add()` gab `None`
  („war schon da"), `add_many()` 0, der Fakt blieb aus `search`/`list_recent`/`neighbors`
  dauerhaft draussen. Jetzt reaktiviert `ON CONFLICT(hash, origin) DO UPDATE … WHERE
  valid_until<>''` die Zeile; `add()` liefert ihre id per `RETURNING`. Eine offene Zeile
  bleibt unberuehrt — `add()` ist weiterhin idempotent.
- **R14-05 (P2): `replace_origins` bildete den Bestand nach Quelle.** Die Identitaet ist
  aber `UNIQUE(hash, origin)` und quellenlos: eine Zeile desselben Origins aus einer
  anderen Quelle wurde nie geschlossen (zweite gueltige Fassung, beide von `search`
  geliefert) und nie reaktiviert (dauerhaft unauffindbar). Jetzt ohne Quellenfilter;
  `source` ist nur noch eine Eigenschaft neuer Zeilen.
- **R14-07 (P2): Quellenfilter machte Zeilen unsterblich.** Er stand an ZWEI Stellen in
  `purge_missing_origins` — Kandidatenliste und `DELETE`. Beide sind weg; die Sicherheit
  kommt aus `_origin_pfad()` (`tool`, `memory-tool`, `session:…`, absolute Pfade → None).

Wirkung auf den Live-Daten: null. Gemessen auf einer Kopie der Produktions-DB (24.411
gueltige Zeilen): kein einziger Origin mit gemischten Quellen ausser `tool` (geschuetzt),
keine Zeile mit einer Quelle ausserhalb der alten Fuenfer-Liste. Beide Fixes greifen
ausschliesslich praeventiv; die 33 `session:`-Origins bleiben unberuehrt.


## [0.1.36] — 2026-12-02

**Welle 1 aus Bug-Hunt Runde 14: WAL-Schutz und ehrliche Exit-Codes.**

- **R14-01 (P1): Der WAL-Schutz war im Normalfall wirkungslos.** `_wal_besitz_pruefen()`
  stieg bei `erwartet is None` aus — und `None` ist bei jeder frisch geoeffneten DB der
  Ausgangszustand, weil die `-wal` beim ersten `_connect()` noch nicht existiert. Den
  Stempel setzte danach nur `add()`. Gemessen: nach einem WAL-Verlust machten `set_meta`,
  `log_query`, `forget_content` und `forget` die DB fuer fremde Prozesse unlesbar
  (`disk I/O error`) und meldeten dabei „ok". Jetzt adoptiert die Pruefung eine neu
  entstandene WAL, und `_heilt_io_fehler` setzt den Stempel zentral nach jedem
  erfolgreichen Lauf — ein Ort fuer alle neun Pfade. Gegenprobe: 4/4 kaputt -> 10/10 lesbar.
- **R14-02 (P1): `verify.sh` endete immer mit Exit 0.** `set -uo pipefail` ohne `-e` und
  ein `echo` als letzte Anweisung: „FEHLT: DB" plus ein Traceback in Abschnitt 3 galten
  als Erfolg. Jetzt zaehlt ein `fehler`-Zaehler jede Abweichung, das Skript endet mit 1.
- **R14-03 (P2): Abschnitt 3 fiel ohne Kopie auf die Produktions-DB zurueck.** Jetzt ist
  `FTS5_VERIFY_DB` Pflicht; scheitert die Kopie, bricht der Lauf mit 2 ab, statt
  `create_provider({})` gegen `DEFAULTS["dbPath"]` laufen zu lassen.
- **R14-04/10/14 (P2): Lesende Werkzeuge oeffneten die Produktions-DB read-write.**
  `Store(..., read_only=True)` ist neu: `mode=ro`, keine Schema-Init, keine Migration,
  kein Stempel, kein WAL-Besitz-Check. `wal_ursache.py` (Docstring behauptete „die Live-DB
  wird nie angefasst"), `gate_messung.py` (zweite Verbindung blieb offen), `v11_diagnose.py`
  (Store nie geschlossen) und `miss_report.py` nutzen ihn jetzt; `provider` kennt
  `readOnly`.
- **R14-11/12/13 (P2): Betriebsskripte meldeten falsches Gruen.**
  `restart-and-verify.sh` prueft `PROBLEM=` und fehlende `id=` (vorher nur `tail -3`),
  `fts5_reindex.py` endet bei kaputtem Index ohne erfolgreichen Rebuild mit 1, das
  Coverage-Gate im Pre-Commit blockiert statt zu warnen.

Tests: 38 neue (`test_runde14_wal.py`, `test_werkzeuge_ro.py`, `test_betrieb_exitcodes.py`);
`test_wal_besitz_ohne_vorherigen_schreibvorgang` beschreibt jetzt die neue Semantik.


## [0.1.35] — 2026-12-02

**Diagnose: `tools/wal_ursache.py --labor` misst wieder den Auslöser.**

Seit 0.1.33 heilt der Halter den WAL-Verlust beim naechsten `_connect()`. Das Labor
wertete „kein `disk I/O error` beim Halter" als „Kandidat widerlegt" — und widerlegte
damit jeden Kandidaten, auch `wal_datei_unlink`. Es misst jetzt den **WAL-Inode vor/nach**
dem Kandidaten (geloescht/ersetzt) und protokolliert den Halter-Fehler nur noch als Folge.

Ergebnis: `wal_datei_unlink` bestaetigt (Inode -> None), die uebrigen Kandidaten sauber
widerlegt. Die Grenze steht im Docstring: Ein AKTIVER Halter verhindert das Loeschen beim
Schliessen — `connect_close` wirkt live nur, wenn die WAL-Verbindung des Halters schon tot
ist (R13-09, 02.12.2026).

**Tooling:** `pytest-cov` 7.1.0 in der Hermes-venv nachgezogen. Das Plan-Review-Gate kann
die Coverage damit selbst messen, ohne Umweg ueber `/usr/bin/python3`.


## [0.1.34] — 2026-12-02

**R13-09 (P1, live aufgetreten): ein zweiter Store auf der Live-DB macht den laufenden
Gateway blind.**

Beim Abschluss von 0.1.33 fiel der Memory-Provider im laufenden Hermes-Gateway aus:
`fts5_memory_search`, `_stats` und `_list` lieferten `disk I/O error`, der Suchindex-Block
meldete „SUCHINDEX-FEHLER". Die Datei selbst war gesund (`integrity_check` ok, 24.569
Zeilen, neue Verbindungen lasen und suchten normal).

Ursache: SQLite löscht die `-wal` beim Schließen der letzten Verbindung. Ein kurzlebiger
Zweitprozess (Test, `verify.sh`, Sonde) öffnet die Live-Datei, schließt sie — und der
Gateway behält Handles auf den gelöschten Inode. `wal_watch.log` zeigt das Muster
minutengenau (`DELETE memory.db-wal`, „niemand hält sie offen", während PID 3423821 die
DB offen hielt). 0.1.33 erkennt den Inode-Wechsel und heilt beim nächsten `_connect()` —
im Prozess von 0.1.32 griff das nicht, nur ein Neustart half.

**Fix (zwei Stellen):**
- `Store.__init__` verweigert unter pytest den Default-Pfad. Kein Test kann die
  Produktions-DB mehr öffnen; tmp_path und `:memory:` bleiben erlaubt.
- `verify.sh` arbeitet auf einer Kopie (`sqlite3.backup`, Quelle read-only) und reicht
  sie per `FTS5_VERIFY_DB` an Abschnitt 3 weiter. Vorher öffnete es die Live-DB zweimal
  (Store + `create_provider`).

**Messung:** `verify.sh` erzeugt im `wal_watch`-Log danach nur noch lesende
`-shm`-Zugriffe, kein `DELETE` auf `-wal`. Suite grün, Guard-Test deckt den
pytest-Fall ab.

**Betrieb:** Der laufende Gateway muss neu starten, um 0.1.33/0.1.34 zu laden —
bis dahin bleibt die bestehende tote Verbindung bestehen.


## [0.1.33] — 2026-12-02

**Bug-Hunt Runde 13: alle acht Befunde behoben.**

### 🔴 P1 — Acht Schreibpfade prüften den WAL-Besitz nicht

Der Eintrag zu 0.1.28 versprach `_wal_besitz_pruefen()` „vor jedem Schreibvorgang". Im Code
stand genau **ein** Aufruf: in `add()`. Verschwand die `-wal` unter dem Prozess (Restore,
fremder Checkpoint), schrieben die übrigen Pfade in den gelöschten Inode — das Commit
gelang. `forget_content` (DELETE auf `entries`, FTS-Trigger) meldete dabei Erfolg und
hinterließ eine DB, in der jede **neue** Verbindung `disk I/O error` bekam (gemessen 2/2,
`tests/test_runde13.py`). Cron-Importer, `verify.sh` und `hermes doctor` wären blind gewesen.

**Fix:** Die Prüfung sitzt jetzt in `_connect()`, also vor jedem Zugriff, und merkt sich
nach dem Aufbau den Inode der eigenen WAL. Alle Schreibpfade erben sie damit — ein neuer
Pfad kann sie nicht mehr vergessen.

### 🟠 P2 — `add` und `list` lasen `skill`, das Schema kannte es nicht

Ein Fakt ließ sich per Tool keinem Skill zuordnen. `scope` ist kein Ersatz: der
`skill`-Filter der Suche schließt `references` ein, `scope` filtert exakt. `skill` steht
jetzt in beiden Schemas; der Handler-Code dafür war bereits vorhanden.

### 🟠 P2 — `search` mit `query: null` suchte nach dem Wort „None"

`str(None)` lieferte zwei echte Treffer. Die Typprüfung, die bei `content` längst existiert,
fehlte hier. Eine leere Anfrage meldet jetzt „query ist leer" statt „System-Block".

### 🟡 P3 — vier weitere

- `stats.by_scope` zählt keine geschlossenen Fassungen mehr (live: `references` 17.444
  statt 17.367; `by_source`/`by_skill` filterten längst).
- Fehlertexte nennen den Parameter (`limit muss eine ganze Zahl sein`) statt Python-Interna
  (`invalid literal for int() with base 10`).
- `replace_origins`: `seen`-Zweig und leeres Mapping supersedieren jetzt auch
  `source='manual'`-Zeilen. Vorher blieben sie gültig und lieferten Fakten einer
  geschrumpften Datei weiter — dieselbe Klasse wie der 0.1.31-P1, zwei Pfade weiter.
- `limit=0` heißt Default (nicht 1), `snippet<0` wirkt wie `0` (voller Chunk),
  `add` mit leerem Content meldet `reason: "empty"` statt eines falschen „Duplikat".

### Messung

`tests/test_runde13.py` (23 Tests): alle acht Schreibpfade nach WAL-Verlust mit
Fremdzugriff auf die Datei, Schema-Deklaration und `skill`-Filter, `query`-Typen,
Grenzargumente, `by_scope`, `seen` und leeres Mapping. Suite und Ruff grün,
Coverage-Gate ≥ 90 %.


## [0.1.32] — 2026-12-02

**Die drei verbliebenen P3 aus Runde 12.**

### Origins mit nur geschlossenen Zeilen wurden nie geräumt

Die Kandidatenliste für `purge_missing_origins` kam aus `SELECT DISTINCT origin …
AND valid_until=''`. Ein Origin, dessen Datei geschrumpft ist (alle Chunks geschlossen),
hat keine gültige Zeile mehr — er war damit **unsichtbar** und konnte nie geprüft werden.

**Fix:** Kandidaten sind jetzt alle Origins; `MAX(valid_until='')` entscheidet nur noch
über die Anteilsprüfung, nicht über die Kandidatur.

Dabei fiel ein zweiter Fall derselben Klasse auf: beide Filter kannten `source='manual'`
nicht — und das ist die **Vorgabe** von `_rows_for`/`add()`. Ein so gespeicherter Origin
war für `purge` ebenfalls unsichtbar. Jetzt in beiden Queries enthalten.

### `prune_superseded` ohne DST-Puffer

Zeitstempel sind Lokalzeit (`time.strftime` ohne `gmtime`, wie überall im Store). Lokale
ISO-Strings sind über eine Zeitumstellung **nicht monoton**: zweimal „02:30" liegen eine
Stunde auseinander. Die Grenze liegt jetzt eine Stunde früher (`- 3600`).

Die Richtung ist der Punkt: Eine *spätere* Grenze würde Fassungen löschen, die noch
innerhalb von `max_days` liegen — bei 90 Tagen ist eine Stunde Mehrbestand irrelevant,
eine Stunde zu früh gelöscht ist Datenverlust. Mein erster Anlauf hatte `+ 3600` und
damit genau den falschen Weg; der Test mit einer 24,5 h alten Fassung hat es gezeigt.

### `log_query` konnte den Turn-Pfad beenden

Die Methode trug `@_heilt_io_fehler`, warf aber weiter, wenn das Schreiben scheiterte
(fehlende `query_log`-Tabelle in einer alten DB, `database is locked` nach dem Retry).
Ein Logeintrag ist nie wichtiger als die Suche: jetzt internes `try/except` und kein
Dekorator — der Retry hätte den Fehler nur ein zweites Mal geworfen.

### Messung

Neue Datei `tests/test_runde12.py` (5 Tests): geschlossene Origins werden geräumt,
vorhandene verschont, DST-Grenzfall hält, Log-Pfad wirft nicht und schreibt im
gesunden Zustand. Suite grün, ruff clean.


## [0.1.31] — 2026-12-02

**Bug-Hunt Runde 12: Integrität, Diagnose, Gedächtnis-Konsistenz.**

### 🔴 P1 — `replace_origins` schloss seinen eigenen Bestand nicht

`_rows_for` schreibt ohne Angabe `source="manual"`. Der Bestands-SELECT kannte aber nur
`source IN ('memory','user','skill','reference')` — er sah solche Zeilen **nie** und legte
bei jedem Aufruf eine zweite gültige Fassung an. Das war **kein** Race, sondern Logik:
es passierte auch bei streng sequenziellen Läufen.

**Fix:** Die Quellen kommen jetzt aus den Zeilen, die dieser Lauf schreibt
(`{row[1] for row in rows}`), mit der alten Liste als Rückfall für leere Fassungen.
Zusätzlich `BEGIN IMMEDIATE` statt der impliziten DEFERRED-Transaktion, damit zwei
Prozesse sich serialisieren (`conn.in_transaction` wird vorher committet).

Gemessen vorher/nachher, zwei Prozesse gleichzeitig auf demselben Origin:

    vorher:  3/3 Läufe → 2 gültige Fassungen (FASSUNG-B + FASSUNG-C)
    nachher: 3/3 Läufe → genau 1 gültige Fassung

### 🟠 P2 — `stats.by_skill` zählte geschlossene Fassungen mit

24.401 statt 24.241 gültige Einträge. `by_source` filterte längst `valid_until=''`,
`by_skill` nicht. Jetzt konsistent.

### 🟠 P2 — `doctor()` meldete zu viele FDs

Der Filter verglich Basenames per Teilstring: `"memory.db" in "memory.db.bak-migr-…"`
ist wahr, also zählten offene Backup-Handles als DB-Verbindungen (gemessen: 6 gemeldet,
3 real). Jetzt exakter Vergleich auf `db`, `db-wal`, `db-shm` — nicht mehr, nicht weniger.

### 🟠 P2 — `replace` mit abweichender Formatierung ließ beide Fassungen stehen

`forget_content` verglich nur den Hash. Passte `previous_content` nicht byte-genau
(Whitespace, Zeilenumbruch), blieb der alte Eintrag stehen und die neue Fassung kam daneben
— das Gedächtnis lieferte zwei widersprechende „exakte Fakten", sichtbar nur im Debug-Log.

**Fix:** Fallback über den whitespace-normalisierten Inhalt, begrenzt über die Länge
(±24 Zeichen) und den Origin. Gelöscht wird nur bei **genau einem** Kandidaten; bei
mehreren wäre die Wahl geraten, dann bleibt alles stehen.

### Messung

Suite grün, ruff clean. Race-Nachweis: 3/3 genau eine gültige Fassung.


## [0.1.30] — 2026-12-02

**Bug-Hunt Runde 11: die drei offenen P1 aus Runde 10 behoben.**

### 🟠 Der Retry auf `search()` war toter Code

`_run_match` fängt `sqlite3.DatabaseError` (Oberklasse von `OperationalError`), setzt
`last_error` und gibt `[]` zurück. Der `_heilt_io_fehler`-Dekorator auf `search()` sah
deshalb **nie** eine Ausnahme: gemessen 2/2 Suchen mit `disk I/O error`, **0 Reconnects**.
Ein einziges `list_recent` heilte dagegen sofort.

**Fix:** `_run_match` lässt IO-Fehler jetzt durch (`_ist_io_fehler`). Kaputte FTS-Queries
und Indexbefunde werden weiterhin abgefangen und als `last_error` gemeldet — nur echte
Verbindungsprobleme erreichen den Retry.

### 🟠 Neun Pfade hatten gar keine Heilung

`add_many`, `replace_origins`, `forget`, `forget_origin`, `forget_content`, `neighbors`,
`log_query`, `get`, `set_meta` warfen rohes `OperationalError`; der importer brach damit
beim Reindex ab. Alle neun tragen jetzt `@_heilt_io_fehler` (13 Pfade insgesamt).
Struktur-Gate im Test: `test_io_retry_ist_auf_allen_pfaden_gesetzt` prüft über
`__wrapped__`, dass keiner ohne Dekorator bleibt.

### 🟠 Zwei gleichzeitige Reindexe erzeugten zwei gültige Fassungen

`replace_origins` liest den Bestand in einer DEFERRED-Transaktion, `importer.main()` nahm
keinen Lock (nur der Cron tat das). Zwei Prozesse sahen denselben Stand und schrieben
danach — `search("FASSUNG B")` lieferte **2 Treffer**.

**Fix:** `importer.main()` nimmt jetzt denselben flock wie der Cron
(`~/.hermes/fts5_memory/.reindex.lock`). Gemessen: zweiter Lauf während des Laufs →
`SKIP: anderer Import/Reindex laeuft bereits`, **exit 2**; nach Freigabe **exit 0**.
Der Lock wird im `finally` freigegeben.

### Messung

Suite grün, ruff clean. Live-Import auf DB-Kopie: 24.309 Einträge, 0 verwaist.


## [0.1.29] — 2026-12-01

**Bug-Hunt Runde 10: drei Fehler in den eigenen 0.1.24–0.1.28 behoben.**

### 🔴 P0 — `_verbindung_verwerfen()` tötete den Prozess

0.1.26 schloss hier alle Verbindungen **aller** Threads. Griff der Verwerfer eine
Verbindung ab, mit der ein anderer Thread mitten in `execute()` stand, beendete CPython
den Prozess mit SIGSEGV. Gemessen: **3/3 und 5/5 Läufe exit 139**, faulthandler zeigte
`add` und `_conn_usable`. Der Docstring versprach „einen ProgrammingError" — es gab
keinen. Die Regression war eindeutig 0.1.26 (0.1.25 schloss nur den eigenen Handle).

**Fix:** Verwerfen ist jetzt kooperativ. `_verbindung_verwerfen()` erhöht eine Generation
und schließt nur die eigene Verbindung; jeder Thread erkennt beim nächsten `_connect()`,
dass seine Generation veraltet ist, und erneuert seine eigene. Gleiches Ergebnis, ohne
Zugriff auf fremde Objekte.
Nachher: `tests/stress_verwerfen.py` 3/3 exit 0, **5,5 Mio Verwerfen-Aufrufe** ohne eine
einzige Exception.

### 🟠 P1 — Migrationssicherung war wertlos

Die Sicherung wurde direkt unter dem offiziellen Namen angelegt. Brach der Lauf ab, blieb
eine **0-Byte-Datei**, die bei der Rotation eine intakte ältere verdrängte (Rotation
sortierte nach Namen). Im Live-Verzeichnis lagen **fünf `.bak-migr`-Dateien, alle 0 Bytes**
— es gab keine brauchbare Sicherung.

**Fix:** Sicherung in eine Temp-Datei, danach `integrity_check` + Zeilenzahl-Vergleich,
erst dann `os.replace()` (atomar). Bei Fehler: Temp löschen, `RuntimeError` — es entsteht
nie eine halbe Datei unter dem offiziellen Namen. Rotation sortiert nach **mtime** und
löscht 0-Byte-Reste, statt sie als Sicherung zu zählen.

### 🟠 P1 — V11 machte „Wo liegt der Port?" zur Pfad-Frage

`_PATH_Q` (Ortsverben) stand vor `_PORT_Q`, also wurde aus „Wo liegt der Port von X?" der
Typ `pfad` und der Anker suchte Dateinamen statt Portnummern. Der Subagent maß 80 % statt
100 % auf der Port-Familie.

**Fix:** Zwei Muster — explizite Pfad-**Nomen** („Pfad", „Verzeichnis", „in welcher
Datei") vor `port`, das bloße Ortsverb dahinter. Bench: **91,1 % gehalten, ports 10/10**.

### 🟡 P2 — Snippet-Deckel `[:8]` warf die Antwort weg

Bei vielen Ankern (Port-Tabelle mit 20 Zeilen) nahm `_snippet` die ersten acht Positionen
und **ersetzte** die Term-Positionen. Die Antwort fiel aus dem Fenster (betraf 725 Chunks
mit >8 Zahlen-Ankern).

**Fix:** Bei ≤8 Ankern ersetzen (gemessen besser als mergen), bei mehr Ankern Term- und
Ankerpositionen vereinigen.

### Offen (Runde 11)

`_heilt_io_fehler` auf `search()` ist toter Code (`_run_match` fängt den Fehler und gibt
`[]` zurück); neun Schreib-/Lesepfade haben gar keine Heilung (`add_many`,
`replace_origins`, `forget*`, `neighbors`, `log_query`, `get`, `set_meta`);
zwei gleichzeitige Reindexe können zwei gültige Fassungen derselben Datei erzeugen
(`replace_origins` ohne `BEGIN IMMEDIATE`, `importer.main()` ohne flock).


## [0.1.28] — 2026-12-01

**Besitzverlust an der WAL wird erkannt, bevor SQLite den Fehler wirft.**

### Anlass (belegt durch Wachhund-Log)

Nach dem Ausfall hielt der Gateway 7 gültige Handles auf `memory.db`, aber 5 auf
**gelöschten** alten `-wal`-Inodes. Die aktuelle WAL gehörte ihm nicht mehr — deshalb
durfte jeder andere Prozess (Skript, Bench, Cron) sie beim Schließen löschen. Das
Wachhund-Log zeigt die DELETEs im 60–75-Sekunden-Takt, jeweils mit „niemand hält sie
offen" (`lsof` geprüft, die Meldung stimmte). Lesen lief weiter, Schreiben scheiterte.

### Neu

- `_wal_besitz_pruefen()` vor jedem Schreibvorgang: Der Store merkt sich nach dem letzten
  erfolgreichen `add()` den Inode der WAL (~10 µs pro Prüfung). Weicht er ab, ist der
  Besitz verloren → alle Verbindungen verwerfen und frisch öffnen, **bevor** SQLite
  `disk I/O error` wirft.
- **Grenze, im Test beobachtet:** Das Dateisystem kann denselben Inode für die neu
  angelegte WAL wiederverwenden. Der Vergleich ist eine Heuristik, keine Garantie; zweite
  Linie bleibt der IO-Retry aus 0.1.24/0.1.26. Beides zusammen ist robuster als jedes
  allein.

### Tests

Zwei Fälle in `tests/test_io_retry.py`: Besitzverlust wird vor dem Fehler erkannt und der
Schreibvorgang gelingt; ohne vorherigen Schreibvorgang wird nichts geprüft (der erste
setzt den Inode).


## [0.1.27] — 2026-12-01

**Diagnose in den Prozess geholt: `fts5_memory_doctor` + optionaler Trace.**

### Warum

Die Fehlersuche am 01.12. lief von außen — `/proc/<pid>/fd` zeigte tote Handles, aber
nicht, zu welcher Verbindung sie gehören. Der Versuch, sie über `/proc/<pid>/task/<tid>/fd`
zuzuordnen, war wertlos: Linux-Threads teilen den FD-Tisch, jede TID zeigt dieselben 14
Deskriptoren. Von innen sieht man mehr als von außen.

### Neu

- `Store.doctor()` und Tool `fts5_memory_doctor`: meldet registrierte Verbindungen,
  Thread-Zahl, Handles auf `memory.db*`, **tote** Handles (`(deleted)`) mit Pfad,
  WAL-Vorhandensein und WAL-Inode, `last_error`. Läuft im aufrufenden Prozess — also
  genau dort, wo der Fehler sitzt.
- Trace per `FTS5_MEMORY_TRACE=1`: jede Verbindung (open) und jedes Verwerfen landet mit
  Thread-Name, Anzahl und WAL-Inode im Log. Ohne die Variable kostet es nichts.
  Zweck: Beim nächsten Ausfall steht die Reihenfolge im Log, statt sie aus `/proc` zu raten.
- Gemessen und dokumentiert: `wal_ursache.py --inventur` zeigt, dass **nur der Gateway**
  die DB hält (7 Handles, 4 auf toter WAL) — die Annahme „ein Cron-Skript löscht die WAL"
  ist damit widerlegt.

### Tests

`tests/test_doctor.py` (4 Fälle): gesunder Zustand (kein toter Handle, WAL-Inode stimmt),
Zustand nach dem Verwerfen, fehlende WAL-Datei, Erkennen einer entfernten WAL.

## [0.1.26] — 2026-12-01

**Die Heilung aus 0.1.24 heilte nicht: ein toter Handle vergiftet den ganzen Prozess.**

### Was am 01.12. gemessen wurde

Nach dem Neustart lief der Store normal, dann kam `disk I/O error` zurück. Das Log zeigte,
dass der Retry aus 0.1.24 **lief** (`Verbindung verworfen, neuer Versuch (add)`) — und der
zweite Versuch scheiterte genauso. `/proc/<pid>/fd` des Gateways:

    fd 188  memory.db-wal (deleted)      fd 203  memory.db-wal (deleted)
    fd 197  memory.db-shm (deleted)      fd 211  memory.db-wal (deleted)
                                         fd 224  memory.db-wal (deleted)

Fünf tote Handles in fünf Threads. `_verbindung_verwerfen()` hatte nur den Handle des
aufrufenden Threads geschlossen — die übrigen vier hielten die gelöschte `-shm` weiter
offen. SQLite kann die Shared-Memory-Datei dann nicht neu aufbauen, und **jede** frische
Verbindung desselben Prozesses liefert erneut `disk I/O error`. Der Retry war richtig,
aber unvollständig: Er heilte einen Thread statt den Prozess.

### Behoben

- `_verbindung_verwerfen()` schließt jetzt **alle** Verbindungen des Stores über die
  vorhandene Registry (`_all_conns`/`_conn_owner`, unter `_conn_lock`) und leert sie.
- Bewusster Trade-off: Arbeitet ein anderer Thread gerade mit seiner Verbindung, bekommt
  er einen `ProgrammingError`. Ohne den harten Schnitt bleibt der Prozess dauerhaft blind —
  ein Fehler in einem Thread ist das kleinere Übel.
- `_connect()` ersetzt weiterhin geschlossene Thread-Verbindungen selbst (`_conn_usable`),
  damit der nächste Zugriff eines betroffenen Threads sofort funktioniert.
- Test `test_verwerfen_schliesst_alle_verbindungen`: zwei Thread-Verbindungen, nach dem
  Verwerfen ist die Registry leer und die fremde Verbindung wirklich zu (`ProgrammingError`).

### Lehre

Ein Prozess ist die Einheit, nicht der Thread. Solange irgendwo im Prozess ein Handle auf
eine gelöschte WAL-Datei zeigt, ist der gesamte Store unbrauchbar — auch für Verbindungen,
die nie mit der kaputten Datei zu tun hatten.

## [0.1.25] — 2026-12-01

**V11: Der Antworttyp lenkt das Snippet-Fenster. Recall 86,7 % → 91,1 % (39 → 41 von 45).**

### Diagnose statt Vermutung

`tools/v11_diagnose.py` misst je Frage drei Dinge: Rang des erwarteten Treffers im
Volltext (limit 200), ob der Term im gekürzten Snippet liegt, und die Term-Abdeckung.
Ergebnis für die sechs stabilen Misses:

| Frage | Rang | Ursache |
|-------|------|---------|
| U03 | **1** | Term an Position 47, Fenster sprang zu „Modell ist Reasoning-Modell" weiter hinten |
| C01 | 4 | `.hermes/.env` an Position 345 — außerhalb des 250er-Fensters |
| F10 | 5 | einen Platz zu weit |
| K03 | 9 | Antwortwort („niemals") an Position 478 |
| U08 | 30 | Ranking: zwei `email-processor.service`-Chunks vor `dovecot.service` |
| K07 | — | „2 Minuten" in keinem der Top-200-Chunks: Fragewort existiert im Text nicht |

Zwei Fragen waren also **auf Rang 1 bzw. 4** und wurden trotzdem nicht beantwortet — das
Problem war nie die Suche, sondern der Ausschnitt.

### Behoben

- `answer_type()` kennt jetzt `pfad` („Wo liegt …", „In welcher Datei …") und prüft
  `unit` vor `pfad` vor `port`.
- `_snippet(..., anchor_re=)`: Die Antwortform (`\.service`, Pfad, Zahl) **schränkt die
  Kandidaten-Positionen ein**, der Term-Score wählt darunter. Blind das erste Match zu
  nehmen kostete F07 und U04 (gemessen) — deshalb einschränken, nicht ersetzen.
- `prefer_answer_type()` sortiert auch `pfad`-Treffer nach vorn.
- `term_seltenheit()` + `snippetAnchor: "seltenheit"`: Gewichtung nach Seltenheit im
  Kandidaten-Set, standardmäßig aus (`coverage`). Allein gemessen: **keine Änderung**
  (86,7 % → 86,7 %), weil die Kandidaten thematisch homogen sind — Gewichte 0,125–0,333.
  Bleibt als Option, nicht als Default.

### Messung

    39/45  86,7 %  vorher
    41/45  91,1 %  nachher   (+4,4 pp, +2 Fragen)
    Rauschen: 15/15 Kombinationen >= 86 %, 4 Negativkontrollen grün
    Suite grün, ruff clean

Die Historie „Datei-Regel kostet 2 Fragen" (0.1.6) ist damit überholt: sie war ohne
Fenster-Anker richtig, mit Anker ist sie ein Gewinn. Der Test trägt jetzt den Grund.

### Offen (0.1.26)

F10 (Rang 5), U08 (Rang 30), K03 (Rang 9), K07 (Fragewort fehlt im Text) — alle vier
brauchen einen Ranking-Hebel, keinen Fenster-Hebel.

## [0.1.24] — 2026-12-01

**Selbstheilung bei `disk I/O error`: der Store verwirft die Verbindung und versucht es genau einmal neu.**

### Anlass

Beim Restore am 30.11. wurde `memory.db-shm` gelöscht, während Prozesse sie offen hatten.
Danach lieferte **jeder** Zugriff dieses Prozesses `disk I/O error` — auch reine SELECTs
(`stats`), nicht nur MATCH-Queries. Die Datei selbst war vollständig gesund: ein frischer
Prozess las und schrieb normal, `integrity_check` war `ok`. Nachgewiesen über
`/proc/<pid>/fd` → `memory.db-shm (deleted)`: die Verbindung zeigte auf einen toten Inode
und blieb es, bis zum Prozess-Neustart.

### Behoben

- `_heilt_io_fehler`-Dekorator auf `add`, `search`, `list_recent`, `stats`: bei
  `OperationalError` mit `disk I/O` wird die thread-lokale Verbindung geschlossen
  (`_verbindung_verwerfen`) und der Aufruf **einmal** wiederholt.
- **Kein Loop:** wirft der zweite Versuch erneut, propagiert der Fehler.
- **Keine Verschleierung:** `database disk image is malformed`, `no such table` und alles
  andere werden NICHT wiederholt — echte Korruption bleibt ein Alarm, nur ein
  Verbindungsproblem wird geheilt. `_ist_io_fehler()` prüft Typ und Text.

### Was das gekostet hat

Der Zustand war selbstheilbar, wir haben es nur nicht versucht: ein Reconnect hätte den
Ausfall sofort beendet. Stattdessen blieb der Store bis zum Neustart blind — bei einem
Agenten, dessen Gedächtnis davon abhängt, ist das der teuerste denkbare Zustand.

### Tests

`tests/test_io_retry.py` (6 Fälle): IO erkannt / Korruption nicht, Heilung beim zweiten
Versuch mit genau einem verworfenen Handle, kein Loop beim zweiten IO-Fehler, `malformed`
propagiert ohne Retry, echter Fall mit gelöschter `-shm` (Suche und `stats` liefern wieder),
Schreibpfad `add()` heilt ebenfalls.

## [0.1.23] — 2026-12-01

**V10: Der Prefetch-Block wird 24 % kleiner — bei identischem Recall. Demand-Gating wurde gemessen und verworfen.**

### Die Idee, die es nicht wurde

Geplant war „Demand-Gating": den Block nur einblenden, wenn ein Faktenbedarf besteht. Vor
dem Bau gemessen (`tools/gate_messung.py`, 45 Gold-Fragen gegen 23 Rausch-Anfragen):

| Signal | AUC | Befund |
|---|---|---|
| BM25-Score des Top-Treffers | 0,652 | Rauschen erreicht **höhere** Werte (p90 60,2 gegen Gold 29,6) |
| Term-Coverage | 0,525 | trennt nicht (Münzwurf) |

Ursache: BM25 summiert über alle Terme — lange Cron-/Background-Präambeln erzeugen also
höhere Scores als kurze echte Fragen. Ein Score-Gate hätte genau die falschen Turns
durchgelassen. Zusätzlich: **0 von 45** Top-Treffern stehen wortgleich im always-on-Block,
es gibt also auch keinen Redundanzhebel. Und in 70 `query_log`-Zeilen fand sich kein
einziger Turn mit System-Präambel, der ein Prompt-Typ-Gate gerechtfertigt hätte.

Stand der Technik prüft das nicht weg: Adaptive-RAG (Jeong et al.) nutzt einen trainierten
Classifier, Self-RAG (Asai et al.) Reflection-Tokens — beides setzt ein Modell im
Entscheidungspfad voraus und ist mit 0 LLM-Calls ausgeschlossen.

### Was stattdessen gebaut wurde

Budgetkurve über 40 positive Gold-Fragen (maxHits = 4):

| Tokens | Snippet | Quote | Tokens/Turn |
|---|---|---|---|
| 400 | 400 | 85,0 % | 342 |
| **350** | **250** | **85,0 %** | **259** |
| 300 | 400 | 82,5 % | 236 |
| 500 | 400 | 87,5 % | 386 |

`prefetchTokens` 400 → **350**, `snippetChars` 400 → **250**: gleicher Recall, **−24 %
Kontext pro Turn**. Unter 350 kippt der Recall, größere Snippets bringen nichts.

Der Bench liest das Budget jetzt aus `DEFAULTS` — vorher war `prefetchTokens: 400` an zwei
Stellen hart verdrahtet, der Bench hätte eine Konfiguration gemessen, die nie ausgeliefert
wird.

### Verifikation

Bench K = 4: **86,7 %** (Gate 86, identisch zum 400er-Stand), Rauschmatrix 15/15 plus vier
Negativkontrollen grün, volle Suite grün, ruff clean.

## [0.1.22] — 2026-11-30

**Der Store sichert sich selbst, bevor er das Schema anfasst — und migriert nicht ohne Rückweg.**

### Warum

Der Vorfall von 0.1.21: Die Migration brach auf halb migriertem Schema ab
(`database disk image is malformed`). Dass es überhaupt einen Rückweg gab, war Zufall —
das 14:58-Backup des Cron-Laufs plus eine manuell gezogene Kopie. Ein Schema-Wechsel ohne
eigene Sicherung ist ein Glücksspiel mit 24.000 Fakten.

### Neu

- `_backup_vor_migration()`: vor `executescript`/`_migrate` eine Kopie per
  `sqlite3.Connection.backup()` (sieht den committeten WAL-Stand, anders als `cp`) nach
  `<db>.bak-migr-<ts>`.
- **Fail-safe:** scheitert die Sicherung, wird **nicht** migriert; der Store fällt mit
  `RuntimeError` und einer klaren Meldung aus, statt still ein halb verbogenes Schema zu
  hinterlassen. Ein volles Dateisystem wird damit sichtbar, nicht gefährlich.
- Gesichert wird nur, wenn es etwas zu sichern gibt: ein frischer Store ohne Zeilen zieht
  keine Kopie, eine **unlesbare** DB dagegen erst recht (der `COUNT` fällt dort aus).
- Selbstrotation auf `MIGRATION_BACKUP_KEEP = 2`. Der Cron-Glob bleibt bewusst eng
  (`memory.db.bak-2*`, siehe Vorfall 2026-11-21) und fasst `bak-migr-` nicht an.
- Trigger: `user_version < SCHEMA_VERSION` oder fehlende Pflicht-Objekte.

### Tests

`tests/test_migration_backup.py` (6 Fälle): Alt-DB bekommt genau eine Sicherung, die
nachweislich den Stand **vor** der Migration zeigt (3 Zeilen, keine `valid_until`-Spalte,
`integrity ok`); frischer Store und bereits aktuelle DB ziehen keine; ein Backup-Fehler
verhindert die Migration und lässt die DB unangetastet; die Rotation behält die zwei
neuesten.

## [0.1.21] — 2026-11-30

**Supersession: eine geänderte Datei löscht ihre alte Fassung nicht mehr, sie schließt sie.**

### Warum genau das und nicht mehr

Die Inventur vor dem Bau (`KONFLIKTE-2026-11-30.md`) hat die ursprüngliche V9-Idee
widerlegt: Der Korpus enthält **keine Fakten-Widersprüche**. Was wie einer aussieht, sind
Attribute verschiedener Komponenten — `firecrawl` nennt 3002 (API), 8081 (MCP-Server),
9222/9223 (CDP-Bridge), und alle drei sind gleichzeitig wahr. Eine „ein Wert gilt"-
Supersession hätte korrektes Wissen gelöscht. Beliebige Token-Heuristiken lieferten 3.500
„Konflikte", davon praktisch alles Artefakt (`bash` „hat" 63 Ports).

Der einzige echte Supersessions-Fall ist die **Datei-Version**: Wird eine SKILL.md
geändert, wurden die alten Chunks bisher gelöscht (Reindex am 30.11.: −363). Danach war
nicht mehr nachvollziehbar, was vorher galt.

### Neu

- Spalten `valid_until` (leer = gültig) und `superseded_by` auf `entries`, Schema 3 → 4.
  Migration additiv per `ALTER TABLE`, kein Tabellen-Rebuild (der FTS-Index ist
  external-content und hätte 24k Zeilen neu geschrieben).
- `replace_origins()` **schließt** verschwundene Chunks statt sie zu löschen und verlinkt
  die Vorgängerfassung über die Dokumentposition (`superseded_by`). Ein wiederkehrender
  Inhalt wird reaktiviert — ohne diesen Zweig hätte `UNIQUE(hash, origin)` den Insert
  blockiert und den Fakt dauerhaft unsichtbar gemacht.
- Suchpfad (`search`, `prefetch`, `fts5_memory_search`, `list_recent`, `neighbors`) liefert
  nur gültige Zeilen. `search(include_superseded=True)` gibt die Historie für den Audit.
- `prune_superseded(max_days=90)` als Deckel; der Cron-Reindex ruft ihn auf
  (`FTS5_PRUNE_DAYS`). Ohne Deckel wächst der Store mit jedem Skill-Update.
- `stats()` trennt `valid` und `superseded`.

### Behoben (beim Bau gefunden)

- **`PRAGMA user_version` stand VOR der Migration.** Brach `_migrate()` ab, galt die DB
  beim nächsten Start als fertig migriert. Genau das ist heute passiert: halb migriert,
  Stempel 4, Spalten fehlten.
- **`bestand[h] != (pos, scope)`** verglich ein 3-Tupel gegen ein 2-Tupel — jeder
  Reindex-Lauf hätte alle Positionen neu geschrieben.
- **`neighbors()`** las geschlossene Fassungen und lieferte sie als Nachbar-Chunk.
- Der Cron loggte Entfernungen nur über `removed`; geschlossene Fassungen wären unsichtbar
  geblieben (Warnschwelle hätte nie gefeuert).

### Betriebsvorfall (dokumentiert)

Beim ersten Migrationslauf auf der Live-DB meldete SQLite `database disk image is
malformed` (Tree 7 = `meta`, Index). Ursache nicht abschließend geklärt; vorausgegangen war
ein I/O-Fehler (`disk I/O error`) bei einem Schreibvorgang um 19:1x. Die Daten waren
vollständig lesbar — eine um 19:27 gezogene Kopie war `integrity ok`, sie wurde
zurückgespielt (24.049 Einträge), die beschädigte Datei liegt als
`memory.db.kaputt-20261130-192818` daneben. Migration danach sauber: Schema 4,
`integrity ok`, 24.049 gültig, 0 überholt.

## [0.1.20] — 2026-11-30

**Query-Normalisierung (V3): System-Bloecke fliegen aus der Suchanfrage, bevor gesucht wird.**

### Behoben

- **P1 — System-Praeambeln kosteten bis zu 78 pp Recall.** Der Core stellt der Frage
  Cron-Auftraege, Background-Notifications, Skill-Aufrufe und Plan-Boxen als eigene Bloecke
  voran; `prefetch()` reichte sie unveraendert an `store.search()`. Gemessen am Gold-Set
  (45 Fragen, K=4): **86,7 %** sauber gegen **6,7–26,7 %** mit Praeambel — unabhaengig von
  der Position (vorn, hinten, mittendrin). Ursache ist die Term-Masse (30 statt 3 Terme):
  `bm25()` summiert je Term, und ab sechs Termen baut `store.search()` den AND-Pool gar
  nicht mehr (`AND_MAX_TERMS = 5`).
  `normalize_query()` entfernt Bloecke mit Core-Marker (14 Praefixe, u.a.
  `[IMPORTANT: Background process `, `[ASYNC DELEGATION`, `[OUT-OF-BAND`,
  `[IMPORTANT: The user has invoked the `, `[CONTEXT COMPACTION`, `Cronjob Response:`,
  `[PLAN]`, `[SCOUT]`, `<memory-context>`) sowie Bloecke mit Tool-Kopf (`Command:`,
  `Output:`, `exit code`, `review the output above`).
  Nachmessung: **alle 15** Praeambel-x-Position-Kombinationen wieder **86,7 %**.
- **Skill-Aufruf ist ein Rahmen, kein Block.** Der Block ist mehrblockig (Abschluss
  `The full skill content is loaded below.]` laut `skill_commands`); ohne Rahmen-Logik waere
  nur die Marker-Zeile verschwunden und die komplette SKILL.md als Query geblieben.
- **`answer_type` kippte auf Praeambel-Woerter.** Stand „systemd unit" im Cron-Text, wurde
  aus einer Port-Frage eine Unit-Frage (Pool x3, Sortierung nach `.service`). Die
  Normalisierung laeuft jetzt **vor** `answer_type()`.

### Bewusst nicht gebaut (gemessen und verworfen)

- Laengen-Kappung: kostet bei legitimen Fragen mit 6–8 Termen 2–4 pp und rettet keinen
  Fall, den der Block-Strip nicht schon rettet.
- Term-Auswahl (erste/letzte N): je nach Lage der Praeambel **0 %** Recall.
- „Kuerzester Block"-Fallback: waehlt bei kurzer Praeambel + langer Frage die Praeambel
  (**0,0 %**) und verliert bei zwei echten Fragen eine davon (**−8,4 pp**).

### Neu

- Setting `queryNormalize` (Default an) — schaltet die Bereinigung im prefetch-Pfad und im
  `fts5_memory_search`-Tool ab.
- `tests/bench.py --noise all --assert-noise-min 86`: 5 Praeambel-Arten x 3 Positionen plus
  4 Negativkontrollen als Regressionsgate.
- `query_log` schreibt die normalisierte Query und kennzeichnet sie (`prefetch+norm`,
  `tool+norm`), damit die Statistik vergleichbar bleibt.

## [0.1.19] — 2026-11-22

Bug-Hunt-Runde 9 (Session `b026dbba-823`): 4 Befunde (1× P1, 1× P2, 2× P3), 1× INFO.
Schwerpunkt war der Code, den 0.1.18 eingeführt hat — die Home-Tags. Beide
Datenverlust-Zusicherungen, die R6/R7 schon geschlossen hatten, waren dadurch wieder offen.

### Behoben
- **R9-1 (P1) Default-Lauf löschte Origins fremder Homes.** `_unter_pfad` entfernt seit
  0.1.18 das Home-Präfix vor dem Pfadvergleich; `purge_missing_origins` löste den
  gestrippten Pfad dann gegen die **eigene** Wurzel auf. Ein Origin
  `benchmark/skills/x/SKILL.md` galt damit als `~/.hermes/skills/x/SKILL.md`, stand im
  Default-Home nicht in `keep` und wurde gelöscht. Gemessen mit echtem Store:
  `deleted=1`, der Profil-Eintrag war weg (R6-2-Regression).
  Neu: `store._origin_heimat()` bestimmt das Home eines Origins (Tag, `""` = Default,
  `None` = absolut/nicht zuordenbar), `store._origin_pfad()` liefert den Vergleichspfad
  nur für Origins des **eigenen** Homes. `purge_missing_origins(home_tag=…)` bekommt den
  Tag vom Importer (`HOME_TAG`). Fremde Homes bleiben unberührt — weder gelöscht noch in
  der Anteilsprüfung mitgezählt.
- **R9-2 (P2) Anteilsprüfung rechnete mit einer anderen Pfadform als die Wurzelprüfung.**
  `keep`-Mitgliedschaft lief über `_norm_pfad(origin, basis)` (ohne Tag-Strip),
  Wurzelzugehörigkeit über `_unter_pfad()` (mit Tag-Strip). Für getaggte Origins kamen
  zwei verschiedene Pfade heraus: gemessen `nur 0 von 92 bekannten Origins … (0.0 %)`,
  also stilles Sperren des Aufräumens statt 97 %. Beide Seiten laufen jetzt über
  `_origin_pfad()`; `keep` darf Origins **und** absolute Pfade enthalten.
- **R9-3 (P3) Tool-Antwort brach `max_chars`.** Der JSON-Rahmen je Treffer war mit 120
  Zeichen geschätzt, der echte Rahmen hängt an `skill`/`source`. Gemessen mit
  300-Zeichen-Skill: Budget 300 → **523 Zeichen**, Budget 600 → **642**, Budget 1000 →
  **1043**. Zusätzlich fehlte der Wrapper in der Rechnung. Jetzt wird am fertigen Payload
  über `_kuerze_json()` gedeckelt (misst exakt, kürzt Treffer statt sie zu verwerfen).
  Nachmessung: 12 Kombinationen (Budget 600/1000/3000/6000 × snippet 100/400/4000) alle
  innerhalb des Budgets.
- **R9-4 (P3) Schema-Doku versprach `limit` default 6, geliefert wurden 4.** Die
  Beschreibung wird jetzt aus `DEFAULTS['maxHits']` und `TOOL_LIMIT_MAX` gebildet und
  kann nicht mehr auseinanderlaufen.

### Nicht geändert (INFO)
- `on_profile_renamed` prüft `profileIsolation` nicht (asymmetrisch zu
  `on_profile_created`); ohne Isolation existiert keine Profil-DB, der `exists`-Guard
  fängt es ab. `_profile_db_path` enthält einen toten `if not base`-Check nach `abspath`.

### Tests
- `tests/test_hunt_r9.py`: 17 Tests (Unit + Integration über `importer.py` als
  Subprozess). Gegenprobe auf 0.1.18: 3 Verhaltens-Tests fallen durch
  (`Default-Lauf/Profil-Origins`, `Purge-Unit`, `Anteilsprüfung`).
- Gesamt: 355 Tests, Coverage 96,9 %, `ruff check` sauber.

## [0.1.18] — 2026-11-22

Nachtrag zu Bug-Hunt-Runde 8: die drei dort offen gebliebenen Punkte, alle behoben.

### Behoben
- **R7-8 (P1, seit Runde 7 offen) Origin-Kollision zwischen Homes.** Die DB-Origins
  sind relativ (`skills/<kat>/<skill>/SKILL.md`) und haben keinen Home-Tag. Ein Lauf
  aus einem fremden Home (`HERMES_HOME` des Profils `benchmark`) schreibt **denselben**
  Origin und ersetzt damit den Inhalt des Default-Homes — gemessen:
  `replace_origins` meldete `removed=1 added=1`, Inhalt A wurde zu B. 174 identische
  Relativpfade existieren zwischen `~/.hermes` und den Profilen.
  Neu: `importer._home_tag()` stellt bei einem **Nicht-Default-Home** dessen
  Verzeichnisnamen voran (`benchmark/skills/...`). Das Default-Home bleibt untagged —
  die 2.013 bestehenden Origins brauchen **keine Migration**. `store._origin_ohne_home()`
  entfernt das Präfix vor jedem Pfadvergleich (purge, Symlink-/Wurzelprüfung), und
  `skill_from_origin()` findet `skills` auch hinter einem Präfix oder in absoluten
  Pfaden (sonst bliebe die Skill-Spalte für Profil-Einträge leer).
  Nachgemessen auf DB-Kopie: main-Lauf `added=84 removed=11`, danach Benchmark-Lauf
  **`removed=0`** (vorher removed=1), 4.920 Zeilen unter `benchmark/`, 2.016
  main-Origins unverändert.
- **R8-3-Rest: `toolMaxChars` unter der Mindestantwort.** Bei `toolMaxChars: 100`
  lieferte `context` die entkernte Form mit 119 Zeichen. Der Parent-Eintrag
  (`id`/`source`/`scope`/`skill`) ist die Mindestantwort; darunter ist inhaltlich
  nichts mehr zu retten. Jetzt kommt eine kurze Meldung, die ins Budget passt:
  `{"error": "toolMaxChars zu klein fuer dieses Tool", "budget": 100, "minChars": 119}`
  — 83 Zeichen. Gemessen: Budget 100 → 83.
- **Flaky Test `test_hunt_r7.py::test_r7_1_kaputte_db_wird_gemeldet`.** Der Test
  patchte eine Stelle in der **Mitte** der DB-Datei; je nach Seitenlayout traf das
  Daten- oder Indexseiten und wurde mal sofort, mal erst beim Lesen bemerkt
  (gemessen: 1 von 30 Läufen kam bis zur Suche durch). Jetzt wird der
  SQLite-Header zerstört — das ist immer ein `DatabaseError` beim Öffnen.
  Nachgemessen: 12 aufeinanderfolgende Läufe grün.

### Tests
338 Tests (29 in `tests/test_hunt_r8.py`, 5 neu für R7-8), Coverage 96,86 %.
Die R6-Tests erwarten jetzt das Tag-Format ihres Temp-Homes.

## [0.1.17] — 2026-11-22

Bug-Hunt-Runde 8: 17 Befunde (2x P1, 5x P2, 10x P3) in der Hunt-Session
`067db38c-2c0`, jeder P1/P2 selbst nachgemessen. Runde 7 hatte 389 Zeilen Fix-Code
hinterlassen — diese Runde jagt zuerst diesen Code, und drei der fuenf P1/P2-Befunde
sitzen genau darin.

### Behoben
- **R8-1 (P1) `purge_missing_origins` loeschte 88,9 % des Bestands bei fremdem
  `HERMES_HOME`.** Die DB-Origins sind relativ (`skills/...`, 2.013 von 2.015), werden
  gegen die gemeinsame Scan-Wurzel aufgeloest und haben keinen Home-Tag. Ein Lauf mit
  dem Profil-Home (`benchmark`, 87 statt 231 Skills) relativiert alle DB-Origins gegen
  die FREMDE Wurzel, findet in `keep` nur die dort vorhandenen Dateien und wertet den
  Rest als geloescht. Gemessen auf DB-Kopie: **23.983 -> 2.667 Zeilen, deleted=21.316**.
  Neu: Anteilspruefung je Wurzel (`MIN_KEEP_ANTEIL = 0.5`) — steht weniger als die
  Haelfte der dort bekannten Origins noch in `keep`, wird die Wurzel nicht aufgeraeumt
  (Warnung mit HERMES_HOME-Hinweis). Nachmessung: fremdes Home **deleted=0**,
  teilrestaurierter Baum **deleted=0**, legitimes Loeschen einer Kategorie laeuft
  (deleted=2.138).
- **R8-2 (P1) Die Teststufe prueft den Arbeitsbaum, nicht den Index.** Dieselbe
  Fehlerklasse, die R6/R7 fuer Secret-Gate und Ruff geschlossen haben; die Teststufe
  wurde nicht mitgezogen. Gemessen: Index `mod.py` = `x = 2`, Arbeitsbaum `x = 1`,
  pytest gruen, Commit **exit 0**, im Commit steht `x = 2`. Umgekehrt blockierte eine
  nach `git add` geloeschte Datei einen korrekten Commit. Jetzt wird der Index per
  `git checkout-index -a --prefix=<tmp>/` exportiert und dort getestet; nachgemessen:
  `FAILED tests/test_mod.py::test_x - assert 2 == 1`, exit 1.
- **R8-3 (P2) Zeichenbudget rechnete in Rohzeichen, ausgeliefert wird JSON.**
  `_cap_rows` kuerzte auf `platz - 1` Zeichen, `fts5_memory_context` zog pauschal
  45 + 91/Eintrag ab. Escaping machte daraus bis zum Doppelten: **12.175 Zeichen bei
  Budget 6.000** (`\x01` -> `\u0001`), **10.044** bei `context` (5000 `"`). Neu:
  `_kuerze_zeile()` bisektiert auf der JSON-Laenge, `_kuerze_json()` misst die fertige
  Antwort. Nachmessung: 5.999 / 1.000 / 5.995 / 5.893 — alle innerhalb.
- **R8-4 (P2) Secret-Gate blind fuer `sk-proj-`, `sk-ant-` und unquoted `.env`.**
  `sk-[A-Za-z0-9]{20,}` brach am ersten Bindestrich ab. Gemessen: `OPENAI_API_KEY=sk-proj-<40>`
  und `PASSWORD=<21 Zeichen, unquoted>` wurden mit **exit 0 committet**. Muster jetzt
  `sk-[A-Za-z0-9_-]{20,}` plus unquoted-Zuweisung (`(?im)`), `gh[pousr]_`. 6/6
  Angriffsfälle gefangen, 6/6 legitime Konstrukte unauffaellig.
- **R8-5 (P2) `decode_source`-Fallback war fail-open.** `utf-8/replace` machte aus
  ungueltigen Bytes U+FFFD, `ast.parse` gelang, und eine Datei, die CPython nicht
  importieren kann, ging in den Commit (gemessen: Cookie `utf-8` + `\xe4`, exit 0).
  Der Code-Kommentar behauptete „fail-closed wie vorher". Jetzt `IndexUnlesbar` mit
  klarer Meldung.
- **R8-6 (P2) `ruff --stdin-filename` als getrenntes Argument.** clap parste einen
  Dateinamen mit fuehrendem `-` als Option; der Commit war dauerhaft blockiert und die
  Usage-Ausgabe erschien als „ruff-Befund". Jetzt `--stdin-filename=<pfad>`.
- **R8-7 (P3) `ROOT` kam aus `__file__`.** Korrekt nur in `.githooks/`; nach
  `cp pre-commit .git/hooks/` war `parent.parent` das `.git`-Verzeichnis und **jeder
  Commit mit einer .py** blockiert (4x „Index-Inhalt nicht lesbar"). Jetzt
  `git rev-parse --show-toplevel`.
- **R8-8 (P3) `leer`-Guard griff erst bei exakt null Quellen.** Ein halb
  restaurierter Baum mit einem Skill loeschte die uebrigen 23.927 Zeilen; durch die
  Anteilspruefung aus R8-1 mit abgedeckt.
- **R8-9 (P3)** Index-Unlesbar erzeugte vier identische Fehlerzeilen (Dedupe);
  `git diff --check`-Fehler wurden als „Whitespace" etikettiert (exit 2 = Befund,
  alles andere = git-Fehler).
- **R8-10 (P3)** `check_versions` las den Arbeitsbaum statt den Index (Warnung
  widersprach dem Commit). Jetzt ueber `staged_text()`.
- **R8-11 (P3)** `ast.parse` bei NUL-Bytes meldete `lineno=None`.
- **R8-12 (P3)** `_snippet` lieferte `limit + 1` Zeichen. Markierungen zaehlen jetzt
  gegen `snippetChars`; Opferreihenfolge: rechte Ellipse, dann letztes Wort — nie ein
  Zeichen mitten im Wort.
- **R8-13 (P3)** Der Ausfall-Banner trug den vollen DB-Pfad (501 Zeichen bei
  `prefetchTokens=40`). Pfad auf `~` gekuerzt, Fehlertext auf 120 Zeichen gedeckelt.

### Bewusst nicht geaendert
- **`snippetChars` unter ~120** (z.B. `toolMaxChars: 100`): der Parent-Eintrag mit
  `id`/`source`/`scope`/`skill` ist die Mindestantwort und kostet ~119 Zeichen. Unter
  dieser Grenze kann das Tool keine sinnvolle Antwort liefern — gemessen 119 statt 100.
  Dokumentiert statt weggekuerzt, weil eine leere Antwort schlechter waere.
- **R7-8 (relative Origins zwischen Homes) bleibt offen.** R8-1 faengt den Schaden
  (Massenloeschung) ab; die eigentliche Loesung ist ein Home-Tag im Origin-Key und
  braucht eine Migration aller 2.013 relativen Origins. Eigene Runde.

### Tests
333 Tests (20 neu in `tests/test_hunt_r8.py`), Coverage 96,69 %.

## [0.1.16] — 2026-11-22

Bug-Hunt-Runde 7: 17 Befunde (2x P1, 3x P2, 12x P3), alle in der Hunt-Session
`8d36562b-82e` selbst nachgemessen. Runde 6 hatte 792 Zeilen in 8 Dateien geaendert —
diese Runde jagt zuerst diesen Fix-Code.

### Behoben
- **R7-3 (P1)** `--diff-filter=ACM` warf Renames (`R`) und Typechanges (`T`) aus der
  Dateiliste. `git mv` plus eine kleine Aenderung ist ein Rename mit >=50 % Aehnlichkeit;
  der Eintrag fehlte, `main()` brach bei leerer Liste ab und **alle** Gates wurden
  uebersprungen. Gemessen: Token in `r_neu.py`, Commit exit 0. Jetzt `--diff-filter=d`
  (alles ausser Loeschungen). Runde 6 hatte den Fall nur mit >50 % Aenderung geprueft,
  wo git `D`+`A` meldet, und ihn deshalb falsch als „nicht ausnutzbar" verworfen.
- **R7-4 (P1)** `purge_missing_origins` schuetzte nur den Fall „keep komplett leer".
  Ein Lauf mit lesbarem `memories/` und **leerem** `skills/` hatte `keep != {}` und
  raeumte den gesamten Skill-Bestand: gemessen **23.983 → 30 Zeilen**. Der Docstring
  nennt „leerer Skill-Baum" ausdruecklich als geschuetzten Fall. Jetzt bleibt der
  Bestand einer Wurzel stehen, unter der der Lauf null Dateien gesehen hat (Warnung).
- **R7-1 (P2)** `Store()` scheitert auf einer korrupten DB mit `DatabaseError`.
  `_store_instance()` hatte kein `try`; `prefetch()` gab `""` zurueck, und
  `system_prompt_block()` landete im `total=0`-Zweig — der Agent sah „nichts gespeichert"
  statt „Gedaechtnis kaputt". Jetzt merkt sich der Provider den Grund (`_store_fehler`)
  und beide Pfade melden `AUSGEFALLEN` (Tool-Aufruf war schon sichtbar).
- **R7-5 (P2)** Die pytest-Stufe hing an `p.is_file()`, also am **Arbeitsbaum**. Eine
  gestagte `.py`, die dort fehlt (nach `git add` geloescht/verschoben), liess die
  Teststufe komplett entfallen — ein testbrechender Commit ging mit exit 0 durch.
- **R7-6 (P2)** Der Hook decodierte Blobs vor dem Parsen als UTF-8 mit `replace`. Eine
  gueltige latin-1-Datei mit PEP-263-Cookie wurde zum „Syntaxfehler" und blockierte den
  Commit. Jetzt `importlib.util.decode_source()` (respektiert das Coding-Cookie).
- **R7-9 (P3)** `_cap_rows`: die Reserve von 80 Zeichen war kleiner als jeder reale
  JSON-Rahmen (260–330). `toolMaxChars` wurde um 180–276 Zeichen ueberschritten; der
  Wrapper `{"entries": …, "chars": …, "omitted": …}` war gar nicht gezaehlt. Reserve
  jetzt aus dem echten Rahmen der Zeile plus 64 Zeichen fuer den Wrapper.
- **R7-10 (P3)** `_budget_texte`: `je = max(40, budget // n)` koppelte die Untergrenze
  nicht an das Budget (`n=11, budget=100` → 440 Zeichen). Jetzt entscheidet das Budget,
  wie viele Texte passen; der Aufrufer schneidet die weggefallenen Eintraege ab. Der
  JSON-Rahmen von `fts5_memory_context` (~91 Zeichen je Eintrag) wird mitgezaehlt.
- **R7-11 (P3)** `_truncate` kollabierte Snippets auf das erste Wort, wenn nach dem ersten
  Leerzeichen keins mehr folgt (`'chunk 5' + 9.000 Zeichen` → 8 Zeichen). Wortgrenze
  greift jetzt nur, wenn sie nicht mehr als die Haelfte wegwirft. (heute 0/12.962 Chunks)
- **R7-12 (P3)** `if name.strip()` verwarf Dateinamen aus reinem Whitespace — die Datei
  war fuer alle Gates unsichtbar, Token committet. Jetzt `if name`.
- **R7-13 (P3)** `git show f":{rel}"` deutete `1:foo.py` als Stage-1-Blob von `foo.py`
  (exit 128, nie committbar). Jetzt `":./{rel}"`.
- **R7-14 (P3)** Ein gestagter Symlink auf `*.py` wurde als Link-Ziel-Text geparst und
  gelintet (F821/W292) — legitime Symlink-Commits waren dauerhaft blockiert. Der
  Index-Modus wird ueber `git ls-files -s` geprueft (120000).
- **R7-15 (P3)** Symlink-Dateien/-Verzeichnisse verschwanden ohne Warnung aus dem Index;
  jetzt eine `HINWEIS`-Zeile je uebersprungenem Symlink.
- **R7-16 (P3)** `print()` des Dateinamens brach bei ungueltigem UTF-8 mit
  `UnicodeEncodeError` ab — der Traceback ersetzte die Fehlerliste. `stdout` laeuft mit
  `errors="backslashreplace"`.
- **R7-17 (P3)** `purge_missing_origins(under="")` (der Default der oeffentlichen Methode)
  bedeutete „alles ausserhalb keep loeschen"; `under=Path(...)` warf `TypeError`. Ohne
  belastbare Wurzel wird jetzt nichts geloescht, `os.PathLike` wird akzeptiert.
- **R7-18 (P3)** Ein Fremdpfad in `unterbrochen` zog `commonpath` nach oben (`/home`) und
  schaltete das Aufraeumen global und still ab. Gesperrte Stellen zaehlen nur, wenn sie
  unter einer Scan-Wurzel liegen; `basis` kommt nur aus den Scan-Wurzeln.
- `_unter_pfad` normalisiert die Wurzel (`normpath`): mit Trailing-Slash war der Vergleich
  falsch-negativ — als Wurzel eine Leiche, als Sperrverzeichnis ein ungeschuetzter Origin.

### Offen (dokumentiert, nicht gefixt)
- **Relative Skill-Origins** (`skills/<kat>/<skill>/SKILL.md`) kollidieren zwischen zwei
  `HERMES_HOME`s: ein Lauf gegen dieselbe DB ersetzt den Inhalt statt zu schuetzen
  (145 gleiche Relativpfade in `~/.hermes/profiles/benchmark`). Kein Cron in den Profilen,
  daher latent. Fix braucht einen Home-Tag im Origin-Key — eigene Runde.

### Tests
313 Tests (290 → 313), Coverage 97 %, Ruff sauber. 23 neue Regressionstests in
`tests/test_hunt_r7.py`; drei bestehende Tests kodierten den alten Default
„ohne Wurzel loeschen" bzw. eine Wurzel ohne gesehene Datei und wurden auf die neue
Semantik umgestellt.

## [0.1.15] — 2026-11-22

Bug-Hunt-Runde 6: 11 Befunde (1x P1, 5x P2, 5x P3), alle in der Hunt-Session
`f9f8208e-0b9` selbst nachgemessen. Sechs davon waren Regressionen aus 0.1.14.

### Behoben
- **R6-1 (P1)** `staged_files()` liest `git diff --cached --name-only` jetzt mit `-z`.
  Git quotet Pfade mit Nicht-ASCII-Zeichen (`"t\303\244st.py"`), `git show :…` scheiterte
  und `staged_text()` gab `None` — alle Gates uebersprangen die Datei still. Ein
  GitHub-Token plus Syntaxfehler in `täst.py` ging mit Exit 0 in den Commit.
  `staged_text()` wirft jetzt `IndexUnlesbar`, die Gates brechen ab. `check_ruff()` prueft
  den Index ueber `--stdin` statt der Arbeitskopie.
- **R6-2** `purge_missing_origins(under=…)` nimmt jetzt die tatsaechlich gescannten
  Wurzeln (`memories`, `skills`) statt `HERMES_HOME`. Profile liegen physisch darunter,
  ein Default-Home-Lauf loeschte ihren Bestand.
- **R6-11** Relative, Windows- und `~/`-Origins wurden immer geloescht (`os.path.isabs`).
  Regel ist jetzt: nur unter einer gescannten Wurzel wird geloescht, alles andere bleibt.
- **R6-3** `close()` schreibt den "Index geprueft"-Stempel nur noch, wenn die Pruefung
  wirklich bestanden wurde (`_index_geprueft`). Eine unter Sperre uebersprungene Pruefung
  wurde vorher als bestanden gestempelt — der kaputte Index blieb dauerhaft unsichtbar.
- **R6-4** Der `SUCHINDEX`-Alarm aus einer blockierten Schema-Init verschwindet, sobald
  eine MATCH-Query laeuft. Vorher lieferte `prefetch()` fuer die restliche Prozess-Laufzeit
  einen Banner (146 Zeichen) statt Erinnerungen.
- **R6-5** `includeSources` filtert jetzt VOR der `minScore`-Normierung. Vorher normierte
  die Schwelle gegen einen Treffer, den der Filter danach wegwarf: 98 Zeichen -> 0.
- **R6-6** Unlesbare Verzeichnisse werden gemeldet und ihr Index-Anteil bleibt stehen
  (`onerror` im Walk, `unterbrochen` in `purge_missing_origins`). Vorher: stiller Purge.
- **R6-7** Eine DB mit `user_version > SCHEMA_VERSION` wird nicht mehr angefasst
  (vorher 4 -> 3). Vollstaendige Alt-DBs (`user_version 0`) bekommen den Stempel jetzt.
- **R6-8** `toolMaxChars` ist eine echte Obergrenze: die Untergrenze 200 galt auch dann,
  wenn die Konfiguration kleiner war (100 -> 191 Zeichen Antwort).
- **R6-9** `list` und `context` sind gedeckelt (`_cap_rows`, `_budget_texte`,
  `TOOL_LIMIT_MAX`). `list limit=100000` lieferte 33.595, `context span=5 snippet=0`
  54.518 Zeichen in einem Ergebnis.
- **R6-10** Symlink-Dateien unter `references/` werden nicht mehr indiziert; ein Link auf
  eine Datei ausserhalb des Baums brachte fremden Inhalt in den Index.

### Geaendert
- `purge_missing_origins()` bekommt `unterbrochen=`; `_scan_wurzeln()` im Importer liefert
  die Grenzen des Laufs.
- 19 neue Regressionstests in `tests/test_hunt_r6.py` (271 -> 290).
- Recall unveraendert 86,7 % bei k=4; Coverage-Gate und Ruff gruen.

Alle nennenswerten Änderungen an diesem Plugin. Format: Keep a Changelog.
Versionierung in 0.00.01-Schritten.

## [0.1.14] — 2026-11-22

Bug-Hunt-Runde 5: 20 Befunde (1x P1, 7x P2, 12x P3). Belege in
`BUGHUNT-2026-11-22-runde5.md`; jeder Befund wurde vor dem Fix gemessen, jeder Fix hat
einen Regressionstest in `tests/test_hunt_r5.py`.

### Behoben

**Pre-Commit-Gate (P1)**
- R5-1: Das Secret-Gate las die Arbeitskopie statt den Index. Ein gestagter Token, der
  im Editor wieder entfernt wurde, ging ungeprueft in den Commit (Exit 0, Token in
  `git show :datei`). Alle Textpruefungen laufen jetzt ueber `git show :<pfad>`.
- R5-18: Scheiterte `git diff --cached`, wurden alle Gates still uebersprungen (Exit 0,
  keine Ausgabe). Das Gate bricht jetzt mit Fehlermeldung ab.

**Store**
- R5-2: `integrity_check(rebuild_on_failure=True)` fuehrte `rebuild` ausserhalb des
  `try` aus. Auf einer nicht schreibbaren DB oder bei Lock starb `Store()` — kein
  Prefetch, Tool-Fehler bei reinen Leseanfragen. Rebuild-Fehler werden jetzt als
  `ok=False` + `detail` gemeldet; `OperationalError` (locked/readonly/disk full) gilt
  nicht mehr als Indexkorruption. Neuer Parameter `rank` (1 = Docsize-Pruefung).
- R5-2 (zweite Stelle): Auch `_init_schema` lief bei JEDEM Oeffnen durch
  `executescript(SCHEMA)` — schon das Parsen von `CREATE TABLE IF NOT EXISTS` zieht eine
  Schreibsperre. Lief ein Reindex, scheiterte der Start eines neuen Stores nach dem
  busy_timeout mit `database is locked`. Jetzt entscheidet ein rein lesender
  Struktur-Check (`user_version` + Pflichtobjekte + Spalten + Hash-Unique), ob das
  Schema angelegt werden muss; `_migrate()` laeuft weiterhin (Backfills, Stempel).
  Sperr-Fehler beim Init werden als `last_error` gemeldet statt zu werfen.
  `integrity_check()` liefert bei "nicht pruefbar" jetzt `ok=False` + `pruefbar=False`
  (vorher `ok=True`, was "ungeprueft" als "in Ordnung" ausgab).
- R5-9: Eine gescheiterte `_init_schema` schrieb beim Aufraeumen den "sauber geprueft"-
  Stempel. Der naechste Start uebersprang `integrity_check` und lief ohne Alarm auf
  einem leeren Index weiter. `close(write_stamp=False)` im Abbruchpfad.
- R5-10: Eine MATCH-Query mit Treffern setzte `last_error=None` und loeschte damit den
  `SUCHINDEX`-Alarm, obwohl der Index weiter inkonsistent war. Strukturelle Alarme
  ueberleben jetzt eine erfolgreiche Suche.
- R5-13: `optimize()` lief unter parallelem Zugriff in `database is locked` (nach 10 s)
  und brach den Reindex ab, obwohl die Arbeit committet war. Jetzt Warnung +
  `optimized: False`.
- R5-15: `replace_origins()` glich nur die Position an, und das nur bei vorhandenem
  `position`-Wert; ein neuer Block am Dateianfang erzeugte `(0,0,1)` statt `(0,1,2)`,
  eine geaenderte Scope-Zuordnung wurde nie geschrieben. Position und Scope werden
  jetzt in einem UPDATE abgeglichen, unveraenderte Laeufe bleiben schreibfrei.
- R5-5: `dbPath` mit `~` wurde nicht expandiert (`~/x` legte ein Verzeichnis `~` im
  Arbeitsverzeichnis an), ein Nicht-String-Wert wurde per `type()` zu `"123"`.
- R5-14: `query_log(with_hits_only=...)` — der "Mit Treffern"-Abschnitt des
  Miss-Reports zeigte dieselben Anfragen wie der Miss-Abschnitt (kein HAVING).

**Provider**
- R5-3: `includeSources` filterte nach `limit`. 4 memory- und 3 skill-Treffer mit
  `maxHits=4` + `includeSources="skill"` ergaben einen leeren Prefetch. Der Filter
  bekommt jetzt einen groesseren Suchpool.
- R5-4: `minScore` lag auf der bm25-Rohskala (~2e-06); jeder Wert ab 0.001 filterte
  alles weg. `minScore` ist jetzt relativ zum besten Treffer (0..1).
- R5-12: Kein Cap fuer `limit`/`max_chars` im Tool-Pfad — 300 Eintraege ergaben 41.715
  Zeichen in einem Ergebnis. `limit` <= 50, `max_chars` <= `toolMaxChars`.
- R5-16: Ein einziger Treffer wurde verworfen, wenn das Token-Budget knapp war
  (`prefetchTokens=100` -> ""). Der erste Treffer wird jetzt gekuerzt statt verworfen.
- R5-17: `_extract_identifiers` verbrauchte das Limit an Pfaden; "Port: 5432" fehlte.
  Ports haben jetzt Vorrang, die Schleife bricht beim Limit ab.
- R5-19: `_chunk_text(text, 0)` lief in eine Endlosschleife.
- Zusatz: `recall_status` zeigt nach einem leeren Prefetch keinen alten Trefferzaehler.

**Importer**
- R5-6: `--dry-run` legte eine echte DB an (69.632 Bytes, 9 Tabellen).
- R5-7: Nur `utf-8-sig` mit `errors="replace"` — latin-1- und UTF-16-Dateien wurden zu
  Ersatzzeichen, ohne Warnung, und waren nicht mehr auffindbar. Jetzt BOM-Erkennung,
  latin-1-Fallback mit Warnung, Binaerdateien (NUL) werden uebersprungen.
- R5-8: Die Quellen folgten `HERMES_HOME`, die DB nicht. Ein Lauf mit fremdem Home
  purgte die absoluten Origins des anderen Profils (Datenverlust). `purge` ist jetzt
  auf Origins unter dem aktiven Home begrenzt; relative `skills/...` bleiben global.
- R5-11: `glob(recursive=True)` folgte Symlinks — eine 30-Byte-Datei wurde zu 43
  Origins mit Pfadtiefe 82. Der Skill-Baum wird per `os.walk(followlinks=False)`
  durchlaufen.
- R5-20: `rotate_backups()` hatte keinen Erzeuger, es gab nie datierte Sicherungen.
  Der Reindex legt vor dem Import `memory.db.bak-YYYYMMDD-HHMMSS` per
  `sqlite3.Connection.backup` an; das Rotationsmuster folgt dem DB-Pfad.

### Geaendert
- `tests/test_miss_report.py` und `tests/test_provider_edges.py` enthielten zwei
  Zusicherungen, die genau das alte Fehlverhalten festschrieben (R5-14, R5-5). Sie
  erwarten jetzt das dokumentierte Verhalten.
- Neu: `tests/test_hunt_r5.py` mit 22 Regressionstests (einer je Befund, drei Gegenproben).

## [0.1.13] — 2026-11-22

Bug-Hunt-Runde 4: 8 Befunde (1× P1, 3× P2, 3× P3, 1× INFO). Belege in
`BUGHUNT-2026-11-22-runde4.md`; jeder Befund wurde vor dem Fix gemessen.

### Behoben

- **P1: Eine SQLite-Verbindung pro Prefetch-Turn blieb bis zum Shutdown offen.**
  `Store._connect()` registrierte jede Thread-Verbindung in `_all_conns`, freigegeben
  wurde nur in `close()`. Hermes startet pro Prefetch einen frischen Thread, also wuchs
  der Prozess um 2 Dateideskriptoren pro Turn (gemessen: 60 Turns → 61 Verbindungen,
  +120 FDs; `ulimit -n` ist 4096). `_reap_dead_threads()` schließt die Handles
  beendeter Threads jetzt beim Anlegen der nächsten Verbindung — gemessen bleiben
  2 Verbindungen und +3 FDs. Verglichen wird über das Thread-Objekt (`is_alive()`),
  nicht über `get_ident()`, weil Idents wiederverwendet werden.
- **P2: `_store_instance()` ohne Lock erzeugte mehrere Stores.** Zwölf parallele
  Threads legten zwölf Instanzen an, jede mit eigenem `_init_schema` (Migration,
  ggf. 203 ms `integrity_check`) auf derselben Datei. Jetzt Double-Checked Locking
  über `_store_lock`.
- **P2: `last_error` erreichte den Agenten nie.** Der Store setzte den Alarm bei
  Infrastrukturfehlern, aber `prefetch()`, `handle_tool_call()` und
  `system_prompt_block()` lasen ihn nicht — ein kaputter Index sah aus wie „kein
  Treffer". Jetzt: Reset bei erfolgreicher Suche, Warnblock im Prefetch (ohne
  Miss-Log-Eintrag, ein Ausfall ist keine offene Frage), `hint`/`warnung` im
  Tool-Ergebnis und eine „GESTOERT"-Zeile im System-Prompt.
- **P2: `_snippet()` verlor ein vollständiges Wort.** Das erste Wort des Fensters
  wurde pauschal entfernt; begann das Fenster auf einem Leerzeichen, war es
  vollständig (gemessen: „zeta" fehlte bei limit=40). Die Kante entscheidet jetzt
  über `flat[best]` *und* `flat[best-1]` — dieselbe Regel gilt am rechten Rand.
- **P3: Tool-Pfad loggte Treffer vor der Budget-Kürzung.** 6 im Log, 2 im Kontext.
  `log_query` läuft jetzt nach der Schleife mit `len(results)`; der Prefetch-Pfad
  macht das seit 0.1.9 genauso.
- **P3: `_bind_profile()` verwarf den alten Store ohne `close()`.** Verbindung und
  WAL-Handle blieben offen.
- **P3: Quadratischer Pfad-Regex in `_extract_identifiers()`.** 30.000 Zeichen in
  einer Zeile kosteten ~1 s, 80.000 ~9 s (Turn-Blockade in `on_pre_compress`).
  Obergrenze `{6,120}`; mehrzeilige Texte waren schon linear (508k Zeichen → 30 ms).
- **INFO: `backup_paths()` deklarierte Pfade innerhalb HERMES_HOME doppelt** und
  zeigte bei `profileIsolation: true` auf den gemeinsamen Store. `hermes backup`
  läuft ohnehin über das ganze Home; gemeldet wird nur noch, was außerhalb liegt.

### Tests

`tests/test_hunt_r4.py` — acht Regressionstests, einer pro Befund. `tmp_path` liegt
auf dieser Maschine in HERMES_HOME, deshalb setzt eine autouse-Fixture in
`test_provider.py` eine künstliche Home-Basis; die In-Home-Regel prüft `test_r48`.

## [0.1.12] — 2026-11-21

Bug-Hunt-Runde 3: 10 Befunde (1× P1, 4× P2, 4× P3, 1× INFO). Belege in
`BUGHUNT-2026-11-21-runde3.md`; jeder Befund wurde vor dem Fix ausgeführt.

### Behoben

- **P1: Eine Quelldatei, die auf null Chunks schrumpft, verliert ihren alten
  Index-Anteil.** `replace_origins()` bekam nur Origins mit mindestens einem neuen
  Chunk; eine geleerte Datei (0 Byte, nur Überschriften) fehlte im Mapping und wurde
  von `purge_missing_origins()` als „existiert weiter" geschützt. Die alten Chunks
  blieben dauerhaft im Index. `iter_sources()` führt jetzt zusätzlich `gelesen` (nur
  erfolgreich gelesene Dateien); `replace_origins(by_origin, gelesen)` leert deren
  Bestand auch bei null Chunks. Unlesbare Dateien bleiben geschützt (Runde-1-Fix).
- **P2: Kein DDL mehr bei jedem Öffnen.** `_migrate()` ersetzte den UPDATE-Trigger
  unbedingt per DROP+CREATE — eine Schema-Mutation bei jedem Start (WAL wuchs,
  `schema_version` änderte sich). Jetzt wird die gespeicherte Trigger-Definition
  geprüft und nur bei Abweichung ersetzt; `executescript` (impliziter Commit) ist
  dort durch `execute` ersetzt.
- **P2: `entries_rebuild`-Leiche macht den Store nicht mehr unöffnenbar.** Ein
  abgebrochener Rebuild hinterließ die Hilfstabelle; jedes weitere `Store()`
  scheiterte dauerhaft mit „table entries_rebuild already exists". Die Migration
  räumt sie jetzt vor dem Neuaufbau weg.
- **P2: `fts5_memory_add` mit `content: null` speichert keinen Fakt „None" mehr.**
  Nicht-Strings werden mit `{"added": false, "error": ...}` abgewiesen.
- **P2: Test-Suite wieder grün.** Der `backup_paths`-Test aus 0.1.11 war nicht
  mitgezogen und hing am realen Dateisystem; er ist jetzt hermetisch.
- **P3: Integritätsprüfung nur noch bei Anlass.** `integrity_check(rank=1)` kostete
  auf der realen DB 203 ms und 23.923 Einzel-SELECTs bei jedem Start. Ein Stempel
  neben der DB entscheidet: sauberer Lauf → 1 ms, Crash oder Write seit dem letzten
  Lauf → volle Prüfung (gemessen 196 ms → 1 ms).
- **P3: `prefetch()` nutzt das übergebene `session_id`** im Miss-Log statt immer
  `self._session_id`.
- **P3: „no such column" gilt nicht mehr als erwartbarer Query-Fehler.** Schemafehler
  landen jetzt in `last_error` und im WARN-Log.
- **P3: Optionale Tool-Parameter mit `null` nehmen den Default** (limit, snippet,
  max_chars, span, id); ein kaputter Typ bleibt ein Fehler.
- **INFO: BOM wird beim Lesen entfernt** (`utf-8-sig`), damit der erste Chunk nicht
  mit U+FEFF beginnt.

### Bewusst nicht geändert

- `errors="replace"` beim Lesen: eine latin-1-Datei wird mit U+FFFD indexiert, statt
  den Import abzubrechen.
- Ein Symlink auf eine bereits importierte Datei erzeugt weiterhin einen zweiten
  Origin (Identität ist der Pfad).

### Bekannte Grenze

- Eine read-only vorliegende DB lässt sich weiterhin nicht öffnen: der Store schreibt
  `query_log` und braucht WAL-Schreibzugriff. Das Öffnen selbst mutiert aber kein
  Schema mehr.

## [0.1.11] — 2026-11-21

Bug-Hunt-Runde 2: 7 Befunde (1× P1, 2× P2, 3× P3, 1× INFO). Belege im
Repo unter `BUGHUNT-2026-11-21-runde2.md`; alle Befunde wurden vor dem Fix
ausgeführt, nicht nur gelesen.

### Behoben

- **P1: `backup_paths()` liefert jetzt DB, `-wal` und `-shm`.** Vorher stand nur
  die Hauptdatei in der Liste. Im WAL-Modus liegen committete Transaktionen aber
  in `-wal`; eine Kopie nur der Hauptdatei enthielt bei einem frischen Store
  nicht einmal die Tabelle `entries` (gemessen: 20 Einträge, 1.030.032 Bytes im
  WAL, Kopie ohne Tabelle). Ein Backup wäre still leer gewesen.
- **P2: `integrity_check()` committet keine fremde Transaktion mehr.** Ein
  `commit()` persistierte die offene Arbeit des Aufrufers — im Migrationspfad
  vorzeitig den `skill_backfill_version`-Marker, wodurch der Backfill nach einem
  späteren Fehler nie wieder gelaufen wäre. Jetzt wird nur committed, wenn die
  Funktion die Transaktion selbst geöffnet hat.
- **P2: Importer erfasst verschachtelte `references/`.** Das Glob war
  `**/references/*.md` und deckte keine Unterordner ab. Real betroffen: 140
  Dateien (z. B. `ivory-green/references/deployment-workflow/*.md`), die für
  `fts5_memory_search` unsichtbar waren.
- **P3: Miss-Log zählt nach allen Kürzungen.** Das Log stand vor der
  Token-Budget-Schleife und meldete Treffer, die nie im Kontext ankamen
  (gemessen: Log 4, Block 2). Null-Treffer-Fälle werden weiterhin geloggt — der
  Early-Return wurde dafür entfernt.
- **P3: `stats().db_bytes` enthält das WAL.** Vorher 4096 Bytes gemeldet,
  während 1 MB im `-wal` lag.
- **P3: `optimize()` fängt VACUUM-Fehler ab.** `database is locked` bei
  parallelem Zugriff ließ den Reindex als Fehler enden, obwohl der Import
  bereits committet war.

### Dokumentation

- `log_query()`-Docstring beschrieb die alte Rollover-Logik („nur jede 100.
  Zeile"), während der Code bei jedem Insert exakt aufräumt.

### Tests

- Neu: Backup-Roundtrip (Kopie aller Pfade ist lesbar und vollständig),
  Transaktions-Isolation von `integrity_check`, verschachtelte References,
  Miss-Log gegen sichtbare Blockzeilen, `db_bytes` inklusive WAL.
- 230 Tests grün.

## [0.1.10] — 2026-11-21

Bug-Hunt-Runde: 14 Befunde abgearbeitet (1× P1, 5× P2, 5× P3, 3× INFO). Belege im
Report `BUGHUNT-2026-11-21.md`. Jeder Fix hat einen Regressionstest, der vorher rot war.

### Fixed
- **P1 Datenverlust:** `purge_missing_origins()` löschte bei leerem `keep` den kompletten
  importierten Bestand (~21k Zeilen). Ein Reindex ohne lesbare Quellen (falsches
  `HERMES_HOME`, nicht gemountetes Home) war damit ein Massenlöscher. Jetzt bricht er ab
  und warnt — dieselbe Schutzlogik wie in `replace_origins()`.
- **P2 Datenverlust:** Eine unlesbare Quelldatei fehlte in `by_origin` und wurde von purge
  als gelöscht gewertet; ihr Index-Anteil war weg. `iter_sources()` führt jetzt ein
  `seen`-Set, das `import_all()` an purge gibt. Der MEMORIES-Pfad hatte gar kein
  try/except — eine unlesbare `MEMORY.md` brach den ganzen Lauf ab.
- **P2 Miss-Log:** `score_best`/`score_worst` waren vertauscht (MAX/MIN bei negativem
  bm25) — der Report priorisierte die schlechtesten Queries.
- **P2 Turn-Abbruch:** `prefetch()` warf `ValueError`, wenn `prefetchTokens`/`minScore`
  falsch typisiert in `config.yaml` standen (Konvertierung lag außerhalb des try, und
  `_load_settings()` reichte Config-Werte ungeprüft durch). Jetzt Typprüfung gegen den
  Default-Typ plus Fallback in `prefetch()`.
- **P2 Shutdown:** `Store.close()` ließ in fremden Threads geschlossene Verbindungen
  stehen; die nächste Suche warf `ProgrammingError`. `_connect()` erkennt eine
  geschlossene Verbindung und legt eine neue an.
- **P2 Fehlerdiagnose:** `_run_match()` fing nur `OperationalError`. „database disk image
  is malformed" kommt als `DatabaseError` und lief durch — `last_error` blieb leer, die
  Warnung erschien nie. Jetzt `except sqlite3.DatabaseError`.
- **P3 `neighbors()`:** Nachbarschaft lief über den globalen ID-Bereich. Nach einem
  Teil-Update steht der geänderte Chunk am Ende — `fts5_memory_context` lieferte fremde
  Nachbarn. Neue Spalte `position` (Dokumentreihenfolge) mit Migration und Abgleich für
  Bestandszeilen.
- **P3 `chunk_markdown()`:** Ein einzelner Absatz über `max_chars` wurde nie geteilt
  (Chunks bis 10.248 Zeichen bei deklarierten 800). `_split_long()` schneidet an Zeilen,
  sonst an Wörtern.
- **P3 Miss-Log-Reihenfolge:** Geloggt wurde vor `minScore`/`includeSources`, also
  Treffer, die nie im Block standen. Jetzt nach den Filtern.
- **P3 Tool-Budget:** Der erste Treffer wurde immer eingefügt und sprengte `max_chars`
  unbegrenzt (100 → 9.127 Zeichen). Jetzt wird er auf das Budget gekürzt.
- **P3 Stiller Suchausfall:** Ein inkonsistenter FTS-Index liefert stumm null Treffer;
  `integrity_check()` setzt den Befund jetzt in `last_error`, damit er nicht nur im
  Cron-Log steht. Zusätzlich heilt sich der Store beim Öffnen selbst (`integrity-check`
  mit `rank=1` + Rebuild): ein Index, der nicht zur Tabelle passt, ließ vorher jeden
  Write über die Trigger mit „database disk image is malformed" scheitern — auch den
  Reindex, dessen Cron-Reparatur erst nach dem Import läuft.
- INFO: `_snippet(text, 0)` liefert den Volltext statt „…"; `query_log_stats()` meldet das
  Instanz-Limit; `importer.main()` schließt den Store per `try/finally`.

### Changed
- **Verhaltensänderung:** `fts5_memory_search` hält `max_chars` jetzt hart ein — der
  erste Treffer wird gekürzt (mit „…") statt durchgereicht. Der Test, der die alte
  Invariante „erster Treffer darf das Budget sprengen" festhielt, prüft jetzt das
  Gegenteil.
- **Schema:** `entries.position` (`INTEGER NOT NULL DEFAULT 0`) plus Index
  `entries_origin_pos_idx`. Die Migration läuft automatisch beim nächsten Öffnen; der
  erste Reindex danach gleicht die Positionen der Bestandszeilen ab (einmalige
  Schreiblast, danach wieder schreibfrei).

## [0.1.9] — 2026-11-21

Gold-Fragen aus echtem Bedarf statt aus dem Bauch: das Gedächtnis schreibt mit, was es
nicht findet.

### Added
- **Miss-Log** (`query_log`-Tabelle, `queryLog`, Default an): jede Suche — Prefetch *und*
  Tool — landet mit Kanal, Trefferzahl, bm25-Score und Session-ID im Store. Rollover auf
  5.000 Zeilen, Query auf 300 Zeichen gekürzt. Kosten gemessen: 1,98 → 2,57 ms/Turn
  (+0,59 ms, `synchronous=NORMAL`).
- **`miss_report.py`**: Top-Misses und schwache Treffer als Text oder JSON
  (`--days`, `--limit`, `--db`, `FTS5_MEMORY_DB`). Das ist die Liste, aus der neue
  Gold-Fragen entstehen — bewusst ohne automatische Erwartungen, die sind im Bench
  nachweislich unbrauchbar.
- **`Store.query_log()` / `query_log_stats()`**: Gruppierung nach Query und Kanal,
  Anteil Anfragen ohne Treffer.
- **`on_session_end()`**: rettet Bezeichner am Session-Ende. `on_pre_compress` greift nur,
  wenn verdichtet wird — kurze Sessions endeten bisher ohne Extraktion.
- **Vollständige Hook-Inventur** in `DESIGN.md`: alle 25 ABC-Methoden mit Status und Grund.
  Nicht implementiert sind nur noch `queue_prefetch`, `on_turn_start`, `get_config_schema`,
  `save_config`, `read/write_config_fields` und das bewusst leere `sync_turn`.

### Changed
- `Store.query_log_max_rows` ist ein Instanzwert (Tests können eine kleinere Grenze setzen).

## [0.1.8] — 2026-11-21

Korrektur an 0.1.7: Die Profil-Bindung war als Default gefährlich.

### Fixed
- **Profil-Isolation ist opt-in** (`profileIsolation`, Default `false`). 0.1.7 hätte jedem
  Profil beim ersten Start eine eigene, leere `memory.db` gegeben — und `importer.py`
  (`SKILLS_ROOT`, `MEMORIES`) sowie `fts5_reindex.py` kennen ausschließlich den
  Default-Pfad, hätten sie also nie befüllt. Auf diesem Rechner sind sieben Profile
  angelegt (`benchmark`, `e2e-tester`, `plan-reviewer`, `plan-worker`, `plugin-dev`,
  `plugin-tester`, `unfiltered`); alle hätten ab der nächsten Session ihr Gedächtnis
  verloren. Ohne Opt-in bleibt es bei der gemeinsamen Datei.
- `on_profile_created()` legt nur bei aktivierter Isolation ein Verzeichnis an.

### Note
Echte Trennung braucht zwei weitere Schritte, die bewusst nicht in diesem Release
stecken: `importer.iter_sources(skills_root=…, memories=…)` parametrisieren und
`fts5_reindex.py` über alle Profil-DBs iterieren lassen. Erst dann `profileIsolation`
einschalten.

## [0.1.7] — 2026-11-21

Die ungenutzten ABC-Hooks, die echten Nutzen haben — jeweils gegen den Vertrag in
`agent/memory_provider.py` und ohne Kosten im Turn-Pfad.

### Added
- **`on_delegation()`**: Subagent-Ergebnisse landen im Index (`origin="delegation:<child>"`,
  `source="manual"`, max. 4.000 Zeichen, an Zeilengrenzen gestückelt, idempotent über Hash).
  Vorher war das Wissen nach dem Turn weg.
- **`on_pre_compress()`**: rettet Units, Dateipfade und Ports aus dem Transcript in den Index,
  bevor verdichtet wird. Rückgabe bewusst `""` — der Hook-Text landet sonst im Summary-Prompt
  und kostet Tokens.
- **`on_session_switch()`**: rebindet die Session-ID und setzt den Treffer-Zähler zurück.
- **`on_profile_created()` / `on_profile_renamed()`** und Profil-Bindung in `initialize()`:
  jedes Profil bekommt `profiles/<name>/fts5_memory/memory.db`; das Default-Profil behält
  `~/.hermes/fts5_memory/memory.db`, ein expliziter `dbPath` gewinnt immer. Beim Umbenennen
  wandern db, `-wal` und `-shm` gemeinsam, ein vorhandenes Ziel wird nie überschrieben.
- **Tool `fts5_memory_context(id, span)`**: lädt die Nachbar-Chunks derselben Quelldatei
  (`Store.neighbors()`). Damit ist der Fakt erreichbar, der im Nachbar-Abschnitt steht,
  ohne dass der Prefetch Budget dafür ausgeben muss.

### Not implemented (begründet)
- **`queue_prefetch()`**: bekommt die Query des abgeschlossenen Turns, nicht die des nächsten.
  Bei 5,9 ms Suchlatenz gibt es nichts zu verstecken — ein Thread für eine Vermutung wäre
  Komplexität ohne Nutzen.
- **`on_turn_start()`-Gating**: ein Prefetch-Verzicht müsste messbar Tokens sparen, ohne
  Fakten zu kosten; diese Messung existiert nicht.
- **`get_config_schema()`**: `config.yaml` deckt die Einstellungen ab, ein Dashboard-Panel
  wäre zusätzliches Plumbing ohne Nutzen.

## [0.1.6] — 2026-11-21

Messbasis verdoppelt, eine Regel belegt übernommen, zwei Empfehlungen als Rauschen
verworfen.

### Added
- **Antworttyp-Regel im Prefetch** (`answerTypeBoost`, Default an): Fragen nach einem Port
  oder einer systemd-Unit holen einen dreifachen Pool und sortieren Chunks mit Zahl bzw.
  `.service` nach vorn. Auf dem 88er-Gold-Set: 85,2 % → 87,5 % (U07, U16 gewonnen, kein
  Verlust), Latenz unverändert 5,8 → 5,9 ms. Der Filter greift nie verwerfend: passt kein
  Treffer, bleibt die bm25-Reihenfolge. Abschaltbar über `memory.fts5Memory.answerTypeBoost`.
- **Erweitertes Gold-Set** (88 Fragen) als `tests/fixtures/questions-extended.json`:
  45 kuratierte plus 44 einzeln geprüfte Fragen aus Units, Ports, Skript-Pfaden und Regeln.
  Automatisch erzeugte Kandidaten wurden verworfen (Teilpfade, `my-service.service`,
  Strings ohne Vorkommen im Bestand).

### Changed
- `MEASUREMENT.md` mit beiden Suiten und den verworfenen Varianten.

### Not changed (gemessen, verworfen)
- **`snippetChars` 400 → 500**: auf 45 Fragen +1, auf 88 Fragen ±0 — Rauschen, bleibt 400.
- **Unit-Boost nur auf systemd-Fragen**: +1 bei einem Verlust (U15) — geht in der
  Antworttyp-Regel auf, nicht als eigene Regel.
- **Antworttyp-Filter für „Datei"-Fragen**: kostet 2 Fragen (F02, F09) — nicht implementiert.

## [0.1.5] — 2026-11-21

Betriebs-Härtung nach der Messanalyse (ANALYSE-2026-11-20.md). Kein Verhaltenswechsel in
der Suche — nur Latenz, Sichtbarkeit und Wartbarkeit.

### Changed
- **Suche 25 % schneller:** `ORDER BY rank` statt `ORDER BY score` in `Store._run_match`.
  FTS5 nutzt damit den vorsortierten Rang-Pfad; Reihenfolge und Scores sind bit-identisch
  (6,05 → 4,51 ms je Query über die 40 Bench-Fragen gemessen).

### Added
- **`Store.integrity_check(rebuild_on_failure=False)`** — prüft den Rückindex gegen
  `entries` (0,08 s). `rank=1` ist dabei Pflicht: ohne das Flag prüft FTS5 nur die interne
  Struktur und übersieht fehlende Indexeinträge.
- **`backup_paths()`** im Provider — die DB liegt außerhalb von HERMES_HOME und wurde
  bisher von `hermes backup` übersehen. Funktioniert ohne `initialize()`.
- **Reindex-Cron** ruft `integrity_check(rebuild_on_failure=True)` auf, warnt bei
  auffällig vielen Entfernungen (> 50) und rotiert DB-Backups (2 Generationen, nur bei
  gesundem Index und ≥ 1.000 Einträgen).

### Fixed
- Zwei identische Reindex-Cronjobs (04:00 und 04:30) — der zweite Lauf war immer `+0 -0`.
  Nur der 04:30-Job bleibt.

## [0.1.4] — 2026-11-19

Bug-Hunt-Runde: zwei Datenverlust-Pfade, ein falsch zugewiesener Skill-Name und ein
Schema-Constraint, der Inhalte verschluckte.

### Fixed
- **Datenverlust: memory-Tool-Writes wurden beim Reindex geloescht.** `on_memory_write()`
  schrieb mit `origin="memory.md"`, der Reindex-Purge schuetzt aber nur
  `{"", "tool"}`. Jeder per built-in `memory`-Tool gespeicherte Fakt verschwand beim
  naechsten Cron-Lauf. Neuer eigener Origin `memory-tool`, aufgenommen in
  `Store.PROTECTED_ORIGINS`.
- **Widerspruechliche Fakten bei `replace`/`remove`.** Der Provider kannte nur
  `{"add", "patch"}`, der dokumentierte Vertrag ist aber `add | replace | remove`.
  Ein echtes `replace` wurde komplett ignoriert (alte Fassung blieb stehen), `remove`
  ebenso. Jetzt: `forget_content(metadata["previous_content"], origin="memory-tool")`
  vor dem Einfuegen, bei `remove` ohne Insert. `patch` bleibt als Alias fuer `replace`.
- **`skill_from_origin()` lieferte „SKILL.md" bzw. „references".** Fuer Skills ohne
  Kategorieordner wurde blind `parts[2]` genommen — bei `skills/yuanbao/SKILL.md` ist
  das der Dateiname. Betraf live 110 Eintraege (4 Skills). Neue Logik entfernt den
  Dateinamen und das `references`-Segment und nimmt das hinterste Verzeichnis.
  Backfill laeuft einmalig ueber den Meta-Marker `skill_backfill_version` (=2).
- **`UNIQUE(hash)` global statt pro Origin.** Derselbe Absatz in `SKILL.md` und
  `references/` wurde nur einmal gespeichert; verschwand die Erstdatei, war der Inhalt
  weg. Schema jetzt `UNIQUE(hash, origin)`, umgesetzt als Tabellen-Rebuild in einer
  Transaktion (Trigger aus, Copy, DROP, RENAME, Indizes/Trigger neu, FTS-`rebuild`).
  Ein Abbruch rollt vollstaendig zurueck.
- **`OperationalError` in `_run_match()` wurde pauschal verschluckt.** Ein kaputter
  Index (fehlende Tabelle, `database is locked`, `malformed`) sah fuer den Aufrufer
  aus wie „keine Treffer". Jetzt: erwartbare MATCH-Fehler (`fts5`, `unterminated`,
  `syntax error`, …) bleiben still, alles andere wird als `WARNING` geloggt und in
  `Store.last_error` gesetzt.
- **Kaputte Env-Variable liess das Plugin nicht laden.** `FTS5_MEMORY_TOKENS=abc`
  warf `ValueError` in `_load_settings()`, die `register()` ohne try aufruft. Jetzt
  Fallback auf den Default mit Warnung.
- **`chunk_markdown()` verwarf alles unter 40 Zeichen** — live 654 von 22.245 Chunks
  (2,9 %), darunter kurze, aber vollstaendige Fakten. Massgeblich ist jetzt der Inhalt:
  verworfen wird nur ein Chunk, der ausschliesslich aus Ueberschriften besteht. Der
  Kurz-Pfad (`len(text) <= max_chars`) filtert ebenfalls.
- `close()` schliesst jetzt die Verbindungen **aller** Threads (Registrierung in
  `_all_conns`, `check_same_thread=False` nur fuer das Schliessen) statt nur die des
  Aufrufers. `__init__` raeumt bei gescheiterter Migration auf (kein offenes Handle).
- `iter_sources()` liest Dateien mit `with` statt `open(...).read()` (Descriptor-Leck).
- `replace_origins()` setzt den Origin aus dem Mapping-Key, wenn ein Item keinen
  eigenen mitbringt — vorher konnte der geschriebene Origin vom verglichenen abweichen.
- Toter Zweig in `query_terms()` entfernt (`token.isdigit() and len(token) < 2` war
  von `MIN_TOKEN` bereits abgedeckt).

### Tests
- 154 Tests, Coverage 99,57 % (vorher 125 Tests).
- Neue Regressionstests fuer jeden Fix, u. a. Rebuild-Rollback, Rebuild-Idempotenz,
  ID-/FTS-Erhalt nach der Migration, Backfill-Korrektur und -Marker, Purge-Schutz fuer
  `memory-tool`, `replace`/`remove`-Semantik, Thread-`close()`.

## [0.1.3] — 2026-11-18

### Added
- `entries.skill` (nicht im FTS5-Index) + Index + automatische Migration mit Backfill aus
  `origin`: die 17.015 references-Chunks trugen als `scope` nur „references" und waren damit
  für den Scope-Filter unsichtbar (79 % des Bestands). `fts5_memory_search(skill=...)` und
  `fts5_memory_list(skill=...)` filtern jetzt auf den echten Skill-Namen.
  `scope` bleibt unverändert, weil er als Ranking-Anker im BM25-Index steht (Test
  `test_ranking_snapshot_unchanged` vergleicht IDs **und** bm25-Scores vor/nach der Migration).
- `stats()` cached sein Ergebnis über `(mtime, size)` von DB **und** WAL-Datei: 11,4 ms → 0,005 ms
  pro Turn (läuft in `system_prompt_block()`), invalidiert auch bei Schreibvorgängen aus einem
  anderen Prozess (Cron-Reindex).
- `stats()` liefert `last_indexed` und `newest_entry`; der Reindex schreibt `last_index_run`.
- `meta`-Tabelle (key/value) für Index-Metadaten.
- `Store.replace_origins()` / `purge_missing_origins()`: der Import ist jetzt eine Reconciliation
  pro Quelldatei (Hash-Diff statt additiv). Geänderte Skill-Abschnitte hinterlassen keine alten
  Chunks mehr, gelöschte Dateien fallen aus dem Index.
- `Store.optimize()`: FTS-Segment-Merge + `wal_checkpoint(PASSIVE)` + VACUUM nur bei > 15 %
  freien Seiten.
- `index` auf `entries.origin`: ohne ihn war jeder Import ein Full Table Scan pro Datei
  (15 s für 1.891 Dateien).
- `fts5_memory_search` hat `snippet` und `max_chars`. Antworten sind gedeckelt (Default 400
  Zeichen je Treffer, 6.000 Zeichen gesamt) statt bis zu 9,5 KB roher Chunk.
- Cronjob `fts5-memory-reindex` (täglich 04:30, no-agent) mit Lockfile, Log und Rotation.
- Tests: `TestSkill`, `TestStatsCache`, `TestAndPool`, `TestReconciliation`, `TestSearchToolBudget`,
  `test_version_sync_*` — 123 Tests, Coverage 100 %.

### Changed
- AND-Pool läuft nur noch bis 5 Frageterme (darüber praktisch immer leer). Schwelle 4 kostet
  Recall (86,7 % → 84,4 %, Frage P01) — 5 hält die Quote.
- `add_many()` und `replace_origins()` schreiben in einer Transaktion; `add_many` zählt per
  COUNT-Differenz statt `total_changes` (die FTS-Trigger zählten mit).
- `UPDATE`-Trigger nur noch auf `content, scope` (`AFTER UPDATE OF`): ein `skill`-Backfill über
  21.000 Zeilen schrieb vorher den kompletten FTS-Index neu (4,3 s → 1,7 s).
- `MIN_TOKEN` 3 → 2: kurze Fakten wie `v2`, `22`, `db` waren nicht suchbar.
- Reihenfolge der Defaults vereinheitlicht: `maxHits` überall 4, `snippetChars` überall 400.

### Fixed
- `minScore` war invertiert: geprüft wurde `score <= minScore`, bm25 ist aber negativ — ein
  positiver `minScore` behielt damit die schlechtesten Treffer und warf die besten weg.
  Jetzt: Mindest-Relevanz `-score >= minScore`, 0 = alles.
- `db_bytes` in `stats()` lieferte die WAL-Größe statt der DB-Größe.
- Prefetch-Label bleibt `scope`/`source`: ein Skill-Name im Label kostet im 400-Token-Budget
  messbar Recall (86,7 % → 84,4 %).

## [0.1.2] — 2026-11-18

### Added
- `tests/test_importer.py` (24 Tests): `split_blocks`, `chunk_markdown`, `iter_sources`,
  `import_all` (dry-run, Dedupe, Idempotenz) und `main()` — importer.py von 0 % auf 100 %.
- `tests/test_provider_edges.py` (24 Tests): Settings-Pfade (Config, Env-Override, kaputte
  Config), `_truncate`/`_snippet`-Fenster, `minScore`-/`includeSources`-Filter, Budget-Grenze,
  `unavailable_reason`, `recall_status` (mit `agent`-Stub), Fehler-JSON in `handle_tool_call`,
  `create_provider`.
- `TestStoreRandfaelle`: Suche bei gedropptem FTS-Index (OperationalError → leere Liste) und
  `list_recent` mit Scope.
  Gesamt-Coverage **68,3 % → 100,0 %** (432 Statements, 0 Miss, 98 Tests).
- `.coveragerc`: Messbereich nur Produktivcode (tests/ omitted), `fail_under = 90`.
- Pre-Commit-Hook: **Ruff (E,F,I,W) blockierend** auf geänderte `.py`, **Coverage-Gate
  ≥ 90 % blockierend** (`--cov=. --cov-fail-under=90` im selben pytest-Lauf), Timeouts
  (pytest 900 s, ruff 120 s), klare Warnung wenn `pytest-cov`/`ruff` fehlen.
- `[tool.ruff]` in pyproject.toml: `line-length = 110`, `select = [E,F,I,W]`.

### Fixed
- `importer.split_blocks()`: das `\s*` um das `§` schluckte auch Zeilenumbrüche — zwei
  aufeinanderfolgende Trenner verschmolzen Blöcke, der Folgeblock begann mit `§`.
  Trennung läuft jetzt zeilenweise (`^[ \t]*§[ \t]*$`).
- `__init__.py`: ungenutzter Import `build_match_query` entfernt (Ruff F401).

### Verified
- Gate negativ: `COVERAGE_MIN = 100` bei 98 % Code → Commit blockiert (Exit 1, „Required
  test coverage of 100% not reached"), positiv: 90 → grün mit `✓ TOTAL 432 0 100%`.
- Messung identisch mit `/usr/bin/python3` und Hermes-venv (kein umgebungsabhängiger Pfad).

## [0.1.1] — 2026-11-18

### Fixed
- `prefetch` zeigte nur den Kopf eines Chunks: stand der gesuchte Port, Pfad oder Unit-Name
  ab Zeichen 300, fehlte er im Kontext. `_snippet()` gleitet jetzt mit einem Fenster über den
  Chunk und nimmt die term-dichteste Stelle (Standard 400 statt 300 Zeichen).
- `search()` brach nach dem AND-Pool ab, sobald `limit` Treffer da waren — der OR-Pool wurde
  dann nie befragt. Beide Pools werden jetzt voll ausgeschöpft (`pool_cap = max(limit*3, 24)`),
  dedupliziert und nach (Priorität, bm25) gemischt.
- Query-Terme wurden nicht auf die Index-Konvention gefaltet: „Plaene“ traf nie auf das als
  `plane` gespeicherte „Pläne“. Deutsche Umschrift wird jetzt zusätzlich expandiert
  (`ae→a`, `oe→o`, `ue→u`, `ss→s`), nie als Ersatz.
- `tests/bench.py` macht die Recall-Messung reproduzierbar (Top-k, echter prefetch-Block,
  always-on, Kombination, Prefetch-Varianten, `--assert-min` als Regressionsschwelle).

### Changed
- Defaults: `maxHits: 4`, `snippetChars: 400` (vorher 6 / 300) — gemessen die beste
  Kombination im 400-Token-Budget.

### Removed
- Versuch mit atomaren Bezeichner-Einträgen (Units, Pfade, Ports als eigene Kurz-Einträge)
  wieder verworfen: 12.036 zusätzliche Einträge, +5 MB, Quote unverändert.

### Measured
- 45-Fakten-Suite, 400-Token-Budget: prefetch-Block **86,7 %** (vorher 75,6 %),
  Top-4-Rohchunks 88,9 %, always-on allein 35,6 %, Kombination 93,3 %.
- Budget-Kurve: 600 Tok → 88,9 %, 800 Tok → 91,1 %, 1000 Tok → 93,3 %.

## [0.1.0] — 2026-11-18

### Added
- `Fts5MemoryProvider` als Hermes-`MemoryProvider` mit `prefetch`, `system_prompt_block`,
  `on_memory_write`, `recall_status` und fünf Tools (`fts5_memory_search`, `_add`, `_list`,
  `_forget`, `_stats`)
- `store.Store`: SQLite-Schema mit externer FTS5-Tabelle, Triggern und SHA-1-Dedupe
- Zweistufige Suche: AND über alle Terme, dann OR zum Auffüllen
- `importer.py`: idempotenter Import von MEMORY.md, USER.md, SKILL.md und allen
  `references/*.md` in 800-Zeichen-Chunks mit Überschriften-Präfix
- 48 pytest-Tests inkl. Threading-Regression und Budget-Cap
- Design- und Messdokumentation (`DESIGN.md`, `MEASUREMENT.md`)

### Measured
- 45-Fakten-Suite: 90,0 % bei Top-4 (vorher mit reinem OR: 72,5 %)
- Latenz 5,3 ms im Mittel, 14,9 ms Maximum
- 0 LLM-Calls beim Schreiben und Lesen, keine Laufzeitabhängigkeiten

### Fixed
- `SQLite objects created in a thread can only be used in that same thread`: Verbindungen
  sind jetzt thread-lokal (`threading.local`). Hermes ruft `prefetch()` und Tool-Handler
  aus verschiedenen Threads auf.
- Komposita in Fragen (`SearXNG-JSON-API`) wurden als ein Token gesucht und fanden nichts;
  die Query wird jetzt an `-_./:` zerlegt.

### Known limitations
- Lexikalische Suche findet keine Paraphrasen. Vier der 40 Fragen bleiben offen, weil die
  Frage andere Wörter nutzt als der Bestand (`plans` vs. „Plaene", „2 Minuten" vs.
  „Aufwandsgrenze").
- Mehrzahl- und Flexionsformen brauchen Präfix-Treffer; deutsche Komposita in der Frage
  werden nicht automatisch zerlegt.
