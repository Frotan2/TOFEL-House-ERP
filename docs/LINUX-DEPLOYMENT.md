# Linux deployment qualification

Status: engineering candidate; synthetic trial only. No production authorization.

**Recommended entry point:** [Automated Linux installation](LINUX-AUTOMATED-INSTALL.md).
Use `linux_install.py` for preflight, publisher verification, installation and
local checks. The low-level commands below document the underlying engine
and are retained for engineering diagnostics; they are not a second
recommended installation route.

## Architecture

Use the same qualified Linux/amd64 application image, Compose services, MariaDB
and Redis digests as the Windows product. A dedicated Ubuntu LTS host with
Docker Engine and Compose v2 replaces Docker Desktop, not the application.
Only one authoritative writable production ERP may exist. No public database,
Redis or direct application ports. The existing Compose publishes loopback
8000 and 9000; authorized access must use a separately qualified tunnel.

## Local institute deployment and portable host readiness

The same Linux release and guarded tools apply on a compatible dedicated local
computer or cloud VM. No machine serial number or provider account is an ERP
identity. For a nominal 4 GiB computer, use a minimal Ubuntu LTS server without
a graphical desktop; the `lightweight-trial` profile is an advisory classification,
not a memory cap or assurance of sufficient capacity. Keep the existing business
services and measure real usage before tuning. Do not erase Windows or other
existing data to prepare a host without separate approval and a verified backup.

Run `sudo python3 tools/deployment/linux_host.py preflight` before attempting a
fresh installation. It reports the resource profile, free space and CPU count,
refuses existing/partial data, ERP containers, volumes or the application image,
and prints a safe next step. For an existing installation use
`sudo ./setup.sh status` and `sudo ./setup.sh diagnose` instead. The former
checks trial provenance and readiness; the latter collects fixed-code support
observations. A partial checkpoint is reportable even if Docker is down.
The lower-level `linux_host.py status` is service inventory only, not trial
qualification. These tools do not grant production approval. Unknown ERP-prefixed
containers, missing process evidence and unexpected health states block a
ready observation. A successful status is
not a functional, load, access or restore acceptance result.

Staff use browsers. Offline LAN access must be independently qualified using
an authorized private TLS endpoint and identity controls; do not bind ERP or
database ports to all interfaces. Internet access through Cloudflare is optional
and separately authorized. Preserve a single writable deployment. Recover using
the authenticated backup and compatible verified release on another host, not
by copying live database directories or reusing the machine identity.

## Offline staff HTTPS (Linux)

Keep the existing Compose ports loopback-only. On a dedicated local host, the
administrator can prepare a Caddy configuration without changing the firewall
or starting a service. Example addresses below are illustrative, not defaults:

    python3 tools/deployment/linux_private_https.py --hostname erp.staff.internal --server-ip 192.168.44.10 --staff-subnet 192.168.44.0/24 --output Caddyfile.staff

Use the actual reserved host IPv4, one approved private staff subnet and
institute-managed private DNS. The generated configuration binds only to that
address, rejects other source networks, uses internal TLS and proxies to the
existing same-origin ERP ingress. It never opens a port or changes DNS.
The hostname must not conflict with the existing online tunnel hostname.

The authorized Linux administrator installs a supported, trusted Caddy package,
reviews its version/security status and configures its dedicated unprivileged
service identity. Validate the new file with the installed Caddy binary
before placing it in a root-controlled configuration directory. Ensure only
the service identity can write /var/lib/caddy/toefl-house-erp-private-https
and no unrelated account can read its private keys. Do not replace an existing
proxy configuration; use a dedicated instance on the ERP host. Enable only
TCP 443 to the selected server address from the approved LAN; preserve existing
secure administrative access and deny guest networks, public forwarding and
direct ERP ports 8000/9000. Start only after those checks.

The internal CA public root certificate must be distributed only to approved
staff devices after its fingerprint is independently verified; never export
the CA private key or bypass certificate warnings. Use individual ERP accounts
and existing role permissions. Verify on two staff devices, an excluded network,
and with WAN connectivity disconnected: trusted TLS, correct hostname, allowed
and denied requests, authentication, CSRF, realtime, attachments, reboot and
backup. Confirm the application remains in REFUSED mode until all existing
acceptance requirements are met. Config generation is not network acceptance.
The configuration and private DNS may be recreated on a replacement host;
the encrypted ERP recovery set remains the authoritative data transfer.

