#!/usr/bin/env bash
# Statuspruefung fuer agentiker-fts5-memory. Rein lesend, kein sudo, kein Restart.
#
#   bash ~/.hermes/plugins/fts5_memory/verify.sh
#
# Prueft: Konfiguration, Plugin-Status, Store-Inhalt, echte Suche, optional den
# Gateway-Pfad. Der Gateway-Neustart ist NICHT Teil dieses Scripts — der laesst sich
# nur von einer Shell ausserhalb des Gateway-Prozesses ausfuehren.
set -uo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DB="${HOME}/.hermes/fts5_memory/memory.db"

echo "== 1. Konfiguration =="
printf '   memory.provider : %s\n' "$(hermes config get memory.provider 2>/dev/null || echo '?')"
printf '   Plugin          : %s\n' "$(hermes plugins list 2>/dev/null | grep -o 'fts5_memory  *│ [a-z]*' | head -1 || echo '?')"

echo
echo "== 2. Store =="
if [ -f "$DB" ]; then
  python3 - "$DB" <<'PY'
import os, sys
sys.path.insert(0, os.path.expanduser("~/.hermes/plugins/fts5_memory"))
from store import Store
stats = Store(sys.argv[1]).stats()
print(f"   Eintraege : {stats['entries']}")
print(f"   Groesse   : {stats['db_bytes'] // 1024 // 1024} MB")
print(f"   Quellen   : " + ", ".join(f"{k} {v}" for k, v in sorted(stats['by_source'].items())))
PY
else
  echo "   FEHLT: $DB — importer.py laufen lassen"
fi

echo
echo "== 3. Echte Suche =="
python3 - <<'PY'
import os, sys
sys.path.insert(0, os.path.expanduser("~/.hermes/plugins"))
from fts5_memory import create_provider
prov = create_provider({})
prov.initialize("verify")
for query in ("Port 3002", "honcho-api.service", "vodafone.htpasswd"):
    hits = prov.handle_tool_call("fts5_memory_search", {"query": query, "limit": 1})
    print(f"   {query:24s} -> {hits[:110]}")
block = prov.prefetch("Auf welchem Port laeuft die Firecrawl API?")
print(f"   prefetch-Block    : {len(block)} Zeichen (~{len(block)//4} Tokens)")
prov.shutdown()
PY

echo
echo "== 4. Honcho (soll aus sein) =="
for unit in honcho-api honcho-deriver; do
  printf '   %-18s %s\n' "$unit" "$(systemctl is-active "$unit" 2>&1)"
done

echo
echo "Erwartung: provider=fts5_memory, Plugin enabled, Treffer mit Inhalt, Honcho inaktiv."
