"""Balance Sheet as of a date, including opening balances (native GL)."""
import frappe
from frappe.utils import today

from toefl_house.finance import financial_reports as core
from toefl_house.finance import shamsi
from toefl_house.finance.report_reads import (
    STATEMENT_ROLES, authorize, fetch_gl, floats, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, STATEMENT_ROLES)
    currency = require_company(company)
    as_of_raw = filters.get("as_of") or today()
    try:
        from datetime import date
        as_of = date.fromisoformat(str(as_of_raw)[:10])
    except ValueError as exc:
        raise frappe.ValidationError("Select a valid as-of date.") from exc
    if as_of.isoformat() > str(today()):
        raise frappe.ValidationError("A balance sheet cannot be dated in the future.")
    rows = fetch_gl(company, as_of, as_of)
    try:
        sheet = core.balance_sheet(rows, as_of)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    year, month, day = shamsi.gregorian_to_shamsi(as_of.isoformat())
    solar = f"{year:04d}-{month:02d}-{day:02d} Solar Hijri"
    columns = [
        {"label": "Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 260},
        {"label": "Type", "fieldname": "root_type", "width": 110},
        {"label": "Account Type", "fieldname": "account_type", "width": 130},
        {"label": "Balance", "fieldname": "balance", "fieldtype": "Currency", "options": "currency", "width": 170},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in sheet["lines"]:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    summary = [
        {"label": "Total Assets", "value": float(sheet["assets"]), "datatype": "Currency", "currency": currency},
        {"label": "Total Liabilities", "value": float(sheet["liabilities"]), "datatype": "Currency", "currency": currency},
        {"label": "Equity (incl. current profit)", "value": float(sheet["equity"]), "datatype": "Currency", "currency": currency},
        {"label": "Current period profit in equity", "value": float(sheet["current_profit"]), "datatype": "Currency", "currency": currency},
        {"label": "Difference (must be zero)", "value": float(sheet["difference"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Balance Sheet as of {as_of.isoformat()} ({solar}), {currency}. "
        "Includes pre-cutover opening balances (student arrears, salary and supplier payables, advances, "
        "cash/bank, inventory and assets) and Opening Balance Equity. Assets = Liabilities + Equity; "
        "the report refuses to print when the difference is not exactly zero.")
    return columns, data, message, None, summary
