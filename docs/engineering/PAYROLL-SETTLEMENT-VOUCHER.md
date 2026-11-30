# Payroll settlement voucher

A native read-only report verifies the submitted Journal Entry and complete
authorized noncancelled GL rows before displaying one employee's exact
multi-period payroll settlement. It uses the original native voucher number
for reprints. Draft/cancelled, mixed party, account or currency, missing
references, and mismatched totals are refused. Native report print/export
remains subject to installed permissions. This is accounting evidence, not
proof of physical cash delivery or bank clearance. No payment command,
independent receipt serial, or new accounting record is created.

The native synthetic payroll scenario now checks the actual combined journal
against this projection and refuses a cancelled voucher. Browser print layout
and authorized native report entry point still require acceptance.
