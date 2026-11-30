frappe.query_reports["TH Monthly Cash Control"] = {
    filters: [
        { fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 },
        { fieldname: "month_date", label: __("Any date in Solar Hijri month"), fieldtype: "Date",
          default: frappe.datetime.get_today(), reqd: 1 }
    ]
};
