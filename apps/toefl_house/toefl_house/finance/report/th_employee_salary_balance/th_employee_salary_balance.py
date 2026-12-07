"""Teacher and Employee Salary Balance: opening arrears + native payroll.

Historical (pre-cutover) salary arrears reference posted TH Opening
Lines; live salary references submitted Payroll Entries. Both settle
oldest worked month first through the same native payable account.
"""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance import shamsi
from toefl_house.finance.report_reads import (
    OPERATIONAL_ROLES, authorize, date_range, fetch_gl, fetch_payroll_periods, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    employee = (filters.get("employee") or "").strip()
    if not employee or len(employee) > 140:
        raise frappe.ValidationError("Select the employee whose salary balance is required.")
    account = (filters.get("account") or "").strip() or None
    start, end, _period = date_range(filters)
    rows = fetch_gl(company, start, end, party_type="Employee", party=employee, account=account)
    periods = fetch_payroll_periods(company, account=account)
    try:
        report = core.salary_rollforward(rows, periods, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    report = [row for row in report if employee in (row.get("employee") or "")]
    columns = [
        {"label": "Reference", "fieldname": "reference_name", "width": 190},
        {"label": "Source", "fieldname": "source", "width": 150},
        {"label": "Worked Period (Solar Hijri)", "fieldname": "worked_period", "width": 190},
        {"label": "Worked From", "fieldname": "worked_from", "fieldtype": "Date", "width": 110},
        {"label": "Worked To", "fieldname": "worked_to", "fieldtype": "Date", "width": 110},
        {"label": "Opening Outstanding", "fieldname": "opening_outstanding", "fieldtype": "Currency", "options": "currency", "width": 160},
        {"label": "Earned in Period", "fieldname": "earned_in_period", "fieldtype": "Currency", "options": "currency", "width": 145},
        {"label": "Settled in Period", "fieldname": "settled_in_period", "fieldtype": "Currency", "options": "currency", "width": 145},
        {"label": "Closing Outstanding", "fieldname": "closing_outstanding", "fieldtype": "Currency", "options": "currency", "width": 165},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    data = []
    for row in report:
        try:
            first = shamsi.month_key(row["worked_from"])
            last = shamsi.month_key(row["worked_to"])
            worked = first if first == last else f"{first} / {last}"
        except ValueError:
            worked = f"{row['worked_from']} to {row['worked_to']}"
        data.append({
            "reference_name": row["reference_name"],
            "source": "Opening balance" if row["reference_type"] == "TH Opening Line" else "Payroll Entry",
            "worked_period": worked, "worked_from": row["worked_from"], "worked_to": row["worked_to"],
            "opening_outstanding": float(row["opening_outstanding"]),
            "earned_in_period": float(row["earned_in_period"]),
            "settled_in_period": float(row["settled_in_period"]),
            "closing_outstanding": float(row["closing_outstanding"]), "currency": currency,
        })
    closing_total = float(sum((row["closing_outstanding"] for row in report), core.ZERO))
    summary = [{"label": "Total salary outstanding", "value": closing_total,
                "datatype": "Currency", "currency": currency}]
    message = (
        f"TOEFL House Employee Salary Balance for {employee}, {start.isoformat()} to {end.isoformat()} ({currency}). "
        "Opening balances are pre-cutover arrears from the Opening Entry journal (gross earned minus "
        "historically paid, as migrated); live rows are submitted Payroll Entries. Settled means native "
        "payable reductions (settlement journals), oldest worked month first. Historical partial "
        "payments before cutover are already netted in the opening figure.")
    return columns, data, message, None, summary
