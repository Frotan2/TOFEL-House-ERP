"""Native P&L summaries by exact Afghan Solar Hijri months."""
from datetime import date
from decimal import Decimal

import frappe
from frappe.desk.query_report import get_report_doc, run
from frappe.utils import today

from toefl_house.finance.annual_financial import annual_profit_rows, selected_year

NATIVE_REPORT = "Profit and Loss Statement"


def _authorize(company):
    user = frappe.session.user
    if (not user or user in ("Guest", "Administrator")
            or not {"Finance Manager", "Course Owner", "Finance Auditor"}.intersection(frappe.get_roles(user))
            or not frappe.db.get_value("User", user, "enabled")
            or not frappe.has_permission("GL Entry", "report")
            or not frappe.has_permission("GL Entry", "read")
            or not frappe.has_permission("Company", "read")):
        raise frappe.PermissionError("Native financial statement permissions required.")
    scopes = frappe.get_all("User Permission", fields=["allow", "for_value"],
                            filters={"user": user}, limit_page_length=101)
    if len(scopes) > 100 or any(row.get("allow") != "Company" for row in scopes):
        raise frappe.PermissionError("Company-wide financial statement scope required.")
    if scopes and company not in {row.get("for_value") for row in scopes}:
        raise frappe.PermissionError("Selected company is outside financial statement scope.")
    report = get_report_doc(NATIVE_REPORT)
    if (report.get("report_type") != "Script Report" or report.get("is_standard") != "Yes"
            or report.get("ref_doctype") != "GL Entry"):
        raise frappe.ValidationError("The pinned native Profit and Loss report is unavailable.")


def _summary(company, start, end, currency):
    # Use the native report entry point, not internal GL queries or direct
    # execution that bypasses report permissions. Do not use saved filters,
    # cached prepared reports or an alternate report template.
    result = run(NATIVE_REPORT, filters={
        "company": company, "filter_based_on": "Date Range",
        "period_start_date": start, "period_end_date": end,
        "periodicity": "Monthly", "accumulated_values": 0,
        "include_default_book_entries": 1, "show_zero_values": 0,
        "selected_view": "Report", "finance_book": None,
        "from_fiscal_year": None, "to_fiscal_year": None,
        "presentation_currency": None, "report_template": None,
    }, ignore_prepared_report=True, are_default_filters=False)
    summary = result.get("report_summary")
    labels = [frappe._("Total Income"), frappe._("Total Expense"), frappe._("Net Profit")]
    if (not isinstance(summary, list) or len(summary) != 3
            or result.get("snapshot_report") or result.get("prepared_report")
            or any(not isinstance(row, dict) for row in summary)
            or [row.get("label") for row in summary] != labels
            or any(row.get("currency") != currency or row.get("datatype") != "Currency"
                   for row in summary)):
        raise frappe.ValidationError("Unexpected native statement summary; verify the source report.")
    return {"income": summary[0].get("value"), "expense": summary[1].get("value"),
            "profit": summary[2].get("value"), "currency": currency}


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    if not isinstance(company, str) or not company.strip() or len(company) > 140:
        raise frappe.ValidationError("Select a company.")
    _authorize(company)
    companies = frappe.get_list("Company", fields=["name", "default_currency", "is_group"],
                                filters={"name": company}, limit_page_length=2)
    if len(companies) != 1 or not companies[0].get("default_currency"):
        raise frappe.PermissionError("Authorized company and base currency required.")
    if companies[0].get("is_group"):
        raise frappe.ValidationError("Select an operating company, not a consolidated group.")
    currency = companies[0]["default_currency"]
    try:
        now = date.fromisoformat(str(today()))
        selected = date.fromisoformat(str(filters.get("year_date") or now))
        year = selected_year(selected)
        rows = annual_profit_rows(year, now, currency,
                                  lambda a, b: _summary(company, a, b, currency))
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Solar Hijri month", "fieldname": "period", "width": 125},
        {"label": "From", "fieldname": "from_date", "fieldtype": "Date", "width": 110},
        {"label": "Through", "fieldname": "to_date", "fieldtype": "Date", "width": 110},
        {"label": "Calendar status", "fieldname": "status", "width": 110},
    ]
    for label, field in (("Posted income", "income"), ("Posted expenses", "expense"),
                         ("Net profit / loss", "profit")):
        columns.append({"label": label, "fieldname": field, "fieldtype": "Currency",
                        "options": "currency", "width": 150})
    for label, field in (("Net margin %", "margin_pct"), ("Income change %", "income_change_pct")):
        columns.append({"label": label, "fieldname": field, "fieldtype": "Percent", "width": 130})
    columns.append({"label": "Currency", "fieldname": "currency", "width": 85})
    totals = {key: sum((row[key] for row in rows), Decimal("0.00"))
              for key in ("income", "expense", "profit")}
    summary = [{"label": label, "value": float(totals[key]), "datatype": "Currency",
                "currency": currency}
               for label, key in (("Recorded income", "income"), ("Recorded expenses", "expense"),
                                  ("Recorded net profit / loss", "profit"))]
    for row in rows:
        for key, value in row.items():
            if isinstance(value, Decimal):
                row[key] = float(value)
    chart = {"type": "bar", "data": {
        "labels": [row["period"] for row in rows],
        "datasets": [{"name": label, "values": [row[key] for row in rows]}
                     for label, key in (("Income", "income"), ("Expense", "expense"),
                                        ("Profit / loss", "profit"))],
    }}
    message = (f"Solar Hijri {year}; {len(rows)} elapsed month slices; default native finance book. "
               "Posted accounting income and expense, not receipts or payments. "
               "Elapsed is a calendar label, not confirmation that accounting has closed. "
               "Partial months are excluded from month-over-month comparisons; "
               "missing postings and unapproved payroll or revenue adjustments are not inferred. "
               "Current ledger view, not a frozen historical statement.")
    return columns, rows, message, chart, summary
