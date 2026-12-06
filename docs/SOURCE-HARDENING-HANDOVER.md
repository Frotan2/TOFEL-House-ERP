# Source hardening handover

## Phase 1 (historical source snapshot)

Status: engineering candidate / NO-GO for real institutional records.
This is a source ZIP, not a Git commit, signed installer, built image, deployed
site or production authorization. The original source archive was preserved.

## Changes

- Linux is the primary engineering delivery path across README, product and
  documentation authority. Windows/Tailscale guides are retained and explicitly
  scoped. The Owner decision record is byte-for-byte unchanged.
- Added a maintained, eight-gate production readiness checklist.
- Linux cutover observation now checks bootstrap exit code, OOM status,
  missing process evidence and restart policy before reporting local success.
- Scheduled and disposable-trial native backups share one lock and the
  validated Compose profile selection.
- Systemd unit generation rejects ambiguous paths and expansion characters.
  Installation prechecks both unit conflicts, refuses symlinks, preserves
  identical existing units and uses create-only publication.
- Added regression coverage for these source changes. Existing domain logic,
  accounting authorities, runtime pins, production activation and historical
  evidence were not intentionally changed.

## Verification performed in this review environment

- 691 Python sources parsed successfully; 171 JSON documents decoded successfully.
- Final targeted Python suite: 58 tests, all passed (Linux host, cutover,
  backup runner, trial backup and documentation contracts).
- All seven repository JavaScript test scripts returned exit code zero.
- An exploratory broader Python discovery run was stopped before completion;
  it displayed 1,785 successful test completions without a displayed failure
  or error at the stop point. This run overlapped editing and is NOT
  exact-source full-suite evidence.
- Docker, real Linux host/systemd service, upstream Frappe/ERPNext/Education/
  HRMS runtime and installed-site acceptance were unavailable. Ruff was not
  available. This is not a security certification or live restore proof.

## Remaining blockers

Follow docs/PRODUCTION-READINESS.md. In particular, verify real systemd
invocation and timer configuration/enablement, since environment-only
invocation evidence by itself does not establish that the intended timer
actually triggered a run. Verify policy identity throughout backup,
retention handling, independent restoration and key custody. Confirm
company/branch scope for real staff roles; missing permission records have
existing native semantics and were deliberately not redefined here. Complete
the full exact-head CI suite, image build/attestation, synthetic host
acceptance, financial and academic reconciliation and independent security
review. Obtain explicit Owner authorization before real data.
No activation guard or production rejection was removed.

## Phase 2 — Linux continuity and activation evidence

The Linux timer runner now verifies the current invocation and triggering
timer against the loaded systemd units, the process ID, the monotonic event
and the Owner-approved policy. A second observation before activation-receipt
publication must match the first. Linux receipts now require authenticated
scheduler evidence version 1; old Linux receipts require regeneration.
Windows receipt validation and Windows native retention remain unchanged.

The Linux native backup adapter now accepts an explicit preserve-policy
hash, verifies it before backup and after publication and never invokes
destructive retention in that path. The scheduled runner and trial path
use this contract. The alternative delete-beyond-keep policy is not yet
qualified for Linux. No Owner policy is changed automatically. Keep both
filesystems monitored; do not silently delete previous backups or use a
configuration change to pass the gate.

The systemd trigger contract requires version 252 or newer. The exact
service/timer behavior still needs an unattended run on the intended
Ubuntu host; simulated properties and environment are not host evidence.
See the official systemd 255 reference:
https://www.freedesktop.org/software/systemd/man/255/systemd.exec.html

This stage does not change domain permissions, business decisions,
runtime pins or production authorization. The current source archive is
not an attested deployment package. See PRODUCTION-READINESS.md for the
remaining exact-release, host, security, reconciliation and recovery gates.
