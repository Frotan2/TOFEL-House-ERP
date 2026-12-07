"""The pre-cutover billing guard must never create a second semester bill."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


class CutoverGuardTests(unittest.TestCase):
    def setUp(self):
        self.marker = None
        self.schema = True
        self.rows = [{"cutover_date": "2026-11-01"}]
        self.original = "2026-10-01"
        self.calls = []
        fake = types.ModuleType("frappe")
        fake.ValidationError = type("ValidationError", (Exception,), {})
        fake.db = types.SimpleNamespace(
            has_column=lambda *args: self.schema,
            exists=lambda *args: self.schema,
            get_value=self.get_value,
            sql=self.sql,
        )
        self.frappe = fake
        source = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house/finance/cutover_guard.py"
        spec = importlib.util.spec_from_file_location("isolated_cutover_guard", source)
        self.guard = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"frappe": fake}):
            spec.loader.exec_module(self.guard)

    def get_value(self, doctype, name, field):
        self.assertEqual(doctype, "Program Enrollment")
        self.assertEqual(name, "ENR")
        if field == "th_opening_line":
            return self.marker
        self.assertEqual(field, "enrollment_date")
        return self.original

    def sql(self, query, params, **kwargs):
        self.calls.append((query, params))
        if "for update" in query:
            return []
        self.assertIn("status='Posted'", query)
        return self.rows

    def test_migrated_marker_blocks_even_without_posted_batches(self):
        self.marker = "OPEN-LINE"
        self.rows = []
        with self.assertRaises(self.frappe.ValidationError):
            self.guard.guard_live_tuition("TH", "ENR")

    def test_historical_date_blocks_without_marker(self):
        with self.assertRaises(self.frappe.ValidationError):
            self.guard.guard_live_tuition("TH", "ENR")
        self.assertIn("for update", self.calls[0][0])
        self.assertEqual(self.calls[0][1], ("TH",))

    def test_new_semester_is_billable(self):
        self.original = "2026-11-01"
        self.guard.guard_live_tuition("TH", "ENR")

    def test_no_cutover_preserves_normal_billing(self):
        self.rows = []
        self.guard.guard_live_tuition("TH", "ENR")
        self.schema = False
        self.guard.guard_live_tuition("TH", "ENR")

    def test_ambiguous_cutover_and_missing_date_fail_closed(self):
        self.rows.append({"cutover_date": "2026-11-02"})
        with self.assertRaises(self.frappe.ValidationError):
            self.guard.guard_live_tuition("TH", "ENR")
        self.rows.pop()
        self.original = None
        with self.assertRaises(self.frappe.ValidationError):
            self.guard.guard_live_tuition("TH", "ENR")


if __name__ == "__main__":
    unittest.main()
