# Локальная ВМ для репетиции тестового задания

Ubuntu 22.04.5 (arm64) в UTM на Apple Virtualization: 4 vCPU, 8 ГБ ОЗУ, 60 ГБ диск.
ВМ называется `Ubuntu 22.04`, лежит в `~/Library/Containers/com.utmapp.UTM/Data/Documents/`.

## Как пользоваться

| Действие | Команда |
| --- | --- |
| Запустить ВМ, прокси и публичные туннели | `./start-vm.sh` |
| Погасить туннели, ВМ и прокси | `./stop-vm.sh` |
| Только публичные туннели (при уже запущенной ВМ) | `./start-tunnel.sh` |
| Только погасить туннели | `./stop-tunnel.sh` |
| Зайти по SSH (без пароля, ключ `~/.ssh/id_ed25519`) | `ssh erp-vm` |
| Пароли и логины | `cat ~/.config/erp-vm/credentials.txt` |

`start-vm.sh` в конце запускает `start-tunnel.sh`, потому что Telegram нужен публичный HTTPS.
`stop-vm.sh` сначала гасит туннели и только потом выключает ВМ: после остановки не остаётся
ни одного фонового процесса. Автозапуска при входе в Mac нет.

## Адреса

| Сервис | Адрес | Где лежит в ВМ |
| --- | --- | --- |
| ERPNext 16.62 | http://192.168.64.5 (также `:8080`) | `~/apps/frappe_docker`, compose-проект `erp` |
| Activepieces 0.94.0 | http://192.168.64.5:8081 | `~/apps/activepieces` |
| Публичный ERPNext | `$ERP_PUBLIC_URL` из `~/.config/erp-vm/tunnel.env` | Cloudflare quick tunnel |
| Публичный Activepieces | `$AP_PUBLIC_URL` из того же файла | Cloudflare quick tunnel |

Адрес `192.168.64.5` у ВМ статический (`/etc/netplan/01-erp-vm.yaml`), `192.168.64.1` — это сам Mac.

## Зачем нужен прокси-помощник (`vm-proxy.py`)

Mac выходит в интернет через VPN с раздельными маршрутами, а трафик ВМ эти маршруты не использует.
Поэтому напрямую из ВМ отвечают лишь немногие хосты (github.com, архив Ubuntu), а Docker Hub, PyPI,
реестр piece'ов Activepieces и `api.telegram.org` недоступны.

`vm-proxy.py` — маленький HTTP/HTTPS-прокси на Mac (`192.168.64.1:3128`). Он принимает соединения
только из сети ВМ и сам ходит в интернет со стороны Mac, где VPN работает. В ВМ на него уже настроены:

* apt — `/etc/apt/apt.conf.d/99proxy`;
* Docker daemon (скачивание образов) — `/etc/systemd/system/docker.service.d/proxy.conf`;
* контейнер Activepieces — `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`, `NODE_USE_ENV_PROXY=1`
  в `~/apps/activepieces/docker-compose.yml`.

Без запущенного прокси ВМ работает, ERPNext и Activepieces открываются, но нельзя ничего скачать
и Activepieces не достучится до Telegram. Лог прокси: `~/Library/Logs/erp-vm-proxy.log`.

## Что настроено в ВМ

* Пользователь `ubuntu`: SSH по ключу, `sudo` без пароля, состоит в группе `docker`.
* Сеть: статический адрес, cloud-init сетью больше не управляет
  (`/etc/cloud/cloud.cfg.d/99-disable-network-config.cfg`).
* Docker 29 и Docker Compose v5. Оба стека стартуют автоматически при загрузке ВМ.
* ERPNext: `pwd.yml` + `pwd.override.yml` (порт 80, перезапуск `unless-stopped`);
  выбор файлов задаётся в `~/apps/frappe_docker/.env`.
* Консоль ВМ — это экран в окне UTM (`console=tty0`). Последовательный порт
  (serial) из конфигурации ВМ удалён: если к нему никто не подключён, гостевая
  система на нём зависала, и ВМ переставала грузиться. Для входа в окне UTM:
  логин `ubuntu`, пароль в файле доступов.

## Публичные ссылки и Telegram

Quick tunnel не требует аккаунта Cloudflare, но выдаёт новый адрес при каждом запуске.
`start-tunnel.sh` пишет текущие адреса в `~/.config/erp-vm/tunnel.env`, обновляет
`AP_FRONTEND_URL` в `~/apps/activepieces/.env`, `host_name` ERPNext и URL вебхука ERPNext,
а затем вызывает `sync-integration.sh`.

`sync-integration.sh` делает то, что нельзя забыть руками: выключает и снова включает flow 2
в Activepieces. При включении trigger сам вызывает `setWebhook` с текущим публичным адресом и
своим секретным заголовком. Если зарегистрировать вебхук вручную через Bot API, Activepieces
потеряет секрет и начнёт отбрасывать нажатия («Webhook trigger returned no payloads»).

Проверить, куда сейчас смотрит Telegram:

```bash
source ~/.config/erp-vm/credentials.txt 2>/dev/null || true
set -a; . ~/apps/access-demo.env; set +a   # на ВМ
curl -s -x http://192.168.64.1:3128 \
  "https://api.telegram.org/bot$TG_BOT_TOKEN/getWebhookInfo" | python3 -m json.tool
```

## Если что-то не так

* **ВМ не отвечает по SSH.** Проверить статус: `"/Applications/UTM.app/Contents/MacOS/utmctl" status "Ubuntu 22.04"`.
  В окне UTM войти как `ubuntu` (пароль в файле доступов) и смотреть
  `docker ps -a`, `journalctl -u docker`, `journalctl -b -p err`.
* **Ничего не скачивается из ВМ.** Проверить, что прокси запущен: `pgrep -fl vm-proxy.py`.
  Если нет — `./start-vm.sh` или `nohup python3 vm/vm-proxy.py >> ~/Library/Logs/erp-vm-proxy.log 2>&1 &`.
* **Mac уснул.** ВМ в это время стоит на паузе, вебхуки и расписания не выполняются.
  Для долгих прогонов не давать Mac засыпать (например, `caffeinate -i`).
* **После перезагрузки Mac** прокси нужно запустить заново (см. выше).
