# -*- coding: utf-8 -*-
"""One-time, idempotent setup of the Access Request process.

Run with:  bench --site frontend execute access_requests.setup.install
"""
import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

DEMO_PASSWORD = "AccessDemo!2026"

ROLES = (
	("Access Requester", 1),
	("Access Approver", 1),
	("Access Integrator", 0),
)

WORKFLOW_STATES = ("Pending", "Approved", "Rejected", "Expired", "Cancelled")
WORKFLOW_ACTIONS = ("Approve", "Reject", "Expire", "Cancel")

SERVICES = (
	("Jira", "Разработка", "Трекер задач"),
	("GitLab", "Разработка", "Репозитории и CI"),
	("Корпоративная почта", "Коммуникации", "Почтовый ящик"),
	("1С", "Финансы", "Бухгалтерия"),
	("Тестовый стенд", "Инфраструктура", "Среда для проверки задач"),
)

USERS = (
	("ivan.petrov@example.com", "Иван Петров", ("Access Requester",)),
	("petr.orlov@example.com", "Пётр Орлов", ("Access Requester",)),
	("maria.sidorova@example.com", "Мария Сидорова", ("Access Approver",)),
	("olga.smirnova@example.com", "Ольга Смирнова", ("Access Approver",)),
	("integration@example.com", "Служба интеграции", ("Access Integrator", "Access Approver")),
)

SUMMARY_SQL = """
select status as "Статус",
       count(*) as "Заявок",
       round(avg(case when decided_at is not null
                     then timestampdiff(minute, creation, decided_at) / 60 end), 1)
           as "Среднее время решения, ч",
       round(avg(datediff(needed_until, date(creation))), 1) as "Средний срок доступа, дн"
from `tabAccess Request`
group by status
order by field(status, 'Pending', 'Approved', 'Rejected', 'Expired', 'Cancelled')
"""

IN_WORK_SQL = """
select name as "Заявка",
       employee_name as "Сотрудник",
       approver as "Согласующий",
       date(creation) as "Создана",
       needed_until as "Нужен до",
       round(timestampdiff(minute, creation, now()) / 60, 1) as "Ждёт решения, ч",
       case
         when notified_at is null and coalesce(notification_error, '') = '' then 'ещё не отправлено'
         when notified_at is null then notification_error
         else 'отправлено'
       end as "Уведомление"
from `tabAccess Request`
where status = 'Pending'
order by creation asc
"""

REPORTS = (
	("Access Request Summary", SUMMARY_SQL),
	("Access Requests in Work", IN_WORK_SQL),
)


def install():
	ensure_roles()
	ensure_custom_fields()
	ensure_workflow()
	ensure_reports()
	ensure_workspace()
	ensure_project()
	ensure_settings()
	summary = ensure_demo_data()
	return summary


def ensure_roles():
	for role, desk_access in ROLES:
		if frappe.db.exists("Role", role):
			continue
		frappe.get_doc(
			{
				"doctype": "Role",
				"role_name": role,
				"desk_access": desk_access,
			}
		).insert(ignore_permissions=True)

	# Requesters pick an employee in the Link field; without read access to the
	# Employee directory Frappe rejects the link before our own validation runs.
	from frappe.permissions import add_permission

	add_permission("Employee", "Access Requester", 0)


def ensure_custom_fields():
	if frappe.db.exists("Custom Field", {"dt": "User", "fieldname": "telegram_chat_id"}):
		return
	create_custom_field(
		"User",
		{
			"fieldname": "telegram_chat_id",
			"label": "Telegram Chat ID",
			"fieldtype": "Data",
			"insert_after": "mobile_no",
			"description": "Куда бот отправляет заявки. Узнать можно у @userinfobot.",
		},
	)


