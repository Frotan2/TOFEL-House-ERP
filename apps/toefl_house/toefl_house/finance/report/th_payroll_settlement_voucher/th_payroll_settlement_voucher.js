frappe.query_reports["TH Payroll Settlement Voucher"] = {
    filters: [
        {fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1},
        {fieldname: "journal", label: __("Submitted payroll journal"), fieldtype: "Link",
         options: "Journal Entry", reqd: 1,
         get_query: () => ({filters: {company: frappe.query_report.get_filter_value("company"), docstatus: 1}})}
    ]
};
