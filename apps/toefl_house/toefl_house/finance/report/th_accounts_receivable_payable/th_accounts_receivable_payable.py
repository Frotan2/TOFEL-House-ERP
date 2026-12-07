"""Accounts Receivable and Payable: party roll-forwards incl. opening."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import (
    STATEMENT_ROLES, authorize, date_range, fetch_gl, floats, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, STATEMENT_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(filters)
    party_type = (filters.get("party_type") or "").strip() or None
    rows = fetch_gl(company, start, end)
    try:
        report = core.party_rollforward(rows, start, end, party_type=party_type)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Party Type", "fieldname": "party_type", "width": 120},
        {"label": "Party", "fieldname": "party", "width": 190},
        {"label": "Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 220},
        {"label": "Kind", "fieldname": "account_type", "width": 110},
        {"label": "Opening Balance", "fieldname": "opening", "fieldtype": "Currency", "options": "currency", "width": 150},
        {"label": "Period Debits", "fieldname": "period_debit", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Period Credits", "fieldname": "period_credit", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Closing Balance", "fieldname": "closing", "fieldtype": "Currency", "options": "currency", "width": 155},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in report:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    receivables = sum((row["closing"] for row in report if row["account_type"] == "Receivable"), core.ZERO)
    payables = sum((row["closing"] for row in report if row["account_type"] == "Payable"), core.ZERO)
    summary = [
        {"label": "Total receivables (closing)", "value": float(receivables), "datatype": "Currency", "currency": currency},
        {"label": "Total payables (closing)", "value": float(payables), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Accounts Receivable and Payable, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Opening balances include pre-cutover migrated receivables, student arrears, salary and supplier "
        "payables; period movement is live native activity only. Opening + movement = closing per party.")
    return columns, data, message, None, summary
