"""Native payroll reconciliation contracts; no simulated posting."""
from decimal import Decimal
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load_module():
    package = types.ModuleType("toefl_house")
    package.__path__ = [str(APP)]
    finance = types.ModuleType("toefl_house.finance")
    finance.__path__ = [str(APP / "finance")]
    isolated = {"toefl_house": package, "toefl_house.finance": finance}
    for name in ("shamsi", "period_reporting", "payroll_balance"):
        path = APP / "finance" / (name + ".py")
        full_name = "toefl_house.finance." + name
        spec = importlib.util.spec_from_file_location(full_name, path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, isolated):
            spec.loader.exec_module(module)
        isolated[full_name] = module
        setattr(finance, name, module)
    return module


M = load_module()
D = Decimal
PERIODS = [
    dict(name="P1", company="C", payroll_payable_account="Wages", docstatus=1,
         start_date="2026-09-23", end_date="2026-10-22"),
    dict(name="P2", company="C", payroll_payable_account="Wages", docstatus=1,
         start_date="2026-10-23", end_date="2026-11-21"),
]


def gl(name, ref, day, debit=0, credit=0, **overrides):
    return dict(dict(name=name, against_voucher_type="Payroll Entry",
                     against_voucher=ref, posting_date=day, debit=debit, credit=credit,
                     company="C", party_type="Employee", party="E1", account="Wages",
                     account_currency="AFN", voucher_type="Journal Entry",
                     voucher_no="JV-" + name, is_cancelled=0), **overrides)


def reconcile(ledger, periods=None):
    return M.reconcile_payroll("E1", "C", "Wages", "AFN", "2026-11-30",
                               PERIODS if periods is None else periods, ledger)


def history():
    return [
        gl("1", "P1", "2026-10-23", credit=10000),
        gl("2", "P1", "2026-10-24", debit=500),
        gl("3", "P1", "2026-10-27", debit=2000),
        gl("4", "P1", "2026-11-02", debit=5000),
        gl("5", "P2", "2026-11-22", credit=10000),
    ]


class PayrollBalanceTests(unittest.TestCase):
    def test_partial_settlement_carry_forward_and_fifo(self):
        rows = reconcile(list(reversed(history())))
        self.assertEqual([r["outstanding"] for r in rows], [D("2500"), D("10000")])
        plan = M.propose_settlement(rows, 5000)
        self.assertEqual([r["proposed"] for r in plan], [D("2500"), D("2500")])
        self.assertEqual(sum(r["remaining_after_proposal"] for r in plan), D("7500"))
        self.assertEqual(rows[0]["debit"], D("7500"))
        self.assertEqual(len(rows[0]["documents"]), 4)

    def test_native_posted_settlement_changes_balance_not_proposal(self):
        ledger = history() + [
            gl("6", "P1", "2026-11-25", debit=2500),
            gl("7", "P2", "2026-11-25", debit=2500),
        ]
        self.assertEqual([r["outstanding"] for r in reconcile(ledger)], [D(0), D(7500)])

    def test_refuses_overpayment_negative_and_nonfinite(self):
        for value in (12501, 0, -1, True, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                M.propose_settlement(reconcile(history()), value)

    def test_duplicate_gl_or_payroll_identity(self):
        with self.assertRaises(ValueError):
            reconcile(history() + [history()[0]])
        with self.assertRaises(ValueError):
            reconcile(history(), PERIODS + [PERIODS[0]])

    def test_cross_scope_unlinked_cancelled_and_future(self):
        for override in ({"party": "E2"}, {"company": "D"}, {"account_currency": "USD"},
                         {"account": "Other"}, {"is_cancelled": 1},
                         {"against_voucher": "Unknown"}, {"against_voucher_type": "Journal Entry"},
                         {"posting_date": "2026-12-01"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                reconcile(history() + [gl("bad", "P1", "2026-11-25", credit=1, **override)])

    def test_no_unrecorded_salary_or_cash_inference(self):
        self.assertEqual(reconcile([]), [])
        rows = reconcile(history())
        self.assertNotIn("cash_paid", rows[0])

    def test_over_settlement_and_early_settlement_fail_closed(self):
        with self.assertRaises(ValueError):
            reconcile(history() + [gl("6", "P1", "2026-11-25", debit=2501)])
        with self.assertRaises(ValueError):
            reconcile(history() + [gl("6", "P2", "2026-11-20", debit=1)])

    def test_proposal_preserves_period_order_and_zero_balances(self):
        rows = reconcile(history() + [gl("6", "P1", "2026-11-25", debit=2500)])
        proposal = M.propose_settlement(list(reversed(rows)), 500)
        self.assertEqual([r["proposed"] for r in proposal], [D(0), D(500)])


if __name__ == "__main__":
    unittest.main()
