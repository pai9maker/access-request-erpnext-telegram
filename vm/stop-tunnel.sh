#!/bin/bash
# Stops the public tunnels started by vm/start-tunnel.sh. Nothing else touches them:
# the tunnels exist only while this script's counterpart is running.
set -uo pipefail

ENV_FILE="$HOME/.config/erp-vm/tunnel.env"

if pgrep -f "cloudflared tunnel" >/dev/null; then
  pkill -f "cloudflared tunnel" || true
  echo "tunnels stopped"
else
  echo "tunnels were not running"
fi
rm -f "$ENV_FILE"
