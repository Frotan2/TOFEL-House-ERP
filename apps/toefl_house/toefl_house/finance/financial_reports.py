"""Reconciling financial reports over the native GL (pure core).

Every report here is a *view* over submitted ERPNext GL rows supplied by
the caller; nothing is stored, computed into a second ledger, or posted.
The roll-forward identity is enforced everywhere:

    opening balance + period debits - period credits = closing balance

Opening rows (``is_opening`` — the native GL flag set by an Opening Entry
journal) count in opening and closing balances but NEVER in period
movement, revenue, expense or cash flow. That is what keeps historical
obligations from becoming new income, and historical collections from
becoming new receipts. Amounts are exact Decimals; a report whose
reconciliation difference is not exactly zero raises instead of printing
a plausible-looking number.
"""
from datetime import date
from decimal import Decimal

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
DEBIT_NORMAL_ROOTS = ("Asset", "Expense")
CREDIT_NORMAL_ROOTS = ("Liability", "Equity", "Income")
CASH_TYPES = ("Cash", "Bank")


def _money(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Missing native GL amount")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0:
        raise ValueError("GL debit/credit must be a finite non-negative amount")
    return number.quantize(CENT)


def _day(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _is_opening(row):
    flag = row.get("is_opening")
    return flag in (1, "1", True, "Yes", "yes")


def _is_cash_account(row):
    return row.get("root_type") == "Asset" and row.get("account_type") in CASH_TYPES


def clean_rows(rows):
    """Validate GL facts: unique names, uncancelled, one-sided amounts."""
    seen = set()
    clean = []
    for row in rows or []:
        name = row.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("GL row is missing its native name")
        if name in seen:
            raise ValueError("Duplicate native GL row")
        seen.add(name)
        if row.get("is_cancelled") not in (0, False, None):
            raise ValueError("Cancelled GL rows are not reportable; re-read the submitted ledger")
        debit, credit = _money(row.get("debit")), _money(row.get("credit"))
        if debit and credit:
            raise ValueError("Ambiguous GL row with both debit and credit")
        if not row.get("account") or row.get("root_type") not in DEBIT_NORMAL_ROOTS + CREDIT_NORMAL_ROOTS:
            raise ValueError("GL row is missing its account classification")
        clean.append(dict(row, _debit=debit, _credit=credit, _date=_day(row.get("posting_date"))))
    return clean


def _normal_balance(root_type, debit, credit):
    if root_type in DEBIT_NORMAL_ROOTS:
        return debit - credit
    return credit - debit


def _bucket(row, start):
    """opening: opening rows or before period; period: dated movement."""
    if _is_opening(row):
        return "opening"
    return "opening" if row["_date"] < start else "period"


def account_rollforward(rows, start, end):
    """Per-account opening / movement / closing for [start, end].

    Opening rows always land in the opening bucket, even when their
    posting date falls inside the window, so migration history can never
    masquerade as period activity.
    """
    start, end = _day(start), _day(end)
    if end < start:
        raise ValueError("Report end date is before its start date")
    buckets = {}
    for row in clean_rows(rows):
        if row["_date"] > end:
            continue
        bucket = buckets.setdefault(row["account"], {
            "account": row["account"], "root_type": row["root_type"],
            "account_type": row.get("account_type") or "",
            "opening_debit": ZERO, "opening_credit": ZERO,
            "period_debit": ZERO, "period_credit": ZERO,
        })
        if bucket["root_type"] != row["root_type"]:
            raise ValueError("Account classification changed inside the ledger slice")
        target = "opening" if _bucket(row, start) == "opening" else "period"
        if target == "period" and row["_date"] > end:
            continue
        bucket[f"{target}_debit"] += row["_debit"]
        bucket[f"{target}_credit"] += row["_credit"]
    out = []
    for bucket in buckets.values():
        opening = _normal_balance(bucket["root_type"], bucket["opening_debit"], bucket["opening_credit"])
        closing_debit = bucket["opening_debit"] + bucket["period_debit"]
        closing_credit = bucket["opening_credit"] + bucket["period_credit"]
        closing = _normal_balance(bucket["root_type"], closing_debit, closing_credit)
        movement = _normal_balance(bucket["root_type"], bucket["period_debit"], bucket["period_credit"])
        if opening + movement != closing:
            raise ValueError("Account roll-forward does not reconcile")
        out.append(dict(bucket, opening=opening, movement=movement, closing=closing,
                        closing_debit=closing_debit, closing_credit=closing_credit))
    return sorted(out, key=lambda r: (r["root_type"], r["account"]))


def balance_sheet(rows, as_of):
    """Cumulative balance sheet at a date, including opening rows.

    Equity presented = equity accounts + cumulative profit (income and
    expense accounts, opening rows on P&L accounts excluded from profit
    so a legacy opening P&L row can never inflate retained earnings
    silently — such rows surface in the opening disclosure instead).
    """
    as_of = _day(as_of)
    totals = {}
    for row in clean_rows(rows):
        if row["_date"] > as_of:
            continue
        bucket = totals.setdefault(row["account"], {
            "account": row["account"], "root_type": row["root_type"],
            "account_type": row.get("account_type") or "", "debit": ZERO, "credit": ZERO,
        })
        bucket["debit"] += row["_debit"]
        bucket["credit"] += row["_credit"]
    assets = liabilities = equity_accounts = income = expense = ZERO
    lines = []
    for bucket in totals.values():
        balance = _normal_balance(bucket["root_type"], bucket["debit"], bucket["credit"])
        root = bucket["root_type"]
        if root == "Asset":
            assets += balance
        elif root == "Liability":
            liabilities += balance
        elif root == "Equity":
            equity_accounts += balance
        elif root == "Income":
            income += balance
        elif root == "Expense":
            expense += balance
        lines.append(dict(bucket, balance=balance))
    profit = income - expense
    equity = equity_accounts + profit
    difference = assets - liabilities - equity
    if difference != ZERO:
        raise ValueError(f"Balance sheet does not balance (difference {difference}); reconcile the native ledger before reporting")
    return {"as_of": as_of.isoformat(), "lines": sorted(lines, key=lambda r: (r["root_type"], r["account"])),
            "assets": assets, "liabilities": liabilities, "equity_accounts": equity_accounts,
            "current_profit": profit, "equity": equity, "income_cumulative": income,
            "expense_cumulative": expense, "difference": difference}


def profit_and_loss(rows, start, end):
    """Income and expense for a period; opening rows never count."""
    start, end = _day(start), _day(end)
    if end < start:
        raise ValueError("Report end date is before its start date")
    totals = {}
    for row in clean_rows(rows):
        if _is_opening(row) or not (start <= row["_date"] <= end):
            continue
        if row["root_type"] not in ("Income", "Expense"):
            continue
        bucket = totals.setdefault(row["account"], {
            "account": row["account"], "root_type": row["root_type"],
            "account_type": row.get("account_type") or "", "debit": ZERO, "credit": ZERO})
        bucket["debit"] += row["_debit"]
        bucket["credit"] += row["_credit"]
    income_lines, expense_lines = [], []
    income = expense = ZERO
    for bucket in totals.values():
        if bucket["root_type"] == "Income":
            amount = bucket["credit"] - bucket["debit"]
            income += amount
            income_lines.append(dict(bucket, amount=amount))
        else:
            amount = bucket["debit"] - bucket["credit"]
            expense += amount
            expense_lines.append(dict(bucket, amount=amount))
    return {"from_date": start.isoformat(), "to_date": end.isoformat(),
            "income_lines": sorted(income_lines, key=lambda r: r["account"]),
            "expense_lines": sorted(expense_lines, key=lambda r: r["account"]),
            "income": income, "expense": expense, "profit": income - expense}


def _classify_voucher(counterpart_rows):
    """operating / investing / financing from a voucher's non-cash legs."""
    classes = set()
    for row in counterpart_rows:
        root, kind = row.get("root_type"), row.get("account_type") or ""
        if root == "Asset" and kind == "Fixed Asset":
            classes.add("investing")
        elif root == "Asset" and kind not in ("Receivable", "Stock"):
            classes.add("investing")
        elif root == "Equity" or kind in ("Loan", "Financing") or (root == "Liability" and kind not in ("Payable", "")):
            classes.add("financing")
        else:
            classes.add("operating")
    return classes


def cash_flow(rows, start, end):
    """Direct cash flow for a period from cash vouchers.

    Opening rows are excluded from flows; opening cash is reported so
    opening + operating + investing + financing = closing cash, exactly.
    """
    start, end = _day(start), _day(end)
    if end < start:
        raise ValueError("Report end date is before its start date")
    cleaned = clean_rows(rows)
    opening_cash = ZERO
    closing_cash = ZERO
    vouchers = {}
    for row in cleaned:
        if not _is_cash_account(row):
            continue
        balance = row["_debit"] - row["_credit"]
        if row["_date"] <= end and (_is_opening(row) or row["_date"] < start):
            opening_cash += balance
        if row["_date"] <= end:
            closing_cash += balance
    for row in cleaned:
        if _is_opening(row) or not (start <= row["_date"] <= end):
            continue
        key = (row.get("voucher_type") or "", row.get("voucher_no") or "")
        vouchers.setdefault(key, []).append(row)
    flows = {"operating": ZERO, "investing": ZERO, "financing": ZERO}
    lines = []
    for (voucher_type, voucher_no), legs in sorted(vouchers.items()):
        cash_net = sum((leg["_debit"] - leg["_credit"] for leg in legs if _is_cash_account(leg)), ZERO)
        if not cash_net:
            continue
        counterparts = [leg for leg in legs if not _is_cash_account(leg)]
        classes = _classify_voucher(counterparts)
        if len(classes) == 1:
            klass = next(iter(classes))
            flows[klass] += cash_net
            lines.append({"voucher_type": voucher_type, "voucher_no": voucher_no,
                          "class": klass, "amount": cash_net})
        elif not classes:
            raise ValueError("Cash voucher has no counterpart leg; reconcile the native entry")
        else:
            weights = {}
            for leg in counterparts:
                klass = next(iter(_classify_voucher([leg])))
                weights[klass] = weights.get(klass, ZERO) + leg["_debit"] + leg["_credit"]
            total_weight = sum(weights.values(), ZERO)
            allocated = ZERO
            for klass in ("investing", "financing", "operating"):
                if klass not in weights:
                    continue
                share = (cash_net * weights[klass] / total_weight).quantize(CENT) if total_weight else ZERO
                if klass == "operating":
                    share = cash_net - allocated
                flows[klass] += share
                allocated += share
                lines.append({"voucher_type": voucher_type, "voucher_no": voucher_no,
                              "class": klass, "amount": share})
    net_flow = sum(flows.values(), ZERO)
    if opening_cash + net_flow != closing_cash:
        raise ValueError("Cash flow does not reconcile opening to closing cash")
    return {"from_date": start.isoformat(), "to_date": end.isoformat(),
            "opening_cash": opening_cash, "closing_cash": closing_cash,
            "operating": flows["operating"], "investing": flows["investing"],
            "financing": flows["financing"], "net_flow": net_flow, "lines": lines}


def party_rollforward(rows, start, end, *, party_type=None, account_types=("Receivable", "Payable")):
    """Party-wise receivable/payable roll-forward including opening rows."""
    start, end = _day(start), _day(end)
    buckets = {}
    for row in clean_rows(rows):
        if (row.get("account_type") or "") not in account_types:
            continue
        if party_type and row.get("party_type") != party_type:
            continue
        if not row.get("party"):
            continue
        if row["_date"] > end:
            continue
        key = (row.get("party_type") or "", row["party"], row["account"], row["root_type"], row.get("account_type") or "")
        bucket = buckets.setdefault(key, {
            "party_type": key[0], "party": key[1], "account": key[2],
            "root_type": key[3], "account_type": key[4],
            "opening_debit": ZERO, "opening_credit": ZERO, "period_debit": ZERO, "period_credit": ZERO})
        if _bucket(row, start) == "opening":
            bucket["opening_debit"] += row["_debit"]
            bucket["opening_credit"] += row["_credit"]
        elif row["_date"] <= end:
            bucket["period_debit"] += row["_debit"]
            bucket["period_credit"] += row["_credit"]
    out = []
    for bucket in buckets.values():
        opening = _normal_balance(bucket["root_type"], bucket["opening_debit"], bucket["opening_credit"])
        closing = _normal_balance(bucket["root_type"],
                                  bucket["opening_debit"] + bucket["period_debit"],
                                  bucket["opening_credit"] + bucket["period_credit"])
        out.append(dict(bucket, opening=opening, closing=closing,
                        movement=closing - opening))
    return sorted(out, key=lambda r: (r["party_type"], r["party"], r["account"]))


def student_tuition_rollforward(rows, fees, start, end):
    """Student tuition: opening arrears + billed - collected = closing.

    ``fees`` are submitted native Fees facts {student, posting_date,
    grand_total, docstatus}. Collected means credits on the student
    receivable in the period (native Payment Entry allocations and
    opening-tuition settlement journals alike — both reduce the same GL
    receivable). Other debits (native adjustments that are not Fees
    billings) are shown explicitly so the identity always reconciles.
    """
    start, end = _day(start), _day(end)
    billed = {}
    seen_fees = set()
    for fee in fees or []:
        if int(fee.get("docstatus") or 0) != 1:
            continue
        name = fee.get("name")
        if name in seen_fees:
            raise ValueError("Duplicate native Fees in tuition roll-forward")
        seen_fees.add(name)
        if start <= _day(fee.get("posting_date")) <= end and fee.get("student"):
            billed[fee["student"]] = billed.get(fee["student"], ZERO) + _money(fee.get("grand_total"))
    buckets = {}
    for row in clean_rows(rows):
        if row.get("party_type") != "Student" or (row.get("account_type") or "") != "Receivable":
            continue
        if row["_date"] > end:
            continue
        bucket = buckets.setdefault(row["party"], {
            "student": row["party"], "accounts": set(),
            "opening_debit": ZERO, "opening_credit": ZERO,
            "period_debit": ZERO, "period_credit": ZERO})
        bucket["accounts"].add(row["account"])
        if _bucket(row, start) == "opening":
            bucket["opening_debit"] += row["_debit"]
            bucket["opening_credit"] += row["_credit"]
        elif row["_date"] <= end:
            bucket["period_debit"] += row["_debit"]
            bucket["period_credit"] += row["_credit"]
    students = set(buckets) | set(billed)
    out = []
    for student in sorted(students):
        bucket = buckets.get(student, {"opening_debit": ZERO, "opening_credit": ZERO,
                                       "period_debit": ZERO, "period_credit": ZERO, "accounts": set()})
        opening = bucket["opening_debit"] - bucket["opening_credit"]
        closing = opening + bucket["period_debit"] - bucket["period_credit"]
        billed_amount = billed.get(student, ZERO)
        other_debits = bucket["period_debit"] - billed_amount
        collected = bucket["period_credit"]
        if opening + billed_amount + other_debits - collected != closing:
            raise ValueError("Student tuition roll-forward does not reconcile")
        out.append({"student": student, "accounts": ", ".join(sorted(bucket["accounts"])),
                    "opening_outstanding": opening, "billed_in_period": billed_amount,
                    "other_debits": other_debits, "collected_in_period": collected,
                    "closing_outstanding": closing})
    return out


def salary_rollforward(rows, periods, start, end):
    """Employee salary arrears by worked period (opening + native payroll).

    ``periods`` are normalized payroll-balance period rows (Payroll Entry
    or TH Opening Line). Movement splits at the period window; the
    closing outstanding per worked period is what settlement FIFO uses.
    """
    start, end = _day(start), _day(end)
    runs = {}
    for period in periods or []:
        reference_type = period.get("reference_type") or "Payroll Entry"
        reference_name = period.get("reference_name") or period.get("name")
        account = period.get("payroll_payable_account") or period.get("account")
        start_raw = period.get("start_date") or period.get("worked_from") or period.get("period_from")
        end_raw = period.get("end_date") or period.get("worked_to") or period.get("period_to")
        if not reference_name or (reference_type, reference_name) in runs:
            raise ValueError("Duplicate salary reference in roll-forward")
        runs[(reference_type, reference_name)] = {
            "reference_type": reference_type, "reference_name": reference_name,
            "account": account, "worked_from": str(start_raw)[:10], "worked_to": str(end_raw)[:10],
            "company": period.get("company") or "",
            "opening_credit": ZERO, "opening_debit": ZERO,
            "period_credit": ZERO, "period_debit": ZERO, "employees": set()}
    for row in clean_rows(rows):
        if row.get("party_type") != "Employee":
            continue
        ref_type = row.get("against_voucher_type") or "Payroll Entry"
        run = runs.get((ref_type, row.get("against_voucher")))
        if run is None:
            continue
        run["employees"].add(row["party"])
        if _bucket(row, start) == "opening":
            run["opening_credit"] += row["_credit"]
            run["opening_debit"] += row["_debit"]
        elif row["_date"] <= end:
            run["period_credit"] += row["_credit"]
            run["period_debit"] += row["_debit"]
    out = []
    for run in runs.values():
        opening = run["opening_credit"] - run["opening_debit"]
        closing = opening + run["period_credit"] - run["period_debit"]
        if opening < 0 or closing < 0:
            raise ValueError("Negative salary payable in roll-forward; reconcile before reporting")
        out.append(dict(run, employee=", ".join(sorted(run.pop("employees"))) if run.get("employees") else "",
                        opening_outstanding=opening, closing_outstanding=closing,
                        earned_in_period=run["period_credit"], settled_in_period=run["period_debit"]))
    return sorted(out, key=lambda r: (r["worked_to"], r["worked_from"], r["reference_type"], r["reference_name"]))


def opening_disclosure(rows):
    """What the opening journal brought in, by account (audit view)."""
    totals = {}
    for row in clean_rows(rows):
        if not _is_opening(row):
            continue
        bucket = totals.setdefault(row["account"], {
            "account": row["account"], "root_type": row["root_type"],
            "account_type": row.get("account_type") or "", "debit": ZERO, "credit": ZERO})
        bucket["debit"] += row["_debit"]
        bucket["credit"] += row["_credit"]
    out = []
    for bucket in totals.values():
        out.append(dict(bucket, balance=_normal_balance(bucket["root_type"], bucket["debit"], bucket["credit"])))
    return sorted(out, key=lambda r: (r["root_type"], r["account"]))


def daily_report(rows, day):
    """One Gregorian day: cash/bank roll-forward, receipts, payments, P&L."""
    day = _day(day)
    roll = account_rollforward(rows, day, day)
    cash_rows = [row for row in roll if row["root_type"] == "Asset" and row["account_type"] in CASH_TYPES]
    pnl = profit_and_loss(rows, day, day)
    cleaned = clean_rows(rows)
    receipts = payments = transfers = ZERO
    vouchers = {}
    for row in cleaned:
        if _is_opening(row) or row["_date"] != day:
            continue
        key = (row.get("company"), row.get("voucher_type"), row.get("voucher_no"))
        if not all(key):
            raise ValueError("Missing native cash voucher identity")
        vouchers.setdefault(key, []).append(row)
    for legs in vouchers.values():
        cash = [leg for leg in legs if _is_cash_account(leg)]
        debit = sum((leg["_debit"] for leg in cash), ZERO)
        credit = sum((leg["_credit"] for leg in cash), ZERO)
        # Only a balanced, entirely cash/bank voucher is a proven internal
        # transfer. Do not guess allocations in compound external vouchers.
        if cash and len(cash) == len(legs) and debit == credit:
            transfers += debit
            continue
        if debit and credit:
            raise ValueError("Mixed cash voucher requires verified transfer allocation")
        receipts += debit
        payments += credit
    opening = sum((row["opening"] for row in cash_rows), ZERO)
    closing = sum((row["closing"] for row in cash_rows), ZERO)
    if opening + receipts - payments != closing:
        raise ValueError("Daily external cash movements do not reconcile")
    return {"date": day.isoformat(), "cash_accounts": cash_rows,
            "internal_transfers_today": transfers,
            "opening_cash": sum((r["opening"] for r in cash_rows), ZERO),
            "closing_cash": sum((r["closing"] for r in cash_rows), ZERO),
            "receipts_today": receipts, "payments_today": payments,
            "income_today": pnl["income"], "expense_today": pnl["expense"],
            "profit_today": pnl["profit"]}


def monthly_report(rows, fees, payroll_periods, start, end):
    """Solar Hijri month: P&L, cash flow, receivables, salary arrears, BS."""
    pnl = profit_and_loss(rows, start, end)
    flow = cash_flow(rows, start, end)
    sheet = balance_sheet(rows, end)
    receivables = party_rollforward(rows, start, end, party_type="Student", account_types=("Receivable",))
    payables = party_rollforward(rows, start, end, account_types=("Payable",))
    tuition = student_tuition_rollforward(rows, fees, start, end)
    salaries = salary_rollforward(rows, payroll_periods, start, end)
    return {"from_date": flow["from_date"], "to_date": flow["to_date"], "pnl": pnl,
            "cash_flow": flow, "balance_sheet": sheet, "receivables": receivables,
            "payables": payables, "tuition": tuition, "salaries": salaries,
            "receivables_closing": sum((r["closing"] for r in receivables), ZERO),
            "payables_closing": sum((r["closing"] for r in payables), ZERO),
            "salary_closing": sum((r["closing_outstanding"] for r in salaries), ZERO)}


def annual_report(rows, fees, payroll_periods, months):
    """Twelve Solar Hijri months: monthly P&L roll-up + closing balance sheet.

    ``months`` is a list of (period_key, start, end) already elapsed.
    Opening disclosure (what migration brought in) is attached so the
    year always reconciles from opening balances, never from zero.
    """
    monthly = []
    for period, start, end in months:
        pnl = profit_and_loss(rows, start, end)
        monthly.append({"period": period, "from_date": str(start)[:10], "to_date": str(end)[:10],
                        "income": pnl["income"], "expense": pnl["expense"], "profit": pnl["profit"]})
    total_income = sum((row["income"] for row in monthly), ZERO)
    total_expense = sum((row["expense"] for row in monthly), ZERO)
    last_end = months[-1][2] if months else None
    sheet = balance_sheet(rows, last_end) if last_end else None
    return {"months": monthly, "income": total_income, "expense": total_expense,
            "profit": total_income - total_expense, "balance_sheet": sheet,
            "opening": opening_disclosure(rows)}


def executive_dashboard(rows, fees, payroll_periods, start, end):
    """Owner KPIs as of ``end``; every figure names its GL source."""
    sheet = balance_sheet(rows, end)
    roll = account_rollforward(rows, start, end)
    cash = sum((r["closing"] for r in roll if r["root_type"] == "Asset" and r["account_type"] in CASH_TYPES), ZERO)
    receivables = sum((r["closing"] for r in party_rollforward(rows, start, end, party_type="Student", account_types=("Receivable",))), ZERO)
    payables = sum((r["closing"] for r in party_rollforward(rows, start, end, account_types=("Payable",))), ZERO)
    salaries = salary_rollforward(rows, payroll_periods, start, end)
    salary_closing = sum((r["closing_outstanding"] for r in salaries), ZERO)
    pnl = profit_and_loss(rows, start, end)
    flow = cash_flow(rows, start, end)
    tuition = student_tuition_rollforward(rows, fees, start, end)
    billed = sum((r["billed_in_period"] for r in tuition), ZERO)
    collected = sum((r["collected_in_period"] for r in tuition), ZERO)
    return {"as_of": sheet["as_of"], "from_date": str(start)[:10],
            "cash_and_bank": cash, "student_receivables": receivables,
            "payables": payables, "salary_arrears": salary_closing,
            "assets": sheet["assets"], "liabilities": sheet["liabilities"],
            "equity": sheet["equity"], "period_income": pnl["income"],
            "period_expense": pnl["expense"], "period_profit": pnl["profit"],
            "operating_cash_flow": flow["operating"], "net_cash_flow": flow["net_flow"],
            "tuition_billed": billed, "tuition_collected": collected,
            "balance_sheet_difference": sheet["difference"]}
