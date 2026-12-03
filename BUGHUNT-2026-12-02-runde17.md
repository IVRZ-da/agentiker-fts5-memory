# Bug-Hunt Runde 17 — fts5_memory 0.1.43

Datum: 2026-12-02/03 · Session: f2bde2f2-be4 · Scope: comprehensive (Diff-first + dynamische Proben + Mutationen)
Ausgangsstand: 2bda851 (0.1.43), Arbeitskopie sauber, 600 Tests grün, Ruff sauber.

## Vorgehen

1. Baseline: pytest 600 grün, Ruff "All checks passed", git-Stand 2bda851.
2. Diff-first: b99deb9..HEAD (1356 Zeilen, davon 520 in `store.py`/`__init__.py`/`importer.py`)
   Zeile für Zeile als Regressionskandidat gelesen.
3. Eigene dynamische Proben gegen tmp-DBs: Tool-Fläche (45+ Grenzfälle), Config-Writer,
   Ausfall-Banner-Budget, `add_many`-Skip, readOnly.
4. Drei parallele Subagenten: (a) Schreibpfade/Transaktionen, (b) Provider+Tools+Config-UI
   inkl. ABC-Vertrag, (c) Mutations-Suite + Dateninvarianten auf einer Produktionskopie.
5. Jeden P1/P2 selbst nachgefahren (`eig_01`, `eig_03`, `eig_09` in `scratch/r17/`); nicht
   reproduzierbare Behauptungen verworfen oder abgestuft (siehe R17-18).

## Ergebnis

19 Befunde: **1×P1, 7×P2, 8×P3, 2×INFO/P4**, davon einer verworfen (R17-05).
Nr = Finding in Session f2bde2f2-be4. Fixstand: siehe unten (0.1.44).

