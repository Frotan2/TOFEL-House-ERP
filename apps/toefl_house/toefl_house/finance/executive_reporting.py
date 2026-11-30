"""Read-only executive facts from the existing native cash projections.

No financial documents, GL entries or independent balances are created.
Current-drawer ledger movements are not revenue, expenses or external cash
flows: internal drawer transfers can affect the underlying entries.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from toefl_house.finance import shamsi

CENT = Decimal("0.01")


def _money(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Missing or invalid money")
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Nonfinite money")
        return number.quantize(CENT)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Invalid money") from exc


def _sum(rows, field):
    return sum((_money(row.get(field)) for row in rows), Decimal("0.00"))


def _identities(rows):
    names = [row.get("account") for row in rows]
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("Missing cash account identity")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate cash account identity")
    return set(names)


def _fact(company, label, value, definition, owner=None):
    return {
        "label": f"{company} | {label}", "value": value,
        "definition": definition, "owner": owner,
    }


def _format(value):
    return f"{value:,.2f} (base currency)"


def _status(row):
    if row.get("currency_issue"):
        return "Cash-account review"
    if row.get("integrity_review"):
        return "Integrity review"
    if row.get("drift"):
        return "Ledger drift"
    if "close" in row and not row.get("close"):
        return "Open"
    close = row.get("close", row)
    try:
        expected = _money(close.get("total_expected"))
        counted = _money(close.get("total_counted"))
        variance = _money(close.get("total_variance"))
        if counted - expected != variance:
            return "Integrity review"
    except (ValueError, InvalidOperation):
        return "Integrity review"
    if row.get("drawer_variance") or variance != 0:
        return "Variance review"
    return "Balanced"


def executive_cash_facts(day, positions, history, opening_reader=None):
    """Return today's and month-to-date facts, scoped to each company.

    opening_reader(company, accounts, first_day) is an optional authorized
    native ledger read. The bounded close history is evidence of observed
    closes only, not an assertion of full operating-day coverage.
    """
    end = date.fromisoformat(str(day))
    period = shamsi.month_key(end.isoformat())
    start, _ = shamsi.month_bounds(period)
    title = shamsi.solar_month_label(period)
    daily, monthly = [], []
    for position in positions:
        company = position.get("company")
        if not company:
            continue
        state = _status(position)
        control = _fact(
            company, "Daily cash control", state,
            "Submitted physical count and native cash ledger integrity; "
            "individual drawer differences are never netted away.",
            "Finance Auditor" if state not in ("Open", "Balanced") else "Finance Officer",
        )
        daily.append(control)
        drawers = position.get("drawers") or []
        try:
            if state in ("Cash-account review", "Integrity review"):
                raise ValueError("Cash control not trustworthy")
            accounts = _identities(drawers)
            opening = _sum(drawers, "opening")
            movement = _sum(drawers, "movement")
            closing = _sum(drawers, "closing")
            if opening + movement != closing or any(
                _money(row.get("opening")) + _money(row.get("movement"))
                != _money(row.get("closing")) for row in drawers
            ):
                raise ValueError("Cash roll-forward mismatch")
        except (ValueError, InvalidOperation):
            if state != "Cash-account review":
                control["value"] = "Integrity review"
                control["owner"] = "Finance Auditor"
            daily.append(_fact(company, "Daily ledger position", "Unavailable",
                               "Review native drawer scope and ledger integrity.", "Finance Auditor"))
            monthly.append(_fact(company, f"{title} cash movement", "Unavailable",
                                 "Current drawer scope could not be verified.", "Finance Auditor"))
            continue
        for label, value, definition in (
            ("Opening cash", opening, "Native GL balance before today for enabled physical drawers."),
            ("Net cash movement today", movement, "Native GL change today; not profit or gross receipts."),
            ("Expected closing cash", closing, "Current native GL balance; not the physical count."),
        ):
            daily.append(_fact(company, label, _format(value), definition))
        if closing < 0:
            daily.append(_fact(company, "Management action", "Investigate negative cash balance",
                               "Check missing, duplicate or misclassified native postings.", "Finance Officer"))
        close = position.get("close")
        if close and not position.get("drift"):
            try:
                expected = _money(close.get("total_expected"))
                counted = _money(close.get("total_counted"))
                variance = _money(close.get("total_variance"))
                if counted - expected != variance or expected != closing:
                    raise ValueError("Count mismatch")
                daily.append(_fact(company, "Physical cash counted", _format(counted),
                                   "Actual submitted count, not inferred from GL."))
                daily.append(_fact(company, "Recorded net variance", _format(variance),
                                   "Counted minus expected. Review individual drawer variances separately."))
            except (ValueError, InvalidOperation):
                control["value"] = "Integrity review"
                control["owner"] = "Finance Auditor"
                daily.append(_fact(company, "Physical cash counted", "Review required",
                                   "Submitted count does not reconcile to the current ledger.", "Finance Auditor"))
        else:
            daily.append(_fact(company, "Physical cash counted", "Not verified",
                               "No current reliable physical count; do not substitute expected cash."))
        if opening_reader is None:
            monthly.append(_fact(company, f"{title} cash movement", "Unavailable",
                                 "Native GL read permission is required."))
            continue
        try:
            rows = opening_reader(company, sorted(accounts), start.isoformat())
            if _identities(rows) != accounts:
                raise ValueError("Monthly drawer scope mismatch")
            first = _sum(rows, "opening")
        except (ValueError, InvalidOperation):
            monthly.append(_fact(company, f"{title} cash movement", "Unavailable",
                                 "Month-opening data is incomplete.", "Finance Auditor"))
            continue
        for label, value in (
            ("Opening cash", first), ("Net movement to date", closing - first),
            ("Current ledger cash", closing),
        ):
            monthly.append(_fact(
                company, f"{title} {label}", _format(value),
                f"{start.isoformat()} to {end.isoformat()}, enabled drawers today only. "
                "Excludes bank balances and historical disabled drawers; not a profit statement.",
            ))

    # The existing history is a bounded preview. A missing date does not
    # establish a missing close or holiday; do not manufacture a denominator.
    observed = {}
    for row in history:
        company = row.get("company")
        if not company:
            continue
        try:
            when = date.fromisoformat(str(row.get("date")))
        except ValueError:
            continue
        if start <= when <= end:
            key = (company, when)
            observed.setdefault(key, []).append(row)
    for company in sorted({key[0] for key in observed} | {
        row["company"] for row in positions if row.get("company")
    }):
        groups = [rows for (name, _day), rows in observed.items() if name == company]
        flagged = sum(
            len(rows) != 1 or _status(rows[0]) != "Balanced"
            for rows in groups
        )
        monthly.append(_fact(
            company, f"{title} observed close days", len(groups),
            "Distinct dates in the bounded native close history; not full-month coverage.",
        ))
        monthly.append(_fact(
            company, f"{title} observed days requiring review", flagged,
            "Observed dates with duplicate, drift, integrity or drawer-variance flags. "
            "No conclusion about dates outside the preview.", "Finance Auditor",
        ))
    return daily, monthly
