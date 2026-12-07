"""Synthetic end-to-end: opening journal -> GL -> settlements -> reports.

Isolated synthetic data only. Proves opening balances reconcile opening
+ movement = closing in every report, never count as revenue/expense or
cash flow, and carry forward automatically after partial settlements.
"""
import importlib.util
from decimal import Decimal
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load_all():
    package = types.ModuleType("toefl_house")
    package.__path__ = [str(APP)]
    finance = types.ModuleType("toefl_house.finance")
    finance.__path__ = [str(APP / "finance")]
    isolated = {"toefl_house": package, "toefl_house.finance": finance}
    for item in ("shamsi", "period_reporting", "payroll_balance", "opening_balance", "financial_reports"):
        path = APP / "finance" / (item + ".py")
        full_name = "toefl_house.finance." + item
        spec = importlib.util.spec_from_file_location(full_name, path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, isolated):
            spec.loader.exec_module(module)
        isolated[full_name] = module
        setattr(finance, item, module)
    return isolated


ISO = load_all()
FR = ISO["toefl_house.finance.financial_reports"]
OB = ISO["toefl_house.finance.opening_balance"]
D = Decimal
SEQ = [0]


def gl(account, root, kind, day, debit=0, credit=0, party_type=None, party=None,
       opening=False, voucher_type="Journal Entry", voucher_no=None, ref_type=None, ref=None):
    SEQ[0] += 1
    return dict(name=f"GL-{SEQ[0]}", company="TOEFL House", account=account, root_type=root,
                account_type=kind, party_type=party_type, party=party, posting_date=day,
                debit=debit, credit=credit, is_opening="Yes" if opening else "No",
                is_cancelled=0, account_currency="AFN", voucher_type=voucher_type,
                voucher_no=voucher_no or f"JV-{SEQ[0]}", against_voucher_type=ref_type,
                against_voucher=ref)


def synthetic_gl():
    """Opening journal (2026-10-31) + November live activity."""
    rows = [
        # Opening Entry voucher JV-OPEN
        gl("Debtors - TH", "Asset", "Receivable", "2026-10-31", debit=7000, party_type="Student", party="S1",
           opening=True, voucher_no="JV-OPEN", ref_type="TH Opening Line", ref="OL-TUITION"),
        gl("Salary Payable - TH", "Liability", "Payable", "2026-10-31", credit=20000, party_type="Employee", party="E1",
           opening=True, voucher_no="JV-OPEN", ref_type="TH Opening Line", ref="OL-SALARY"),
        gl("Cash - TH", "Asset", "Cash", "2026-10-31", debit=45000, opening=True, voucher_no="JV-OPEN"),
        gl("Bank - TH", "Asset", "Bank", "2026-10-31", debit=125000, opening=True, voucher_no="JV-OPEN"),
        gl("Stock - TH", "Asset", "Stock", "2026-10-31", debit=5000, opening=True,
           voucher_type="Stock Entry", voucher_no="SE-OPEN"),
        gl("Stock Adjustment - TH", "Expense", "Expense", "2026-10-31", credit=5000, opening=True,
           voucher_type="Stock Entry", voucher_no="SE-OPEN"),
        gl("Stock Adjustment - TH", "Expense", "Expense", "2026-10-31", debit=5000, opening=True, voucher_no="JV-OPEN"),
        gl("Retained Earnings - TH", "Equity", "", "2026-10-31", credit=162000, opening=True, voucher_no="JV-OPEN"),
        # Live November: bill tuition 12000 to S1, collect 5000 against Fees,
        # collect 2000 against opening tuition, pay salary arrears 12000,
        # pay rent 8000 from bank, new salary earned 25000 (P-NOV).
        gl("Debtors - TH", "Asset", "Receivable", "2026-11-05", debit=12000, party_type="Student", party="S1",
           voucher_type="Fees", voucher_no="FEE-1"),
        gl("Tuition Income - TH", "Income", "", "2026-11-05", credit=12000, voucher_type="Fees", voucher_no="FEE-1"),
        gl("Cash - TH", "Asset", "Cash", "2026-11-10", debit=5000, voucher_type="Payment Entry", voucher_no="PE-1",
           party_type="Student", party="S1"),
        gl("Debtors - TH", "Asset", "Receivable", "2026-11-10", credit=5000, party_type="Student", party="S1",
           voucher_type="Payment Entry", voucher_no="PE-1", ref_type="Fees", ref="FEE-1"),
        gl("Cash - TH", "Asset", "Cash", "2026-11-12", debit=2000, voucher_no="JV-COLL",
           party_type="Student", party="S1"),
        gl("Debtors - TH", "Asset", "Receivable", "2026-11-12", credit=2000, party_type="Student", party="S1",
           voucher_no="JV-COLL", ref_type="TH Opening Line", ref="OL-TUITION"),
        gl("Salary Payable - TH", "Liability", "Payable", "2026-11-15", debit=12000, party_type="Employee", party="E1",
           voucher_no="JV-PAY", ref_type="TH Opening Line", ref="OL-SALARY"),
        gl("Bank - TH", "Asset", "Bank", "2026-11-15", credit=12000, voucher_no="JV-PAY"),
        gl("Rent Expense - TH", "Expense", "", "2026-11-20", debit=8000, voucher_no="JV-RENT"),
        gl("Bank - TH", "Asset", "Bank", "2026-11-20", credit=8000, voucher_no="JV-RENT"),
        gl("Salary Expense - TH", "Expense", "", "2026-11-30", debit=25000, voucher_no="JV-ACCR"),
        gl("Salary Payable - TH", "Liability", "Payable", "2026-11-30", credit=25000, party_type="Employee", party="E1",
           voucher_no="JV-ACCR", ref_type="Payroll Entry", ref="P-NOV"),
    ]
    return rows


