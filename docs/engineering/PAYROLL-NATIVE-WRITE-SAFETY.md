# Native employee payroll journal safety

Extend the existing Journal Entry guard with sorted Payroll Entry row locks,
after the existing Cash lock. Native payroll credits, settlements and
cancellations cooperate on these locks. For individual employee-linked
reductions at submit, a locking GL read verifies the selected company,
payable account, employee, period and base currency; multiple proposed
debits to one liability are combined. Recompute chronological balances
including later native postings, and reject any negative liability.
The native qualification deliberately bypasses the draft builder and tests
direct Journal Entry submission with an excessive amount.

Scope is intentionally limited to employee-linked native Journal Entry
payroll references. This does not replace HRMS, prevent unrelated/unlinked
native postings, certify arbitrary dimensions, or establish end-to-end
idempotency or physical payment authority. Real concurrent-session testing,
cash-day and funding controls, an atomic guarded payment command, explicit
approval, and customer installation still require qualification. No live
activation is changed. Cancellation remains available; corrections and
unlinked opening liabilities need independent reconciliation.
