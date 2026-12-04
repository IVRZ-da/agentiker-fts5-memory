#!/usr/bin/env bash
# Statuspruefung fuer agentiker-fts5-memory. Rein lesend, kein sudo, kein Restart.
#
#   bash ~/.hermes/plugins/fts5_memory/verify.sh ; echo $?
#
# Exit 0 = alle Pruefungen bestanden, 1 = mindestens eine Abweichung, 2 = keine
# DB-Kopie moeglich (dann wird NICHT auf die Produktions-DB ausgewichen).
#
# R14-02: Vorher war der Exit-Code immer 0 — `set -uo pipefail` ohne -e und ein echo
# als letzte Anweisung. Das Skript meldete Erfolg, auch wenn Abschnitt 2 "FEHLT" sagte
# und Abschnitt 3 mit einem Traceback abbrach.
set -uo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${HOME}/.hermes/fts5_memory/memory.db"
LOCK="${HOME}/.hermes/fts5_memory/.reindex.lock"
PY=/usr/bin/python3
fehler=0

defekt() { echo "   FEHLER: $*"; fehler=1; }

# R13-09: Nur auf einer KOPIE arbeiten. Ein zweiter Store auf der Live-Datei loescht
# beim Schliessen der letzten Verbindung die -wal; ein laufender Gateway haelt danach
# tote Handles und jede Suche endet mit "disk I/O error" (gemessen 02.12.2026:
# verify.sh/labore oeffnen die Live-DB, danach war der Memory-Provider blind).
KOPIE_DIR="$(mktemp -d)"
KOPIE="${KOPIE_DIR}/memory.db"
trap 'rm -rf "$KOPIE_DIR"' EXIT
FTS5_VERIFY_DB=""
if [ -f "$DB" ]; then
  # R14-03: Der Exit-Code der Kopie wurde ignoriert. Scheitert sie, lief Abschnitt 3
  # mit create_provider({}) gegen DEFAULTS["dbPath"] — also gegen die Produktions-DB.
  if ! "$PY" - "$DB" "$KOPIE" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
PY
  then
    echo "   FEHLER: Kopie der DB fehlgeschlagen — kein Zugriff auf die Live-DB"
    exit 2
  fi
  FTS5_VERIFY_DB="$KOPIE"
  DB="$KOPIE"
else
  defekt "DB fehlt: ${HOME}/.hermes/fts5_memory/memory.db — importer.py laufen lassen"
fi
export FTS5_VERIFY_DB

echo "== 1. Konfiguration =="
provider="$(hermes config get memory.provider 2>/dev/null || echo '?')"
printf '   memory.provider : %s\n' "$provider"
# R15-08: Die Zeile stand als 'grep -o fts5_memory *│ [a-z]*' gegen die Rich-Tabelle —
# ein Formatwechsel machte daraus '?' ohne defekt. Jetzt JSON (stabil) und der Status
# wird tatsaechlich geprueft.
plugin_zeile="$(hermes plugins list --json 2>/dev/null | "$PY" -c '
import json, sys
try:
    daten = json.load(sys.stdin)
except Exception:
    print("? ?"); raise SystemExit
for p in daten:
    if p.get("name") == "fts5_memory":
        print(p.get("status", "?"), p.get("version", "?"))
        break
else:
    print("? ?")
' 2>/dev/null || echo '? ?')"
printf '   Plugin          : fts5_memory %s\n' "$plugin_zeile"
case "$plugin_zeile" in
  enabled\ *) ;;
  *) defekt "Plugin fts5_memory ist nicht enabled (Status: $plugin_zeile)" ;;
esac
printf '   Version         : %s\n' "$(grep -o 'version: .*' "$PLUGIN_DIR/plugin.yaml" | cut -d' ' -f2)"
[ "$provider" = "fts5_memory" ] || defekt "memory.provider ist '$provider', erwartet 'fts5_memory'"

if [ -n "$FTS5_VERIFY_DB" ]; then
  echo
  echo "== 2. Store (Inhalt und Frische) =="
  "$PY" - "$DB" "$PLUGIN_DIR" <<'PY' || fehler=1
