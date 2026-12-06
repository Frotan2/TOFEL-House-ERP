# Internal Windows delivery

This optional internal Windows delivery uses one Windows Setup EXE for a designated central computer
without existing ERP data, including a compatible laptop, Mini PC or desktop.
This is an internal deployment, not a commercial distribution or licensing
product. Use [the installation guide](INSTALL-NEW-INSTITUTE-PC.md) for the
four graphical steps and supported Windows requirements. For the primary Linux
engineering delivery path, see [Linux deployment](LINUX-DEPLOYMENT.md).

## What the installer does

- Verifies its embedded payload and publishes it atomically.
- Manages WSL and Docker Desktop, including automatic downloads of pinned,
  publisher-verified vendor installers if required. Internet may be needed.
- Imports verified Linux application, MariaDB and Redis images.
- Initializes the native ERP stack and creates the desktop shortcut.
- Continues after a prerequisite restart; an identical interrupted installer
  may resume before any local ERP data exists. Existing or partial site
  state is protected by the launcher and worker checks.
- Opens the graphical institute/Owner, recovery kit, backup disk and
  authenticated single-Owner activation flow.

The Owner does not need PowerShell, CMD, Git, Python, manual Docker commands
or JSON editing. Windows consent, virtualization where disabled, Docker
licence acceptance, recovery-key custody and a separate physical backup
disk remain real prerequisites. Staff need only an authorized browser session
on the central ERP; no separate database or application installation is required.
Candidate features such as the small online installer, early disk checking, compact controls,
local health, AC-only power configuration and managed online access require
exact-release and physical-host acceptance before operational use.

## Package identity and release evidence

Use the exact-source artifact from the
[Product image workflow](https://github.com/Frotan2/TOFEL-House-ERP/actions/workflows/product-image.yml).
The CI artifact ZIP contains the offline and small online Setup EXEs and their checksums. Published
internal EXEs and their matching checksums are listed in the
[release index](https://github.com/Frotan2/TOFEL-House-ERP/releases). Verify the
EXE's SHA-256 against the trusted build record, and review the attestation.
The internal build is unsigned and named TEST; embedded checksums alone
are not proof of publisher authenticity. Do not disable Windows security
or accept a file of unknown origin.

The five release workflows must succeed on the exact source revision.
Keep historical evidence where applicable; repeat only checks affected by
changes or actual failures. The new graphical flow still needs a real
Windows installation. No real business data is permitted before successful
local Owner activation. An artifact or green CI alone is not authorization.

## Provider engineering

The existing builder is `tools/release/Build Customer Installer.ps1`.
Internal delivery uses its InternalDelivery mode, qualified exact-source
image kit and pinned runtime bundle. The provider-side builder also
supports a separately controlled signed delivery path; this is not a
mandatory paid certificate for internal fresh installation.
See [single-file delivery engineering contract](engineering/SINGLE-FILE-CUSTOMER-DELIVERY.md)
for the historical external-distribution design and technical boundaries.

The installer ships no students, enrollment, attendance, invoices,
payments, salaries, results or demonstration records. Synthetic fixtures
are isolated. Native Frappe/ERPNext/Education/HRMS remain authoritative.

## Existing installations and recovery

Never install over existing ERP data, delete Docker volumes, reset database
credentials or restore over a live database as a test. Use the protected
[update workflow](CUSTOMER-UPDATES.md) and trusted support instead. Signed
updates and emergency recovery retain their own authentication, approval,
backup and rollback checks; initial single-Owner activation does not waive
them. The update channel is disabled until an authorized release is provided.

Use **Check This PC** and **Copy Safe Support Status** for safe diagnosis.
Never share private keys, raw logs, database dumps or actual student or
financial records. Full graphical disaster recovery and uninstall have
not been independently qualified.
