"""Complete calendar projection of validated native cash-control documents."""
from datetime import date, timedelta

from toefl_house.finance.period_reporting import amount
from toefl_house.finance.shamsi import gregorian_to_shamsi, month_bounds


def monthly_cash_rows(company, period, as_of, history):
    start, end = month_bounds(period)
    end = min(end, date.fromisoformat(str(as_of)))
    if end < start:
        raise ValueError("Future Solar Hijri month has no elapsed cash control days.")
    by_day = {}
    names = set()
    for row in history:
        when = date.fromisoformat(str(row["date"]))
        name = row.get("name")
        if (row.get("company") != company or not isinstance(name, str)
                or not name or name in names or not start <= when <= end):
            raise ValueError("Invalid native cash close identity or period scope.")
        names.add(name)
        by_day.setdefault(when, []).append(row)
    result = []
    day = start
    while day <= end:
        jy, jm, jd = gregorian_to_shamsi(day)
        item = {"date": day.isoformat(), "solar_date": f"{jy:04d}-{jm:02d}-{jd:02d}",
                "weekday": day.strftime("%A"), "close": None,
                "expected": None, "counted": None, "variance": None}
        closes = by_day.get(day, [])
        if not closes:
            item["state"] = ("Friday - no submitted count" if day.weekday() == 4
                             else "No submitted count")
        elif len(closes) != 1:
            item["state"] = "Duplicate closes - review"
        else:
            row = closes[0]
            item["close"] = row["name"]
            if row.get("integrity_review") is not False:
                item["state"] = "Integrity review"
            elif row.get("drift") is not False:
                item["state"] = "Ledger drift - review"
            else:
                try:
                    raw = [row.get(field) for field in
                           ("total_expected", "total_counted", "total_variance")]
                    if any(x is None or isinstance(x, bool) for x in raw):
                        raise ValueError("Missing cash figures")
                    expected, counted, variance = [amount(x) for x in raw]
                    if counted < 0 or counted - expected != variance:
                        raise ValueError("Cash control arithmetic mismatch")
                    item.update(expected=expected, counted=counted, variance=variance)
                    item["state"] = ("Variance review" if row.get("drawer_variance") is not False
                                     or variance else "Balanced")
                except (ValueError, ArithmeticError):
                    item["state"] = "Integrity review"
        result.append(item)
        day += timedelta(days=1)
    return result
