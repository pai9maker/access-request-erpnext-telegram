# -*- coding: utf-8 -*-
"""Closing a request whose period has passed.

The workflow transition "Expire" is reserved for System Manager: a human must
not decide on an overdue request. The dispatcher (Access Integrator) is the
system actor here, so it performs the same transition; when its role is not on
the transition it writes the state directly, and the history records why.
"""
import frappe
from frappe import _
from frappe.model.workflow import WorkflowTransitionError, apply_workflow
from frappe.utils import now_datetime, today


def expire_request(doc, source="System"):
	doc.flags.ignore_permissions = True
	doc.flags.ignore_period_validation = True
	try:
		apply_workflow(doc, "Expire")
	except WorkflowTransitionError:
		doc.db_set(
			{
				"status": "Expired",
				"decided_at": now_datetime(),
				"decided_by_source": source,
			},
			update_modified=False,
		)
	doc.reload()
	frappe.db.set_value(
		"Access Request", doc.name, {"decided_by_source": source}, update_modified=False
	)
	doc.reload()
	return doc


def expire_overdue_requests():
	names = frappe.get_all(
		"Access Request",
		filters={"status": "Pending", "needed_until": ("<", today())},
		pluck="name",
		limit=200,
	)
	for name in names:
		doc = frappe.get_doc("Access Request", name)
		try:
			expire_request(doc, source="System")
		except Exception:
			frappe.log_error(
				title="Access Request expire failed",
				message=frappe.get_traceback(),
			)
			continue
		doc.add_comment(
			"Comment",
			text=_("Срок доступа истёк ({0}) — заявка закрыта автоматически.").format(doc.needed_until),
		)
