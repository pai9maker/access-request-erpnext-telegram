#!/usr/bin/env python3
"""Seeds the GitHub Project and issues for the submission.

Run on the Mac after `gh auth login` and after pushing the repository:

    python3 tools/seed_tracker.py

The script is idempotent: existing labels and issues are reused, and every issue
is added to the project once.
"""
import json
import subprocess
import sys

OWNER = "pai9maker"
REPO = "access-request-erpnext-telegram"
PROJECT_TITLE = "Access Request: процесс, решения, нештатные случаи"

LABELS = {
	"deploy": ("5319e7", "Стенд, ВМ, Docker, туннели"),
	"erpnext": ("0e8a16", "Модель данных, права, отчёты"),
	"integration": ("1d76db", "Activepieces и Telegram"),
	"non-happy": ("d93f0b", "Найденный и закрытый нештатный сценарий"),
	"decision": ("fbca04", "Принятое решение и его цена"),
	"docs": ("c5def5", "Документация и трекер"),
}

# (title, labels, body)
ISSUES = [
	(
		"Стенд: Ubuntu 22.04 в UTM, Docker, статический адрес",
		["deploy"],
		"""## Контекст
Нужна локальная репетиция «с нуля»: 4 vCPU, 8 ГБ, 60 ГБ, без автозапуска.

## Сделано
- Ubuntu 22.04.5 arm64, Apple Virtualization, сеть `192.168.64.5`, SSH по ключу.
- Docker 29 + Compose, оба стека с `restart: unless-stopped` внутри ВМ.
- Последовательный порт UTM удалён: без читателя он блокировал загрузку гостя.
- `vm/start-vm.sh` / `vm/stop-vm.sh`: поднять/погасить вместе с прокси и туннелями.

## Проверка
`./vm/start-vm.sh` возвращает адреса, `./vm/stop-vm.sh` оставляет ВМ в `stopped`,
фоновых процессов не остаётся.""",
	),
	(
		"Стенд: ERPNext 16 и Activepieces 0.94 без готовых данных",
		["deploy"],
		"""## Контекст
Оба сервиса нужно развернуть самостоятельно, а не взять демо-образ с заявками.

## Сделано
- `frappe_docker` (`pwd.yml` + override), сайт `frontend`, порт 80.
- Компания «Effective Mobile», RUB, ru, план счетов, финансовый год — программно.
- Activepieces 0.94 с Postgres/Redis, проект и подключение Telegram-бота.
- Кастомное приложение `access_requests` bind-mount'ится в backend/воркеры/scheduler,
  поэтому пересоздание контейнеров не теряет код.

## Проверка
`/api/method/ping` → 200, вход в Activepieces, `bench --site frontend list-apps`
показывает `access_requests`.""",
	),
	(
		"Стенд: интернет для ВМ через прокси Mac",
		["deploy", "decision"],
		"""## Контекст
Mac выходит в интернет через VPN с раздельными маршрутами; гостевая ВМ их не получает.
Из ВМ не открывались Docker Hub, PyPI, реестр piece'ов и `api.telegram.org`.

## Решение
`vm/vm-proxy.py` слушает `192.168.64.1:3128`, принимает только сеть ВМ и ходит в интернет
со стороны Mac. Прокси прописан для apt, docker daemon и контейнера Activepieces; в песочницу
piece'ов переменные пробрасываются через `AP_SANDBOX_PROPAGATED_ENV_VARS`.

## Следствие
ВМ не имеет прямого выхода, кроме разрешённых хостов; прокси поднимается вместе с ВМ.""",
	),
	(
		"Стенд: публичные HTTPS-ссылки для ревьюера и Telegram",
		["deploy", "decision"],
		"""## Контекст
Telegram принимает вебхук только по публичному HTTPS; у бота может быть один вебхук.

## Сделано
- Два Cloudflare quick tunnel: ERPNext и Activepieces.
- `vm/start-tunnel.sh` пишет адреса в `~/.config/erp-vm/tunnel.env`, обновляет
  `AP_FRONTEND_URL`, `host_name` ERPNext.
- `vm/sync-integration.sh` заново включает flow 2, чтобы Activepieces сам вызвал
  `setWebhook` с новым адресом и своим секретом.

## Следствие
Бесплатно и без аккаунта, но адрес меняется при каждом старте. Ссылки для ревью
фиксируются в момент сдачи; в репозитории их нет.""",
	),
	(
		"Заявка как объект учёта: DocType, владелец, история",
		["erpnext"],
		"""## Контекст
Заявка должна быть объектом, а не сообщением в чате: владелец, период, состав доступа,
история, след решения.

## Сделано
- `Access Request`: сотрудник, получатель, период, причина, статус, согласующий,
  решение, отметки доставки, ошибка и число попыток.
- `Access Request Service`: сервис + уровень доступа + комментарий.
- `Access Service`: справочник с `is_active`.
- История: workflow-переходы, комментарии, версии документа.

## Проверка
`access_requests.smoke`: «история сохранена» — 2 комментария и 1 версия.""",
	),
	(
		"Роли и видимость: свои заявки против всех",
		["erpnext", "non-happy"],
		"""## Контекст
Заявитель не должен видеть чужие заявки, согласующий — должен видеть все.

## Сделано
- Роли `Access Requester`, `Access Approver`, `Access Integrator`.
- `permission_query_conditions` + `has_permission`: владелец или сотрудник, на кого оформлен
  доступ; Approver и System Manager видят всё.
- Фильтры работают и в списке, и в отчётах, и в REST.

## Проверка
`requester_scope` (3 своих, чужая → PermissionError), `approver_scope` (все),
`requester_cannot_decide` (API решения недоступен заявителю).""",
	),
	(
		"Маршрут согласования и запрет обхода",
		["erpnext", "non-happy"],
		"""## Контекст
Статус нельзя «просто переписать»: решение должно проходить через маршрут.

## Сделано
Workflow «Access Request Approval» на `status`: `Pending` → `Approved`/`Rejected`/`Expired`/
`Cancelled`, роли на переходах, `allow_self_approval=1` (запрет реализован в коде отдельно).

## Проверка
Прямой `PUT /api/resource/Access Request/<name>` со статусом `Approved` от заявителя →
`WorkflowPermissionError`; `status_bypass` и smoke-проверка обхода.""",
	),
	(
		"Отчёты: сколько заявок, решения, время до решения",
		["erpnext"],
		"""## Контекст
Руководителю нужны не только заявки, но и картина: объём, исходы, скорость.

## Сделано
- «Access Request Summary»: количество по статусам, доля согласований, среднее и медианное
  время до решения.
- «Access Requests in Work»: `Pending` с возрастом и приближением срока.

## Проверка
Отчёты открываются под Approver, отражают демо-заявки; SQL лежит в `setup.py`.""",
	),
	(
		"Уведомление не блокирует сохранение и не теряет заявку",
		["erpnext", "non-happy"],
		"""## Контекст
Диспетчер может быть недоступен, у согласующего может не быть Telegram.

## Сделано
- `after_insert` → очередь `short` (`enqueue_after_commit`).
- Синхронный `/sync`, проверка тела `ok: true`, ошибка и номер попытки в документе.
- Повтор каждые 5 минут до 6 попыток, ручная кнопка «Отправить ещё раз».

## Проверка
`manager_without_chat` и `dispatcher_down`: заявка остаётся `Pending`, причина записана.""",
	),
	(
		"Мост ERPNext → Activepieces с секретом",
		["integration", "decision"],
		"""## Контекст
Асинхронный вебхук отвечает `200 {}` даже при падении flow — такую доставку нельзя считать
успешной.

## Решение
`POST <url>/sync` + заголовок `X-Webhook-Secret`; успех только при 2xx и `{"ok": true}`.
Секрет и URL — в `site_config.json`, не в коде.

## Проверка
Неверный секрет → 500; недоступный диспетчер → ошибка в заявке; успешная доставка →
`notification_attempts` и `telegram_message_id`.""",
	),
	(
		"Flow 1: карточка заявки в Telegram с двумя кнопками",
		["integration"],
		"""## Контекст
Руководитель должен понять заявку и решить её из чата.

## Сделано
Webhook → `send_text_message` (HTML, экранирование пользовательских значений) → router по
статусу → `mark_notified` → return response. Inline-кнопки `approve:<name>` и `reject:<name>`,
номер сообщения сохраняется в заявке.

## Проверка
`AR-2026-00002`, `AR-2026-00004`: сообщение доставлено, `telegram_chat_id` и
`telegram_message_id` заполнены, повторная отправка не дублируется.""",
	),
	(
		"Flow 2: кнопка → решение → редактирование сообщения",
		["integration"],
		"""## Контекст
Одно нажатие: снять индикатор, записать решение, показать результат.

## Сделано
Trigger `callback_query` → Code-шаг разбирает данные → `answer_callback_query` →
`decide_access_request` → router → `edit_message_text` с результатом или причиной,
кнопки убираются.

## Проверка
Реальное нажатие «Согласовать» по `AR-2026-00004`: `Approved`, источник `Telegram`,
сообщение заменено, кнопок нет. Журнал: `parse_callback`, `decide`, `show_result` — успех.""",
	),
	(
		"Решение привязано к чату, в который ушло уведомление",
		["non-happy", "integration"],
		"""## Контекст
Один сервисный токен вызывает API за всех: роли недостаточно.

## Сделано
Заявка хранит `telegram_chat_id`; `decide_access_request` сверяет его с переданным.
Дополнительно: назначенный согласующий, роль, запрет решать заявку на себя.

## Проверка
`foreign_chat` → `PermissionError: Эта заявка отправлялась другому руководителю`.""",
	),
	(
		"Найдено: просроченную заявку нельзя было закрыть",
		["non-happy", "erpnext"],
		"""## Симптом
`expire_overdue_requests` находил заявку, но переход `Expire` падал: валидация периода
запрещала сохранять документ с `needed_until` в прошлом — ровно то, из-за чего его и закрывают.

## Исправление
`doc.flags.ignore_period_validation` для системных переходов. Обычное создание и правка
по-прежнему запрещают прошлый период.

## Проверка
`expire_job` → статус `Expired`; `expired_before_decision` → `Expired` вместо `Approved`.""",
	),
	(
		"Найдено: диспетчер не мог перевести заявку в Expired",
		["non-happy", "erpnext"],
		"""## Симптом
После исправления валидации API под `integration@example.com` получал
`WorkflowTransitionError: Not a valid Workflow Action`.

## Причина
Переход `Expire` разрешён System Manager: человек не решает по просроченной заявке.
Диспетчер — Access Integrator.

## Исправление
`lifecycle.expire_request`: применяет переход, а при отсутствии роли пишет состояние напрямую,
проставляет `decided_at`/`decided_by_source` и комментарий. Права человека не расширены.

## Проверка
`expired_before_decision`, `expire_job` — оба зелёные.""",
	),
	(
		"Найдено: вебхук Telegram терял секрет при ручной перерегистрации",
		["non-happy", "integration"],
		"""## Симптом
Кнопка нажимается, Telegram отвечает 200, Activepieces пишет
`Webhook trigger returned no payloads, skipping run creation`.

## Причина
Trigger генерирует секрет и передаёт его в `setWebhook`. Ручной `deleteWebhook` (чтобы прочитать
`chat_id`) секрет уничтожил, и trigger отбрасывал обновления.

## Исправление
Вебхук больше не регистрируется руками: `vm/sync-integration.sh` переключает flow
`DISABLED → ENABLED`, срабатывает `onEnable`, Activepieces сам вызывает `setWebhook`.

## Проверка
Полный перезапуск туннелей и реальное нажатие: `AR-2026-00004` → `Approved`.""",
	),
	(
		"Найдено: дублированный Content-Type ломал тело запроса",
		["non-happy", "integration"],
		"""## Симптом
`decide_access_request` и `mark_notified` отвечали 500 «missing required positional argument»,
хотя тело отправлялось.

## Причина
`Content-Type: application/json` ставили и flow, и HTTP-piece; Werkzeug видел
`application/json, application/json` и отдавал пустой `form_dict`.

## Исправление
Заголовок убран из шага, HTTP-piece ставит его сам.

## Проверка
`confirm_delivery` и `decide` в журнале выполнений, затем 19/19 и 8/8.""",
	),
	(
		"Найдено: HTTP-piece ждёт JSON-тело в обёртке {data: …}",
		["non-happy", "integration"],
		"""## Симптом
После исправления заголовка тело всё равно приходило пустым.

## Причина
HTTP-piece Activepieces читает JSON-property как `input.body.data`; «голый» объект
превращался в пустое тело.

## Исправление
`build_flows.py`: `"body": {"data": {...}}`.

## Проверка
Сквозной прогон заявки и решения, 19/19.""",
	),
	(
		"Найдено: склейка шаблонов превращала callback в строку",
		["non-happy", "integration"],
		"""## Симптом
Code-шаг получал весь объект `callback_query` вместо `callback_data`; решение разбиралось
как `{"id"`.

## Причина
Шаблон `{{trigger['output'].callback_query}}.data}}` подставлял объект целиком и дописывал суффикс.

## Исправление
Только полные пути: `{{trigger['output'].callback_query.data}}`, `…message.chat.id`, `…id`,
`…message.message_id`.

## Проверка
`parse_callback`: `name=AR-2026-00004`, `decision=approve`.""",
	),
	(
		"Найдено: после смены туннеля кнопки переставали работать",
		["non-happy", "deploy"],
		"""## Симптом
После перезапуска публичных адресов Telegram продолжал слать обновления на старый домен.

## Исправление
Цепочка `start-vm.sh → start-tunnel.sh → sync-integration.sh`: обновляет `AP_FRONTEND_URL`,
`host_name`, URL вебхука ERPNext, переключает flow 2 и печатает фактический `getWebhookInfo`.

## Проверка
Полный цикл запуска туннелей и нажатие кнопки на новом адресе.""",
	),
	(
		"Проверки: счастливый путь и 19 нештатных сценариев",
		["docs", "non-happy"],
		"""## Сделано
- `access_requests.smoke`: 8 проверок счастливого пути.
- `access_requests.checks`: 19 проверок нештатных путей — от self-approval до недоступного
  диспетчера.
- Оба печатают JSON, запускаются одной командой `bench execute`.

## Результат
8/8 и 19/19 на стенде; разбор дефектов — в `docs/non-happy-cases.md`.""",
	),
	(
		"Найдено: повреждение диска ВМ после аварийной остановки",
		["non-happy", "deploy"],
		"""## Симптом
После принудительной остановки ВМ Ext4 отдавал ошибки `Directory block failed checksum`,
Docker не мог прочитать контейнеры, MariaDB — `undo001 is corrupted`, а metadata-база
containerd падала с `freepages`.

## Причина
Некорректное завершение работы гостя при незавершённой записи; проверка корневой
файловой системы не была регулярной.

## Исправление
- Корневой раздел проверен и починен `e2fsck -fy` на стороне Mac: образ раздела скопирован,
  проверен и записан обратно.
- Docker/containerd пересозданы с сохранением именованных томов; MariaDB поднята с
  `innodb_force_recovery=4`, данные выгружены и залиты в чистый том.
- Activepieces пересобран скриптами: аккаунт, проект, подключение Telegram и оба flow
  создаются заново, поэтому потеря metadata containerd не означает потери процесса.
- `stop-vm.sh` выключает гостя через `shutdown`; включена периодическая проверка Ext4.

## Проверка
`checks` 19/19, `smoke` 8/8; на новом flow повторены согласование (`AR-2026-00003`)
и отказ (`AR-2026-00005`).""",
	),
	(
		"Документация и трекер рассказавают историю без пояснений",
		["docs"],
		"""## Сделано
- `README.md`: что просили, архитектура, гарантии, проверки, структура, запуск, ограничения.
- `docs/architecture.md`: потоки, данные, конфигурация, отказы, права.
- `docs/decisions.md`: 10 решений с ценой каждого.
- `docs/non-happy-cases.md`: матрица и 9 найденных дефектов с исправлениями.
- Эта доска: задачи по этапам, решениям и нештатным случаям.

## Проверка
Ревьюеру не нужен устный рассказ: ссылки и статусы на доске, история — в issues.""",
	),
]


