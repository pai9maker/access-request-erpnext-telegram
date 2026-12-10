# -*- coding: utf-8 -*-
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime, today

# A request cannot be approved by the person it is made for, and it cannot be
# approved outside its own period. Both rules are enforced here, not only in
# the UI: the decision also arrives from Telegram through the API.
MAX_SERVICES = 20


class AccessRequest(Document):
	def validate(self):
		self.request_date = self.request_date or today()
		self.validate_period()
		self.validate_services()
		self.resolve_targets()
		self.validate_self_approval()

	def before_save(self):
		if self.status in ("Approved", "Rejected") and not self.decided_at:
			self.decided_at = now_datetime()
			self.decided_by_source = self.decided_by_source or "Web"

	def validate_period(self):
		# Closing an overdue request must be possible: the period that makes it
		# invalid is exactly the reason it is being expired or cancelled.
		if self.flags.get("ignore_period_validation"):
			return
		if not self.needed_until:
			frappe.throw(_("Укажите, до какого числа нужен доступ"))
		if getdate(self.needed_until) < getdate(today()):
			frappe.throw(_("Срок доступа уже истёк: {0}").format(
				frappe.format(self.needed_until, {"fieldtype": "Date"})))
		if self.needed_from and getdate(self.needed_from) > getdate(self.needed_until):
			frappe.throw(_("Дата начала позже даты окончания"))
		if self.needed_from and getdate(self.needed_from) < getdate(today()):
			frappe.throw(_("Дата начала уже в прошлом"))

	def validate_services(self):
		if not self.services:
			frappe.throw(_("Добавьте хотя бы один сервис"))
		if len(self.services) > MAX_SERVICES:
			frappe.throw(_("Слишком много сервисов в одной заявке (максимум {0})").format(MAX_SERVICES))
		seen = set()
		for row in self.services:
			if row.service in seen:
				frappe.throw(_("Сервис «{0}» указан дважды").format(row.service))
			seen.add(row.service)
			if not frappe.db.get_value("Access Service", row.service, "is_active"):
				frappe.throw(_("Сервис «{0}» больше не выдаётся").format(row.service))

	def resolve_targets(self):
		employee = frappe.db.get_value(
			"Employee", self.employee, ["user_id", "employee_name", "reports_to"], as_dict=True
		)
		if not employee:
			frappe.throw(_("Сотрудник не найден"))
		if not self.requested_for:
			self.requested_for = employee.user_id
		if not self.requested_for:
			frappe.throw(_("У сотрудника нет учётной записи: доступ некому выдать"))

		if not self.approver:
			approver = None
			if employee.reports_to:
				approver = frappe.db.get_value("Employee", employee.reports_to, "user_id")
			if not approver:
				approver = frappe.conf.get("access_request_fallback_approver")
			if not approver:
				approver = _first_active_approver()
			if not approver:
				frappe.throw(_("У сотрудника нет руководителя, а согласующий не найден"))
			self.approver = approver

	def validate_self_approval(self):
		employee_user = frappe.db.get_value("Employee", self.employee, "user_id")
		if employee_user and self.approver == employee_user:
			frappe.throw(_("Нельзя назначать согласующим самого сотрудника: доступ себе он не утверждает"))


def _first_active_approver():
	rows = frappe.db.sql(
		"""select hr.parent from `tabHas Role` hr
		   join `tabUser` u on u.name = hr.parent
		   where hr.role = 'Access Approver' and hr.parenttype = 'User'
		     and u.enabled = 1 and u.name != 'Administrator'
		   order by u.creation limit 1"""
	)
	return rows[0][0] if rows else None
