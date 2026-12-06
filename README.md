# TOEFL House ERP

Browser-based ERP for The TOEFL House language institute, built on Frappe,
ERPNext, Education and HRMS.

**Authoritative architecture:** Linux-native and centrally hosted (local or
cloud) — one Ubuntu LTS server running the qualified Docker stack, reached by
every staff member through a web browser over authorized private access.
No employee installs ERPNext, Docker, WSL or any desktop software.
Optional Windows delivery remains a separate supported internal installation path;
it is not the Linux deployment architecture.

**Current status:** Linux is the primary engineering release path
(synthetic trial only). Qualification must be recomputed for the exact
source and image; production acceptance remains a separate, owner-authorized step.

## Install and start (Linux server)

For an owner-approved, locally verifiable release on a prepared dedicated
host, use the [owner-controlled installation guide](docs/LINUX-OWNER-INSTALL.md).
It provides a simple launcher that does not contact GitHub or pull images
during the local installation. For an interactive terminal menu:

```sh
sudo ./setup.sh wizard
```

For scripts or explicit operation, use:

```sh
sudo ./setup.sh doctor
sudo ./setup.sh verify /opt/toefl-house-release
sudo ./setup.sh install-trial /opt/toefl-house-release
sudo ./setup.sh status
sudo ./setup.sh diagnose
```

`diagnose` collects read-only, fixed-code prerequisite and state checks without
exporting logs or secrets. The menu uses the same guarded engine and requires
explicit confirmation after verification; it is not a graphical installer.

A separately registered owner signing key, original qualified release, clean
matching Git checkout and preloaded digest-pinned images are prerequisites.
The source archive is not a complete executable or disconnected runtime kit.
The following connected installation remains available.


Use the [automated Linux installer](docs/LINUX-AUTOMATED-INSTALL.md) as
the single operator entry point on a prepared dedicated Ubuntu 24.04 LTS
host. Obtain the exact qualified Git revision and attested
`TOEFL-House-ERP-Linux-*` artifact from the official
[Product image run](https://github.com/Frotan2/TOFEL-House-ERP/actions/workflows/product-image.yml),
and independently select the manifest SHA-256. With Docker Engine 28+,
Compose v2 and a current GitHub CLI installed:

```sh
sudo python3 tools/deployment/linux_install.py doctor
sudo python3 tools/deployment/linux_install.py install \
  --release /opt/toefl-house-release \
  --revision EXACT_40_CHARACTER_COMMIT \
  --manifest-sha256 TRUSTED_64_CHARACTER_SHA256 \
  --synthetic-only
sudo python3 tools/deployment/linux_install.py status
```

The installer verifies GitHub publisher provenance, delegates to the guarded
fresh-install engine and checks local service/image/network/HTTP readiness.
It does not install operating-system packages, grant access, or authorize
real data. Complete the [Linux deployment procedure](docs/LINUX-DEPLOYMENT.md)
and independent recovery/acceptance before production.

**Existing installation:** preserve the existing Frappe site, credentials,
Docker volumes, encrypted backups and recovery keys. Do not reinstall or reset
an existing site or its data, and do not use the fresh-install procedure to
change an existing site.
Use the [protected update procedure](docs/CUSTOMER-UPDATES.md) or trusted
support. Fresh-install authorization does not authorize updates or restore.

**Existing-installation preservation/restore hold:** this is a separate preservation/restore hold from the fresh-install activation path; while it is in force, do not activate or change an existing site, and do not run backup, restore or retention cleanup against live institutional data without explicit authorization, a verified encrypted backup that is recent, and completed physical-host acceptance. Fresh-install activation and an existing-installation change are distinct authorizations; one does not grant the other.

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
channel for a compatible dedicated Windows computer. No separate Docker, WSL, Python or Git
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
reach the ERP through an authorized private access path (a separately qualified
private HTTPS path, with optional Cloudflare tunnel); they never connect to a public database,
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

Start with [Documentation and release authority](docs/DOCUMENTATION.md) and the
[production readiness checklist](docs/PRODUCTION-READINESS.md).
It identifies maintained customer instructions, engineering specifications,
the Owner's policy record and retained **dated audit evidence**. Old reports
and synthetic histories are not the institute's operational history, and
their older pass/fail claims must not override the current exact-head result.

License: [MIT](LICENSE). Do not commit credentials, student records,
payment data, payroll data, database dumps, recovery keys or backups.
