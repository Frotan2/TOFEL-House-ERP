"""Executive cash reporting must distinguish ledger, count and coverage."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"


def load_report():
    # Standalone pure projection: no database or simulated ERP posting.
    finance = types.ModuleType("toefl_house.finance")
    spec = importlib.util.spec_from_file_location(
        "toefl_house.finance.shamsi", APP / "finance/shamsi.py")
    shamsi = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shamsi)
    finance.shamsi = shamsi
    with patch.dict(sys.modules, {"toefl_house.finance": finance}):
        spec = importlib.util.spec_from_file_location(
            "executive_reporting_under_test", APP / "finance/executive_reporting.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


REPORT = load_report()
DAY = "2026-11-29"


def drawer(account="Cash A", opening=100, movement=20, closing=120):
    return dict(account=account, opening=opening, movement=movement, closing=closing)


def position(company="A", **kwargs):
    return dict({"company": company, "drawers": [drawer()], "close": None}, **kwargs)


def close(company="A", day=DAY, **kwargs):
    return dict({"company": company, "date": day, "total_expected": 120,
                 "total_counted": 120, "total_variance": 0}, **kwargs)


def values(facts):
    return {fact["label"]: fact["value"] for fact in facts}


class ExecutiveCashTests(unittest.TestCase):
    def test_daily_rollforward_and_unverified_physical_count(self):
        daily, _ = REPORT.executive_cash_facts(DAY, [position()], [])
        facts = values(daily)
        self.assertEqual(facts["A | Daily cash control"], "Open")
        self.assertEqual(facts["A | Opening cash"], "100.00 (base currency)")
        self.assertEqual(facts["A | Net cash movement today"], "20.00 (base currency)")
        self.assertEqual(facts["A | Physical cash counted"], "Not verified")

    def test_month_opening_read_uses_solar_boundary_and_same_drawer(self):
        reader = Mock(return_value=[drawer(opening=75)])
        _, monthly = REPORT.executive_cash_facts(DAY, [position()], [], reader)
        start, _ = REPORT.shamsi.month_bounds(REPORT.shamsi.month_key(DAY))
        reader.assert_called_once_with("A", ["Cash A"], start.isoformat())
        self.assertIn("45.00 (base currency)", values(monthly).values())

    def test_no_native_gl_permission_no_month_amount(self):
        _, monthly = REPORT.executive_cash_facts(DAY, [position()], [])
        self.assertIn("Unavailable", values(monthly).values())
        self.assertFalse(any("Net movement to date" in row["label"] for row in monthly))

    def test_currency_and_integrity_block_money_and_extra_reads(self):
        reader = Mock()
        for p in (position(currency_issue="foreign cash"), position(integrity_review=True)):
            daily, _ = REPORT.executive_cash_facts(DAY, [p], [], reader)
            self.assertNotIn("A | Expected closing cash", values(daily))
        reader.assert_not_called()

    def test_missing_or_wrong_account_in_month_read_is_unavailable(self):
        for rows in ([], [drawer(account="other")], [drawer(), drawer()]):
            _, monthly = REPORT.executive_cash_facts(
                DAY, [position()], [], lambda *_: rows)
            self.assertIn("Unavailable", values(monthly).values())

    def test_equal_opposite_drawer_variance_not_balanced(self):
        p = position(close=close(), drawer_variance=True)
        daily, _ = REPORT.executive_cash_facts(DAY, [p], [])
        self.assertEqual(values(daily)["A | Daily cash control"], "Variance review")
        self.assertEqual(values(daily)["A | Recorded net variance"], "0.00 (base currency)")

    def test_drift_never_shows_stale_count_as_actual(self):
        daily, _ = REPORT.executive_cash_facts(
            DAY, [position(close=close(), drift=True)], [])
        self.assertEqual(values(daily)["A | Daily cash control"], "Ledger drift")
        self.assertEqual(values(daily)["A | Physical cash counted"], "Not verified")

    def test_bad_amount_or_broken_rollforward_never_balanced(self):
        for bad in (float("nan"), True, None, 121):
            p = position(drawers=[drawer(closing=bad)], close=close())
            daily, _ = REPORT.executive_cash_facts(DAY, [p], [])
            self.assertEqual(values(daily)["A | Daily cash control"], "Integrity review")
            self.assertNotIn("A | Expected closing cash", values(daily))

    def test_companies_not_combined_and_duplicates_count_once(self):
        period = REPORT.shamsi.month_key(DAY)
        title = REPORT.shamsi.solar_month_label(period)
        daily, monthly = REPORT.executive_cash_facts(
            DAY, [position(), position("B")],
            [close(), close(), close("B"), close(day="2026-01-01")])
        self.assertEqual(values(daily)["B | Opening cash"], "100.00 (base currency)")
        self.assertEqual(values(monthly)[f"A | {title} observed close days"], 1)
        self.assertEqual(values(monthly)[f"A | {title} observed days requiring review"], 1)
        self.assertEqual(values(monthly)[f"B | {title} observed days requiring review"], 0)

    def test_count_mismatch_sets_control_review(self):
        daily, _ = REPORT.executive_cash_facts(
            DAY, [position(close=close(total_expected=100, total_counted=100))], [])
        self.assertEqual(values(daily)["A | Daily cash control"], "Integrity review")
        self.assertEqual(values(daily)["A | Physical cash counted"], "Review required")


if __name__ == "__main__":
    unittest.main()
