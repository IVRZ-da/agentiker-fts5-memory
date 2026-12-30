# Bug-Hunt Runde 30 — fts5_memory (2026-12-29)

Projekt: `/home/jo/dev/plugins/fts5_memory` · HEAD `a9a34c0` · Version **0.1.69**
Baseline: 954 Tests, rc=0 (venv-Python, `env -u PYTHONPATH`).
Hunt-Session: `6038c12b-159` (38 Findings erfasst: P0=1, P1=6, P2=11, P3=20).
Kein Code geaendert, keine Fixes ausgefuehrt — dieser Report schlaegt vor.

## Umfang

Die Runde 23 (2026-12-10) endete bei 0.1.58. Danach kamen zwei Bereiche, die noch
**nie** gejagt wurden: die Feature-Welle 0.1.63 (write_approval-Gate + Pending,
Checkpoint v2, Config-Schema, Profil-Isolation) und die Fixwellen 0.1.66–0.1.69
(Skip-Telemetrie, FOLLOWUP_WORDS, maxHits 5, Memory-Spiegel). Vier Lanes liefen
parallel (read-only, Repros nur gegen Scratch-/tmp-DBs, Live-DB nur als sqlite
`mode=ro`-Kopie). Die P0/P1-Befunde sowie Stichproben der P2/P3 wurden in dieser
Session nachgemessen (`register_findings.py`, Repros unter
`~/.hermes/cache/scratch/r30/lane*/`).

## Bilanz

| Severity | Anzahl | Wellen |
|---|---|---|
| P0 | 1 | A1 |
| P1 | 6 | A2, A3, A4, B1, C1, D1 |
| P2 | 11 | A5, A6, A7, B3, C2, C3, C5, C7, C9, D2, D7 |
| P3 | 20 | A8–A10, B2, B4, B5, C4, C6, C8, C10–C13, D3–D6, D8–D10 |

**R23-Bestand:** 20 von 23 erledigt. Offen/teilweise: B12 (→ D8), B13 (→ D9), N5 (→ D10).

## Eigennachmessung (Runde 30)

| Befund | Nachgemessen |
|---|---|
| A1 | `a1_self_approve.py`: `pending_tool_exposed_to_agent=['fts5_memory_pending']`, `agent_self_approve_result={'approved': True,'id': 1,'added': True}`, entries 0→1 |
| A2 | `a2_dedupe.py`: zwei Forgets → `same_pending_id: True`, `pending_count_after_two_forgets: 1`; skillB-Add landet als `skillA` |
| A3 | `a3_gate_fail_open.py`: `add_despite_evaluate_gate_error: {'added': True,'id': 1}`; Hook schreibt trotz enabled-Fehler |
| A4 | `a4_cross_profile_pending.py`: Profil B sieht Profil-A-Secret und approved es in seine DB (`entries_A_B_after: 0 1`) |
| B1 | `b1_subagent_checkpoint.py`: `context='subagent': entries=0` vs. `primary: entries=1` |
| B2 | `b2_staging_failure_best_effort.py`: require=False → `''` bei 0 entries/0 pending; require=True → RuntimeError |
| B3 | `b3_overlapping_checkpoints.py`: 8 Zeilen, `session checkpoint hits in top-5: 5; manual entry visible: False` |
| C1–C13 | `laneC/probe.py`: laneC-Zeilen D: `maxHits: 999 relativ.db` in Settings; E: `snippetAnchor env=seltenheit` wirkt nicht; F: Writer akzeptiert `irgendwas`; G: `is_available` legt Default-DB an (4096 B + WAL); L: Rebind bleibt auf LprofA; M: `includeSources='all'` warnt je Suche; N: HERMES_HOME-Abweichung |
| D1 | Live-DB `mode=ro`: 35 gueltige `memory-tool`-Zeilen, **31** mit geschlossener Datei-Zeile, 0 mit gueltiger Datei-Zeile; `drop_tool_duplicates` → 0; Suche liefert 2 stale Spiegel in Top-7 |
| D7 | `is_followup_only`: `'neue version'`, `'plan'`, `'bauen'`, `'version 0.1.69'` → True; `'wie gehts weiter?'` → False; Prefetch dieser Queries: 0 Treffer |
| D8–D10 | `laneD/repro_findings.py`: readOnly-Tool loggt still; `--limit -5` → 825 Treffer, `--days -1` -> 0/8 und Header „letzte -1 Tage“; 0444-Lock → rc=1 |

## Werkzeug-Hinweis (nicht fts5)

`bughunt(op='finding')` / `op='list'` sind im laufenden Hermes nicht benutzbar: Hermes
injiziert seine lokale Session-ID (`local-<sha256>`, 70 Zeichen) als `session_id` an
jeden Tool-Aufruf und ueberschreibt den Parameter; `bughunt/core/persistence.py:67`
(`_SESSION_ID = ^[A-Za-z0-9_-]{1,64}$`) lehnt sie ab. `bughunt/tools/history.py:13-17`
hat dafuer einen Workaround (`startswith("local-")`), `session.py` (finding/list) nicht.
Die 38 Findings wurden ueber den Plugin-Handler `bug_hunt_finding` mit expliziter
Session-ID geschrieben (`lane`-Scratch `register_findings.py`).


## Lane A — write_approval-Gate & Pending-Mechanik (0.1.63, nie gejagt)

Untersucht: `__init__.py` um `_pending_dir` / `_pending_*` / `_write_gate` /
`_hook_gate` / `fts5_memory_pending` / `_apply_pending` sowie
`tests/test_write_approval.py`. Alle Repros laufen mit tmp-DB und tmp-Pending-Verzeichnis
unter `laneA/tmp`; Live-DB und `~/.hermes/pending` wurden nicht beruehrt. Repo unveraendert
(`git status --short` leer). Aufrufpraefix:
`cd /home/jo/.hermes/cache/scratch/r30/laneA && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 <skript>`.

### A1 — Agent kann seine eigenen gestagten Writes selbst freigeben (Gate komplett umgehbar)
- **Severity:** P0
- **Datei:Zeile:** `__init__.py:1051` (Hint auf approve), `__init__.py:2046-2052` (Schema
  `fts5_memory_pending` im Agent-Tool-Set), `__init__.py:2415-2442` (approve ohne
  Berechtigungs-/Herkunftspruefung)
- **Root Cause:** Der Provider exponiert `fts5_memory_pending` als regulaeres Agent-Tool
  und liefert im Staging-Ergebnis sogar den fertigen Aufruf
  `hint: "Freigabe: fts5_memory_pending action=approve id=..."`. Der Handler prueft weder
  `_agent_context`, noch ob der Aufruf von einem Menschen kommt, noch ob der Record von
  derselben Session stammt. `write_approval` soll genau verhindern, dass der Agent selbst
  schreibt; hier kann derselbe Agent direkt hinterher `action=approve` aufrufen.
- **Repro:** `a1_self_approve.py`
- **Gemessen:**
  ```
  pending_tool_exposed_to_agent: ['fts5_memory_pending']
  add_result: {'success': True, 'staged': True, 'pending_id': '2aeda1d9', ..., 'hint': 'Freigabe: fts5_memory_pending action=approve id=2aeda1d9'}
  entries_before_approve: 0
  agent_self_approve_result: {'approved': True, 'id': 1, 'added': True}
  entries_after_self_approve: 1
  ```
- **Fix-Idee:** `approve`/`reject` duerfen nicht als Agent-Tool erreichbar sein: separater
  user-only Slash-/CLI-Pfad, oder Tool nur im Schema wenn eine vom Host gesetzte
  User-Aktion/Token bestaetigt ist; Hint entfernen (er ist eine direkte Anleitung zum
  Gate-Bypass). Mindestens `approve` im Tool-Handler ablehnen, wenn kein bestaetigter
  User-Kontext vorliegt.

### A2 — Duplikat-Schluessel ignoriert `forget.id` sowie `add.skill`/`add.source`
- **Severity:** P1
- **Datei:Zeile:** `__init__.py:1000-1007` (`_pending_duplicate`, Schluessel nur
  `action/content/scope/origin`), `__init__.py:2355-2356` (Add-Payload),
  `__init__.py:2397` (Forget-Payload hat nur `action,id`)
- **Root Cause:** `payload` fuer Forget hat kein `content/scope/origin`, also sind alle
  Forget-Antraege aus Sicht des Dedupes identisch. Der zweite Forget auf eine andere ID
  liefert die `pending_id` des ersten Records zurueck; nach Approve wird der falsche
  Eintrag geloescht und der gewuenschte bleibt. Bei Add kollabieren Anfragen mit gleichem
  Inhalt/Scope, aber verschiedenem `skill`/`source` auf den ersten Record; die zweite
  Absicht geht verloren.
- **Repro:** `a2_dedupe.py`
- **Gemessen:**
  ```
  seed_ids: [1, 2]
  forget1: {'success': True, 'staged': True, 'pending_id': '48283723', ...}
  forget2: {'success': True, 'staged': True, 'pending_id': '48283723', ...}
  same_pending_id: True
  pending_count_after_two_forgets: 1
  pending_payload: {'action': 'forget', 'id': 1}
  approve_for_forget2_request: {'approved': True, 'id': '48283723', 'deleted': True}
  remaining_ids_contents: [(2, 'Eintrag 2')]
  ...
  add_same_pending_id: True
  stored_add_payload: {'action': 'add', 'content': 'Gemeinsamer Fakt', 'source': 'manual', 'scope': 's', 'skill': 'skillA'}
  approve_skillB_request: {'approved': True, 'id': 3, 'added': True}
  stored_skill_source: ('skillA', 'manual')
  ```
- **Fix-Idee:** Dedupe-Schluessel pro Aktion vollstaendig bilden: fuer `forget` die `id`,
  fuer `add`/`auto_add` alle replay-relevanten Felder (`action,content,scope,skill,source,
  origin`). Oder Dedupe nur bei wirklich identischem kanonischem Payload.

### A3 — Gate-Prueffehler fallen fail-open durch (Tool und Hook); Test schreibt das fest
- **Severity:** P1
- **Datei:Zeile:** `__init__.py:1031-1035` (`_write_gate` catcht Exception aus
  `evaluate_gate` und liefert `None` = schreiben), `__init__.py:1062-1067` (`_hook_gate`
  catcht Exception aus `write_approval_enabled`/Import und liefert `True` = schreiben);
  festgeschrieben in `tests/test_write_approval.py:131-141`
  (`test_gate_fehler_failt_offen`)
- **Root Cause:** Ein Fehler in der Gate-Entscheidung wird wie "Modul fehlt/Standalone"
  behandelt. Waehrend Staging-Fehler korrekt fail-closed sind, fuehrt ein Exception-Fehler
  beim Gate selbst dazu, dass der Schreibvorgang ungeprueft direkt in den Store geht. Der
  Host (`tools/memory_tool.py:_gate_or_stage`) faengt einen `evaluate_gate`-Fehler nicht
  weg und schreibt entsprechend nicht. Der Test haelt das falsche Verhalten als Soll fest.
- **Repro:** `a3_gate_fail_open.py`
- **Gemessen:**
  ```
  add_despite_evaluate_gate_error: {'added': True, 'id': 1}
  entries_after_evaluate_gate_error: 1
  hook_entries_after_enabled_error: 1
  ```
- **Fix-Idee:** Bei Exception im Gate (ausser explizit "Modul nicht importierbar" wenn
  Standalone gewuenscht) fail-closed: Tool gibt Fehler/Staging-Resultat zurueck, Hooks
  stagen oder verweigern; Test auf fail-closed umstellen. `_hook_gate` sollte zwischen
  Import-Fehler (fail-open nur mit Begruendung) und Aufrufsfehler (fail-closed)
  unterscheiden.

### A4 — Pending-Ablage ist global ueber Sessions/Profile; `list` leakt volle Payloads, `approve` wendet fremde Records auf die eigene DB an
- **Severity:** P1
- **Datei:Zeile:** `__init__.py:925-932` (`_pending_dir` nutzt nur globales
  `get_hermes_home()`, nie Provider-/Profil-Home), `__init__.py:2418-2421` (list gibt
  komplette Records inkl. `payload.content` zurueck), `__init__.py:2435-2441` (approve
  nutzt nur Dateiname/ID, keinen Besitzer/DB-Bezug)
- **Root Cause:** Die Pending-Queue ist weder an Provider-Instanz, Session noch Profil
  gebunden. Bei `profileIsolation: true` haben Profile A/B getrennte DBs, aber dieselbe
  Pending-Ablage unter `<HERMES_HOME>/pending/fts5_memory`. `fts5_memory_pending list`
  liefert alle Records inklusive vollstaendigem Inhalt (nicht nur Summary), und `approve`
  in Profil B schreibt den Record aus Profil A in B's Store und loescht ihn aus der
  gemeinsamen Queue.
- **Repro:** `a4_cross_profile_pending.py` (setzt `plugin.DEFAULT_DB` auf Scratch-Home,
  damit keine Live-DB beruehrt wird; die Profilbindung selbst bleibt unveraendert)
- **Gemessen:**
  ```
  db_A: .../profiles/A/fts5_memory/memory.db
  db_B: .../profiles/B/fts5_memory/memory.db
  pending_dir_shared: .../hermes/pending/fts5_memory
  B_list_count: 1
  B_sees_A_summary: add to fts5 memory: SECRET aus Profil A: Token=abc123
  B_sees_A_full_payload: {'action': 'add', 'content': 'SECRET aus Profil A: Token=abc123', 'source': 'manual', 'scope': 'privat', 'skill': ''}
  B_list_contains_secret: True
  B_approve_A_record: {'approved': True, 'id': 1, 'added': True}
  entries_A_B_after: 0 1
  ```
