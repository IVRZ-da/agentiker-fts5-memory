# Bug-Hunt Report: /home/jo/.hermes/plugins/fts5_memory

- **Session:** `b026dbba-823`
- **Scope:** comprehensive
- **Status:** closed
- **Started:** 2026-11-22T19:37:19.615471+00:00
- **Findings:** 9

## Summary

Runde 9 auf fts5_memory 0.1.18: 4 Befunde behoben (1x P1 Home-Grenzen in purge, 1x P2 inkonsistente Pfadnormalisierung, 2x P3 Tool-Budget und Schema-Doku), 1x INFO dokumentiert. 17 neue Tests, 355 gesamt, Coverage 96,9 %, ruff sauber, Commit mit Pre-Commit-Hook. Live-Reindex gegen DB-Kopie ohne Verluste (0 verwaist). Version 0.1.19.

## Severity Breakdown

- 🟠 **P1:** 1
- 🟡 **P2:** 5
- 🔵 **P3:** 2
- ⚪ **INFO:** 1

## P1 Findings (1)

### 🟠 `[P1]` Default-Lauf loescht getaggte Origins aus fremden Homes (R6-2-Regression)
- **Pattern:** `CUSTOM_001`
- **Fundort:** `store.py:1014`
- **Beschreibung:** Ein Lauf im Default-Home (~/.hermes) betrachtet einen getaggten Origin aus einem fremden Home ("benchmark/skills/x/SKILL.md") als eigenen: _unter_pfad strippt das Home-Praefix ab und loest gegen die Default-Skill-Wurzel auf. Steht der Skill im Default-Home nicht in keep, gilt er als verwaist und wird geloescht. Das ist die R6-2-Regression, die 0.1.18 durch _origin_ohne_home wieder geoeffnet hat. Gemessen mit echtem Store: 2 Origins (skills/a/SKILL.md, benchmark/skills/onlyprofile/SKILL.md), Default-Lauf, keep=Default -> deleted=1, der Profil-Eintrag ist weg.
- **Evidenz:** `Skript /home/jo/.hermes/cache/scratch/h9_purge_home.py, Fall B: "deleted = 1", verbleibend nur ['skills/a/SKILL.md']; store.py:203 (_unter_pfad -> _origin_ohne_home) gegen store.py:1014-1016 (_norm_pf...`
## P2 Findings (5)

### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/importer.py:10`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:158`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `hashlib.sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/store.py:785`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Weak Cryptography
- **Pattern:** `S024`
- **Fundort:** `/home/jo/.hermes/plugins/fts5_memory/tests/test_store.py:280`
- **Beschreibung:** Veraltete Kryptographie (MD5, SHA1, DES, ECB)
- **Evidenz:** `hashlib.sha1(`
- **Fix:** SHA-256/512 oder Argon2 für Passwörter
### 🟡 `[P2]` Anteilspruefung im Profil immer 0 % — Tag-Strip fehlt in _norm_pfad-Aufrufen
- **Pattern:** `CUSTOM_001`
- **Fundort:** `store.py:995`
- **Beschreibung:** In purge_missing_origins wird die Keep-Mitgliedschaft mit _norm_pfad(origin, basis) geprueft (Zeilen 995 und 1014), die Wurzelzugehoerigkeit dagegen mit _unter_pfad(), das intern _origin_ohne_home() anwendet. Fuer Origins mit Home-Tag ergeben die beiden Funktionen verschiedene Pfade: "benchmark/skills/p00/SKILL.md" wird bei _unter_pfad zu <home>/skills/p00/SKILL.md, bei _norm_pfad aber zu <profil>/benchmark/skills/p00/SKILL.md. Folge: Die Anteilspruefung sieht 0 % statt ~99 % (gemessen: "nur 0 von 92 bekannten Origins ... stehen noch in keep (0.0 %)"), also wird eine Profil-Scan-Wurzel grundsaetzlich als verdaechtig gesperrt. Echte Leichen im Profil werden nie aufgeraeumt, und die Schutzmeldung ist im Profilbetrieb immer falsch.
- **Evidenz:** `Skript h9_purge_home.py Fall A: 90 geltende Profil-Skills in keep, Meldung "nur 0 von 92 bekannten Origins unter .../profiles/benchmark/skills stehen noch in keep (0.0 %)", deleted=0. Ursache store.py...`
## P3 Findings (2)

