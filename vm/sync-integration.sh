#!/bin/bash
# Runs on the VM. Re-points the integration at the current public addresses and
# makes Activepieces register the Telegram webhook again.
#
# Why this is needed: a Telegram bot has exactly one webhook, and Activepieces
# registers it at AP_FRONTEND_URL when the trigger is enabled. Cloudflare quick
# tunnels get a new hostname on every start, so after restarting the tunnels the
# trigger must be enabled again or the buttons stop working.
#
# Arguments: ERP_PUBLIC_URL in the environment (optional, used for host_name).
set -euo pipefail

cd "$HOME/apps/access-scripts"
set -a
. "$HOME/apps/access-demo.env"
set +a
. "$HOME/apps/access-flows.env"

echo "notification flow: $NOTIFICATION_FLOW"
echo "decision flow:     $DECISION_FLOW"

# 1. ERPNext must call the current notification flow.
cd "$HOME/apps/frappe_docker"
docker compose exec -T backend bench --site frontend set-config \
	access_request_webhook_url "http://192.168.64.5:8081/api/v1/webhooks/$NOTIFICATION_FLOW" </dev/null
# The secret lives in access-demo.env, not in the database; restore it after a
# database rebuild as well, or every notification is rejected by Activepieces.
if [ -n "${WEBHOOK_SECRET:-}" ]; then
	docker compose exec -T backend bench --site frontend set-config \
		access_request_webhook_secret "$WEBHOOK_SECRET" </dev/null
fi
if [ -n "${ERP_PUBLIC_URL:-}" ]; then
	docker compose exec -T backend bench --site frontend set-config host_name "$ERP_PUBLIC_URL" </dev/null
fi
docker compose exec -T backend bench --site frontend clear-cache </dev/null >/dev/null 2>&1 || true

# 2. Disabling and enabling the flow runs the Telegram trigger's onEnable
#    hook, which calls setWebhook with this Activepieces address and secret.
cd "$HOME/apps/access-scripts"
python3 - "$DECISION_FLOW" <<'PY'
import json
import sys

import ap_lib

flow_id = sys.argv[1]
for status in ("DISABLED", "ENABLED"):
	code, out = ap_lib.call(
		"POST", f"/flows/{flow_id}", {"type": "CHANGE_STATUS", "request": {"status": status}}
	)
	if code >= 400:
		raise SystemExit(f"{status} -> {code} {json.dumps(out)[:400]}")
	print(f"flow {status.lower()}")
PY

# 3. Prove Telegram now points at this flow and that the ERP webhook answers.
#    The proxy and the Telegram API occasionally return an empty body right
#    after Activepieces is recreated, so retry instead of turning a transient
#    diagnostic failure into a manual step.
sleep 2
for attempt in 1 2 3 4 5; do
	if info="$(curl -s -m 20 -x http://192.168.64.1:3128 \
		"https://api.telegram.org/bot$TG_BOT_TOKEN/getWebhookInfo")" &&
		printf '%s' "$info" | python3 -c 'import json,sys; d=json.load(sys.stdin)["result"]; print("telegram webhook:", d["url"]); print("pending updates: ", d["pending_update_count"])'; then
		break
	fi
	if [ "$attempt" = 5 ]; then
		echo "warning: could not read Telegram webhook info after 5 attempts" >&2
	fi
	sleep 3
done

code=$(curl -s -m 10 -o /dev/null -w '%{http_code}' http://127.0.0.1/api/method/ping || true)
echo "erp ping:          $code"
