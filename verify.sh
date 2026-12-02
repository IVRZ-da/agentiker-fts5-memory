#!/usr/bin/env bash
# Statuspruefung fuer agentiker-fts5-memory. Rein lesend, kein sudo, kein Restart.
#
#   bash ~/.hermes/plugins/fts5_memory/verify.sh
#
# Prueft: Konfiguration, Plugin-Status, Store-Inhalt und Frische, echte Suche
# (inkl. skill-Filter und Tool-Budget), Reindex-Cron, Honcho-Status.
# Der Gateway-Neustart ist NICHT Teil dieses Scripts — der laesst sich nur von einer
# Shell ausserhalb des Gateway-Prozesses ausfuehren (restart-and-verify.sh).
set -uo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${HOME}/.hermes/fts5_memory/memory.db"
PY=/usr/bin/python3

# R13-09: Nur auf einer KOPIE arbeiten. Ein zweiter Store auf der Live-Datei loescht
# beim Schliessen der letzten Verbindung die -wal; ein laufender Gateway haelt danach
# tote Handles und jede Suche endet mit "disk I/O error" (gemessen 02.12.2026:
# verify.sh/labore oeffnen die Live-DB, danach war der Memory-Provider blind).
KOPIE_DIR="$(mktemp -d)"
KOPIE="${KOPIE_DIR}/memory.db"
trap 'rm -rf "$KOPIE_DIR"' EXIT
if [ -f "$DB" ]; then
  "$PY" - "$DB" "$KOPIE" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
PY
  export FTS5_VERIFY_DB="$KOPIE"
  QUELLE="$DB"
  DB="$KOPIE"
fi

echo "== 1. Konfiguration =="
printf '   memory.provider : %s\n' "$(hermes config get memory.provider 2>/dev/null || echo '?')"
printf '   Plugin          : %s\n' "$(hermes plugins list 2>/dev/null | grep -o 'fts5_memory  *│ [a-z]*' | head -1 || echo '?')"
printf '   Version         : %s\n' "$(grep -o 'version: .*' "$PLUGIN_DIR/plugin.yaml" | cut -d' ' -f2)"

echo
echo "== 2. Store (Inhalt und Frische) =="
if [ -f "$DB" ]; then
  "$PY" - "$DB" <<'PY'
import os, sys, time
sys.path.insert(0, os.path.expanduser("~/.hermes/plugins/fts5_memory"))
from store import Store
store = Store(sys.argv[1])
stats = store.stats()
conn = store._connect()
refs = conn.execute("SELECT COUNT(*) FROM entries WHERE scope='references'").fetchone()[0]
ohne_skill = conn.execute("SELECT COUNT(*) FROM entries WHERE skill=''").fetchone()[0]
print(f"   Eintraege    : {stats['entries']}")
print(f"   Groesse      : {stats['db_bytes'] // 1024 // 1024} MB")
print(f"   Quellen      : " + ", ".join(f"{k} {v}" for k, v in sorted(stats['by_source'].items())))
print(f"   Skills       : {len(stats['by_skill'])} (scope='references': {refs}, ohne skill: {ohne_skill})")
print(f"   Letzter Index: {stats['last_indexed'] or 'nie'}")
seiten = conn.execute("PRAGMA page_count").fetchone()[0]
frei = conn.execute("PRAGMA freelist_count").fetchone()[0]
print(f"   Seiten       : {seiten} (frei {frei}, {frei / max(seiten, 1) * 100:.1f} %)")
# integrity-check ist ein Kontrollkommando der FTS-Tabelle: es prueft nur und aendert
# keine Daten. rank=1 ist Pflicht, sonst wird ein fehlender Indexeintrag nicht bemerkt.
gesundheit = store.integrity_check()
print(f"   Integritaet  : {'ok' if gesundheit['ok'] else 'KAPUTT — ' + gesundheit['detail']}")
store.close()
PY
else
  echo "   FEHLT: $DB — importer.py laufen lassen"
fi

echo
echo "== 3. Echte Suche, skill-Filter und Budget =="
"$PY" - <<'PY'
import json, os, sys
sys.path.insert(0, os.path.expanduser("~/.hermes/plugins"))
from fts5_memory import create_provider
# R13-09: gegen die Kopie aus Abschnitt 0, nie gegen die Live-Datei.
db = os.environ.get("FTS5_VERIFY_DB") or ""
prov = create_provider({"dbPath": db} if db else {})
prov.initialize("verify")
for query in ("Port 3002", "honcho-api.service", "vodafone.htpasswd"):
    data = json.loads(prov.handle_tool_call("fts5_memory_search", {"query": query, "limit": 1}))
    treffer = data["results"][0] if data["results"] else {}
    print(f"   {query:22s} -> [{treffer.get('skill') or '-'}] {str(treffer.get('content'))[:80]}")
scope_hits = len(json.loads(prov.handle_tool_call(
    "fts5_memory_search", {"query": "Port 3002", "scope": "ivory-green", "limit": 5}))["results"])
skill_hits = len(json.loads(prov.handle_tool_call(
    "fts5_memory_search", {"query": "Port 3002", "skill": "ivory-green", "limit": 5}))["results"])
print(f"   Filter       : scope='ivory-green' {scope_hits} Treffer, skill='ivory-green' {skill_hits}")
out = prov.handle_tool_call("fts5_memory_search", {"query": "medusa deploy systemd", "limit": 10})
data = json.loads(out)
print(f"   Tool-Budget  : {len(out)} Zeichen, {len(data['results'])} Treffer, "
      f"max Snippet {max((len(r['content']) for r in data['results']), default=0)}")
block = prov.prefetch("Auf welchem Port laeuft die Firecrawl API?")
print(f"   prefetch     : {len(block)} Zeichen (~{len(block)//4} Tokens)")
prov.shutdown()
PY

echo
echo "== 4. Reindex =="
hermes cron list 2>/dev/null | grep -i "fts5" || echo "   KEIN Cronjob eingetragen"
printf '   Log (letzte Zeile): %s\n' "$(tail -1 "${HOME}/.hermes/logs/fts5_reindex.log" 2>/dev/null || echo 'kein Log')"
printf '   Lock              : %s\n' "$([ -f "${HOME}/.hermes/fts5_memory/.reindex.lock" ] && echo vorhanden || echo 'fehlt (ok, wird beim Lauf angelegt)')"

echo
echo "== 5. Honcho (soll aus sein) =="
for unit in honcho-api honcho-deriver; do
  printf '   %-18s %s\n' "$unit" "$(systemctl is-active "$unit" 2>&1)"
done

echo
echo "Erwartung: provider=fts5_memory, Plugin enabled, letzter Index < 24 h,"
echo "           skill-Filter findet mehr als scope-Filter, Tool-Antwort < 6000 Zeichen,"
echo "           Reindex-Cron taeglich 04:30, Honcho inaktiv."
