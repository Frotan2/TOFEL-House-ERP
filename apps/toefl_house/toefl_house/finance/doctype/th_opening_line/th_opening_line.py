"""Child row for TH Opening Batch lines.

Written only as part of a guarded Migration Center command; the parent
command owns validation. This controller keeps the stored snapshot
honest on any path: outstanding is always gross minus already paid, and
the duplicate-prevention line key is always recomputed from the fields.
"""
from frappe.model.document import Document

from toefl_house.finance import opening_balance as core


class THOpeningLine(Document):
    def validate(self):
        gross = core.exact_money(self.get("gross_amount"), "Gross Amount")
        paid = core.exact_money(self.get("already_paid") or 0, "Already Paid")
        self.set("outstanding_amount", float(gross - paid))
        self.set("line_key", core.line_key(
            self.get("category") or "", self.get("party_type") or "", self.get("party") or "",
            self.get("account") or "",
            str(self.get("period_from") or "")[:10], str(self.get("period_to") or "")[:10],
            str(self.get("due_date") or "")[:10], self.get("reference_text") or ""))
