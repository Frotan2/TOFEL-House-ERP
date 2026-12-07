frappe.query_reports["TH Opening Settlement Voucher"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "journal", label: __("Settlement Journal Entry"), fieldtype: "Link", options: "Journal Entry", reqd: 1 }]
};