FEES = [dict(name="FEE-1", student="S1", posting_date="2026-11-05", grand_total=12000, docstatus=1)]
PERIODS = [
    dict(name="OL-SALARY", reference_type="TH Opening Line", reference_name="OL-SALARY", company="TOEFL House",
         payroll_payable_account="Salary Payable - TH", start_date="2026-09-23", end_date="2026-10-22", docstatus=1),
    dict(name="P-NOV", company="TOEFL House", payroll_payable_account="Salary Payable - TH",
         start_date="2026-10-23", end_date="2026-11-21", docstatus=1),
]
START, END = "2026-11-01", "2026-11-30"


class ReportReconciliationTests(unittest.TestCase):
    def setUp(self):
        SEQ[0] = 0
        self.rows = synthetic_gl()

    def test_balance_sheet_balances_including_opening(self):
        sheet = FR.balance_sheet(self.rows, END)
        self.assertEqual(sheet["assets"], D("174000"))  # cash 52000 + bank 105000 + stock 5000 + debtors 12000
        self.assertEqual(sheet["difference"], D("0"))

    def test_profit_and_loss_excludes_opening(self):
        pnl = FR.profit_and_loss(self.rows, START, END)
        self.assertEqual(pnl["income"], D("12000"))
        # Rent 8000 + new salary 25000; opening stock adjustment nets to
        # zero and is opening-flagged, so it never appears.
        self.assertEqual(pnl["expense"], D("33000"))
        self.assertEqual(pnl["profit"], D("-21000"))

    def test_cash_flow_reconciles_opening_to_closing(self):
        flow = FR.cash_flow(self.rows, START, END)
        self.assertEqual(flow["opening_cash"], D("170000"))
        self.assertEqual(flow["closing_cash"], D("157000"))
        self.assertEqual(flow["operating"], D("-13000"))
        self.assertEqual(flow["investing"], D("0"))
        self.assertEqual(flow["financing"], D("0"))

    def test_account_rollforward_opening_movement_closing(self):
        roll = {row["account"]: row for row in FR.account_rollforward(self.rows, START, END)}
        debtors = roll["Debtors - TH"]
        self.assertEqual(debtors["opening"], D("7000"))
        self.assertEqual(debtors["closing"], D("12000"))
        salary = roll["Salary Payable - TH"]
        self.assertEqual(salary["opening"], D("20000"))
        self.assertEqual(salary["closing"], D("33000"))

    def test_student_tuition_carry_forward(self):
        tuition = FR.student_tuition_rollforward(self.rows, FEES, START, END)
        self.assertEqual(len(tuition), 1)
        row = tuition[0]
        self.assertEqual(row["opening_outstanding"], D("7000"))
        self.assertEqual(row["billed_in_period"], D("12000"))
        self.assertEqual(row["collected_in_period"], D("7000"))
        self.assertEqual(row["closing_outstanding"], D("12000"))

    def test_salary_rollforward_opening_and_native(self):
        salaries = FR.salary_rollforward(self.rows, PERIODS, START, END)
        by_ref = {row["reference_name"]: row for row in salaries}
        self.assertEqual(by_ref["OL-SALARY"]["opening_outstanding"], D("20000"))
        self.assertEqual(by_ref["OL-SALARY"]["closing_outstanding"], D("8000"))
        self.assertEqual(by_ref["P-NOV"]["closing_outstanding"], D("25000"))

    def test_monthly_and_executive_compose(self):
        monthly = FR.monthly_report(self.rows, FEES, PERIODS, START, END)
        self.assertEqual(monthly["salary_closing"], D("33000"))
        self.assertEqual(monthly["receivables_closing"], D("12000"))
        dash = FR.executive_dashboard(self.rows, FEES, PERIODS, START, END)
        self.assertEqual(dash["cash_and_bank"], D("157000"))
        self.assertEqual(dash["balance_sheet_difference"], D("0"))

    def test_daily_report(self):
        daily = FR.daily_report(self.rows, "2026-11-15")
        self.assertEqual(daily["payments_today"], D("12000"))
        self.assertEqual(daily["receipts_today"], D("0"))

    def test_daily_internal_transfer_excluded_from_external_totals(self):
        rows = self.rows + [
            gl("Cash - TH", "Asset", "Cash", "2026-11-15", credit=3000, voucher_no="TRANSFER"),
            gl("Bank - TH", "Asset", "Bank", "2026-11-15", debit=3000, voucher_no="TRANSFER"),
        ]
        report = FR.daily_report(rows, "2026-11-15")
        self.assertEqual(report["internal_transfers_today"], D("3000"))
        self.assertEqual(report["receipts_today"], D("0"))
        self.assertEqual(report["payments_today"], D("12000"))
        self.assertEqual(report["opening_cash"] - D("12000"), report["closing_cash"])

    def test_future_opening_not_in_earlier_report(self):
        rows = self.rows + [
            gl("Cash - TH", "Asset", "Cash", "2026-12-01", debit=500, opening=True),
            gl("Retained Earnings - TH", "Equity", "", "2026-12-01", credit=500, opening=True),
        ]
        self.assertEqual(FR.account_rollforward(rows, START, END),
                         FR.account_rollforward(self.rows, START, END))
        self.assertEqual(FR.cash_flow(rows, START, END), FR.cash_flow(self.rows, START, END))

    def test_unbalanced_ledger_refused(self):
        broken = self.rows + [gl("Cash - TH", "Asset", "Cash", "2026-11-25", debit=1)]
        with self.assertRaises(ValueError):
            FR.balance_sheet(broken, END)

    def test_duplicate_and_cancelled_rows_refused(self):
        with self.assertRaises(ValueError):
            FR.clean_rows(self.rows + [self.rows[0]])
        bad = dict(self.rows[0], name="GL-X", is_cancelled=1)
        with self.assertRaises(ValueError):
            FR.clean_rows([bad])


if __name__ == "__main__":
    unittest.main()
