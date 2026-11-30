# Native multi-period payroll settlement: draft preparation

This branch develops the next step after the employee payable statement.
The pure server-side builder produces one unsaved ERPNext Journal Entry
proposal: one debit per allocated native Payroll Entry, one credit to the
verified funding account. Partial salary settlement does not create an advance
or a second expense. The native reference fields preserve document linkage.
Oldest worked period first; overpayment, currency/account mismatches, missing
or mixed dimensions and reception cash are refused.

No RPC, saved draft, payment, print receipt or production activation is added
by this increment. The output is not authorization and has no native name.
A future guarded command must acquire fresh account/payroll locks, validate
full GL coverage and current dimensions, approve the recipient and amount,
check cash/day restrictions and bank references, implement idempotent replay,
validate native submitted GL legs and receipt, and prove cancellation behavior.
Real native settlement and all release/owner gates remain required. Initial
support is deliberately limited to one base currency, one cost center, no
project, no alternate finance book and no custom accounting dimensions.