def ensure_workflow():
	name = "Access Request Approval"
	if frappe.db.exists("Workflow", name):
		return
	ensure_workflow_states()
	ensure_workflow_actions()
	frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": name,
			"document_type": "Access Request",
			"workflow_state_field": "status",
			"is_active": 1,
			"send_email_alert": 0,
			"states": [
				{"state": "Pending", "doc_status": "0", "allow_edit": "Access Approver"},
				{"state": "Approved", "doc_status": "0", "allow_edit": "Access Approver"},
				{"state": "Rejected", "doc_status": "0", "allow_edit": "Access Approver"},
				{"state": "Expired", "doc_status": "0", "allow_edit": "Access Approver"},
				{"state": "Cancelled", "doc_status": "0", "allow_edit": "Access Requester"},
			],
			"transitions": [
				{
					"state": "Pending",
					"action": "Approve",
					"next_state": "Approved",
					"allowed": "Access Approver",
					"allow_self_approval": 1,
				},
				{
					"state": "Pending",
					"action": "Reject",
					"next_state": "Rejected",
					"allowed": "Access Approver",
					"allow_self_approval": 1,
				},
				{
					"state": "Pending",
					"action": "Expire",
					"next_state": "Expired",
					"allowed": "System Manager",
					"allow_self_approval": 1,
				},
				{
					"state": "Pending",
					"action": "Cancel",
					"next_state": "Cancelled",
					"allowed": "Access Requester",
					"allow_self_approval": 1,
				},
			],
		}
	).insert(ignore_permissions=True)


def ensure_workspace():
	ensure_module_def()
	if frappe.db.exists("Workspace", "Access Requests"):
		return
	frappe.get_doc(
		{
			"doctype": "Workspace",
			"label": "Access Requests",
			"title": "Access Requests",
			"module": "Access Requests",
			"public": 1,
			"is_hidden": 0,
			"icon": "users",
			"indicator_color": "blue",
			"content": "[]",
			"links": [
				{"type": "Card Break", "label": "Заявки", "link_count": 2},
				{
					"type": "Link",
					"label": "Заявки на доступ",
					"link_type": "DocType",
					"link_to": "Access Request",
					"onboard": 1,
				},
				{
					"type": "Link",
					"label": "Сервисы",
					"link_type": "DocType",
					"link_to": "Access Service",
					"onboard": 1,
				},
				{"type": "Card Break", "label": "Отчёты", "link_count": 2},
				{
					"type": "Link",
					"label": "Сводка по заявкам",
					"link_type": "Report",
					"link_to": "Access Request Summary",
				},
				{
					"type": "Link",
					"label": "Заявки в работе",
					"link_type": "Report",
					"link_to": "Access Requests in Work",
				},
			],
			"shortcuts": [
				{
					"type": "DocType",
					"label": "Заявки на доступ",
					"link_to": "Access Request",
					"doc_view": "List",
					"color": "Blue",
				},
				{
					"type": "DocType",
					"label": "Сервисы",
					"link_to": "Access Service",
					"doc_view": "List",
					"color": "Grey",
				},
				{
					"type": "Report",
					"label": "Сводка по заявкам",
					"link_to": "Access Request Summary",
					"color": "Green",
				},
			],
		}
	).insert(ignore_permissions=True)


PROJECT_NAME = "Доступы: автоматизация согласования"
PROJECT_TASKS = (
	("Развернуть ERPNext 16 и Activepieces 0.94", "Ubuntu 22.04, Docker, прокси, публичные туннели."),
	("Спроектировать заявку как объект учёта", "DocType, состав доступа, период, владелец, история."),
	("Настроить роли и видимость", "Заявитель видит только своё, согласующий — все заявки."),
	("Настроить уведомление в Telegram", "Синхронный webhook, карточка с двумя кнопками, повтор доставки."),
	("Реализовать решение одной кнопкой", "Callback, проверка чата и прав, возврат результата в ERPNext."),
	("Закрыть нештатные сценарии", "17 проверок: сам себе, чужой чат, повторное нажатие, просрочка, отказ диспетчера."),
	("Настроить отчёты руководителя", "Количество заявок, решения, время до решения."),
	("Документировать и подготовить сдачу", "README, архитектура, решения, трекер проекта."),
)


