frappe.query_reports["TH Annual Financial Performance"] = {
    filters: [
        { fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 },
        { fieldname: "year_date", label: __("Any date in Solar Hijri year"), fieldtype: "Date",
          default: frappe.datetime.get_today(), reqd: 1 }
    ]
};
