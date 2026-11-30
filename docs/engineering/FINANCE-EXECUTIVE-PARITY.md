# Executive finance parity — implementation increment 1

This change ports a narrow, independently reviewable part of Finance Studio's
financial reporting into the existing Finance Manager desk. It does not port
the standalone application's SQLite ledger, update channel or independent
identities. ERPNext and HRMS remain the authoritative financial systems.

## Delivered in this increment

- Daily company-scoped ledger opening, movement, expected closing, physical
  count and variance. No cross-company currency total is introduced.
- Month-to-date opening and movement for the exact Afghan Solar Hijri period
  using the current enabled physical drawer cohort and the existing native
  cash ledger read. This is not the historical all-account cash-flow statement.
- Missing count, drift, conflicting balances, duplicate observed closes,
  individual drawer variance and currency/integrity failures are explicit.
- Monthly observed close dates and review dates from the bounded existing
  history. These are evidence counts, never a complete-day coverage ratio.
- Existing native report links, immutable close workflow and financial
  authority/activation restrictions are retained. No new write endpoint.

## Next increments and acceptance contracts

1. **Payroll account and payment workflow:** use authorized native HRMS and GL
   settlement documents, not slip counts or a parallel payable register.
   Reconcile open payable amounts to native allocations, earned month and
   actual payment date. A salary of AFN 10,000 paid in amounts of 500,
   2,000 and 5,000 must leave 2,500; a new 10,000 liability must yield
   12,500; a subsequent 5,000 payment must allocate 2,500 to each month,
   leave 7,500, and print a traceable receipt. FIFO must respect approved
   scope, actual payable dates, currency and native document links; it must
   not silently classify partial payment as an advance. Native posting,
   concurrency, idempotency, correction and permissions must be verified.
2. **Complete daily and monthly reports:** independent native cash/GL
   reconciliation by period and currency including historical drawer
   membership and bank transactions; separate internal transfer from external
   cash; link to native P&L and balance-sheet reports; tuition receivables,
   semester collection vs earned income, salary expense vs cash paid,
   supplier liabilities, inventory valuation and program results only when
   authoritative allocation data exists. Explicitly label unavailable metrics.
3. **Close coverage:** use the approved Friday policy and authorized exceptional
   closure records with complete per-company period data. Never infer missing
   cash closings or invent holidays from a truncated history.
4. **Owner dashboard / planning:** add reconciled reporting, budget versus
   actual and scenario-based cash forecasts with assumptions and permission
   gates; no fabricated profit or statutory/tax rules.
5. **Numbering and print:** verify native naming series, unique stable employee/
   student identities and voucher references under concurrency; confirm actual
   printed layout and reprints without creating another financial document.

The new sections require exact-head Owned suite, native integration, role and
browser acceptance. The preserved Windows installation remains on its
separate update/restore hold. This increment is not production authorization.
