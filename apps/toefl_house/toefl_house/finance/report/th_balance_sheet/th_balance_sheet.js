frappe.query_reports["TH Balance Sheet"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "as_of", label: __("As Of"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() }]
};
