"""Cashier day close: native ledger truth vs. physically counted cash.

The cashier workflow this module supports, end to end:

1. the drawer's **expected** amount is the native general-ledger closing
   balance of the company's physical Cash accounts at the end of the business day
   — never a number a cashier types and never an owned running total;
2. the cashier **counts** the physical money and records it;
3. the difference is the variance, and any non-zero variance requires the
   cashier's written explanation;
4. the close is a submitted, immutable control record; it posts nothing. Real
   money movements stay native ``Payment Entry`` documents, so the general
   ledger remains the single source of truth and period-correct history is
   never rewritten.

Two further controls live here:

- **One close per company per business day.** A second close cannot re-state
  the same day; the first submitted record stands and a correction is a
  documented management action, not a silent overwrite.
- **Drift detection.** If an accounting posting lands on or before a closed
  day *after* the close was taken, the close is reported as drifted so the
  cashier knows the drawer figures no longer match the ledger.

The closing window (how far back a day may still be closed) is the governing
billing policy's ``max_backdate_days`` — the owner's existing bound, reused
rather than a second invented limit. No active policy means no closes.
"""
# The command's public parameter is named ``date`` (the desk field), so the
# class is imported under an alias: inside ``reconcile_cashier_day`` the
# name ``date`` is the argument, and ``date.fromisoformat`` would be an
# AttributeError on the string (caught only by the native run, 2026-10-24).
from datetime import date as _date, datetime as _datetime
from decimal import Decimal, InvalidOperation
from math import isfinite
import frappe

from toefl_house.api import _execute
from toefl_house.finance import policies as billing_policies
from toefl_house.policy import digest
from toefl_house.security import (finance_command_active,
                                  record_synthetic_flag, require_operational)

DAY = "TH Cashier Day"
DAY_SERIES = "TH-CASH-.YYYY.-"
COUNT = "TH Cashier Count"
GL = "GL Entry"
ACCOUNT = "Account"
COMPANY = "Company"
CASH_TYPES = ("Cash",)
MAX_DRAWERS = 25
TOLERANCE = 0.005
MAX_HISTORY = 25
# Supported scope of the default "all companies" read. Beyond this the
# position/history read must raise an explicit error, never silently drop a
# company from the desk's view of its drawers.
_COMPANY_SCOPE_LIMIT = 50


def assert_command_context():
    """Refuse a cashier close raised outside its guarded finance command."""
    require_operational()
    if finance_command_active(DAY):
        return
    raise frappe.PermissionError(
        "A cashier day close is recorded only through the guarded finance "
        "command, so every close keeps its actor, receipt and audit trail")


def _counted(value, what):
    """Require physical drawer counts in exact native minor units.

    Never round an entered fractional cent into or out of a variance. Native
    ledger balances can still be rounded for display by _stored_money.
    """
    try:
        amount = _money(value, what)
        precise = Decimal(str(value).strip())
        if precise != precise.quantize(Decimal("0.01")):
            raise ValueError(f"{what} must have at most two decimal places")
        return amount
    except InvalidOperation as exc:
        raise frappe.ValidationError(f"{what} must have at most two decimal places") from exc
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc


def _finite_money(value, what):
    if isinstance(value, bool):
        raise ValueError(f"{what} must be an amount")
    try:
        amount = round(float(value), 2)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{what} must be an amount") from exc
    if not isfinite(amount):
        raise ValueError(f"{what} must be a finite amount")
    return amount


def _money(value, what):
    amount = _finite_money(value, what)
    if amount < 0:
        raise ValueError(f"{what} cannot be negative")
    return amount


def _stored_money(value, what):
    """Signed ledger balances and variances must also be finite."""
    try:
        return _finite_money(value, what)
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc


def _strict_business_day(value):
    """Canonical DATE identity for GL reads and the company/day close lock.

    Python also parses compact and ISO-week notation, but passing those raw
    spellings to MariaDB DATE comparisons or duplicate-day checks would make
    the accounting day ambiguous. Only the native YYYY-MM-DD identity is safe.
    """
    day = str(value or "").strip()
    try:
        parsed = _date.fromisoformat(day)
    except ValueError as exc:
        raise frappe.ValidationError("A valid business date is required") from exc
    if day != parsed.isoformat():
        raise frappe.ValidationError("Business date must use YYYY-MM-DD")
    return day


