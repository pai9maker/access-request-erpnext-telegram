#!/bin/bash
# Shuts the VM down cleanly (poweroff inside the guest) and stops the helper proxy.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
UTMCTL="/Applications/UTM.app/Contents/MacOS/utmctl"
VM_NAME="${VM_NAME:-Ubuntu 22.04}"
SSH_HOST="${VM_SSH_HOST:-ubuntu@192.168.64.5}"

# The public tunnels connect to this VM only; nothing should keep publishing it.
"$DIR/stop-tunnel.sh" || true

if [ "$("$UTMCTL" status "$VM_NAME")" = "started" ]; then
  # Ask the guest to shut down; if SSH is unavailable, send an ACPI power-down request instead.
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$SSH_HOST" "nohup sh -c 'sync; sudo shutdown -h now' >/dev/null 2>&1 &" \
    || "$UTMCTL" stop "$VM_NAME" --request
  for _ in $(seq 1 40); do
    [ "$("$UTMCTL" status "$VM_NAME")" = "stopped" ] && break
    sleep 3
  done
  echo "VM '$VM_NAME' is $("$UTMCTL" status "$VM_NAME")"
fi

if pkill -f "/vm-proxy\.py"; then
  echo "helper proxy stopped"
fi