## Unified backup and optional off-site custody

The sole scheduled backup runner exports the native three-role encrypted
backup and the public-key-encrypted recovery configuration to a separate
filesystem. The activation receipt references the four-role verified export,
not the three-role native receipt. The exact current plaintext recovery
sidecar is removed only after the encrypted copy is checked in both locations;
older sidecars and partial exports are preserved for review. Cloudflare R2
must eventually receive copies of these same verified exports, not run a
second database backup. No R2 account, bucket, credentials or paid service
is provisioned by this change.

The scheduled and one-shot Linux native backup tools use the same validated
Compose file selection (including a qualified lightweight profile) and
the same local exclusive lock. This does not fence independent native
or external operators. Systemd unit paths must be unambiguous absolute paths
without spaces, shell/systemd expansion or control characters; existing
conflicting or symlinked units are refused instead of overwritten.
Never treat a generated unit or local process observation as host acceptance.

## Optional Cloudflare R2 off-site transport

Use the existing separate-filesystem backup export. Do not run a second
database backup. The optional Linux R2 adapter verifies the native receipt
and all four ciphertext hashes, uploads only the six allowlisted export
files, uses conditional create-only writes, reads back every object to
verify SHA-256, and writes the completion manifest last. It retries partial
uploads without replacing existing objects. A failed transfer preserves all
local exports. No deletion, public access, AWS infrastructure, or R2 bucket
provisioning is performed.

Before enabling it, obtain explicit approval of the account billing setup,
confirm remaining account-wide free allowance and create a dedicated
private Standard bucket with one authorized uploader and no other writers.
Use a bucket-scoped R2 object read/write credential, never an account-wide
API token. Store settings as a root-owned 0600 JSON file in a root-controlled
directory: account_id, bucket, access_key_id, secret_access_key,
recovery_fingerprint. Never paste secrets into chat or put them in Git.
Use an independently managed, supported boto3/botocore installation in a
dedicated Python environment; the SDK must support conditional PutObject.
Qualify the exact SDK version before installing it on the appliance.

Run with that environment's Python and authorized root:

    python3 tools/deployment/linux_r2_backup.py --config /etc/toefl-house/r2.json --backup-directory /mnt/backup/erp

This scans complete local exports, oldest first, and is safe to retry after
network recovery. Schedule the same transport independently of the nightly
database backup using a root-controlled systemd service and timer only after
a synthetic end-to-end R2 trial. The local backup remains the source of truth
and continues regardless of network availability. The optional linux_r2_schedule.py helper renders the resource-prioritized
systemd units or installs them disabled with --install-disabled. Pass
--python with the qualified root-controlled SDK environment executable,
--config and --backup-directory as above, and --schedule with the
Owner-approved Kabul time (e.g. 04:30). Only after a successful synthetic
R2 transfer and independent recovery test, and approval of billing exposure,
may an administrator enable the timer using systemctl. Failed transfers
retry with a two-hour interval, subject to systemd start limits. A missing
separate backup filesystem is refused before any R2 request. For a strict no-cost requirement keep R2 disabled unless
the Owner approves billing exposure: the fixed 8,000,000,000-byte cap is
a dedicated-bucket storage guard, NOT an account-wide billing hard limit.
Other buckets, API operations, provider pricing or external writers can
cause charges. When full, stop cloud uploads and preserve local copies;
never automatically delete a remote backup to make space. The 4 GB single
object limit deliberately avoids multipart staging and large memory use.
No real institutional data until physical host and independent restore
acceptance, including downloading and restoring an R2 set on another host.

## Fresh lightweight Linux trial profile

On a nominal 4 GiB host below 7 GiB, a new synthetic-only trial uses one
Gunicorn worker and conservative MariaDB buffer/connection/table-cache
settings. On larger hosts the existing Compose defaults remain unchanged.
All eight existing services remain present; no hard container memory limit,
Redis eviction, database deletion, public port or change to existing
deployments is introduced. The root-owned exact Compose override in
product/data/.linux-compose-profile.json is validated whenever linux_host.py
runs Compose. Existing site maintenance must preserve this override;
production update support remains gated. Compare real memory, swap,
concurrent request latency and background-job completion under representative
synthetic workloads before any operational acceptance. A lower worker count
can trade concurrency for lower memory; no performance claim is made.

