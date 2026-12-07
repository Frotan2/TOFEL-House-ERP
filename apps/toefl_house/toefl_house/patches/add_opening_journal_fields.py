"""Add the Opening Balance journal marker fields (additive, idempotent).

Existing sites keep every real opening balance, journal and batch across
upgrades: this patch only creates the three Journal Entry custom fields
when missing. It never alters, renames or deletes financial documents,
GL rows or TH Opening Batch records.
"""
import frappe


def execute():
    fields = {
        "th_opening_batch": ("Link", "TH Opening Batch", "pay_to_recd_from"),
        "th_opening_recorder": ("Link", "User", "th_opening_batch"),
        "th_opening_synthetic": ("Check", None, "th_opening_recorder"),
    }
    for fieldname, (fieldtype, options, insert_after) in fields.items():
        name = f"Journal Entry-{fieldname}"
        if frappe.db.exists("Custom Field", name):
            continue
        doc = frappe.get_doc({
            "doctype": "Custom Field", "name": name, "dt": "Journal Entry",
            "fieldname": fieldname, "fieldtype": fieldtype, "options": options,
            "label": "TH Opening Batch" if fieldname == "th_opening_batch" else fieldname.replace("_", " ").title(),
            "insert_after": insert_after, "read_only": 1, "no_copy": 1,
            "module": "Finance",
            "description": "Set only by the Opening Balance and Migration Center commands.",
        })
        doc.flags.ignore_permissions = True
        doc.insert(ignore_permissions=True)
