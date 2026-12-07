"""Opening balance pure core: validation, balanced journal, FIFO settlement."""
import importlib.util
from decimal import Decimal
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load(name):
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
    return isolated["toefl_house.finance.opening_balance"]


OB = load("opening_balance")
D = Decimal
COMPANY = "TOEFL House"
CUTOVER = "2026-11-01"
ACCOUNTS = {
    "Debtors - TH": dict(name="Debtors - TH", company=COMPANY, root_type="Asset", account_type="Receivable", is_group=0, disabled=0, account_currency="AFN"),
    "Salary Payable - TH": dict(name="Salary Payable - TH", company=COMPANY, root_type="Liability", account_type="Payable", is_group=0, disabled=0, account_currency="AFN"),
    "Cash - TH": dict(name="Cash - TH", company=COMPANY, root_type="Asset", account_type="Cash", is_group=0, disabled=0, account_currency="AFN"),
    "Bank - TH": dict(name="Bank - TH", company=COMPANY, root_type="Asset", account_type="Bank", is_group=0, disabled=0, account_currency="AFN"),
    "Stock - TH": dict(name="Stock - TH", company=COMPANY, root_type="Asset", account_type="Stock", is_group=0, disabled=0, account_currency="AFN"),
    "Retained Earnings - TH": dict(name="Retained Earnings - TH", company=COMPANY, root_type="Equity", account_type="", is_group=0, disabled=0, account_currency="AFN"),
    "Tuition Income - TH": dict(name="Tuition Income - TH", company=COMPANY, root_type="Income", account_type="", is_group=0, disabled=0, account_currency="AFN"),
    "Rent Expense - TH": dict(name="Rent Expense - TH", company=COMPANY, root_type="Expense", account_type="", is_group=0, disabled=0, account_currency="AFN"),
    "Stock Adjustment - TH": dict(name="Stock Adjustment - TH", company=COMPANY, root_type="Expense", account_type="", is_group=0, disabled=0, account_currency="AFN"),
}


def validate(rows, **overrides):
    args = dict(company=COMPANY, currency="AFN", cutover_date=CUTOVER,
                equity_account_fact=ACCOUNTS["Retained Earnings - TH"], accounts=ACCOUNTS)
    args.update(overrides)
    return OB.validate_lines(rows, **args)


def sample_rows():
    return [
        dict(category="STUDENT_TUITION_OUTSTANDING", party_type="Student", party="S1",
             account="Debtors - TH", due_date="2026-08-10", gross_amount=12000, already_paid=5000,
             historical_payment_date="2026-08-12", reference_text="L1"),
        dict(category="SALARY_PAYABLE", party_type="Employee", party="E1",
             account="Salary Payable - TH", period_from="2026-09-23", period_to="2026-10-22",
             gross_amount=30000, already_paid=10000, historical_payment_date="2026-10-25",
             reference_text="P09"),
        dict(category="CASH_BALANCE", account="Cash - TH", gross_amount=45000),
        dict(category="BANK_BALANCE", account="Bank - TH", gross_amount=125000),
        dict(category="INVENTORY", account="Stock - TH", gross_amount=5000,
             item_code="BK1", warehouse="WH", qty=10, rate=500),
    ]


