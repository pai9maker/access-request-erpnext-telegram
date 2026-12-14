# -*- coding: utf-8 -*-
"""Builds the two Activepieces flows of the access-request process.

    1. "Заявка -> Telegram": ERPNext calls the webhook, the flow sends the
       request to the approver with two buttons and confirms the delivery back
       to ERPNext. The call is synchronous, so ERPNext knows whether the
       message really went out.
    2. "Кнопка Telegram -> решение": a button press starts the flow, it calls
       the decision API in ERPNext and replaces the message with the result.

Run on the VM:

    set -a; . ~/apps/access-demo.env; set +a
    python3 build_flows.py
"""
import json
import os
import time

import ap_lib

WEBHOOK = "@activepieces/piece-webhook"
HTTP = "@activepieces/piece-http"
TELEGRAM = "@activepieces/piece-telegram-bot"
TELEGRAM_CONNECTION = "telegram-bot"
ERP_VARIABLE = "erp_token"
WEBHOOK_VARIABLE = "webhook_secret"

ERP = os.environ["ERP_URL"].rstrip("/")
AUTH = "{{connections['" + TELEGRAM_CONNECTION + "']}}"
ERP_AUTH = "{{variables['" + ERP_VARIABLE + "']}}"
WEBHOOK_AUTH = "{{variables['" + WEBHOOK_VARIABLE + "']}}"

# Only the Telegram piece declares connection auth, so its bot token is a
# Connection. `piece-http` and `piece-webhook` declare `auth: None` and the
# engine resolves `{{connections[...]}}` only in a step's `auth` field; a
# connection reference placed in a header or trigger authField is sent
# literally. Their secrets therefore live in project Variables, which
# Activepieces stores encrypted and returns with `value` hidden:
#     https://www.activepieces.com/docs/... variables are referenced with
#     {{variables['name']}}
# No literal secret is written into a flow.
CONNECTIONS = (
	(
		TELEGRAM_CONNECTION,
		TELEGRAM,
		"0.9.4",
		"Telegram: @em_erpbot",
		os.environ["TG_BOT_TOKEN"],
	),
)

VARIABLES = (
	(ERP_VARIABLE, "token " + os.environ["ERP_TOKEN"]),
	(WEBHOOK_VARIABLE, os.environ["WEBHOOK_SECRET"]),
)

REQUEST = "{{trigger['output'].body.request}}"
TG_STATUS = "{{send_telegram['output'].status}}"
TG_ERROR = "{{send_telegram['error'].message}}"
TG_CHAT = "{{send_telegram['output'].body.result.chat.id}}"
TG_MESSAGE = "{{send_telegram['output'].body.result.message_id}}"


def now():
	return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def piece(name, display, piece_name, version, action, fields, failure=False):
	return {
		"name": name,
		"valid": True,
		"displayName": display,
		"type": "PIECE",
		"settings": {
			"pieceName": piece_name,
			"pieceVersion": version,
			"actionName": action,
			"input": fields,
			"propertySettings": {},
			"errorHandlingOptions": {
				"continueOnFailure": {"value": failure},
				"retryOnFailure": {"value": False},
			},
		},
		"lastUpdatedDate": now(),
	}


def http(name, display, url, body, failure=False):
	return piece(
		name,
		display,
		HTTP,
		"0.13.5",
		"send_request",
		{
			"method": "POST",
			"url": url,
			"headers": {"Authorization": ERP_AUTH},
			"queryParams": {},
			"authType": "NONE",
			"body_type": "json",
			# The HTTP piece reads the JSON prop as {data: ...}; a bare object is sent as an empty body.
			"body": {"data": body},
			"response_is_binary": False,
			"timeout": 20,
			"followRedirects": False,
			"failureMode": "continue_all" if failure else "continue_none",
		},
		failure=failure,
	)


def telegram(name, display, action, fields, failure=False):
	return piece(name, display, TELEGRAM, "0.9.4", action, dict({"auth": AUTH}, **fields), failure=failure)


def respond(name, display, status, body):
	return piece(
		name,
		display,
		WEBHOOK,
		"0.2.1",
		"return_response",
		{"responseType": "json", "fields": {"status": status, "body": body}, "respond": "stop"},
	)


def router(name, display, branches):
	return {
		"name": name,
		"valid": True,
		"displayName": display,
		"type": "ROUTER",
		"settings": {
			"branches": branches,
			"executionType": "EXECUTE_FIRST_MATCH",
		},
		"lastUpdatedDate": now(),
	}