def ensure_project():
	"""A native ERPNext Project with Tasks: the reviewer can see the work plan
	next to the access requests without leaving ERPNext."""
	from frappe.permissions import add_permission

	for doctype in ("Project", "Task"):
		for role in ("Access Approver", "Access Requester"):
			add_permission(doctype, role, 0)

	existing = frappe.db.exists("Project", {"project_name": PROJECT_NAME})
	if existing:
		project = frappe.get_doc("Project", existing)
	else:
		project = frappe.get_doc(
			{
				"doctype": "Project",
				"project_name": PROJECT_NAME,
				"status": "Completed",
				"priority": "Medium",
				"company": frappe.db.get_single_value("Global Defaults", "default_company"),
				"description": "Работа по тестовому заданию «Заявка на доступ».",
			}
		).insert(ignore_permissions=True)

	for subject, description in PROJECT_TASKS:
		if frappe.db.exists("Task", {"project": project.name, "subject": subject}):
			continue
		frappe.get_doc(
			{
				"doctype": "Task",
				"project": project.name,
				"subject": subject,
				"description": description,
				"status": "Completed",
				"priority": "Medium",
			}
		).insert(ignore_permissions=True)

	# Show the project on the Access Requests workspace.
	if frappe.db.exists("Workspace", "Access Requests"):
		workspace = frappe.get_doc("Workspace", "Access Requests")
		labels = {link.label for link in workspace.links}
		if "Проект работ" not in labels:
			workspace.append(
				"links",
				{
					"type": "Card Break",
					"label": "Проект",
					"link_count": 1,
				},
			)
			workspace.append(
				"links",
				{
					"type": "Link",
					"label": "Проект работ",
					"link_type": "DocType",
					"link_to": "Project",
				},
			)
			workspace.save(ignore_permissions=True)
	frappe.db.commit()
	return project.name


def ensure_module_def():
	if frappe.db.exists("Module Def", "Access Requests"):
		return
	frappe.get_doc(
		{
			"doctype": "Module Def",
			"module_name": "Access Requests",
			"app_name": "access_requests",
		}
	).insert(ignore_permissions=True)


def ensure_workflow_states():
	state_meta = frappe.get_meta("Workflow State")
	field = "workflow_state_name" if state_meta.has_field("workflow_state_name") else "name"
	for state in WORKFLOW_STATES:
		if not frappe.db.exists("Workflow State", state):
			frappe.get_doc({"doctype": "Workflow State", field: state}).insert(ignore_permissions=True)


def ensure_workflow_actions():
	action_meta = frappe.get_meta("Workflow Action Master")
	field = "workflow_action_name" if action_meta.has_field("workflow_action_name") else "name"
	for action in WORKFLOW_ACTIONS:
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", field: action}).insert(
				ignore_permissions=True
			)


def ensure_reports():
	for report_name, query in REPORTS:
		if frappe.db.exists("Report", report_name):
			doc = frappe.get_doc("Report", report_name)
			doc.query = query
			doc.save(ignore_permissions=True)
			continue
		frappe.get_doc(
			{
				"doctype": "Report",
				"report_name": report_name,
				"ref_doctype": "Access Request",
				"report_type": "Query Report",
				"is_standard": "No",
				"query": query,
				"roles": [{"role": "System Manager"}, {"role": "Access Approver"}],
			}
		).insert(ignore_permissions=True)


def ensure_settings():
	frappe.db.set_single_value("System Settings", "setup_complete", 1)
	frappe.db.set_single_value("System Settings", "language", "ru")
	# Frappe stores datetimes in the site timezone, while MariaDB's NOW() uses
	# the server timezone. Keep them equal or report ages go negative.
	frappe.db.set_single_value("System Settings", "time_zone", "Asia/Kolkata")
	frappe.db.commit()


