"""Permission-gated full Solar Hijri calendar of native cash closes."""
from datetime import date
from decimal import Decimal

import frappe
from frappe.utils import today

from toefl_house.finance import cashier, shamsi
from toefl_house.finance.cash_control_calendar import monthly_cash_rows

ROLES = {"Finance Manager", "Finance Auditor"}


def _authorize(company):
    user = frappe.session.user
    if (not user or user in ("Guest", "Administrator")
            or not ROLES.intersection(frappe.get_roles(user))
            or not frappe.db.get_value("User", user, "enabled")
            or not frappe.has_permission("GL Entry", "report")
            or not all(frappe.has_permission(dt, "read") for dt in
                       ("GL Entry", "TH Cashier Day", "Company", "Account"))):
        raise frappe.PermissionError("Native ledger and cash control report rights are required.")
    scope = frappe.get_all("User Permission", fields=["allow", "for_value"],
                           filters={"user": user}, limit_page_length=101)
    if len(scope) > 100 or any(row.get("allow") != "Company" for row in scope):
        raise frappe.PermissionError("Company-wide cash control scope required.")
    if scope and company not in {row.get("for_value") for row in scope}:
        raise frappe.PermissionError("Selected company is outside cash control scope.")


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    _authorize(company)
    if not isinstance(company, str) or not company.strip() or len(company) > 140:
        raise frappe.ValidationError("Select a company.")
    companies = frappe.get_list("Company", fields=["name", "default_currency"],
                                filters={"name": company}, limit_page_length=2)
    if len(companies) != 1 or not companies[0].get("default_currency"):
        raise frappe.PermissionError("Authorized company and base currency are required.")
    currency = companies[0]["default_currency"]
    try:
        now = date.fromisoformat(str(today()))
        selected = date.fromisoformat(str(filters.get("month_date") or now))
        period = shamsi.month_key(selected)
        start, end = shamsi.month_bounds(period)
        end = min(end, now)
        if end < start:
            raise ValueError("Future month has no elapsed days.")
        history = cashier.cashier_period_history(company, start, end)
        rows = monthly_cash_rows(company, period, now, history)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    columns = [
        {"label": "Solar Hijri date", "fieldname": "solar_date", "width": 115},
        {"label": "Date", "fieldname": "date", "fieldtype": "Date", "width": 110},
        {"label": "Weekday", "fieldname": "weekday", "width": 105},
        {"label": "Control status", "fieldname": "state", "width": 240},
        {"label": "Native cash close", "fieldname": "close", "fieldtype": "Link",
         "options": "TH Cashier Day", "width": 180},
    ]
    for label, field in (("Expected", "expected"), ("Actual counted", "counted"),
                         ("Variance", "variance")):
        columns.append({"label": label, "fieldname": field, "fieldtype": "Currency",
                        "options": "currency", "width": 140})
    columns.append({"label": "Currency", "fieldname": "currency", "width": 85})
    for row in rows:
        row["currency"] = currency
        for key, value in row.items():
            if isinstance(value, Decimal):
                row[key] = float(value)
    balanced = sum(row["state"] == "Balanced" for row in rows)
    absent = sum("no submitted count" in row["state"].lower() for row in rows)
    review = len(rows) - balanced - absent
    message = (f"Solar Hijri {period}: {len(rows)} elapsed calendar days; "
               f"{balanced} balanced, {review} review required, {absent} without submitted count. "
               "Friday is a calendar label only; an uncounted Friday is not a verified holiday closure. "
               "No assumed working-day denominator. Disputed figures are withheld. "
               "This is cash control evidence, not a cash-flow or profit statement.")
    return columns, rows, message