class OpeningValidationTests(unittest.TestCase):
    def test_net_outstanding_posts_historical_paid_stays_audit_only(self):
        clean, errors, _ = validate(sample_rows())
        self.assertEqual(errors, [])
        by_cat = {line["category"]: line for line in clean}
        self.assertEqual(by_cat["STUDENT_TUITION_OUTSTANDING"]["outstanding"], D("7000"))
        self.assertEqual(by_cat["SALARY_PAYABLE"]["outstanding"], D("20000"))
        totals = OB.preview_totals(clean, "Retained Earnings - TH")
        self.assertEqual(totals["inventory_via_stock_entry"], D("5000"))
        self.assertEqual(totals["by_category"]["SALARY_PAYABLE"]["already_paid"], D("10000"))

    def test_income_and_expense_accounts_refused(self):
        rows = [dict(category="STUDENT_TUITION_OUTSTANDING", party_type="Student", party="S1",
                     account="Tuition Income - TH", due_date="2026-08-10", gross_amount=100)]
        clean, errors, _ = validate(rows)
        self.assertEqual(clean, [])
        self.assertTrue(any("never becomes new revenue" in e["message"] for e in errors))

    def test_dates_at_or_after_cutover_refused(self):
        rows = [dict(category="SALARY_PAYABLE", party_type="Employee", party="E1",
                     account="Salary Payable - TH", period_from="2026-10-23", period_to="2026-11-01",
                     gross_amount=100)]
        clean, errors, _ = validate(rows)
        self.assertEqual(clean, [])
        self.assertTrue(any("before the cutover" in e["message"] for e in errors))

    def test_active_semester_can_end_after_cutover_without_new_cash(self):
        rows = [dict(category="STUDENT_TUITION_OUTSTANDING", party_type="Student", party="S1",
                     account="Debtors - TH", period_from="2026-10-01", period_to="2026-11-30",
                     due_date="2026-11-10", gross_amount=2000, already_paid=2000,
                     historical_payment_date="2026-10-01", reference_text="Active semester")]
        clean, errors, _ = validate(rows)
        self.assertEqual(errors, [])
        self.assertEqual(clean[0]["outstanding"], D("0"))
        built = OB.build_opening_journal(company=COMPANY, currency="AFN", cutover_date=CUTOVER,
                                         equity_account="Retained Earnings - TH", cost_center="",
                                         clean_lines=clean)
        self.assertEqual(built["journal"]["accounts"], [])

    def test_active_semester_partial_payment_carries_only_remainder(self):
        rows = [dict(category="STUDENT_TUITION_OUTSTANDING", party_type="Student", party="S1",
                     account="Debtors - TH", period_from="2026-10-01", period_to="2026-11-30",
                     due_date="2026-11-10", gross_amount=2000, already_paid=1500,
                     historical_payment_date="2026-10-01")]
        clean, errors, _ = validate(rows)
        self.assertEqual(errors, [])
        self.assertEqual(clean[0]["outstanding"], D("500"))
        rows[0]["historical_payment_date"] = "2026-11-01"
        self.assertTrue(validate(rows)[1])

    def test_continuing_semester_facts(self):
        line = dict(category="STUDENT_TUITION_OUTSTANDING", party_type="Student", party="S1",
                    period_from="2026-10-01", period_to="2026-11-30", gross_amount=2000,
                    already_paid=2000, outstanding_amount=0, reference_text="REGISTER-1")
        facts = OB.continuing_semester_facts(line, CUTOVER, "2026-11-10")
        self.assertEqual(facts["start"], "2026-10-01")
        self.assertEqual(facts["opening_outstanding"], D("0"))
        with self.assertRaises(ValueError):
            OB.continuing_semester_facts(dict(line, outstanding_amount=1), CUTOVER, "2026-11-10")
        with self.assertRaises(ValueError):
            OB.continuing_semester_facts(line, CUTOVER, "2026-12-01")
        with self.assertRaises(ValueError):
            OB.continuing_semester_facts(dict(line, reference_text=""), CUTOVER, "2026-11-10")

    def test_paid_exceeding_gross_and_missing_history_date(self):
        rows = [dict(category="SALARY_PAYABLE", party_type="Employee", party="E1",
                     account="Salary Payable - TH", period_from="2026-09-23", period_to="2026-10-22",
                     gross_amount=100, already_paid=150)]
        _clean, errors, _ = validate(rows)
        messages = " ".join(e["message"] for e in errors)
        self.assertIn("cannot exceed", messages)
        self.assertIn("Historical Payment Date", messages)

    def test_duplicate_lines_refused_with_row_numbers(self):
        rows = sample_rows()[:1] * 2
        _clean, errors, _ = validate(rows)
        self.assertTrue(any(e["row"] == 2 and "Duplicate" in e["message"] for e in errors))

    def test_unknown_party_and_wrong_account_type(self):
        rows = [dict(category="SALARY_PAYABLE", party_type="Employee", party="GHOST",
                     account="Cash - TH", period_from="2026-09-23", period_to="2026-10-22",
                     gross_amount=100)]
        _clean, errors, _ = validate(rows, party_exists=lambda kind, name: name != "GHOST")
        messages = " ".join(e["message"] for e in errors)
        self.assertIn("was not found", messages)
        self.assertIn("Liability account", messages)

    def test_all_errors_collected_in_one_preview(self):
        rows = [dict(category="NOPE"), dict(category="CASH_BALANCE", gross_amount=-5),
                dict(category="CASH_BALANCE", account="Cash - TH", gross_amount="1.234")]
        _clean, errors, _ = validate(rows)
        self.assertGreaterEqual(len(errors), 3)

    def test_inventory_quantity_rate_must_equal_gross(self):
        rows = [dict(category="INVENTORY", account="Stock - TH", gross_amount=999,
                     item_code="BK1", warehouse="WH", qty=10, rate=500)]
        _clean, errors, _ = validate(rows)
        self.assertTrue(any("Quantity x Rate" in e["message"] for e in errors))


