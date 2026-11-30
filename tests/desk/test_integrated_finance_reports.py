"""Integrated finance desk must preserve native report permission checks."""
import unittest
from tests.desk.test_desk_contract import _import_desk


class IntegratedFinanceReportTests(unittest.TestCase):
    def test_sections_use_native_report_permissions(self):
        desk = _import_desk("finance", roles={"Finance Manager"})
        frappe = desk.frappe

        class MissingReport(Exception):
            pass

        class Report(dict):
            def is_permitted(self):
                return self.get("permitted", False)

        frappe.DoesNotExistError = MissingReport
        reports = {
            "Balance Sheet": Report(permitted=True),
            "Trial Balance": Report(permitted=False),
            "Cash Flow": Report(permitted=True, disabled=1),
            "Accounts Payable": Report(permitted=True),
            "Budget Variance Report": Report(permitted=True),
        }

        def cached(doctype, name):
            if name not in reports:
                raise MissingReport(name)
            return reports[name]

        frappe.get_cached_doc = cached
        frappe.has_permission = lambda doctype, ptype="read", user=None: (
            (doctype, ptype) in {("GL Entry", "report"), ("Purchase Invoice", "report")})
        payload = desk.work()
        sections = {row["id"]: row for row in payload["sections"]}
        self.assertEqual(sections["daily-financial-review"]["kind"], "facts")
        self.assertEqual(sections["monthly-financial-review"]["kind"], "facts")
        links = sections["management-financial-statements"]["items"]
        self.assertEqual([link["slug"] for link in links], [
            "query-report/Balance Sheet", "query-report/Accounts Payable"])
        self.assertNotIn("employee-payroll-report", sections)


if __name__ == "__main__":
    unittest.main()