def ensure_demo_data():
	company = frappe.db.get_single_value("Global Defaults", "default_company") or frappe.db.get_value(
		"Company", {}, "name"
	)
	if not company:
		frappe.throw(_("Сначала завершите настройку ERPNext: нет компании"))

	ensure_gender("Other")
	for designation in ("Руководитель отдела", "Руководитель направления", "Инженер", "Аналитик"):
		ensure_designation(designation)

	for email, full_name, roles in USERS:
		ensure_user(email, full_name, roles)
		if frappe.db.get_value("User", email, "user_type") != "System User":
			frappe.db.set_value("User", email, "user_type", "System User")

	# Two levels of management: a manager can create a request for a subordinate
	# without becoming the approver of their own request.
	senior = ensure_employee(
		"olga.smirnova@example.com", "Ольга Смирнова", company, "Руководитель направления"
	)
	manager = ensure_employee(
		"maria.sidorova@example.com",
		"Мария Сидорова",
		company,
		"Руководитель отдела",
		reports_to=senior,
	)
	ivan = ensure_employee(
		"ivan.petrov@example.com", "Иван Петров", company, "Инженер", reports_to=manager
	)
	petr = ensure_employee(
		"petr.orlov@example.com", "Пётр Орлов", company, "Аналитик", reports_to=manager
	)

	for name, category, description in SERVICES:
		if frappe.db.exists("Access Service", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Access Service",
				"service_name": name,
				"category": category,
				"description": description,
				"is_active": 1,
			}
		).insert(ignore_permissions=True)

	keys = ensure_integrator_keys()
	frappe.db.commit()
	return {
		"company": company,
		"manager": manager,
		"employees": {"Иван Петров": ivan, "Пётр Орлов": petr},
		"demo_password": DEMO_PASSWORD,
		"integrator_keys": keys,
	}


def ensure_designation(name):
	if not frappe.db.exists("Designation", name):
		frappe.get_doc({"doctype": "Designation", "designation_name": name}).insert(ignore_permissions=True)


def ensure_gender(name):
	if not frappe.db.exists("Gender", name):
		frappe.get_doc({"doctype": "Gender", "gender": name}).insert(ignore_permissions=True)


def ensure_user(email, first_name, roles):
	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
	else:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": first_name,
				"enabled": 1,
				"send_welcome_email": 0,
				"user_type": "System User",
				"new_password": DEMO_PASSWORD,
			}
		)
		user.insert(ignore_permissions=True)

	existing = {row.role for row in user.roles}
	changed = False
	for role in roles:
		if role not in existing:
			user.append("roles", {"role": role})
			changed = True
	if changed:
		user.save(ignore_permissions=True)
	return user.name


def ensure_employee(user, first_name, company, designation, reports_to=None):
	existing = frappe.db.get_value("Employee", {"user_id": user}, "name")
	if existing:
		if reports_to and not frappe.db.get_value("Employee", existing, "reports_to"):
			frappe.db.set_value("Employee", existing, "reports_to", reports_to)
		return existing

	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": first_name,
			"employee_name": first_name,
			"user_id": user,
			"company": company,
			"gender": "Other",
			"date_of_birth": "1990-01-01",
			"date_of_joining": "2024-01-15",
			"status": "Active",
			"designation": designation,
			"reports_to": reports_to,
			"company_email": user,
		}
	)
	doc.insert(ignore_permissions=True, ignore_mandatory=True)
	return doc.name


def ensure_integrator_keys(rotate=False):
	"""Return the integration API key pair.

	`api_secret` is a Password field: the value used for HTTP authentication is
	the one in `__Auth`, not the copy in the `User` column. Rotating therefore
	writes both places explicitly, so `get_decrypted_password` and the column
	always hold the same value. `rotate=True` replaces the key as well, which
	invalidates the previous `api_key:api_secret` pair immediately.
	"""
	from frappe.utils.password import get_decrypted_password, update_password

	email = "integration@example.com"
	key = frappe.db.get_value("User", email, "api_key")
	if rotate or not key:
		key = frappe.generate_hash(length=15)
		secret = frappe.generate_hash(length=15)
		frappe.db.set_value(
			"User", email, {"api_key": key, "api_secret": secret}, update_modified=False
		)
		update_password("User", email, secret, fieldname="api_secret")
		frappe.db.commit()
	secret = get_decrypted_password("User", email, "api_secret", raise_exception=False)
	return {"api_key": key, "api_secret": secret}


def rotate_integrator_keys():
	"""Explicit rotation entry point for `bench execute`."""
	return ensure_integrator_keys(rotate=True)