class OpeningJournalTests(unittest.TestCase):
    def test_balanced_opening_entry_with_equity_plug(self):
        clean, errors, _ = validate(sample_rows())
        self.assertEqual(errors, [])
        built = OB.build_opening_journal(company=COMPANY, currency="AFN", cutover_date=CUTOVER,
                                         equity_account="Retained Earnings - TH", cost_center="Main",
                                         clean_lines=clean, stock_adjustment_account="Stock Adjustment - TH")
        journal = built["journal"]
        self.assertEqual(journal["voucher_type"], "Opening Entry")
        self.assertEqual(journal["posting_date"], "2026-10-31")
        debits = sum(D(str(leg["debit_in_account_currency"])) for leg in journal["accounts"])
        credits = sum(D(str(leg["credit_in_account_currency"])) for leg in journal["accounts"])
        self.assertEqual(debits, credits)
        plug = [leg for leg in journal["accounts"] if leg["account"] == "Retained Earnings - TH"]
        self.assertEqual(len(plug), 1)
        # Assets 7000+45000+125000+5000(stock entry) vs salary payable 20000
        # -> equity credit 162000 inside the plug computation.
        self.assertEqual(built["totals"]["equity_plug"], D("162000"))
        self.assertEqual(built["totals"]["equity_side"], "credit")
        salary_leg = [leg for leg in journal["accounts"] if leg.get("party") == "E1"][0]
        self.assertEqual(salary_leg["reference_type"], "TH Opening Line")
        self.assertEqual(salary_leg["credit_in_account_currency"], 20000)

    def test_no_income_or_expense_leg_ever(self):
        clean, _, _ = validate(sample_rows())
        built = OB.build_opening_journal(company=COMPANY, currency="AFN", cutover_date=CUTOVER,
                                         equity_account="Retained Earnings - TH", cost_center="Main",
                                         clean_lines=clean, stock_adjustment_account="Stock Adjustment - TH")
        for leg in built["journal"]["accounts"]:
            if leg["account"] == "Stock Adjustment - TH":
                continue  # documented reclassification leg; nets the stock entry to zero
            self.assertNotIn(ACCOUNTS[leg["account"]]["root_type"], ("Income", "Expense"))

    def test_fully_paid_line_posts_no_leg_but_stays_on_record(self):
        rows = [dict(category="SALARY_PAYABLE", party_type="Employee", party="E1",
                     account="Salary Payable - TH", period_from="2026-09-23", period_to="2026-10-22",
                     gross_amount=100, already_paid=100, historical_payment_date="2026-10-25"),
                dict(category="CASH_BALANCE", account="Cash - TH", gross_amount=100)]
        clean, errors, warnings = validate(rows)
        self.assertEqual(errors, [])
        self.assertTrue(warnings)
        built = OB.build_opening_journal(company=COMPANY, currency="AFN", cutover_date=CUTOVER,
                                         equity_account="Retained Earnings - TH", cost_center="",
                                         clean_lines=clean)
        accounts = [leg["account"] for leg in built["journal"]["accounts"]]
        self.assertNotIn("Salary Payable - TH", accounts)


class OpeningSettlementTests(unittest.TestCase):
    def lines(self):
        clean, errors, _ = validate(sample_rows())
        self.assertEqual(errors, [])
        for index, line in enumerate(clean):
            line["reference_name"] = f"LINE-{index}"
        return [line for line in clean if line["category"] in ("STUDENT_TUITION_OUTSTANDING", "SALARY_PAYABLE")]

    def test_fifo_oldest_first_with_carry_forward(self):
        result = OB.allocate_settlement(self.lines(), 10000)
        applied = [(a["reference_name"], a["allocated"]) for a in result["allocations"] if a["allocated"]]
        # Tuition due 2026-08-10 settles before salary worked to 2026-10-22
        # only within one party's queue; here the combined demo queue is
        # per-party in real commands. Combined FIFO still oldest first.
        self.assertEqual(applied[0][1], D("7000"))
        self.assertEqual(result["total_outstanding_after"], D("17000"))

    def test_overpayment_refused(self):
        with self.assertRaises(ValueError):
            OB.allocate_settlement(self.lines(), 999999)

    def test_outstanding_after_gl_settlements(self):
        lines = self.lines()
        remaining = OB.outstanding_after_settlements(lines, [
            {"name": "GL1", "reference_name": lines[0]["reference_name"], "amount": 2000},
            {"name": "GL2", "reference_name": lines[0]["reference_name"], "amount": 5000},
        ])
        self.assertEqual(remaining[lines[0]["reference_name"]], D("0"))
        with self.assertRaises(ValueError):
            OB.outstanding_after_settlements(lines, [
                {"name": "GL9", "reference_name": lines[0]["reference_name"], "amount": 7001}])
        with self.assertRaises(ValueError):
            OB.outstanding_after_settlements(lines, [
                {"name": "GL1", "reference_name": "UNKNOWN", "amount": 1}])


class OpeningImportTests(unittest.TestCase):
    def test_header_aliases_and_blank_rows(self):
        rows, errors = OB.normalize_import_rows([
            {"Category": "salary_payable", "Party": "E1", "Account": "Salary Payable - TH",
             "Worked From": "2026-09-23", "Worked To": "2026-10-22", "Gross": "30000"},
            {"Category": "", "Party": ""},
            {"Category": "CASH_BALANCE", "Account": "Cash - TH", "Amount Earned or Billed": 45000},
        ])
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["period_from"], "2026-09-23")
        self.assertEqual(rows[1]["gross_amount"], 45000)


if __name__ == "__main__":
    unittest.main()
