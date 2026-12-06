# Linux production readiness — engineering handover

**Status: NO-GO for real institutional records.** This source checkout is an
engineering candidate; it is not an attested release image or an activated
installation. This checklist is the maintained handover for the Linux path.
It does not supersede the Course Owner's business decisions, activation
guards, update authorization or preservation hold.

## Authority and scope

- [Product](PRODUCT.md) defines native authorities and domain scope.
- [Automated Linux installation](LINUX-AUTOMATED-INSTALL.md) is the recommended
  operator entry point; [Linux deployment](LINUX-DEPLOYMENT.md) defines the
  underlying trial and qualification procedure. Windows Setup and Tailscale instructions are legacy/platform
  specific, not prerequisites for Linux. Keep existing installations intact.
- [Owner decisions](owner-decisions.json) preserves approved business inputs
  and earlier topology decisions; the proposed Linux target does not itself
  grant permission to move data, provision paid services or activate.
- [Operational evidence worksheet](LINUX-ACCEPTANCE-WORKSHEET.md) translates
  these gates into host and domain checks; it is not an activation receipt.
- [Acceptance matrix](engineering/ACCEPTANCE-MATRIX.md) and
  [integration contracts](engineering/INTEGRATION-CONTRACTS.md) govern domain
  acceptance. Historical CI evidence must not certify a changed source tree.

## Blocking gates (record independently for the exact release)

| Gate | Accountable role | Required evidence |
| --- | --- | --- |
| G1 Exact source and release | Engineering | Clean Git revision; Owned suite, Native lifecycle integration, Foundation runtime, Linux deployment contract, Product image (Linux); verified image digest, manifest and attestation |
| G2 Host and topology | Engineering / General Manager | Dedicated Ubuntu host, resource and concurrent-workload measurements, service restart and scheduler tests, one writer, no public direct ports |
| G3 Access and security | Engineering / Owner | Private HTTPS, authorized and denied users/networks, realtime, file access, session/CSRF, branch isolation, current advisory dispositions |
| G4 Policy and staff setup | Owner / domain managers | Approved effective-dated business configuration; individual staff accounts, company/branch and duty separation, no invented credentials or defaults |
| G5 Academic workflow | Academic Manager | Synthetic intake through assessment and progression, attendance, class capacity and policy-controlled exceptions; no unsupported workflows enabled |
| G6 Finance reconciliation | Finance Manager | Native invoices, fees, payments, counter handover, stock, refund and payroll reconciliation; rejection of unauthorized and duplicate operations |
| G7 Continuity | Engineering / Owner | Authenticated four-artifact encrypted backup on separate storage, actual scheduled run, independent key custody and restoration on isolated host, measured RPO/RTO |
| G8 Acceptance and release | Course Owner | Independent review of G1–G7, explicit approved production release and authorized installed-site activation; separate authorization for updates or existing-site recovery |

For each gate record exact commit, image digest, host/fixture identifier,
observation date, reviewer, evidence location, pass/fail and unresolved
findings. Store no passwords, recovery secrets or real student information
in the repository. An absent, partial, stale or failed gate is blocking;
do not infer a pass from code existence or a green unrelated test.

## Safe sequence

1. Commit and review source changes in a separate branch; run the exact-head
   release workflows. Obtain a matching attested Linux artifact.
2. On a disposable dedicated Linux host, follow the guarded fresh-trial
   procedure using only synthetic records. Do not run it over existing data.
3. Linux continuity currently requires the explicit preserve-all Owner policy;
   deletion/rotation on Linux is not qualified. Monitor free space, and verify
   an unattended timer run (not a manual service start), matching unit and
   policy identity, and independent restoration. Do not change Owner policy
   without approval.
4. Exercise the six approved staff login types (including the existing
   Owner role); verify both allowed and denied behavior. Configure real
   business inputs only with the Owner through supported forms.
5. Test authenticated encrypted backup and independent restoration before
   any live records. Verify accounting and academic totals and permissions.
   Never substitute archive integrity for actual restore evidence.
6. Obtain explicit platform and production acceptance. The installed
   activation guard remains mandatory. Do not patch site mode, forge
   receipts, reuse Windows evidence or bypass failed tests.
7. If a gate fails, remain refused; preserve source and backup material.
   Existing-installation changes require the separate protected procedure in
   [Customer updates](CUSTOMER-UPDATES.md), even after fresh-trial acceptance.

No public DNS, hosting purchase, cloud storage, key custody, firewall
change, live migration or production activation is authorized by this file.