def run(*args, **kwargs):
	result = subprocess.run(args, capture_output=True, text=True, **kwargs)
	if result.returncode != 0:
		sys.stderr.write(result.stderr)
		raise SystemExit(f"command failed: {' '.join(args)}")
	return result.stdout.strip()


def ensure_labels():
	existing = json.loads(run("gh", "label", "list", "--repo", f"{OWNER}/{REPO}", "--json", "name"))
	names = {row["name"] for row in existing}
	for name, (color, description) in LABELS.items():
		if name in names:
			continue
		run(
			"gh", "label", "create", name,
			"--repo", f"{OWNER}/{REPO}",
			"--color", color, "--description", description,
		)


def ensure_issues():
	existing = json.loads(
		run(
			"gh", "issue", "list", "--repo", f"{OWNER}/{REPO}",
			"--state", "all", "--limit", "200", "--json", "number,title,url",
		)
	)
	by_title = {row["title"]: row for row in existing}
	items = []
	for title, labels, body in ISSUES:
		if title in by_title:
			items.append(by_title[title])
			continue
		args = [
			"gh", "issue", "create",
			"--repo", f"{OWNER}/{REPO}",
			"--title", title,
			"--body", body,
		]
		for label in labels:
			args += ["--label", label]
		url = run(*args)
		number = int(url.rstrip("/").split("/")[-1])
		items.append({"number": number, "title": title, "url": url})
		run("gh", "issue", "close", str(number), "--repo", f"{OWNER}/{REPO}", "--reason", "completed")
	return items


