# -*- coding: utf-8 -*-
"""Handing a request over to the dispatcher (Activepieces).

The dispatcher may be down, the webhook may be misconfigured, the manager may
have no Telegram chat yet. None of that may lose the request: it stays
Pending, the failure is stored on the document, and a scheduled job retries.
"""
import frappe
from frappe import _
from frappe.utils import now_datetime

MAX_ATTEMPTS = 6
REQUEST_TIMEOUT = 60


def _webhook_secret():
	return (frappe.conf.get("access_request_webhook_secret") or "").strip()


def _webhook_url():
	url = (frappe.conf.get("access_request_webhook_url") or "").strip()
	if url and not url.rstrip("/").endswith("/sync"):
		# The dispatcher answers the creation call synchronously: only the
		# /sync URL returns what happened to the Telegram message.
		url = url.rstrip("/") + "/sync"
	return url


def _russian_date(value):
	return frappe.utils.formatdate(value, "dd.mm.yyyy") if value else "—"


def _telegram_text(doc):
	"""HTML for Telegram: every value typed by a person is escaped."""
	escape = frappe.utils.escape_html
	services = "\n".join(
		f"  • {escape(row.service)} — {escape(row.access_level or '')}" for row in doc.services
	)
	period = _russian_date(doc.needed_from)
	if doc.needed_until:
		period += f" – {_russian_date(doc.needed_until)}"
	return "\n".join(
		part
		for part in (
			f"📋 Новая заявка на доступ <b>{doc.name}</b>",
			"",
			f"Сотрудник: {escape(doc.employee_name)}",
			f"Сервисы:\n{services}" if services else None,
			f"Срок доступа: {period}",
			f"Причина: {escape(doc.reason)}" if doc.reason else None,
			"",
			"Нажмите одну кнопку, чтобы принять решение.",
		)
		if part
	)


def _payload(doc):
	approver_chat_id = frappe.db.get_value("User", doc.approver, "telegram_chat_id")
	approver_name = doc.approver_name or frappe.db.get_value("User", doc.approver, "full_name")
	return {
		"event": "access_request.created",
		"request": doc.name,
		"employee": doc.employee,
		"employee_name": doc.employee_name,
		"requested_for": doc.requested_for,
		"services": [
			{
				"service": row.service,
				"access_level": row.access_level,
				"note": row.note,
			}
			for row in doc.services
		],
		"needed_from": str(doc.needed_from or ""),
		"needed_until": str(doc.needed_until),
		"reason": doc.reason or "",
		"approver": doc.approver,
		"approver_name": approver_name,
		"approver_chat_id": approver_chat_id,
		"telegram_text": _telegram_text(doc),
		"site_url": frappe.utils.get_url(),
		"created_at": str(doc.creation),
	}


def queue_notification(doc, method=None):
	"""after_insert hook: do not block the user's save on an HTTP call."""
	if doc.status != "Pending":
		return
	frappe.enqueue(
		"access_requests.notifications.send_notification",
		queue="short",
		docname=doc.name,
		enqueue_after_commit=True,
	)


def send_notification(docname):
	doc = frappe.get_doc("Access Request", docname)
	if doc.status != "Pending" or doc.notified_at:
		return

	url = _webhook_url()
	if not url:
		_set_error(docname, _("Не настроен адрес диспетчера (access_request_webhook_url)"))
		return

	payload = _payload(doc)
	if not payload["approver_chat_id"]:
		_set_error(
			docname,
			_("У согласующего {0} не заполнен Telegram Chat ID").format(doc.approver),
		)
		return

	attempts = (doc.notification_attempts or 0) + 1
	frappe.db.set_value("Access Request", docname, "notification_attempts", attempts, update_modified=False)
	# The dispatcher calls mark_notified on the same row while this job is still
	# waiting for the HTTP response. Without a commit here the attempt counter
	# keeps a row lock and the callback waits until the flow times out.
	frappe.db.commit()

	try:
		import requests

		headers = {"X-Webhook-Secret": _webhook_secret()} if _webhook_secret() else {}
		response = requests.post(url, json=payload, headers=headers, timeout=REQUEST_TIMEOUT)
	except Exception as exc:  # network, DNS, TLS
		_set_error(docname, _("Диспетчер недоступен: {0}").format(exc))
		return

	if not response.ok:
		_set_error(
			docname,
			_("Диспетчер ответил {0}: {1}").format(response.status_code, (response.text or "")[:500]),
		)
		return

	# A 200 without the dispatcher's own confirmation is not a delivery: the
	# flow may have failed after Activepieces already answered the caller.
	try:
		data = response.json()
	except ValueError:
		data = None
	if not isinstance(data, dict) or not data.get("ok"):
		_set_error(
			docname,
			_("Диспетчер не подтвердил отправку: {0}").format((response.text or "")[:300]),
		)
		return

	values = {"notified_at": now_datetime(), "notification_error": None}
	if data.get("message_id"):
		values["telegram_message_id"] = str(data["message_id"])
	if data.get("chat_id"):
		values["telegram_chat_id"] = str(data["chat_id"])
	frappe.db.set_value("Access Request", docname, values, update_modified=False)


def _set_error(docname, message):
	frappe.db.set_value(
		"Access Request",
		docname,
		{"notification_error": str(message)[:1000]},
		update_modified=False,
	)
	frappe.log_error(title="Access Request notification", message=str(message)[:4000])


def retry_pending_notifications():
	"""Scheduled: pick up requests whose notification never went out."""
	rows = frappe.get_all(
		"Access Request",
		filters={
			"status": "Pending",
			"notified_at": ("is", "not set"),
			"notification_attempts": ("<", MAX_ATTEMPTS),
		},
		pluck="name",
		limit=50,
	)
	for name in rows:
		frappe.enqueue(
			"access_requests.notifications.send_notification",
			queue="short",
			docname=name,
		)


@frappe.whitelist(methods=["POST"])
def resend_notification(name):
	"""Manual retry from the form (approvers only)."""
	doc = frappe.get_doc("Access Request", name)
	if not doc.has_permission("write"):
		frappe.throw(_("Недостаточно прав"), frappe.PermissionError)
	if doc.status != "Pending":
		frappe.throw(_("Заявка уже закрыта"))
	frappe.db.set_value("Access Request", name, {"notification_attempts": 0}, update_modified=False)
	send_notification(name)
	doc.reload()
	if doc.notified_at:
		return {"ok": True, "notified_at": str(doc.notified_at)}
	return {"ok": False, "error": doc.notification_error}
