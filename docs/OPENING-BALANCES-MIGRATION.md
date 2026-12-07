# Opening Balances, Historical Obligations and Financial Reporting

The TOEFL House is an existing operating institute adopting this ERP. It
already has students who owe tuition, teachers and staff who earned
salary that is not yet fully paid, cash in drawers and bank accounts,
supplier debts, advances and book stock. This guide explains how those
real historical balances enter the new system **once**, correctly, and
how every financial report then reconciles from them. Nobody recreates
years of daily transactions, and nobody prepares recurring reports by
hand: the native ledger carries the balances forward automatically.

## The one rule that protects the accounts

Historical opening balances are posted as **one balanced native
`Journal Entry` with voucher type `Opening Entry`**, dated the day
before your cutover date, balanced against **Opening Balance Equity**
(retained earnings). They are never income, never expense and never
current-period cash transactions:

| Historical fact | Opening journal | Later settlement |
| --- | --- | --- |
| Student tuition billed, partly paid | Debit student receivable (net outstanding only) | Collect: debit Cash/Bank, credit receivable |
| Salary earned, partly paid | Credit salary payable (net outstanding only) | Pay: debit payable, credit Cash/Bank |
| Cash / bank counted at cutover | Debit Cash/Bank account | Normal live movements |
| Supplier / expense unpaid | Credit payable | Pay: debit payable, credit Cash/Bank |
| Tuition paid ahead (advance) | Credit advance liability | Applied when billed |
| Salary advance to employee | Debit advance asset | Recovered from later salary |
| Book stock counted | Native Stock Entry (Material Receipt) + reclassification leg | Normal book sales/issues |
| Fixed assets, prepaid, other debts | Debit asset / credit liability | Normal live movements |

Only the **outstanding remainder** posts. The gross historical amount
and the amount already paid before cutover stay on the opening line as
audit evidence — that cash already moved before cutover and is already
inside the opening cash/bank figures, so posting it again would invent
a transaction.

## Opening Balance and Migration Center

Open **Finance Desk → Opening Balance and Migration Center**
(`th-opening-centre`, Finance Officer / Finance Manager roles), or the
"Opening balances and migration" section of the Finance Desk.

### Step 1 — Cutover date and accounts

* **Company** — must be configured in **AFN**.
* **Cutover date** — the first live day in the new ERP. Historical payment and salary earned dates must be before it. Existing tuition contracts may retain a later semester end or payment due date. The opening journal posts the day before.
* **Opening Balance Equity account** — a leaf Equity account such as
  retained earnings. The wizard refuses Income/Expense accounts.
* **Cost center** — one cost center carries every opening leg, so later
  settlements reconcile dimension-for-dimension.
