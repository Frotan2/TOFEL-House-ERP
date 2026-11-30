"""Exact solar fiscal slices and safe native P&L summary handling."""
import importlib.util
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load():
    package = types.ModuleType("toefl_house")
    package.__path__ = [str(APP)]
    finance = types.ModuleType("toefl_house.finance")
    finance.__path__ = [str(APP / "finance")]
    modules = {"toefl_house": package, "toefl_house.finance": finance}
    for name in ("shamsi", "period_reporting", "annual_financial"):
        fullname = "toefl_house.finance." + name
        spec = importlib.util.spec_from_file_location(fullname, APP / "finance" / (name + ".py"))
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, modules):
            spec.loader.exec_module(module)
        modules[fullname] = module
        setattr(finance, name, module)
    return module, finance.shamsi


M, S = load()


def summary(income=100, expense=70, profit=30, currency="AFN"):
    return dict(income=income, expense=expense, profit=profit, currency=currency)


class AnnualFinanceTests(unittest.TestCase):
    def test_year_contains_all_twelve_nonoverlapping_native_ranges(self):
        start, end = S.fiscal_year_bounds(1405)
        native = Mock(return_value=summary())
        rows = M.annual_profit_rows(1405, end, "AFN", native)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["from_date"], str(start))
        self.assertEqual(rows[-1]["to_date"], str(end))
        for index in range(12):
            a, b = S.month_bounds(f"1405-{index + 1:02d}")
            self.assertEqual(native.call_args_list[index].args, (str(a), str(b)))
        self.assertEqual(sum(r["profit"] for r in rows), Decimal("360"))

    def test_partial_month_excludes_future_and_comparison(self):
        start, _ = S.month_bounds("1405-02")
        native = Mock(side_effect=[summary(), summary(200, 150, 50)])
        rows = M.annual_profit_rows(1405, start + timedelta(days=4), "AFN", native)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["status"], "Partial")
        self.assertIsNone(rows[-1]["income_change_pct"])
        self.assertEqual(native.call_args_list[-1].args[-1], str(start + timedelta(days=4)))

    def test_profit_margin_and_monthly_income_change(self):
        _, end = S.month_bounds("1405-02")
        native = Mock(side_effect=[summary(), summary(200, 150, 50)])
        rows = M.annual_profit_rows(1405, end, "AFN", native)
        self.assertEqual(rows[-1]["margin_pct"], Decimal("25.00"))
        self.assertEqual(rows[-1]["income_change_pct"], Decimal("100.00"))

    def test_nonpositive_income_has_no_margin_or_growth_denominator(self):
        _, end = S.month_bounds("1405-02")
        native = Mock(side_effect=[summary(0, 50, -50), summary()])
        rows = M.annual_profit_rows(1405, end, "AFN", native)
        self.assertIsNone(rows[0]["margin_pct"])
        self.assertIsNone(rows[1]["income_change_pct"])

    def test_invalid_native_summary_refuses_entire_report(self):
        _, end = S.month_bounds("1405-01")
        for result in (summary(currency="USD"), summary(profit=29),
                       summary(income=None), summary(expense=True), summary(profit=float("nan"))):
            with self.subTest(result=result), self.assertRaises(ValueError):
                M.annual_profit_rows(1405, end, "AFN", lambda *_: result)

    def test_future_year_never_queries_native_report(self):
        start, _ = S.fiscal_year_bounds(1405)
        native = Mock()
        with self.assertRaises(ValueError):
            M.annual_profit_rows(1405, start - timedelta(days=1), "AFN", native)
        native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
