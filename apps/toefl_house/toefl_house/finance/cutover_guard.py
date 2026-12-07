"""Protect pre-cutover tuition contracts against a second live bill."""
from datetime import date

import frappe


def requires_opening_route(enrollment_date, cutover_date):
    """Original enrollment date, not migration/import timestamp, is decisive."""
    if not enrollment_date or not cutover_date:
        raise ValueError("Original enrollment and established cutover dates are required")
    return date.fromisoformat(str(enrollment_date)[:10]) < date.fromisoformat(str(cutover_date)[:10])


def guard_live_tuition(company, enrollment):
    """Called after enrollment lock and company scope checks in both billing commands.

    A posted cutover is authoritative. All pre-cutover contracts use the
    opening-balance route; lack of a matching opening record is not authority
    to create a second live bill. Never infer paid status from enrollment age.
    """
    if frappe.db.has_column("Program Enrollment", "th_opening_line"):
        if frappe.db.get_value("Program Enrollment", enrollment, "th_opening_line"):
            raise frappe.ValidationError("This enrollment already has historical tuition evidence. Use opening settlements, not a new fee.")
    if not frappe.db.exists("DocType", "TH Opening Batch"):
        return
    frappe.db.sql("select name from `tabCompany` where name=%s for update", (company,))
    rows = frappe.db.sql(
        "select distinct cutover_date from `tabTH Opening Batch` "
        "where company=%s and status='Posted' limit 2",
        (company,), as_dict=True)
    if not rows:
        return
    if len(rows) != 1:
        raise frappe.ValidationError("Conflicting financial cutover dates; reconcile before billing.")
    original = frappe.db.get_value("Program Enrollment", enrollment, "enrollment_date")
    try:
        historical = requires_opening_route(original, rows[0]["cutover_date"])
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc
    if historical:
        raise frappe.ValidationError(
            "This enrollment started before ERP cutover. Use verified opening tuition "
            "and historical settlements; do not issue a new semester bill.")
