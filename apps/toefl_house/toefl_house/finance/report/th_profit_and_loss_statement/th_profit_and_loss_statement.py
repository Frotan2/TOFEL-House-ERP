"""Profit and Loss Statement for a period (native GL, opening excluded)."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import (
    STATEMENT_ROLES, authorize, date_range, fetch_gl, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, STATEMENT_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(filters)
    rows = fetch_gl(company, start, end)
    try:
        pnl = core.profit_and_loss(rows, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Account", "fieldname": "account", "width": 280},
        {"label": "Section", "fieldname": "section", "width": 130},
        {"label": "Amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 170},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in pnl["income_lines"]:
        data.append({"account": row["account"], "section": "Income",
                     "amount": float(row["amount"]), "currency": currency})
    data.append({"account": "Total Income", "section": "Income",
                 "amount": float(pnl["income"]), "currency": currency})
    for row in pnl["expense_lines"]:
        data.append({"account": row["account"], "section": "Expense",
                     "amount": float(row["amount"]), "currency": currency})
    data.append({"account": "Total Expense", "section": "Expense",
                 "amount": float(pnl["expense"]), "currency": currency})
    data.append({"account": "Profit / Loss for the Period", "section": "Result",
                 "amount": float(pnl["profit"]), "currency": currency})
    summary = [
        {"label": "Income", "value": float(pnl["income"]), "datatype": "Currency", "currency": currency},
        {"label": "Expense", "value": float(pnl["expense"]), "datatype": "Currency", "currency": currency},
        {"label": "Profit / Loss", "value": float(pnl["profit"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Profit and Loss Statement, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Opening Entry rows are excluded by construction: migrated tuition arrears are not income, "
        "migrated salary/supplier arrears are not expense, and collecting or paying them after cutover "
        "moves receivables/payables and cash only. Profit = income - expense for the period.")
    return columns, data, message, None, summary
