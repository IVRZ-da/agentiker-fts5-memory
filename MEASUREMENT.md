# Phase C — Messung agentiker-fts5-memory

Datum: 2026-11-18. Suite: 45 Fakten-Fragen (40 bewertbar, 5 Negativ) aus Phase P0.

## Aufbau

- Store: `~/.hermes/fts5_memory/memory.db`, 21.414 Einträge / 22,6 MB
- Quellen: MEMORY.md (5), USER.md (9), SKILL.md (4.385), references/*.md (17.015)
- Chunkung: 800 Zeichen, Markdown an `##`-Überschriften, Überschrift bleibt als Präfix
- Suche: zweistufig — erst AND über alle Terme (präzise), dann OR zum Auffüllen
- Query: lowercase, Stoppwörter + Fragefloskeln entfernt, Komposita an `-_. /:` zerlegt,
  jeder Term als Präfix

## Ergebnis

| Top-k | Quote | Latenz avg | Latenz max |
|---|---|---|---|
| 4 | 90,0 % (36/40) | 5,3 ms | 14,0 ms |
| 6 | 90,0 % (36/40) | 5,5 ms | 14,3 ms |
| 10 | 92,5 % (37/40) | 5,5 ms | 14,9 ms |

Kategorien bei Top-4: ports 10/10, paths 9/10, units 7/8, conventions 5/7, credentials 5/5.

Zum Vergleich (gleiche Suite, gleiche Bewertung):

| Quelle | Quote | Latenz |
|---|---|---|
| MEMORY.md + USER.md (Phase A, nach Migration) | 100 % (45/45) | 0 ms, aber ~2.300 Tok/Turn always-on |
| **FTS5 Top-4** | **90,0 %** | 5,3 ms, 0 Tok always-on |
| FTS5 Top-10 | 92,5 % | 5,5 ms |
| Honcho Hybrid-Retrieval (Phase B) | 5,0 % | 150 ms |
| Honcho Dialektik (Phase B) | 25,0 % | 31.100 ms |

## Die vier Fehlschläge und ihre Ursache

| ID | Frage | Ursache |
|---|---|---|
| F10 | „Wo liegen die plan_follow-Plaene?" | Mehrzahl/Orthografie: der Bestand sagt `plans`, die Frage `plaene` — kein lexikalischer Treffer |
| U08 | „systemd-Unit fuer Dovecot/IMAP?" | Der Chunk mit `dovecot.service` liegt in einem anderen Abschnitt als die Dovecot-Überschriften, die ranken |
| K03 | „Ist git push --no-verify erlaubt?" | Antwort steht in USER.md als „NIEMALS"; das Wort „erlaubt" fehlt dort, OR wird von 17.015 reference-Chunks überstimmt |
| K07 | „Ab welcher Aufwandsgrenze muss ein Plan angelegt werden?" | Die Frage enthält keines der Antwortwörter („2 Minuten"). Nur semantische Suche würde das lösen |

Alle vier sind die bekannte Grenze lexikalischer Suche. K03 und K07 stehen in MEMORY.md und
sind damit ohnehin immer im Prompt; F10 und U08 sind über `fts5_memory_search` mit
anders formulierter Query (z.B. „plans Verzeichnis", „Dovecot service unit") erreichbar.

## Abnahme gegen die Roadmap-Kriterien

| Kriterium | Ziel | erreicht |
|---|---|---|
| Trefferquote P0-Suite | ≥ 90 % | 90,0 % (Top-4), 92,5 % (Top-10) |
| Tokens pro Turn | ≤ 500 | 0 always-on, ≤ 400 bei Treffer, 0 ohne Treffer |
| Latenz | ≤ 30 ms | 5,5 ms avg, 14,9 ms max |
| LLM-Calls beim Schreiben/Lesen | 0 | 0 (keine API-Aufrufe im Modul, keine Abhängigkeiten) |

Alle vier Kriterien erfüllt. Empfehlung: `maxHits: 6` beibehalten, `prefetchTokens: 400`.
