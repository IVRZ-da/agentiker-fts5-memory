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
sleep 8
systemctl is-active hermes-gateway || { echo "Gateway nicht aktiv"; exit 1; }

echo
echo "== Ende-zu-Ende-Test ueber den Gateway =="
# R14-11: Der Output wurde nur durch `tail -3` gezeigt und nie geprueft. Ein
# "PROBLEM=Tool ... nicht gefunden" endete mit Exit 0 und darunter stand die
# Erfolgserwartung — der Neustart galt als bestanden, ohne dass etwas geprueft war.
out="$(timeout 180 hermes -z 'Nutze das Tool fts5_memory_search mit query="Port 3002" und limit=1. Antworte in EINER Zeile: id=<id> text=<erste 60 Zeichen>. Wenn das Tool fehlt oder ein Fehler auftritt: PROBLEM=<Fehlertext>.' 2>&1 || true)"
printf '%s\n' "$out" | tail -3
if grep -q 'PROBLEM=' <<<"$out"; then
  echo
  echo "FEHLER: Der E2E-Test meldet ein Problem (siehe PROBLEM= oben)."
  exit 1
fi
if ! grep -q 'id=' <<<"$out"; then
  echo
  echo "FEHLER: Der E2E-Test hat keine id geliefert."
  exit 1
fi

echo
echo "== Ergebnis =="
echo "OK: Gateway aktiv, Tool liefert Treffer ueber Port 3002."
echo "Bei Problemen: ~/.hermes/logs/errors.log pruefen."
