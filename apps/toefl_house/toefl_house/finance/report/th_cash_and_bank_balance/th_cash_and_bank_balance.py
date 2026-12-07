"""Cash and Bank Balance Report: per-account roll-forward (native GL)."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import (
    OPERATIONAL_ROLES, authorize, date_range, fetch_gl, floats, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(filters)
    rows = fetch_gl(company, start, end)
    try:
        roll = [row for row in core.account_rollforward(rows, start, end)
                if row["root_type"] == "Asset" and row["account_type"] in ("Cash", "Bank")]
        flow = core.cash_flow(rows, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Cash / Bank Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 240},
        {"label": "Kind", "fieldname": "account_type", "width": 90},
        {"label": "Opening Balance", "fieldname": "opening", "fieldtype": "Currency", "options": "currency", "width": 155},
        {"label": "Receipts (Debits)", "fieldname": "period_debit", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Payments (Credits)", "fieldname": "period_credit", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Closing Balance", "fieldname": "closing", "fieldtype": "Currency", "options": "currency", "width": 155},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in roll:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    summary = [
        {"label": "Opening cash and bank", "value": float(flow["opening_cash"]), "datatype": "Currency", "currency": currency},
        {"label": "Operating cash flow", "value": float(flow["operating"]), "datatype": "Currency", "currency": currency},
        {"label": "Investing cash flow", "value": float(flow["investing"]), "datatype": "Currency", "currency": currency},
        {"label": "Financing cash flow", "value": float(flow["financing"]), "datatype": "Currency", "currency": currency},
        {"label": "Closing cash and bank", "value": float(flow["closing_cash"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Cash and Bank Balances, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Opening includes pre-cutover counted cash/bank balances; period receipts and payments are "
        "submitted native movements only. Opening + receipts - payments = closing, per account and in total.")
    return columns, data, message, None, summary
