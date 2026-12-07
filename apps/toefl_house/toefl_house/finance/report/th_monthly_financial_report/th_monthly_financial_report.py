"""Monthly Financial Report for one Afghan Solar Hijri month (native GL)."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance import shamsi
from toefl_house.finance.report_reads import (
    OPERATIONAL_ROLES, authorize, date_range, fetch_fees, fetch_gl, fetch_payroll_periods, floats, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    start, end, period = date_range(filters)
    rows = fetch_gl(company, start, end)
    fees = fetch_fees(company, start, end)
    periods = fetch_payroll_periods(company)
    try:
        roll = core.account_rollforward(rows, start, end)
        monthly = core.monthly_report(rows, fees, periods, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    label = shamsi.solar_month_label(period) if period else f"{start.isoformat()} to {end.isoformat()}"
    columns = [
        {"label": "Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 230},
        {"label": "Type", "fieldname": "root_type", "width": 110},
        {"label": "Opening Balance", "fieldname": "opening", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Period Debits", "fieldname": "period_debit", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Period Credits", "fieldname": "period_credit", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Closing Balance", "fieldname": "closing", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in roll:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    pnl, flow, sheet = monthly["pnl"], monthly["cash_flow"], monthly["balance_sheet"]
    summary = [
        {"label": "Income (month)", "value": float(pnl["income"]), "datatype": "Currency", "currency": currency},
        {"label": "Expense (month)", "value": float(pnl["expense"]), "datatype": "Currency", "currency": currency},
        {"label": "Profit / Loss (month)", "value": float(pnl["profit"]), "datatype": "Currency", "currency": currency},
        {"label": "Operating cash flow", "value": float(flow["operating"]), "datatype": "Currency", "currency": currency},
        {"label": "Net cash flow", "value": float(flow["net_flow"]), "datatype": "Currency", "currency": currency},
        {"label": "Student receivables (closing)", "value": float(monthly["receivables_closing"]), "datatype": "Currency", "currency": currency},
        {"label": "Payables (closing)", "value": float(monthly["payables_closing"]), "datatype": "Currency", "currency": currency},
        {"label": "Salary arrears (closing)", "value": float(monthly["salary_closing"]), "datatype": "Currency", "currency": currency},
        {"label": "Balance sheet difference", "value": float(sheet["difference"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Monthly Financial Report — Solar Hijri {label} ({start.isoformat()} to {end.isoformat()}). "
        "Opening balances include pre-cutover opening entries; period movement excludes them, so historical "
        "arrears and collections reconcile without becoming new income, expense or cash flow. "
        "Every account: opening + movement = closing; the balance sheet balances to zero difference.")
    return columns, data, message, None, summary
