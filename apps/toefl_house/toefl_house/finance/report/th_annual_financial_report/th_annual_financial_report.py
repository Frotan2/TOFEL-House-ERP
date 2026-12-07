"""Annual Financial Report: twelve Solar Hijri months + closing balance sheet."""
from datetime import date

import frappe
from frappe.utils import today

from toefl_house.finance import financial_reports as core
from toefl_house.finance import shamsi
from toefl_house.finance.annual_financial import selected_year
from toefl_house.finance.report_reads import (
    STATEMENT_ROLES, authorize, fetch_gl, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, STATEMENT_ROLES)
    currency = require_company(company)
    year_raw = filters.get("shamsi_year")
    try:
        year = int(year_raw) if year_raw not in (None, "") else selected_year(today())
        shamsi.days_in_month(year, 1)
    except (TypeError, ValueError) as exc:
        raise frappe.ValidationError("Select a valid Solar Hijri year.") from exc
    cutoff = date.fromisoformat(str(today()))
    months = []
    for month in range(1, 13):
        period = f"{year:04d}-{month:02d}"
        start, full_end = shamsi.month_bounds(period)
        if start > cutoff:
            break
        months.append((period, start, min(full_end, cutoff)))
    if not months:
        raise frappe.ValidationError("That Solar Hijri year has no elapsed months yet.")
    rows = fetch_gl(company, months[0][1], months[-1][2])
    try:
        report = core.annual_report(rows, [], [], months)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Solar Hijri Period", "fieldname": "period", "width": 130},
        {"label": "From", "fieldname": "from_date", "fieldtype": "Date", "width": 105},
        {"label": "To", "fieldname": "to_date", "fieldtype": "Date", "width": 105},
        {"label": "Income", "fieldname": "income", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Expense", "fieldname": "expense", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Profit / Loss", "fieldname": "profit", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Status", "fieldname": "status", "width": 100},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in report["months"]:
        data.append({
            "period": row["period"], "from_date": row["from_date"], "to_date": row["to_date"],
            "income": float(row["income"]), "expense": float(row["expense"]), "profit": float(row["profit"]),
            "status": "Elapsed" if row["to_date"] == str(shamsi.month_bounds(row["period"])[1]) else "Partial",
            "currency": currency,
        })
    sheet = report["balance_sheet"] or {}
    summary = [
        {"label": "Annual income", "value": float(report["income"]), "datatype": "Currency", "currency": currency},
        {"label": "Annual expense", "value": float(report["expense"]), "datatype": "Currency", "currency": currency},
        {"label": "Annual profit / loss", "value": float(report["profit"]), "datatype": "Currency", "currency": currency},
        {"label": "Total assets (year-end)", "value": float(sheet.get("assets") or 0), "datatype": "Currency", "currency": currency},
        {"label": "Total liabilities (year-end)", "value": float(sheet.get("liabilities") or 0), "datatype": "Currency", "currency": currency},
        {"label": "Total equity (year-end)", "value": float(sheet.get("equity") or 0), "datatype": "Currency", "currency": currency},
    ]
    chart = {"type": "bar", "data": {"labels": [row["period"] for row in data],
             "datasets": [{"name": "Income", "values": [row["income"] for row in data]},
                          {"name": "Expense", "values": [row["expense"] for row in data]},
                          {"name": "Profit / Loss", "values": [row["profit"] for row in data]}]}}
    message = (
        f"TOEFL House Annual Financial Report — Solar Hijri {year}. Posted income and expense by exact "
        "Solar Hijri month (partial current month labelled, future months omitted). Opening balances "
        "brought in at migration are in the year-end balance sheet and never in monthly income, expense "
        "or profit. Current ledger view, not a frozen historical statement.")
    return columns, data, message, chart, summary
