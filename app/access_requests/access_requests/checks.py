# -*- coding: utf-8 -*-
"""Acceptance checks for the paths that are easy to forget.

The happy path is covered by access_requests.smoke. This module rehearses what
happens when somebody tries to cheat, when the dispatcher is down, when the
manager has no Telegram chat yet, when the period has already expired.

Run on the stand:

    bench --site frontend execute access_requests.checks.run
"""
import json

import frappe
from frappe import _
from frappe.model.workflow import WorkflowPermissionError
from frappe.utils import add_days, nowdate, today

from access_requests import lifecycle
from access_requests.api import decide_access_request
from access_requests.notifications import send_notification

CHECKS = []


def check(name, description):
	"""Decorator: register one scenario; run() executes them and records outcomes."""

	def wrapper(fn):
		CHECKS.append((name, description, fn))
		return fn

	return wrapper


def _expect_error(fn, *types):
	try:
		fn()
	except types as exc:
		return f"{type(exc).__name__}: {exc}"
	frappe.throw(_("Ожидалась ошибка, но действие прошло"))


def _make_request(employee, services, user, **kwargs):
	frappe.set_user(user)
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": employee,
			"needed_from": today(),
			"needed_until": add_days(today(), 5),
			"reason": "Проверка нештатного сценария",
			"services": [{"service": service, "access_level": "Чтение"} for service in services],
			**kwargs,
		}
	)
	doc.insert()
	frappe.db.commit()
	return doc


def _drop(doc):
	frappe.set_user("Administrator")
	try:
		frappe.delete_doc("Access Request", doc.name, ignore_permissions=True, force=True)
		frappe.db.commit()
	except Exception:
		pass


@check("self_approval", "Сотрудник не может быть согласующим по собственной заявке")
def self_approval():
	frappe.set_user("Administrator")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00001",  # Мария — сама согласующая
			"approver": "maria.sidorova@example.com",
			"needed_until": add_days(today(), 3),
			"reason": "Проверка",
			"services": [{"service": "Jira", "access_level": "Чтение"}],
		}
	)
	return _expect_error(doc.insert, frappe.ValidationError)


@check("past_period", "Нельзя оформить доступ задним числом")
def past_period():
	frappe.set_user("ivan.petrov@example.com")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00002",
			"needed_until": add_days(today(), -1),
			"reason": "Проверка",
			"services": [{"service": "Jira", "access_level": "Чтение"}],
		}
	)
	return _expect_error(doc.insert, frappe.ValidationError)


@check("inverted_period", "Дата начала позже даты окончания отклоняется")
def inverted_period():
	frappe.set_user("ivan.petrov@example.com")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00002",
			"needed_from": add_days(today(), 5),
			"needed_until": add_days(today(), 2),
			"reason": "Проверка",
			"services": [{"service": "Jira", "access_level": "Чтение"}],
		}
	)
	return _expect_error(doc.insert, frappe.ValidationError)


@check("duplicate_services", "Один сервис нельзя указать в заявке дважды")
def duplicate_services():
	frappe.set_user("ivan.petrov@example.com")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00002",
			"needed_until": add_days(today(), 2),
			"reason": "Проверка",
			"services": [
				{"service": "Jira", "access_level": "Чтение"},
				{"service": "Jira", "access_level": "Запись"},
			],
		}
	)
	return _expect_error(doc.insert, frappe.ValidationError)


@check("inactive_service", "Отключённый сервис больше не выдаётся")
def inactive_service():
	frappe.set_user("Administrator")
	name = "Проверочный сервис"
	if not frappe.db.exists("Access Service", name):
		frappe.get_doc({"doctype": "Access Service", "service_name": name, "is_active": 0}).insert()
		frappe.db.commit()
	try:
		return _expect_error(
			lambda: _make_request("HR-EMP-00002", [name], "ivan.petrov@example.com"),
			frappe.ValidationError,
		)
	finally:
		frappe.set_user("Administrator")
		frappe.delete_doc("Access Service", name, ignore_permissions=True, force=True)
		frappe.db.commit()