def code(name, display, source, inputs):
	return {
		"name": name,
		"valid": True,
		"displayName": display,
		"type": "CODE",
		"settings": {
			"sourceCode": {"packageJson": "{}", "code": source},
			"input": inputs,
			"errorHandlingOptions": {
				"continueOnFailure": {"value": False},
				"retryOnFailure": {"value": False},
			},
		},
		"lastUpdatedDate": now(),
	}


def webhook_trigger():
	return {
		"name": "trigger",
		"valid": True,
		"displayName": "Заявка из ERPNext",
		"type": "PIECE_TRIGGER",
		"settings": {
			"pieceName": WEBHOOK,
			"pieceVersion": "0.2.1",
			"triggerName": "catch_webhook",
			"input": {
				"authType": "header",
				"authFields": {
					"headerName": "X-Webhook-Secret",
					"headerValue": WEBHOOK_AUTH,
				},
			},
			"propertySettings": {},
			"sampleData": {},
		},
		"lastUpdatedDate": now(),
	}


def telegram_trigger():
	return {
		"name": "trigger",
		"valid": True,
		"displayName": "Нажата кнопка в Telegram",
		"type": "PIECE_TRIGGER",
		"settings": {
			"pieceName": TELEGRAM,
			"pieceVersion": "0.9.4",
			"triggerName": "new_telegram_message",
			"input": {"auth": AUTH, "update_types": ["callback_query"]},
			"propertySettings": {},
			"sampleData": {},
		},
		"lastUpdatedDate": now(),
	}


class Flow:
	def __init__(self, display_name):
		self.display_name = display_name
		self.id = None

	def _op(self, operation, request):
		# The first use of a piece makes Activepieces fetch its metadata, so a
		# request sent at that moment can be refused. One retry is enough.
		for attempt in range(3):
			status, out = ap_lib.call("POST", f"/flows/{self.id}", {"type": operation, "request": request})
			if status < 400:
				return out
			if attempt == 2:
				raise SystemExit(
					f"{self.display_name}: {operation} -> {status} {json.dumps(out)[:600]}"
				)
			time.sleep(5)

	def create(self, trigger):
		for flow in ap_lib.list_flows():
			if (flow.get("version") or {}).get("displayName") == self.display_name:
				ap_lib.delete_flow(flow["id"])
		status, flow = ap_lib.call(
			"POST",
			"/flows",
			{"displayName": self.display_name, "projectId": os.environ["AP_PROJECT"]},
		)
		if status >= 400:
			raise SystemExit(f"{self.display_name}: create -> {status} {json.dumps(flow)[:600]}")
		self.id = flow["id"]
		self._op(
			"IMPORT_FLOW",
			{"displayName": self.display_name, "trigger": trigger, "schemaVersion": None, "notes": []},
		)
		return self

	def after(self, parent, action, branch=None):
		request = {"parentStep": parent, "stepLocationRelativeToParent": "AFTER", "action": action}
		if branch is not None:
			request["stepLocationRelativeToParent"] = "INSIDE_BRANCH"
			request["branchIndex"] = branch
		self._op("ADD_ACTION", request)
		return action["name"]

	def publish(self):
		self._op("LOCK_AND_PUBLISH", {})
		return self


def _secret_fingerprint(value):
	import hashlib

	return hashlib.sha256(value.encode()).hexdigest()


def ensure_connection(external_id, piece_name, piece_version, display_name, value):
	"""Create or rotate a SECRET_TEXT connection.

	The value itself is stored by Activepieces; the flow only keeps
	`{{connections['<external_id>']}}`. A SHA-256 fingerprint in metadata lets
	the builder detect a rotated secret and replace the connection instead of
	silently keeping the old value.
	"""
	status, data = ap_lib.call("GET", f"/app-connections?projectId={os.environ['AP_PROJECT']}&limit=100")
	existing = (data or {}).get("data", data) if status == 200 else []
	fingerprint = _secret_fingerprint(value)
	for connection in existing or []:
		if connection.get("externalId") != external_id:
			continue
		metadata = connection.get("metadata") or {}
		if metadata.get("secret_sha256") == fingerprint:
			return connection["id"]
		status, out = ap_lib.call("DELETE", f"/app-connections/{connection['id']}")
		if status >= 400:
			raise SystemExit(
				f"connection {external_id}: delete old -> {status} {json.dumps(out)[:600]}"
			)
		break
	payload = {
		"externalId": external_id,
		"displayName": display_name,
		"pieceName": piece_name,
		"pieceVersion": piece_version,
		"projectId": os.environ["AP_PROJECT"],
		"type": "SECRET_TEXT",
		"value": {"type": "SECRET_TEXT", "secret_text": value},
		"metadata": {"secret_sha256": fingerprint},
	}
	status, out = ap_lib.call("POST", "/app-connections", payload)
	if status >= 400:
		raise SystemExit(f"connection {external_id}: create -> {status} {json.dumps(out)[:600]}")
	return out["id"]


