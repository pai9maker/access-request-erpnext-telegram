# -*- coding: utf-8 -*-
"""API endpoints used by the dispatcher (Activepieces) and by the desk UI.

The dispatcher authenticates as a service user with the "Access Integrator"
role. Which manager may decide a given request is enforced additionally by the
Telegram chat the notification was sent to: a decision from another chat is
refused even if the service token is valid.
"""
import frappe
from frappe import _
from frappe.model.workflow import apply_workflow
from frappe.utils import getdate, now_datetime, today

from access_requests import lifecycle

DECISIONS = {
	"approve": "Approve",
	"approved": "Approve",
	"accept": "Approve",
	"reject": "Reject",
	"rejected": "Reject",
	"decline": "Reject",
}

SOURCES = {"telegram": "Telegram", "web": "Web", "api": "API"}


def _require_login():
	if frappe.session.user == "Guest":
		frappe.throw(_("Требуется авторизация"), frappe.PermissionError)


def _require_integrator():
	_require_login()
	roles = set(frappe.get_roles(frappe.session.user))
	if not roles & {"Access Integrator", "System Manager", "Access Approver"}:
		frappe.throw(_("Недостаточно прав для этого действия"), frappe.PermissionError)


def _lock_request(name):
	rows = frappe.db.sql(
		"""select name, status, employee, approver, telegram_chat_id,
		          telegram_message_id, needed_until
		   from `tabAccess Request` where name = %s for update""",
		name,
		as_dict=True,
	)
	return rows[0] if rows else None


def _is_same_chat(expected, actual):
	if expected is None or actual is None:
		return True  # old records and manual API calls carry no chat
	return str(expected).strip() == str(actual).strip()


@frappe.whitelist(methods=["POST"])
def decide_access_request(name, decision, comment=None, source="api", telegram_chat_id=None):
	"""Approve or reject a pending request. Safe to call twice: the second call
	returns the stored decision instead of applying the workflow again."""
	_require_login()

	action = DECISIONS.get((decision or "").strip().lower())
	if not action:
		frappe.throw(_("Неизвестное решение: {0}").format(decision), frappe.ValidationError)

	request = _lock_request(name)
	if not request:
		frappe.throw(_("Заявка {0} не найдена").format(name), frappe.DoesNotExistError)

	if request.status != "Pending":
		return {
			"ok": True,
			"name": request.name,
			"status": request.status,
			"already_decided": True,
			"message": _("Решение уже принято: {0}").format(request.status),
		}

	if not _is_same_chat(request.telegram_chat_id, telegram_chat_id):
		frappe.throw(
			_("Эта заявка отправлялась другому руководителю — решение отклонено"),
			frappe.PermissionError,
		)

	user = frappe.session.user
	roles = set(frappe.get_roles(user))
	if request.approver and request.approver != user and not roles & {"Access Approver", "System Manager"}:
		frappe.throw(_("Вы не являетесь согласующим по этой заявке"), frappe.PermissionError)

	employee_user = frappe.db.get_value("Employee", request.employee, "user_id")
	if employee_user and employee_user == user:
		frappe.throw(_("Нельзя согласовать или отклонить заявку на собственный доступ"), frappe.PermissionError)

	doc = frappe.get_doc("Access Request", name)
	doc.flags.ignore_permissions = True
	source_label = SOURCES.get((source or "api").strip().lower(), "API")
	comment = (comment or "").strip() or None

	if getdate(request.needed_until) < getdate(today()):
		doc = lifecycle.expire_request(doc, source="System")
		doc.add_comment(
			"Comment",
			text=_("Срок доступа истёк до принятия решения — заявка переведена в Expired."),
		)
		return {
			"ok": True,
			"name": name,
			"status": "Expired",
			"expired": True,
			"message": _("Срок доступа уже истёк, заявка закрыта"),
		}

	apply_workflow(doc, action)
	doc.reload()
	# apply_workflow reloads the document, so the decision metadata is written
	# after the transition instead of being passed through it.
	frappe.db.set_value(
		"Access Request",
		name,
		{"decided_by_source": source_label, "decision_comment": comment},
		update_modified=False,
	)
	doc.reload()

	doc.add_comment(
		"Comment",
		text=_("Решение «{0}» принято ({1}). Источник: {2}.").format(
			_("Согласовано") if action == "Approve" else _("Отклонено"),
			doc.approver_name or doc.approver or user,
			doc.decided_by_source,
		),
	)

	return {
		"ok": True,
		"name": doc.name,
		"status": doc.status,
		"decided_at": str(doc.decided_at or ""),
		"approver": doc.approver,
		"employee_name": doc.employee_name,
	}


@frappe.whitelist(methods=["POST"])
def mark_notified(name, telegram_chat_id=None, telegram_message_id=None):
	"""Called by the dispatcher once Telegram accepted the message."""
	_require_integrator()
	if not frappe.db.exists("Access Request", name):
		frappe.throw(_("Заявка {0} не найдена").format(name), frappe.DoesNotExistError)

	values = {"notified_at": now_datetime(), "notification_error": None}
	if telegram_chat_id:
		values["telegram_chat_id"] = str(telegram_chat_id)
	if telegram_message_id:
		values["telegram_message_id"] = str(telegram_message_id)
	frappe.db.set_value("Access Request", name, values, update_modified=False)
	return {"ok": True, "name": name}


@frappe.whitelist(methods=["POST"])
def record_notification_failure(name, error):
	"""Called by the dispatcher when Telegram refused the message."""
	_require_integrator()
	if not frappe.db.exists("Access Request", name):
		frappe.throw(_("Заявка {0} не найдена").format(name), frappe.DoesNotExistError)

	attempts = frappe.db.get_value("Access Request", name, "notification_attempts") or 0
	frappe.db.set_value(
		"Access Request",
		name,
		{
			"notification_attempts": attempts + 1,
			"notification_error": (error or "")[:1000],
			"notified_at": None,
		},
		update_modified=False,
	)
	return {"ok": True, "name": name}


@frappe.whitelist(allow_guest=False)
def health():
	"""Cheap endpoint for the dispatcher to verify the connection."""
	return {
		"ok": True,
		"app": "access_requests",
		"user": frappe.session.user,
		"time": str(now_datetime()),
	}