def _company_permitted(company, user=None):
    """Whether the native Company User Permission scope reaches a company.

    Same documented semantics as ``permissions._user_branches``: a User
    Permission restricts only the users who hold it, so no Company row means
    unrestricted (HQ roles, Administrator) and a row means that company only.
    """
    user = user or frappe.session.user
    if user == "Administrator":
        return True
    rows = frappe.get_all(
        "User Permission",
        filters={"user": user, "allow": COMPANY},
        pluck="for_value",
        limit_page_length=100,
    )
    if not rows:
        return True
    allowed = {row.get("for_value") if isinstance(row, dict) else row
               for row in rows}
    return company in allowed


def cash_drawers(company):
    """Only postable physical Cash accounts, never bank balances."""
    rows = frappe.db.get_all(
        ACCOUNT,
        filters={"company": company, "is_group": 0, "disabled": 0,
                 "account_type": ["in", list(CASH_TYPES)]},
        fields=["name", "account_type", "account_currency", "root_type"],
        order_by="name asc",
        limit_page_length=200,
    )
    return [row for row in (rows or []) if row.get("account_type") == "Cash"]


def cash_currency_issue(company, drawers):
    """Refuse comparing a foreign-denominated physical count to base-currency GL.

    Native GL Entry debit/credit is in the company's base currency. A Cash
    account held in another currency must use a separately validated foreign
    cash reconciliation; quietly comparing physical notes would be wrong.
    """
    base = frappe.db.get_value(COMPANY, company, "default_currency")
    if not isinstance(base, str) or not base.strip():
        return "Company base currency is not configured; cash close is blocked"
    # Match guarded collection account semantics: a missing account_currency
    # inherits the Company's base currency; an explicit foreign value does not.
    # Cash is an Asset, never a Liability or Income account mislabeled Cash.
    invalid_assets = [row["name"] for row in drawers
                      if row.get("root_type") != "Asset"]
    if invalid_assets:
        return ("Cash accounts must be Asset accounts before a physical close: "
                + ", ".join(invalid_assets[:5]))
    foreign = [row["name"] for row in drawers
               if (row.get("account_currency") or base) != base]
    if foreign:
        return ("Cash accounts with currency different from company base "
                f"{base} must be reconciled separately: "
                + ", ".join(foreign[:5]))
    return ""


def drawer_balances(company, accounts, day):
    """Opening, movement and closing per drawer, straight from the ledger.

    ``opening`` is the ledger balance strictly before ``day``, ``movement``
    is the day's net movement, ``closing`` is the balance at end of day.
    Cancelled entries are excluded by the native ``is_cancelled`` flag.
    """
    out = []
    for account in accounts:
        row = frappe.db.sql(
            """select
                 coalesce(sum(case when posting_date < %s
                                   then debit - credit else 0 end), 0) as opening,
                 coalesce(sum(case when posting_date = %s
                                   then debit - credit else 0 end), 0) as movement,
                 coalesce(sum(case when posting_date <= %s
                                   then debit - credit else 0 end), 0) as closing
               from `tabGL Entry`
               where account = %s and company = %s and is_cancelled = 0""",
            (day, day, day, account, company),
            as_dict=True,
        )
        values = (row or [{}])[0] or {}
        out.append({
            "account": account,
            "opening": round(float(values.get("opening") or 0), 2),
            "movement": round(float(values.get("movement") or 0), 2),
            "closing": round(float(values.get("closing") or 0), 2),
        })
    return out


def validate_close(doc):
    """Shape-consistency checks for a close (command + controller).

    The expected amounts and variances are the command's arithmetic; this
    function proves the stored document agrees with them, so a tampered row
    cannot pass as a legitimate close.
    """
    day = doc.get("date")
    company = doc.get("company")
    if not day or not company:
        raise frappe.ValidationError("A cashier close needs a business date and a company")
    day = _strict_business_day(day)
    if _date.fromisoformat(day) > _date.fromisoformat(str(frappe.utils.today())):
        raise frappe.ValidationError("A cashier close cannot cover a future business day")
    rows = list(doc.get("accounts") or [])
    if not rows:
        raise frappe.ValidationError("A cashier close needs at least one drawer")
    if len(rows) > MAX_DRAWERS:
        raise frappe.ValidationError(
            f"A cashier close covers at most {MAX_DRAWERS} drawers")
    drawers = {row["name"]: row.get("account_type") for row in cash_drawers(company)}
    seen = set()
    # A signed close covers every postable physical Cash account, never just
    # selected drawers; bank balances need statement reconciliation.
    if len(drawers) > MAX_DRAWERS:
        raise frappe.ValidationError("Too many enabled cash drawers for this supported close")
    total_expected = 0.0
    total_counted = 0.0
    for row in rows:
        account = row.get("account")
        if not account or account not in drawers:
            raise frappe.ValidationError(
                f"{account or 'A drawer'} is not a Cash account of {company}")
        if account in seen:
            raise frappe.ValidationError(f"{account} is counted twice in one close")
        seen.add(account)
        expected = _stored_money(row.get("expected_amount"), f"Expected amount for {account}")
        counted = _counted(row.get("counted_amount"), f"Counted amount for {account}")
        stored_variance = _stored_money(row.get("variance"), f"Variance for {account}")
        variance = round(counted - expected, 2)
        if abs(variance - stored_variance) > TOLERANCE:
            raise frappe.ValidationError(
                f"The variance recorded for {account} does not equal counted minus expected")
        if abs(variance) > TOLERANCE and not (row.get("note") or "").strip():
            raise frappe.ValidationError(
                f"Explain the {variance:.2f} variance for {account} before closing")
        total_expected += expected
        total_counted += counted
    if seen != set(drawers):
        raise frappe.ValidationError("Cashier close must include every enabled Cash drawer")
    if abs(_stored_money(doc.get("total_expected"), "Close total expected") - round(total_expected, 2)) > TOLERANCE:
        raise frappe.ValidationError("The close total expected does not match its drawers")
    if abs(_stored_money(doc.get("total_counted"), "Close total counted") - round(total_counted, 2)) > TOLERANCE:
        raise frappe.ValidationError("The close total counted does not match its drawers")
    if abs(_stored_money(doc.get("total_variance"), "Close total variance")
           - round(total_counted - total_expected, 2)) > TOLERANCE:
        raise frappe.ValidationError("The close total variance does not match its drawers")


