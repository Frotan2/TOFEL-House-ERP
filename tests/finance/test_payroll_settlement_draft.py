"""Verify balanced native journal proposal; no posting or synthetic ledger."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.finance.test_payroll_balance import M, PERIODS, history

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"
spec = importlib.util.spec_from_file_location(
    "payroll_settlement_under_test", APP / "finance/payroll_settlement_draft.py")
MODULE = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"toefl_house.finance.payroll_balance": M}):
    spec.loader.exec_module(MODULE)


def account(name, root, kind, **overrides):
    return dict(dict(name=name, company="C", is_group=0, disabled=0,
                     account_currency="AFN", root_type=root, account_type=kind,
                     reception_counter=False), **overrides)


def args():
    return dict(employee="E1", company="C", currency="AFN",
                payable=account("Wages", "Liability", "Payable"),
                source=account("Cash", "Asset", "Cash"), cost_center="Center",
                posting_date="2026-11-30", payment=5000, periods=PERIODS,
                ledger=[dict(row, cost_center="Center", project=None, finance_book=None)
                        for row in history()], custom_dimensions=[])


class SettlementDraftTests(unittest.TestCase):
    def test_one_balanced_native_journal_two_payroll_refs(self):
        result = MODULE.build_settlement_draft(**args())
        j = result["journal"]
        self.assertEqual(j["docstatus"], 0)
        self.assertNotIn("name", j)
        self.assertEqual(j["voucher_type"], "Cash Entry")
        rows = j["accounts"]
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["reference_name"] for r in rows[:2]], ["P1", "P2"])
        self.assertEqual([r["debit_in_account_currency"] for r in rows], [2500, 2500, 0])
        self.assertEqual([r["credit_in_account_currency"] for r in rows], [0, 0, 5000])
        self.assertTrue(all(r["party"] == "E1" for r in rows[:2]))
        self.assertEqual(sum(x["remaining_after_proposal"] for x in result["allocation"]), 7500)

    def test_refuses_overpayment_and_inexact_money(self):
        for value in (12501, 0, -1, True, "0.001", "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                MODULE.build_settlement_draft(**dict(args(), payment=value))

    def test_bank_requires_reference_and_keeps_native_fields(self):
        values = dict(args(), source=account("Bank", "Asset", "Bank"))
        with self.assertRaises(ValueError):
            MODULE.build_settlement_draft(**values)
        result = MODULE.build_settlement_draft(**dict(values, reference="TRANSFER-1"))
        self.assertEqual(result["journal"]["cheque_no"], "TRANSFER-1")
        self.assertEqual(result["journal"]["voucher_type"], "Bank Entry")

    def test_rejects_non_native_or_reception_account(self):
        for override in ({"reception_counter": True}, {"disabled": 1},
                         {"company": "Other"}, {"account_currency": "USD"},
                         {"account_type": "Expense"}, {"is_group": 1},
                         {"name": "Wages"}):
            values = args()
            values["source"].update(override)
            with self.subTest(override=override), self.assertRaises(ValueError):
                MODULE.build_settlement_draft(**values)

    def test_dimension_scope_cannot_be_silently_dropped(self):
        with self.assertRaises(ValueError):
            MODULE.build_settlement_draft(**dict(args(), custom_dimensions=["branch"]))
        for override in ({"cost_center": "Other"}, {"cost_center": None},
                         {"project": "P"}, {"finance_book": "Other Book"},
                         {"credit": "0.001"}):
            values = args()
            values["ledger"][0].update(override)
            with self.subTest(override=override), self.assertRaises(ValueError):
                MODULE.build_settlement_draft(**values)

    def test_native_row_scope_and_cancellation_reused(self):
        values = args()
        values["ledger"][0]["party"] = "Other"
        with self.assertRaises(ValueError):
            MODULE.build_settlement_draft(**values)


if __name__ == "__main__":
    unittest.main()