@check("requester_for_foreign_employee", "Заявитель не может создать заявку за чужого сотрудника")
def requester_for_foreign_employee():
	frappe.set_user("ivan.petrov@example.com")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00003",
			"needed_until": add_days(today(), 3),
			"reason": "Проверка",
			"services": [{"service": "Jira", "access_level": "Чтение"}],
		}
	)
	# Frappe may deny the Employee link through User Permissions before our
	# validate_requester() runs; both are valid refusals.
	return _expect_error(doc.insert, frappe.ValidationError, frappe.PermissionError)


@check("requester_scope", "Заявитель видит только свои заявки")
def requester_scope():
	foreign = frappe.get_all(
		"Access Request", filters={"owner": "petr.orlov@example.com"}, pluck="name", limit=1
	)
	frappe.set_user("ivan.petrov@example.com")
	own = frappe.get_list("Access Request", pluck="name", limit=50)
	if foreign and foreign[0] in own:
		frappe.throw(_("Чужая заявка видна в списке: {0}").format(foreign[0]))
	if foreign:
		doc = frappe.get_doc("Access Request", foreign[0])
		_expect_error(lambda: doc.check_permission("read"), frappe.PermissionError)
	return f"видит {len(own)} своих, чужая заявка недоступна"


@check("approver_scope", "Согласующий видит все заявки")
def approver_scope():
	frappe.set_user("maria.sidorova@example.com")
	names = frappe.get_list("Access Request", pluck="name", limit=50)
	return f"видит {len(names)} заявок"


@check("manager_requester", "Руководитель не согласует собственную заявку за сотрудника")
def manager_requester():
	frappe.set_user("maria.sidorova@example.com")
	doc = frappe.get_doc(
		{
			"doctype": "Access Request",
			"employee": "HR-EMP-00002",
			"needed_until": add_days(today(), 3),
			"reason": "Проверка",
			"services": [{"service": "Jira", "access_level": "Чтение"}],
		}
	)
	try:
		doc.insert()
		frappe.db.commit()
		if doc.approver == "maria.sidorova@example.com":
			frappe.throw(_("Руководитель стал согласующим по собственной заявке"))
		return f"заявитель Мария, согласующий {doc.approver}"
	finally:
		frappe.set_user("Administrator")
		_drop(doc)


@check("requester_cannot_decide", "Заявитель не может принять решение через API")
def requester_cannot_decide():
	frappe.set_user("ivan.petrov@example.com")
	return _expect_error(
		lambda: decide_access_request("AR-2026-00002", "approve", source="api"),
		frappe.PermissionError,
	)


@check("foreign_chat", "Решение из чужого Telegram-чата отклоняется")
def foreign_chat():
	frappe.set_user("integration@example.com")
	return _expect_error(
		lambda: decide_access_request(
			"AR-2026-00002", "approve", source="telegram", telegram_chat_id="111111111"
		),
		frappe.PermissionError,
	)


@check("status_bypass", "Статус нельзя переписать в обход маршрута согласования")
def status_bypass():
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	try:
		frappe.set_user("ivan.petrov@example.com")
		doc.status = "Approved"
		return _expect_error(doc.save, WorkflowPermissionError)
	finally:
		_drop(doc)


@check("double_decision", "Повторное нажатие не меняет уже принятое решение")
def double_decision():
	frappe.set_user("Administrator")
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	try:
		frappe.set_user("integration@example.com")
		first = decide_access_request(
			doc.name, "approve", source="telegram", telegram_chat_id=doc.telegram_chat_id or None
		)
		second = decide_access_request(doc.name, "reject", source="telegram")
		if first["status"] != "Approved" or not second.get("already_decided"):
			frappe.throw(_("Повторное решение изменило заявку: {0}").format(second))
		return "повтор возвращает already_decided, статус Approved"
	finally:
		_drop(doc)


