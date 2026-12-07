"""Enforce tuition approval containment on the native Journal Entry surface."""
import frappe

from toefl_house.finance.student_payout_policy import student_journal_write_allowed
from toefl_house.security import require_operational


def guard_student_journal(doc, method=None):
    require_operational()
    # The single Journal Entry seam also contains the command-only operating
    # expense journals (finance.expenses); other journals pass through it.
    from toefl_house.finance.expenses import guard_expense_journal
    guard_expense_journal(doc, method)
    from toefl_house.finance.tuition_refund_native import protect_bound_artifact, exact_native_write_allowed, lock_cash_accounts

    # Opening Balance & Migration Center journals (the Opening Entry
    # journal and historical settlements) are qualified writes: they run
    # only inside their guarded commands, which lock and revalidate the
    # native liabilities before submitting. A TH Opening Line reference
    # anywhere else is refused, and native Payroll Entry legs keep their
    # existing lock-and-validate guard.
    from toefl_house.security import opening_command_active
    if opening_command_active():
        lock_cash_accounts([row.get("account") for row in (doc.get("accounts") or [])])
        if any(row.get("reference_type") == "Payroll Entry" for row in (doc.get("accounts") or [])):
            from toefl_house.finance.payroll_journal_guard import lock_and_validate_payroll_journal
            lock_and_validate_payroll_journal(doc, method)
        return
    if any(row.get("reference_type") == "TH Opening Line" for row in (doc.get("accounts") or [])):
        raise frappe.ValidationError(
            "Opening-balance lines settle only from the Opening Balance and Migration Center")
    if doc.get("th_opening_batch"):
        raise frappe.ValidationError(
            "Opening journals are posted and voided only from the Opening Balance and Migration Center")

    if exact_native_write_allowed(doc, method):
        return
    protect_bound_artifact(doc)
    lock_cash_accounts([row.get("account") for row in (doc.get("accounts") or [])])
    # Preserve the existing cash-first lock order for native journal writers.
    if any(row.get("reference_type") == "Payroll Entry" for row in (doc.get("accounts") or [])):
        from toefl_house.finance.payroll_journal_guard import lock_and_validate_payroll_journal
        lock_and_validate_payroll_journal(doc, method)
    if not student_journal_write_allowed(doc.get("accounts") or [], method):
        raise frappe.ValidationError(
            "Student/Fees Journal Entries require a qualified tuition refund workflow. "
            "Direct Student journals cannot bypass General Manager authorization "
            "and independent Finance payout.")