## Trial procedure

Use an isolated, dedicated amd64 host. Start with nominal 4 GiB RAM, two vCPUs,
and at least 30 GiB free on both the checkout and Docker storage filesystems.
These are trial admission limits, not production capacity claims. Use Ubuntu 24.04 LTS, Python
3.11+, a supported Docker Engine 28+ and Compose v2 installed through the
approved Ubuntu/provider procedure. Verify secure administrative access and
the existing zero-public-inbound firewall before considering a tunnel. Do not
change public website DNS or connect a second live tunnel origin.

1. Obtain the exact qualified Git source revision, matching application image
   archive, release manifest, CI evidence and independently trusted manifest
   SHA-256 from the attested `TOEFL-House-ERP-Linux-*` artifact of the matching
   successful Product image run (Linux is the default branch target). Do not
   substitute a Windows package or receipt. Verify provenance independently, including
   the actual artifact attestation where required. The hash checks below do
   not establish publisher identity by themselves.
2. Use a root-owned clean source checkout and a separate root-owned release
   directory, neither writable by untrusted users. Do not use a personal
   machine, existing installation, or shared Docker host.
3. Prefer the automated installer described above. The following are low-level
   diagnostic/engineering steps for an independently verified release.
   Run `sudo python3 tools/deployment/linux_host.py preflight`.
4. Run `python3 tools/deployment/linux_host.py verify --release /path/to/release
   --manifest-sha256 VERIFIED_SHA256 --revision EXACT_COMMIT` as one command.
   Verification also binds the manifest dependency matrix to the selected
   source and refuses non-regular release inputs. Publisher attestation must
   still be verified independently.
5. On the authorized disposable host only, repeat with sudo, command
   `fresh-trial` and `--synthetic-only`. The command inventories existing ERP
   storage, requires GitHub publisher attestation even through this low-level
   route, claims a new data directory, creates credentials without printing
   them, imports the verified image, pulls digest-pinned runtime dependencies,
   and starts the existing Compose stack without building from source.
6. Use secure administrative access to check bootstrap exit, Compose health,
   local HTTP, worker/scheduler, database and realtime. Do not share raw logs,
   credentials, site configuration or tokens. A failed/partial installation
   must be preserved and diagnosed; never rerun fresh setup or delete volumes.
   No production activation, firewall change or Cloudflare access grant is
   performed by this tool.

## Required qualification before release

- Measure baseline and peak RAM, CPU, disk and swap, OOM events, concurrent
  admissions/collections/reporting, job backlog, response time and startup
  during synthetic workload. Record conditions and exact source/image digest.
  Use `sudo python3 tools/deployment/linux_host.py resources` before, during
  and after representative workload. It reports container CPU/memory, OOM
  state, service status, host memory/swap and free storage without logs or
  credentials. Each observation is a snapshot, not a capacity certification.
  A 4 GiB trial is not proof of sufficient capacity; do not add hard caps
  before measuring database/worker behavior.
- Confirm restart after server reboot, intentional stop behavior, loopback
  exposure, encrypted credential storage, authorized and denied access,
  WebSocket, HTTPS/CSRF, upload/download, session expiry and logout.
- Existing production activation historically verified Windows-specific
  backup-drive and scheduled-task evidence. The activation validator now
  accepts a platform-aware Linux receipt (separate filesystems plus an
  attested enabled systemd timer) produced only by the guarded
  `linux_backup_runner.py`; unknown platforms, missing fields and mixed
  profiles still fail closed. Never emulate drive letters, forge receipts,
  patch the site mode or reuse Windows evidence to activate Linux.
- The native Frappe backup adapter produces encrypted database and public/
  private file archives. The Linux scheduled-backup runner
  (`tools/deployment/linux_backup_runner.py`) is the platform-native
  equivalent of the Windows scheduled task: a systemd timer
  (`toefl-house-erp-backup.timer`) fires at the Owner-selected Kabul time, the
  runner performs the guarded native backup inside the existing stack, exports
  the verified set to a separate filesystem, and publishes the authenticated
  platform-aware activation receipt. A native backup alone still does not
  qualify restoration or activation. Do not export plaintext site config.
