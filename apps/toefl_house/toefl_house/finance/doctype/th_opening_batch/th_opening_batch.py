"""Controller for TH Opening Batch: the Migration Center is the only write path.

A batch is a control record over native money documents, like TH Cashier
Day: it posts nothing by itself. Writes arrive exclusively through the
guarded commands in ``toefl_house.finance.opening`` (idempotent, audited,
separation of duties); a native form, REST call, import or direct cancel
is refused here on every seam.
"""
from frappe.model.document import Document

from toefl_house.finance import opening as opening_commands


class THOpeningBatch(Document):
    def validate(self):
        opening_commands.guard_opening_batch(self, "validate")


def guard(doc, method=None):
    opening_commands.guard_opening_batch(doc, method)
