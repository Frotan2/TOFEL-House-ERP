frappe.query_reports["TH Annual Financial Report"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "shamsi_year", label: __("Solar Hijri Year"), fieldtype: "Int" }]
};
