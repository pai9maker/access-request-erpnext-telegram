# Архитектура и потоки

## Компоненты

| Компонент | Версия | Роль |
| --- | --- | --- |
| Ubuntu 22.04 arm64 в UTM | 22.04.5 | хост стенда: 4 vCPU, 8 ГБ, 60 ГБ |
| ERPNext | 16.62 (Frappe 16) | система записи: заявки, права, workflow, отчёты |
| MariaDB / Redis | из `pwd.yml` | данные и очереди Frappe |
| Activepieces | 0.94.0 | диспетчер: Telegram, разбор callback, HTTP в ERPNext |
| Telegram Bot API | — | доставка карточки и приём нажатий |
| Cloudflare quick tunnel | cloudflared | публичный HTTPS для ревьюера и вебхука Telegram |
| `vm/vm-proxy.py` | — | HTTP/HTTPS-прокси на Mac для ВМ (VPN-маршруты, allowlist) |

## Данные

`Access Request` (владелец — заявитель):

| Поле | Смысл |
| --- | --- |
| `employee`, `employee_name`, `department` | на кого оформляется доступ |
| `requested_for` | учётная запись получателя доступа |
| `services[]` | дочерняя таблица: сервис + уровень (Чтение/Запись/Администратор) |
| `needed_from`, `needed_until` | период, в котором доступ имеет смысл |
| `reason` | причина (экранируется при выводе в Telegram) |
| `status` | `Pending` → `Approved` / `Rejected` / `Expired` / `Cancelled` |
| `approver`, `approver_name` | согласующий (по руководителю сотрудника, иначе первый активный Approver) |
| `decided_at`, `decided_by_source`, `decision_comment` | когда, откуда (Telegram/Web/API/System), комментарий |
| `telegram_chat_id`, `telegram_message_id`, `notified_at` | куда и когда ушло уведомление |
| `notification_attempts`, `notification_error` | сколько раз пытались и почему не вышло |

`Access Service` — справочник сервисов с флагом `is_active`. Отключённый сервис нельзя
указать в новой заявке.

## Поток 1: заявка → Telegram

1. Пользователь сохраняет `Access Request`. `validate` проверяет период, сервисы, запрет
   self-approval, назначает согласующего.
2. `after_insert` → `notifications.queue_notification` → `frappe.enqueue(..., enqueue_after_commit=True)`,
   очередь `short`. Пользователь не ждёт HTTP.
3. Воркер `send_notification`:
   * нет `access_request_webhook_url` → ошибка в заявку;
   * у согласующего нет `telegram_chat_id` → ошибка в заявку;
   * `POST <url>/sync` с телом заявки и заголовком `X-Webhook-Secret`;
   * не-2xx → ошибка в заявку, попытка +1;
   * 2xx, но тело не `{"ok": true}` → тоже ошибка: Activepieces мог ответить до падения flow.
4. Flow 1 «Заявка -> Telegram»: webhook trigger → `send_text_message` (HTML, две inline-кнопки
   `approve:<name>` / `reject:<name>`) → router по статусу 200 → `mark_notified` → `return_response`.
5. `mark_notified` сохраняет chat_id и message_id, ставит `notified_at`.
6. Раз в 5 минут `retry_pending_notifications` повторяет доставку для `Pending` без `notified_at`,
   пока попыток меньше 6. На форме есть ручная кнопка повторной отправки.

## Поток 2: кнопка → решение

1. Telegram присылает `callback_query` на вебхук flow 2 (адрес = `AP_FRONTEND_URL/api/v1/webhooks/<flow2>`).
2. Trigger проверяет секретный заголовок, который Activepieces сам передал в `setWebhook`.
3. Code-шаг разбирает `approve:AR-…`, достаёт chat_id, message_id, имя нажавшего.
4. `answer_callback_query` снимает «часики» (ошибка не останавливает flow: просроченный callback — норма).
5. `decide_access_request` (HTTP, токен сервисного пользователя):
   * блокировка строки `SELECT … FOR UPDATE`;
   * уже решена → `already_decided`;
   * чат не тот, что при отправке → `PermissionError`;
   * вызывающий не согласующий и не Approver/System Manager → `PermissionError`;
   * заявка на собственный доступ → `PermissionError`;
   * срок истёк → `Expired`;
   * иначе `apply_workflow` + `decided_at` + источник + комментарий в историю.
6. `edit_message_text`: успех — статус, сотрудник, время решения; ошибка — причина; кнопки убираются.

## Конфигурация

ERPNext `site_config.json`:

| Ключ | Значение |
| --- | --- |
| `access_request_webhook_url` | `http://192.168.64.5:8081/api/v1/webhooks/<flow1>` (код сам добавит `/sync`) |
| `access_request_webhook_secret` | общий секрет заголовка `X-Webhook-Secret` |
| `host_name` | текущий публичный адрес ERPNext |

Activepieces `.env`: `AP_FRONTEND_URL` (публичный адрес), `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`,
`NODE_USE_ENV_PROXY=1`, `AP_SANDBOX_PROPAGATED_ENV_VARS` — чтобы HTTP-вызовы piece'ов тоже шли
через прокси Mac.

## Отказы и деградация

| Отказ | Поведение |
| --- | --- |
| Activepieces недоступен | заявка `Pending`, `notification_error`, повтор через 5 минут |
| Telegram отверг чат | flow 1 отвечает 502, ERPNext пишет ошибку, повтор |
| Нет chat_id | заявка `Pending`, ошибка «не заполнен Telegram Chat ID» |
| Вебхук вызван без секрета | 500, flow не выполняется |
| Повторное нажатие | `already_decided`, сообщение «Решение уже принято» |
| Заявка просрочена | `Expired` (и по кнопке, и ночной задачей) |
| Cron/очередь остановлены | заявки остаются в БД, доставка догоняется после старта |
| Сменился публичный адрес | `vm/sync-integration.sh` перепривязывает вебхук Telegram |

## Права

| Роль | Видит | Может |
| --- | --- | --- |
| Access Requester | свои заявки и заявки на себя | создать, отменить свою |
| Access Approver | все | согласовать/отклонить, повторно отправить уведомление |
| Access Integrator | все (служебный доступ) | вызывать API решений от лица диспетчера |
| System Manager | все | всё, включая Expire |

Row-level фильтр — `permission_query_conditions` + `has_permission`; они же работают в списках,
отчётах и REST, а не только в форме.
