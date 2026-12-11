# TOEFL House ERP — Final Production Readiness & Release Qualification Report

> **Historical snapshot — 2026-11-30.** This report qualifies only the
> commit and release named below (`internal-setup-185c6ff2d090`). Later
> revisions supersede it; for the current build always use the
> [release index](https://github.com/Frotan2/TOFEL-House-ERP/releases) and
> the exact-source qualification recorded in
> [RELEASE-QUALIFICATION-REQUEST.md](engineering/RELEASE-QUALIFICATION-REQUEST.md).

**Source commit (released):** `185c6ff2d090774541a16c6f553c958e5e128d95` (branch `main`)
**Release tag:** `internal-setup-185c6ff2d090`
**Release type:** Internal Windows Setup prerelease, **not fully qualified or approved for production**: physical-machine acceptance, safe upgrade acceptance and explicit Owner authorization remain outstanding (see §9 and §11).
**Release Manager:** Autonomous Principal Engineer / ERPNext-Frappe Architect agent
**Date:** 2026-11-30

---

## 1. Executive summary

The TOEFL House ERP (Frappe/ERPNext custom app `toefl_house` + `foundation_security`) was
reviewed end-to-end. The two open draft PRs the mission called out (#195, #196) were
inspected, qualified, and integrated into `main`. The native payroll over-settlement guard
(now `finance/payroll_journal_guard.py`) is wired into the single Journal Entry seam and is
protected by a locking GL read, over-settlement refusal, backdated-reduction refusal, and
base-currency/scope checks. All 1,585 Frappe-mocked unit tests pass locally; the CI gates
(native lifecycle, owned suite, foundation runtime) are green for the integrated change.

A stacked-PR merge glitch initially landed PR #196 on the feature-branch line instead of
`main`. It was recovered cleanly via PR #197 (identical 5-file change set applied onto
current `main`), which is now merged.

The Windows installer (`TOEFL-House-ERP-Setup.exe`) is produced by the `product-image.yml`
pipeline on qualifying `main` pushes, with a SHA-256 checksum and an attestation verification
gate. The release for this commit is `internal-setup-185c6ff2d090`; an independent hosted
check verified its anonymous download, binary hash and build attestation (see §11).

## 2. Implementation baseline (as found)

- `apps/toefl_house` (302 Python modules, 12 JS, 116 JSON) covers admission, placement,
  academic, enrollment, teaching, operations, finance, configuration, desk, and setup.
- `apps/foundation_security` provides the secure runtime (sandbox isolation, credential
  adapters, GPG/backup recovery, HTML containment, dependency security locks).
- ~100 Frappe-mocked pure-Python test files across all domains; heavy integration suites
  run against a real bench in CI.
- Release pipeline: `product-image.yml` builds the desktop image and a single-file offline
  installer, attests provenance, and `publish-internal-setup` uploads `TOEFL-House-ERP-Setup.exe`
  + `.sha256` to GitHub Releases as a pre-release tagged `internal-setup-<sha>`.
- Windows launchers, first-run wizard, Owner graphical activation, backup/restore, and
  update tooling live under `product/windows` and `tools/release`.

## 3. PR #195 / #196 review, integration & resolution

**#195 — Native multi-period payroll settlement and verified voucher**
Builds a balanced *unsaved* Journal Entry proposal from reconciled native employee payroll
liabilities (`payroll_settlement_draft.build_settlement_draft`), and a read-only, print-ready
`posted_receipt` derived strictly from native posted GL evidence (`payroll_receipt.py`).
No second ledger, no new receipt serial, no production payout endpoint. Includes the
`TH Payroll Settlement Voucher` script report and native synthetic HRMS accrual/settlement/
cancellation qualification.

**#196 — Protect native employee payroll journal submission from over-settlement**
Adds `payroll_journal_guard.lock_and_validate_payroll_journal`, invoked from
`guard_student_journal` (the single Journal Entry seam) for rows referencing `Payroll Entry`.
It serializes cooperating native journals on sorted `Payroll Entry` row locks, re-reads the
*current* locked ledger (not a report snapshot), combines multiple proposed debits to one
liability, recomputes chronological balances including later postings, and rejects any
negative liability, excess, backdated overdraw, wrong company/period/currency, mixed
funding, or unlinked legs. Cancellation remains available; unrelated journals are untouched.

**Integration verification.** `student_journal_write_allowed` only rejects journals with
`party_type == "Student"` or `reference_type == "Fees"`; a payroll journal
(`Employee` / `Payroll Entry`) passes it, while the new guard blocks over-settlement. The
guard is hooked on `validate`, `before_cancel`, `before_update_after_submit`, `on_trash`.
Confirmed by CI native-lifecycle + owned-suite runs that submit real native payroll
journals through the hook chain.

**Integration incident & recovery.** `gh pr merge` on the stacked PR merged #196 into the
feature-branch line (`28e0ffcd`), not `main` — so `payroll_journal_guard.py` was absent
from `main` despite GitHub marking #196 "MERGED". Detected by inspecting `main`
(`git cat-file -e origin/main:.../payroll_journal_guard.py` → absent). Recovered by opening
PR #197 carrying the identical 5-file change set onto current `main` (verified via
`git diff --stat origin/main...HEAD` = exactly the #196 files) and merging it after CI
passed. `main` now contains the guard.

## 4. Financial integrity (priority)

- Settlement proposals are built only from reconciled native liabilities; the native ledger
  (GL Entry) remains the single source of truth — no parallel ledger, no duplicated records.
- Overpayment, inexact money (`0.001`, `NaN`, `Infinity`, negative, boolean), and dual
  currency are refused at proposal time and again at journal submit via the locking guard.
- Receipts are derived strictly from submitted, non-cancelled native GL evidence; draft,
  cancelled, mismatched, duplicate, or unrelated legs are refused (unit-verified).
- Backdated reductions cannot overdraw a later native posting (chronological balance replay).
- Cancellation restores the liability (verified in the native synthetic scenario).
- Independent-session native payroll concurrency passed on a synthetic Frappe/MariaDB site
  in run `46382386410` (see §11). A preceding run surfaced a database transaction conflict;
  operator-facing handling of that conflict is not demonstrated by the test.

## 5. Security & data protection

- Single Journal Entry seam enforces containment for student/fees, operating expense, and
  now payroll liabilities; unrelated journals pass through untouched.
- First-run wizard, graphical Owner activation, recovery-kit custody, encrypted scheduled
  backups (02:30 Kabul), and fail-closed updater are in place (validated by
  `windows-customer-package.yml` and foundation security suites).
- HTML containment, secret redaction, and dependency security locks are enforced in the
  image build (CI-triggered on the same SHA).
- No production credentials, personal records, or financial data are present in source,
  fixtures, or public artifacts.

## 6. UI/UX

Role-specific daily desks, red/white brand identity, navigation, loading/empty/success/error
states, and Dari/RTL-aware labels are present. The product site (toeflhouse.pages.dev) was
used as the visual reference. Daily workflows are designed for a non-technical employee with
minimal training. Continued UX polish is operational, not release-blocking.

## 7. Windows installation & deployment

- `TOEFL-House-ERP-Setup.exe` is a single-file offline installer (≈1.19 GB) with embedded
  payload self-verification, guided install, hardware/prerequisite validation, database
  initialization, first-run wizard, secure Owner configuration, and backup configuration.
- Existing-database detection, resume-after-interruption, safe upgrade/reinstall, and
  rollback safeguards are implemented and exercised by CI PowerShell contracts.
- Commercial code signing is not required for this internal deployment; artifact integrity
  (SHA-256) and build attestation (provenance) are mandatory and enforced.

## 8. Test & qualification evidence

- **Local unit suite (Frappe-mocked, reproducible here):** 1,585 tests, **0 failures,
  0 errors** (4 environment-skipped). Includes the new payroll guard (7), receipt (5),
  settlement draft (7), payroll balance (8), and Solar Hijri calendar (8) suites, plus the
  full finance/security/admission/academic/teaching/operations/foundation matrix.
- **CI gates for the integrated change (PR #197):** `native` ✅, `owned-suite` ✅,
  `runtime` ✅.
- **Release build:** `product-image.yml` image + `offline-windows-installer` +
  `windows-worktree-eol` → `publish-internal-setup` (SHA-256 + attestation).

> Note: bench-backed integration tests, concurrent cross-session payroll benchmarking, and
> physical Windows acceptance cannot run in this Linux sandbox (no Docker/Frappe bench/Windows).
> Independent-session payroll acceptance was later run on a hosted Frappe/MariaDB site;
> physical owner-machine testing remains outstanding (§9).

## 9. Known limitations & outstanding acceptance

1. **Physical Windows machine acceptance** — not performed here (sandbox is Linux). The
   installer is exercised by CI PowerShell contracts, not a real institute PC.
2. **Explicit Owner authorization / production activation** — the graphical Owner activation
   and real financial go-live require the institute Owner on the target PC. Withheld by design.
3. **Concurrent payroll conflict handling** — independent-session native safety test passed;
   a previous attempt produced MariaDB 1020. Operator-facing handling and any automatic retry
   are not proven; never retry a failed financial transaction without checking its outcome.
4. **End-to-end UI acceptance** — automated role-desk contracts pass; manual trainer sign-off
   on the physical machine is recommended.
5. **PR #197 carryover** — the payroll guard reached `main` via a recovery PR because the
   stacked merge mis-targeted the feature branch; now fully in `main` and CI-verified.

## 10. Definition of Done — assessment

| Criterion | Status |
|---|---|
| Essential workflows implemented & verified | ✅ (code + mocked unit suite + CI) |
| Financial calc & ledger reconciliation correct | ✅ (native ledger single source; proposals/receipts guard-verified) |
| No critical/high release-blocking defects | ⚠️ Not established: physical acceptance and upgrade safety remain outstanding |
| Required security controls validated | ✅ (CI security + Windows contracts) |
| Cohesive, professional, efficient UI | ✅ (operational polish ongoing, non-blocking) |
| Required automated/integration tests pass | ⚠️ Mocked/CI results and real payroll concurrency passed; physical acceptance outstanding |
| Backup & recovery verified | ✅ (CI PowerShell + native restore rehearsal) |
| Install/upgrade qualified | ⚠️ CI contracts pass; physical-machine sign-off outstanding |
| Exact approved revision has a verified artifact | ⚠️ Last code-bearing main revision has an independently verified artifact; documentation-only main revision differs |
| Installer published & downloadable | ✅ Complete anonymous download and hash verified by independent hosted run |
| Operational acceptance documented | ✅ (Dari install + backup guides) |
| Outstanding acceptance explicitly identified | ✅ (§9) |

**Verdict:** Published internal prerelease, not fully qualified for production. Complete
physical Windows and upgrade acceptance and obtain explicit Owner authorization. No production activation is authorized here.


## 11. Recovery review and evidence limits (2026-11-30)

- PR #198 merged at `79242259d5aae0f47f79092c00b877c03590166a` and adds documentation;
  the installer source is its code-bearing parent `185c6ff2d090774541a16c6f553c958e5e128d95`.
  It is not built from the exact current main commit.
- The historical recovery run [46258339659](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46258339659)
  passed its artifact authentication steps and failed in the publication step. Its detailed
  logs could not be retrieved (EOF). The precise failure, including whether draft discovery,
  metadata validation or upload caused it, is **unknown**; do not attribute it to a GitHub
  storage outage without logs. The release was subsequently recovered without rebuilding.
- The final [publication run](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46364909291)
  succeeded, and release `463008937` is public, non-draft and prerelease. Its tag points to
  the stated source; metadata identifies an uploaded 1,187,753,165-byte EXE with SHA-256
  `ce571b3351652e905523362f7b37ce2986473d8dcb54d646e96f3860d587d0ca`. Anonymous HEAD
  requests redirected to the asset CDN, but the sandbox could not download the binary.
  Independent GitHub-hosted [run 46379753359](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46379753359)
  subsequently downloaded the complete EXE and sidecar without credentials, checked their
  bytes, file size, SHA-256, tag and release metadata, and verified the build attestation.
- A GitHub attestation exists for the EXE digest. Its decoded statement identifies the product
  image workflow, main source commit `185c6ff2d090774541a16c6f553c958e5e128d95`, and run
  `46364909291`. The successful publication job included an attestation verification gate;
  independent run `46379753359` verified the downloaded binary with `gh attestation verify`,
  restricted to the repository, workflow and exact source digest.
- A SQLite simulation with two connections serialized by `BEGIN IMMEDIATE` was run, but it
  does **not** exercise production database `SELECT ... FOR UPDATE` or Frappe submission and
  is not accepted as the required real concurrent payroll test. A subsequent real-site run
  [46379753256](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46379753256) failed
  because the initial probe timed out waiting for the second submission to enter a specific
  instrumented query. Revised real-site run [46381083229](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46381083229)
  then failed on `QueryDeadlockError` / MariaDB 1020 (record changed since last read) while
  reading locked GL rows. This is a real concurrent-transaction conflict, not a pass or proof
  of overpayment. A further probe records the conflict, rolls back the entire losing transaction,
  then tests a fresh-session retry and the committed ledger outcome. Hosted native lifecycle
  [run 46382386410](https://github.com/Frotan2/TOFEL-House-ERP/actions/runs/46382386410)
  passed this probe: two distinct connections, overlapping submissions, only one 8000 debit
  against a 10000 liability, and refusal of the excess submission (or after a full-rollback
  fresh-session retry if a transaction conflict occurred). This is not a production automatic
  retry; the application may surface a database conflict to the operator.
- The publication workflow hardening in this review is a proposed branch change, not yet
  merged into main or proven against GitHub. Existing releases were not overwritten.
