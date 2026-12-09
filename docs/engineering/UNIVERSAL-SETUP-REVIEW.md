# Independent review: universal Windows Setup candidate

Scope: branch arena/1165582c-tofel-house-erp; base 1c2e386e0a0dd132678674d5c7d1f549342cc0b6.
Status: EXPERIMENTAL / DO NOT MERGE OR PUBLISH AS AN ERP UPGRADE.

## Verified changes and problems

- Agent introduced a separate host and in-container lifecycle, universal builder,
  launcher and WSL2 acceptance workflow. The goal is correct, but it does not
  yet replace the official main release pipeline.
- The previous Windows provider build failed resolving the Linux base manifest.
  Move it to native Linux, keep the exact image labels and pinned Node checksum.
- The Owned suite failed on a new Dockerfile COPY source and unpinned checkout.
  The explicit COPY audit and approved checkout pin are restored.
- Existing-install detection incorrectly read Customer/data instead of
  Customer/product/data. Daily Open extracted the whole downloaded Setup and
  could refresh code. Use the existing installed launcher; preserve the
  previous daily/management shortcut and power policy.
- **Critical**: the prior fixture uses the candidate image and writes a fake
  old revision (40 zeros). A metadata change is not an upgrade. Require a
  real previously published EXE, verified independently, and an actual
  different installed image before mutating. The current gate intentionally
  fails without that evidence.
- **Critical**: host upgrade loads/changes code and starts services before
  backup. Its rollback snapshot points at product/data/runtime even though
  live files are in product. It never restores the old image tag or proves
  the original code identity. A failed upgrade can leave new code on an old DB.
- **Critical**: prototype SQL dump uses the wrong CLI composition and gzip
  streams with subprocess file descriptors; the scratch restore uses a dump
  that contains USE/CREATE DATABASE statements for the original schema.
  Restore drops the actual database, uses the wrong manifest object, and
  does not fence live services. Backups are not encrypted; the site account
  is not authorized to create scratch databases. Do not repair by granting
  normal site accounts root access. Reuse product/backup.py, product/restore.py,
  product/native_gpg.py, and existing independent restore qualification.
- **Critical**: exact official Setup provenance check is not wired to
  mutation; embedded hashes alone cannot establish publisher identity.
  Keep real-data authorization separate from owner-initiated package approval.
- The lifecycle tests do not yet exercise the actual old EXE, real interrupted
  upgrade, downgrade with a different actual EXE, or actual rollback after
  injected migration failure. Ping is not authenticated login. An applying
  journal is not a settled transaction. Do not weaken existing tests to pass.

## Required completion

A single official Setup must authenticate its own release against independently
retrieved exact release identity before mutation, select a strictly monotonic
version/source revision, discover and lock the canonical installed site and
local engine, quiesce all writes, take encrypted backup and prove isolated
restore, snapshot exact prior code/identity/image/config, stage candidate,
migrate through the existing guarded engine with census and actual login,
commit or retain a verified recovery checkpoint, and restore the old state on
failure without recreating the database. Daily open cannot perform servicing.
Use the exact published old and new binaries and a disposable synthetic site
for acceptance, including failure and interruption injection. Real owner
Windows/Docker Desktop acceptance remains separate.

This branch keeps the experimental builder and mutating commands restricted to
hosted synthetic rehearsal; they are not authorized for customer use. The
existing production release workflow stays authoritative until a reviewed
replacement meets all gates. No production grant or new signing identity is
asserted. Do not upload backup/site secrets in CI evidence.

## Follow-up hardening

The host now refuses unknown/placeholder revision identities, equal-order version
collisions, relabeled revisions, downgrade and cross-version repair before
servicing. Fresh install fails closed when database enumeration fails; an
invalid recovery journal is preserved instead of erased and retried. The Windows
workflow verifies the independently pinned previous published EXE (revision
1c2e386e0a0dd132678674d5c7d1f549342cc0b6) and its payload; the fake legacy fixture
is no longer invoked. This is **package verification only**, not a prior install
or an upgrade. Actual prior Setup execution and the guarded encrypted backup,
restore and update transaction remain mandatory. No production authorization.

## Safe integration boundary

The official image Dockerfile, build-context allowlist, customer package builder
and signed Owner servicing route remain the existing production baseline.
The experimental lifecycle is retained as research in source control but is
excluded from the official image and installer. Only the disposable hosted
provider builds an explicit labeled synthetic-only image overlay. Integration
of research into main does not authorize publishing the experimental EXE,
real-data access, or an existing-site upgrade. The official release pipeline
continues to qualify exact main and can publish only its normal internal
fresh-install package. A signed unified customer Setup must use the existing
Build Institute Upgrade.ps1 path with the actual enrolled Owner signing
certificate and verified authorization; the synthetic prototype is not it.