| Nr | Sev | Stelle | Befund | Status |
|----|-----|--------|--------|--------|
| R17-07 | **P1** | store.py:1223-1253, 384-404 | **Ein Lock-Timeout + ein Lesezugriff macht die Verbindung dauerhaft schreibunfähig.** `add()` hat kein `with conn:`/kein `rollback()`; nach `database is locked` bleibt `in_transaction=True`, der nächste Read (search/prefetch/stats) macht daraus eine echte offene Transaktion, danach scheitert **jeder** Schreibversuch sofort (SQLITE_BUSY_SNAPSHOT, 0,00 s) — auch nach Ende der Sperre. `_heilt_io_fehler` greift nur bei "disk i/o". Lesen läuft weiter; `rollback()` heilt. | gefixt (0.1.44) |
| R17-02 | P2 | ~/.hermes/scripts/fts5_reindex.py:85 | Cron-Backup öffnet die **Live-DB im RW-Modus** (`sqlite3.connect(DEFAULT_DB)`), nur um eine Kopie zu ziehen. Genau das Muster, das R14-04 in `wal_ursache.py` und `verify.sh` auf `mode=ro` gestellt hat (WAL-Verlust R13-09). `backup()` läuft auch read-only. | gefixt (0.1.44) |
| R17-01 | P2 | __init__.py:765-795 | `write_config_fields` prüft nur Typen, nicht die in `CONFIG_FELDER` deklarierten Grenzen: `minScore=7`, `prefetchTokens=-5000`, `maxHits=999` werden gespeichert und von `_load_settings` unverändert gelesen. Folge: `prefetch()` liefert dauerhaft `''` ohne Warnung. Das Dashboard-Legacy lehnt dieselben Werte mit 400 ab — `hermes memory setup` schreibt sie ungeprüft. | gefixt (0.1.44) |
| R17-08 | P2 | store.py:1195-1209 | `add_many` auf einem **Dokument**-Origin legt bei einem **neuen** Hash auf belegter Position eine **zweite gültige Fassung** an (`_insert_rows` schließt nichts). `search` liefert danach beide — genau die Invariante, die R16-01 aufstellt (R16-01 fixte nur die Reaktivierungs-Hälfte). | gefixt (0.1.44) |
| R17-09 | P2 | store.py:1180-1192 | Der R16-01-Skip ist mit `(hash, origin)` verschlüsselt, die Bedingung ist aber **positionsbezogen**: zieht ein Chunk auf eine freie Position um, wird er verworfen — `add_many` gibt `0`, der Fakt ist nicht suchbar (stiller Verlust, 0 heißt sonst "war schon da"). | gefixt (0.1.44) |
| R17-10 | P2 | store.py:1374-1390 vs 1409-1414 | `_verlinke_abgeloeste` läuft **vor** dem Positionsabgleich: der Nachfolger wird über die alte Position gesucht, während alle Zeilen noch ihre alten Positionen tragen. Ergebnis nach Reorder/Rollback: Zeiger auf die falsche Zeile oder gar keiner (gemessen: `C`→`id=1` obwohl auf Position 0 `B` steht; `B` ohne Nachfolger). R16-16/17 damit nur für den unveränderten Positionsbezug korrekt. | gefixt (0.1.44) |
| R17-11 | P2 | store.py:1310 + 616 | Reindex hält `BEGIN IMMEDIATE` länger als `timeout=10` (kalter Reimport) ⇒ gleichzeitige Schreibvorgänge sterben hart, kein Retry, kein flock dagegen (der Importer serialisiert nur Importer gegen Importer, nicht gegen das Gateway). | teilweise (Retry 3x; Reindex-Fenster bleibt) |
| R17-03 | P3 | __init__.py:1099/1103-1110 | R16-08 deckelt den `except`-Zweig, der bei gesetztem `store.last_error` nie erreicht wird — der tatsächlich feuernde SUCHINDEX-Zweig ist ungedeckelt (169 Zeichen bei Budget 40, wächst mit `last_error`). Zusätzlich sprengt `max(20, …)` jedes Budget unter ~31 Tokens (121 Zeichen Minimum). | gefixt (0.1.44) |
| R17-04 | P3 | __init__.py:782-787 | `int(float('inf'))` → `OverflowError`, nicht gefangen (nur `TypeError/ValueError`) ⇒ 500 statt 400 laut ABC-Vertrag. Dieselbe Klasse wie R16-05, im Schreibpfad stehengeblieben. `nan` ist korrekt. | gefixt (0.1.44) |
| R17-05 | ~~P3~~ | __init__.py:1306-1317 | **verworfen**: `list` klemmt `limit<=0` bereits auf 20 und nach oben auf `TOOL_LIMIT_MAX` (`store.py`-Aufruf mit LIMIT 20). Die Probe zeigte 13 Einträge, weil das Zeichenbudget kappte — nicht, weil unbegrenzt gelesen wurde. Test `test_list_limit_wird_geklemmt` hält das fest. | verworfen |
| R17-12 | P3 | __init__.py:744-757 | `read_config_fields`/`write_config_fields` **ignorieren `hermes_home`** (nutzen `get_hermes_home()`); `read` liefert zudem die effektiven Defaults statt der gespeicherten Werte (alle 13 Felder "set"). Heute mildernd: Router läuft im selben Contextvar, kein erreichbarer Cross-Profil-Pfad. | offen (Entscheidung) |
| R17-13 | P3 | Plugin-Wurzel | Kein `config_schema.py` ⇒ `get_provider_config_schema("fts5_memory") is None`: das in R16-18 gebaute Dashboard-Panel existiert nicht, `read/write_config_fields` sind toter Code. Nur der `hermes memory setup`-Wizard nutzt `get_config_schema`/`save_config`. | offen (Feature) |
| R17-14 | P3 | __init__.py:793 vs 351 | `dbPath=123` wird zu `"123"` und damit zur **relativen DB `./123` im CWD**; der `_load_settings`-Guard (absoluter Pfad/Verzeichnis) wird umgangen. | gefixt (0.1.44) |
| R17-15 | P3 | store.py:1268/1271 | `add_many` liest `before` vor und `after` nach der Transaktion: ein fremder Commit im Fenster landet in der Differenz (gemessen 2 gemeldet, 1 geschrieben); der Importer übernimmt den Wert als `last_index_added`. | gefixt (0.1.44) |
| R17-16 | P3 | store.py:1158-1163 (Daten) | **36 von 158 `superseded_by`-Zeigern (23 %) zeigen auf eine Zeile anderer Position** (Δ 1–9), alle am 2026-12-01T04:30 geschlossen — Altlast des positionsweiten UPDATEs vor 0.1.41. Es gibt keinen Reparaturpfad (tote Verweise werden geräumt, falsche nicht). | offen (Datenentscheidung) |
| R17-17 | P3 | tests/ | Mutations-Kill-Quote **68,2 %** (44 Mutanten, 30 getötet). 7 echte Testlöcher: Sammeltopf-Ausnahme im Skip-Loop (S06), `superseded_by=1` im UPSERT (S08), scope-CASE vertauscht (S09), `scopes/skills_gesamt` vertauscht (S25, Tests prüfen beide nur mit gleichen Zahlen), Ausfall-Banner ohne Ursache (I07), R16-12-Hinweis bei leerem Origin (I10), importer-Hygienezeile (P02). | teilweise (5 von 7 Loechern zu) |
| R17-18 | P4 | store.py:1967-1972 | `forget_origin` ruft `_raeume_tote_verweise()` nicht auf (asymmetrisch zu `forget_content`, CHANGELOG nennt es). Heute strukturell unschädlich (Zeiger sind origins-intern, `forget_origin` löscht Verweiser und Ziel gemeinsam) — aber eine Falle, sobald je ein origins-übergreifender Zeiger entsteht. | offen (INFO) |
| R17-19 | P4 | __init__.py:1305-1317 | `forget {"id": true}` löscht Eintrag 1, `id=2.9` löscht Eintrag 2; `snippet=inf` liefert rohen Python-Text („cannot convert float infinity to integer“) statt einer Feldfehlermeldung. | gefixt (0.1.44) |

