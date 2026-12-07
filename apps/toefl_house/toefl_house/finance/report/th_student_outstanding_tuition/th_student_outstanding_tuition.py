"""Student Outstanding Tuition: opening arrears + billed - collected = closing."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance.report_reads import (
    OPERATIONAL_ROLES, authorize, date_range, fetch_fees, fetch_gl, floats, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    start, end, _period = date_range(filters)
    rows = fetch_gl(company, start, end)
    fees = fetch_fees(company, start, end)
    student = (filters.get("student") or "").strip() or None
    try:
        report = core.student_tuition_rollforward(rows, fees, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    if student:
        report = [row for row in report if row["student"] == student]
    columns = [
        {"label": "Student", "fieldname": "student", "fieldtype": "Link", "options": "Student", "width": 170},
        {"label": "Opening Outstanding", "fieldname": "opening_outstanding", "fieldtype": "Currency", "options": "currency", "width": 160},
        {"label": "Billed in Period (Fees)", "fieldname": "billed_in_period", "fieldtype": "Currency", "options": "currency", "width": 165},
        {"label": "Other Debits", "fieldname": "other_debits", "fieldtype": "Currency", "options": "currency", "width": 130},
        {"label": "Collected in Period", "fieldname": "collected_in_period", "fieldtype": "Currency", "options": "currency", "width": 160},
        {"label": "Closing Outstanding", "fieldname": "closing_outstanding", "fieldtype": "Currency", "options": "currency", "width": 165},
        {"label": "Receivable Accounts", "fieldname": "accounts", "width": 200},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in report:
        item = floats(row)
        item["currency"] = currency
        data.append(item)
    def total(field):
        return float(sum((row[field] for row in report), core.ZERO))
    summary = [
        {"label": "Opening outstanding", "value": total("opening_outstanding"), "datatype": "Currency", "currency": currency},
        {"label": "Billed in period", "value": total("billed_in_period"), "datatype": "Currency", "currency": currency},
        {"label": "Collected in period", "value": total("collected_in_period"), "datatype": "Currency", "currency": currency},
        {"label": "Closing outstanding", "value": total("closing_outstanding"), "datatype": "Currency", "currency": currency},
    ]
    message = (
        f"TOEFL House Student Outstanding Tuition, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Opening outstanding is tuition arrears brought in at cutover plus earlier live Fees balances; "
        "collected includes native Fees allocations and opening-arrears settlement journals alike. "
        "Closing ties exactly to the native student receivable GL. Historical collections before "
        "cutover are already netted in the opening figure and never counted as period receipts.")
    return columns, data, message, None, summary
