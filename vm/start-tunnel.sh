#!/bin/bash
# Public addresses for reviewers: two Cloudflare quick tunnels (ERPNext, Activepieces).
#
# Quick tunnels need no account, but the address changes on every start. The
# script writes the fresh addresses to ~/.config/erp-vm/tunnel.env and points
# Activepieces at its public address, because Telegram can only deliver
# button presses to an HTTPS address that is reachable from the internet.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
STATE_DIR="$HOME/.config/erp-vm"
LOG_DIR="$HOME/Library/Logs"
ENV_FILE="$STATE_DIR/tunnel.env"
VM_IP="${VM_HOST_IP:-192.168.64.5}"
SSH_CMD=(ssh -o BatchMode=yes -o ConnectTimeout=10 "${VM_SSH_HOST:-ubuntu@192.168.64.5}")

CLOUDFLARED="$(command -v cloudflared || true)"
if [ -z "$CLOUDFLARED" ]; then
  echo "cloudflared is not installed:  brew install cloudflared" >&2
  exit 1
fi

"$DIR/stop-tunnel.sh" >/dev/null 2>&1 || true
mkdir -p "$STATE_DIR"

# start_tunnel <name> <local url>
start_tunnel() {
  local log="$LOG_DIR/erp-tunnel-$1.log"
  local url
  : >"$log"
  nohup "$CLOUDFLARED" tunnel --no-autoupdate --protocol http2 \
    --url "$2" >>"$log" 2>&1 &
  disown
  for _ in $(seq 1 40); do
    url="$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$log" | head -1 || true)"
    if [ -n "$url" ]; then
      echo "$url"
      return 0
    fi
    sleep 1
  done
  echo "tunnel '$1' did not report an address, see $log" >&2
  return 1
}

echo "starting tunnels (the addresses change on every run)..."
AP_URL="$(start_tunnel ap "http://$VM_IP:8081")"
ERP_URL="$(start_tunnel erp "http://$VM_IP:80")"

cat >"$ENV_FILE" <<EOF
# Public addresses of the rehearsal stand, refreshed by vm/start-tunnel.sh
AP_PUBLIC_URL=$AP_URL
ERP_PUBLIC_URL=$ERP_URL
EOF
chmod 600 "$ENV_FILE"

# Activepieces must know its public address: links, cookies and the Telegram webhook.
"${SSH_CMD[@]}" "AP_PUBLIC_URL='$AP_URL' bash -s" <<'REMOTE'
set -euo pipefail
cd ~/apps/activepieces
# Guard against a clobbered or unwritable .env: without these keys Activepieces
# loses its database password and encryption key.
if ! grep -q '^AP_POSTGRES_PASSWORD=' .env 2>/dev/null; then
  echo "ERROR: ~/apps/activepieces/.env is missing AP_* settings; restore it from .env.backup" >&2
  exit 1
fi
[ -w .env ] || sudo chown "$(id -u):$(id -g)" .env
cp .env .env.backup
if grep -q '^AP_FRONTEND_URL=' .env; then
  sed -i "s#^AP_FRONTEND_URL=.*#AP_FRONTEND_URL=$AP_PUBLIC_URL#" .env
else
  echo "AP_FRONTEND_URL=$AP_PUBLIC_URL" >>.env
fi
docker compose up -d --force-recreate activepieces >/dev/null 2>&1
REMOTE

# Give the container a moment and report what is reachable.
code="000"
for _ in $(seq 1 60); do
  code="$(curl -s -m 8 -o /dev/null -w '%{http_code}' -X POST "$AP_URL/api/v1/authentication/sign-in" \
    -H 'Content-Type: application/json' -d '{}' || true)"
  if [ "$code" = "400" ] || [ "$code" = "200" ]; then
    break
  fi
  sleep 2
done

# Both stacks can still be booting when start-vm.sh calls us.
for _ in $(seq 1 40); do
  erp="$(curl -s -m 5 -o /dev/null -w '%{http_code}' "http://$VM_IP/api/method/ping" || true)"
  [ "$erp" = "200" ] && break
  sleep 3
done

# Deploy the current flow builder and secret checker from the repository, then
# rebuild both flows. This keeps a rotated secret, a fresh Activepieces database
# or a changed flow definition in sync without any manual step; the new flow ids
# are written to ~/apps/access-flows.env for sync-integration.sh below.
REPO_DIR="$(cd "$DIR/.." && pwd)"
"${SSH_CMD[@]}" 'mkdir -p ~/apps/access-scripts'
for name in ap_lib.py build_flows.py check_secrets.py; do
  "${SSH_CMD[@]}" "cat > ~/apps/access-scripts/$name" <"$REPO_DIR/activepieces/$name"
done
"${SSH_CMD[@]}" 'cd ~/apps/access-scripts && set -a && . ~/apps/access-demo.env && set +a && python3 build_flows.py'

# Re-point the integration: ERPNext webhook, site URL and the Telegram webhook.
"${SSH_CMD[@]}" "ERP_PUBLIC_URL='$ERP_URL' bash -s" <"$DIR/sync-integration.sh"

echo
echo "Activepieces : $AP_URL   (HTTP $code)"
echo "ERPNext      : $ERP_URL"
echo "saved to $ENV_FILE"
