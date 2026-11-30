"""Exercise the report's authorization and completeness boundary without a site."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

from tests.finance.test_payroll_balance import M, PERIODS, history

APP = Path(__file__).resolve().parents[2] / "apps/toefl_house/toefl_house"
REPORT = APP / "finance/report/th_employee_payroll_balance/th_employee_payroll_balance.py"


class Denied(Exception):
    pass


class Invalid(Exception):
    pass


def matches(row, filters):
    for key, value in filters.items():
        actual = row.get(key)
        if isinstance(value, list):
            op, target = value
            if op == "in":
                if actual not in target:
                    return False
            elif op == "<=":
                if actual is None or actual > target:
                    return False
            elif op == "!=":
                if actual == target:
                    return False
            elif op == "is" and target == "not set":
                if actual not in (None, ""):
                    return False
            else:
                if op not in ("in", "<=", "!=", "is"):
                    raise AssertionError(op)
        elif actual != value:
            return False
    return True


class PayrollReportTests(unittest.TestCase):
    def setUp(self):
        self.world = {
            "Company": [{"name": "C", "default_currency": "AFN"}],
            "Employee": [{"name": "E1", "company": "C"}],
            "Account": [{"name": "Wages", "company": "C", "account_type": "Payable",
                         "root_type": "Liability", "account_currency": "AFN", "is_group": 0}],
            "Payroll Entry": [dict(row) for row in PERIODS],
            "GL Entry": history(),
        }
        self.roles = {"Finance Manager"}
        self.scope = []
        self.hidden = set()
        self.denied = set()

        def get_rows(doctype, filters):
            return [row for row in self.world.get(doctype, []) if matches(row, filters)]

        def get_list(doctype, fields, filters, order_by, limit_page_length):
            rows = [row for row in get_rows(doctype, filters)
                    if row["name"] not in self.hidden]
            return [{k: row.get(k) for k in fields} for row in rows[:limit_page_length]]

        frappe = types.ModuleType("frappe")
        frappe.PermissionError = Denied
        frappe.ValidationError = Invalid
        frappe.session = types.SimpleNamespace(user="finance@example.test")
        frappe.get_roles = lambda user: self.roles
        frappe.has_permission = lambda doctype, ptype: (doctype, ptype) not in self.denied
        frappe.get_all = Mock(side_effect=lambda *a, **k: self.scope)
        frappe.get_list = Mock(side_effect=get_list)
        frappe.db = types.SimpleNamespace(
            get_value=lambda *a: 1,
            count=Mock(side_effect=lambda doctype, filters: len(get_rows(doctype, filters))),
        )
        utils = types.ModuleType("frappe.utils")
        utils.today = lambda: "2026-11-30"
        self.frappe = frappe
        with patch.dict(sys.modules, {"frappe": frappe, "frappe.utils": utils,
                                     "toefl_house.finance.payroll_balance": M}):
            spec = importlib.util.spec_from_file_location("payroll_report_under_test", REPORT)
            self.report = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.report)
        self.filters = {"company": "C", "employee": "E1", "account": "Wages",
                        "as_of": "2026-11-30", "proposed_payment": 5000}

    def test_report_rows_and_native_vouchers(self):
        columns, rows, message = self.report.execute(self.filters)
        self.assertTrue(columns)
        self.assertEqual([row["proposed"] for row in rows], [2500, 2500])
        self.assertEqual([row["remaining_after_proposal"] for row in rows], [0, 7500])
        self.assertIn("JV-1", rows[0]["voucher_refs"])
        self.assertIn("not verified cash payments", message)

    def test_nonfinance_and_branch_scope_denied_before_financial_reads(self):
        for roles, scope in (({"Reception"}, []), ({"Finance Manager"}, [
                {"allow": "Branch", "for_value": "B"}]), ({"Finance Manager"}, [
                {"allow": "Company", "for_value": "Other"}])):
            self.roles, self.scope = roles, scope
            with self.assertRaises(Denied):
                self.report.execute(self.filters)
        self.frappe.get_list.assert_not_called()
        self.frappe.db.count.assert_not_called()

    def test_native_read_denial(self):
        self.denied.add(("GL Entry", "read"))
        with self.assertRaises(Denied):
            self.report.execute(self.filters)

    def test_hidden_gl_row_prevents_partial_balance_and_proposal(self):
        self.hidden.add("2")
        with self.assertRaisesRegex(Denied, "Complete authorized"):
            self.report.execute(self.filters)

    def test_unattributed_posting_refuses_employee_allocation(self):
        self.world["GL Entry"][0]["party"] = None
        with self.assertRaisesRegex(Invalid, "Unattributed"):
            self.report.execute(self.filters)

    def test_empty_slice_is_not_a_certified_zero(self):
        self.world["GL Entry"] = []
        filters = dict(self.filters, proposed_payment=None)
        _, data, message = self.report.execute(filters)
        self.assertEqual(data, [])
        self.assertIn("do not infer a verified zero salary", message)


if __name__ == "__main__":
    unittest.main()
