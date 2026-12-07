"""Cash Flow Statement (direct method) reconciling opening to closing cash."""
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
    rows = fetch_gl(company, start, end)
    try:
        flow = core.cash_flow(rows, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Voucher Type", "fieldname": "voucher_type", "width": 170},
        {"label": "Voucher No", "fieldname": "voucher_no", "width": 190},
        {"label": "Class", "fieldname": "class", "width": 130},
        {"label": "Cash Amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 170},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in flow["lines"]:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    summary = [
        {"label": "Opening cash and bank", "value": float(flow["opening_cash"]), "datatype": "Currency", "currency": currency},
        {"label": "Operating activities", "value": float(flow["operating"]), "datatype": "Currency", "currency": currency},
        {"label": "Investing activities", "value": float(flow["investing"]), "datatype": "Currency", "currency": currency},
        {"label": "Financing activities", "value": float(flow["financing"]), "datatype": "Currency", "currency": currency},
        {"label": "Net cash flow", "value": float(flow["net_flow"]), "datatype": "Currency", "currency": currency},
        {"label": "Closing cash and bank", "value": float(flow["closing_cash"]), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Cash Flow Statement, {start.isoformat()} to {end.isoformat()} ({currency}), direct method. "
        "Opening cash includes counted pre-cutover balances and is never itself a flow. Collecting old "
        "tuition arrears and paying old salary/supplier arrears after cutover are operating flows of "
        "the settlement period (cash moved then), while the obligations themselves were opening balances. "
        "Opening + net flow = closing, exactly.")
    return columns, data, message, None, summary