def guard(doc, method=None):
    """Document seam: command-only writes, then the close's own soundness."""
    assert_command_context()
    validate_close(doc)


def _closing_window(day):
    """The owner's backdate bound: the newest/oldest day a close may cover."""
    terms = billing_policies.governing_billing_terms()
    if not terms:
        raise frappe.ValidationError(
            "No active billing policy governs cash closes; the Course Owner "
            "must configure one first")
    today = _date.fromisoformat(str(frappe.utils.today()))
    posted = _date.fromisoformat(str(day))
    if posted > today:
        raise frappe.ValidationError("A cashier close cannot cover a future business day")
    if (today - posted).days > int(terms["max_backdate_days"]):
        raise frappe.ValidationError(
            "The business day is older than the billing policy's closing window")
    return terms


def verify_submitted_cash_close(name, company, day, actor, prepared):
    """Re-read the committed-intent header and child snapshot from MariaDB.

    Never mark this close successful based only on the in-memory Frappe Doc.
    A forged, missing, duplicated, or truncated drawer snapshot is a failure.
    No GL movement is posted by this control document.
    """
    stored = frappe.db.get_value(
        DAY, name,
        ["docstatus", "company", "date", "cashier", "reconciled_on",
         "total_expected", "total_counted", "total_variance"],
        as_dict=True)
    if (not stored or int(stored.get("docstatus") or 0) != 1
            or stored.get("company") != company
            or str(stored.get("date")) != day
            or stored.get("cashier") != actor):
        raise frappe.ValidationError(
            "The stored cash close is not submitted for the expected company, day and actor")
    if cash_close_identity_issue(stored, day):
        raise frappe.ValidationError(
            "The stored cash close has an invalid cashier or reconciliation time")
    actual = frappe.db.get_all(
        COUNT,
        filters={"parent": name, "parenttype": DAY},
        fields=["account", "expected_amount", "counted_amount", "variance", "note"],
        limit_page_length=MAX_DRAWERS + 1,
    )
    wanted = {row["account"]: row for row in prepared}
    if (len(actual or []) != len(prepared)
            or len(wanted) != len(prepared)
            or {row.get("account") for row in (actual or [])} != set(wanted)):
        raise frappe.ValidationError(
            "Stored cash close drawers differ from the submitted count")
    for row in actual:
        expected = wanted[row["account"]]
        for key in ("expected_amount", "counted_amount", "variance"):
            saved_value = _stored_money(row.get(key), f"Stored {key}")
            if abs(saved_value - expected[key]) > TOLERANCE:
                raise frappe.ValidationError(
                    f"Stored cash close amount differs for {row['account']}")
        if (row.get("note") or "").strip() != expected["note"]:
            raise frappe.ValidationError(
                f"Stored cash close explanation differs for {row['account']}")
    for field, wanted_total in (
        ("total_expected", round(sum(row["expected_amount"] for row in prepared), 2)),
        ("total_counted", round(sum(row["counted_amount"] for row in prepared), 2)),
        ("total_variance", round(sum(row["variance"] for row in prepared), 2)),
    ):
        actual_total = _stored_money(stored.get(field), f"Stored {field}")
        if abs(actual_total - wanted_total) > TOLERANCE:
            raise frappe.ValidationError(
                f"Stored cash close {field} does not match its drawers")
    return stored