def ensure_connections():
	ids = {}
	for external_id, piece_name, piece_version, display_name, value in CONNECTIONS:
		ids[external_id] = ensure_connection(
			external_id, piece_name, piece_version, display_name, value
		)
	return ids


def ensure_variable(name, value):
	"""Create or update an encrypted project variable.

	Activepieces hides variable values on read (`value: null`), so the same
	SHA-256 fingerprint approach as for connections detects rotation.
	"""
	status, data = ap_lib.call("GET", f"/variables?projectId={os.environ['AP_PROJECT']}")
	existing = (data.get("data") if isinstance(data, dict) else data) if status == 200 else []
	fingerprint = _secret_fingerprint(value)
	for variable in existing or []:
		if variable.get("name") != name:
			continue
		metadata = variable.get("metadata") or {}
		if metadata.get("secret_sha256") == fingerprint:
			return variable["id"]
		status, out = ap_lib.call(
			"POST",
			f"/variables/{variable['id']}",
			{"value": value, "metadata": {"secret_sha256": fingerprint}},
		)
		if status >= 400:
			raise SystemExit(f"variable {name}: update -> {status} {json.dumps(out)[:600]}")
		return variable["id"]
	status, out = ap_lib.call(
		"POST",
		"/variables",
		{
			"projectId": os.environ["AP_PROJECT"],
			"name": name,
			"value": value,
			"metadata": {"secret_sha256": fingerprint},
		},
	)
	if status >= 400:
		raise SystemExit(f"variable {name}: create -> {status} {json.dumps(out)[:600]}")
	return out["id"]


def ensure_variables():
	ids = {}
	for name, value in VARIABLES:
		ids[name] = ensure_variable(name, value)
	return ids


def build_notification_flow():
	flow = Flow("1. Заявка -> Telegram").create(webhook_trigger())

	keyboard = {
		"inline_keyboard": [
			[
				{"text": "✅ Согласовать", "callback_data": "approve:" + REQUEST},
				{"text": "❌ Отклонить", "callback_data": "reject:" + REQUEST},
			]
		]
	}
	flow.after(
		"trigger",
		telegram(
			"send_telegram",
			"Отправить заявку руководителю",
			"send_text_message",
			{
				"chat_id": "{{trigger['output'].body.approver_chat_id}}",
				"format": "HTML",
				"message": "{{trigger['output'].body.telegram_text}}",
				"reply_markup": keyboard,
				"web_page_preview": False,
			},
			failure=True,
		),
	)
	flow.after(
		"send_telegram",
		router(
			"delivered",
			"Сообщение доставлено?",
			[
				{
					"branchType": "CONDITION",
					"branchName": "Да",
					"conditions": [
						[{"firstValue": TG_STATUS, "secondValue": "200", "operator": "NUMBER_IS_EQUAL_TO"}]
					],
				},
				{"branchType": "FALLBACK", "branchName": "Нет"},
			],
		),
	)
	last = flow.after(
		"delivered",
		http(
			"confirm_delivery",
			"Сообщить ERPNext об отправке",
			ERP + "/api/method/access_requests.api.mark_notified",
			{"name": REQUEST, "telegram_chat_id": TG_CHAT, "telegram_message_id": TG_MESSAGE},
			failure=True,
		),
		branch=0,
	)
	flow.after(
		last,
		respond(
			"respond_ok",
			"Ответ ERPNext: доставлено",
			200,
			{"ok": True, "request": REQUEST, "chat_id": TG_CHAT, "message_id": TG_MESSAGE},
		),
		branch=0,
	)
	flow.after(
		"delivered",
		respond("respond_failed", "Ответ ERPNext: не доставлено", 502, {"ok": False, "error": TG_ERROR}),
		branch=1,
	)
	return flow.publish()


