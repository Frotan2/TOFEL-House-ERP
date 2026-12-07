"""Read-only employee payroll payable reconciliation over native GL.

This is not a payroll calculation or posting command. Amounts come from
submitted native accounting entries. Debits are settlements/reductions,
not necessarily cash payments. No second ledger.

Historical opening liabilities (salary earned before the ERP cutover) are
supported WITHOUT fabricating Payroll Entries: an opening run is a
``TH Opening Line`` of a posted Opening Entry journal whose worked period
and employee/account were validated at migration. Opening credits and
post-cutover settlement debits reference the opening line in the GL
(``against_voucher_type = "TH Opening Line"``), exactly as native payroll
movements reference a Payroll Entry. Both kinds of run reconcile and
settle oldest-first through the same code path; a run is always keyed by
``(reference_type, reference_name)`` internally, with ``payroll_entry``
kept as the reference name for backward compatibility.
"""
from datetime import date
from decimal import Decimal

from toefl_house.finance.period_reporting import amount
from toefl_house.finance.shamsi import month_key

PAYROLL_ENTRY = "Payroll Entry"
OPENING_LINE = "TH Opening Line"
REFERENCE_TYPES = (PAYROLL_ENTRY, OPENING_LINE)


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


def normalize_period(row):
    """Normalize a Payroll Entry row or an opening-line period row.

    Accepted shapes (opening fields fall back to native names):
    ``{name|reference_name, reference_type?, company,
    payroll_payable_account|account, start_date|worked_from,
    end_date|worked_to, docstatus}``. ``reference_type`` defaults to
    Payroll Entry, preserving every pre-migration caller's contract.
    """
    reference_type = row.get("reference_type") or PAYROLL_ENTRY
    if reference_type not in REFERENCE_TYPES:
        raise ValueError("Unsupported payroll reference type")
    reference_name = row.get("reference_name") or row.get("name")
    account = row.get("payroll_payable_account") or row.get("account")
    start = row.get("start_date") or row.get("worked_from") or row.get("period_from")
    end = row.get("end_date") or row.get("worked_to") or row.get("period_to")
    return reference_type, reference_name, account, start, end


def reconcile_payroll(employee, company, account, currency, as_of, periods, ledger):
    """Summarize one employee/account/currency from complete supplied GL rows.

    The caller must obtain the full authorized slice from the native system;
    no claim of global completeness or permission is made by this function.
    Every GL row must reference a supplied run: a submitted Payroll Entry
    or a posted TH Opening Line. Unlinked movements are refused.
    """
    for value in (employee, company, account, currency):
        _key(value)
    cutoff = _date(as_of)
    zero = Decimal("0.00")
    runs = {}
    for row in periods:
        reference_type, reference_name, period_account, start_raw, end_raw = normalize_period(row)
        key = _key(reference_name)
        run_key = (reference_type, key)
        if run_key in runs or row.get("company") != company or period_account != account:
            raise ValueError("Duplicate or mismatched native payroll reference")
        if row.get("docstatus") != 1:
            raise ValueError("Payroll reference is not submitted")
        start, end = _date(start_raw), _date(end_raw)
        if end < start or end > cutoff:
            raise ValueError("Invalid or future worked period")
        runs[run_key] = {
            "payroll_entry": key, "reference_type": reference_type, "reference_name": key,
            "worked_from": start.isoformat(),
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
        ref_type = row.get("against_voucher_type") or PAYROLL_ENTRY
        if ref_type not in REFERENCE_TYPES or (ref_type, ref) not in runs:
            raise ValueError("Unlinked payroll ledger movement; reconcile before using this view")
        voucher = _key(row.get("voucher_no"))
        dtype = _key(row.get("voucher_type"))
        debit, credit = _money(row.get("debit")), _money(row.get("credit"))
        if debit and credit:
            raise ValueError("Ambiguous debit and credit in one GL row")
        run = runs[(ref_type, ref)]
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
    return sorted(out, key=lambda r: (r["worked_to"], r["worked_from"],
                                      r["reference_type"], r["reference_name"]))


def propose_settlement(rows, payment):
    """Allocate oldest worked period first; no posting or advance creation.

    Opening arrears and native Payroll Entry liabilities compete in true
    worked-date order, so the oldest salary month is always settled
    first whichever system recorded it.
    """
    remaining = _money(payment)
    if remaining <= 0:
        raise ValueError("Proposed amount must be positive")
    seen = set()
    ordered = []
    for row in rows:
        reference_type = row.get("reference_type") or PAYROLL_ENTRY
        key = _key(row.get("reference_name") or row.get("payroll_entry"))
        if (reference_type, key) in seen:
            raise ValueError("Duplicate payable reference")
        seen.add((reference_type, key))
        start, end = _date(row.get("worked_from")), _date(row.get("worked_to"))
        if end < start:
            raise ValueError("Invalid worked period")
        owed = _money(row.get("outstanding"))
        ordered.append((end, start, reference_type, key, owed))
    if remaining > sum((r[4] for r in ordered), Decimal("0.00")):
        raise ValueError("Proposed payment exceeds reconciled liabilities")
    result = []
    for _end, _start, reference_type, key, owed in sorted(ordered):
        allocated = min(owed, remaining)
        result.append({"payroll_entry": key, "reference_type": reference_type,
                       "reference_name": key, "proposed": allocated,
                       "remaining_after_proposal": owed - allocated})
        remaining -= allocated
    return result