@frappe.whitelist(methods=["POST"])
def reconcile_cashier_day(request_key, company, date, counts):
    """Record one cashier day close against the native ledger.

    ``counts`` is a list of ``{account, counted_amount, note}``. The expected
    amount is computed here from the ledger; the caller cannot supply it.
    """
    # Frappe's HTTP form encoding may deliver an array as a serialized JSON
    # string. Treat that as a transport detail, not a second public schema.
    # Reject oversized payloads and non-lists before obtaining any locks.
    if isinstance(counts, str):
        if len(counts) > 20000:
            raise frappe.ValidationError("Cash drawer count request is too large")
        try:
            import json
            counts = json.loads(counts)
        except (ValueError, TypeError) as exc:
            raise frappe.ValidationError("Cash drawer counts are invalid") from exc
    if not isinstance(counts, list):
        raise frappe.ValidationError("Cash drawer counts must be a list")
    if len(counts) > MAX_DRAWERS:
        raise frappe.ValidationError("Too many cash drawers in this close")
    def work(actor):
        day = _strict_business_day(date)
        if not isinstance(company, str) or not company or len(company) > 140:
            raise frappe.ValidationError("A company is required")
        if not frappe.db.exists(COMPANY, company):
            raise frappe.ValidationError("Unknown company")
        # Company scope is the native User Permission, not a courtesy of the
        # desk: a cashier restricted to one company must not close another's
        # drawer, and the ledger reads below are raw SQL that Frappe's own
        # permission layer would not filter for us.
        if not _company_permitted(company):
            raise frappe.PermissionError(
                f"You are not permitted to record a cash close for {company}")
        # Lock the Company as the serialization root before checking
        # balances or existing closes; two concurrent first closes cannot
        # both pass an empty day-query for the same company.
        frappe.db.sql("select name from `tabCompany` where name=%s for update", (company,))
        if not isinstance(counts, list) or not counts:
            raise frappe.ValidationError("Record the counted amount for at least one drawer")
        if len(counts) > MAX_DRAWERS:
            raise frappe.ValidationError(
                f"A cashier close covers at most {MAX_DRAWERS} drawers")
        _closing_window(day)

        account_rows = cash_drawers(company)
        drawers = {row["name"]: row.get("account_type") for row in account_rows}
        if not drawers:
            raise frappe.ValidationError(
                f"{company} has no Cash account to reconcile")
        currency_issue = cash_currency_issue(company, account_rows)
        if currency_issue:
            raise frappe.ValidationError(currency_issue)
        if len(drawers) > MAX_DRAWERS:
            raise frappe.ValidationError("More enabled drawers exist than this close supports")
        prepared = {}
        for entry in counts:
            if not isinstance(entry, dict):
                raise frappe.ValidationError("Each drawer needs an account and a counted amount")
            account = entry.get("account")
            if not isinstance(account, str) or account not in drawers:
                raise frappe.ValidationError(
                    f"{account or 'A drawer'} is not a Cash account of {company}")
            if account in prepared:
                raise frappe.ValidationError(f"{account} is counted twice in one close")
            counted = _counted(entry.get("counted_amount"), f"Counted amount for {account}")
            note = entry.get("note") or ""
            if not isinstance(note, str) or len(note) > 500:
                raise frappe.ValidationError(f"Explanation for {account} is too long")
            prepared[account] = {"counted": counted, "note": note.strip()}
        if set(prepared) != set(drawers):
            raise frappe.ValidationError(
                "The close must count every enabled Cash drawer for this company")

        # Serialize closes for the same company/day, then refuse a duplicate.
        existing = frappe.db.sql(
            """select name from `tabTH Cashier Day`
               where company = %s and `date` = %s and docstatus < 2
               for update""",
            (company, day),
        )
        if existing:
            raise frappe.ValidationError(
                "This business day is already closed for this company; a "
                "submitted close is never overwritten")

        # The Company row lock serializes competing close commands, but it
        # does NOT serialize ordinary native cash-ledger postings.
        # Capture the audit boundary BEFORE the native cash-GL balance reads:
        # a concurrently created posting must not receive an apparent
        # pre-close creation time merely because the close document was built
        # after the balances were read. This is a conservative drift signal,
        # not a substitute for an accounting period lock.
        ledger_snapshot_started = frappe.utils.now_datetime()
        balances = {row["account"]: row for row in
                    drawer_balances(company, sorted(prepared), day)}
        rows = []
        for account in sorted(prepared):
            expected = balances[account]["closing"]
            counted = prepared[account]["counted"]
            variance = round(counted - expected, 2)
            note = prepared[account]["note"]
            if abs(variance) > TOLERANCE and not note:
                raise frappe.ValidationError(
                    f"Explain the {variance:.2f} variance for {account} before closing")
            rows.append({
                "account": account,
                "account_type": drawers[account],
                "expected_amount": expected,
                "counted_amount": counted,
                "variance": variance,
                "note": note,
            })

        doc = frappe.get_doc(dict(
            doctype=DAY,
            naming_series=DAY_SERIES,
            date=day, company=company, cashier=actor,
            reconciled_on=ledger_snapshot_started,
            total_expected=round(sum(row["expected_amount"] for row in rows), 2),
            total_counted=round(sum(row["counted_amount"] for row in rows), 2),
            total_variance=round(sum(row["variance"] for row in rows), 2),
            accounts=rows,
            synthetic=record_synthetic_flag(),
        ))
        doc.flags.ignore_permissions = True
        doc.insert(ignore_permissions=True)
        doc.flags.ignore_permissions = True
        doc.submit()
        stored = verify_submitted_cash_close(doc.name, company, day, actor, rows)
        result = {
            "cashier_day": doc.name, "company": company, "date": day,
            "cashier": actor,
            "total_expected": round(float(stored.total_expected), 2),
            "total_counted": round(float(stored.total_counted), 2),
            "total_variance": round(float(stored.total_variance), 2),
            "drawers": rows,
        }
        return result, dict(
            target=doc.name,
            after_hash=digest([company, day, actor,
                               [(row["account"], row["counted_amount"])
                                for row in rows]]))

    return _execute("reconcile_cashier_day", request_key,
                    {"company": company, "date": date, "counts": counts}, work)


