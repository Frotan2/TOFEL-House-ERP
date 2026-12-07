"""Opening balances and historical obligations: pure validation and journals.

The TOEFL House is an existing institution adopting this ERP at a cutover
date, not a new business with zero obligations. This module is the pure
core of the Opening Balance and Migration Center: it validates historical
lines (students, salaries, cash, debts, advances, inventory, assets),
builds ONE balanced native ``Journal Entry`` with voucher type
``Opening Entry`` against a configured Opening Balance Equity account,
allocates post-cutover settlements oldest-first, and derives remaining
balances from the native ledger. It writes nothing and imports no frappe:
the guarded commands in ``toefl_house.finance.opening`` supply account and
party facts from the native masters and submit the journal.

Integrity rules enforced here:

* Opening lines may only touch balance-sheet accounts. Income and Expense
  roots are refused outright, so an opening balance can never become new
  revenue or a new expense. The balancing counterpart is always the
  configured Equity account (retained earnings / opening balance equity).
* Every historical date is strictly before the cutover date. The journal
  itself posts on the day before cutover, so no historical amount is
  counted as a current-period transaction, receipt or payment.
* Only the NET outstanding amount posts. The gross historical amount and
  the historically already-paid portion are preserved on the line for
  audit, but the already-paid cash left before cutover and is already
  reflected in the opening cash/bank lines; posting it again would invent
  a transaction.
* Duplicate lines (same category, party, account and period/reference)
  are refused, within a batch here and across posted batches by the
  command layer.
* Settlement allocation is oldest-period-first (FIFO) and never exceeds
  the reconciled outstanding; the remainder carries forward automatically
  because remaining balances are always re-derived from the GL.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_LINES = 2000
MAX_IMPORT_ROWS = 5000

# category -> (label, side, party_type or allowed tuple or "", account rule)
# side: "debit" means the outstanding amount debits the line account,
# "credit" means it credits the line account. The equity plug takes the
# opposite side so the journal always balances exactly.
CATEGORIES = {
    "STUDENT_TUITION_OUTSTANDING": ("Student tuition outstanding", "debit", "Student",
                                    {"root_type": "Asset", "account_type": "Receivable"}),
    "STUDENT_ADVANCE": ("Student advance (tuition paid ahead)", "credit", "Student",
                        {"root_type": "Liability", "account_type": None}),
    "SALARY_PAYABLE": ("Salary earned but unpaid", "credit", "Employee",
                       {"root_type": "Liability", "account_type": "Payable"}),
    "EMPLOYEE_ADVANCE": ("Employee advance", "debit", "Employee",
                         {"root_type": "Asset", "account_type": None}),
    "CASH_BALANCE": ("Opening cash balance", "debit", "",
                     {"root_type": "Asset", "account_type": "Cash"}),
    "BANK_BALANCE": ("Opening bank balance", "debit", "",
                     {"root_type": "Asset", "account_type": "Bank"}),
    "SUPPLIER_PAYABLE": ("Supplier payable", "credit", "Supplier",
                         {"root_type": "Liability", "account_type": "Payable"}),
    "OTHER_RECEIVABLE": ("Other receivable", "debit", ("Customer", "Supplier"),
                         {"root_type": "Asset", "account_type": "Receivable"}),
    "PREPAID_EXPENSE": ("Prepaid expense", "debit", ("", "Supplier"),
                        {"root_type": "Asset", "account_type": None}),
    "UNPAID_EXPENSE": ("Unpaid expense", "credit", ("", "Supplier"),
                       {"root_type": "Liability", "account_type": "Payable"}),
    "INVENTORY": ("Opening book inventory", "debit", "",
                  {"root_type": "Asset", "account_type": "Stock"}),
    "FIXED_ASSET": ("Fixed asset", "debit", "",
                    {"root_type": "Asset", "account_type": None}),
    "OTHER_ASSET": ("Other asset", "debit", ("", "Supplier", "Customer"),
                    {"root_type": "Asset", "account_type": None}),
    "OTHER_LIABILITY": ("Other liability / existing debt", "credit", ("", "Supplier", "Customer"),
                        {"root_type": "Liability", "account_type": None}),
}

# Categories whose outstanding balance is a receivable-style claim settled
# by collecting cash (debit cash, credit the line account), and payable
# style obligations settled by paying cash (debit the line account).
SETTLEMENT_KIND = {
    "STUDENT_TUITION_OUTSTANDING": "collect",
    "OTHER_RECEIVABLE": "collect",
    "SALARY_PAYABLE": "pay",
    "SUPPLIER_PAYABLE": "pay",
    "UNPAID_EXPENSE": "pay",
    "OTHER_LIABILITY": "pay",
    "STUDENT_ADVANCE": "apply_advance",
    "EMPLOYEE_ADVANCE": "recover_advance",
}

TEMPLATE_HEADERS = [
    "Category", "Party Type", "Party", "Account", "Period From", "Period To",
    "Due Date", "Gross Amount", "Already Paid", "Historical Payment Date",
    "Reference", "Item Code", "Warehouse", "Quantity", "Rate", "Notes",
]

_HEADER_ALIASES = {
    "category": "category",
    "party type": "party_type",
    "party": "party",
    "account": "account",
    "period from": "period_from",
    "worked from": "period_from",
    "period to": "period_to",
    "worked to": "period_to",
    "due date": "due_date",
    "gross amount": "gross_amount",
    "gross": "gross_amount",
    "amount earned or billed": "gross_amount",
    "already paid": "already_paid",
    "paid before cutover": "already_paid",
    "historical payment date": "historical_payment_date",
    "reference": "reference_text",
    "legacy reference": "reference_text",
    "item code": "item_code",
    "item": "item_code",
    "warehouse": "warehouse",
    "quantity": "qty",
    "qty": "qty",
    "rate": "rate",
    "valuation rate": "rate",
    "notes": "notes",
    "note": "notes",
}


def exact_money(value, label="amount"):
    """Exact two-decimal money; booleans, fractions of a cent and
    non-finite values are refused, never rounded into silence."""
    if value is None or isinstance(value, bool) or value == "":
        raise ValueError(f"Enter a valid {label}.")
    try:
        number = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Enter a valid {label}.") from exc
    if not number.is_finite():
        raise ValueError(f"Enter a valid {label}.")
    try:
        quantized = number.quantize(CENT)
    except InvalidOperation as exc:
        raise ValueError(f"Enter a valid {label}.") from exc
    if number != quantized:
        raise ValueError(f"The {label} must have at most two decimal places.")
    return quantized


def parse_day(value, label):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Enter the {label} as a valid date (YYYY-MM-DD).") from exc


def _text(value, maximum=300):
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > maximum or any(ord(char) < 32 for char in text):
        raise ValueError("Text is too long or contains control characters.")
    return text


def line_key(category, party_type, party, account, period_from, period_to, due_date, reference_text):
    """Stable duplicate-prevention identity of one opening line."""
    parts = [category, party_type or "", party or "", account or "",
             period_from or "", period_to or "", due_date or "", reference_text or ""]
    return "|".join(parts)


def _account_rule_ok(category, account):
    """Return an error string, or '' when the account fact fits the category."""
    _label, _side, _party, rule = CATEGORIES[category]
    if account.get("root_type") in ("Income", "Expense"):
        return "Opening balances may only use balance-sheet accounts; Income and Expense accounts are refused so history never becomes new revenue or expense."
    if account.get("root_type") != rule["root_type"]:
        return f"This category needs a {rule['root_type']} account."
    wanted_type = rule["account_type"]
    if wanted_type is not None and account.get("account_type") != wanted_type:
        return f"This category needs a {wanted_type} account."
    if account.get("is_group") not in (0, False, None):
        return "Choose a leaf (non-group) account."
    if account.get("disabled") not in (0, False, None):
        return "Choose an active account."
    return ""


def validate_lines(rows, *, company, currency, cutover_date, equity_account_fact, accounts,
                   party_exists=None):
    """Validate every row and collect ALL errors for a preview.

    ``accounts`` maps account name -> fact dict (company, root_type,
    account_type, is_group, disabled, account_currency). ``party_exists``
    is an optional callable (party_type, party) -> bool supplied by the
    Frappe layer; when given, unknown parties are preview errors.
    Returns (clean_lines, errors, warnings). Clean lines carry Decimal
    amounts and ISO date strings; a line with any error is excluded.
    """
    errors, warnings, clean = [], [], []
    try:
        cutover = parse_day(cutover_date, "cutover date")
    except ValueError as exc:
        return [], [{"row": 0, "message": str(exc)}], warnings
    if not isinstance(rows, (list, tuple)) or not rows:
        return [], [{"row": 0, "message": "Add at least one opening line before continuing."}], warnings
    if len(rows) > MAX_LINES:
        return [], [{"row": 0, "message": f"One batch may hold at most {MAX_LINES} lines; split the migration into several batches."}], warnings
    if equity_account_fact.get("root_type") != "Equity" or equity_account_fact.get("is_group") not in (0, False, None) \
            or equity_account_fact.get("disabled") not in (0, False, None) \
            or equity_account_fact.get("company") != company:
        errors.append({"row": 0, "message": "Choose an active leaf Equity account of this company as the Opening Balance Equity account (for example retained earnings). Every opening journal balances against it, never against income."})
    seen = {}
    for index, raw in enumerate(rows, start=1):
        row_errors = []

        def err(message):
            row_errors.append({"row": index, "message": message})

        if not isinstance(raw, dict):
            err("This line is not a readable row.")
            errors.extend(row_errors)
            continue
        category = _text(raw.get("category")).upper().replace(" ", "_")
        if category not in CATEGORIES:
            err(f"Unknown category '{category}'. Use one of: {', '.join(CATEGORIES)}.")
            errors.extend(row_errors)
            continue
        _label, side, party_rule, _rule = CATEGORIES[category]
        party_type = _text(raw.get("party_type") or (party_rule if isinstance(party_rule, str) else ""))
        party = _text(raw.get("party"))
        allowed_parties = (party_rule,) if isinstance(party_rule, str) else tuple(party_rule)
        if party_rule == "":
            if party:
                err("This category has no party; leave Party and Party Type empty.")
        elif party:
            if party_type not in allowed_parties:
                err(f"This category needs Party Type {' or '.join(allowed_parties)}.")
            elif party_exists is not None and not party_exists(party_type, party):
                err(f"Party '{party}' was not found as a {party_type}. Create the native record first, then enter the opening line.")
        elif "" not in allowed_parties:
            err(f"This category needs a Party ({' or '.join(allowed_parties)}).")
        account_name = _text(raw.get("account"), 140)
        account = (accounts or {}).get(account_name)
        if not account_name:
            err("Choose the native Account for this line.")
        elif not account:
            err(f"Account '{account_name}' was not found for this company.")
        elif account.get("company") != company:
            err("The account belongs to another company.")
        elif (account.get("account_currency") or currency) != currency:
            err("The account currency differs from the company currency; opening balances post only in the company currency (AFN).")
        else:
            rule_error = _account_rule_ok(category, account)
            if rule_error:
                err(rule_error)
        dates = {}
        for field, label in (("period_from", "Period From"), ("period_to", "Period To"),
                             ("due_date", "Due Date"), ("historical_payment_date", "Historical Payment Date")):
            value = raw.get(field)
            if value in (None, ""):
                dates[field] = ""
                continue
            try:
                parsed = parse_day(value, label)
            except ValueError as exc:
                err(str(exc))
                dates[field] = ""
                continue
            # An already contracted tuition obligation can have a future
            # semester end or due date. These are not payment/earning dates.
            future_contract_date = (
                category == "STUDENT_TUITION_OUTSTANDING"
                and field in ("period_to", "due_date")
            )
            if parsed >= cutover and not future_contract_date:
                err(f"The {label} ({parsed.isoformat()}) must be before the cutover date ({cutover.isoformat()}); later amounts belong in live transactions, not opening balances.")
            dates[field] = parsed.isoformat()
        if dates.get("period_from") and dates.get("period_to") and dates["period_from"] > dates["period_to"]:
            err("Period From must not be after Period To.")
        if category == "SALARY_PAYABLE" and not (dates.get("period_from") and dates.get("period_to")):
            err("Salary lines need the worked Period From and Period To (the month the salary was earned).")
        if category == "STUDENT_TUITION_OUTSTANDING" and not dates.get("due_date"):
            err("Tuition lines need the original Due Date so arrears age from the correct period.")
        if (category == "STUDENT_TUITION_OUTSTANDING"
                and dates.get("period_to") and not dates.get("period_from")):
            err("A continuing semester needs its original Period From date.")
        if category == "INVENTORY" and not dates.get("period_to"):
            # Inventory is a stock count at cutover; the count date is the
            # day before cutover. Store it explicitly on the clean line.
            dates["period_to"] = (cutover - timedelta(days=1)).isoformat()
            dates["period_from"] = dates["period_from"] or dates["period_to"]
        money = {}
        for field, label in (("gross_amount", "Gross Amount"), ("already_paid", "Already Paid")):
            value = raw.get(field, 0 if field == "already_paid" else None)
            try:
                money[field] = exact_money(value, label)
                if money[field] < 0:
                    err(f"The {label} cannot be negative.")
            except ValueError as exc:
                err(str(exc))
                money[field] = ZERO
        gross, paid = money.get("gross_amount", ZERO), money.get("already_paid", ZERO)
        if paid > gross:
            err("Already Paid cannot exceed the Gross Amount. If more was paid than billed or earned, record the excess as an advance line instead.")
        if paid > 0 and not dates.get("historical_payment_date"):
            err("A line with an Already Paid amount needs its Historical Payment Date (before cutover) for audit.")
        item_code = _text(raw.get("item_code"), 140)
        warehouse = _text(raw.get("warehouse"), 140)
        qty = raw.get("qty")
        rate = None
        if category == "INVENTORY":
            if not item_code or not warehouse:
                err("Inventory lines need the native Item Code and Warehouse of the counted books/stock.")
            try:
                qty_value = Decimal(str(qty)) if qty not in (None, "") else None
                if qty_value is None or not qty_value.is_finite() or qty_value <= 0:
                    err("Inventory lines need a positive Quantity.")
                else:
                    qty = qty_value
            except (InvalidOperation, TypeError, ValueError):
                err("Inventory lines need a positive Quantity.")
            try:
                rate = exact_money(raw.get("rate"), "Rate")
                if rate <= 0:
                    err("Inventory lines need a positive valuation Rate.")
            except ValueError as exc:
                err(str(exc))
            if isinstance(qty, Decimal) and rate is not None and not row_errors:
                expected = (qty * rate).quantize(CENT)
                if gross != expected:
                    err(f"Gross Amount ({gross}) must equal Quantity x Rate ({expected}) for inventory lines.")
        reference_text = _text(raw.get("reference_text"))
        key = line_key(category, party_type, party, account_name,
                       dates.get("period_from", ""), dates.get("period_to", ""),
                       dates.get("due_date", ""), reference_text)
        if key in seen:
            err(f"Duplicate line: the same category, party, account and period/reference already appears on row {seen[key]}. Combine them into one line.")
        else:
            seen[key] = index
        if row_errors:
            errors.extend(row_errors)
            continue
        outstanding = gross - paid
        if outstanding == 0:
            warnings.append({"row": index, "message": "This line is fully paid before cutover; it is kept for audit and posts no journal leg."})
        clean.append({
            "category": category, "party_type": party_type, "party": party,
            "account": account_name, "period_from": dates.get("period_from", ""),
            "period_to": dates.get("period_to", ""), "due_date": dates.get("due_date", ""),
            "gross_amount": gross, "already_paid": paid, "outstanding": outstanding,
            "historical_payment_date": dates.get("historical_payment_date", ""),
            "reference_text": reference_text, "item_code": item_code,
            "warehouse": warehouse, "qty": qty if isinstance(qty, Decimal) else ZERO,
            "rate": rate if rate is not None else ZERO,
            "notes": _text(raw.get("notes"), 500), "side": side, "line_key": key,
            "reference_name": _text(raw.get("reference_name"), 140) or key,
        })
    return clean, errors, warnings


def preview_totals(clean_lines, equity_account):
    """Category totals and the equity plug for a validated line set.

    The journal debits include the inventory reclassification leg (the
    stock value itself arrives through the native Stock Entry), so the
    plug shown here is exactly the Opening Balance Equity leg that
    ``build_opening_journal`` will post.
    """
    by_category = {}
    total_debit = total_credit = ZERO
    for line in clean_lines:
        bucket = by_category.setdefault(line["category"], {"gross": ZERO, "already_paid": ZERO, "outstanding": ZERO, "lines": 0})
        bucket["gross"] += line["gross_amount"]
        bucket["already_paid"] += line["already_paid"]
        bucket["outstanding"] += line["outstanding"]
        bucket["lines"] += 1
        if line["outstanding"]:
            if line["side"] == "debit":
                total_debit += line["outstanding"]
            else:
                total_credit += line["outstanding"]
    inventory_total = by_category.get("INVENTORY", {}).get("outstanding", ZERO)
    # Journal debits gain the inventory reclassification debit; inventory
    # side is always debit, already counted above, and its stock-entry
    # counterpart is balanced by an equal equity credit inside the plug.
    difference = total_debit - total_credit
    plug = abs(difference)
    plug_side = "credit" if difference > 0 else "debit" if difference < 0 else ""
    return {
        "by_category": by_category, "journal_debit": total_debit, "journal_credit": total_credit,
        "equity_account": equity_account, "equity_plug": plug, "equity_side": plug_side,
        "inventory_via_stock_entry": inventory_total,
        "lines": len(clean_lines),
        "balanced_with_plug": True,
    }


def build_opening_journal(*, company, currency, cutover_date, equity_account, cost_center,
                          clean_lines, stock_adjustment_account=""):
    """Build the unsaved native Opening Entry journal payload.

    Inventory outstanding is deliberately excluded from the journal legs:
    its GL debit arrives through the native Stock Entry built by
    ``build_opening_stock_entry`` and the journal carries the matching
    reclassification leg (debit Stock Adjustment, credit Opening Equity)
    so the adjustment account nets to zero and no expense is invented.
    Raises ValueError when the line set does not validate or balance.
    """
    cutover = parse_day(cutover_date, "cutover date")
    opening_date = (cutover - timedelta(days=1)).isoformat()
    totals = preview_totals(clean_lines, equity_account)
    inventory_lines = [line for line in clean_lines if line["category"] == "INVENTORY" and line["outstanding"] > 0]
    if inventory_lines and not stock_adjustment_account:
        raise ValueError("Configure the company's Stock Adjustment account before posting inventory opening lines.")
    legs = []
    for line in clean_lines:
        if not line["outstanding"] or line["category"] == "INVENTORY":
            continue
        leg = {
            "account": line["account"],
            "debit_in_account_currency": float(line["outstanding"]) if line["side"] == "debit" else 0,
            "credit_in_account_currency": float(line["outstanding"]) if line["side"] == "credit" else 0,
            "cost_center": cost_center or "",
            "exchange_rate": 1,
            "reference_type": "TH Opening Line",
            "reference_name": line.get("reference_name") or line["line_key"],
            "user_remark": f"Opening {line['category']} before {cutover.isoformat()}",
        }
        if line.get("party"):
            leg["party_type"] = line["party_type"]
            leg["party"] = line["party"]
        legs.append(leg)
    inventory_total = totals["inventory_via_stock_entry"]
    if inventory_total:
        legs.append({
            "account": stock_adjustment_account,
            "debit_in_account_currency": float(inventory_total), "credit_in_account_currency": 0,
            "cost_center": cost_center or "", "exchange_rate": 1,
            "user_remark": "Opening inventory reclassification (stock entry posts the stock debit)",
        })
    plug = totals["equity_plug"]
    if plug:
        legs.append({
            "account": equity_account,
            "debit_in_account_currency": float(plug) if totals["equity_side"] == "debit" else 0,
            "credit_in_account_currency": float(plug) if totals["equity_side"] == "credit" else 0,
            "cost_center": cost_center or "", "exchange_rate": 1,
            "user_remark": "Opening Balance Equity (retained earnings brought forward)",
        })
    debit_sum = sum((Decimal(str(leg["debit_in_account_currency"])) for leg in legs), ZERO)
    credit_sum = sum((Decimal(str(leg["credit_in_account_currency"])) for leg in legs), ZERO)
    if debit_sum != credit_sum:
        raise ValueError(f"Opening journal does not balance (debit {debit_sum}, credit {credit_sum}).")
    journal = {
        "doctype": "Journal Entry", "company": company, "posting_date": opening_date,
        "voucher_type": "Opening Entry", "multi_currency": 0, "docstatus": 0,
        "user_remark": f"TOEFL House opening balances at cutover {cutover.isoformat()}",
        "accounts": legs,
    }
    return {"journal": journal, "totals": totals, "opening_date": opening_date,
            "status": "Unsaved proposal - not posted"}


def build_opening_stock_entry(*, company, posting_date, clean_lines, stock_adjustment_account=""):
    """Native Material Receipt payload for counted opening inventory."""
    lines = [line for line in clean_lines if line["category"] == "INVENTORY" and line["outstanding"] > 0]
    if not lines:
        return None
    items = []
    for line in lines:
        items.append({
            "item_code": line["item_code"], "warehouse": line["warehouse"],
            "qty": float(line["qty"]), "basic_rate": float(line["rate"]),
            "stock_uom": line.get("stock_uom") or "",
        })
    payload = {
        "doctype": "Stock Entry", "company": company, "posting_date": str(posting_date)[:10],
        "stock_entry_type": "Material Receipt", "docstatus": 0,
        "items": items,
        "remarks": "TOEFL House opening book inventory at cutover",
    }
    if stock_adjustment_account:
        payload["stock_adjustment_account"] = stock_adjustment_account
    return payload


def continuing_semester_facts(line, cutover_date, today):
    """Validate an approved tuition line for a still-running native enrollment."""
    if line.get("category") != "STUDENT_TUITION_OUTSTANDING" or line.get("party_type") != "Student":
        raise ValueError("Select a historical student tuition line.")
    start = parse_day(line.get("period_from"), "Original semester start")
    end = parse_day(line.get("period_to"), "Original semester end")
    cutover = parse_day(cutover_date, "Cutover")
    current = parse_day(today, "Current date")
    if not start < cutover <= current <= end:
        raise ValueError("Only a semester already running at cutover and still active can be imported here.")
    gross = exact_money(line.get("gross_amount"), "Agreed semester tuition")
    paid = exact_money(line.get("already_paid") or 0, "Historical payment")
    outstanding = exact_money(line.get("outstanding_amount"), "Opening outstanding")
    if gross < 0 or paid < 0 or paid > gross or outstanding != gross - paid:
        raise ValueError("Historical tuition facts do not reconcile.")
    if not line.get("reference_text"):
        raise ValueError("Record the original contract or register reference before migration.")
    return {"start": start.isoformat(), "end": end.isoformat(),
            "gross": gross, "paid": paid, "opening_outstanding": outstanding}


def opening_sort_key(line):
    """Oldest obligation first: period end / due date, then period start."""
    return (line.get("period_to") or line.get("due_date") or "",
            line.get("period_from") or "", str(line.get("reference_name") or line.get("line_key") or ""))


def allocate_settlement(lines, payment):
    """FIFO allocation of a post-cutover settlement over opening lines.

    ``lines`` carry ``outstanding`` (Decimal) and sort fields. Returns
    allocations with the exact remaining balance per line (the automatic
    carry-forward). Refuses overpayment: money beyond the reconciled
    historical liability is an advance decision, never silently absorbed.
    """
    remaining = exact_money(payment, "settlement amount")
    if remaining <= 0:
        raise ValueError("The settlement amount must be positive.")
    seen = set()
    ordered = []
    for line in lines:
        key = str(line.get("reference_name") or line.get("line_key") or "")
        if not key or key in seen:
            raise ValueError("Every opening line needs a unique reference for settlement.")
        seen.add(key)
        owed = exact_money(line.get("outstanding"), "outstanding amount")
        if owed < 0:
            raise ValueError("Opening outstanding cannot be negative.")
        ordered.append((opening_sort_key(line), key, owed))
    total_owed = sum((item[2] for item in ordered), ZERO)
    if remaining > total_owed:
        raise ValueError("The settlement exceeds the reconciled opening outstanding. Reduce the amount or record the excess through the normal advance process.")
    result = []
    left = remaining
    for _sort, key, owed in sorted(ordered):
        applied = min(owed, left)
        result.append({"reference_name": key, "allocated": applied, "remaining_after": owed - applied})
        left -= applied
    return {"allocations": result, "total": remaining, "total_outstanding_before": total_owed,
            "total_outstanding_after": total_owed - remaining}


def outstanding_after_settlements(opening_lines, gl_rows):
    """Remaining balance per opening line after native GL settlements.

    ``opening_lines`` are validated lines (with ``outstanding``);
    ``gl_rows`` are GL facts referencing ``TH Opening Line`` (debit/credit
    in the line account's normal direction is supplied by the caller as
    ``amount`` already signed towards settlement). Simpler and safer: the
    caller passes settlement rows shaped {reference_name, amount} where
    amount is the settled quantity. Duplicates are summed only when they
    carry distinct GL names; over-settlement is refused.
    """
    remaining = {}
    order = {}
    for line in opening_lines:
        key = str(line.get("reference_name") or line.get("line_key") or "")
        if not key or key in remaining:
            raise ValueError("Duplicate opening line reference.")
        remaining[key] = exact_money(line.get("outstanding"), "outstanding amount")
        order[key] = line
    seen_gl = set()
    for row in gl_rows:
        gl_name = row.get("name")
        if gl_name is not None:
            if gl_name in seen_gl:
                raise ValueError("Duplicate native GL row in settlement history.")
            seen_gl.add(gl_name)
        key = str(row.get("reference_name") or "")
        if key not in remaining:
            raise ValueError("Settlement references an unknown opening line.")
        amount = exact_money(row.get("amount"), "settlement amount")
        if amount < 0:
            raise ValueError("Settlement amounts cannot be negative; use a native cancellation to reverse.")
        remaining[key] -= amount
        if remaining[key] < 0:
            raise ValueError("Settlements exceed the opening outstanding for a line; reconcile the native history.")
    return remaining


def normalize_import_rows(raw_rows):
    """Map spreadsheet headers to opening fields (preview only).

    Accepts dict rows (from XLSX/CSV parsing by the caller) with the
    template headers in any case/spacing. Returns (rows, errors) where
    rows are ready for ``validate_lines``. Unknown columns are ignored;
    missing required values surface as validation errors there.
    """
    if not isinstance(raw_rows, (list, tuple)):
        return [], [{"row": 0, "message": "The import file did not contain readable rows."}]
    if len(raw_rows) > MAX_IMPORT_ROWS:
        return [], [{"row": 0, "message": f"The import holds more than {MAX_IMPORT_ROWS} rows; split it into smaller files."}]
    rows, errors = [], []
    for index, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, dict):
            errors.append({"row": index, "message": "This row is not readable."})
            continue
        mapped = {}
        for header, value in raw.items():
            field = _HEADER_ALIASES.get(str(header).strip().lower())
            if field and value not in (None, ""):
                mapped[field] = value
        # Excel may deliver dates as datetime and amounts as floats; the
        # validator normalises both. Blank trailing template rows skip.
        if not any(str(value).strip() for value in mapped.values()):
            continue
        rows.append(mapped)
    return rows, errors


def template_rows():
    """Example rows for the downloadable Excel template (synthetic only)."""
    return [
        {"Category": "STUDENT_TUITION_OUTSTANDING", "Party Type": "Student", "Party": "SYN-STUDENT-1",
         "Account": "Debtors - TH", "Period From": "", "Period To": "", "Due Date": "2026-08-10",
         "Gross Amount": 12000, "Already Paid": 5000, "Historical Payment Date": "2026-08-12",
         "Reference": "LEGACY-INV-1042", "Item Code": "", "Warehouse": "", "Quantity": "",
         "Rate": "", "Notes": "Example only - replace with real opening lines"},
        {"Category": "SALARY_PAYABLE", "Party Type": "Employee", "Party": "SYN-EMP-1",
         "Account": "Salary Payable - TH", "Period From": "2026-09-23", "Period To": "2026-10-22",
         "Due Date": "", "Gross Amount": 30000, "Already Paid": 10000,
         "Historical Payment Date": "2026-10-25", "Reference": "LEGACY-PAY-09",
         "Item Code": "", "Warehouse": "", "Quantity": "", "Rate": "",
         "Notes": "Example only - replace with real opening lines"},
    ]
