"""Owner-approved continuation of a native student's pre-ERP semester.

This narrow migration route consumes an already posted opening tuition line.
It never creates students, fake placement decisions, financial documents or
historical attendance. The native enrollment remains the academic authority.
"""
import frappe

from toefl_house.admission import _name
from toefl_house.api import _execute
from toefl_house.enrollment import _existing_enrollment, _native_enrollment_write
from toefl_house.finance.company_scope import require_finance_company
from toefl_house.finance.opening import require_schema
from toefl_house.finance.opening_balance import continuing_semester_facts
from toefl_house.policy import digest


@frappe.whitelist(methods=["POST"])
def migrate_continuing_enrollment(request_key, company, batch, opening_line, student,
                                  program, academic_year, academic_term, confirmed):
    """Link one approved historical contract to one native enrollment."""
    def work(actor):
        require_schema()
        require_finance_company(company)
        if not frappe.db.has_column("Program Enrollment", "th_opening_line"):
            raise frappe.ValidationError("Run the supported application migration first.")
        if str(confirmed) != "1":
            raise frappe.ValidationError("Confirm the original register and selected program.")
        batch_name = _name(batch, "Opening batch")
        line_name = _name(opening_line, "Opening tuition line")
        student_name = _name(student, "Student")
        program_name = _name(program, "Program")
        year_name = _name(academic_year, "Academic year")
        term_name = _name(academic_term, "Academic term")
        source = frappe.get_doc("TH Opening Batch", batch_name, for_update=True)
        if source.company != company or source.status != "Posted":
            raise frappe.ValidationError("A finalized opening batch for the selected company is required.")
        line = next((row for row in source.get("lines") or [] if row.name == line_name), None)
        if not line or line.party != student_name:
            raise frappe.ValidationError("The approved historical line does not belong to this student.")
        try:
            facts = continuing_semester_facts(line.as_dict(), source.cutover_date, frappe.utils.today())
        except ValueError as exc:
            raise frappe.ValidationError(str(exc)) from exc
        if facts["opening_outstanding"] and (
                not source.journal_entry or frappe.db.get_value("Journal Entry", source.journal_entry, "docstatus") != 1):
            raise frappe.ValidationError("Nonzero tuition must have a submitted opening journal.")
        frappe.db.sql("select name from `tabStudent` where name=%s for update", (student_name,))
        learner = frappe.db.get_value("Student", student_name, ["enabled", "customer"], as_dict=True)
        if not learner or not learner.enabled:
            raise frappe.ValidationError("Select an existing verified and enabled native Student.")
        from toefl_house.command_scope import _effective_student_branches
        branches = _effective_student_branches(student_name)
        if len(branches) != 1 or not next(iter(branches)):
            raise frappe.ValidationError("Resolve the student's verified branch before migration.")
        if not frappe.db.exists("Program", program_name) or not frappe.db.exists("Academic Year", year_name):
            raise frappe.ValidationError("Select the actual native Program and Academic Year.")
        term = frappe.db.get_value("Academic Term", term_name,
                                   ["academic_year", "term_start_date", "term_end_date"], as_dict=True)
        if (not term or term.academic_year != year_name
                or not term.term_start_date or not term.term_end_date
                or facts["start"] < str(term.term_start_date)
                or facts["end"] > str(term.term_end_date)):
            raise frappe.ValidationError("The original semester must fit the selected academic term.")
        if frappe.db.exists("Program Enrollment", {"th_opening_line": line_name}):
            raise frappe.ValidationError("This historical contract has already been imported.")
        if _existing_enrollment(student_name, program_name, year_name, term_name):
            raise frappe.ValidationError("A native enrollment already exists; reconcile it rather than duplicating it.")
        # Prevent a second bill or a second enrollment for the same historical
        # student/program/year/term. The source row and student locks are held.
        fees_before = frappe.db.count("Fees", {"student": student_name})
        invoices_before = (frappe.db.count("Sales Invoice", {"customer": learner.customer})
                           if learner.customer else 0)
        enrollment = frappe.get_doc(dict(
            doctype="Program Enrollment", student=student_name, program=program_name,
            academic_year=year_name, academic_term=term_name,
            enrollment_date=facts["start"], th_opening_line=line_name))
        enrollment.flags.ignore_permissions = True
        enrollment.insert(ignore_permissions=True)
        enrollment.flags.ignore_permissions = True
        with _native_enrollment_write():
            enrollment.submit()
        if int(enrollment.docstatus or 0) != 1 or str(enrollment.enrollment_date) != facts["start"]:
            raise frappe.ValidationError("The native enrollment did not retain the original date.")
        if frappe.db.count("Fees", {"student": student_name}) != fees_before or (
                learner.customer and frappe.db.count("Sales Invoice", {"customer": learner.customer}) != invoices_before):
            raise frappe.ValidationError("Historical enrollment must not create a fee or invoice.")
        result = {"company": company, "student": student_name, "program": program_name,
                  "program_enrollment": enrollment.name, "opening_line": line_name,
                  "original_start": facts["start"], "original_end": facts["end"],
                  "agreed_tuition": str(facts["gross"]), "previously_paid": str(facts["paid"]),
                  "opening_outstanding": str(facts["opening_outstanding"]),
                  "new_cash": "0.00", "new_billing": False}
        return result, {"target": enrollment.name, "after_hash": digest(result)}

    return _execute("migrate_continuing_enrollment", request_key, {
        "company": company, "batch": batch, "opening_line": opening_line, "student": student,
        "program": program, "academic_year": academic_year, "academic_term": academic_term,
        "confirmed": confirmed}, work)
