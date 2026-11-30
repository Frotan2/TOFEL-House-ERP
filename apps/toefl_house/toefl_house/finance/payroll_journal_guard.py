"""Native Journal Entry payroll liability guard.

Serialize cooperating native journals on the Payroll Entry row before any
GL mutation. Read the current locked ledger rather than a report snapshot.
No separate payroll ledger, no new payment command, no permission bypass.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import frappe

MAX_REFS = 200
MAX_ROWS = 5000


def _number(value):
    if isinstance(value, bool):
        raise frappe.ValidationError("Invalid payroll journal amount.")
    try:
        number = Decimal(str(value if value not in (None, "") else 0))
        if not number.is_finite() or number < 0:
            raise ValueError("invalid")
        return number
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise frappe.ValidationError("Invalid payroll journal amount.") from exc


def _identity(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 140:
        raise frappe.ValidationError("Missing native payroll reference identity.")
    return value


def _date(value):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError) as exc:
        raise frappe.ValidationError("Invalid payroll posting or service date.") from exc


def lock_and_validate_payroll_journal(doc, method=None):
    """Protect employee-linked payroll reductions on native submit.

    Lock credits as well as debits so competing Journal Entry accrual,
    settlement and cancellation use the same reference lock. Cancellation
    remains available for native recovery. This does not certify unlinked
    entries, other document types or unsupported accounting dimensions.
    """
    rows = [row for row in (doc.get("accounts") or [])
            if row.get("reference_type") == "Payroll Entry"]
    if not rows:
        return
    submitting = method == "validate" and doc.get("docstatus") == 1
    if submitting:
        refs = sorted({_identity(row.get("reference_name")) for row in rows})
    else:
        refs = sorted({_identity(row.get("reference_name")) for row in rows if row.get("reference_name")})
    if not refs:
        return
    if len(refs) > MAX_REFS:
        raise frappe.ValidationError("Payroll journal exceeds the qualified reference limit.")
    locked = frappe.db.sql(
        "select name,company,payroll_payable_account,docstatus,end_date "
        "from `tabPayroll Entry` where name in %s order by name for update",
        (tuple(refs),), as_dict=True)
    if method == "before_cancel":
        return
    if not submitting:
        return
    references = {row["name"]: row for row in locked}
    if set(references) != set(refs):
        raise frappe.ValidationError("Native payroll reference is unavailable.")
    company = _identity(doc.get("company"))
    posted = _date(doc.get("posting_date"))
    own_name = _identity(doc.get("name"))
    currency = frappe.db.get_value("Company", company, "default_currency")
    reductions = {}
    for row in rows:
        # Native non-employee aggregate payroll retains its existing HRMS
        # authority. Only individual employee-linked liabilities are covered.
        if row.get("party_type") != "Employee":
            continue
        debit = _number(row.get("debit"))
        credit = _number(row.get("credit"))
        if not debit:
            continue
        if credit:
            raise frappe.ValidationError("A payroll reduction cannot also be a credit.")
        employee = _identity(row.get("party"))
        account = _identity(row.get("account"))
        ref = row.get("reference_name")
        payroll = references[ref]
        if (payroll.get("company") != company or payroll.get("docstatus") != 1
                or payroll.get("payroll_payable_account") != account
                or _date(payroll.get("end_date")) > posted):
            raise frappe.ValidationError("Payroll reference, company, account or worked period does not match.")
        if (not currency or row.get("account_currency") != currency
                or _number(row.get("debit_in_account_currency")) != debit):
            raise frappe.ValidationError("Employee payroll reductions require verified base-currency amounts.")
        key = (ref, account, employee)
        reductions[key] = reductions.get(key, Decimal(0)) + debit
    for (ref, account, employee), requested in sorted(reductions.items()):
        # Locking read includes later postings, too. A backdated reduction
        # may not make the liability negative on any subsequent ledger date.
        ledger = frappe.db.sql(
            "select name,posting_date,debit,credit,account_currency "
            "from `tabGL Entry` where company=%s and account=%s "
            "and party_type='Employee' and party=%s "
            "and against_voucher_type='Payroll Entry' and against_voucher=%s "
            "and is_cancelled=0 and not (voucher_type='Journal Entry' and voucher_no=%s) "
            "order by posting_date,name limit 5001 for update",
            (company, account, employee, ref, own_name), as_dict=True)
        if len(ledger) > MAX_ROWS:
            raise frappe.ValidationError("Payroll ledger history exceeds the qualified safety limit.")
        per_day = {}
        for item in ledger:
            if item.get("account_currency") != currency:
                raise frappe.ValidationError("Mixed-currency payroll history needs reconciliation.")
            day = _date(item["posting_date"])
            dr, cr = _number(item["debit"]), _number(item["credit"])
            if dr and cr:
                raise frappe.ValidationError("Ambiguous native payroll ledger row.")
            per_day[day] = per_day.get(day, Decimal(0)) + cr - dr
        per_day[posted] = per_day.get(posted, Decimal(0)) - requested
        balance = Decimal(0)
        for day in sorted(per_day):
            balance += per_day[day]
            if balance < 0:
                raise frappe.ValidationError(
                    "Payroll settlement exceeds the available native employee liability. "
                    "Refresh the account and review any intervening postings.")
