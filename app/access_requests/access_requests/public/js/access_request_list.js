frappe.listview_settings["Access Request"] = {
	add_fields: ["status", "needed_until"],
	get_indicator(doc) {
		const colors = {
			Pending: "orange",
			Approved: "green",
			Rejected: "red",
			Expired: "gray",
			Cancelled: "darkgrey",
		};
		const color = colors[doc.status] || "gray";
		return [__(doc.status), color, "status,=," + doc.status];
	},
	onload(listview) {
		// Pending requests are the manager's work queue, newest first.
		listview.sort_by = "creation";
		listview.sort_order = "desc";
	},
};
