frappe.query_reports["TH Daily Financial Report"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "date", label: __("Date"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() }]
};
