"""Solar Hijri management P&L over verified native statement summaries."""
from datetime import date
from decimal import Decimal

from toefl_house.finance.period_reporting import amount
from toefl_house.finance.shamsi import month_bounds, month_key


def _money(value):
    if value is None or isinstance(value, bool):
        raise ValueError("Native financial summary is missing or invalid.")
    return amount(value)


def annual_profit_rows(year, as_of, currency, native_summary):
    """Use twelve exact solar month slices at most; never infer revenue from cash.

    native_summary(start, end) must return the native income, expense and
    profit totals in this currency under the caller's native permissions.
    Partial current month is explicitly labelled, future months are omitted.
    """
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError("Select a valid Solar Hijri year.")
    cutoff = date.fromisoformat(str(as_of))
    if not isinstance(currency, str) or not currency:
        raise ValueError("Company currency is required.")
    rows = []
    for month in range(1, 13):
        period = f"{year:04d}-{month:02d}"
        start, full_end = month_bounds(period)
        if start > cutoff:
            break
        end = min(full_end, cutoff)
        native = native_summary(start.isoformat(), end.isoformat())
        if native.get("currency") != currency:
            raise ValueError("Native statement currency mismatch.")
        income = _money(native.get("income"))
        expense = _money(native.get("expense"))
        profit = _money(native.get("profit"))
        # Native ERPNext rounds intermediate account totals at three decimals.
        # One cent tolerance is solely for display rounding, never an adjustment.
        if abs(income - expense - profit) > Decimal("0.01"):
            raise ValueError("Native profit and loss summary does not reconcile.")
        complete = end == full_end
        previous = rows[-1] if rows else None
        comparable = complete and previous and previous["status"] == "Elapsed"
        margin = (profit * 100 / income).quantize(Decimal("0.01")) if income > 0 else None
        change = None
        if comparable and previous["income"] > 0:
            change = ((income - previous["income"]) * 100 /
                      previous["income"]).quantize(Decimal("0.01"))
        rows.append({"period": period, "from_date": start.isoformat(),
                     "to_date": end.isoformat(), "status": "Elapsed" if complete else "Partial",
                     "income": income, "expense": expense, "profit": profit,
                     "margin_pct": margin, "income_change_pct": change, "currency": currency})
    if not rows:
        raise ValueError("Future Solar Hijri year has no elapsed months.")
    return rows


def selected_year(value):
    return int(month_key(value).split("-")[0])
