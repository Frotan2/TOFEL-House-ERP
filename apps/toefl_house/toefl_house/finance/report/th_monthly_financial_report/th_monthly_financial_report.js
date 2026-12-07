frappe.query_reports["TH Monthly Financial Report"] = {
    filters: [{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", reqd: 1 }, { fieldname: "month_date", label: __("Solar Hijri Month (any date in month)"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() }]
};
