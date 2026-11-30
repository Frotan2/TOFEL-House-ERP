"""Native payroll submit guard: fresh reads, scope and backdated reductions."""
from pathlib import Path
import importlib.util
import sys
import types
import unittest
from unittest.mock import Mock, patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"
class Invalid(Exception):
    pass


def document(**changes):
    row = dict(reference_type="Payroll Entry", reference_name="P1", party_type="Employee",
               party="E1", account="Payable", account_currency="AFN",
               debit=5000, credit=0, debit_in_account_currency=5000)
    return dict(dict(name="NEW", company="TH", posting_date="2026-11-25",
                     docstatus=1, accounts=[row]), **changes)


def ledger(day, credit=0, debit=0):
    return dict(name=day, posting_date=day, debit=debit, credit=credit, account_currency="AFN")


class PayrollJournalGuardTests(unittest.TestCase):
    def setUp(self):
        self.refs = [dict(name="P1", company="TH", payroll_payable_account="Payable",
                          docstatus=1, end_date="2026-10-22")]
        self.ledger = [ledger("2026-10-23", credit=10000),
                       ledger("2026-11-02", debit=2500)]
        frappe = types.ModuleType("frappe")
        frappe.ValidationError = Invalid
        frappe.db = types.SimpleNamespace(
            get_value=Mock(return_value="AFN"),
            sql=Mock(side_effect=lambda sql, *args, **kwargs: self.refs if "tabPayroll Entry" in sql else self.ledger))
        self.frappe = frappe
        spec = importlib.util.spec_from_file_location(
            "payroll_journal_guard_under_test", APP / "finance/payroll_journal_guard.py")
        self.guard = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": frappe}):
            spec.loader.exec_module(self.guard)

    def test_valid_partial_uses_current_locking_reads(self):
        self.guard.lock_and_validate_payroll_journal(document(), "validate")
        calls = self.frappe.db.sql.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertIn("tabPayroll Entry", calls[0].args[0])
        self.assertIn("tabGL Entry", calls[1].args[0])
        self.assertTrue(all("for update" in call.args[0] for call in calls))

    def test_concurrent_prior_settlement_reduces_available_balance(self):
        self.ledger.append(ledger("2026-11-24", debit=4000))
        with self.assertRaisesRegex(Invalid, "exceeds"):
            self.guard.lock_and_validate_payroll_journal(document(), "validate")

    def test_backdated_payment_cannot_overdraw_later_date(self):
        self.ledger.append(ledger("2026-11-27", debit=4000))
        with self.assertRaisesRegex(Invalid, "exceeds"):
            self.guard.lock_and_validate_payroll_journal(document(), "validate")

    def test_repeated_reference_legs_are_combined(self):
        doc = document()
        doc["accounts"].append(dict(doc["accounts"][0]))
        with self.assertRaisesRegex(Invalid, "exceeds"):
            self.guard.lock_and_validate_payroll_journal(doc, "validate")

    def test_wrong_period_company_and_currency_refused(self):
        for field, value in (("company", "Other"), ("docstatus", 2), ("end_date", "2026-12-01")):
            original = self.refs[0][field]
            self.refs[0][field] = value
            with self.subTest(field=field), self.assertRaises(Invalid):
                self.guard.lock_and_validate_payroll_journal(document(), "validate")
            self.refs[0][field] = original
        doc = document()
        doc["accounts"][0]["account_currency"] = "USD"
        with self.assertRaises(Invalid):
            self.guard.lock_and_validate_payroll_journal(doc, "validate")

    def test_credit_cancellation_and_draft_lock_without_debit_validation(self):
        doc = document()
        doc["accounts"][0].update(debit=0, credit=10000)
        self.guard.lock_and_validate_payroll_journal(doc, "validate")
        self.guard.lock_and_validate_payroll_journal(document(), "before_cancel")
        self.guard.lock_and_validate_payroll_journal(document(docstatus=0), "validate")
        self.assertEqual(self.frappe.db.sql.call_count, 3)

    def test_non_payroll_journal_unchanged(self):
        self.guard.lock_and_validate_payroll_journal(document(accounts=[{"reference_type": "Fees"}]), "validate")
        self.frappe.db.sql.assert_not_called()


if __name__ == "__main__":
    unittest.main()
