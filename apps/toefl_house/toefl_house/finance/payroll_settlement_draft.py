"""Prepare a balanced native payroll journal, not a posting authorization.

No database access or financial mutation. A future command must re-read and
lock native liabilities and payment accounts, independently validate cash
coverage, approvals and date restrictions, and submit through native HRMS/
ERPNext. This initial builder supports a single verified accounting dimension
tuple (company cost center, no project or custom dimensions) only.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from toefl_house.finance.payroll_balance import (
    OPENING_LINE,
    PAYROLL_ENTRY,
    propose_settlement,
    reconcile_payroll,
)


def _identity(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 140:
        raise ValueError(f"Select a valid {label}.")
    return value


def _exact_money(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Invalid settlement amount.")
    try:
        number = Decimal(str(value))
        if (not number.is_finite() or number < 0
                or number != number.quantize(Decimal("0.01"))):
            raise ValueError("Settlement requires nonnegative exact two-decimal currency.")
        return number.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Invalid settlement amount.") from exc


def build_settlement_draft(*, employee, company, currency, payable, source,
                           cost_center, posting_date, payment, periods, ledger,
                           custom_dimensions, reference=None):
    """Return an unsaved journal payload and exact allocation.

    All account/period/ledger/center facts and configured dimensions must come
    from a complete, authorized native read, not from the browser. Caller
    must use the current posting date and independently recheck it at write.
    """
    for value, label in ((employee, "employee"), (company, "company"),
                         (currency, "currency"), (cost_center, "cost center")):
        _identity(value, label)
    if custom_dimensions != []:
        raise ValueError("Custom accounting dimensions require a qualified allocation workflow.")
    posted = date.fromisoformat(str(posting_date)).isoformat()
    total = _exact_money(payment)
    if total <= 0:
        raise ValueError("Settlement amount must be positive.")
    payable_name = _identity(payable.get("name"), "payable account")
    source_name = _identity(source.get("name"), "paying account")
    if payable_name == source_name:
        raise ValueError("Payable and funding accounts must differ.")
    for account in (payable, source):
        if (account.get("company") != company or account.get("is_group") != 0
                or account.get("disabled") != 0 or account.get("account_currency") != currency):
            raise ValueError("Both accounts must be active leaf accounts in the same company and currency.")
    if payable.get("root_type") != "Liability" or payable.get("account_type") != "Payable":
        raise ValueError("Select the native payroll payable liability.")
    if (source.get("root_type") != "Asset" or source.get("account_type") not in ("Cash", "Bank")
            or source.get("reception_counter") is not False):
        raise ValueError("Use a verified non-reception Cash or Bank account.")
    if reference is not None:
        reference = _identity(reference, "payment reference")
    if source["account_type"] == "Bank" and not reference:
        raise ValueError("A bank settlement requires a transfer reference.")
    # The supported first release never drops a dimension, changes finance
    # books, or guesses which of several cost centers owns a payable.
    for row in ledger:
        if (row.get("cost_center") != cost_center or row.get("project") not in (None, "")
                or row.get("finance_book") not in (None, "")):
            raise ValueError("Mixed or missing accounting dimensions require manual native reconciliation.")
        _exact_money(row.get("debit"))
        _exact_money(row.get("credit"))
    rows = reconcile_payroll(employee, company, payable_name, currency,
                             posted, periods, ledger)
    plan = propose_settlement(rows, total)
    legs = []
    for item in plan:
        value = item["proposed"]
        if not value:
            continue
        reference_type = item.get("reference_type") or PAYROLL_ENTRY
        if reference_type not in (PAYROLL_ENTRY, OPENING_LINE):
            raise ValueError("Unsupported payroll settlement reference.")
        legs.append({
            "account": payable_name, "party_type": "Employee", "party": employee,
            "reference_type": reference_type, "reference_name": item["reference_name"],
            "debit_in_account_currency": float(value), "credit_in_account_currency": 0,
            "cost_center": cost_center, "exchange_rate": 1,
        })
    if sum((_exact_money(x["debit_in_account_currency"]) for x in legs),
           Decimal("0.00")) != total:
        raise ValueError("Proposed journal debit does not reconcile.")
    legs.append({
        "account": source_name, "credit_in_account_currency": float(total),
        "debit_in_account_currency": 0, "cost_center": cost_center, "exchange_rate": 1,
    })
    payload = {
        "doctype": "Journal Entry", "company": company, "posting_date": posted,
        "voucher_type": "Cash Entry" if source["account_type"] == "Cash" else "Bank Entry",
        "party_not_required": 0, "multi_currency": 0, "docstatus": 0,
        "user_remark": "Employee payroll settlement proposal",
        "accounts": legs,
    }
    if reference:
        payload.update(cheque_no=reference, cheque_date=posted)
    return {"journal": payload, "allocation": plan, "total": total,
            "status": "Unsaved proposal - not a payment"}
