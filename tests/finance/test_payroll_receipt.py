"""A receipt must be derived from native posted evidence, never a proposal."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.finance.test_payroll_balance import M, PERIODS, gl
from tests.finance.test_payroll_settlement_draft import MODULE as DRAFT, account

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"
spec = importlib.util.spec_from_file_location("receipt_under_test", APP / "finance/payroll_receipt.py")
RECEIPT = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {
    "toefl_house.finance.payroll_settlement_draft": DRAFT,
    "toefl_house.finance.shamsi": sys.modules.get("toefl_house.finance.shamsi"),
}):
    # Use the same pinned calendar module that reconcile_payroll uses.
    import types
    calendar = types.ModuleType("toefl_house.finance.shamsi")
    calendar.month_key = M.month_key
    sys.modules["toefl_house.finance.shamsi"] = calendar
    spec.loader.exec_module(RECEIPT)


def facts():
    header = dict(name="JV-5", company="C", docstatus=1, voucher_type="Cash Entry",
                  posting_date="2026-11-25", total_debit=5000, total_credit=5000)
    a = gl("r1", "P1", "2026-11-25", debit=2500, voucher_no="JV-5")
    b = gl("r2", "P2", "2026-11-25", debit=2500, voucher_no="JV-5")
    c = gl("r3", "", "2026-11-25", credit=5000, voucher_no="JV-5",
           account="Cash", party_type=None, party=None, against_voucher_type=None)
    return header, [a, b, c], PERIODS, [
        account("Wages", "Liability", "Payable"), account("Cash", "Asset", "Cash")], "AFN"


class PayrollVoucherTests(unittest.TestCase):
    def test_two_months_one_native_receipt(self):
        result = RECEIPT.posted_receipt(*facts())
        self.assertEqual(result["journal"], "JV-5")
        self.assertEqual(result["employee"], "E1")
        self.assertEqual(result["total"], 5000)
        self.assertEqual([r["amount"] for r in result["allocations"]], [2500, 2500])

    def test_draft_and_cancelled_never_issue_receipt(self):
        for status in (0, 2):
            header, *rest = facts()
            header["docstatus"] = status
            with self.assertRaises(ValueError):
                RECEIPT.posted_receipt(header, *rest)

    def test_mismatched_gl_or_amount_refused(self):
        for change in ({"debit": 2499}, {"party": "Other"}, {"is_cancelled": 1},
                       {"against_voucher": "Missing"}, {"voucher_no": "Other"},
                       {"posting_date": "2026-11-26"}, {"account_currency": "USD"}):
            header, rows, *rest = facts()
            rows[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                RECEIPT.posted_receipt(header, rows, *rest)

    def test_no_receipt_for_duplicate_or_unrelated_legs(self):
        header, rows, *rest = facts()
        with self.assertRaises(ValueError):
            RECEIPT.posted_receipt(header, rows + [rows[0]], *rest)
        with self.assertRaises(ValueError):
            RECEIPT.posted_receipt(header, rows[:2], *rest)

    def test_mixed_funding_refused(self):
        header, rows, periods, accounts, currency = facts()
        rows[2]["credit"] = 2500
        rows.append(dict(rows[2], name="r4", account="Cash B"))
        accounts.append(account("Cash B", "Asset", "Cash"))
        with self.assertRaises(ValueError):
            RECEIPT.posted_receipt(header, rows, periods, accounts, currency)


if __name__ == "__main__":
    unittest.main()
