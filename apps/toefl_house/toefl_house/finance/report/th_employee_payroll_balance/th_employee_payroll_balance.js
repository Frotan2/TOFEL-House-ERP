frappe.query_reports["TH Employee Payroll Balance"] = {
    filters: [
        { fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 },
        { fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee", reqd: 1 },
        { fieldname: "account", label: __("Payroll payable account"), fieldtype: "Link", options: "Account", reqd: 1 },
        { fieldname: "as_of", label: __("As of"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
        { fieldname: "proposed_payment", label: __("Proposed settlement (optional)"), fieldtype: "Currency" }
    ]
};