def ensure_project():
	projects = json.loads(
		run("gh", "project", "list", "--owner", OWNER, "--limit", "50", "--format", "json")
	)
	number = None
	for project in projects.get("projects", []):
		if project["title"] == PROJECT_TITLE:
			number = project["number"]
			break
	if number is None:
		# `gh project create` prints nothing on some versions; list again instead
		# of trusting its output.
		run("gh", "project", "create", "--owner", OWNER, "--title", PROJECT_TITLE)
		projects = json.loads(
			run("gh", "project", "list", "--owner", OWNER, "--limit", "50", "--format", "json")
		)
		number = next(
			project["number"]
			for project in projects["projects"]
			if project["title"] == PROJECT_TITLE
		)
	run("gh", "project", "edit", str(number), "--owner", OWNER, "--visibility", "PUBLIC")
	try:
		run("gh", "project", "link", str(number), "--owner", OWNER, "--repo", f"{OWNER}/{REPO}")
	except SystemExit:
		pass
	run(
		"gh", "project", "edit", str(number), "--owner", OWNER,
		"--readme",
		"Процесс «заявка на доступ» на ERPNext 16 + Activepieces + Telegram. "
		"Каждая задача описывает контекст, что сделано и как проверено; "
		"задачи с меткой `non-happy` — найденные и закрытые нештатные сценарии. "
		"Актуальные ссылки стенда — в сообщении к сдаче.",
	)
	return number