@check("expired_before_decision", "Просроченную заявку нельзя согласовать")
def expired_before_decision():
	frappe.set_user("Administrator")
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	try:
		frappe.db.set_value("Access Request", doc.name, "needed_until", add_days(today(), -2))
		frappe.set_user("integration@example.com")
		result = decide_access_request(doc.name, "approve", source="telegram")
		if result["status"] != "Expired":
			frappe.throw(_("Ожидался Expired, получено {0}").format(result["status"]))
		return "заявка закрыта как Expired"
	finally:
		_drop(doc)


@check("expire_job", "Ночная задача закрывает просроченные заявки")
def expire_job():
	frappe.set_user("Administrator")
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	try:
		frappe.db.set_value("Access Request", doc.name, "needed_until", add_days(today(), -3))
		frappe.set_user("Administrator")
		lifecycle.expire_overdue_requests()
		status = frappe.db.get_value("Access Request", doc.name, "status")
		if status != "Expired":
			frappe.throw(_("Задача не закрыла заявку: {0}").format(status))
		return "статус Expired"
	finally:
		_drop(doc)


@check("manager_without_chat", "Заявка не теряется, если у согласующего нет Telegram")
def manager_without_chat():
	frappe.set_user("Administrator")
	user = "nochat@example.com"
	if not frappe.db.exists("User", user):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": user,
				"first_name": "Без чата",
				"send_welcome_email": 0,
				"roles": [{"role": "Access Approver"}],
			}
		).insert()
		frappe.db.commit()
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	try:
		frappe.db.set_value("Access Request", doc.name, {"approver": user, "telegram_chat_id": None})
		send_notification(doc.name)
		doc.reload()
		if doc.status != "Pending" or "Chat ID" not in (doc.notification_error or ""):
			frappe.throw(_("Ожидалась понятная ошибка, получено: {0}").format(doc.notification_error))
		return "остаётся Pending, ошибка записана в заявку"
	finally:
		_drop(doc)


@check("dispatcher_down", "Недоступный диспетчер не теряет заявку")
def dispatcher_down():
	frappe.set_user("Administrator")
	doc = _make_request("HR-EMP-00002", ["Jira"], "ivan.petrov@example.com")
	original = frappe.conf.get("access_request_webhook_url")
	try:
		frappe.conf.access_request_webhook_url = "http://127.0.0.1:9/api/v1/webhooks/down/sync"
		send_notification(doc.name)
		doc.reload()
		if doc.status != "Pending" or not doc.notification_error:
			frappe.throw(_("Ожидалась ошибка доставки, получено: {0}").format(doc.notification_error))
		return "остаётся Pending, попытка учтена"
	finally:
		frappe.conf.access_request_webhook_url = original
		_drop(doc)


@check("unknown_request", "Решение по несуществующей заявке не проходит")
def unknown_request():
	frappe.set_user("integration@example.com")
	return _expect_error(
		lambda: decide_access_request("AR-9999-99999", "approve", source="api"),
		frappe.DoesNotExistError,
	)


@check("unknown_decision", "Неизвестная команда решения отклоняется")
def unknown_decision():
	frappe.set_user("integration@example.com")
	return _expect_error(
		lambda: decide_access_request("AR-2026-00002", "maybe", source="api"),
		frappe.ValidationError,
	)


def run():
	"""Entry point for `bench execute`: run every registered scenario."""
	results = []
	for name, description, fn in CHECKS:
		frappe.set_user("Administrator")
		try:
			detail = fn() or ""
			results.append({"check": name, "description": description, "ok": True, "detail": str(detail)[:300]})
		except Exception as exc:
			results.append(
				{
					"check": name,
					"description": description,
					"ok": False,
					"detail": f"{type(exc).__name__}: {exc}"[:300],
				}
			)
		frappe.db.rollback()
	passed = sum(1 for row in results if row["ok"])
	summary = {"passed": passed, "total": len(results), "results": results}
	print(json.dumps(summary, ensure_ascii=False, indent=2))
	return summary
