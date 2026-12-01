# TOEFL House ERP

Internal Windows ERP for The TOEFL House language institute, built on Frappe,
ERPNext, Education and HRMS.

**Current delivery:** the single-file Windows Setup EXE and four-step graphical
first-run wizard are implemented. The CI installer is unsigned and marked
TEST PACKAGE — NO REAL DATA until successful, authorized local activation.
An engineering build is not proof that it has passed installation on the
institute's actual computer.

## Install and start

1. Obtain the exact-revision installer from [GitHub Actions](https://github.com/Frotan2/TOFEL-House-ERP/actions/workflows/product-image.yml)
   after the release checks pass, and verify its provenance and SHA-256.
2. Follow the [new institute computer guide](docs/INSTALL-NEW-INSTITUTE-PC.md).
   Setup manages Docker Desktop, WSL and the ERP runtime; internet may be
   required to obtain verified vendor prerequisites automatically.
3. Complete Institute and Owner, Recovery kit, Backup disk and Activate.
   Activation uses the Course Owner's own authenticated account, verified
   installation identity and a recent verified encrypted backup.
4. Start from the desktop shortcut. Configure approved institute policies
   and separate staff accounts before entering real records.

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

## Internal delivery and readiness

One Setup EXE is the normal internal installation route. No separate Docker,
WSL, Python or Git installation, manual commands, or configuration-file editing
is required. Windows consent, Docker licence acceptance and a separate physical
backup disk are still required. The recovery kit is saved separately on USB.

The unsigned internal installer is not a publisher-signed commercial product.
The release workflow records provenance; signed update authorization and
recovery safeguards remain separate. Actual Windows click-through of the
current build is still required; graphical disaster recovery and uninstall
are not certified as completed. See [Customer delivery](docs/CUSTOMER-DELIVERY.md).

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

Designate one compatible Windows computer as the ERP host. A laptop, Mini PC
or desktop meeting the documented requirements may be used. Staff computers
access the central database through an authorized HTTPS address; they do not
need a local ERP installation. The central PC must remain powered, connected,
and signed in to its authorized Windows operator session. Features of a new
candidate, including the compact launcher and managed online connector, may
be used only when included in the verified installed release and qualified on
that host. See the [central deployment contract](docs/engineering/CENTRAL-LAPTOP-DEPLOYMENT.md).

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
  acceptance on a **disposable** machine; read-only guidance for a preserved
  existing installation

Never reset Docker, remove `product/data`, install over an existing site or
restore a backup over live records as a workaround. Use **Check This PC** and
**Copy Safe Support Status** when the launcher is available.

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

The required release checks are **Owned suite**, **Native lifecycle
integration**, **Foundation runtime**, **Product image** and **Windows
customer package smoke**, all for the **exact proposed source commit**.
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
