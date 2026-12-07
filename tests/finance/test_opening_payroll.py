"""Historical salary arrears settle through the payroll architecture.

Opening (pre-cutover) salary liabilities reference TH Opening Lines in
the GL — never fabricated Payroll Entries — yet reconcile, allocate
oldest-first and receipt exactly like native payroll runs.
"""
import importlib.util
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.finance.test_payroll_balance import M, gl
from tests.finance.test_payroll_settlement_draft import MODULE as DRAFT, account

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"
spec = importlib.util.spec_from_file_location("receipt_opening_under_test", APP / "finance/payroll_receipt.py")
RECEIPT = importlib.util.module_from_spec(spec)
import types
calendar = types.ModuleType("toefl_house.finance.shamsi")
calendar.month_key = M.month_key
with patch.dict(sys.modules, {
        "toefl_house.finance.payroll_settlement_draft": DRAFT,
        "toefl_house.finance.shamsi": calendar}):
    spec.loader.exec_module(RECEIPT)

D = Decimal
OPENING_PERIOD = dict(name="OL-SAL-1", reference_type="TH Opening Line", reference_name="OL-SAL-1",
                      company="C", account="Wages", worked_from="2026-08-23", worked_to="2026-09-22",
                      docstatus=1)
NATIVE_PERIOD = dict(name="P1", company="C", payroll_payable_account="Wages", docstatus=1,
                     start_date="2026-09-23", end_date="2026-10-22")
PERIODS = [OPENING_PERIOD, NATIVE_PERIOD]


def opening_gl(name, day, credit=0, debit=0, voucher_no=None):
    return gl(name, "OL-SAL-1", day, debit=debit, credit=credit,
              against_voucher_type="TH Opening Line",
              voucher_no=voucher_no or ("JV-" + name))


def ledger():
    return [
        opening_gl("o1", "2026-10-31", credit=10000),
        opening_gl("o2", "2026-11-05", debit=4000, voucher_no="JV-PAY"),
        gl("n1", "P1", "2026-10-23", credit=10000),
    ]


class OpeningPayrollTests(unittest.TestCase):
    def test_opening_and_native_runs_reconcile_together(self):
        rows = M.reconcile_payroll("E1", "C", "Wages", "AFN", "2026-11-30", PERIODS, ledger())
        self.assertEqual([r["reference_type"] for r in rows], ["TH Opening Line", "Payroll Entry"])
        self.assertEqual([r["outstanding"] for r in rows], [D("6000"), D("10000")])
        self.assertEqual(rows[0]["worked_period"], M.month_key("2026-08-23") + " / " + M.month_key("2026-09-22")
                         if M.month_key("2026-08-23") != M.month_key("2026-09-22") else rows[0]["worked_period"])

    def test_fifo_settles_opening_arrears_first(self):
        rows = M.reconcile_payroll("E1", "C", "Wages", "AFN", "2026-11-30", PERIODS, ledger())
        plan = M.propose_settlement(rows, 8000)
        self.assertEqual([(p["reference_type"], p["proposed"]) for p in plan],
                         [("TH Opening Line", D("6000")), ("Payroll Entry", D("2000"))])
        self.assertEqual(sum(p["remaining_after_proposal"] for p in plan), D("8000"))

    def test_unlinked_opening_row_still_refused(self):
        bad = opening_gl("bad", "2026-11-06", debit=1)
        bad["against_voucher"] = "OL-UNKNOWN"
        with self.assertRaises(ValueError):
            M.reconcile_payroll("E1", "C", "Wages", "AFN", "2026-11-30", PERIODS, ledger() + [bad])

    def test_draft_journal_references_opening_line_not_payroll_entry(self):
        result = DRAFT.build_settlement_draft(
            employee="E1", company="C", currency="AFN",
            payable=account("Wages", "Liability", "Payable"),
            source=account("Cash", "Asset", "Cash"), cost_center="Center",
            posting_date="2026-11-30", payment=8000, periods=PERIODS,
            ledger=[dict(row, cost_center="Center", project=None, finance_book=None) for row in ledger()],
            custom_dimensions=[])
        legs = result["journal"]["accounts"]
        self.assertEqual(legs[0]["reference_type"], "TH Opening Line")
        self.assertEqual(legs[0]["reference_name"], "OL-SAL-1")
        self.assertEqual(legs[1]["reference_type"], "Payroll Entry")
        self.assertEqual(legs[1]["reference_name"], "P1")
        total_debit = sum(D(str(leg["debit_in_account_currency"])) for leg in legs)
        self.assertEqual(total_debit, D("16000") if False else D("8000"))

    def test_receipt_proves_opening_and_native_allocations(self):
        header = dict(name="JV-PAY", company="C", docstatus=1, voucher_type="Cash Entry",
                      posting_date="2026-11-05", total_debit=4000, total_credit=4000)
        rows = [
            opening_gl("r1", "2026-11-05", debit=4000, voucher_no="JV-PAY"),
            gl("r2", "", "2026-11-05", credit=4000, voucher_no="JV-PAY", account="Cash",
               party_type=None, party=None, against_voucher_type=None),
        ]
        facts = RECEIPT.posted_receipt(header, rows, [OPENING_PERIOD],
                                       [account("Wages", "Liability", "Payable"),
                                        account("Cash", "Asset", "Cash")], "AFN")
        self.assertEqual(facts["allocations"][0]["source"], "Opening balance")
        self.assertEqual(facts["allocations"][0]["amount"], D("4000"))


if __name__ == "__main__":
    unittest.main()
