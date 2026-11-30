# Konflikt-Inventur — 30.11.2026

Vor dem Bau von V9 (Supersession) gemessen, ob der Korpus überhaupt Widersprüche enthält.
Ergebnis: **Nein — was wie ein Widerspruch aussieht, sind Attribute verschiedener Komponenten.**
Damit ist die ursprüngliche V9-Fassung („Fakten-Supersession", ein Wert gilt) für uns falsch
modelliert und wird verkleinert.

## Datengrundlage

| Größe | Wert |
|---|---|
| Chunks | 24.049 |
| Origins | 2.004 |
| Origins mit mehr als einem Chunk | 1.970 (max. 177 Chunks) |
| Origins mit genau einem Chunk | 34 |
| Session-Origins (`session:<id>`) | 7 Origins / 9 Chunks |
| Duplikate (gleicher Hash, mehrere Origins) | 5 Hashes, 3–13 Kopien |

## Befund

### 1. Die naive Token-Heuristik ist unbrauchbar
Ein erster Lauf gruppierte alle technischen Terme und zählte Ports pro Term: **3.500 Port-
und 4.990 Pfad-„Konflikte"**. Davon ist praktisch alles Artefakt — `bash` „hat" 63 verschiedene
Ports, `name` 45, `host` 40. Diese Wörter stehen in jedem zweiten Chunk; ihre Zahlen sind
Beispiele aus anderen Zusammenhängen.

### 2. Auch bei echten Systemnamen sind die „Konflikte" Attribute
18 von 21 geprüften Systemnamen nennen mehr als eine Zahl. Aufgeschlüsselt:

| System | Werte | Interpretation |
|---|---|---|
| firecrawl | 3002 (14 Origins) · 8081 (2) · 9222/9223 (je 1) · 3000/8000/8001/5432 (Fremdtreffer) | **vier Komponenten**: API 3002, MCP-Server 8081, CDP-Bridge 9222/9223 — die Fremdtreffer stammen aus Chunks, die andere Dienste im selben Abschnitt erwähnen |
| honcho | 11434 (3) · 1001/1237/2026/2525/3002 (je 1) | Ollama 11434 im selben Abschnitt; Rest Beispiele |
| directadmin | 2222 (7) · 25/587 (Mail) · 3000/3456/9000 | Panel-Port versus Mail-Ports |
| himalaya | 993 (eindeutig) | einzelner Dienst, keine Vielfalt |

Daraus folgt: Eine Supersession, die „für firecrawl gilt jetzt 3002" durchsetzt, **löscht den
korrekten MCP-Port 8081**. Die gemessene Vielfalt ist Wissen, kein Widerspruch.

### 3. Der einzige echte Supersessions-Fall ist die Datei-Version
Wird eine SKILL.md oder ein Reference-Dokument geändert, importiert der Importer neu und
**löscht die alten Chunks** (`removed` im Reindex-Log, z. B. −363 am 30.11.). Danach ist nicht
mehr nachvollziehbar, was vorher galt oder seit wann ein Wert steht. Genau hier sitzt der
Nutzen: invalidieren statt löschen, Historie behalten, nur gültige Zeilen durchsuchen.

## Entscheidung für V9

| Teil | Entscheidung |
|---|---|
| Chunk-Supersession für Datei-Versionen | **bauen** — `valid_until`/`superseded_by`, Suche filtert auf gültig, Audit über `include_superseded` |
| Fakten-Merging über Systemnamen | **nicht bauen** — würde korrekte Attribute (3002/8081/9222) gegeneinander ausspielen; die Messung widerlegt den Nutzen für diesen Korpus |
| Duplikate über Origins hinweg | **nicht jetzt** — 5 Hashes mit 3–13 Kopien; der Suchpfad dedupliziert bereits über `seen`, eine echte Bereinigung wäre ein eigener Task |
| Session-Fakten | **nicht jetzt** — 9 Chunks in 7 Origins, zu klein für einen eigenen Mechanismus |

## Was das für die BELIEFMEM-Zahlen bedeutet

BELIEFMEM misst Konfliktauflösung an Dialogen („ich wohne in X" → „ich wohne in Y") und
gewinnt dort +10,8 pp. Unser Korpus ist kein Dialog, sondern eine technische Dokumentation:
Ports, Pfade und Unit-Namen sind **gleichzeitig** wahr. Der belegte Effekt lässt sich deshalb
nicht übertragen, und ein „Deterministisches Überschreiben" wäre hier ein Datenverlust-Risiko,
kein Gewinn. Was übertragbar ist: **Versionierung statt Löschung** — damit bleibt die Frage
„seit wann gilt das" beantwortbar, ohne zu raten.
