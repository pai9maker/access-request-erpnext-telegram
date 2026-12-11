#!/bin/bash
# Shows the stand addresses and accounts without printing secrets.
#
#   ./vm/show-credentials.sh            # links + logins, no passwords
#   ./vm/show-credentials.sh --secrets  # also print passwords/tokens (keep private)
set -euo pipefail

STATE="${HOME}/.config/erp-vm"
[ -f "$STATE/tunnel.env" ] && . "$STATE/tunnel.env"

echo "Стенд «Заявка на доступ»"
echo
echo "  ERPNext       ${ERP_PUBLIC_URL:-http://192.168.64.5}"
echo "  Activepieces  ${AP_PUBLIC_URL:-http://192.168.64.5:8081}"
echo "  Telegram-бот  https://t.me/em_erpbot"
echo "  Трекер        https://github.com/users/pai9maker/projects/2"
echo "  Репозиторий   https://github.com/pai9maker/access-request-erpnext-telegram"
echo
echo "Учётные записи (пароли — в файлах ниже):"
echo "  ERPNext Administrator      Administrator"
echo "  ERPNext согласующий        maria.sidorova@example.com"
echo "  ERPNext заявитель          ivan.petrov@example.com"
echo "  ERPNext заявитель          petr.orlov@example.com"
echo "  Activepieces owner         owner@example.com"
echo
echo "Файлы с паролями и токенами:"
echo "  cat ~/.config/erp-vm/credentials.txt          # ВМ, Administrator, бот"
echo "  ssh erp-vm 'cat ~/apps/access-demo.env'        # AP, Telegram, ERP-токен"
echo "  ssh erp-vm 'cat ~/apps/activepieces/.env'      # ключи Activepieces"
echo
if [ "${1:-}" = "--secrets" ]; then
  echo "=========== ~/.config/erp-vm/credentials.txt ==========="
  cat "$STATE/credentials.txt"
  echo
  echo "=========== ~/apps/access-demo.env (VM) ==========="
  ssh erp-vm 'cat ~/apps/access-demo.env'
fi