import os, sys, time
# R21-25: die zu PRUEFENDE Installation kommt vom Skript (PLUGIN_DIR), nicht fest aus
# ~/.hermes/plugins. Vorher meldete das Skript die Workspace-Version, importierte aber den
# Live-Code — ein gruenes Ergebnis belegte nichts ueber den geprueften Stand.
sys.path.insert(0, os.path.abspath(sys.argv[2]))
from store import Store
store = Store(sys.argv[1])
probleme = []
try:
    stats = store.stats()
    conn = store._connect()
    refs = conn.execute("SELECT COUNT(*) FROM entries WHERE scope='references' AND valid_until=''").fetchone()[0]
    ohne_skill = conn.execute("SELECT COUNT(*) FROM entries WHERE skill='' AND valid_until=''").fetchone()[0]
    print(f"   Eintraege    : {stats['entries']} (gueltig {stats['valid']}, geschlossen {stats['superseded']})")
    print(f"   Groesse      : {stats['db_bytes'] // 1024 // 1024} MB")
    print(f"   Quellen      : " + ", ".join(f"{k} {v}" for k, v in sorted(stats['by_source'].items()))
          + f" ({stats.get('sources', len(stats['by_source']))} gesamt)")
    # R15-02: by_skill/by_scope sind auf 15 gekappt — die Zahl daneben ist der Bestand.
    print(f"   Skills       : {stats.get('skills_gesamt', len(stats['by_skill']))} "
          f"(Scopes: {stats.get('scopes_gesamt', len(stats['by_scope']))}, "
          f"Zeilen scope='references': {refs}, ohne skill: {ohne_skill})")
    print(f"   Letzter Index: {stats['last_indexed'] or 'nie'}")
    # R21-20: Die Zeile stand bisher nur da. "letzter Index < 24 h" ist aber eine der
    # Zusagen in der Erwartungszeile — jetzt wird sie auch geprueft.
    _li = stats["last_indexed"] or ""
    _alter = None
    if _li:
        try:
            _alter = (time.time() - time.mktime(time.strptime(_li, "%Y-%m-%dT%H:%M:%S"))) / 3600.0
        except ValueError:
            _alter = None
    if _alter is None:
        probleme.append("last_indexed fehlt oder ist unlesbar")
    elif _alter > 24:
        probleme.append(f"letzter Index {_alter:.1f} h alt (erwartet < 24 h)")
    seiten = conn.execute("PRAGMA page_count").fetchone()[0]
    frei = conn.execute("PRAGMA freelist_count").fetchone()[0]
    print(f"   Seiten       : {seiten} (frei {frei}, {frei / max(seiten, 1) * 100:.1f} %)")
    # integrity-check ist ein Kontrollkommando der FTS-Tabelle: es prueft nur und aendert
    # keine Daten. rank=1 ist Pflicht, sonst wird ein fehlender Indexeintrag nicht bemerkt.
    gesundheit = store.integrity_check()
    print(f"   Integritaet  : {'ok' if gesundheit['ok'] else 'KAPUTT — ' + gesundheit['detail']}")
    if not gesundheit["ok"]:
        probleme.append("Integritaet kaputt")
    # R20-05: der FTS-Check allein blieb gruen, als query_log schon seitenweise zerstoert
    # war. quick_check laeuft mit und muss ebenfalls sauber sein.
    db_ok = gesundheit.get("db_ok", True)
    print(f"   DB-Struktur  : {'ok' if db_ok else 'KAPUTT — ' + gesundheit.get('db_detail', '')}")
    if not db_ok:
        probleme.append("DB-Struktur kaputt")
    if stats["valid"] == 0:
        probleme.append("kein gueltiger Eintrag")
finally:
    store.close()
sys.exit(1 if probleme else 0)
PY
fi

echo
echo "== 3. Echte Suche, skill-Filter und Budget =="
if [ -z "$FTS5_VERIFY_DB" ]; then
  defekt "keine DB-Kopie — Abschnitt 3 uebersprungen (kein Zugriff auf die Live-DB)"
else
  "$PY" - <<'PY'
import json, os, sys
sys.path.insert(0, os.path.expanduser("~/.hermes/plugins"))
from fts5_memory import create_provider
# R14-03: ohne Kopie gar nicht erst starten — create_provider({}) faellt auf die
# Produktions-DB zurueck und legt sie bei fehlender Datei sogar neu an.
db = os.environ.get("FTS5_VERIFY_DB") or ""
if not db or not os.path.exists(db):
    print("   FEHLT: FTS5_VERIFY_DB — Abbruch statt Zugriff auf die Live-DB")
    sys.exit(2)
