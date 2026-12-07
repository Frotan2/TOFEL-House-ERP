"""Accounting evidence for an already submitted native payroll journal.

This is not proof that physical cash changed hands or that a bank cleared a
transfer. Never issue this projection for a draft, cancelled journal or
incomplete ledger read. No writes, no new serial or receipt ledger.
"""
from datetime import date
from decimal import Decimal

from toefl_house.finance.payroll_settlement_draft import _exact_money
from toefl_house.finance.shamsi import month_key


PAYROLL_ENTRY = "Payroll Entry"
OPENING_LINE = "TH Opening Line"


def _period_ref(period):
    """(reference_type, reference_name, payable_account, start, end) for a
    native Payroll Entry row or a posted TH Opening Line period row."""
    reference_type = period.get("reference_type") or PAYROLL_ENTRY
    reference_name = period.get("reference_name") or period.get("name")
    account = period.get("payroll_payable_account") or period.get("account")
    start = period.get("start_date") or period.get("worked_from") or period.get("period_from")
    end = period.get("end_date") or period.get("worked_to") or period.get("period_to")
    return reference_type, reference_name, account, start, end


def _identity(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing native document identity.")
    return value


def posted_receipt(header, ledger, periods, accounts, currency):
    company = _identity(header.get("company"))
    journal = _identity(header.get("name"))
    _identity(currency)
    day = date.fromisoformat(str(header.get("posting_date")))
    if header.get("docstatus") != 1 or header.get("voucher_type") not in ("Cash Entry", "Bank Entry"):
        raise ValueError("Select a submitted native Cash or Bank Journal Entry.")
    total = _exact_money(header.get("total_debit"))
    if not total or _exact_money(header.get("total_credit")) != total:
        raise ValueError("Native journal totals do not balance.")
    by_account = {}
    for account in accounts:
        key = _identity(account.get("name"))
        if key in by_account or account.get("company") != company or account.get("is_group") != 0:
            raise ValueError("Invalid native account scope.")
        if account.get("account_currency") != currency:
            raise ValueError("Only base-currency payroll vouchers are supported.")
        by_account[key] = account
    by_period = {}
    for period in periods:
        reference_type, key, period_account, start_raw, end_raw = _period_ref(period)
        key = _identity(key)
        if reference_type not in (PAYROLL_ENTRY, OPENING_LINE):
            raise ValueError("Unsupported payroll reference type in receipt.")
        if (reference_type, key) in by_period or period.get("company") != company or period.get("docstatus") != 1:
            raise ValueError("Invalid or cancelled payroll reference.")
        start = date.fromisoformat(str(start_raw))
        end = date.fromisoformat(str(end_raw))
        if end < start or end > day:
            raise ValueError("Invalid worked period in receipt.")
        by_period[(reference_type, key)] = (period, start, end, period_account)

    seen = set()
    employees = set()
    funding = set()
    payable_accounts = set()
    applied = {}
    credit = Decimal("0.00")
    for row in ledger:
        key = _identity(row.get("name"))
        if key in seen:
            raise ValueError("Duplicate native GL row.")
        seen.add(key)
        if (row.get("company") != company or row.get("voucher_type") != "Journal Entry"
                or row.get("voucher_no") != journal or row.get("is_cancelled") != 0
                or row.get("account_currency") != currency
                or str(row.get("posting_date")) != day.isoformat()):
            raise ValueError("Invalid journal ledger scope.")
        account = by_account.get(row.get("account"))
        if not account:
            raise ValueError("Missing authorized account.")
        dr, cr = _exact_money(row.get("debit")), _exact_money(row.get("credit"))
        if dr > 0 and cr == 0:
            ref = row.get("against_voucher")
            ref_type = row.get("against_voucher_type") or PAYROLL_ENTRY
            period = by_period.get((ref_type, ref))
            if (account.get("root_type") != "Liability" or account.get("account_type") != "Payable"
                    or row.get("party_type") != "Employee" or ref_type not in (PAYROLL_ENTRY, OPENING_LINE)
                    or not period or period[3] != account["name"]):
                raise ValueError("Unlinked or non-payroll debit.")
            employees.add(_identity(row.get("party")))
            payable_accounts.add(account["name"])
            applied[(ref_type, ref)] = applied.get((ref_type, ref), Decimal("0.00")) + dr
        elif cr > 0 and dr == 0:
            expected_type = "Cash" if header["voucher_type"] == "Cash Entry" else "Bank"
            if (account.get("root_type") != "Asset" or account.get("account_type") != expected_type
                    or row.get("party_type") or row.get("party") or row.get("against_voucher")
                    or row.get("against_voucher_type")):
                raise ValueError("Unexpected funding credit.")
            funding.add(account["name"])
            credit += cr
        else:
            raise ValueError("Unsupported GL leg.")
    if (len(employees) != 1 or len(funding) != 1 or len(payable_accounts) != 1
            or sum(applied.values(), Decimal("0.00")) != total or credit != total):
        raise ValueError("Native journal does not prove one employee's payroll settlement.")
    result = []
    for (reference_type, key), value in sorted(
            applied.items(), key=lambda item: (by_period[item[0]][2], item[0][0], item[0][1])):
        _period_row, start, end, _account = by_period[(reference_type, key)]
        first, last = month_key(start), month_key(end)
        result.append({"payroll_entry": key, "reference_type": reference_type,
                       "reference_name": key,
                       "source": "Opening balance" if reference_type == OPENING_LINE else "Payroll Entry",
                       "period": first if first == last else first + " / " + last,
                       "worked_from": start.isoformat(), "worked_to": end.isoformat(), "amount": value})
    return {"journal": journal, "company": company, "employee": next(iter(employees)),
            "payable": next(iter(payable_accounts)), "paid_from": next(iter(funding)),
            "posting_date": day.isoformat(), "currency": currency, "total": total,
            "reference": header.get("cheque_no") or "", "allocations": result}