## Nicht bestätigt / abgestuft

- **„`forget_origin` hinterlässt tote Verweise" (S3-D2, als P3 gemeldet)**: das Repro löschte das
  Ziel per Hand-`DELETE`, nicht über `forget_origin`. Strukturell kann `forget_origin` keinen toten
  Verweis erzeugen (Verweise sind origins-intern, Verweiser und Ziel fallen gemeinsam) → auf P4
  abgestuft (R17-18).
- **`ORDER BY n.id DESC` falsch**: nein — der Fehler ist der **Zeitpunkt** (R17-10), nicht die
  Sortierung; bei mehreren gültigen Zeilen pro Position (nur über R17-08 erreichbar) wäre DESC
  "zuletzt eingefügt" und damit sogar plausibel.
- **`add_many`-Skip wirkt in `replace_origins`**: nein — dort kommen nur Hashes an, die nicht im
  Bestand sind; die Skip-Logik ist dort toter Pfad (bestätigt).
- **Rollback von `replace_origins`, `tote_verweise`-Bindung, `superseded_by`-Ketten, `add()`-OR
  IGNORE, Parallelität unterhalb des Timeouts** — sauber, mit Repros belegt.
- **Tool-Fläche**: 45+ Fuzz-Fälle (Typen, negative/riesige Zahlen, NUL, Emoji, 200k-Query, readOnly)
  liefern immer ein JSON-Objekt, keinen Traceback — sauber. `system_prompt_block`: alle 5 Zweige
  erreichbar. `prefetch`-Normalpfad hält das Budget streng (159/160 bei 40 Tokens).

## Datenlage (Produktionskopie, read-only, 24.752 Zeilen)

```
tote Verweise 0 · Selbstverweise 0 · Zeiger auf geschlossene Zeile 0 · falscher Origin 0
Zeiger mit anderer Position 36  (R17-16, Altlast 01.12.)
FTS-Drift 0 (entries == entries_fts, auch feldgenau) · Dubletten (hash,origin) 0
leere created_at/Position 0 · skill=''/scope='' bei Skill-Pfad 0
doppelte (origin,position) 58 Gruppen — alle in tool/session:/delegation: (by design)
stats() == SQL in allen 6 Kennzahlen (24.752/24.566/186/5/207/173)
```

## Artefakte

- `tests/` unverändert (dieser Lauf fixte nichts).
- Rohbelege: `~/.hermes/cache/scratch/r17/` —
  `proben.md`, `proben3.md` (eigene Proben), `eig_01.md`, `eig_03.md`, `eig_09.md` (eigene Repros),
  `s1/findings.md` + `s1/repro/` (10 Repros), `s2/findings.md` + `s2/repro_*.py`,
  `s3/findings.md` + `s3/inv.py`/`mutate.py`/`repro.py` + `mutation.log`.
- Aufräumhinweis: `s3/mut/` und die DB-Kopie belegen ~42 MB.

## Gates (Ausgangsstand unverändert)

pytest 600 grün · Ruff „All checks passed" · Coverage 95,62 % (Gate 90) · `verify.sh` Exit 0.

## Fixstand 0.1.44 (3. Dezember)

Alle P1/P2 außer R17-11 und alle billigen P3 sind gefixt; Details im CHANGELOG-Eintrag
0.1.44. Neue Tests: `tests/test_r17_fixes.py` (23).

| offen geblieben | Grund |
|---|---|
| R17-11 (P2) | Retry deckt jetzt 3×10 s ab; ein kalter Reimport hält die Sperre weiter länger. Sauber wäre ein Commit je Origin-Charge in `replace_origins` — eigenes Thema, eigene Messung. |
| R17-12 (P3) | `hermes_home` müsste direkt gelesen/geschrieben werden (`atomic_config_replace` schreibt den ganzen Stand). Heute kein erreichbarer Cross-Profil-Pfad. |
| R17-13 (P3) | `config_schema.py` ist ein Feature (Dashboard-Panel), kein Bugfix. |
| R17-16 (P3) | 36 falsche Alt-Zeiger im Bestand: Reparatur ändert Produktionsdaten — braucht eine Entscheidung (Skript mit Dry-Run?). |
| R17-18 (INFO) | unverändert, strukturell unschädlich. |