PARSE_CALLBACK = """
export const code = async (inputs) => {
  // The buttons carry "approve:AR-2026-00001" or "reject:AR-2026-00001".
  const parts = String(inputs.callback_data || '').split(':');
  const decision = parts[0];
  const name = parts.slice(1).join(':');
  return {
    valid: (decision === 'approve' || decision === 'reject') && name.length > 0,
    decision,
    name,
    chat_id: String(inputs.chat_id),
    message_id: Number(inputs.message_id),
    callback_id: inputs.callback_id,
    user: inputs.user,
  };
};
"""

RESULT_OK = """✅ Решение сохранено в ERPNext

Заявка {{parse_callback['output'].name}}: {{decide['output'].body.message.status}}

Сотрудник: {{decide['output'].body.message.employee_name}}
Время решения: {{decide['output'].body.message.decided_at}}"""

RESULT_ALREADY = "ℹ️ {{decide['output'].body.message.message}}"

RESULT_FAILED = """⚠️ Решение не принято

Заявка: {{parse_callback['output'].name}}
Причина: {{decide['output'].body.exception}}"""


def build_decision_flow():
	flow = Flow("2. Кнопка Telegram -> решение").create(telegram_trigger())

	callback = "{{trigger['output'].callback_query"
	flow.after(
		"trigger",
		code(
			"parse_callback",
			"Разобрать нажатую кнопку",
			PARSE_CALLBACK,
			{
				"callback_data": callback + ".data}}",
				"chat_id": callback + ".message.chat.id}}",
				"message_id": callback + ".message.message_id}}",
				"callback_id": callback + ".id}}",
				"user": callback + ".from.first_name}}",
			},
		),
	)
	flow.after(
		"parse_callback",
		telegram(
			"ack_button",
			"Снять индикатор с кнопки",
			"answer_callback_query",
			{"callback_query_id": "{{parse_callback['output'].callback_id}}", "cache_time": 5},
			failure=True,
		),
	)
	flow.after(
		"ack_button",
		http(
			"decide",
			"Записать решение в ERPNext",
			ERP + "/api/method/access_requests.api.decide_access_request",
			{
				"name": "{{parse_callback['output'].name}}",
				"decision": "{{parse_callback['output'].decision}}",
				"source": "telegram",
				"telegram_chat_id": "{{parse_callback['output'].chat_id}}",
				"comment": "Решено кнопкой в Telegram",
			},
			failure=True,
		),
	)
	flow.after(
		"decide",
		router(
			"result",
			"ERPNext принял решение?",
			[
				{
					"branchType": "CONDITION",
					"branchName": "Да",
					"conditions": [
						[{"firstValue": "{{decide['output'].status}}", "secondValue": "400", "operator": "NUMBER_IS_LESS_THAN"}]
					],
				},
				{"branchType": "FALLBACK", "branchName": "Нет"},
			],
		),
	)

	def edit(name, display, text):
		return telegram(
			name,
			display,
			"edit_message_text",
			{
				"chat_id": "{{parse_callback['output'].chat_id}}",
				"message_id": "{{parse_callback['output'].message_id}}",
				"format": "None",
				"text": text,
				# Once a decision is stored the buttons must not invite a second one.
				"reply_markup": {"inline_keyboard": []},
			},
			failure=True,
		)

	flow.after("result", edit("show_result", "Показать результат в чате", RESULT_OK), branch=0)
	flow.after("result", edit("show_error", "Показать причину отказа", RESULT_FAILED), branch=1)
	return flow.publish()


def main():
	ensure_connections()
	ensure_variables()
	first = build_notification_flow()
	second = build_decision_flow()

	# Remember the ids: the tunnels are refreshed by vm/start-tunnel.sh, which
	# asks vm/sync-integration.sh to point ERPNext and Telegram at these flows.
	flows_file = os.environ.get("AP_FLOWS_FILE", os.path.expanduser("~/apps/access-flows.env"))
	with open(flows_file, "w") as handle:
		handle.write(f"NOTIFICATION_FLOW={first.id}\nDECISION_FLOW={second.id}\n")
	os.chmod(flows_file, 0o600)

	print(json.dumps({"notification_flow": first.id, "decision_flow": second.id}, ensure_ascii=False))
	print("webhook:", ap_lib.webhook_url(first.id))


if __name__ == "__main__":
	main()
