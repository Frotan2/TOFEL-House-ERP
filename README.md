# TOEFL House ERP

Browser-based ERP for The TOEFL House language institute, built on Frappe,
ERPNext, Education and HRMS.

**Authoritative architecture:** cloud-first, Linux-native and centrally
hosted — one Ubuntu LTS server running the qualified Docker stack, reached by
every staff member through a web browser over authorized private access.
No employee installs ERPNext, Docker, WSL or any desktop software.
Optional Windows delivery is kept separate and will be retired; it is not the
delivery architecture.

**Current status:** the Linux release path is engineering-qualified
(synthetic trial only); production acceptance on real hosting remains a
separate, owner-authorized step.

## Install and start (Linux server)

1. Obtain the exact qualified Git revision and the attested
   `TOEFL-House-ERP-Linux-*` artifact of the matching successful
   [Product image run](https://github.com/Frotan2/TOFEL-House-ERP/actions/workflows/product-image.yml).
   Verify provenance, attestation and SHA-256 independently.
2. On a dedicated Ubuntu LTS host with Docker Engine and Compose v2, follow
   the guarded [Linux deployment procedure](docs/LINUX-DEPLOYMENT.md):
   host preflight, release verification, then the synthetic-only fresh-trial
   setup before any production authorization.
3. Check bootstrap completion, Compose health, local HTTP, worker/scheduler,
   database and realtime through secure administrative access only. The
   Compose stack publishes loopback ports only; no database, Redis or
   application port is public.
4. Encrypted backups with a verified encrypted backup, independently held
   recovery keys and a successful restoration rehearsal are mandatory before
   real institutional records are permitted.

**Existing installation:** preserve the existing Frappe site, credentials,
Docker volumes, encrypted backups and recovery keys. Do not reinstall or reset
an existing site or its data, and do not use the fresh-install procedure to
change an existing site.
Use the [protected update procedure](docs/CUSTOMER-UPDATES.md) or trusted
support. Fresh-install authorization does not authorize updates or restore.

**Existing-installation preservation/restore hold:** this is a separate preservation/restore hold from the fresh-install activation path; while it is in force, do not activate or change an existing site, and do not run backup, restore or retention cleanup against live institutional data without explicit authorization, a verified recent encrypted backup, and completed physical-host acceptance. Fresh-install activation and an existing-installation change are distinct authorizations; one does not grant the other.

## Product scope

The product coordinates applicant intake, placement, admission, enrollment,
programs and levels, scheduling, attendance, assessment, progression, tuition,
collections, books, instructor compensation and management reporting.

**Native system of record:** Frappe users/permissions; Education students,
programs, courses, groups, attendance and assessment; ERPNext invoice, stock,
cash, general-ledger and payment records; HRMS employees and payroll. The
`toefl_house` extension implements controlled processes and configurable
business policies around these native records. It must not keep a second
financial ledger, a duplicate student identity or an independent payroll.

The existence of an API or desk does **not** prove it is active, accepted,
licensed, correctly permissioned or authorized for real operation. Certain
advanced processes and integrations deliberately fail closed pending explicit
Owner policy and independent site acceptance.

## Optional Windows delivery (separate from the cloud architecture)

The optional, single-file Windows Setup EXE remains a separate delivery
channel pending safe retirement. No separate Docker, WSL, Python or Git
installation, manual commands, or configuration-file editing is required on
that route. Windows consent, Docker licence acceptance and a separate
physical backup disk are still required. The recovery kit is saved separately
on USB.

The unsigned internal installer is not a publisher-signed commercial product.
It stays marked TEST PACKAGE — NO REAL DATA until authorized local activation
succeeds on the institute's computer; the release workflow records
provenance and signed update authorization, and recovery safeguards remain
separate. Actual Windows click-through of the current build is still required;
graphical disaster recovery and uninstall are not certified as completed.
See [Customer delivery](docs/CUSTOMER-DELIVERY.md).

### Fresh institute setup

This is a **new ERP deployment with no historical institute transactions**.
The customer package must contain no real or demonstration students,
enrollments, attendance, tuition invoices, payment entries, salary slips,
assessment results or practice databases. Synthetic acceptance fixtures
are isolated and are never transferred into the live site.

The Owner configures programs and levels, semester fees and allowed payment
schedules, assessment/passing rules, timetable, capacities, rooms, instructors,
staff roles and financial controls from guarded pages. Approved business
values are sourced from [Owner decisions](docs/owner-decisions.json), not
hard-coded guesses or obsolete dated reports. Operational policies must be
editable through controlled **no-code forms**, with review, effective dates,
permissions and an audit trail.

The approved initial account plan comprises **six operational logins
including the existing Owner**. The remaining users are the General Manager,
Finance Manager, Academic Manager, Receptionist and one Instructor. Business
ownership is distinct from unrestricted application access. Official email
addresses must not be invented; no invitations are sent to unknown addresses.

## Central deployment

Run the ERP on one dedicated Ubuntu LTS server (cloud or on-premise) with
Docker Engine and Compose v2, following the qualified Linux release artifact
and [Linux deployment contract](docs/LINUX-DEPLOYMENT.md). Staff computers
reach the ERP through an authorized private access path (the existing
Cloudflare-based architecture); they never connect to a public database,
Redis or administrative port, and they do not need a local ERP installation.
The authorized access path must be qualified before firewall enforcement;
secure administrative access (for example AWS Systems Manager Session Manager
where supported) precedes any restriction. See the
[central deployment contract](docs/engineering/CENTRAL-LAPTOP-DEPLOYMENT.md)
for the legacy central-PC arrangement.

## Daily operation and support

Each staff member uses an authorized role desk, with server-side permission
checks and an auditable action. The institute uses English, left-to-right
customer interfaces. Staff must not see developer codes, raw policy JSON,
secret material or unrelated private employee and student information as
ordinary tasks.

- [Owner Handbook](product/windows/OWNER%20HANDBOOK.txt) — graphical
  operation, safety boundaries and staff responsibilities
- [Daily Use Guide](product/windows/DAILY%20USE%20GUIDE.txt) — concise staff
  workflow
- [Customer updates](docs/CUSTOMER-UPDATES.md) — signed channel requirements;
  update operations remain held
- [Windows validation](product/windows/VALIDATION.md) — recorded test
  acceptance for the optional Windows delivery on a **disposable** machine;
  read-only guidance for a preserved existing installation

Never reset Docker, remove `product/data`, install over an existing site or
restore a backup over live records as a workaround. On the optional Windows
delivery use **Check This PC** and **Copy Safe Support Status** when the
launcher is available.

## Source layout

| Directory | Responsibility |
| --- | --- |
| `apps/toefl_house/` | TOEFL House business commands, policy control, role desks, validation |
| `apps/foundation_security/` | Native-stack security hardening |
| `product/` | Container runtime, Windows launcher, offline installer inputs, encrypted recovery tools |
| `tools/native/` | Real Frappe/Education/ERPNext/HRMS integration acceptance |
| `tools/foundation/` | Pinned dependencies, security and runtime checks |
| `tools/release/` | Provider-side packaging, integrity and signed-release mechanisms |
| `tests/` | Synthetic offline, contract and regression tests |
| `docs/` | Current specifications, owner decisions and separated engineering evidence |

Exact upstream versions are specified in
[foundation-version-matrix.json](docs/engineering/foundation-version-matrix.json).

## Developer verification

Use an isolated checkout and disposable test environment. Local static
verification does not substitute for native integration, installed Windows
or release acceptance.

```bash
# The same hash-pinned test dependencies as the Owned suite (the HTML
# sanitizer and signature tests need them; they never skip silently).
python3 -m venv .foundation/security-test-venv
.foundation/security-test-venv/bin/python -m pip install \
  --only-binary=:all: --require-hashes -r tests/security/requirements-ci.txt
.foundation/security-test-venv/bin/python -m unittest discover -s tests -t .
ruff check .
for f in tests/foundation/*.cjs; do node "$f"; done
```

The required checks for a Linux release candidate are **Owned suite**,
**Native lifecycle integration**, **Foundation runtime**,
**Linux deployment contract** and **Product image** (Linux target), all for
the **exact proposed source commit**; the optional Windows delivery keeps its
own separate smoke.
Use historical evidence where still applicable; check changes in affected
components. Do not report queued, failed, skipped or stale checks as success.
The installed ERP's authenticated activation gate determines local operational
authorization. Signed updates and emergency restoration keep their separate
authorization requirements. Never clear a failed safety gate merely to make
a release look complete.

## Documentation authority

Start with [Documentation and release authority](docs/DOCUMENTATION.md).
It identifies maintained customer instructions, engineering specifications,
the Owner's policy record and retained **dated audit evidence**. Old reports
and synthetic histories are not the institute's operational history, and
their older pass/fail claims must not override the current exact-head result.

License: [MIT](LICENSE). Do not commit credentials, student records,
payment data, payroll data, database dumps, recovery keys or backups.
