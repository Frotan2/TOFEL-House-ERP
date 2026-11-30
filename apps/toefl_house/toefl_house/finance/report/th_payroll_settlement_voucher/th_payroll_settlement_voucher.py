"""Read-only, print-ready evidence of a posted native payroll settlement."""
import frappe

from toefl_house.finance.payroll_receipt import posted_receipt
from toefl_house.finance.report.th_employee_payroll_balance.th_employee_payroll_balance import (
    _authorize, _one, _rows,
)


def execute(filters=None):
    filters = filters or {}
    company, journal = filters.get("company"), filters.get("journal")
    if not all(isinstance(value, str) and value.strip() and len(value) <= 140
               for value in (company, journal)):
        raise frappe.ValidationError("Select the company and submitted payroll journal.")
    _authorize(company)
    currency = _one("Company", ["name", "default_currency"], company).get("default_currency")
    header = _one("Journal Entry", ["name", "company", "posting_date", "docstatus",
                                    "voucher_type", "total_debit", "total_credit", "cheque_no"], journal)
    if header.get("company") != company:
        raise frappe.PermissionError("Journal outside selected company.")
    if header.get("docstatus") != 1:
        raise frappe.ValidationError("A draft or cancelled journal cannot produce a settlement voucher.")
    ledger = _rows("GL Entry", [
        "name", "company", "posting_date", "voucher_type", "voucher_no", "account",
        "account_currency", "party_type", "party", "against_voucher_type", "against_voucher",
        "debit", "credit", "is_cancelled",
    ], {"company": company, "voucher_type": "Journal Entry", "voucher_no": journal,
        "is_cancelled": 0}, limit=1000)
    accounts = sorted({row["account"] for row in ledger if row.get("account")})
    periods = sorted({row["against_voucher"] for row in ledger
                      if row.get("against_voucher_type") == "Payroll Entry" and row.get("against_voucher")})
    account_rows = _rows("Account", ["name", "company", "root_type", "account_type",
                                    "account_currency", "is_group"],
                         {"name": ["in", accounts], "company": company}) if accounts else []
    period_rows = _rows("Payroll Entry", ["name", "company", "docstatus", "start_date", "end_date",
                                          "payroll_payable_account"],
                        {"name": ["in", periods], "company": company}) if periods else []
    try:
        facts = posted_receipt(header, ledger, period_rows, account_rows, currency)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    employee = _one("Employee", ["name", "company", "employee_name"], facts["employee"])
    if employee.get("company") != company:
        raise frappe.PermissionError("Employee outside selected company.")
    columns = [
        {"label": "Journal", "fieldname": "journal", "fieldtype": "Link", "options": "Journal Entry", "width": 180},
        {"label": "Payment date", "fieldname": "posting_date", "fieldtype": "Date", "width": 110},
        {"label": "Employee", "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 140},
        {"label": "Employee name", "fieldname": "employee_name", "width": 180},
        {"label": "Payroll Entry", "fieldname": "payroll_entry", "fieldtype": "Link",
         "options": "Payroll Entry", "width": 180},
        {"label": "Worked period", "fieldname": "period", "width": 150},
        {"label": "Paid from", "fieldname": "paid_from", "fieldtype": "Link", "options": "Account", "width": 180},
        {"label": "Applied amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Currency", "fieldname": "currency", "width": 85},
        {"label": "Payment reference", "fieldname": "reference", "width": 160},
    ]
    rows = []
    for allocation in facts["allocations"]:
        rows.append(dict(allocation, amount=float(allocation["amount"]), journal=journal,
                         posting_date=facts["posting_date"], employee=employee["name"],
                         employee_name=employee.get("employee_name") or employee["name"],
                         paid_from=facts["paid_from"], currency=currency, reference=facts["reference"]))
    summary = [{"label": "Total posted settlement", "value": float(facts["total"]),
                "datatype": "Currency", "currency": currency}]
    message = ("Current submitted native accounting evidence. Use the original Journal Entry number "
               "for all reprints. No independent receipt serial or new payment is created. "
               "Not evidence of physical cash delivery or bank clearance; cancelled journals are refused.")
    return columns, rows, message, None, summary