- Linux scheduled and trial backup currently require the Owner's explicit
  **Preserve all valid backup sets** policy. The native Linux export contract
  preserves all prior receipts; automatic deletion under the alternative
  retention policy is not qualified. Do not change the Owner's policy just
  to pass a gate. Monitor free space on both filesystems and arrange reviewed
  capacity/retention procedures before production. Windows retention remains
  unchanged. The Linux runner revalidates the policy identity and recovery
  key, checks the loaded systemd service and timer against the expected unit
  contents (no drop-ins or pending reload), compares invocation identity/PID
  and matches the triggering unit and monotonic timer event supplied by
  systemd (version 252 or newer) against the manager's current evidence.
  It refuses missing or conflicting evidence before publishing an authenticated
  activation receipt. Older Linux receipts lacking the scheduler evidence
  record are refused by activation and safe-update preflight; regenerate
  through a genuinely unattended timer run on the qualified host. These
  checks are host-local corroboration, not protection against a privileged
  administrator or independent proof of restoration.
  Failed/incomplete operations preserve backup material for secure review.

- Rehearse migration in an isolated destination using the existing guarded
  restore adapter and exact compatible release, compare synthetic financial
  totals, attachments, permissions and academic history; preserve the source.
  Cutover must stop source writes and scheduled work before a final verified
  backup and restoration. Never connect two independent writable origins.
  Obtain separate approval before changing tunnel access or real data.

## Infrastructure budget

No provisioning is performed by the qualification tool. Confirm the actual
Free Plan balance, expiry, eligible plan and projected consumption before
launching any cloud resource. Keep encrypted recovery copies outside the
hosting account and establish a tested exit path before expiry. Pricing and
promotional credits belong in the deployment decision record, not ERP code.

## Remaining gates

The tool's unit tests cover refusal paths, not a booted Linux appliance.
The platform-aware backup policy, authenticated receipt and systemd
scheduling now exist in code (`linux_backup_runner.py` plus the
platform-aware activation receipt), but they have not been exercised on a
booted Linux appliance. A full synthetic Linux host rehearsal, secure cloud
access, an independent off-site restore, a migration rehearsal and Owner
authorization are outstanding. Linux delivery has independent exact-source Owned, Native, Foundation and
Linux contract gates. The shared image runtime rehearsal must succeed before
publishing the Linux artifact; Windows installer and receipt contracts remain
separate and unchanged for explicit Windows delivery. No claim of production readiness is made.

## Portable encrypted backup export (engineering candidate)

The new `tools/deployment/portable_backup.py` consumes an existing native
backup set with its authenticated receipt and exactly one protected recovery
sidecar. It verifies artifact hashes and the receipt using the existing native
HMAC helper, then copies the three already-encrypted artifacts and encrypts
the recovery configuration to an independently confirmed Owner public key.
It requires a private separately mounted destination, refuses existing output,
and writes a separate transport manifest last. No source material is deleted.
The source must remain quiescent and under exclusive authorized control while
exporting. A separately mounted filesystem is not by itself proof of off-site
custody. The public key fingerprint must be verified independently by the Owner.

Example (authorized test set only; supply actual paths and verified fingerprint):

    sudo python3 tools/deployment/portable_backup.py --source /protected/native-backups --backup-set EXACT_SET --destination /mnt/private-export --public-key /protected/recovery-public.asc --fingerprint VERIFIED_FINGERPRINT

Transfer the completed set outside the hosting account using an approved secure
transport; independently verify every digest and decrypt with the Owner's
separately held recovery key on an isolated recovery host. The export manifest
is not a Windows backup receipt, production approval, or proof of recoverability.
The native plaintext recovery sidecar remains protected at the source and must
be handled through an approved cleanup procedure; never upload it. This tool
does not run native backup, configure schedules/retention, activate production,
or automatically restore. Those remain separate acceptance requirements.

The independent receiver can use `verify_portable_backup.py` with a trusted
export-manifest SHA-256 and the Owner-confirmed public fingerprint. On a
private recovery host, decrypt the exported site-config ciphertext directly
into the verifier's standard input (do not redirect to a plaintext file).
Use a shell with pipeline failure propagation:

    set -o pipefail
    gpg --decrypt /private/export/EXACT_SET/EXACT_SET-site-config.gpg | python3 tools/deployment/verify_portable_backup.py --directory /private/export/EXACT_SET --manifest-sha256 TRUSTED_EXPORT_SHA256 --fingerprint VERIFIED_FINGERPRINT

