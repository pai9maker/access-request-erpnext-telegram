#!/bin/bash
# One-command health check of the public stand and the business rules.
#
#   ./tools/e2e-check.sh              # links, 19/19 checks, 8/8 smoke
#   ./tools/e2e-check.sh --status AR-2026-00002
#
# The Telegram button itself needs a human: after creating a request, press
# "Согласовать" or "Отклонить" in the chat and pass the request name to --status.
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
STATE="${HOME}/.config/erp-vm"
if [ -f "$STATE/tunnel.env" ]; then
  # shellcheck disable=SC1091
  . "$STATE/tunnel.env"
fi

ERP_URL="${ERP_PUBLIC_URL:-http://192.168.64.5}"
AP_URL="${AP_PUBLIC_URL:-http://192.168.64.5:8081}"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10 erp-vm)

echo "== public links"
printf '  ERPNext       %s  ' "$ERP_URL"
curl -s -m 20 -o /dev/null -w 'HTTP %{http_code}\n' "$ERP_URL/api/method/ping"
printf '  Activepieces  %s  ' "$AP_URL"
AP_OWNER_PASSWORD="${AP_OWNER_PASSWORD:-$(cat "$STATE/ap-owner-password.txt" 2>/dev/null || true)}"
curl -s -m 20 -o /dev/null -w 'HTTP %{http_code}\n' -X POST \
  "$AP_URL/api/v1/authentication/sign-in" -H 'Content-Type: application/json' \
  -d "$(AP_OWNER_PASSWORD="$AP_OWNER_PASSWORD" python3 -c 'import json,os; print(json.dumps({"email":"owner@example.com","password":os.environ.get("AP_OWNER_PASSWORD","")}))')"

echo "== activepieces secrets"
"${SSH[@]}" 'cat > ~/apps/access-scripts/check_secrets.py' < "$DIR/activepieces/check_secrets.py"
"${SSH[@]}" 'cd ~/apps/access-scripts && set -a && . ~/apps/access-demo.env && set +a && python3 check_secrets.py'

echo "== business rules"
"${SSH[@]}" 'cd ~/apps/frappe_docker && docker compose exec -T backend bench --site frontend execute access_requests.checks.run </dev/null 2>&1' \
  | grep -oE '"passed": [0-9]+|"total": [0-9]+' | tail -2
"${SSH[@]}" 'cd ~/apps/frappe_docker && docker compose exec -T backend bench --site frontend execute access_requests.smoke.run </dev/null 2>&1' \
  | grep -oE '"passed": [0-9]+|"failed": [0-9]+' | tail -2

if [ "${1:-}" = "--status" ] && [ -n "${2:-}" ]; then
  echo "== request $2"
  "${SSH[@]}" "cd ~/apps/frappe_docker && docker compose exec -T backend bash -lc 'cd /home/frappe/frappe-bench/sites && ../env/bin/python - <<PY
import frappe
frappe.init(site=\"frontend\"); frappe.connect()
d = frappe.get_doc(\"Access Request\", \"$2\")
print(\"  status:\", d.status, \" source:\", d.decided_by_source, \" decided_at:\", d.decided_at)
print(\"  telegram:\", d.telegram_chat_id, \"message\", d.telegram_message_id, \"notified\", d.notified_at)
print(\"  error:\", (d.notification_error or \"\")[:160])
PY'" 2>&1 | grep -v Warning | tail -4
fi

echo
echo "Дальше: создайте заявку в ERPNext как ivan.petrov@example.com и нажмите кнопку в Telegram."
echo "Если карточка не пришла — проверьте Telegram Chat ID у maria.sidorova@example.com."
