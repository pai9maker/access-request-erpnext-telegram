# -*- coding: utf-8 -*-
"""End-to-end smoke test of the Access Request rules.

Runs inside the bench:  bench --site frontend execute access_requests.smoke.run
Creates and deletes its own test documents.
"""
import frappe
from frappe import _

from access_requests.api import decide_access_request

REQUESTER = "ivan.petrov@example.com"
OTHER_REQUESTER = "petr.orlov@example.com"
APPROVER = "maria.sidorova@example.com"


def run():
	results = []

	def check(name, fn):
		try:
			detail = fn() or ""
			results.append({"check": name, "result": "ok", "detail": detail})
		except Exception as exc:
			results.append(
				{"check": name, "result": "FAIL", "detail": f"{type(exc).__name__}: {exc}"}
			)

	def expect_refusal(name, fn):
		try:
			fn()
		except frappe.PermissionError:
			return "отказано"
		except frappe.ValidationError as exc:
			return f"отказано ({exc})"
		raise AssertionError(f"{name}: действие не было отклонено")

	created = {}

	def create_request():
		frappe.set_user(REQUESTER)
		doc = frappe.get_doc(
			{
				"doctype": "Access Request",
				"employee": "HR-EMP-00002",
				"needed_until": "2026-12-31",
				"reason": "Smoke test",
				"services": [{"service": "Jira", "access_level": "Чтение"}],
			}
		)
		doc.insert()
		created["name"] = doc.name
		assert doc.status == "Pending", doc.status
		assert doc.approver == APPROVER, doc.approver
		assert doc.requested_for == REQUESTER, doc.requested_for
		return doc.name

	def requester_cannot_approve_self():
		frappe.set_user(REQUESTER)
		return expect_refusal("self approval", lambda: decide_access_request(created["name"], "approve"))

	def other_requester_cannot_read():
		frappe.set_user(OTHER_REQUESTER)
		visible = frappe.get_list("Access Request", pluck="name")
		assert created["name"] not in visible, visible
		return expect_refusal(
			"read", lambda: frappe.get_doc("Access Request", created["name"]).check_permission("read")
		)

	def requester_cannot_change_status():
		frappe.set_user(REQUESTER)
		doc = frappe.get_doc("Access Request", created["name"])
		doc.status = "Approved"
		return expect_refusal("status edit", doc.save)

	def approver_sees_all():
		frappe.set_user(APPROVER)
		visible = frappe.get_list("Access Request", pluck="name")
		assert created["name"] in visible, visible
		return f"видно {len(visible)}"

	def approver_approves():
		frappe.set_user(APPROVER)
		result = decide_access_request(created["name"], "approve", comment="ok", source="telegram")
		assert result["status"] == "Approved", result
		doc = frappe.get_doc("Access Request", created["name"])
		assert doc.decided_at, "decided_at"
		assert doc.decided_by_source == "Telegram", doc.decided_by_source
		return doc.status

	def second_click_is_idempotent():
		frappe.set_user(APPROVER)
		result = decide_access_request(created["name"], "reject")
		assert result.get("already_decided") is True, result
		assert result["status"] == "Approved", result
		return "повторная кнопка ничего не меняет"

	def history_recorded():
		frappe.set_user(APPROVER)
		comments = frappe.get_all(
			"Comment",
			filters={"reference_doctype": "Access Request", "reference_name": created["name"]},
			pluck="content",
		)
		assert any("Решение" in (c or "") for c in comments), comments
		versions = frappe.get_all(
			"Version",
			filters={"ref_doctype": "Access Request", "docname": created["name"]},
			pluck="name",
		)
		assert versions, "нет записей Version"
		return f"комментариев {len(comments)}, версий {len(versions)}"

	check("создание заявки сотрудником", create_request)
	check("сотрудник не согласует сам себе", requester_cannot_approve_self)
	check("другой сотрудник не видит чужую заявку", other_requester_cannot_read)
	check("статус нельзя поменять в обход workflow", requester_cannot_change_status)
	check("руководитель видит все заявки", approver_sees_all)
	check("руководитель согласует", approver_approves)
	check("повторное нажатие безопасно", second_click_is_idempotent)
	check("история сохранена", history_recorded)

	# Clean up: the smoke request should not stay in the manager's queue.
	frappe.set_user("Administrator")
	frappe.delete_doc("Access Request", created.get("name"), ignore_permissions=True, force=True)
	frappe.db.commit()

	failed = [r for r in results if r["result"] != "ok"]
	return {"passed": len(results) - len(failed), "failed": len(failed), "results": results}
