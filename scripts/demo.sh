#!/usr/bin/env bash
# Scénario de démo : projet -> ticket -> assignation -> changements de statut -> notifications.
# Usage : ./scripts/demo.sh [URL_PROJETS] [URL_TICKETS] [URL_NOTIFS]
#   local (dapr run -f .) : ./scripts/demo.sh http://localhost:8002 http://localhost:8001 http://localhost:8003
#   Kubernetes           : ./scripts/demo.sh   (utilise http://tickets.local)
set -euo pipefail
P=${1:-http://tickets.local}; T=${2:-$P}; N=${3:-$P}
j() { python3 -c "import sys,json; print(json.load(sys.stdin)['$1'])"; }

PID=$(curl -sf -X POST "$P/projects" -H 'Content-Type: application/json' \
  -d '{"key":"OPS","name":"Plateforme DevOps","members":["amira","youssef"]}' | j id)
echo "Projet : $PID"

TID=$(curl -sf -X POST "$T/tickets" -H 'Content-Type: application/json' \
  -d "{\"title\":\"Pipeline CI en échec sur main\",\"description\":\"Le job build échoue\",\"project_id\":\"$PID\",\"priority\":\"critical\",\"reporter\":\"amira\"}" | j id)
echo "Ticket : $TID"

curl -sf -X PATCH "$T/tickets/$TID/assign" -H 'Content-Type: application/json' -d '{"assignee":"youssef"}' >/dev/null
curl -sf -X PATCH "$T/tickets/$TID/status" -H 'Content-Type: application/json' -d '{"status":"in_progress"}' >/dev/null
curl -sf -X PATCH "$T/tickets/$TID/status" -H 'Content-Type: application/json' -d '{"status":"resolved"}' >/dev/null

echo "Transition interdite (resolved -> in_progress), réponse attendue 409 :"
curl -s -o /dev/null -w "  HTTP %{http_code}\n" -X PATCH "$T/tickets/$TID/status" \
  -H 'Content-Type: application/json' -d '{"status":"in_progress"}'

sleep 2
echo "Ticket final :"; curl -sf "$T/tickets/$TID"; echo
echo "Notifications reçues :"; curl -sf "$N/notifications"; echo
