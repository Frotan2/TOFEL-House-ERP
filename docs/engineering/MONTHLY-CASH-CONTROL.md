# Monthly cash control calendar

A native Script Report displays every elapsed date in a selected Afghan Solar
Hijri month for one authorized company. It uses all submitted cash-close
headers in that period (bounded to 31; overflow refuses), checks the
permission-filtered cardinality, and reuses native historical account,
variance, duplicate and drift validation. It does not add balances across
days or companies, declare uncounted Fridays closed, infer business-day
coverage, or create postings. Unverified figures are withheld. Historical
cash-account membership cannot be reconstructed from missing records.
Native GL report/read and Cashier Day/Company/Account read rights plus
company-wide scope are required. Verify the installed report, role gates,
calendar boundaries and native historical reconciliation before release.