probleme = []
prov = create_provider({"dbPath": db})
prov.initialize("verify")
try:
    for query in ("Port 3002", "honcho-api.service", "vodafone.htpasswd"):
        data = json.loads(prov.handle_tool_call("fts5_memory_search", {"query": query, "limit": 1}))
        treffer = data["results"][0] if data.get("results") else {}
        print(f"   {query:22s} -> [{treffer.get('skill') or '-'}] {str(treffer.get('content'))[:80]}")
        if not treffer:
            probleme.append(f"kein Treffer fuer {query!r}")
    scope_hits = len(json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port 3002", "scope": "ivory-green", "limit": 5}))["results"])
    skill_hits = len(json.loads(prov.handle_tool_call(
        "fts5_memory_search", {"query": "Port 3002", "skill": "ivory-green", "limit": 5}))["results"])
    print(f"   Filter       : scope='ivory-green' {scope_hits} Treffer, skill='ivory-green' {skill_hits}")
    if skill_hits < scope_hits:
        probleme.append(f"skill-Filter ({skill_hits}) findet weniger als scope ({scope_hits})")
    out = prov.handle_tool_call("fts5_memory_search", {"query": "medusa deploy systemd", "limit": 10})
    data = json.loads(out)
    max_snip = max((len(r.get("content") or "") for r in data.get("results", [])), default=0)
    print(f"   Tool-Budget  : {len(out)} Zeichen, {len(data['results'])} Treffer, max Snippet {max_snip}")
    if len(out) > 6000:
        probleme.append(f"Tool-Antwort {len(out)} Zeichen > 6000")
    block = prov.prefetch("Auf welchem Port laeuft die Firecrawl API?")
    print(f"   prefetch     : {len(block)} Zeichen (~{len(block)//4} Tokens)")
    if not block.strip():
        probleme.append("prefetch liefert einen leeren Block")
finally:
    prov.shutdown()
sys.exit(1 if probleme else 0)
PY
  rc=$?
  [ $rc -eq 0 ] || { echo "   FEHLER: Abschnitt 3 exit $rc"; fehler=1; }
fi

echo
echo "== 4. Reindex =="
# pipefail: `hermes cron list` endet hier mit != 0, die Pipeline galt damit als
# fehlgeschlagen, obwohl der Eintrag vorhanden war. Output erst einsammeln.
cron_out="$(hermes cron list 2>/dev/null || true)"
if grep -qi "fts5" <<<"$cron_out"; then
  grep -i "fts5" <<<"$cron_out" | sed 's/^/   /'
  # R21-20: Die Erwartungszeile sagt "Reindex-Cron taeglich 04:30". Geprueft wurde
  # bisher nur, dass irgendwo "fts5" steht — ein Cron auf "0 3 * * *" galt als ok.
  reindex="$(grep -i -A3 "Name:.*fts5" <<<"$cron_out" || true)"
  if ! grep -qE "30 4 \* \* \*" <<<"$reindex"; then
    defekt "fts5-Reindex laeuft nicht taeglich 04:30 (Schedule: $(grep -iE 'Schedule:' <<<"$reindex" | head -1 | sed 's/^ *//'))"
  fi
else
  defekt "kein fts5-Cronjob eingetragen"
fi
printf '   Log (letzte Zeile): %s\n' "$(tail -1 "${HOME}/.hermes/logs/fts5_reindex.log" 2>/dev/null || echo 'kein Log')"
# Nebenbefund R14: Die Datei wird nie geloescht, ihre Existenz sagt also nichts.
# Eine Sperre, die sich sofort nehmen laesst, gehoert niemandem.
if [ -f "$LOCK" ]; then
  if flock -n "$LOCK" true 2>/dev/null; then
    echo "   Lock              : vorhanden, aber frei (Reste — kein Lauf aktiv)"
  else
    echo "   Lock              : gehalten (Lauf aktiv)"
  fi
else
  echo "   Lock              : fehlt (ok)"
fi

echo
echo "== 5. Honcho (soll aus sein) =="
for unit in honcho-api honcho-deriver; do
  zustand="$(systemctl is-active "$unit" 2>&1)"
  printf '   %-18s %s\n' "$unit" "$zustand"
  [ "$zustand" = "inactive" ] || defekt "$unit ist $zustand, erwartet inactive"
done

echo
echo "Erwartung: provider=fts5_memory, Plugin enabled, letzter Index < 24 h,"
echo "           skill-Filter findet mehr als scope-Filter, Tool-Antwort < 6000 Zeichen,"
echo "           Reindex-Cron taeglich 04:30, Honcho inaktiv."
if [ $fehler -eq 0 ]; then echo "Ergebnis : OK"; else echo "Ergebnis : ABWEICHUNGEN — siehe FEHLER-Zeilen"; fi
exit $fehler