- **Fix-Idee:** Pending-Verzeichnis pro Profil/DB (bzw. Hash des DB-Pfads) scopen;
  Record mit Besitzer/Session/DB-Identitaet versehen und bei approve pruefen; `list` nur
  Summary/Metadaten (oder explizit detail) liefern und fremde Records ausblenden.

### A5 — `fts5_memory_pending list` ignoriert `toolMaxChars` und gibt ungekuerzte Payloads aus
- **Severity:** P2
- **Datei:Zeile:** `__init__.py:2418-2421` (direkt `json.dumps({"pending": records})`,
  keine Budget-/Kuerzungslogik im Gegensatz zu `fts5_memory_list`/`search`)
- **Root Cause:** `_pending_records()` liefert die kompletten Records; der Handler wendet
  weder `toolMaxChars` noch `_kuerze_json` an. Ein einzelner grosser Add-Pending-Record
  wird beim `list` vollstaendig zurueckgegeben; mehrere Records summieren sich unbegrenzt
  (Kontext-/Token-Blow, zusaetzlich zu A4).
- **Repro:** `a5_pending_budget.py`
- **Gemessen (Provider mit `toolMaxChars=200`):**
  ```
  pending_list_response_chars: 3366
  configured_toolMaxChars: 200
  payload_content_len_in_list: 3012
  list_contains_full_content: True
  ```
- **Fix-Idee:** Wie andere Tools ueber `_kuerze_json`/`_cap_rows` mit `toolMaxChars`
  deckeln; in `list` standardmaessig nur `id,summary,origin,created_at` (ohne
  `payload.content`) ausgeben, Detail nur auf Anfrage und budgetiert.

### A6 — Approve/Reject ist nicht atomar (TOCTOU): Reject meldet Erfolg, paralleler Approve schreibt trotzdem; zwei Approves melden beide Erfolg
- **Severity:** P2
- **Datei:Zeile:** `__init__.py:2427-2442` (`_pending_read` → `_apply_pending` →
  `_pending_remove` ohne Lock/Claim), `__init__.py:989-997`
- **Root Cause:** Zwischen Lesen und Entfernen des Records gibt es keinen atomaren Claim
  (kein Rename/Rename-to-applying, kein O_EXCL, kein Lock). Ein paralleler Reject kann den
  Record entfernen und `{"rejected": true}` melden, waehrend ein Approve, das den Record
  bereits gelesen hat, ihn danach noch anwendet. Zwei parallele Approves lesen beide und
  wenden beide an; der Store ist zwar idempotent (keine doppelte Zeile), aber beide
  Aufrufe melden `approved: true` (einer mit `added: false`), und bei verschiedenen
  Ziel-DBs (A4) landen zwei Kopien.
- **Repro:** `a6_pending_race.py` (Race-Fenster mit Event/Barrier im `_apply_pending`
  verbreitert; Code-Pfad unveraendert)
- **Gemessen:**
  ```
  reject_result: {'rejected': True, 'id': '7b326cab'}
  approve_result: {'approved': True, 'id': 1, 'added': True}
  entries_after_reject_won_race: 1
  pending_left_after_race: 0
  two_approve_results: [{'approved': True, 'id': None, 'added': False}, {'approved': True, 'id': 2, 'added': True}]
  entries_after_double_approve: 2
  ```
- **Fix-Idee:** Record vor dem Anwenden atomar in einen Claim umbenennen
  (`os.rename(path, path+".applying")` mit `FileNotFoundError` als "schon weg"), erst
  danach lesen/anwenden und bei Fehler zurueckbenennen; oder Lockfile pro Pending-ID.
  Reject/Approve dadurch exklusiv machen.

### A7 — `write_approval=true` + `readOnly=true`: Add meldet `success/staged`, legt nicht anwendbares Pending an; Approve scheitert dauerhaft
- **Severity:** P2
- **Datei:Zeile:** `__init__.py:2357-2359` (Gate ante portas vor `store.add`),
  `__init__.py:2456` (`_apply_pending` versucht Store-Add ohne readOnly-Vorpruefung)