* **Stock Adjustment account** — required only when inventory lines are
  counted (normally the company's configured adjustment account).

A Fiscal Year covering the opening date must exist (Course Owner setup);
the Center refuses to post around a missing fiscal year.

### Step 2 — Historical lines (manual or Excel)

One row per obligation or balance. Use **Download Excel template** for
the workbook (with a Categories sheet and instructions), fill it in,
then import it for a validated preview — or type lines directly.
Nothing is saved by an import; the preview shows every error by row.

Categories: `STUDENT_TUITION_OUTSTANDING` (needs Due Date),
`SALARY_PAYABLE` (needs worked Period From/To), `STUDENT_ADVANCE`,
`EMPLOYEE_ADVANCE`, `CASH_BALANCE`, `BANK_BALANCE`, `SUPPLIER_PAYABLE`,
`OTHER_RECEIVABLE`, `PREPAID_EXPENSE`, `UNPAID_EXPENSE`, `INVENTORY`
(Item, Warehouse, Quantity, Rate; Gross = Quantity × Rate),
`FIXED_ASSET`, `OTHER_ASSET`, `OTHER_LIABILITY`.

Party must be an existing native Student / Employee / Supplier /
Customer record ID. Create the person first in the normal masters,
then migrate their balance. Duplicate lines (same category, party,
account and period/reference) are refused within a batch and against
every already-posted batch.

### Step 3 — Validation preview

Check the per-category totals (Gross / Already Paid / Outstanding) and
the **Opening Balance Equity plug**: that plug is your brought-forward
retained earnings. Compare it with the old system's trial balance —
if it disagrees, a line is missing; do not force it.

### Step 4 — Prepare, approve, post

1. **Finance Officer → Prepare draft batch.** The draft is stored with
   its preview totals and an audit trail. Re-clicking with the same
   request key never creates a second batch.
2. **Different Finance Manager → Approve.** The preparer cannot approve
   their own batch.
3. **Finance Manager → Post.** One submitted Opening Entry journal is
   created for nonzero balances (plus the opening stock entry for counted inventory). Fully settled batches retain evidence without a journal. The
   batch becomes read-only history.

**Void** (Finance Manager, with reason) cancels the native journals —
only while no settlement references the batch. After settlements
exist, reverse those settlement journals natively instead.

### Step 5 — Settle historical balances

* **Pay salary arrears** — one payment settles the oldest worked month
  first across *both* opening arrears and live Payroll Entries. No
  Payroll Entry is fabricated for history: opening salary references
  the opening line in the ledger, exactly as live salary references a
  Payroll Entry. Partial payment is normal; the remainder carries
  forward automatically. Print the receipt from
  **TH Opening Settlement Voucher** (or TH Payroll Settlement Voucher
  for live payroll journals).
* **Collect opening tuition** — FIFO against the student's opening
  arrears, into Cash/Bank. Live Fees collections keep using the normal
  counter receipt flow.
* **Pay supplier/other opening payable** — FIFO against opening lines.

Overpayment is refused: money beyond the reconciled historical balance
is an advance decision through the normal processes, never absorbed
silently into history.

### Step 6 — Reports

All reports are native Script Reports over the submitted GL, in AFN
with Solar Hijri periods, printable to PDF and exportable to Excel
from the report toolbar, in one consistent TOEFL House design:

`TH Daily Financial Report` · `TH Monthly Financial Report` ·
`TH Annual Financial Report` · `TH Cash and Bank Balance` ·
`TH Student Outstanding Tuition` · `TH Employee Salary Balance` ·
`TH Accounts Receivable and Payable` · `TH Income and Expense Report` ·
`TH Profit and Loss Statement` · `TH Balance Sheet` ·
`TH Cash Flow Statement` · `TH Executive Financial Dashboard` ·
`TH Opening Settlement Voucher`

Every report reconciles **opening balance + period movement = closing
balance** against the authoritative native ledger and refuses to print
when it does not balance. Opening rows count in opening/closing
balances but never in period income, expense or cash flow — so
collecting old arrears increases cash without inventing income, and
paying old salary arrears decreases cash without inventing expense.

## Upgrades and safety

* Posted opening batches and journals are ordinary native documents.
  Upgrades are additive only (indexes and marker fields); the migration
  patch `add_opening_journal_fields` never alters financial records.
  **Real opening balances survive future software upgrades.**
* Batches and opening journals can be written only from the Migration
  Center commands (Finance Officer prepares; Finance Manager approves,
  posts and voids). Desk, REST, import and direct-cancel writes are
  refused on every seam.
* Verify on synthetic data first: the test suites
  `tests/finance/test_opening_balance.py`,
  `tests/finance/test_opening_payroll.py` and
  `tests/finance/test_financial_reports.py` prove the full workflow —
  opening journal → settlements → reconciling reports — on isolated
  synthetic records before any real cutover.

## Owner checklist for go-live

1. Freeze the old system at the cutover date; print its trial balance,
   student arrears list, unpaid-salary list and bank statements.
2. Create native Student/Employee/Supplier records and the chart
   accounts (receivable, salary payable, advances, stock, equity).
3. Enter/import lines; preview; agree the equity plug to the old
   trial balance retained earnings.
4. Approve and post. Print TH Balance Sheet as of the cutover eve and
   agree it to the old trial balance.
5. Settle arrears from the Center as cash allows; issue live Fees and
   Payroll Entries only for post-cutover activity.

## Continuing semesters at cutover

Preserve the original start and end dates and agreed tuition, not the ERP
installation date. A 2,000 AFN contract with 2,000 already collected has
zero outstanding and creates no cash or receivable entry. A 1,500 AFN
historical payment leaves only 500 AFN receivable. Do not issue a second
Fees document for the same contract. Both live tuition billing commands
now refuse enrollments whose original date predates a posted company
cutover; use opening tuition settlements instead. A missing migrated
balance is a reconciliation issue, not permission to bill again.

A Course Owner can now select **Continue semester** on a finalized tuition
line in the Migration Center. The guarded command links one already
verified native Student and the original Program/Academic Year/Academic
Term to the approved historical tuition line. It submits the native
enrollment with the original start date, unique immutable opening-line
reference, and no new Fee or Sales Invoice. The normal Teaching Scheduler
can then form a class from submitted enrollments using original class
dates and permitted branches. The original end date remains on the
historical line; it is not a fabricated new semester.

This narrow route requires existing verified student identities and branch
facts, the original register reference, a finalized batch and an explicit
Owner confirmation. It is not yet a bulk student-master or cohort import,
does not import past attendance/assessments, and does not implement
deferred-revenue recognition. Never fabricate records or enter continuing
students as fresh admissions to work around these prerequisites. Native
posting, permissions and browser acceptance are still required.
