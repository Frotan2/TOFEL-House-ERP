# Native employee payroll balance — controlled reporting increment

Pinned source: HRMS a4768b441cff346def505e27f2a2229ee1e05b9b
(payroll_entry.py, set_payable_amount_against_payroll_payable_account and
set_accounting_entries_for_bank_entry); ERPNext
4048fb70e14d1843956fcdabb7c3cca75a1cbcdd (journal_entry.py GL mapping).
Native employee-wise payable GL credits and debits carry Payroll Entry
references. A Salary Slip alone is not proof of a liability or cash payment.

## Product

Finance Desk links to TH Employee Payroll Balance when native read/report
permissions and report access allow it. Filter by company, employee, native
base-currency payroll payable account and as-of date. The optional settlement
amount gives an oldest-worked-period allocation proposal. Report shows native
voucher references, worked period, credits, reductions, remaining balance and
proposed balance. It performs no document writes, creates no second ledger,
and cannot authorize or disburse salary.

A worked-month liability of 10,000, reduced by 500, 2,000 and 5,000, leaves
2,500. Another 10,000 accrual gives 12,500. A proposed 5,000 allocates 2,500
to each period and leaves 7,500. Native settlement still must be posted and
independently reconciled before claiming any payment.

## Deliberate boundaries

- This is the current noncancelled GL view with a posting-date cutoff, not
  a historical audit snapshot; reductions are not necessarily cash.
- Only employee-wise base-currency payable movements with proven native
  Payroll Entry references are supported; no guessing from salary slips,
  unassigned payroll, advances, unlinked opening balances or other accounts.
- Native permission-filtered, bounded reads; branch/dimension-restricted
  User Permissions are refused until independently qualified. Report results
  cannot be used as a write authorization or proof of full company coverage.
- An incomplete read or inconsistent reference must not produce a proposal.
- Before an actual payment workflow is implemented, verify native journal
  construction, balanced cash/bank and payable legs, employee/account and
  payroll reference identity, currency and cost-center allocation, approved
  permissions, re-read under locking, retries, cancellation/adjustment and
  receipt printing. No automatic advance. Existing activation and update
  restrictions remain unchanged.

Required acceptance: exact-head Owned suite, native HRMS disposable-site
accrual/payment and cancellation fixture (including partial settlements),
permissions and browser report rendering. No production claim until those
checks pass.
