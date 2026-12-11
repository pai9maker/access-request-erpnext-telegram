# -*- coding: utf-8 -*-
"""Row-level visibility for Access Request.

Approvers and administrators see everything. Everybody else sees the requests
they created and the requests made for their own account, nothing more.
"""
import frappe

APPROVER_ROLES = {"Access Approver", "System Manager"}


def _is_approver(user):
	if user in ("Administrator", "Guest"):
		return user == "Administrator"
	return bool(APPROVER_ROLES & set(frappe.get_roles(user)))


def _employee_user(employee):
	if not employee:
		return None
	return frappe.db.get_value("Employee", employee, "user_id")


def access_request_query_conditions(user=None):
	user = user or frappe.session.user
	if _is_approver(user):
		return None

	quoted = frappe.db.escape(user)
	return (
		"(`tabAccess Request`.`owner` = {0} or exists ("
		"select 1 from `tabEmployee` emp "
		"where emp.name = `tabAccess Request`.`employee` and emp.user_id = {0}))"
	).format(quoted)


def access_request_has_permission(doc, user=None, permission_type=None, ptype=None, **kwargs):
	user = user or frappe.session.user
	permission_type = permission_type or ptype
	# On insert the owner is not set yet; the DocType create permission and the
	# validate_requester() rule decide who may create a request for whom.
	if permission_type == "create":
		return True
	if _is_approver(user):
		return True
	if doc.owner == user:
		return True
	return _employee_user(doc.employee) == user