def _resolve_companies(companies):
    """The companies to read: an explicit (already scoped) list, or all.

    Callers that serve a person must pass the native Company User Permission
    scope (the desk does); the default is the configuration/readiness use.
    """
    if companies is not None:
        return [name for name in dict.fromkeys(companies)
                if name and _company_permitted(name)]
    # Read one row past the supported scope: a 51st company must raise an
    # explicit error, never silently vanish from cashier_position /
    # cashier_history because the page ended at 50.
    rows = (frappe.db.get_all(COMPANY, fields=["name"],
                              limit_page_length=_COMPANY_SCOPE_LIMIT + 1) or [])
    if len(rows) > _COMPANY_SCOPE_LIMIT:
        raise frappe.ValidationError(
            "Company scope exceeds the supported limit of "
            f"{_COMPANY_SCOPE_LIMIT} companies; narrow the scope or contact "
            "an administrator")
    return [row.get("name") for row in rows
            if row.get("name") and _company_permitted(row.get("name"))]


def _balance_drift_after_close(snapshot, current):
    """Compare each stored drawer with its current native GL balance.

    A native cancellation may flip an existing GL Entry's is_cancelled flag
    without inserting a newer active entry. Offset movements between drawers
    can also leave the company total unchanged. Neither case is detected by
    checking only post-close GL creation timestamps.
    """
    saved = {}
    for row in snapshot:
        account = row.get("account")
        if not isinstance(account, str) or not account or account in saved:
            return True
        try:
            saved[account] = _stored_money(
                row.get("expected_amount"), f"Stored close amount for {account}")
        except frappe.ValidationError:
            return True
    current_by_account = {row["account"]: row.get("closing") for row in current}
    if (not saved or len(snapshot) != len(saved)
            or len(current_by_account) != len(current)
            or set(saved) != set(current_by_account)):
        return True
    try:
        return any(
            abs(saved[name] - _stored_money(
                current_by_account[name], f"Current GL amount for {name}")) > TOLERANCE
            for name in saved
        )
    except frappe.ValidationError:
        return True


def cash_close_identity_issue(parent, day):
    """A submitted cash-control snapshot needs its attributed actor and time.

    Saved money can add up while the signed control's cashier identity or
    reconciliation timestamp is missing/corrupted. Treat such a record as an
    audit exception, not an ordinary balanced close. No historical rewrites.
    """
    actor = parent.get("cashier")
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 140:
        return True
    try:
        business_day = _date.fromisoformat(str(day))
        reconciled = _datetime.fromisoformat(str(parent.get("reconciled_on")))
        observed_now = _datetime.fromisoformat(str(frappe.utils.now_datetime()))
    except (TypeError, ValueError, OverflowError):
        return True
    # Native Frappe/MariaDB Datetime values are site-local and offset-naive.
    # An injected offset must not raise TypeError on comparisons or permit a
    # fabricated future close-time to hide GL entries created after closure.
    if reconciled.tzinfo is not None or observed_now.tzinfo is not None:
        return True
    return reconciled.date() < business_day or reconciled > observed_now


