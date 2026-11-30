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

## Native qualification added

The disposable native lifecycle runner now creates a new synthetic employee,
salary component, salary structure, payable account and two HRMS Payroll
Entries. It submits genuine native accrual journals, applies three partial
settlements and one two-period native Journal Entry, independently verifies
GL reference amounts and total debits/credits, refuses overpayment and checks
that native cancellation restores the liability. It restores the prior
synthetic payroll settings. This is test tooling, not a production payout
command; passing this scenario will not prove safe concurrent production
writes, approval, print receipt or customer installation.
