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
timeout 180 hermes -z 'Nutze das Tool fts5_memory_search mit query="Port 3002" und limit=1. Antworte in EINER Zeile: id=<id> text=<erste 60 Zeichen>. Wenn das Tool fehlt oder ein Fehler auftritt: PROBLEM=<Fehlertext>.' \
  | tail -3

echo
echo "== Erwartung =="
echo "id=9537 oder eine andere id mit Text ueber Port 3002 / Firewall."
echo "Bei PROBLEM: ~/.hermes/logs/errors.log pruefen."
