"""Income and Expense Report by account for a period (opening excluded)."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import (
    OPERATIONAL_ROLES, authorize, date_range, fetch_gl, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(filters)
    rows = fetch_gl(company, start, end)
    try:
        pnl = core.profit_and_loss(rows, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 260},
        {"label": "Kind", "fieldname": "root_type", "width": 110},
        {"label": "Debits", "fieldname": "debit", "fieldtype": "Currency", "options": "currency", "width": 145},
        {"label": "Credits", "fieldname": "credit", "fieldtype": "Currency", "options": "currency", "width": 145},
        {"label": "Amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 155},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in pnl["income_lines"] + pnl["expense_lines"]:
        data.append({
            "account": row["account"], "root_type": row["root_type"],
            "debit": float(row["debit"]), "credit": float(row["credit"]),
            "amount": float(row["amount"]), "currency": currency,
        })
    summary = [
        {"label": "Total income", "value": float(pnl["income"]), "datatype": "Currency", "currency": currency},
        {"label": "Total expense", "value": float(pnl["expense"]), "datatype": "Currency", "currency": currency},
        {"label": "Net (income - expense)", "value": float(pnl["profit"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Income and Expense, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Posted accruals only: opening balances, cash collections of old arrears and payments of old "
        "liabilities never appear here. Amount for Income is credits minus debits; for Expense, debits minus credits.")
    return columns, data, message, None, summary
