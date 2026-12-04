#!/usr/bin/env bash
# Gateway neu starten und fts5_memory end-to-end pruefen.
#
# Warum von Hand: der Gateway-Prozess haelt die Python-Module im Speicher. Ein
# `hermes plugins enable` laedt nur das Manifest neu, nicht den Code. Der Neustart
# kann nicht aus dem Gateway selbst kommen (SIGTERM wuerde den Aufruf mitkillen).
#
# Aufruf in einer Shell AUSSERHALB von Hermes:
#   bash ~/.hermes/plugins/fts5_memory/restart-and-verify.sh
set -euo pipefail

echo "== Gateway neu starten =="
sudo systemctl restart hermes-gateway
# R21-26/F19: festes `sleep 8` war entweder zu kurz oder unnoetig lang. Jetzt wird auf
# den Zustand gewartet (max 60 s), statt zu raten.
for _ in $(seq 1 30); do
  if systemctl is-active --quiet hermes-gateway; then
    break
  fi
  sleep 2
done
systemctl is-active --quiet hermes-gateway || { echo "Gateway nicht aktiv"; exit 1; }

echo
echo "== Ende-zu-Ende-Test ueber den Gateway =="
# R14-11: Der Output wurde nur durch `tail -3` gezeigt und nie geprueft. Ein
# "PROBLEM=Tool ... nicht gefunden" endete mit Exit 0 und darunter stand die
# Erfolgserwartung — der Neustart galt als bestanden, ohne dass etwas geprueft war.
# R21-26: Der Prompt selbst enthaelt die Marker PROBLEM= und id=. Ein Substring-Gate ueber
# den GESAMTEN Output konnte deshalb nie sauber entscheiden ("id=unbekannt" galt als ok).
# Geprueft wird jetzt die ANTWORTZEILE des Modells: genau eine numerische id und ein Text.
prompt='Nutze das Tool fts5_memory_search mit query="Port 3002" und limit=1. Antworte in EINER Zeile: id=<id> text=<erste 60 Zeichen>. Wenn das Tool fehlt oder ein Fehler auftritt: PROBLEM=<Fehlertext>.'
out="$(timeout 180 hermes -z "$prompt" 2>&1 || true)"
printf '%s\n' "$out" | tail -3
antwort="$(printf '%s\n' "$out" | grep -vE '^[[:space:]]*$' | tail -1)"
if grep -qE '(^|[[:space:]])PROBLEM=' <<<"$antwort"; then
  echo
  echo "FEHLER: Der E2E-Test meldet ein Problem (siehe PROBLEM= oben)."
  exit 1
fi
if ! grep -qE '(^|[[:space:]])id=[0-9]+([[:space:]]|$)' <<<"$antwort"; then
  echo
  echo "FEHLER: Der E2E-Test hat keine numerische id geliefert: ${antwort:0:200}"
  exit 1
fi
if ! grep -qE 'text=.+' <<<"$antwort"; then
  echo
  echo "FEHLER: Der E2E-Test hat keinen Text geliefert: ${antwort:0:200}"
  exit 1
fi

echo
echo "== Ergebnis =="
echo "OK: Gateway aktiv, Tool liefert Treffer ueber Port 3002."
echo "Bei Problemen: ~/.hermes/logs/errors.log pruefen."