- **Root Cause:** Der Gate-Pfad prueft nicht `self._settings["readOnly"]` (und der
  Handler validiert readOnly nur implizit ueber den Store-Add). Ohne Gate liefert
  `fts5_memory_add` bei readOnly einen Fehler; mit Gate liefert es `staged: true` und
  erzeugt einen Pending-Record, der bei Approve nur zu
  `attempt to write a readonly database` fuehrt und stehen bleibt. Das widerspricht der
  Config-Beschreibung ("Schreibende Werkzeuge (add/forget) antworten dann mit einem
  Fehler").
- **Repro:** `a7_readonly_gate.py`
- **Gemessen:**
  ```
  seed_entries: 1
  provider_readOnly: True
  readOnly_add_with_gate: {'success': True, 'staged': True, 'pending_id': 'b186a4df', ...}
  pending_count_after_stage: 1
  readOnly_approve: {'approved': False, 'id': 'b186a4df', 'error': 'attempt to write a readonly database'}
  pending_left_after_failed_approve: 1
  entries_still: 1
  ```
- **Fix-Idee:** In `handle_tool_call` vor dem Gate bzw. in `_write_gate` bei readOnly
  sofort Fehler liefern (kein Staging). `_apply_pending` ebenfalls readOnly pruefen und
  ggf. Record verwerfen/Fehler melden.

### A8 — Pending-Record-Validierung fehlt: korrupte Dateien weder listbar noch rejectbar; Dateiname/ID-Mismatch; typfremdes `created_at` bricht `list` komplett
- **Severity:** P3
- **Datei:Zeile:** `__init__.py:964-974` (`_pending_records` prueft weder Schema noch
  Dateiname/ID; `sort` auf ungepruefte `created_at`), `__init__.py:977-986`
  (`_pending_read` validiert `record["id"]` nicht gegen Argument/Dateiname),
  `__init__.py:2427-2434`
- **Root Cause:** `_pending_records` akzeptiert jedes JSON-Objekt mit truthy `id`;
  `_pending_read` akzeptiert jedes JSON-Objekt, ohne `id == pending_id` zu pruefen.
  Kaputte JSON wird in list still geloggt und uebersprungen, aber `reject` scheitert mit
  "unbekannte Pending-ID", weil `_pending_read` `None` liefert – die Datei bleibt fuer
  immer liegen. Eine Datei `aaaaaaa1.json` mit `record.id=bbbbbbbb` erscheint in list als
  `bbbbbbbb`, ist unter dieser ID aber nicht approvbar; unter `aaaaaaa1` wird sie
  umgekehrt blind angewendet. Ein string-`created_at` neben einem numerischen bricht
  `records.sort` und damit den ganzen `list`-Call.
- **Repro:** `a8_pending_integrity.py`
- **Gemessen:**
  ```
  corrupt_list_count: 0
  corrupt_reject_result: {'error': 'unbekannte Pending-ID: deadbeef'}
  corrupt_file_still_exists: True
  mismatch_listed_ids: ['bbbbbbbb']
  approve_listed_id: {'error': 'unbekannte Pending-ID: bbbbbbbb'}
  approve_filename_id: {'approved': True, 'id': 1, 'added': True}
  mismatch_entries: 1
  list_with_string_created_at: {'error': "'<' not supported between instances of 'str' and 'int'"}
  ```
- **Fix-Idee:** Beim Laden Schema validieren (`id == Dateistamm`, `payload` dict,
  `created_at` float); Sortierschluessel defensiv (`float`-Konvertierung mit Fallback).
  Fuer kaputte/ungueltige Dateien eigenen Quarantaene-/Delete-Pfad anbieten, damit
  `reject` sie entfernen kann; `approve`/`reject` auf `record["id"] == pending_id` pruefen.

### A9 — Ergebnis von `_pending_remove` nach Approve wird ignoriert: `approved: true` trotz bleibendem, replaybarem Record
- **Severity:** P3
- **Datei:Zeile:** `__init__.py:2440-2442` (`_pending_remove(pending_id)` ohne
  Rueckgabepruefung), `__init__.py:989-997`
- **Root Cause:** Nach erfolgreichem `_apply_pending` wird der Record entfernt, aber ein
  Fehlschlag (`OSError`, z.B. Verzeichnis nicht beschreibbar) nur geloggt. Der Handler
  meldet trotzdem `approved: true`; der Record bleibt liegen und kann erneut replayt
  werden. Der Aufrufer erkennt den unvollstaendigen Zustand nicht.
- **Repro:** `a9_remove_failure.py` (Pending-Verzeichnis auf `0555`, danach wieder
  beschreibbar)
- **Gemessen:**
  ```
  approve_result_while_remove_fails: {'approved': True, 'id': 1, 'added': True}
  file_still_exists: True
  pending_count_after: 1
  entries_after_first_approve: 1
  replay_approve: {'approved': True, 'id': None, 'added': False}
  pending_left_after_replay: 0
  ```
- **Fix-Idee:** Rueckgabe von `_pending_remove` pruefen und bei Fehler
  `approved: true` mit `remove_failed`/Fehlerstatus melden (oder vorher atomar claimen
  und Fehler zurueckgeben); ggf. heute schon A6-Loesung (Claim per Rename) nutzen.

### A10 — Approve-Antwort ueberschreibt `pending_id` mit der neuen Entry-ID (nur bei add/auto_add)
- **Severity:** P3
- **Datei:Zeile:** `__init__.py:2441` (`{"approved": True, "id": pending_id, **ergebnis}`
  mit `**ergebnis` hinter `id`), `__init__.py:2461`/`2470` (`_apply_pending` liefert
  `{"added": ..., "id": new_id}`)
- **Root Cause:** `_apply_pending` verwendet fuer Add/auto_add den Schluessel `id` fuer
  die neue Store-Entry-ID. Der Handler baut die Antwort mit `id: pending_id` zuerst und
  merged `**ergebnis` danach; dadurch ueberschreibt die Entry-ID die Pending-ID. Bei
  Forget fehlt `id` im Ergebnis, deshalb bleibt dort die Pending-ID stehen. Die Antwort
  ist damit je nach Aktion unterschiedlich zu interpretieren; Tests pruefen das nicht
  (nur `approved`/`added`).
- **Repro:** `a10_approve_id_overwrite.py`
- **Gemessen:**
  ```
  pending_id: 3f8e6624
  approve_add_result: {'approved': True, 'id': 1, 'added': True}
  approve_id_equals_pending_id: False
  pending_id_forget: 7a8127cb
  approve_forget_result: {'approved': True, 'id': '7a8127cb', 'deleted': True}
  forget_id_equals_pending_id: True
  ```
- **Fix-Idee:** In `_apply_pending` das Feld `entry_id` statt `id` nennen (oder im Handler
  `{"approved": True, **ergebnis, "id": pending_id}` mergen) und die Antwort-ID eindeutig
  als Pending-ID definieren.

### Widerlegt

- **Pfad-Traversal/ID-Validierung:** `PENDING_ID_RE` blockt `../../etc/passwd`,
  `/etc/passwd`, Grossschreibung und falsche Laenge; `_pending_path` liefert jeweils
  `None`. Gemessen in `widerlegt_checks.py`: `"bad_ids": {"traversal": null, "abs": null,
  "uppercase": null, "wrong_len": null}`. Kein Traversal-Befund.
- **Symlink im Pending-Verzeichnis:** `symlink_check.py` zeigt: `list` folgt einem
  Symlink `deadbeef.json -> outside_record.json` (`list_follows_symlink: 1 outside`),
  `approve` wendet das Ziel an (`approve_through_symlink: {'approved': True, ...}`);
  `_pending_remove` entfernt nur den Symlink, Ziel bleibt (`symlink_removed: True
  outside_still_exists: True`). Kein Privilegien-/Pfadgrenzen-Ueberschreiten: dafuer
  braucht man bereits Schreibzugriff auf `<HERMES_HOME>/pending/fts5_memory` (unter
  `0700`-Home), und mit diesem Zugriff kann man ohnehin beliebige Pending-Records
  anlegen. Kein eigener Befund, nur lokale Hardening-Notiz.
- **Pending-Datei-Rechte/Atomaritaet:** `widerlegt_checks.py` mass mit umask `0002`:
  `HERMES_HOME 0o700`, `pending_dir 0o775`, `pending_file 0o664`; Schutz kommt vom
  `0700`-Elternverzeichnis. Schreiben ist atomar (`tmp` + `os.replace`), aber ohne
  `os.fsync` (`fsync_calls_during_pending_write: 0`). Der fehlende fsync ist ein
  Power-Loss-Fenster, kein im Repro reproduzierbarer Funktionsfehler; Rechte sind im
  Default-Home nicht offen. Nicht als Befund gewertet (bei strikter Durability-Anforderung
  `fsync` + `0o600` nachruesten).
- **Reject wirklich ohne Loeschung:** `widerlegt_checks.py`: staged Forget + reject ->
  `{"rejected": true, "id": "dfaf9ed8"}`, `entries_after_reject: 1`. Reject entfernt nur
  den Pending-Record und loescht keinen Store-Eintrag. (Der Race-Fall ist A6.)
- **`pending`-Tool selbst gegated / Endlosschleife:** `widerlegt_checks.py`:
  `pending_tool_gate_calls_added: 0`; `list`/`reject`/`approve` rufen `_write_gate`
  nicht auf, keine Rekursion/Endlosschleife. Dass es dadurch aber vom Agenten
  self-approve-bar ist, ist A1.
- **`on_memory_write` ungegated:** `widerlegt_checks.py`: bei aktivem Gate (`stage`)
  schreibt `on_memory_write("add", "memory", ...)` direkt (`on_memory_write_entries_delta:
  1`). Das ist erwartetes Verhalten: dieser Callback spiegelt einen bereits vom Host
  (built-in memory-Tool) gegateten/ freigegebenen Write; das Gate sitzt vor dem
  Host-Memory-Tool, nicht vor dem Spiegel. Kein Bypass.
- **Fehlendes Host-Modul `tools.write_approval`:** `widerlegt_checks.py`:
  `missing_host_module: {"result": {"added": true, "id": 1}, "entries": 1}`; dokumentiert
  als Standalone-Fail-open und durch Tests so gewollt. Eigener Befund ist nur der
  Ausnahmefall bei vorhandenem Modul (A3).
- **Kaputte DB + Gate:** `widerlegt_checks.py`: korrupte DB (`file is not a database`)
  liefert Fehler vor dem Staging, `pending_created: 0`; fail-closed, kein Pending-Leak.
- **Staging-Fehler der Hooks:** `widerlegt_checks.py`: mit `_pending_write` = `OSError`
  schreibt `on_pre_compress` nicht (`entries_after: 0`), `require_checkpoint=True` wirft
  `RuntimeError: fts5_memory: Checkpoint weder gespeichert noch vorgemerkt`; Best-effort
  `on_pre_compress` und `on_session_end` verlieren den Fakt still, wie dokumentiert.
  Fail-closed bestaetigt.
- **Identische Duplikate bei Add:** Der Dedupe-Test `test_duplikat_staged_bleibt_ein_record`
  funktioniert fuer exakt gleichen Payload; der Fehler liegt nur in den nicht
  beruecksichtigten Feldern (A2), nicht im Grundgedanken des Dedupes.

## Lane B — Checkpoint v2 & Hooks (0.1.63, nie gejagt)

- Projekt: `/home/jo/dev/plugins/fts5_memory`
- Stand: `a9a34c0` (0.1.69)
- Datum: 2026-12-29
- Scope: `on_pre_compress`, `on_session_end`, `on_delegation`, `on_memory_write`, `_hook_gate`, `_extract_identifiers`, `_chunk_text`, `_messages_text`, Checkpoint-API-v2-Vertrag gegen Hermes-Host
- Repro-Skripte: `/home/jo/.hermes/cache/scratch/r30/laneB/repros/`
- Basis-Suite: `env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 -m pytest tests -q --no-cov` -> rc=0, keine F/E (954 Tests laut Auftrag)
- Keine Repo-Aenderungen; alle Repros laufen auf frischen `tmp_path`/Scratch-DBs.

### B1 — v2-Checkpoint meldet im Subagent/Fork-Kontext Erfolg, ohne zu speichern

- **Severity:** P1 (falsches Verhalten mit Daten-/Recallschaden)
- **Datei:Zeile:** `__init__.py:1586-1588` (Guard), `__init__.py:1529-1535` (`_darf_schreiben`)
- **Root Cause:**
  `on_pre_compress` prueft zuerst `if not fakten or not self._darf_schreiben(): return ""`.
  `_darf_schreiben()` ist nur fuer `agent_context in ("", "primary")` true. Unter
  `compression.checkpoint_required` startet Hermes Forks (Subagent/Curator/Batch-Runner/
  Feishu-Responder) mit `agent_context="subagent"` und gibt ihnen extra einen Provider,
  *nur* fuer den Checkpoint (`memory-provider-plugin.md:309-335`). Der Host-Vertrag ist dort
  ausdruecklich: `on_pre_compress()` muss in einem Fork speichern, unabhaengig vom
  non-primary Write-Scope; „skipping it there either breaks the checkpoint contract
  (success without a save) or kills the fork at its first compaction.“ Ebenso
  `memory_manager.py:727-728`: „a v2 provider must save here whatever its non-primary
  write scope.“
  Weil der Provider `""` zurueckgibt statt zu werfen (oder zu schreiben), setzt der Host
  `checkpoint_succeeded = True` (`memory_manager.py:754`) und verdichtet das Transcript;
  die Bezeichner des Forks sind danach weg. Fuer `cron`/`flush` gilt derselbe Guard.
- **Repro:** `repros/b1_subagent_checkpoint.py`
  ```bash
  cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 /home/jo/.hermes/cache/scratch/r30/laneB/repros/b1_subagent_checkpoint.py
  ```
  Gemessen:
  ```
  context='subagent': return='' entries=0 hits=0
  context='primary': return='' entries=1 hits=1
  ```
  Gleiche Nachricht, gleiche DB-Frische: im Fork Kontext wird nichts gespeichert, der
  Aufruf sieht aber wie ein erfolgreicher v2-Checkpoint aus.
- **Fix-Idee:**
  Den `_darf_schreiben()`-Guard aus `on_pre_compress` entfernen (mindestens fuer
  `agent_context == "subagent"` freigeben, besser fuer den Checkpoint-Pfad gar nicht
  kontext-gaten). Die Origin `session:<fork-session-id>` isoliert den Eintrag bereits und
  wird von `prune_session_fakten` erfasst. `on_session_end`, `on_delegation` und
  `on_memory_write` duerfen ihren bisherigen Guard behalten. Regressionstest: Provider mit
  `initialize(..., agent_context="subagent")`, `on_pre_compress(MSG, require_checkpoint=True)`
  -> `entries == 1` (bzw. Pending bei write_approval).

---

### B2 — Staging-Fehler ohne `require_checkpoint` liefert v2-Erfolg `""` ohne Store/Pending — Test haelt das fest

- **Severity:** P3 (Randfall/Testluecke; Vertrags-/Durabilitaetsbehauptung falsch, Datenverlust nur im ohnehin best-effort Pfad)
- **Datei:Zeile:** `__init__.py:1593-1599`, `_hook_gate` `__init__.py:1055-1073`; Test `tests/test_checkpoint_v2.py:129-142` (v.a. Zeile 139)
- **Root Cause:**
  `_hook_gate` faengt jede Exception aus `_pending_write` ab, loggt eine Warnung und
  gibt trotzdem `False` zurueck. `on_pre_compress` unterscheidet dann nicht zwischen
  „gestaged“ und „Staging fehlgeschlagen“; bei `require_checkpoint=False` steht nur
  `return ""` (Zeile 1599), bei `require_checkpoint=True` wirft es korrekt `RuntimeError`.
  Die v2-Doku im Modul sagt aber: „Jeder Fehler wirft ... Ein Rueckgabewert `""` heisst
  damit: Bezeichner sind durabel gespeichert — bzw. bei aktivem memory.write_approval
  durabel als Pending-Record vorgemerkt“ (`__init__.py:1567, 1572-1580`). Mit
  `write_approval` an und vollem Pending-Disk ist weder Store noch Pending vorhanden,
  trotzdem gibt der Aufruf `""` (Erfolg) zurueck. Der Host unterdrueckt Exceptions im
  nicht-required Pfad ohnehin (`conversation_compression.py:2893`), ein Werfen waere also
  gefahrlos. Der Test `test_require_checkpoint_und_staging_fehler_wirft` schreibt
  `assert prov.on_pre_compress(MSG) == ""` nach dem Staging-Fehler als Sollzustand fest.
- **Repro:** `repros/b2_staging_failure_best_effort.py` (Fake-`write_approval` an,
  `_pending_write` wirft `OSError("Platte voll")`)
  ```bash
  cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 /home/jo/.hermes/cache/scratch/r30/laneB/repros/b2_staging_failure_best_effort.py
  ```
  Gemessen:
  ```
  require=False -> ''
  entries: 0 pending files: 0
  require=True -> raised RuntimeError fts5_memory: Checkpoint weder gespeichert noch vorgemerkt
  ```
- **Fix-Idee:**
  `_hook_gate` dreiwertig machen (`write`, `staged`, `failed`) oder bei Staging-Fehler
  eine Exception bis `on_pre_compress` tragen; `on_pre_compress` muss dann auch ohne
  `require_checkpoint` werfen, statt `""` als Erfolg zu melden. Test in
  `test_checkpoint_v2.py:139` entsprechend auf `pytest.raises(...)` umstellen. (Der Host
  behandelt Exceptions ohne `require_checkpoint` weiterhin best-effort; kein Turn-Bruch.)

---

### B3 — Checkpoints nur exakt dedupliziert: wachsende Retries/Compactions sammeln ueberlappende Session-Zeilen und verdraengen echte Treffer

- **Severity:** P2 (falsches Verhalten mit Recallschaden; Workaround: manuelle Bereinigung/Prune)
- **Datei:Zeile:** `__init__.py:1589-1600`, `__init__.py:1616-1623`; Dedupe in `store.py:2238-2247`; Host-Anforderung `memory-provider-plugin.md:348-353`
- **Root Cause:**
  Der Checkpoint-Inhalt ist `"Session-Bezeichner vor Kompression: " + ", ".join(fakten)`.
  `Store.add` dedupliziert nur exakt denselben normalisierten Text pro `(hash, origin)`
  (`UNIQUE(hash, origin)`, `ON CONFLICT ... WHERE entries.valid_until <> ''`), es gibt
  weder Upsert noch Supersession alter Session-Checkpoint-Zeilen. Sobald die
  Bezeichnerliste waechst (genau der vom Host beschriebene Fall: Retry nach
  fehlgeschlagener Kompression mit leicht gewachsenem Transcript), entsteht eine neue
  Zeile mit Obermenge; jede weitere Compaction eine weitere. `on_session_end` schreibt
  mit eigenem Prefix (`"Session-Bezeichner am Ende: ..."`) noch eine weitere
  ueberlappende Zeile. Der Host verlangt ausdruecklich: „Checkpoints must be idempotent
  ... Key your archive writes by content (for example a transcript digest) and upsert, so
  retries and overlaps deduplicate instead of accumulating duplicate archives.“
  Folge: viele nahezu identische `session:<id>`-Treffer fuellen die Top-5-Suche und
  verdraengen den eigentlichen Skill-/Fakten-Treffer. Aufraeumen erst nach 90 Tagen via
  `prune_session_fakten`.
- **Repro:** `repros/b3_overlapping_checkpoints.py`
  ```bash
  cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 /home/jo/.hermes/cache/scratch/r30/laneB/repros/b3_overlapping_checkpoints.py
  ```
  Gemessen (1 echter Skill-Eintrag `dovecot.service ...`, 1 exakter Retry, dann 5
  wachsende Checkpoints + `on_session_end`):
  ```
  after exact retry: entries 2 -> 2 (dedupe works for identical set)
  entries total (1 manual + checkpoint rows): 8
  search('dovecot.service', limit=5) origins:
     session:long-session | Session-Bezeichner vor Kompression: 8891, 8443, 6379, 5432, 22, dovecot.service, ngin
     session:long-session | Session-Bezeichner am Ende: 8891, 8443, 6379, 5432, 22, dovecot.service, nginx.servic
     session:long-session | Session-Bezeichner vor Kompression: 8891, 8443, 6379, 5432, dovecot.service, nginx.se
     session:long-session | Session-Bezeichner vor Kompression: 8891, 8443, 6379, 5432, 22, dovecot.service, ngin
     session:long-session | Session-Bezeichner vor Kompression: 8891, 8443, 6379, dovecot.service, nginx.service,
  session checkpoint hits in top-5: 5; manual entry visible: False
  ```
  Der echte Eintrag (`skills/mail/SKILL.md`) ist aus den Top-5 verschwunden.
- **Fix-Idee:**
  Pro Session einen stabilen Checkpoint-Schluessel verwenden und upserten:
  z.B. feste Origin `session:<id>:checkpoint` + `replace_origins`/Update der einen Zeile,
  oder Identifier sortieren und neue Obermenge als Ersatz (alte Zeile superseden/loeschen).
  `on_session_end` entweder denselben Schluessel ersetzen lassen oder als eigene,
  deduplizierte Zeile mit stabilem Set fuehren. Regressionstest: 5 wachsende
  `on_pre_compress`-Aufrufe + `on_session_end` -> hoechstens 1–2 Session-Zeilen, Suchtop-5
  enthaelt den Skill-Treffer weiterhin.

---

### B4 — `on_delegation` schreibt Bloecke einzeln ohne Transaktion und verschluckt Fehler — halbe Delegation bleibt stumm

- **Severity:** P3 (Randfall I/O-Fehler; partieller, nicht markierter Verlust)
- **Datei:Zeile:** `__init__.py:1553-1565`
- **Root Cause:**
  `on_delegation` zerlegt das Ergebnis in bis zu 4 Bloecke und ruft fuer jeden Block
  einzeln `store.add(...)` auf (jeweils eigene Transaktion). Die umgebende
  `try/except Exception` (Zeile 1564-1565) loggt nur `debug` und schluckt jeden Fehler.
  Scheitert Block 2, bleibt Block 1 gueltig gespeichert, Bloecke 3–4 fehlen, der Host
  bekommt keinen Fehler und es gibt keine Markierung „unvollstaendig“. Bei aktivem
  `write_approval` gilt dasselbe fuer das Staging pro Block: ein Staging-Fehler mitten
  in der Schleife ueberspringt nur diesen Block (`continue`), die uebrigen werden
  gestaged.
- **Repro:** `repros/b4_delegation_partial.py` (Store-`add` wirft beim 2. Aufruf `OSError`)
  ```bash
  cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 /home/jo/.hermes/cache/scratch/r30/laneB/repros/b4_delegation_partial.py
  ```
  Gemessen:
  ```
  chunks planned: 4 add calls attempted: 2
  rows stored: 1
  first stored content head: Delegation: Pruefe Ports

  Zeile 0000: Inhalt Inhalt Inhalt I
  exception raised to host: none
  ```
- **Fix-Idee:**
  Alle Bloecke mit `add_many` (oder einer expliziten Schreibtransaktion) atomar
  schreiben; schlaegt sie fehl, bleibt nichts Halbes. Falls best-effort gewollt ist:
  Fehler auf WARNING loggen und/oder einen „partial delegation“-Marker schreiben, statt
  still zu schlucken. Bei `write_approval` alle Bloecke als einen Pending-Record oder
  zumindest mit Fehler-Continue-Handling stagen.

---

### B5 — `on_session_end` verbirgt Schreibfehler auf DEBUG — Session-Fakten gehen unsichtbar verloren, Host-WARNING entfaellt

- **Severity:** P3 (Randfall/Beobachtbarkeit; best-effort Hook, aber stiller Datenverlust)
- **Datei:Zeile:** `__init__.py:1613-1625` (catch Zeile 1624, `logger.debug` Zeile 1625)
- **Root Cause:**
  `on_session_end` kapselt Extraktion und `store.add` in `try/except Exception` und loggt
  nur auf DEBUG. Damit erreicht eine Exception nie den Host. Der Host ruft
  `_each_provider("on_session_end failed", ..., level=logging.WARNING, exc_info=True)`
  (`memory_manager.py:656-657`), wuerde einen Fehler also mit Traceback auf WARNUNG
  protokollieren und den Turn trotzdem nicht brechen. Durch das Verschlucken im Plugin
  entfaellt diese Warnung; bei readOnly/kaputter DB/Platte voll verschwinden die
  Session-Bezeichner lautlos. Dieselbe stille Schwaeche haben `on_delegation`
  (B4) und `on_memory_write` (catch `debug`), dort loggt der Host zwar auch nur
  DEBUG, das Plugin koennte aber selbst WARNING loggen.
- **Repro:** `repros/b5_session_end_silent.py` (Store readOnly mit Seed-Eintrag)
  ```bash
  cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 /home/jo/.hermes/cache/scratch/r30/laneB/repros/b5_session_end_silent.py
  ```
  Gemessen:
  ```
  on_session_end returned normally (None), no exception
  stored entries after call: ['seed']
  log levels emitted: [..., ('DEBUG', 'fts5_memory on_session_end: attempt to write a readonly database')]
  ```
- **Fix-Idee:**
  `on_session_end`-Fehler propagieren lassen (Host faengt auf Provider-Ebene mit WARNING
  ab, Turn bleibt sicher) oder mindestens `logger.warning` mit Session-ID/Origin loggen.
  Fuer `on_delegation`/`on_memory_write` analog WARNING statt DEBUG, damit stille
  Schreibverluste sichtbar werden.

---

### Widerlegt

1. **Endlosschleife/Explosion in `_chunk_text` bei `size<=0` oder Riesenzeile**
   - Guard `size = max(1, int(size))` haelt; gemessen:
     `size 0 -> 6 blocks ['a','b','c']`, `size -5 -> 6 blocks`, `size 1 -> 6 blocks`;
     `200k` einzelne Zeile -> 167 Bloecke in 0,001 s. Kein Endloslauf.
2. **Quadratische Regex in `_extract_identifiers` auf riesigen Eingaben**
   - Pfad-Regex ist auf `{6,120}` begrenzt; gemessen:
     `"/"*100000 -> 0,045 s`, `"/"*500000 -> 0,229 s`,
     `"a"*1_000_000 + " port 8891" -> 0,034 s`,
     `("a"*100 + ".service ")*1000 -> 0,003 s`. Keine auffaellige Explosion.
3. **Unicode-/Laengenfehler mit Lone Surrogates**
   - `json.loads('{"role":"user","content":"dovecot.service \\ud800 Port 8891"}')`:
     `_extract_identifiers` liefert `['8891', 'dovecot.service']`; `on_pre_compress`
     liefert `''`, `entries=1`, keine Exception. Kein Unicode-Fehler.
4. **Tool-Rollen/`tool_calls` gelangen in den v2-Checkpoint**
   - Host `_direct_messages_for_pre_compress_memory` (`conversation_compression.py:1823-1843`)
     entfernt `role not in {user, assistant}`, entfernt `tool_calls` von Assistant-
     Nachrichten und filtert vorherige Summaries (`_compressed_summary`); der Provider
     liest in `_messages_text` nur `content` (String oder Text-Parts) und ignoriert
     `tool_calls`. Gemessen an direkter Rohliste:
     `messages_text` = `'Prosa\ntool output Port 7777 /etc/x.conf'` (nur content, kein
     tool_calls-Payload). Im echten Host-v2-Pfad werden Tool-Rollen nie uebergeben; ein
     direkter Provider-Aufruf mit Rohliste ist der dokumentierte v1-Fallback, kein
     Host-v2-Leak.
5. **Origin/Scope/passender Prune fuer Checkpoint-Eintraege**
   - `session:`/`delegation:` sind in `SAMMELTOPF_PRAEFIXE` (`store.py:3023`);
     `prune_session_fakten` (`store.py:3238-3241`) loescht `origin LIKE 'session:%'` und
     `'delegation:%'` aelter als die Grenze. Gemessen an alter Zeit (`created_at='2020-01-01...'`,
     `tage=90`): `{'session_fakten': 2, 'meta_probe': 0, 'tote_verweise': 0}`, uebrig
     bleibt nur `['skills/x/SKILL.md']`. Passend.
6. **`on_memory_write` spiegelt add/replace/remove falsch oder doppelt Datei-Fakten**
   - `repros/w_on_memory_write_sanity.py`: Datei-Twin `add` -> `entries: 1` (kein
     Duplikat), neuer `add` -> `entries: 2`, `replace` + `remove` -> am Ende nur der
     Datei-Twin uebrig; file-twin-Erkennung (0.1.69) und `forget_content(previous,
     origin="memory-tool")` arbeiten wie beabsichtigt. Kein Defekt gefunden.
7. **Hooks schreiben nach `shutdown()` / Close-WAL-Interferenz**
   - Kein Host-Pfad ruft Provider-Hooks nach `shutdown_all()`: `shutdown_all` drainiert
     zuerst den Executor (`memory_manager.py:888-892`), `shutdown_memory_provider` ruft
     `on_session_end` strikt vor `shutdown_all` (`run_agent.py:880-885`), Soft-Release
     verliert gegen Session-End via `claim_teardown`. Der latente Lazy-Reopen in
     `_store_instance()` (`__init__.py:2473-2499`) waere nur bei direktem API-Missbrauch
     erreichbar; kein reproduzierbarer Host-Bug.
8. **„Checkpoint ohne Bezeichner = sofort Fehler“**
   - `on_pre_compress([])` bzw. Prosa ohne Identifier schreibt nicht und liefert `""`;
     das ist in `DESIGN.md:101,157` und `tests/test_checkpoint_v2.py:95-102`
     (`test_ohne_bezeichner_kein_schreibvorgang`) als Produktentscheidung festgehalten
     (Bezeichner-Rettung, kein Volltext-Archiv). Kein separater Defekt; der harte
     Vertragsbruch liegt in B1 (Bezeichner vorhanden, Fork schreibt trotzdem nicht).

## Lane C — Config-Flaeche, Grenzen, Profil-Isolation

Repro-Skripte (alle unter `/home/jo/.hermes/cache/scratch/r30/laneC/`, nur tmp-Homes, LIVE-DB unberuehrt):
- `probe.py` (Abschnitte A–N) → `probe_out.txt`
- `probe2.py` (H3, D2, F2, C5b)
- `probe3.py` (W1)
- `probe4.py` (dbPath-Grenzfaelle)
Lauf: `cd /home/jo/dev/plugins/fts5_memory && env -u PYTHONPATH ~/.hermes/hermes-agent/venv/bin/python3 <skript>`
Baseline-Suite: 954 Tests, rc=0.

---

### C1: `write_config_fields` uebernimmt die ungepruefte Rohsektion aus config.yaml in die laufenden Settings; `None` loescht nur die Datei, nicht den Laufzeitwert

- **Severity:** P1
- **Datei:Zeile:** `__init__.py:1258` (`self._settings.update(abschnitt)`), `__init__.py:1224-1226` (`None`-pop), `__init__.py:1218-1220`
- **Root Cause:** Nach `_save_config(cfg)` wird nicht der validierte Stand (`_load_settings()`), sondern `abschnitt` — das komplette, rohe Dict aus `config.yaml` inklusive aller nicht angetasteten Altkeys — in `self._settings` gemerged. Werte, die `_load_settings` beim Start noch verworfen/normalisiert hat (`dbPath` relativ, `maxHits` 999, `prefetchTokens: "400 Tokens"`, `includeSources`-Liste), landen so unvalidiert im laufenden Provider. Ausserdem entfernt `self._settings.update()` keine Keys: ein per `None` geloeschter Config-Key bleibt mit seinem alten Wert aktiv. Test `test_r26_provider.py::test_write_config_fields_wirkt_auf_die_instanz` prueft nur den Setz-Fall, nicht Clear/Altlasten.
- **Repro:** `probe.py` Abschnitt D + `probe2.py` Abschnitt D2. Gemessen:
  - `D before settings dbPath: .../d.db maxHits: 5 prefetchTokens: 350`
  - `D after  settings dbPath: relativ.db maxHits: 999 prefetchTokens: 400 Tokens includeSources: ['skill']`
  - `D status dbPath: relativ.db is_available: False reason: dbPath zeigt auf keine Datei: relativ.db ...`
  - `D2 before dbPath: .../d2.db` → nach `write_config_fields({"enabled": True})`: `dbPath: relativ.db`; `p.prefetch("fakt 4711")` liefert `len=0`, im CWD entstehen `relativ.db`, `relativ.db-wal`, `relativ.db-shm`; `richtige_db_hat_treffer: False`.
  - Clear: `prefetchTokens` von 1000 per `None` geloescht → `settings: 1000`, `status: 1000` (Datei ist leer).
- **Fix-Idee:** Nach dem Speichern `self._settings = _load_settings()` (oder neu validieren + Env erneut anwenden); geloeschte Keys daraus entfernen; `abschnitt` nie roh in Laufzeit-Settings mergen. Test fuer Clear und fuer Altlast-Invalidwerte ergaenzen.

---

### C2: Env-Override verliert nach `write_config_fields` seinen Vorrang im laufenden Provider

- **Severity:** P2
- **Datei:Zeile:** `__init__.py:1258` (Merge) gegen `__init__.py:605-634` (Env-Loop in `_load_settings`)
- **Root Cause:** Env-Overrides (`FTS5_MEMORY_DB/TOKENS/MAX_HITS`) werden nur in `_load_settings` angewandt. `write_config_fields` schreibt den Config-Wert in `abschnitt` und merged ihn via `update(abschnitt)` in `self._settings`; danach gilt der Config-Wert, obwohl die Env-Variable weiter gesetzt ist. `get_status_config()` meldet dann nicht mehr den Effektivwert.
- **Repro:** `probe.py` Abschnitt D (Env-Teil). Gemessen:
  - `D env load prefetchTokens: 400`
  - `D provider initial env: 400`
  - nach `write_config_fields({"prefetchTokens": 350})` bei `FTS5_MEMORY_TOKENS=400`: `D after write with env=400 live: 350 status: 350`
- **Fix-Idee:** Nach dem Schreiben Settings neu aus `_load_settings()` (inkl. Env) aufbauen; Status nie aus geschriebener Rohsektion ableiten.

---

### C3: `FTS5_SNIPPET_ANCHOR` ist als `env_fallbacks` deklariert, wird aber von der Laufzeit ignoriert; Dashboard zeigt den falschen Effektivwert

- **Severity:** P2
- **Datei:Zeile:** `config_schema.py:86` (`env_fallbacks=("FTS5_SNIPPET_ANCHOR",)`), `__init__.py:606-607` (Env-Loop kennt nur dbPath/prefetchTokens/maxHits), `__init__.py:1857-1858` (`or os.environ.get(...)` ist unerreichbar, weil `self._settings` immer `"coverage"` enthaelt)
- **Root Cause:** `_load_settings` befuellt `snippetAnchor` immer aus DEFAULTS (`"coverage"`), der Env-Fallback steht nur im `prefetch()`-Ausdruck und wird durch den truthy Default verdeckt. Das deklarative Schema verspricht den Env-Fallback; das Dashboard (`plugins/memory/config_schema.py` + `web_routers/memory_providers.py:_read_field`, Z. 219-221) liest `env_fallbacks` und zeigt `seltenheit` an, waehrend `prefetch()` coverage rechnet. README Z. 64 listet `FTS5_SNIPPET_ANCHOR` nicht (zusaetzliche Diskrepanz Schema/README).
- **Repro:** `probe.py` Abschnitt E. Gemessen: `E load snippetAnchor with env=seltenheit: coverage`; `prefetch()` rief `term_seltenheit` nicht (`E prefetch called term_seltenheit: False outlen: 60`). (`term_seltenheit` war zur Messung auf einen Recorder umgebogen; kein Treffer-Aufruf.)
- **Fix-Idee:** Entweder `FTS5_SNIPPET_ANCHOR` in die Env-Loop in `_load_settings` aufnehmen (inkl. Select-Validierung), oder Deklaration + toten Env-Zweig entfernen und README/Schema synchronisieren.

---

### C4: `snippetAnchor` wird ausserhalb des Dashboards nicht gegen die Select-Optionen validiert; Bool-Felder nehmen beliebige native Typen an

- **Severity:** P3
- **Datei:Zeile:** `config_schema.py:79-86` (KIND_SELECT, Optionen coverage/seltenheit) vs. `__init__.py:1105-1106` (CONFIG_FELDER `"type": "text"`), `__init__.py:1251-1252` (Writer-Else: `str(wert)`), `__init__.py:548-598` (Loader ohne Select-Pruefung), `__init__.py:1230-1239` (Bool: nur Strings werden geprueft, sonst `bool(wert)`)
- **Root Cause:** Nur der Web-Writer (`web_routers/memory_providers.py:_coerce_field_value`) erzwingt `allowed_values`. `write_config_fields`, `save_config` (CLI/Setup) und `_load_settings` akzeptieren jeden String fuer `snippetAnchor`; `prefetch()` behandelt alles ausser `"seltenheit"` still als coverage. Das Legacy-`get_config_schema()` liefert `{"type": "text"}` ohne Choices, `test_config_schema.py::test_legacy_get_config_schema_agrees` vergleicht nur Defaults. Auch Bool-Felder akzeptieren int/list (`readOnly: 2` → True, `profileIsolation: []` → False).
- **Repro:** `probe.py` Abschnitt F + `probe2.py` F2. Gemessen:
  - `F writer accepted snippetAnchor: irgendwas`
  - `F loader snippetAnchor invalid -> irgendwas _CONFIG_FEHLER: None`
  - `F legacy schema snippetAnchor: {"key": "snippetAnchor", ..., "default": "coverage", "type": "text"}`
  - `F2 native bool coercion -> readOnly: True profileIsolation: False`; `F2 snippetAnchor int -> '123'`
- **Fix-Idee:** Zentrale Validierung fuer Select- und Bool-Felder in `_load_settings` und `write_config_fields`; `CONFIG_FELDER` mit `choices`/`enum` versehen und im Legacy-Schema ausgeben; `bool`-Zweig nur echte bools/erkannte Strings akzeptieren.

---

### C5: `is_available()` prueft vor `_bind_profile()` die Default-DB, nicht die Profil-DB — bei `profileIsolation: true` falsche Verfuegbarkeit

- **Severity:** P2
- **Datei:Zeile:** `__init__.py:1324-1392` (`is_available` nutzt `self._settings["dbPath"]`), Profilbindung erst `__init__.py:1408` → `_bind_profile` `1413-1436`; Host-Aufrufreihenfolge `agent/agent_init_memory_provider.py:78` (`is_available()`) vor `initialize()`
- **Root Cause:** `register()`/Loader baut den Provider mit Default-`dbPath`; `initialize()` bindet erst danach per `_bind_profile` auf `<hermes_home>/fts5_memory/memory.db`. Der Core fragt aber vorher `is_available()` und entscheidet damit ueber die Default-DB, nicht ueber die gebundene Profil-DB. Folgen gemessen: (H1) fehlende Default-DB → `is_available` legt sie an, obwohl Isolation aktiv ist; (H2) kaputte Default-DB (0 Byte) + gesunde Profil-DB → Provider wird abgelehnt (Profil-Recall faellt komplett aus); (H3) gesunde Default-DB + 0444-Profil-DB → `is_available=True`, nach `initialize()` scheitert jedes `add()` mit `attempt to write a readonly database` (R25-1 fuer isolierte Profile wieder offen).
- **Repro:** `probe.py` Abschnitt H + `probe2.py` H3. Gemessen:
  - `H1 default missing + isolated profile DB exists: available= True default_db_created= True default_size= 4096`
  - `H2 default 0-byte + isolated profile DB healthy: available= False reason= 'DB ohne Schema (0 Byte): .../Hheim/fts5_memory/memory.db — leer oder abgeschnitten'`; nach manuellem `initialize`: `profile_loads= 1`, `dbPath=.../Hprof/fts5_memory/memory.db`
  - `H3 is_available (default healthy): True`, `H3 bound dbPath: .../prof/...`, `H3 profile writable: False`, `H3 add raised: OperationalError attempt to write a readonly database`
- **Fix-Idee:** Profilpfad vor der Verfuegbarkeitspruefung deterministisch aus `dbPath`+`profileIsolation` ableiten (ohne mutation), oder `is_available` mit `hermes_home`/gebundenem Pfad aufrufen; Tests fuer isolierte Profile mit fehlender/kaputter Default-DB und 0444-Profil-DB ergaenzen.

---

### C6: `is_available()` legt bei fehlender Default-DB Datei+Schema+WAL an

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:1333-1334` (Default-Pfad von der „keine Datei“-Pruefung ausgenommen) → `1376-1377` `_store_instance()` → `Store(...)` RW
- **Root Cause:** Die R22-B1-Pruefung gilt nur fuer `pfad != DEFAULTS["dbPath"]`. Bei fehlender **Default**-DB faellt `is_available()` auf den RW-Store-Aufbau durch und materialisiert die DB. Das widerspricht dem eigenen Test-Docstring (`test_r25_is_available.py`: „nichts anlegen“) und `MemoryProvider.is_available` („check config/deps only“); der Test deckt nur den expliziten Pfad via `FTS5_MEMORY_DB` ab (`test_r22_writer_marker.py:100-108`).
- **Repro:** `probe.py` Abschnitt G (monkeypatch von `DEFAULT_DB` **und** `DEFAULTS["dbPath"]`). Gemessen:
  - `G readOnly=False: is_available=True default_db_exists=True size=4096 wal=True reason='fts5_memory ist nicht verfuegbar'`
  - `G readOnly=True: is_available=False default_db_exists=False size=None wal=False reason='OperationalError: unable to open database file'`
- **Fix-Idee:** Fehlende DB im Probe-Pfad grundsaetzlich nicht oeffnen; frischen Store erst in `initialize()` oder explizit anlegen. Test fuer fehlende Default-DB mit/ohne `readOnly` ergaenzen.

---

### C7: Nicht-dict `fts5Memory`-Sektion wird still auf DEFAULTS zurueckgesetzt — kein `_CONFIG_FEHLER`/Log

- **Severity:** P2
- **Datei:Zeile:** `__init__.py:533-535` (`section = ... or {}`, `_CONFIG_FEHLER = None`), `__init__.py:548` (`if isinstance(section, dict)` ohne `else`)
- **Root Cause:** `load_config_readonly()` liefert ein Dict, aber `memory.fts5Memory` kann YAML-seitig String/Liste sein (z. B. `fts5Memory: "readOnly: true"`). `or {}` bleibt truthy, `_CONFIG_FEHLER` wird auf `None` gesetzt, und der `isinstance`-Guard ueberspringt die gesamte Sektion ohne Warnung. Anders als bei einem `load_config_readonly`-Exception-Fall (R22-B2) ist der Konfigurationsfehler unsichtbar; `read_config_fields` (`1193-1197`) verschluckt ihn ebenfalls (Exception → `werte={}`). Ein beabsichtigtes `readOnly` kann so still False bleiben.
- **Repro:** `probe.py` A/A2 + `probe2.py` C5b. Gemessen:
  - `A1 _CONFIG_FEHLER: None`, `A1 readOnly: False maxHits: 5` (bei `fts5Memory: "kaputt"`)
  - `A2 list section _CONFIG_FEHLER: None readOnly: False`
  - `C5b string section: configError= None readOnly= False`
  - Gegenprobe: `{"memory": "kaputt"}` → `configError= "AttributeError: 'str' object has no attribute 'get'"` (dort sichtbar).
- **Fix-Idee:** Bei nicht-dict `section` `_CONFIG_FEHLER` setzen + einmalig warnen (wie im `except`-Zweig); `read_config_fields` denselben Fehler sichtbar machen.

---

### C8: Typ-/Grenzvalidierung in `_load_settings` weicht vom Writer ab: Float-Truncation und stumm ignorierte ungueltige Bools

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:565-598` (Konvertierung `ziel(value)` ohne `is_integer`-Pruefung; Bool-Zweig `575-583` ohne `else`-Warnung) vs. `__init__.py:1268-1281` (`_ganzzahl` lehnt `2.9` ab) und `1230-1239` (Writer wirft bei ungueltigem Bool-String)
- **Root Cause:** `_load_settings` konvertiert `prefetchTokens: 2.9` per `int(2.9)` zu `2` (still abgeschnitten), der Writer lehnt denselben Wert mit `ValueError` ab. Umgekehrt wird `readOnly: "vielleicht"` (oder `profileIsolation: 2`) im Loader ohne Warnung/Log verworfen — der Writer wirft. Die Validierungs-Paritaet „jede Grenze in allen Eingaengen gleich“ ist damit fuer Typen nicht gegeben.
- **Repro:** `probe.py` Abschnitte B/C. Gemessen:
  - `B readOnly: False profileIsolation: False queryLog: True _CONFIG_FEHLER: None` (keine Warnung)
  - `B writer ValueError: readOnly muss true oder false sein, bekam 'vielleicht'`
  - `C config prefetchTokens(2.9): 2 maxHits(19.9): 19`
  - `C writer prefetchTokens 2.9 -> ValueError: prefetchTokens muss eine ganze Zahl sein, bekam 2.9`
- **Fix-Idee:** Fuer `int`-Keys im Loader `float` mit `is_integer()` bzw. String-`int()` strikt pruefen (`_ganzzahl` wiederverwenden, inkl. Grenzen); Bool-Zweig mit `else: logger.warning(...)` (und `_CONFIG_WARNUNG`) abschliessen.

---

### C9: `HOME` vs. `HERMES_HOME`: Default-Store, `_hermes_home()` und `_profile_db_path()` sind auf `~/.hermes` festgenagelt

- **Severity:** P2
- **Datei:Zeile:** `store.py:70` (`DEFAULT_DB = ~/.hermes/...`), `__init__.py:902-908` (`_hermes_home`), `__init__.py:360` (`_profile_db_path` default_home), `__init__.py:1457-1459` (`_warn_shared_profile` default_home), `__init__.py:1655-1658` (`backup_paths` `home = _hermes_home()`)
- **Root Cause:** Der Host fuehrt `hermes_home` aus `HERMES_HOME`/Profil (Contract `agent/memory_provider.py:124`: „never hardcode ~/.hermes“). Plugin-Standardpfad und die Default-Home-Erkennung leiten sich aber aus `os.path.expanduser("~")/.hermes` ab. Bei `HERMES_HOME=/custom` (HOME unveraendert): (1) Default-Profil wird als fremdes Profil behandelt — mit Isolation `true` bindet es auf `/custom/fts5_memory/memory.db` statt des historischen `~/.hermes/...` (bestehende Fakten fehlen); mit Isolation `false` warnt `_warn_shared_profile` faelschlich fuer das Default-Profil. (2) `backup_paths()` haelt den Store in `~/.hermes` fuer „innerhalb HERMES_HOME“ und deklariert ihn nicht, waehrend `hermes backup` ueber das echte `/custom` laeuft → Store fehlt im Backup.
- **Repro:** `probe.py` Abschnitt N (`DEFAULT_DB`/`DEFAULTS["dbPath"]` auf tmp/hom/.hermes, `HERMES_HOME=tmp/Ncustom`). Gemessen:
  - `N _hermes_home(): .../Nhome/.hermes custom HERMES_HOME: .../Ncustom`
  - `N _profile_db_path(default host home=custom_home): .../Ncustom/fts5_memory/memory.db`
  - `N isolation bound dbPath for custom default home: .../Ncustom/fts5_memory/memory.db`
  - `N warning for custom default home: ['... Profil-Home .../Ncustom nutzt ohne profileIsolation die gemeinsame Store-Datei .../Nhome/.hermes/fts5_memory/memory.db ...']`
- **Fix-Idee:** Default-Home ueber `hermes_constants.get_hermes_home()` (bzw. durchgereichtes `hermes_home`/`DEFAULT_DB`-Kontext) bestimmen; `DEFAULT_DB` aus `get_hermes_home` ableiten (bzw. beim Init auswerten), `_profile_db_path` und `backup_paths` denselben Default verwenden.

---

### C10: `_warn_shared_profile` warnt falsch — pro-Profil-`dbPath` und Symlink auf Default-Home

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:1453-1472`
- **Root Cause:** Die Warnung entscheidet nur anhand `hermes_home != default_home` und `ziel != DEFAULT_DB`; sie prueft nicht, ob der aktuell effektive `dbPath` (`aktuell`) tatsaechlich die gemeinsame Datei ist. (W1) Ein Provider mit bereits profil-spezifischem `dbPath` (z. B. `FTS5_MEMORY_DB=<profil>/fts5_memory/memory.db`, README Z. 87) aber `profileIsolation: false` warnt „nutzt die gemeinsame Store-Datei <genau dieser Profil-Datei>“. (J) Ein Symlink auf das Default-Home wird als Nicht-Default-Profil gewertet (`abspath`/String-Vergleich, kein `realpath`), obwohl physisch dieselbe DB; `_profile_db_path` liefert dann `link/fts5_memory/memory.db` (realpath == DEFAULT_DB) und mit Isolation loest `_bind_profile` unnoetig einen Rebind/Schliessen des Stores aus.
- **Repro:** `probe3.py` W1 + `probe.py` J/I. Gemessen:
  - `W1 global-configured per-profile dbPath, warning emitted: True ['... nutzt ohne profileIsolation die gemeinsame Store-Datei .../profX/fts5_memory/memory.db ...']`
  - `J symlink-to-default-home warned: True`; `I symlink-to-default: .../Ilink/fts5_memory/memory.db phys_same= True`
- **Fix-Idee:** `realpath`/`samefile` fuer Home- und DB-Vergleich; Warnung nur wenn `realpath(aktuell) == realpath(DEFAULT_DB)` (und nicht bereits isoliert). Fuer Symlink-Default-Home `DEFAULT_DB` binden ohne Rebind.

---

### C11: `_pruefe_dbpfad` akzeptiert NUL-Bytes und Verzeichnis-Suffixe („/“ am Ende)

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:447-461`
- **Root Cause:** `os.path.isdir("/tmp/newdir.db/")` ist fuer einen nicht existierenden Pfad `False`, NUL-Bytes lassen `isdir` still `False` liefern. Beide Pfade passieren die Pruefung, werden gespeichert, koennen aber von SQLite/`os.makedirs` nie als Datei geoeffnet werden (`ValueError: embedded null byte` bzw. `unable to open database file`).
- **Repro:** `probe.py` K. Gemessen: `K accepted: '/tmp/x\x00y.db' -> '/tmp/x\x00y.db'`; `K accepted: '/tmp/newdir.db/' -> '/tmp/newdir.db/'`. (Kontrast: `'/tmp/mode=memory/x.db'` wird abgelehnt.)
- **Fix-Idee:** `"\x00" in pfad` ablehnen; Pfad mit `/` endet oder `os.path.basename` leer ablehnen; ggf. `os.path.normpath` und Endung/Dateinamenscharakter pruefen.

---

### C12: `includeSources: "all"`/unbekannte Quelle wird nicht beim Laden/Schreiben behandelt, sondern bei jeder Suche erneut verwarnt

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:565-567` (Laden uebernimmt `_quellen_liste` roh, kein Known-Source-Check, kein `_CONFIG_FEHLER`), `__init__.py:1227-1228` (Writer ebenso), `__init__.py:496-518` (Warnung im Query-Pfad)
- **Root Cause:** Unbekannte Eintraege werden bewusst erst in `_erlaubte_quellen` beim Suchen gefiltert; das ist pro Aufruf (`prefetch` und jedes Tool) ein neues `logger.warning`. `includeSources: "all"` (bzw. Tippfehler, `true`) bleibt in `self._settings` und in `get_status_config()` als Wert stehen, erzeugt aber pro Turn eine Warnzeile. `all` ist nicht in `QUELLEN` und wird als „keine bekannte Quelle“ gemeldet, obwohl das Ergebnis „alle Quellen“ ist. Testabdeckung: `test_r18_config.py` prueft nur gueltige Listen/Strings, nicht `all`/unbekannt.
- **Repro:** `probe.py` M. Gemessen: `M loaded includeSources: 'all' _CONFIG_FEHLER: None`; `M warnings on 2 prefetch calls: 2 [...]` (identische Warnung pro Aufruf).
- **Fix-Idee:** `all`/leere Liste explizit als „alle“ normalisieren (`""`); unbekannte Eintraege beim Laden/Writer einmalig warnen (oder `ValueError` im Writer), unbekannte Namen aus dem gespeicherten/sichtbaren Wert entfernen oder als Warnung `_CONFIG_WARNUNG` sichtbar machen.

---

### C13: Wiederholtes `initialize()` auf derselben Instanz bindet nicht auf das neue Profil um

- **Severity:** P3
- **Datei:Zeile:** `__init__.py:1415-1436` (`_bind_profile`), Guard `aktuell == abspath(DEFAULT_DB)` nach bereits mutiertem `self._settings["dbPath"]`
- **Root Cause:** `_bind_profile` mutiert `self._settings["dbPath"]` beim ersten Profil (`profA`). Beim zweiten `initialize(..., hermes_home=profB)` ist `aktuell` `profA/...` ≠ `DEFAULT_DB`, daher bricht `_bind_profile` als „bewusst konfiguriert“ ab und bleibt auf `profA`. Der Host verhindert aktuell Rebind einer Instanz an ein anderes Profil (`agent/memory_provider.py:88-102`, `memory_manager.py:949`), aber der Plugin-Code selbst (Kommentar Z. 1254-1257 „Profilwechsel im selben Prozess“ und Test `test_hunt_r4.py::test_r46_rebind_schliesst_alten_store`) legt die Bindung nicht als einmalig fest; jeder direkte Aufrufer/Caller, der `initialize` erneut aufruft, bekommt still die alte Profil-DB (Cross-Profile-Daten).
- **Repro:** `probe.py` L. Gemessen: `L after A: .../LprofA/.../memory.db`; `L after B: .../LprofA/.../memory.db expected: .../LprofB/.../memory.db`.
- **Fix-Idee:** Ursprungspfad (vor erster Bindung) separat merken (`self._dbpath_vom_user` oder `_profile_bound`) und Rebind nur gegen diesen entscheiden; bei erneutem `initialize` mit anderem `hermes_home` neu binden (bereits implementierter Store-Close greift dann).

---

### Widerlegt

- **Config-Schema-Defaults/Keys/Typen vs. DEFAULTS/CONFIG_FELDER:** `test_config_schema.py` gruen; `CONFIG_SCHEMA` defaults (enabled true, readOnly false, prefetchTokens 350, maxHits 5, minScore 0.0, dbPath ~/…, snippetChars 250, toolMaxChars 6000, includeSources "", answerTypeBoost true, snippetAnchor coverage, answerTypeAnchor true, queryNormalize true, profileIsolation false, queryLog true) stimmen mit DEFAULTS ueberein; `CONFIG_FELDER`-Grenzen (0..4000/50, 1..20, 0..1/0.05, 0..4000/50, 200..200000/100) stimmen mit Schema-`info`-Texten. Host-`ProviderField` kennt derzeit keine `minimum/maximum/step`-Attribute; `step` wird nirgends als harte Grenze erzwungen (nur UI-Hinweis) — kein Defekt gegen die Spezifikation.
- **Numerische Grenzen in allen Eingaengen** (config.yaml, Env, Writer): negative/zu grosse Werte werden abgelehnt/verworfen und mit Warnung/DEFAULTS behandelt (`probe.py` B/C, Tests `test_r18_config.py`, `test_provider_edges.py`); `nan`/`inf` werden bei `minScore`/`_zahl` abgefangen (Tests `test_r18_proposals.py`); `bool` als Zahl wird in Loader/Writer/_ganzzahl abgelehnt. (Die Typabweichungen C8/C4 bleiben.)
- **dbPath-Validierung Basis:** `expanduser` (`~/…`), relativer Pfad, existierendes Verzeichnis, `:memory:`, `mode=memory`, Lone-Surrogat werden abgelehnt; Symlink auf Verzeichnis wird via `isdir` abgelehnt; Symlink auf Datei akzeptiert (`probe4.py`). NUR die Randfaelle C11 fehlen.
- **`is_available` auf bestehender DB:** 0-Byte-Datei bleibt 0 Byte, keine WAL; 0444-DB wird ohne `readOnly` als nicht verfuegbar gemeldet, mit `readOnly` als verfuegbar; gueltige DB bleibt in Groesse/mtime unveraendert (Tests `test_r25_is_available.py` + Baseline). Fehlende Datei **ohne** `readOnly` legt nur der Default-Pfad an (C6).
- **Profil-Pfad Default-Home:** Trailing Slash (`~/.hermes/`), `~/.hermes/.` und Elternverzeichnis-Fall verhalten sich wie dokumentiert (Default bleibt `DEFAULT_DB`; Eltern-Home bekommt eigenes Unterverzeichnis) — `probe.py` I. Relativer `hermes_home` wird gegen CWD aufgeloest (Host uebergibt absoluten Pfad, kein Host-Defekt).
- **`_CONFIG_FEHLER` bei Lesefehler der Datei:** Exception aus `load_config_readonly` setzt `_CONFIG_FEHLER`, loggt einmal und erscheint in `get_status_config()["configFehler"]` (Test `test_config_schema.py::test_status_config_meldet_config_fehler`, `test_r22_writer_marker.py::test_config_fehler_wird_gemeldet`). Nur der nicht-dict-Fall C7 entkommt.
- **`get_status_config`:** liefert effektive Werte aus `self._settings` (inkl. Env vor einem Write, Test `test_status_config_zeigt_effektive_werte`), `ausConfig` nur fuer bekannte DEFAULTS-Keys, `configFehler` nur bei gesetztem Fehler, keine Geheimnisse/Env-Werte ausser den nicht-geheimen Config-Feldern; `test_config_schema.py` gruen.
- **`read_config_fields`/`write_config_fields` Vertrag:** `values` nur explizit gespeicherte Keys, `placeholders` effektiv inkl. `dbPath` (R21-34, `test_runde18.py`); unbekannte Keys im Writer → `ValueError` (400); `None` loescht in der Datei (nur Laufzeit-Inkonsistenz C1); `write_config_fields` gibt `ValueError` bei kaputten Strings/Zahlen/Bool-Werten; `save_config` delegiert an `write_config_fields` (Test `test_r18_save_config_delegiert`).
- **Env-Overrides an sich:** Werden in `_load_settings` nach der Config angewandt, validiert (Grenzen, dbPath) und sind in `get_status_config` vor Writes wirksam (`probe.py` D env load 400); `FTS5_MEMORY_DB/TOKENS/MAX_HITS` decken sich mit README Z. 64 (nur `FTS5_SNIPPET_ANCHOR` aus C3 ist die Diskrepanz).
- **`includeSources` YAML-Liste/Komma/Gross-Kleinschreibung:** `_quellen_liste` normalisiert Listen/Komma/Quotes, `_erlaubte_quellen` case-insensitiv (Tests `test_r18_config.py` gruen); leer = alle. Unbekannte Namen/Tippfehler werden absichtlich verworfen, um Recall nicht still abzuschalten (R19-11); verbleibender Punkt ist nur die Warn-/Status-Behandlung C12.

## Lane D — Wellen 0.1.66–0.1.69 + R23-Restbestand

- Repo: `/home/jo/dev/plugins/fts5_memory`, HEAD `a9a34c0`, Version 0.1.69
- Baseline: `pytest tests -q --no-cov` → rc=0, 954 Tests (grün)
- Scratch: `/home/jo/.hermes/cache/scratch/r30/laneD/`
- Repro-Skripte: `repro_findings.py` → `repro_out.txt`; `followup_probe.py` → `followup_out.txt`;
  `copy_and_probe.py` → `copy_out.txt`; `d1_search.py` → `d1_search_out.txt`
- Live-DB wurde nur per `mode=ro` + `backup()` in `live_copy.db` kopiert; alle Messungen mit `Store`
  liefen ausschließlich auf Kopien/Scratch-DBs. Repo unverändert.

### D1 — Stale memory-tool-Spiegel werden von `drop_tool_duplicates` nie entfernt

- **Severity:** P1 (falsches/veraltetes Wissen wird dauerhaft als gültiger Fakt geliefert)
- **Datei:Zeile:** `store.py:3333-3366` (`has_file_twin`, `drop_tool_duplicates`), Aufruf `importer.py:407`
- **Root Cause:** `drop_tool_duplicates` löscht `memory-tool`-Zeilen nur, wenn ihr Hash zu einer **aktuell
  gültigen** Datei-Zeile (`valid_until=''`) passt (`store.py:3355-3356`). Sobald eine Datei-Zeile durch
  einen späteren Import geschlossen wurde (Fakt in MEMORY.md/USER.md geändert oder entfernt), bleibt
  der alte Spiegel als einzige gültige Zeile stehen. `has_file_twin` prüft nur gegen gültige
  Datei-Zeilen, daher werden solche Altfassungen auch nicht als Dublette erkannt.
- **Repro + Messung:** `repro_findings.py` Abschnitt D1; `d1_search.py`:
  - Live-Kopie: **35 gültige `memory-tool`-Zeilen**, davon **31 mit Hash-Treffer auf eine geschlossene
    Datei-Zeile**, **0 mit Treffer auf eine gültige Datei-Zeile**.
  - `drop_tool_duplicates([/home/jo/.hermes/memories/MEMORY.md, .../USER.md])` → **returned=0**,
    danach weiterhin **35 gültige `memory-tool`-Zeilen**.
  - Beispiel: die alte Datei-Zeile `id=92179` (Position 10, MEMORY.md) wurde geschlossen; die
    aktuelle Zeile an dieser Position ist `id=104886` (`Stage-Tool ...`). Die geschlossene alte
    Fassung existiert als gültiger Spiegel `id=92160` (`Live-Aufrufe eines Hermes-Plugins ...`).
    Suche `"Live Aufrufe eines Hermes Plugins code"` liefert `id=92160` und `id=97120` (beide
    `origin=memory-tool`, score -14.77/-13.66) als Treffer, obwohl der Text nicht mehr in MEMORY.md
    steht.
- **Fix-Idee:** Datei-Master konsequent durchsetzen: alle gültigen `memory-tool`-Zeilen entfernen,
  deren normalisierter Inhalt in **irgendeiner** Datei-Origin-Zeile (auch `valid_until<>''`) vorkam,
  oder `memory-tool`-Spiegel grundsätzlich beim Datei-Import bereinigen; Migration/Nachlauf für
  bestehende DBs (31 Altzeilen in der Live-Kopie). Test mit geschlossener Datei-Zeile statt nur mit
  gültigem Twin ergänzen.

### D2 — `on_memory_write` replace/remove entfernt die Datei-Origin-Fassung nicht

- **Severity:** P2 (sofort widersprüchliche Antworten; Workaround: Importer-Lauf)
- **Datei:Zeile:** `__init__.py:1968-1975` (`forget_content(previous, origin=TOOL_ORIGIN)`),
  `store.py:3271-3294` (`forget_content` mit `origin='memory-tool'`)
- **Root Cause:** Bei file-gebundenen Memories liegt der alte Fakt als Datei-Origin-Zeile
  (`origin=<...>/memories/MEMORY.md|USER.md`) vor, nicht als `memory-tool`-Zeile (seit 0.1.69 wird
  ein Twin-Spiegel beim `add` bewusst unterdrückt). `replace`/`remove` rufen `forget_content` aber
  nur mit `origin=TOOL_ORIGIN` auf; die Datei-Zeile bleibt gültig. Bei `replace` wird zusätzlich die
  neue Fassung als `memory-tool` gespiegelt (`has_file_twin(new)` ist noch false, weil der Importer
  die geänderte Datei noch nicht gelesen hat) → alte und neue Fassung sind gleichzeitig gültig.
  Bei `remove` bleibt der entfernte Fakt einfach suchbar. Das widerspricht dem eigenen Vertrag
  (`__init__.py:1945-1946`: replace/remove MÜSSEN den alten Eintrag entfernen).
- **Repro + Messung:** `repro_findings.py` Abschnitt D2:
  - `replace`: vorher 1 gültige Zeile `(file, "Kalter Fakt 7711...")`; nachher 2 gültige Zeilen:
    Suche `"Kalter Fakt 7711"` liefert `id=1 origin=MEMORY.md` **und** `id=2 origin=memory-tool`
    (`Neuer Fakt 7712`); Suche `"Neuer Fakt 7712"` liefert ebenfalls beide.
  - `remove`: nachher weiterhin `(id=1, origin=MEMORY.md, "Kalter Fakt 7711...")` gültig und per
    `search("Kalter Fakt 7711")` auffindbar.
- **Fix-Idee:** Datei-Origin beim Schreiben mitpflegen: `previous_content` auch gegen die zu
  `target` gehörende Datei-Origin-Zeile (`MEMORY.md` bzw. `USER.md`) schließen/löschen (oder einen
  gezielten `replace_origins` für genau diese Datei anstoßen). Test für Datei-Twin-`replace`
  (alt Datei-Origin, neu nicht in Datei) und Datei-Twin-`remove` ergänzen.

### D3 — `drop_tool_duplicates` verletzt den Schreibpfad-Rahmen (kein `_mark_dirty`, kein `@_heilt_io_fehler`)

- **Severity:** P3 (Marker-/Recovery-Vertrag + Sperrfehler ohne Retry)
- **Datei:Zeile:** `store.py:3345-3366`; Vergleich `forget_content` `store.py:3270/3288`
- **Root Cause:** Die neue Schreibmethode ruft weder `self._mark_dirty(conn)` auf noch trägt sie
  `@_heilt_io_fehler`. Ein DELETE auf `entries` kann damit auf einer als sauber gestempelten DB
  (`clean_shutdown='1'`, `.fts-check` passt) laufen, ohne den Marker zu entwerten. Nach einem
  Absturz vor `close()` überspringt der nächste Start `integrity_check()`. Zusätzlich fehlt der
  zentrale Retry/IO-Rahmen: bei kurzer Fremdsperre fliegt `OperationalError` sofort durch, während
  andere Schreibmethoden über den Dekorator retryen.
- **Repro + Messung:** `repro_findings.py` Abschnitt D3:
  - Nach sauberem `close()` Marker `'1'`; `drop_tool_duplicates` returned 1 → Marker bleibt `'1'`,
    `_stamp_matches()` ist danach `True`. Gegenprobe `forget_content(...)` setzt `'0:<pid>'`.
  - Frische DB, zweite Connection hält `BEGIN IMMEDIATE` 0,45 s; `busy_timeout=150` gesetzt:
    `drop_tool_duplicates` wirft `OperationalError: database is locked` nach **0,15 s** (kein Retry).
- **Fix-Idee:** `@_heilt_io_fehler` auf `drop_tool_duplicates` (und `has_file_twin`), vor dem
  Schreibzugriff `self._mark_dirty(conn)` (oder im TX-Rahmen), Test mit sauberem Marker + Rebuild/
  Crash-Fall und Sperr-Retry ergänzen.

### D4 — TOCTOU in `drop_tool_duplicates`: Twin-Prüfung außerhalb der Schreib-TX

- **Severity:** P3 (Race; Datenverlust des letzten gültigen Belegs möglich)
- **Datei:Zeile:** `store.py:3352-3366` (SELECT `ids` vor `_in_schreib_tx`, DELETE per id-Liste)
- **Root Cause:** Die Twin-Bedingung wird in einem SELECT außerhalb der Transaktion ermittelt; die
  Schreib-TX löscht anschließend nur die ids. Wird die Datei-Zeile zwischen SELECT und DELETE
  geschlossen/gelöscht (paralleler `replace_origins`, `forget`, zweite Store-Instanz), löscht die
  Methode den `memory-tool`-Eintrag trotzdem — beide Fassungen sind danach nicht mehr gültig.
  FTS-Trigger und `_raeume_tote_verweise` sind innerhalb der TX korrekt, schließen diese Lücke aber
  nicht.
- **Repro + Messung:** `repro_findings.py` Abschnitt D4 (Proxy um `_connect`, der nach dem
  SELECT-Ergebnis die Datei-Zeile mit einer zweiten Connection schließt):
  - vorher `valid=2` (Datei + memory-tool); `drop_tool_duplicates` returned 1;
  - danach `valid rows after = 0` (Datei-Zeile geschlossen, Tool-Zeile gelöscht).
- **Fix-Idee:** Twin-Prüfung und DELETE in einer Anweisung innerhalb von `_in_schreib_tx`:

  `DELETE FROM entries WHERE origin='memory-tool' AND valid_until='' AND hash IN (SELECT hash FROM entries WHERE valid_until='' AND origin IN (...))`

  (plus `BEGIN IMMEDIATE`/Schreib-TX), keine vorab gezogene id-Liste.

### D5 — `maxHits`-Fallback im Prefetch ist weiter hart 4 statt DEFAULTS 5

- **Severity:** P3 (Fallback bei unbrauchbarer Setting-Kombination; inkonsistenter Default)
- **Datei:Zeile:** `__init__.py:1744-1748` (Zeile 1747: `limit, min_score = 4, 0.0`);
  `DEFAULTS["maxHits"]=5` `__init__.py:64`; `config_schema.py:46` Default `"5"`; README `README.md:55`
- **Root Cause:** 0.1.67 hat den Default auf 5 erhöht (DEFAULTS, Schema, Tool-Doku, README), aber der
  `except`-Zweig im Prefetch setzt weiterhin `limit=4`. Bei einem ungültigen Wert irgendeines
  Settings (z. B. `minScore: "kaputt"`) liefert der Prefetch damit nur 4 Treffer, obwohl der effektive
  Default 5 ist; der Tool-Pfad nutzt `DEFAULTS["maxHits"]` (5).
- **Repro + Messung:** `repro_findings.py` Abschnitt D5 (6 passende Einträge):
  - normale Settings (`maxHits=5`) → `_last_hits=5`;
  - `minScore="kaputt"` → Fallback → `_last_hits=4`;
  - `DEFAULTS["maxHits"]=5`, Tool-Doku `"Treffer (default 5, max 50)"`.
- **Fix-Idee:** `limit = int(DEFAULTS["maxHits"])` im except-Zweig (und Test, der den Fallback mit
  einem absichtlich kaputten Setting prüft).

### D6 — `has_file_twin` ignoriert `target`/Scope: MEMORY.md unterdrückt USER.md-Spiegel

- **Severity:** P3 (Mischfall; verliert bis zum nächsten Import scope-gefilterte Treffer)
- **Datei:Zeile:** `store.py:3333-3343`; Aufruf `__init__.py:1962`
- **Root Cause:** `has_file_twin` prüft nur Text-Hash + `origin LIKE '%/memories/MEMORY.md' OR
  origin LIKE '%/memories/USER.md'`, ohne `target`/Ziel-Origin/Scope. Ein `add` für `target="user"`
  mit einem Text, der zufällig schon in MEMORY.md steht, wird nicht gespiegelt; bis der Importer
  USER.md neu einliest, fehlt der Fakt in `scope="user"` (nur `scope="memory:1"` trifft).
- **Repro + Messung:** `repro_findings.py` Abschnitt D11:
  - Datei-Zeile `MEMORY.md` `scope=memory:1` vorhanden; `on_memory_write("add","user",gleicher_text)`
    legt keine Zeile an (`valid rows` = 1, nur memory:1);
  - `search(..., scope="user")` → **0**, `search(..., scope="memory:1")` → **1**.
- **Fix-Idee:** `has_file_twin(content, target)` einführen und nur die zum `target` passende
  Memory-Datei (bzw. deren Origin/Scope) prüfen; `drop_tool_duplicates` entsprechend pro Datei/Target
  scopen.

### D7 — FOLLOWUP_WORDS-Gate schluckt eigenständige Inhaltsfragen (lexikalisch, ohne Kontext/Digits)

- **Severity:** P2 (deterministischer Prefetch-Recallverlust für Inhaltsfragen; Workaround Tool-Suche)
- **Datei:Zeile:** `__init__.py:318-343` (`FOLLOWUP_WORDS`, `_WORT_RE`, `is_followup_only`),
  Gate `__init__.py:1770-1773`
- **Root Cause:** 0.1.68 hat 54 Wörter ergänzt, darunter klare Inhaltsbegriffe (`plan`, `version`,
  `option`, `variante`, `phase`, `bauen`, `erstellen`, `prüfe`, `neue`, `nach`, `an`, `aus`, `mit`,
  `eine` ...). `is_followup_only` prüft nur `0 < len(tokens) <= 4 and all(t in FOLLOWUP_WORDS)`
  ohne vorherige Turn-/Kontextprüfung. Zusätzlich entfernt `_WORT_RE = [a-zäöüß]+` alle Ziffern, so
  dass `"version 0.1.69"` zu Token `version` kollabiert und als Follow-up gilt. Nur der
  Prefetch-Pfad ist betroffen; Tool-Suche bleibt erlaubt (Workaround).
- **Repro + Messung:** `repro_findings.py` Abschnitt D7 und `followup_probe.py`:
  - deterministisch: `neue version`, `plan`, `bauen`, `version 0.1.69`, `neue version 0.1.69` →
    `is_followup_only=True`, `prefetch` liefert `len=0, hits=0`, obwohl passende Fakten in DB sind;
    explizite Tool-Suche `"neue version"` liefert 1 Treffer. `"ich habe eine frage"` ist nicht
    geskippt (Token `frage` fehlt in Liste).
  - Live-Kopie (1.350 query_log-Zeilen, 30 Tage): **28 Zeilen neu geskippt** (alle mit `hits>0`
    zuvor; Kommando-/Bestätigungsphrasen wie `mach neue version`, `ja bitte plan erstellen`,
    `option 1 dann option 2`), insgesamt **286** Prefetch-Zeilen jetzt Follow-up; **0/88**
    Gold-Fragen (`questions-extended.json`) und **0/45** (`~/.hermes/cache/memory-benchmark/questions.json`)
    werden geskippt.
- **Fix-Idee:** Zwei Listen trennen: reine Bestätigungs-/Fortsetzungswörter vs. Inhaltswörter
  (`plan`, `version`, `option`, `variante`, `phase`, `bauen`, `erstellen`, `prüfe`, `schau`, `neue`,
  ...). Gate nur, wenn mindestens ein reines Signalwort vorkommt (oder nur wenn kein Inhaltswort
  enthalten ist); Ziffern/Versionsnummern als Inhalt behandeln (`_WORT_RE` um `0-9` erweitern und
  numerische Tokens nie als Follow-up werten). `"neue version"`/`"plan"` als Regressionstest
  aufnehmen.

### D8 (R23 S-B12) — Tool-Pfad loggt in readOnly weiter still ins Leere

- **Severity:** P3 (R23-B12 nur teilweise gefixt; stiller Fehlversuch + Testlücke)
- **Datei:Zeile:** `__init__.py:2141-2159` (`_log`, Zeile 2148 nur `queryLog`-Gate);
  Prefetch-Gates `__init__.py:1717-1719` und `1897`; Testlücke `tests/test_r26_provider.py:103-112`
- **Root Cause:** 0.1.61 hat prefetch mit `and not self._settings.get("readOnly")` abgedichtet; das
  Closure `_log` im Tool-Pfad prüft nur `queryLog`. Bei `readOnly: true, queryLog: true` ruft jeder
  Tool-Search `store.log_query` auf; der INSERT scheitert in `log_query` und wird nur per
  `logger.debug` verschluckt. Der vorhandene Test prüft nur `p.prefetch`, nicht
  `handle_tool_call`.
- **Repro + Messung:** `repro_findings.py` Abschnitt D6 (Store read-only, `log_query` gezählt):
  - `handle_tool_call("fts5_memory_search", {"query":"Port 7777"})` → `log_query calls:
    [('Port 7777', 'tool')]`, Treffer im Output; derselbe Store/Provider mit `prefetch("Port 7777")`
    → `log_query calls: []`; direktes `ro.log_query` wirft sichtbar keinen Fehler.
- **Fix-Idee:** In `_log` `if not (self._settings.get("queryLog", True) and not
  self._settings.get("readOnly")): return` ergänzen; Test für Tool-Skip-/Norm-Pfad unter readOnly.

### D9 (R23 S-B13) — `miss_report.py` validiert `--days`/`--limit` nicht; R23-B13 ist nicht gegenstandslos

- **Severity:** P3 (CLI-Diagnose: unbeschränkte Ausgabe / falsche Beschriftung)
- **Datei:Zeile:** `miss_report.py:91-92` (keine Validierung), `store.py:2988` (`max(1, int(days))`),
  `store.py:3004-3005` (`LIMIT ?`), `tests/test_r26_tools.py:6` (falsche Behauptung
  „`miss_report.py` existiert nicht mehr“)
- **Root Cause:** `--limit` und `--days` sind unbeschränkte `int`-Argumente. `limit=-5` wird zu
  SQLite `LIMIT -5` = unbegrenzt; `days=-1` wird in `query_log` auf `max(1,-1)=1` geklemmt, der
  Report rendert aber weiter `Gefiltert: letzte -1 Tage`. Die Datei liegt weiterhin im Repo-Root
  (nur `tools/miss_report.py` gab es nicht), die R23-Behauptung „gegenstandslos“ ist falsch.
- **Repro + Messung:** `repro_findings.py` Abschnitt D8 auf Live-Kopie:
  - `days=30, limit=30` → misses 13, hits 30;
  - `days=30, limit=-5` → misses 13, **hits 825** (unbegrenzt);
  - `days=-1, limit=30` → misses 0, hits 8 (identisch zu `days=1`), Header
    `Gefiltert: letzte -1 Tage`; miss_report-Header weiter `Miss-Log: 1340 Anfragen ...`.
- **Fix-Idee:** `argparse`-Typ `positive_int` für `--days`/`--limit` (Wert ≤0 → `parser.error`,
  Exit 2) und zusätzlich in `Store.query_log` `limit = max(1, int(limit))`, `days = max(1, int(days))`
  normalisieren; `test_r26_tools.py:6` korrigieren und Regressionstest für negative Werte ergänzen.

### D10 (R23 S-N5) — Unschreibbare `.reindex.lock` lässt jeden Import dauerhaft mit rc=1 scheitern

- **Severity:** P3 (R23-N5 nur teilweise gefixt: Symlink realpath ja, Readonly-Lock offen)
- **Datei:Zeile:** `importer.py:60-61` (`realpath`-Fix), `importer.py:463-468` (`open(..., "w")` →
  `return 1`)
- **Root Cause:** `_lock_pfad` normalisiert seit 0.1.60 über `realpath` (Symlink-Aspect behoben),
  öffnet die Lock-Datei aber weiter strikt mit `"w"`. Existiert `.reindex.lock` bereits mit Modus
  0444 (oder gehört einem anderen Benutzer), scheitert jeder Import am `PermissionError` und endet
  mit rc=1, obwohl die DB beschreibbar ist und kein anderer Import läuft. R23-N5 hatte genau diesen
  Fall als Messung (`lock_nur_lesbar rc=1`); die Fixwelle hat ihn nicht adressiert.
- **Repro + Messung:** `repro_findings.py` Abschnitt D9:
  - Scratch-Verzeichnis, `.reindex.lock` mit Mode 0444, `importer.py --db <scratch>/memory.db`:
    `rc=1`, Ausgabe `FEHLER: Lock-Datei nicht schreibbar (.../.reindex.lock): [Errno 13] Permission
    denied`; Datei bleibt 0 Byte.
  - Symlink-Teil ist gefixt: `_lock_pfad(link) == _lock_pfad(target)` → `True`.
- **Fix-Idee:** Vorhandene Lock-Datei notfalls read-only öffnen (`open(path, "r")`; `flock` funktioniert
  auf einem Read-only-Fd) und nur bei fehlender Datei `"w"`/`O_CREAT` nutzen; Permission-Fehler auf
  dem Verzeichnis weiterhin klar als rc=1 melden. Test für 0444-Lock ergänzen.

---

### Widerlegt

- **`maxHits`-Konsistenz (ohne Fallback):** `DEFAULTS["maxHits"]=5` (`__init__.py:64`),
  `config_schema.py:46` Default `"5"`, Tool-Doku dynamisch `default 5`, `README.md:55` `maxHits: 5`,
  `tests/test_config_schema.py` prüft Default. Nur der `except`-Fallback (D5) weicht ab.
- **Skip-Zeilen-Filter:** `query_log()` und `query_log_stats()` schließen `channel NOT LIKE
  '%+skip:%'` korrekt aus (`store.py:2995`, `3012`); `miss_report` nutzt beide; Tests
  `tests/test_query_log_fields.py:164-175` grün. `chars_in` ist die Rohanfrage vor Bereinigung
  (Stichprobe Live-Kopie: prefetch+norm query-Länge 309, `chars_in=6356`), Skip-Gründe
  `norm_empty/followup/no_terms` werden in beiden Pfaden gesetzt. Einzige Abweichung ist das fehlende
  readOnly-Gate im Tool-Pfad (D8).
- **`has_file_twin` Origin-Format/Normalisierung (Basisfall):** Live-Origins sind absolute Pfade
  `/home/jo/.hermes/memories/MEMORY.md` bzw. `.../USER.md`; `LIKE '%/memories/MEMORY.md'` trifft sie.
  `_norm_hash` normalisiert NFC + Whitespace-Collapse identisch für Datei- und Tool-Zeilen;
  `valid_until=''` wird geprüft. Mischfall-/Replace-Schwächen siehe D1/D2/D6.
- **FOLLOWUP_WORDS auf Gold/Live (gemessene Häufigkeit):** 28/1.350 Live-Zeilen neu geskippt, alle
  Kommando-/Bestätigungsphrasen; 0/88 bzw. 0/45 Gold-Fragen betroffen; `"ich habe eine frage"` wird
  nicht geskippt. Der lexikalische Fehlgriff bleibt aber deterministisch reproduzierbar (D7).
- **`tests/conftest.py`-Wrapper:** Autouse-Fixture wrappt `Store.__init__` für `store` und
  `fts5_memory.store`, trackt per `weakref` und schließt nach jedem Test alle noch lebenden Stores.
  Kein Test-Assert wurde verfälscht (Suite 954 rc=0); Effekt ist Test-Hygiene: ungeschlossene
  Test-Stores erzeugen kein `ResourceWarning` mehr (echte Leaks würden in Tests eher zugedeckt).
  Kein Produktdefekt, aber Testqualitäts-Hinweis. Stores, die vor Fixture-Setup oder in Subprozessen
  entstehen, werden nicht erfasst.
- **R23-N3 (Marker nach toter PID):** Mit normalem `Store` (RW, auch wenn nur gelesen) heilt der
  erste `close()` den Marker `0:<tote PID>` → `'1'`; gemessen: 2× öffnen/suchen/schließen →
  `integrity_check` 1× (nur beim ersten Start), Marker danach `'1'`. Der reine `read_only=True`-Pfad
  führt gar keinen `integrity_check` aus (`integrity_check calls=0`) und lässt den Marker stehen,
  ohne Kosten pro Start. Damit ist die R23-N3-Kostenwirkung behoben.
- **R23-B12 (Prefetch-Teil):** Prefetch/`_skip` respektieren `readOnly` korrekt (D8 betrifft nur den
  Tool-Pfad).
- **R23-C3 Altlast:** Code erzeugt keine punktierten `created_at` mehr (`store.py:2370`); die
  Live-Kopie enthält noch 251 historische Zeilen mit `.` in `created_at` (INFO-Altbestand, kein
  neuer Defekt).
- **Suite/R23-Fixwellen:** 954 Tests grün; die 20 als erledigt geführten R23-Befunde sind im HEAD
  durch Code + Tests belegt (Tabelle unten).

---

## R23-Bestand: erledigt/offen

| R23-ID | Status | Beleg in HEAD | Bemerkung |
|---|---|---|---|
| N1 | erledigt | `store.py:53-68,1124-1153,1180`; `tests/test_r24_n1_datei_identitaet.py` | `(st_dev,st_ino)` je Verbindung in `_connect` |
| B4 | erledigt | `fold`-Spalte/Trigger, `SCHEMA_VERSION=7`; `tests/test_r24_b4_scharfes_s.py` | Live-Kopie `user_version=7` |
| N2 | erledigt | `store.py:1398-1401`, `close()` `3657-3659`; `tests/test_r25_marker.py` | `weakref.finalize` meldet ab |
| N3 | erledigt | `store.py:1441-1445`; Repro-Abschnitt „N3 check“ | RW-open/close heilt toten Marker |
| N4 | erledigt | `__init__.py:1339-1375`; `tests/test_r25_is_available.py` | 0444/0-Byte/mode=ro-Probe |
| N5 | **teilweise offen** | `importer.py:60` realpath ok; `importer.py:463-468` offen | **S-N5 = D10**; Symlink gefixt, 0444-Lock noch rc=1 |
| B7 | erledigt | `store.py:3386-3405`; `tests/test_r26_store_dedupe.py:21`, `tests/test_store.py` | Text-Dedupe über Origins |
| B8 | erledigt | `store.py:492-501,1691-1754,2253-2265`; `tests/test_r27_hash_migration.py` | NFC/Whitespace + Migration; `add()` scope/skill |
| B15 | erledigt | `store.py:649-657`; `tests/test_r26_store_dedupe.py:70` | Punkt-Segment als Verzeichnis |
| C2 | erledigt | `tests/test_r26_integrity.py:80` (60 Dokumente > `pool_cap`) | DESC-Mutant stirbt |
| A9 | erledigt | `store.py:2868-2879`; `tests/test_r26_integrity.py:31` | Rebuild setzt dirty + Flag false |
| C3 | erledigt (Code) | `store.py:2366-2370` | 251 historische Altzeilen in Live-Kopie |
| B3 | erledigt | `__init__.py:1254-1265`; `tests/test_r26_provider.py:85` | Settings + Store-Wechsel auf Instanz |
| B6 | erledigt | `__init__.py:1882-1889`; `tests/test_r26_provider.py:60` | Fallback ab 8 Zeichen |
| B16 | erledigt | `__init__.py:1680-1683`; `tests/test_r26_provider.py:46` | Prompt zählt `valid` |
| B18 | erledigt | `__init__.py:1882-1887`; `tests/test_r26_provider.py:68` | Wortgrenze beim Kürzen |
| B12 | **teilweise offen** | Prefetch `__init__.py:1717,1897` ok; Tool `__init__.py:2148` offen | **S-B12 = D8**; Tool-Pfad loggt readOnly still |
| B9 | erledigt | `importer.py:225-232`; `tests/test_r26_tools.py:24` | cp1252 vor latin-1 |
| B10 | erledigt | `tools/relink_superseded.py:97-103`; `tests/test_r26_tools.py:57` | Zwischenexit 1 bei offenen Kettenenden |
| B11 | erledigt | `tools/gate_messung.py:134-138`; `tests/test_r26_tools.py:46` | fehlende DB → rc=2 |
| B13 | **offen** | `miss_report.py:91-92`; `store.py:2988,3005`; `tests/test_r26_tools.py:6` | **S-B13 = D9**; Datei existiert (Root) |
| B14 | erledigt | `tools/konflikt_inventur.py:63-67`; `tests/test_r26_tools.py:38` | fehlende DB → rc=2 |
| B19 | erledigt | `README.md:56` | `minScore` als relative Schwelle dokumentiert |


## Empfehlung (nicht Teil dieser Runde)

1. **Vor jedem Deploy:** A1 (Gate umgehbar) und A4 (Pending global) entscheiden — das
   Gate traegt sonst nicht. A2/A3 (Dedupe, fail-open) direkt danach, beide klein.
2. **Datenbestaende:** D1 (31 stale Spiegel live) + D2 (Datei-Origin bleibt gueltig bei
   replace/remove) zuerst klaeren — betrifft die Live-DB und die Suchqualitaet.
3. **Recall:** D7 (FOLLOWUP_WORDS zu breit für 'neue version'/'plan'/'bauen') und B3
   (ueberlappende Session-Zeilen verdraengen Skill-Treffer) verletzen den Zweck des
   Plugins; Fixes je ein kleiner Commit.
4. **Config/Profil:** C1/C9/C5 nach vorne (Config-Rohwerte im Laufzeitbild, HOME-Falle,
   is_available vor Profilbindung).
5. **Rest:** P3-Ruhestand, je 1 Test + Doku; R23 B12/B13/N5 sind in D8–D10 aufgegangen.