def historical_cash_drift(company, day, reconciled_on, snapshot):
    """Detect stale saved cash balances without relying on today's drawers.

    A historical close can become stale after a backdated native GL posting
    or a cancellation, even when its stored parent/child sums still agree.
    Perform ONE bounded, account-grouped GL read per historic close. Include
    creation-after-close evidence: offsetting new entries can leave balances
    unchanged but still require an auditor.
    """
    accounts = sorted({row.get("account") for row in snapshot})
    if not accounts or len(accounts) != len(snapshot) or len(accounts) > MAX_DRAWERS:
        return True
    placeholders = ", ".join(["%s"] * len(accounts))
    try:
        entries = frappe.db.sql(
            f"""select account,
                       coalesce(sum(case when is_cancelled = 0
                                         then debit - credit else 0 end), 0)
                           as closing,
                       coalesce(sum(case when is_cancelled = 0
                                             and creation > %s
                                         then 1 else 0 end), 0)
                           as late_postings,
                       coalesce(sum(case when is_cancelled = 1
                                             and modified > %s
                                         then 1 else 0 end), 0)
                           as late_cancellations
                from `tabGL Entry`
                where company = %s and posting_date <= %s
                  and account in ({placeholders})
                group by account""",
            (reconciled_on, reconciled_on, company, day, *accounts),
            as_dict=True,
        )
        ledger = {item["account"]: item for item in entries or []}
        if len(ledger) != len(entries or []):
            return True
        return any(
            abs(_stored_money(row.get("expected_amount"), "Stored expected cash")
                - _stored_money(ledger.get(row["account"], {}).get("closing", 0),
                                "Current historical cash ledger")) > TOLERANCE
            or bool(int(ledger.get(row["account"], {}).get("late_postings") or 0))
            or bool(int(ledger.get(row["account"], {}).get("late_cancellations") or 0))
            for row in snapshot
        )
    except (frappe.ValidationError, ValueError, TypeError, KeyError, OverflowError):
        # A failed/malformed audit read must never qualify the close as Balanced.
        return True


def drawer_variance_recorded(rows):
    """A zero net difference never hides opposing short/over cash drawers.

    Missing or malformed snapshot rows must not be labelled Balanced.
    """
    if not rows:
        return True
    for row in rows:
        try:
            variance = _stored_money(
                row.get("variance"), "Recorded cash drawer variance")
        except frappe.ValidationError:
            return True
        if abs(variance) > TOLERANCE:
            return True
    return False


def cash_snapshot_amount_issue(snapshot, parent):
    """Verify each stored drawer's variance and its signed parent totals.

    Never display a submitted control record as reconciled merely because
    the stored parent says zero. Missing, nonfinite or conflicting data
    requires an auditor to inspect the immutable source document.
    """
    if not snapshot or len(snapshot) > MAX_DRAWERS:
        return True
    seen = set()
    totals = {"total_expected": 0.0, "total_counted": 0.0,
              "total_variance": 0.0}
    try:
        for row in snapshot:
            account = row.get("account")
            if not isinstance(account, str) or not account or account in seen:
                return True
            seen.add(account)
            expected = _stored_money(row.get("expected_amount"),
                                     f"Stored expected for {account}")
            counted = _counted(row.get("counted_amount"),
                               f"Stored counted for {account}")
            variance = _stored_money(row.get("variance"),
                                     f"Stored variance for {account}")
            if abs(round(counted - expected, 2) - variance) > TOLERANCE:
                return True
            # A nonzero physical shortage or overage without its recorded
            # explanation is not a valid audit trail, even if arithmetic and
            # signed parent totals still agree. Do not rewrite the close.
            note = row.get("note")
            if abs(variance) > TOLERANCE and (
                    not isinstance(note, str) or not note.strip()):
                return True
            totals["total_expected"] += expected
            totals["total_counted"] += counted
            totals["total_variance"] += variance
        return any(
            abs(_stored_money(parent.get(key), f"Stored {key}")
                - round(value, 2)) > TOLERANCE
            for key, value in totals.items())
    except (frappe.ValidationError, ValueError, TypeError):
        return True


