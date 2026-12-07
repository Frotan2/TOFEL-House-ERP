"""Shared authorized reads for TH financial Script Reports.

Reports are views over the native GL: this helper enforces the same
company-wide finance scope as the existing annual/payroll reports,
fetches a bounded submitted GL slice joined to native account
classification, and hands rows to the pure ``financial_reports`` core.
A permission-filtered partial slice is never presented as a complete
balance: narrower User Permission scopes are refused outright.
"""
from datetime import date
from decimal import Decimal

import frappe
from frappe.utils import today

STATEMENT_ROLES = {"Finance Manager", "Finance Auditor", "Course Owner"}
OPERATIONAL_ROLES = {"Finance Manager", "Finance Auditor", "Course Owner", "Finance Officer"}
MAX_GL_ROWS = 50000

GL_FIELDS = [
    "gle.name", "gle.company", "gle.account", "acc.root_type", "acc.account_type",
    "gle.party_type", "gle.party", "gle.posting_date", "gle.debit", "gle.credit",
    "gle.is_opening", "gle.voucher_type", "gle.voucher_no", "gle.against_voucher_type",
    "gle.against_voucher", "gle.account_currency", "gle.is_cancelled",
]


def authorize(company, roles):
    user = frappe.session.user
    if (not user or user in ("Guest", "Administrator")
            or not roles.intersection(frappe.get_roles(user))
            or not frappe.db.get_value("User", user, "enabled")
            or not frappe.has_permission("GL Entry", "report")
            or not frappe.has_permission("GL Entry", "read")
            or not frappe.has_permission("Company", "read")):
        raise frappe.PermissionError("Native financial statement permissions required.")
    scopes = frappe.get_all("User Permission", fields=["allow", "for_value"],
                            filters={"user": user}, limit_page_length=101)
    if len(scopes) > 100 or any(row.get("allow") != "Company" for row in scopes):
        raise frappe.PermissionError("Company-wide financial statement scope required.")
    if scopes and company not in {row.get("for_value") for row in scopes}:
        raise frappe.PermissionError("Selected company is outside financial statement scope.")


def require_company(company):
    if not isinstance(company, str) or not company.strip() or len(company) > 140:
        raise frappe.ValidationError("Select a company.")
    rows = frappe.get_list("Company", fields=["name", "default_currency"],
                           filters={"name": company}, limit_page_length=2)
    if len(rows) != 1 or not rows[0].get("default_currency"):
        raise frappe.PermissionError("Authorized company and base currency are required.")
    return rows[0]["default_currency"]


def _day(value, label="date"):
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise frappe.ValidationError(f"Select a valid {label}.") from exc


def date_range(filters, *, default_month=False):
    """(start, end) from from_date/to_date or a Shamsi month_date filter."""
    from toefl_house.finance import shamsi

    if filters.get("month_date"):
        selected = _day(filters["month_date"], "month date")
        period = shamsi.month_key(selected.isoformat())
        start, end = shamsi.month_bounds(period)
        now = _day(today())
        return start, min(end, now), period
    start_raw = filters.get("from_date") or "2000-01-01"
    end_raw = filters.get("to_date") or filters.get("as_of") or today()
    start, end = _day(start_raw, "from date"), _day(end_raw, "to date")
    if end > _day(today()):
        raise frappe.ValidationError("A financial report cannot include future dates.")
    if end < start:
        raise frappe.ValidationError("The end date is before the start date.")
    return start, end, None


def fetch_gl(company, start, end, *, party_type=None, party=None, account=None):
    """Bounded submitted GL slice with native account classification."""
    clauses = ["gle.company = %s", "gle.is_cancelled = 0", "gle.posting_date <= %s"]
    params = [company, end.isoformat()]
    if party_type:
        clauses.append("gle.party_type = %s")
        params.append(party_type)
    if party:
        clauses.append("gle.party = %s")
        params.append(party)
    if account:
        clauses.append("gle.account = %s")
        params.append(account)
    rows = frappe.db.sql(
        f"""select {", ".join(GL_FIELDS)}
            from `tabGL Entry` gle
            join `tabAccount` acc on acc.name = gle.account
            where {" and ".join(clauses)}
            order by gle.posting_date asc, gle.name asc limit {MAX_GL_ROWS + 1}""",
        tuple(params), as_dict=True)
    if len(rows) > MAX_GL_ROWS:
        raise frappe.ValidationError(
            "The ledger slice exceeds the report safety limit; narrow the period, party or account and retry")
    return rows


def fetch_fees(company, start, end):
    if not frappe.has_permission("Fees", "read"):
        raise frappe.PermissionError("Native Fees read permission is required.")
    return frappe.get_all(
        "Fees", filters={"company": company, "docstatus": 1,
                         "posting_date": ("between", [start.isoformat(), end.isoformat()])},
        fields=["name", "student", "posting_date", "grand_total", "docstatus"],
        order_by="posting_date asc, name asc", limit_page_length=MAX_GL_ROWS + 1)


def fetch_payroll_periods(company, account=None):
    """Submitted Payroll Entry periods plus posted opening salary lines."""
    periods = []
    if frappe.has_permission("Payroll Entry", "read"):
        filters = {"company": company, "docstatus": 1}
        if account:
            filters["payroll_payable_account"] = account
        periods.extend(frappe.get_all(
            "Payroll Entry", filters=filters,
            fields=["name", "company", "payroll_payable_account", "start_date", "end_date", "docstatus"],
            order_by="end_date asc", limit_page_length=MAX_GL_ROWS + 1))
    if len(periods) > MAX_GL_ROWS:
        raise frappe.ValidationError("Payroll reference read is incomplete.")
    from toefl_house.finance.opening import opening_lines_remaining, require_schema
    require_schema()
    for line in opening_lines_remaining(company, categories=["SALARY_PAYABLE"], account=account):
        if not line["period_from"] or not line["period_to"]:
            raise frappe.ValidationError("Opening salary reference has no worked period.")
        periods.append({
            "reference_type": "TH Opening Line", "reference_name": line["reference_name"],
            "company": company, "account": line["account"],
            "worked_from": line["period_from"], "worked_to": line["period_to"], "docstatus": 1,
        })
    return periods


def money(value):
    return float(value) if isinstance(value, Decimal) else value


def floats(row):
    return {key: money(value) for key, value in row.items() if not key.startswith("_")}
