"""Add an immutable migration source reference to native Program Enrollment."""
import frappe


def execute():
    name = "Program Enrollment-th_opening_line"
    if frappe.db.exists("Custom Field", name):
        return
    doc = frappe.get_doc({
        "doctype": "Custom Field", "name": name, "dt": "Program Enrollment",
        "fieldname": "th_opening_line", "fieldtype": "Data",
        "label": "Opening Tuition Reference", "insert_after": "enrollment_date",
        "read_only": 1, "no_copy": 1, "unique": 1, "allow_on_submit": 0,
        "description": "Verified historical tuition line linked by the Owner's continuing-enrollment migration command only.",
    })
    doc.insert(ignore_permissions=True)