### 🟢 `[P3]` Tool-Antwort bricht max_chars: JSON-Rahmen mit 120 Zeichen geschaetzt
- **Fundort:** `__init__.py:986`
- **Beschreibung:** Der Tool-Pfad deckelte die Antwort, indem er den JSON-Rahmen je Treffer mit 120 Zeichen schaetzte (size = len(text) + 120). Der echte Rahmen enthaelt id, score, scope, skill, source, content-Schluessel und die JSON-Syntax; bei langem skill-Namen ist er deutlich groesser. Gemessen mit echtem Provider (skill=300 Zeichen): Budget 300 -> 523 Zeichen Antwort (+223), Budget 600 -> 642 (+42), Budget 1000/snippet 4000 -> 1043. Zusaetzlich fehlte der Wrapper {"results":…,"chars":…,"omitted":…} in der Rechnung. Das Versprechen "hart gedeckelt" (Kommentar im Code, R6-8/R6-9) war damit gebrochen. Fix: Deckelung am fertigen Payload ueber _kuerze_json (misst exakt), Treffer werden gekuerzt statt verworfen. Nachmessung: alle Budgets 600/1000/3000/6000 bei snippet 100/400/4000 gehalten.
- **Evidenz:** `Vorher/Nachher mit /home/jo/.hermes/cache/scratch/h9_budget.py: "budget=600 snippet=400 -> 642 Zeichen [BRUCH]" bzw. "523 Zeichen bei Budget 300"; nachher "[OK] 600 Zeichen" fuer alle Kombinationen. A...`
### 🟢 `[P3]` Schema-Doku verspricht limit-Default 6, Code liefert 4
- **Fundort:** `__init__.py:893`
- **Beschreibung:** Das Tool-Schema fuer fts5_memory_search dokumentierte "limit: Treffer (default 6)", der Code liest aber maxHits aus den Settings, deren Default 4 ist. Ein Agent, der sich auf das Schema verlaesst, bekommt ein Drittel weniger Treffer als dokumentiert und fragt nicht nach. Gemessen: 6 passende Eintraege, Aufruf ohne limit -> 4 Treffer. Fix: Beschreibung wird aus DEFAULTS['maxHits'] und TOOL_LIMIT_MAX gebildet, kann also nicht mehr auseinanderlaufen.
- **Evidenz:** `DEFAULTS['maxHits']=4 (__init__.py:35) vs Schema-Text "Treffer (default 6)"; Messung: handle_tool_call ohne limit liefert 4 von 6 Treffern.`
## INFO Findings (1)

### ℹ️ `[INFO]` on_profile_renamed ignoriert profileIsolation (asymmetrisch zu on_profile_created)
- **Fundort:** `__init__.py:552`
- **Beschreibung:** on_profile_created prueft self._settings.get("profileIsolation") bevor es das Verzeichnis anlegt, on_profile_renamed nicht. Ohne Isolation existiert keine Profil-DB, der os.path.exists(alt_db)-Guard faengt den Fall ab — deshalb heute kein Datenverlust, aber die Asymmetrie ist eine Falle: sobald irgendwo doch eine Profil-DB liegt (manuell angelegt, Isolation frueher an), verschiebt ein Rename Dateien, obwohl das Plugin die Profil-Trennung gar nicht benutzt. Zusaetzlich in _profile_db_path: "if not base: return """ nach os.path.abspath(...) ist toter Code, abspath liefert nie einen leeren String.
- **Evidenz:** `__init__.py:543-545 (Guard in on_profile_created) gegen __init__.py:552-573 (kein Guard in on_profile_renamed); __init__.py:96-98 toter Check.`