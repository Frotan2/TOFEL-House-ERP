# Linux operational acceptance worksheet

Status: **NOT RUN / REJECT**. This blank worksheet is for a dedicated
synthetic trial of an exact qualified release, not evidence or a substitute
for the installed activation workflow. Never enter real institutional data,
credentials, keys, or recovery material into this document. Keep filled
copies in controlled evidence storage outside the checkout.

## Evidence identity (repeat for every run)

| Field | Observation |
| --- | --- |
| Exact Git commit / branch or tag | NOT RECORDED |
| Product image CI run / manifest SHA-256 / image ID | NOT RECORDED |
| Attestation verification and trusted repository | NOT RUN |
| Trial host identifier (non-secret), Ubuntu / Docker / Compose versions | NOT RECORDED |
| Fixture ID, timezone, observation start/end UTC | NOT RECORDED |
| Reviewer and accountable role | NOT RECORDED |
| Evidence location and digest / unresolved findings | NOT RECORDED |

## G1 — exact source, image, and release

- [ ] Review and commit the source on an integration branch. Run the exact
  commit's Owned suite (including Ruff and hash-pinned dependencies),
  Native lifecycle integration, Foundation runtime, Linux deployment
  contract and Product image workflows. No inherited baseline pass.
- [ ] Verify the actual provider attestation from the expected repository
  for the manifest, not just a checksum copied from the package.
- [ ] Use the matching clean checkout and release directory; verify with
  `linux_host.py verify` as described in [Linux deployment](LINUX-DEPLOYMENT.md).
  Preserve the output and record the independently verified manifest digest.
- [ ] Review unresolved dependency/advisory dispositions against the exact
  shipped image and recorded runtime scope. Do not waive missing tests.

## G2 — host, services and single-writer boundary

- [ ] Record capacity and isolated host preflight. Existing or partial
  storage is a preservation hold; stop rather than clean or overwrite.
- [ ] Start only the synthetic fresh trial with its verified release.
- [ ] Verify bootstrap exited successfully, service health, worker and
  scheduler execution, local HTTP, realtime and DB persistence after a
  controlled restart. Record resource usage and representative workload
  latencies; no throughput claim from an idle snapshot.
- [ ] Confirm one authoritative writer; independently fence any previous
  writer before cutover. The local cutover observation is not a distributed lock.

## G3 — access, security and scope

- [ ] Confirm approved private network and TLS certificate trust on two
  staff devices. Check denied guest/unapproved network, direct application,
  DB and cache ports, authentication, sessions, CSRF, realtime and attachments.
- [ ] Use two synthetic branches and appropriate Company permissions.
  For each applicable role, test own-branch access and known foreign
  identifiers through desks, APIs, native documents, downloads and receipts.
- [ ] Remove/reassign a scoped synthetic staff member's permission. Verify
  fresh reads, writes and idempotent receipt replays are refused outside
  the new scope. Check reception's explicit Branch requirement and
  intentional HQ visibility separately; do not infer scope from a role title.
- [ ] Revoke a synthetic staff login and verify session, websocket and API
  denial without deleting historical records. Record role matrix and
  evidence for both allowed and denied outcomes.

## G4 — owner configuration and staff

- [ ] Owner, General Manager, Finance Manager, Academic Manager,
  Receptionist and Instructor have distinct individual approved logins.
  Verify actual role mappings, separation of duties and no default accounts.
- [ ] Enter synthetic approved fixtures via guarded forms. Verify missing,
  invalid, inactive or unauthorized policies fail closed. Record audit trail.
- [ ] Record which launch policies are approved and which are deferred;
  do not invent tuition, tax, payroll, grading or discount values.
  Real policy entry and invitations require separate Owner authorization.

## G5 — academic workflow

- [ ] Run synthetic intake, placement (delivery, marking and release),
  admission, enrollment, group allocation, scheduling, attendance,
  assessment and progression through authorized actions and policies.
- [ ] Exercise capacity, conflicting schedule, duplicate request,
  unauthorized correction, branch reassignment and missing policy
  rejection. Record native identifiers and expected/actual state.
- [ ] Verify deferred portal and other future functionality stays disabled.

## G6 — native finance and payroll reconciliation

Use synthetic amounts with an expected journal prepared before the test.
Record the native document identifiers and compare both the subsidiary
balances and General Ledger totals; a zero aggregate alone is not sufficient.

- [ ] Tuition invoice/Fees, installment allocation, numbered reception
  receipt and student outstanding balance, counter cash, independent Finance
  handover and main Cash. No second student receipt at handover.
- [ ] Duplicate and concurrent payment attempts, overpayment, scoped
  Company/Branch denial, authorized correction, approved refund scope,
  and refusal where policy is held. Compare pre/post balances.
- [ ] Book sale, inventory/stock ledger, invoice and payment; allowed
  return/restock/credit/refund with correct reversal links.
- [ ] Approved instructor fixed/skill/combined compensation, native
  Salary Slip/Payroll Entry and settlement; verify unpaid balance,
  partial payment, concurrent settlement refusal and receipt reconciliation.
- [ ] Finance reviewer signs comparison of native trial balance,
  receivables, cash/counter balances, stock and payroll liabilities.
  Record and resolve every unexplained variance.

## G7 — continuity and independent recovery

- [ ] Confirm the effective Owner backup policy; the Linux path currently
  supports preserve-all only. Monitor both local and separate backup
  filesystems; no unqualified deletion or rotation.
- [ ] Record a genuinely timer-triggered encrypted four-role backup and
  verified receipt, independent key custody, artifact hashes and free space.
- [ ] Restore on another isolated host with the compatible qualified
  release. Verify DB, public/private files, site configuration, native
  accounting, academic records, credentials/permissions and post-restore health.
- [ ] Test wrong-key/tamper rejection without replacing valid backups.
- [ ] Measure RPO (Owner target 24 hours) and RTO (Owner target 8 hours);
  record observed data-loss window and recovery duration, not just targets.
  Off-site storage remains optional/deferred unless separately authorized.

## G8 — release decision

All G1–G7 evidence must be independently reviewed for this exact release.
Any missing, unresolved or failed check blocks real records. The Owner
must explicitly approve the actual production topology and release, then
use the installed guarded activation path. This worksheet does not grant
activation, migration, existing-site changes, public DNS or paid services.

| Decision | Status |
| --- | --- |
| G1–G7 acceptance | NOT RUN |
| Independent evidence review | NOT RUN |
| Owner production decision | REJECT |
| Installed activation | NOT AUTHORIZED |

See [Production readiness](PRODUCTION-READINESS.md) and [Owner decisions](owner-decisions.json).
