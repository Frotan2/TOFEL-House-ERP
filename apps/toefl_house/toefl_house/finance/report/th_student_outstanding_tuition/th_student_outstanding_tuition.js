frappe.query_reports["TH Student Outstanding Tuition"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "from_date", label: __("From Date"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() }, { fieldname: "to_date", label: __("To Date"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() }, { fieldname: "student", label: __("Student (optional)"), fieldtype: "Link", options: "Student" }]
};