The verifier checks the manifest, authenticated native receipt, artifact
names, hashes, sizes and exact directory inventory. It does not perform
or certify a database restore. Never run it with private recovery key material
on a production host. Independently convey the export digest through an
approved trusted channel. A synthetic GPG round-trip test validates public-key
recovery of a configuration fixture; it is not an actual institutional restore.

The receiver CLI additionally decrypt-probes the database and both native file
archives with the existing bounded, credential-safe Frappe restore helper.
The archive probes require a tar header; plaintext is streamed and discarded.
A real GnuPG test exports a synthetic encrypted three-artifact set to a second
filesystem, recovers the config with a separate test key, checks all ciphertext
and HMAC identities, and refuses a wrong key or duplicate export. This proves
portable cryptographic transport for the fixture, not a Frappe database import,
actual owner key custody, remote durability, or production activation.

## Schedule and single-authority cutover preparation

Run `sudo python3 tools/deployment/linux_backup_plan.py` on a dedicated trial
host to read the current Owner-approved backup policy through the existing
application API. It refuses an off/incomplete policy, checks retention and
key/policy identity, and computes the next Asia/Kabul schedule and a proposed
systemd calendar expression. It does not install or enable a timer, run a
backup, execute retention or alter the policy. The actual Linux backup driver
and schedule attestation must be accepted before this plan can become a job.
Re-read the policy before commissioning and after every change; do not select
an arbitrary default time or delete older sets in the absence of approval.

For the single-authority migration rehearsal, collect local evidence using
`sudo python3 tools/deployment/linux_cutover_evidence.py --role destination-trial --image-id sha256:QUALIFIED_IMAGE_ID`
and, on a retired Linux source only, use `--role source-stopped`. These
commands check local expected service inventory, loopback port bindings,
application image identity, stopped/running state and whether the source
restart policy remains enabled. A destination trial also requires successful
bootstrap exit, no OOM indication, process-result evidence and disabled
bootstrap restart. They do not stop or start containers. A
missing container is not proof a source is fenced. A passing local observation
cannot prove that there is no other writer, that a restored site is refused,
or that Cloudflare is disconnected. No distributed lease is implemented.

The migration controller must obtain independent source write fencing (including
background jobs and restart prevention), a final authenticated encrypted
backup, successful isolated restore and financial/academic reconciliation,
explicit destination mode and tunnel checks, and an approved rollback plan.
Source and destination must not accept writes concurrently. Keep the previous
host isolated and preserved until acceptance. If any evidence is missing,
leave the destination unpublished and do not change production activation.

## One-shot native backup/export rehearsal

A fresh Linux trial now writes a root-owned provenance marker outside the
activation folder after Compose startup returns. This grants no production
rights and is not evidence of readiness. The new `linux_trial_backup.py`
invokes the actual existing native backup adapter, then exports its newly
created authenticated set using the portable export helper. It is limited to
an explicitly authorized, disposable trial with no real data. It requires
an exact clean source checkout, matching image identity, all app containers
stopped and restart-fenced, DB/Redis running, an enabled Owner preserve-all
policy, the matching public key and native encryption already enabled. It
never starts/stops services, enables encryption, changes policy, schedules
backups, deletes older sets or grants activation. Prepare the disposable
fixture via the supported qualification procedure; do not manufacture a
policy or apply this to an existing institutional installation.

With the trial isolated, no other writers/maintenance processes, and a private
separately mounted destination, execute:

    sudo python3 tools/deployment/linux_trial_backup.py --synthetic-only --destination /mnt/private-export --public-key /protected/recovery-public.asc --fingerprint VERIFIED_FINGERPRINT

The operator must retain exclusive administrative control, including stopping
all tunnel connectors, fencing any native/manual writers and preventing
restart, before invoking this tool. The local inventory and lock cannot fence
external operators or distributed writers. A completed export still requires
independent receiver verification and actual isolated Frappe restoration.
The native plaintext sidecar remains protected at source; before another
backup, authorized secure review/cleanup is required. No automatic deletion
or repeat scheduling is enabled. Do not restart writers after an incomplete
backup without review. The guard tests exercise refusal logic and compile the
native invocation; actual host execution remains to be qualified.
