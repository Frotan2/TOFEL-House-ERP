"""Read-only employee payroll payable reconciliation over native GL.

This is not a payroll calculation or posting command. Amounts come from
submitted native accounting entries linked to a Payroll Entry. Debits are
settlements/reductions, not necessarily cash payments. No second ledger.
"""
from datetime import date
from decimal import Decimal

from toefl_house.finance.period_reporting import amount
from toefl_house.finance.shamsi import month_key


def _key(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing native identity")
    return value


def _date(value):
    return date.fromisoformat(str(value))


def _money(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Missing or invalid native amount")
    value = amount(value)
    if value < 0:
        raise ValueError("Negative native amount requires separate reconciliation")
    return value


def reconcile_payroll(employee, company, account, currency, as_of, periods, ledger):
    """Summarize one employee/account/currency from complete supplied GL rows.

    The caller must obtain the full authorized slice from the native system;
    no claim of global completeness or permission is made by this function.
    Opening liabilities without a native Payroll Entry reference are refused.
    """
    for value in (employee, company, account, currency):
        _key(value)
    cutoff = _date(as_of)
    zero = Decimal("0.00")
    runs = {}
    for row in periods:
        key = _key(row.get("name"))
        if key in runs or row.get("company") != company or row.get("payroll_payable_account") != account:
            raise ValueError("Duplicate or mismatched native Payroll Entry")
        if row.get("docstatus") != 1:
            raise ValueError("Payroll reference is not submitted")
        start, end = _date(row.get("start_date")), _date(row.get("end_date"))
        if end < start or end > cutoff:
            raise ValueError("Invalid or future worked period")
        runs[key] = {
            "payroll_entry": key, "worked_from": start.isoformat(),
            "worked_to": end.isoformat(), "worked_period": (
                month_key(start) if month_key(start) == month_key(end)
                else month_key(start) + " / " + month_key(end)),
            "credit": zero, "debit": zero, "documents": set(), "events": [],
        }
    seen = set()
    for row in ledger:
        if row.get("is_cancelled") != 0:
            raise ValueError("Cancelled or unverified native GL row")
        key = _key(row.get("name"))
        if key in seen:
            raise ValueError("Duplicate native GL row")
        seen.add(key)
        if (row.get("company") != company or row.get("party_type") != "Employee"
                or row.get("party") != employee or row.get("account") != account
                or row.get("account_currency") != currency):
            raise ValueError("Native GL row outside selected scope")
        posted = _date(row.get("posting_date"))
        if posted > cutoff:
            raise ValueError("Future GL row in as-of statement")
        ref = row.get("against_voucher")
        if row.get("against_voucher_type") != "Payroll Entry" or ref not in runs:
            raise ValueError("Unlinked payroll ledger movement; reconcile before using this view")
        voucher = _key(row.get("voucher_no"))
        dtype = _key(row.get("voucher_type"))
        debit, credit = _money(row.get("debit")), _money(row.get("credit"))
        if debit and credit:
            raise ValueError("Ambiguous debit and credit in one GL row")
        run = runs[ref]
        run["credit"] += credit
        run["debit"] += debit
        run["documents"].add((dtype, voucher))
        run["events"].append((posted, debit, credit))
    out = []
    for run in runs.values():
        if not run["events"]:
            continue
        outstanding = run["credit"] - run["debit"]
        if outstanding < 0:
            raise ValueError("Negative payroll payable; reconcile before proposing settlement")
        # Net by posting day; no invented ordering within the same day.
        by_day = {}
        for posted, debit, credit in run.pop("events"):
            by_day[posted] = by_day.get(posted, zero) + credit - debit
        balance = zero
        for posted in sorted(by_day):
            balance += by_day[posted]
            if balance < 0:
                raise ValueError("Settlement precedes available liability; reconcile native history")
        run["outstanding"] = outstanding
        run["documents"] = sorted(run["documents"])
        out.append(run)
    return sorted(out, key=lambda r: (r["worked_to"], r["worked_from"], r["payroll_entry"]))


def propose_settlement(rows, payment):
    """Allocate oldest worked period first; no posting or advance creation."""
    remaining = _money(payment)
    if remaining <= 0:
        raise ValueError("Proposed amount must be positive")
    seen = set()
    ordered = []
    for row in rows:
        key = _key(row.get("payroll_entry"))
        if key in seen:
            raise ValueError("Duplicate payable reference")
        seen.add(key)
        start, end = _date(row.get("worked_from")), _date(row.get("worked_to"))
        if end < start:
            raise ValueError("Invalid worked period")
        owed = _money(row.get("outstanding"))
        ordered.append((end, start, key, owed))
    if remaining > sum((r[3] for r in ordered), Decimal("0.00")):
        raise ValueError("Proposed payment exceeds reconciled liabilities")
    result = []
    for _end, _start, key, owed in sorted(ordered):
        allocated = min(owed, remaining)
        result.append({"payroll_entry": key, "proposed": allocated,
                       "remaining_after_proposal": owed - allocated})
        remaining -= allocated
    return result
