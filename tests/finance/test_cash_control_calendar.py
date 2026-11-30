"""Calendar controls: no invented closure, no 25-row truncation."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from datetime import timedelta

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load():
    package = types.ModuleType("toefl_house")
    package.__path__ = [str(APP)]
    finance = types.ModuleType("toefl_house.finance")
    finance.__path__ = [str(APP / "finance")]
    modules = {"toefl_house": package, "toefl_house.finance": finance}
    for name in ("shamsi", "period_reporting", "cash_control_calendar"):
        fullname = "toefl_house.finance." + name
        spec = importlib.util.spec_from_file_location(fullname, APP / "finance" / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
        modules[fullname] = module
        setattr(finance, name, module)
    return module, finance.shamsi


M, S = load()


def close(day, name="C1", **kwargs):
    return dict(dict(name=name, company="TH", date=str(day), integrity_review=False,
                     drift=False, drawer_variance=False, total_expected=100,
                     total_counted=100, total_variance=0), **kwargs)


class CalendarTests(unittest.TestCase):
    def test_full_31_day_month_including_oldest(self):
        start, end = S.month_bounds("1405-01")
        records = [close(start + timedelta(days=i), str(i)) for i in range(31)]
        rows = M.monthly_cash_rows("TH", "1405-01", end, records)
        self.assertEqual(len(rows), 31)
        self.assertEqual(rows[0]["close"], "0")
        self.assertTrue(all(r["state"] == "Balanced" for r in rows))

    def test_current_month_excludes_future_dates_and_marks_missing_friday(self):
        start, _ = S.month_bounds("1405-01")
        rows = M.monthly_cash_rows("TH", "1405-01", start + timedelta(days=6), [])
        self.assertEqual(len(rows), 7)
        self.assertEqual(sum(r["state"] == "Friday - no submitted count" for r in rows), 1)
        self.assertTrue(all(r["counted"] is None for r in rows))

    def test_variance_even_when_net_zero(self):
        start, _ = S.month_bounds("1405-01")
        rows = M.monthly_cash_rows("TH", "1405-01", start,
                                  [close(start, drawer_variance=True)])
        self.assertEqual(rows[0]["state"], "Variance review")

    def test_bad_or_stale_closes_are_masked(self):
        start, _ = S.month_bounds("1405-01")
        for changes in ({"drift": True}, {"integrity_review": True},
                        {"total_counted": 200}, {"total_expected": None}):
            with self.subTest(changes=changes):
                row = M.monthly_cash_rows("TH", "1405-01", start,
                                          [close(start, **changes)])[0]
                self.assertIn("review", row["state"].lower())
                self.assertIsNone(row["counted"])

    def test_duplicate_date_not_counted_as_balanced(self):
        start, _ = S.month_bounds("1405-01")
        row = M.monthly_cash_rows("TH", "1405-01", start,
                                  [close(start), close(start, "C2")])[0]
        self.assertEqual(row["state"], "Duplicate closes - review")
        self.assertIsNone(row["expected"])

    def test_foreign_or_out_of_period_records_refused(self):
        start, _ = S.month_bounds("1405-01")
        for item in (close(start, company="Other"), close(start - timedelta(days=1))):
            with self.assertRaises(ValueError):
                M.monthly_cash_rows("TH", "1405-01", start, [item])


class PeriodHistoryReadTests(unittest.TestCase):
    def setUp(self):
        from tests.finance.test_cashier import load_cashier
        # The legacy loader injects stubs globally; keep those mutations
        # inside the same module-isolation pattern as other finance tests.
        with patch.dict(sys.modules):
            self.cashier = load_cashier()

    def test_period_header_read_includes_31st_day_and_checks_cardinality(self):
        from unittest.mock import Mock
        records = [{"name": str(i)} for i in range(31)]
        self.cashier.frappe.get_list = Mock(return_value=records)
        self.cashier.frappe.db.count = Mock(return_value=31)
        with patch.object(self.cashier, "_validate_cash_history", return_value=records) as validator:
            result = self.cashier.cashier_period_history("TH", "2026-03-21", "2026-04-20")
        self.assertEqual(len(result), 31)
        validator.assert_called_once_with(records, 31)
        options = self.cashier.frappe.get_list.call_args.kwargs
        self.assertEqual(options["limit_page_length"], 32)
        self.assertEqual(options["filters"]["date"], ["between", ["2026-03-21", "2026-04-20"]])

    def test_overflow_and_permission_filtered_omission_refuse_report(self):
        self.cashier.frappe.get_list = lambda *a, **k: [{}] * 32
        with self.assertRaises(self.cashier.frappe.ValidationError):
            self.cashier.cashier_period_history("TH", "2026-03-21", "2026-04-20")
        self.cashier.frappe.get_list = lambda *a, **k: []
        self.cashier.frappe.db.count = lambda *a, **k: 1
        with self.assertRaises(self.cashier.frappe.PermissionError):
            self.cashier.cashier_period_history("TH", "2026-03-21", "2026-04-20")


if __name__ == "__main__":
    unittest.main()
