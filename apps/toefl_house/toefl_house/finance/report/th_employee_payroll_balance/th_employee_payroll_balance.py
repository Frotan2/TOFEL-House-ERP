"""Native report adapter: permission-filtered preview, never a payment command."""
from datetime import date
from decimal import Decimal

import frappe
from frappe.utils import today

from toefl_house.finance.payroll_balance import reconcile_payroll, propose_settlement

LIMIT = 5000
ROLES = {"Finance Manager", "Course Owner"}


def _fail(message):
    raise frappe.ValidationError(message)


def _rows(doctype, fields, filters, limit=LIMIT):
    if not frappe.has_permission(doctype, "read"):
        raise frappe.PermissionError("Native read permission required: " + doctype)
    rows = frappe.get_list(doctype, fields=fields, filters=filters,
                           order_by="name asc", limit_page_length=limit + 1)
    if len(rows) > limit:
        _fail("Authorized report slice exceeds its safety limit; narrow the scope.")
    # A permission-filtered subset is not proof of the employee's balance.
    # Compare cardinality only, after the company-wide role/scope gate. Never
    # return hidden rows, identities, counts or amounts to the report client.
    if frappe.db.count(doctype, filters=filters) != len(rows):
        raise frappe.PermissionError("Complete authorized native report coverage is unavailable.")
    return rows


def _one(doctype, fields, name):
    rows = _rows(doctype, fields, {"name": name}, limit=1)
    if len(rows) != 1:
        raise frappe.PermissionError("Selected native record is unavailable: " + doctype)
    return rows[0]


def _authorize(company):
    user = frappe.session.user
    if (not user or user in ("Guest", "Administrator")
            or not ROLES.intersection(frappe.get_roles(user))
            or not frappe.db.get_value("User", user, "enabled")
            or not frappe.has_permission("GL Entry", "report")):
        raise frappe.PermissionError("Finance/Owner and native GL report rights required.")
    # This initial report has no proven dimension-level completeness. Refuse
    # branch, employee, account and other User Permission slices; permit only
    # an explicitly allowed Company or an unrestricted company-wide role.
    scope = frappe.get_all("User Permission", fields=["allow", "for_value"],
                           filters={"user": user}, limit_page_length=101)
    if len(scope) > 100 or any(row.get("allow") != "Company" for row in scope):
        raise frappe.PermissionError("Company-wide payroll scope required; narrower scopes are not qualified.")
    if scope and company not in {row.get("for_value") for row in scope}:
        raise frappe.PermissionError("Selected company is outside payroll scope.")


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    _authorize(company)
    columns = [
        {"label": "Payroll Entry", "fieldname": "payroll_entry", "fieldtype": "Link",
         "options": "Payroll Entry", "width": 180},
        {"label": "Worked Solar Hijri period", "fieldname": "worked_period", "width": 170},
        {"label": "Worked from", "fieldname": "worked_from", "fieldtype": "Date", "width": 110},
        {"label": "Worked to", "fieldname": "worked_to", "fieldtype": "Date", "width": 110},
    ]
    for label, field in (("Liability credits", "credit"), ("Settlements / reductions", "debit"),
                         ("Remaining liability", "outstanding"), ("Proposed allocation", "proposed"),
                         ("After proposal", "remaining_after_proposal")):
        columns.append({"label": label, "fieldname": field, "fieldtype": "Currency",
                        "options": "currency", "width": 155})
    columns.extend([
        {"label": "Currency", "fieldname": "currency", "width": 85},
        {"label": "Native voucher references", "fieldname": "voucher_refs", "width": 300},
    ])
    employee, account = filters.get("employee"), filters.get("account")
    if not all(isinstance(x, str) and x.strip() and len(x) <= 140
               for x in (company, employee, account)):
        _fail("Select company, employee and native payroll payable account.")
    try:
        cutoff = date.fromisoformat(str(filters.get("as_of") or today()))
        if cutoff > date.fromisoformat(str(today())):
            raise ValueError("Future report date")
    except ValueError:
        _fail("Select a valid as-of date no later than today.")
    company_doc = _one("Company", ["name", "default_currency"], company)
    currency = company_doc.get("default_currency")
    if not currency:
        _fail("Company base currency is not configured.")
    employee_doc = _one("Employee", ["name", "company"], employee)
    account_doc = _one("Account", ["name", "company", "account_type", "root_type",
                                   "account_currency", "is_group"], account)
    if (employee_doc.get("company") != company or account_doc.get("company") != company
            or account_doc.get("account_type") != "Payable"
            or account_doc.get("root_type") != "Liability"
            or account_doc.get("is_group") != 0
            or (account_doc.get("account_currency") or currency) != currency):
        _fail("Select a matching employee and base-currency payroll payable liability account.")
    common = {"company": company, "account": account, "is_cancelled": 0,
              "posting_date": ["<=", cutoff.isoformat()]}
    # Aggregate payroll without employee parties cannot be attributed to an
    # individual. A permission-filtered read must not assign such amounts.
    ambiguous = _rows("GL Entry", ["name"], dict(common, party_type=["!=", "Employee"]), limit=1)
    unassigned = _rows("GL Entry", ["name"], dict(common, party_type="Employee",
                                                   party=["is", "not set"]), limit=1)
    if ambiguous or unassigned:
        _fail("Unattributed or non-employee postings exist in this account; reconcile separately.")
    if not _rows("Payroll Entry", ["name"], {
            "company": company, "payroll_payable_account": account, "docstatus": 1,
            "end_date": ["<=", cutoff.isoformat()]}, limit=LIMIT):
        _fail("No submitted payroll run in scope for this account; absence is not a verified zero.")
    ledger = _rows("GL Entry", [
        "name", "company", "account", "account_currency", "party_type", "party",
        "posting_date", "against_voucher_type", "against_voucher", "voucher_type",
        "voucher_no", "debit", "credit", "is_cancelled",
    ], dict(common, party_type="Employee", party=employee))
    # Validate every referenced payroll document through native read rights.
    names = sorted({r.get("against_voucher") for r in ledger
                    if r.get("against_voucher_type") == "Payroll Entry" and r.get("against_voucher")})
    periods = _rows("Payroll Entry", ["name", "company", "payroll_payable_account",
                                    "start_date", "end_date", "docstatus"],
                    {"name": ["in", names], "company": company}, limit=LIMIT) if names else []
    if len(periods) != len(names):
        _fail("Native payroll reference coverage is incomplete.")
    try:
        rows = reconcile_payroll(employee, company, account, currency, cutoff, periods, ledger)
        requested = filters.get("proposed_payment")
        plan = (propose_settlement(rows, requested)
                if requested not in (None, "", 0, "0", 0.0) else [])
    except (ValueError, ArithmeticError) as exc:
        _fail(str(exc))
    proposals = {r["payroll_entry"]: r for r in plan}
    data = []
    for row in rows:
        item = dict(row, currency=currency)
        item["voucher_refs"] = "; ".join(f"{kind}: {name}" for kind, name in item.pop("documents"))
        item.update(proposals.get(row["payroll_entry"], {}))
        for key, value in item.items():
            if isinstance(value, Decimal):
                item[key] = float(value)
        data.append(item)
    message = ("Authorized native GL rows for this employee and selected account only. "
               "Settlements are liability reductions, not verified cash payments. "
               "Unlinked opening balances and non-employee postings are unsupported. "
               "Proposal is read-only, not a payment authorization; reconcile independently before posting. "
               "Current submitted ledger view, not a historical snapshot of cancelled entries.")
    if not data:
        message += " No linked employee postings in this slice; do not infer a verified zero salary."
    return columns, data, message