def add_to_project(number, items):
	fields = json.loads(
		run("gh", "project", "field-list", str(number), "--owner", OWNER, "--format", "json")
	)["fields"]
	status = next(field for field in fields if field["name"] == "Status")
	done = next(option for option in status["options"] if option["name"] == "Done")

	current = json.loads(
		run(
			"gh", "project", "item-list", str(number), "--owner", OWNER,
			"--limit", "100", "--format", "json",
		)
	)["items"]
	known = {item.get("content", {}).get("url") for item in current}
	for item in items:
		if item["url"] not in known:
			run(
				"gh", "project", "item-add", str(number),
				"--owner", OWNER, "--url", item["url"],
			)
	project_id = json.loads(
		run("gh", "project", "view", str(number), "--owner", OWNER, "--format", "json")
	)["id"]
	# Set Status=Done for every project item created from this repository.
	current = json.loads(
		run(
			"gh", "project", "item-list", str(number), "--owner", OWNER,
			"--limit", "100", "--format", "json",
		)
	)["items"]
	for entry in current:
		url = (entry.get("content") or {}).get("url")
		if url not in {item["url"] for item in items}:
			continue
		run(
			"gh", "project", "item-edit",
			"--project-id", project_id,
			"--id", entry["id"],
			"--field-id", status["id"],
			"--single-select-option-id", done["id"],
		)


def main():
	ensure_labels()
	items = ensure_issues()
	number = ensure_project()
	add_to_project(number, items)
	print(f"project: https://github.com/users/{OWNER}/projects/{number}")
	print(f"issues:  {len(items)}")


if __name__ == "__main__":
	main()