def cashier_position(day=None, companies=None):
    """Read-only drawer position and close state, for the finance desk.

    Returns one row per native physical Cash account with opening/movement/closing
    and the day's close (if any), plus a drift flag when a close no longer
    matches the ledger. No writes, no owned arithmetic beyond addition.
    """
    day = str(day or frappe.utils.today())
    companies = _resolve_companies(companies)
    out = []
    for name in companies:
        drawers = cash_drawers(name)
        # Even if the last active Cash account is later disabled, a submitted
        # close for this day remains an auditable financial control. Read the
        # close BEFORE deciding whether to omit an empty, open company.
        closes = frappe.db.get_all(
            DAY,
            filters={"company": name, "date": day, "docstatus": 1},
            fields=["name", "total_expected", "total_counted", "total_variance",
                    "cashier", "reconciled_on"],
            order_by="creation desc",
            # Read one extra close: a duplicate submitted company/day must
            # never be silently hidden by a one-row status projection.
            limit_page_length=2,
        )
        close = dict(closes[0]) if closes else None
        if not drawers and not close:
            continue
        currency_issue = cash_currency_issue(name, drawers) if drawers else ""
        balances = drawer_balances(name, [row["name"] for row in drawers], day)
        multiple_submitted_closes = len(closes or []) > 1
        drift = False
        has_drawer_variance = False
        # There is no current physical Cash account to reconcile against this
        # saved close. Keep it visible, but never present it as validated Closed.
        integrity_review = (multiple_submitted_closes
                            or bool(close and not drawers)
                            or bool(close and cash_close_identity_issue(close, day)))
        if close:
            # Re-check every drawer against the immutable close snapshot.
            # Cancelled historical postings may change balances without a
            # later active GL row, and opposite movements may offset in total.
            saved_rows = frappe.db.get_all(
                COUNT,
                filters={"parent": close["name"], "parenttype": DAY},
                fields=["account", "expected_amount", "counted_amount",
                        "variance", "note"],
                limit_page_length=MAX_DRAWERS + 1,
            )
            has_drawer_variance = drawer_variance_recorded(saved_rows or [])
            integrity_review = (integrity_review
                                or cash_snapshot_amount_issue(saved_rows or [], close))
            drift = _balance_drift_after_close(saved_rows or [], balances)
            # A bank-only posting is not physical cash drift. Check only
            # configured Cash drawers: with none active, an empty SQL IN ()
            # would be invalid, and the saved close is already Integrity review.
            if drawers:
                placeholders = ", ".join(["%s"] * len(drawers))
                drift = drift or bool(frappe.db.sql(
                    f"""select 1 from `tabGL Entry`
                        where company = %s and posting_date <= %s
                          and account in ({placeholders})
                          and ((is_cancelled = 0 and creation > %s)
                               or (is_cancelled = 1 and modified > %s))
                        limit 1""",
                    (name, day, *(row["name"] for row in drawers),
                     close["reconciled_on"], close["reconciled_on"]),
                ))
                # A post-close change to a GL amount moves the current
                # ledger closing even when no new row is created. Compare
                # the current closing total with the stored close total:
                # a mismatch is drift even if every saved drawer row still
                # matches its own account (e.g. the stored parent total was
                # altered, or a drawer balance moved without a new row).
                try:
                    current_total = round(sum(
                        float(row.get("closing") or 0) for row in balances), 2)
                    stored_total = _stored_money(
                        close.get("total_expected"), "Stored close total")
                    drift = drift or abs(current_total - stored_total) > TOLERANCE
                except frappe.ValidationError:
                    drift = True
        out.append({
            "company": name,
            "date": day,
            "currency_issue": currency_issue,
            "drawers": balances,
            "close": close,
            "drift": drift,
            "drawer_variance": has_drawer_variance,
            "integrity_review": integrity_review,
        })
    return out


def cashier_history(companies=None, limit=MAX_HISTORY):
    """Read-only, immutable past closes; current drawer membership is NOT history.

    A new Cash account or an old disabled Cash account must not invalidate
    a valid earlier day. Verify the actual saved account identities and all
    recorded totals. No historic account membership snapshot exists for
    arbitrary missing zero-balance drawers, so do not claim to prove one.
    """
    filters = {"docstatus": 1}
    resolved = _resolve_companies(companies)
    filters["company"] = ["in", resolved] if resolved else ["in", [""]]
    rows = frappe.db.get_all(
        DAY,
        filters=filters,
        fields=["name", "date", "company", "cashier", "total_expected",
                "total_counted", "total_variance", "reconciled_on"],
        order_by="date desc, creation desc",
        limit_page_length=min(max(int(limit), 0), MAX_HISTORY),
    )
    return _validate_cash_history(rows, MAX_HISTORY)


