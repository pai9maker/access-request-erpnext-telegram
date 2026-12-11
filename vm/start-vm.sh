#!/bin/bash
# Starts the rehearsal VM together with the helper proxy and shows how to reach it.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
UTMCTL="/Applications/UTM.app/Contents/MacOS/utmctl"
VM_NAME="${VM_NAME:-Ubuntu 22.04}"
SSH_HOST="${VM_SSH_HOST:-ubuntu@192.168.64.5}"
LOG="$HOME/Library/Logs/erp-vm-proxy.log"

# 1. Helper proxy: gives the VM access to the hosts that need the VPN routes.
if ! pgrep -f "/vm-proxy\.py" >/dev/null; then
  mkdir -p "$(dirname "$LOG")"
  nohup /usr/bin/python3 "$DIR/vm-proxy.py" >>"$LOG" 2>&1 &
  disown
  echo "helper proxy started (pid $!), log: $LOG"
fi

# 2. The VM itself.
if [ "$("$UTMCTL" status "$VM_NAME")" != "started" ]; then
  open -a UTM
  "$UTMCTL" start "$VM_NAME"
  echo "VM '$VM_NAME' is starting"
fi

# 3. Wait for SSH (about two minutes; a forced fsck can add a minute).
for _ in $(seq 1 90); do
  if ssh -o BatchMode=yes -o ConnectTimeout=3 "$SSH_HOST" true 2>/dev/null; then
    echo "VM is up: $SSH_HOST   (from a terminal: ssh erp-vm)"
    echo "  ERPNext       http://192.168.64.5"
    echo "  Activepieces  http://192.168.64.5:8081"
    echo
    # Public addresses are needed by reviewers and by Telegram (buttons are
    # delivered over HTTPS). Quick tunnels get a new host each time.
    if command -v cloudflared >/dev/null; then
      exec "$DIR/start-tunnel.sh"
    fi
    echo "cloudflared is not installed: public links are off (brew install cloudflared)" >&2
    exit 0
  fi
  sleep 1
done

echo "The VM did not answer on SSH within 90 seconds ($SSH_HOST)." >&2
exit 1
