frappe.query_reports["TH Employee Salary Balance"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee", reqd: 1 }, { fieldname: "account", label: __("Payable Account (optional)"), fieldtype: "Link", options: "Account" }, { fieldname: "from_date", label: __("From Date"), fieldtype: "Date" }, { fieldname: "to_date", label: __("To Date"), fieldtype: "Date" }]
};