def cashier_period_history(company, first_day, last_day):
    """Complete authorized header slice for at most one month, not a preview."""
    start, end = _date.fromisoformat(str(first_day)), _date.fromisoformat(str(last_day))
    if not 0 <= (end - start).days <= 30:
        raise frappe.ValidationError("Select a cash control period of at most 31 days.")
    if not company or not _company_permitted(company):
        raise frappe.PermissionError("Selected cash control company is outside your scope.")
    filters = {"docstatus": 1, "company": company,
               "date": ["between", [start.isoformat(), end.isoformat()]]}
    rows = frappe.get_list(
        DAY, filters=filters,
        fields=["name", "date", "company", "cashier", "total_expected",
                "total_counted", "total_variance", "reconciled_on"],
        order_by="date desc, creation desc", limit_page_length=32,
    )
    if len(rows) > 31:
        raise frappe.ValidationError("Too many submitted closes for one month; review duplicate documents.")
    if frappe.db.count(DAY, filters=filters) != len(rows):
        raise frappe.PermissionError("Complete authorized cash close coverage is unavailable.")
    return _validate_cash_history(rows, 31)


def _validate_cash_history(rows, max_rows):
    """Validate native saved counts using the shared historical integrity rules."""
    history = [dict(row) for row in (rows or [])]
    if not history:
        return history
    # A second submitted close for the same Company/day invalidates BOTH
    # historical records, not only the active daily desk projection. Query
    # beyond the displayed history page so an older duplicate is still seen.
    # All values are bound; the scopes and date sets are bounded by max_rows.
    company_names = sorted({row["company"] for row in history})
    business_dates = sorted({str(row["date"]) for row in history})
    company_marks = ", ".join(["%s"] * len(company_names))
    date_marks = ", ".join(["%s"] * len(business_dates))
    duplicate_rows = frappe.db.sql(
        f"""select company, `date`
               from `tabTH Cashier Day`
               where docstatus = 1
                 and company in ({company_marks})
                 and `date` in ({date_marks})
               group by company, `date`
               having count(*) > 1""",
        tuple(company_names + business_dates),
        as_dict=True,
    )
    duplicate_days = {
        (entry["company"], str(entry["date"])) for entry in duplicate_rows or []
    }
    names = [row["name"] for row in history]
    child_rows = frappe.db.get_all(
        COUNT,
        filters={"parenttype": DAY, "parent": ["in", names]},
        fields=["parent", "account", "expected_amount", "counted_amount",
                "variance", "note"],
        limit_page_length=max_rows * MAX_DRAWERS + 1,
    )
    by_parent = {name: [] for name in names}
    for child in child_rows or []:
        if child.get("parent") in by_parent:
            by_parent[child["parent"]].append(child)
    truncated = len(child_rows or []) > max_rows * MAX_DRAWERS
    historical_accounts = {
        child.get("account") for child in child_rows or []
        if isinstance(child.get("account"), str) and child.get("account")
    }
    # Account records include disabled accounts: they were still legitimate
    # cash drawers at the time of a historic close.
    account_rows = (frappe.db.get_all(
        ACCOUNT,
        filters={"name": ["in", sorted(historical_accounts)]},
        fields=["name", "company", "account_type", "root_type",
                "account_currency"],
        limit_page_length=max_rows * MAX_DRAWERS + 1,
    ) if historical_accounts else [])
    accounts = {a["name"]: a for a in account_rows or []}
    companies_currency = {}
    for row in history:
        company = row.get("company")
        if company not in companies_currency:
            companies_currency[company] = frappe.db.get_value(
                COMPANY, company, "default_currency")
        base = companies_currency[company]
        snapshot = by_parent[row["name"]]
        seen = [child.get("account") for child in snapshot]
        integrity_issue = (
            (company, str(row["date"])) in duplicate_days
            or cash_close_identity_issue(row, row.get("date"))
            or truncated or not snapshot or len(snapshot) > MAX_DRAWERS
            or len(seen) != len(set(seen)) or not base
        )
        for account in seen:
            detail = accounts.get(account)
            if (not detail or detail.get("company") != company
                    or detail.get("account_type") != "Cash"
                    or detail.get("root_type") != "Asset"
                    or (detail.get("account_currency") or base) != base):
                integrity_issue = True
        # Parent-child net and individual per-drawer arithmetic must both
        # agree. Separate account-identity checks remain above.
        integrity_issue = integrity_issue or cash_snapshot_amount_issue(
            snapshot, row)
        row["integrity_review"] = integrity_issue
        row["drawer_variance"] = drawer_variance_recorded(snapshot)
        row["drift"] = (
            historical_cash_drift(company, str(row["date"]),
                                  row.get("reconciled_on"), snapshot)
            if not integrity_issue else False
        )
    return history


def day_window_hint():
    """The closing window in plain language, for the desk's next-action text."""
    terms = billing_policies.governing_billing_terms()
    if not terms:
        return ""
    return f"{terms['max_backdate_days']} days"
