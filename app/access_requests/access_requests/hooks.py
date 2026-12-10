app_name = "access_requests"
app_title = "Access Requests"
app_publisher = "Effective Mobile test assignment"
app_description = "Access request accounting with Telegram approval"
app_email = "admin@example.com"
app_license = "MIT"

# ---------------------------------------------------------------- permissions
# Requesters see only requests they created or that are about them.
permission_query_conditions = {
	"Access Request": "access_requests.permissions.access_request_query_conditions",
}
has_permission = {
	"Access Request": "access_requests.permissions.access_request_has_permission",
}

# -------------------------------------------------------------------- business
doc_events = {
	"Access Request": {
		"after_insert": "access_requests.notifications.queue_notification",
	}
}

# Retries and housekeeping. The dispatcher (Activepieces) may be down, the
# manager may never answer, the request may outlive its own period.
scheduler_events = {
	"cron": {
		"*/5 * * * *": [
			"access_requests.notifications.retry_pending_notifications",
		],
		"15 1 * * *": [
			"access_requests.lifecycle.expire_overdue_requests",
		],
	}
}

doctype_list_js = {
	"Access Request": "public/js/access_request_list.js",
}
