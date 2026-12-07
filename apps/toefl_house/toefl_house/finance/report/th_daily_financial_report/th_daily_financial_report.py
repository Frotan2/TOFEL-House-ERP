"""Daily Financial Report: cash/bank roll-forward for one day (native GL)."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import OPERATIONAL_ROLES, authorize, date_range, fetch_gl, floats, require_company


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(dict(filters, from_date=filters.get("date"), to_date=filters.get("date")))
    rows = fetch_gl(company, start, end)
    try:
        report = core.daily_report(rows, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Cash / Bank Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 220},
        {"label": "Opening Balance", "fieldname": "opening", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Receipts Today (Debits)", "fieldname": "period_debit", "fieldtype": "Currency", "options": "currency", "width": 160},
        {"label": "Payments Today (Credits)", "fieldname": "period_credit", "fieldtype": "Currency", "options": "currency", "width": 160},
        {"label": "Closing Balance", "fieldname": "closing", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in report["cash_accounts"]:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    summary = [
        {"label": "Opening cash and bank", "value": float(report["opening_cash"]), "datatype": "Currency", "currency": currency},
        {"label": "Receipts today (external)", "value": float(report["receipts_today"]), "datatype": "Currency", "currency": currency},
        {"label": "Payments today (external)", "value": float(report["payments_today"]), "datatype": "Currency", "currency": currency},
        {"label": "Internal cash/bank transfers (excluded)", "value": float(report["internal_transfers_today"]), "datatype": "Currency", "currency": currency},
        {"label": "Closing cash and bank", "value": float(report["closing_cash"]), "datatype": "Currency", "currency": currency},
        {"label": "Income today (posted)", "value": float(report["income_today"]), "datatype": "Currency", "currency": currency},
        {"label": "Expense today (posted)", "value": float(report["expense_today"]), "datatype": "Currency", "currency": currency},
        {"label": "Profit today (posted)", "value": float(report["profit_today"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Daily Financial Report for {end.isoformat()}. Opening cash/bank includes "
        "pre-cutover opening balances; receipts and payments are today's submitted native GL "
        "movements only (opening rows never count as today's cash; internal transfers are excluded from external totals). Income/expense are posted "
        "accruals for the day, not cash. Every account reconciles opening + movement = closing.")
    return columns, data, message, None, summary

