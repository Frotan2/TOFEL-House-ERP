"""Synthetic institutional fixture for the Windows acceptance job.

A disposable site is created with the release's own shape: the real `bench`
schema, the real `tabSingles` settings store, and synthetic institutional
records (students, enrollments, invoices, payments, salary slips, accounts).
The fixture is deliberately tiny so a hosted runner can exercise the *whole*
installer, not a simulation of it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

BENCH = Path(os.environ.get("BENCH_CLI", "/home/frappe/bench/env/bin/bench"))
SITE = os.environ.get("SITE_NAME", "toeflhouse.localhost")
SITES = Path(os.environ.get("SITES_DIR", "/home/frappe/bench/sites"))


def bench(*arguments: str, timeout: int = 3600) -> str:
    completed = subprocess.run([str(BENCH), *arguments], capture_output=True, text=True,
                               timeout=timeout, check=False)
    if completed.returncode != 0:
        sys.stderr.write(completed.stdout[-4000:] + completed.stderr[-4000:])
        raise SystemExit(f"bench failed: {' '.join(arguments)}")
    return completed.stdout


def execute(method: str) -> str:
    return bench("--site", SITE, "execute", method)


def make_records() -> dict:
    """Create synthetic records through Frappe's own document layer."""
    site_dir = SITES / SITE
    script = site_dir / "synthetic_acceptance_console.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(FIXTURE_CONSOLE, encoding="utf-8")
    completed = subprocess.run(
        [str(BENCH), "--site", SITE, "console"],
        stdin=open(script, "r", encoding="utf-8"),
        capture_output=True, text=True, timeout=7200, check=False)
    if completed.returncode != 0:
        sys.stderr.write((completed.stdout or "")[-6000:] + (completed.stderr or "")[-6000:])
        raise SystemExit("synthetic fixture failed")
    line = next((l for l in completed.stdout.splitlines() if l.startswith("FIXTURE ")), "")
    return {"status": "created", "report": line[len("FIXTURE "):], "console": str(script)}


FIXTURE_CONSOLE = r"""
import json
import frappe
from frappe.utils import add_days, nowdate

frappe.init(site="toeflhouse.localhost")
frappe.connect()
frappe.set_user("Administrator")
report = {}

def ensure(doctype, name, values):
    if frappe.db.exists(doctype, name):
        return name
    document = frappe.get_doc({"doctype": doctype, "name": name, **values})
    document.flags.ignore_permissions = True
    document.flags.ignore_mandatory = True
    document.insert()
    return document.name

company = ensure("Company", "TOEFL House", {"abbr": "TH", "default_currency": "AFN",
    "country": "Afghanistan"})
ensure("Branch", "Kabul Main", {"branch": "Kabul Main"})
ensure("Academic Year", "2026-2027", {"year_start_date": "2026-01-01",
    "year_end_date": "2026-12-31"})
ensure("Academic Term", "Fall 2026", {"term_name": "Fall 2026",
    "academic_year": "2026-2027", "term_start_date": "2026-08-01",
    "term_end_date": "2026-12-20"})
program = ensure("Program", "English Foundations", {"program_name": "English Foundations"})
course = ensure("Course", "ENG-101", {"course_name": "English 101"})

students = []
for index in range(1, 13):
    name = ensure("Student", f"TH-STU-{index:03d}", {
        "first_name": f"Synthetic{index}", "last_name": "Learner",
        "student_email_id": f"student{index}@example.invalid",
        "joining_date": "2026-08-01", "enabled": 1,
    })
    students.append(name)
    profile = frappe.get_doc({
        "doctype": "Student Applicant", "first_name": f"Applicant{index}",
        "last_name": "Synthetic", "status": "Approved",
        "student_email_id": f"applicant{index}@example.invalid",
    })
    profile.flags.ignore_permissions = True
    profile.flags.ignore_mandatory = True
    profile.insert()

group = ensure("Student Group", "Fall-2026-A", {"student_group_name": "Fall-2026-A",
    "program": program, "academic_year": "2026-2027", "academic_term": "Fall 2026",
    "branch": "Kabul Main", "group_based_on": "Manual"})
for index, student in enumerate(students, 1):
    enrollment = frappe.get_doc({
        "doctype": "Program Enrollment", "student": student, "program": program,
        "academic_year": "2026-2027", "academic_term": "Fall 2026",
        "enrollment_date": "2026-08-05", "student_group": group,
    })
    enrollment.flags.ignore_permissions = True
    enrollment.flags.ignore_mandatory = True
    enrollment.insert()

customer = ensure("Customer", "TH Families", {"customer_name": "TH Families",
    "customer_type": "Company"})
invoices = []
for index, student in enumerate(students, 1):
    invoice = frappe.get_doc({
        "doctype": "Sales Invoice", "customer": customer, "company": company,
        "posting_date": "2026-08-10", "due_date": "2026-09-10",
        "currency": "AFN", "conversion_rate": 1,
        "items": [{"item_code": "TUITION", "item_name": "Tuition", "qty": 1,
                   "rate": 1000 + index * 25, "income_account": "Tuition Income - TH"}],
        "remarks": f"synthetic tuition for {student}",
    })
    invoice.flags.ignore_permissions = True
    invoice.flags.ignore_mandatory = True
    invoice.flags.ignore_links = True
    try:
        invoice.insert()
        invoice.submit()
        invoices.append(invoice.name)
    except Exception as error:
        frappe.db.rollback()
        report.setdefault("invoice_problems", []).append(f"{student}: {type(error).__name__}")

for index, invoice in enumerate(invoices[:8], 1):
    try:
        payment = frappe.get_doc({
            "doctype": "Payment Entry", "payment_type": "Receive",
            "party_type": "Customer", "party": customer, "company": company,
            "paid_from": "Debtors - TH", "paid_to": "Cash - TH", "paid_amount": 300,
            "received_amount": 300, "reference_no": f"SYN-{index:03d}",
            "reference_date": "2026-08-15",
            "references": [{"reference_doctype": "Sales Invoice",
                            "reference_name": invoice, "allocated_amount": 300}],
        })
        payment.flags.ignore_permissions = True
        payment.flags.ignore_mandatory = True
        payment.flags.ignore_links = True
        payment.insert()
        payment.submit()
    except Exception as error:
        frappe.db.rollback()
        report.setdefault("payment_problems", []).append(f"{invoice}: {type(error).__name__}")

frappe.db.commit()
report["students"] = frappe.db.count("Student")
report["payments"] = frappe.db.count("Payment Entry")
report["invoices"] = frappe.db.count("Sales Invoice")
report["students_with_transactions"] = len(invoices)
print("FIXTURE " + json.dumps(report, sort_keys=True))
"""


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--probe":
        print(json.dumps({"bench": str(BENCH), "site": SITE, "exists": (SITES / SITE).is_dir()}))
        return 0
    print(json.dumps(make_records()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
