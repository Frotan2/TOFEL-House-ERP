# Customer updates — controlled Windows release process

**Availability:** The update mechanism is implemented but its release channel is
disabled. This is separate from fresh internal installation and authenticated
single-Owner activation. Updating an existing site requires the exact approved
release, verified backup, the applicable recovery authorization and signed
release channel. Do not use fresh Setup as an update.
The explicitly enrolled internal Owner transition described in
[Owner update protocol](OWNER-UPDATE-PROTOCOL.md) is a separate signed route;
its migrating mode requires a new explicit decision, verified key custody,
source-matched restore evidence and a fresh authenticated backup. Ordinary
updates continue to use the existing recovery authorization requirements.

The internal online Setup offers to open the existing managed launcher without downloading a factory package. It does not grant update authority.

When a different internal factory Setup detects an existing installation, it
offers to open the existing launcher without extracting or replacing the
installed payload. The unsigned factory executable cannot perform embedded
servicing; even an explicit servicing command is refused. Repair remains
a support-supervised action in the existing launcher, not a database restore.
The separate signed servicing route retains its existing authorization checks.

This guide describes the **English-language** customer workflow and the
separate provider-only procedure. It is not permission to activate updates.

## Customer workflow

The Windows launcher offers two distinct actions:

| Action | Customer-visible behavior |
| --- | --- |
| **Check for Updates** | Checks signed institute release metadata and current safety prerequisites without downloading the application archive. Does not install or change the site. While disabled, explains that updates are unavailable. |
| **Install Update** | Requires confirmation, repeats every safety check and refuses an unsafe or unapproved update. |

A normal customer must never need Git, Python, PowerShell, Docker commands,
manual JSON editing, or database administration to update the application.
The version number and any safe refusal explanation appear in English.

## Safety checks before changing an installed application

An approved update must independently verify all of these conditions:

1. The provider's cryptographic release signature against a **separately
   installed** trusted key. A checksum alone is not proof of publisher identity.
2. The source revision, release sequence, version, pinned prebuilt image and
   supported upgrade path. The customer machine never builds source code.
3. The existing site configuration, credentials, named database volume and
   sufficient disk space; an incomplete or unexpected installation fails closed.
4. A verified, encrypted backup on the separate approved drive, with matching
   artifacts and backup receipt.
5. A recovery authorization signed by **two distinct authorized people**:
   Course Owner and General Manager (or designated recovery authority), using
   separate approved keys and the same single-use request identifier.
6. No unfinished or unreconciled previous update transaction.
7. The downloaded image's exact size, SHA-256 digest and signed identity,
   checked again immediately before application.
8. Complete, readable baseline record counts and relationships for existing
   students, payments, invoices, books, classes, attendance and payroll.
   Refuse before changing the installation if an expected baseline cannot be
   read; never assume absent verification means zero records.

The image is downloaded only after release metadata passes validation. An
approved installation decision expires after 30 minutes; stale, replayed or
reused permissions are refused. An update manifest cannot waive the backup
or recovery authorization requirements.

## If an update fails

- **Refused before installation:** No installation change was started. Follow
  the explanation shown in the launcher.
- **Import or apply failure:** Do not assume services or storage are healthy.
  The launcher must not silently restart or overwrite anything. Save the
  support status and contact trusted support.
- **Recovery decision required:** Do not reinstall, reset Docker, delete
  application data or restore over the live site. Keep the installation intact.
  The update journal blocks another attempt until an authorized recovery
  decision resolves the previous attempt.

**Never** delete a Docker volume, run `docker system prune`, reset Docker,
rebuild the image on the customer machine or proceed without signed release,
backup and recovery evidence.

## Institute-owned release channel

The institute itself is the release authority; no outside software publisher is
needed. The current internal release is still not authorized for live updates.
For a future approved HTTPS channel, the updater can fetch signed update
assets from the official GitHub repository at a fixed release tag, or from
`https://github.com/Frotan2/TOFEL-House-ERP/releases/latest/download/index.json`
for an explicitly approved stable release. The latest alias must resolve to a
concrete release tag; every asset in that update attempt is then fetched from
the same tag. If the alias does not expose a tag, use an explicit tagged index
URL instead. Use `github.com` in the channel's allowed hosts. Only that repository's release redirect and GitHub's official
asset storage are accepted. Other redirects remain refused. A GitHub tag or
HTTPS connection alone never authorizes an update: the locally enrolled
institute release key, signature, compatible image, backup and recovery gates
remain mandatory. Do not change the factory channel to enabled until those
requirements are verified. Internal prerelease EXEs are not update bundles.

### One-time institute key and channel preparation

On a newly qualified internal Windows installation, the launcher now offers
**Advanced settings → Configure Updates**. Select the independently retained
public `trust-store.json` and enter its recorded SHA-256 fingerprint. The
installed engine verifies the published stable index and signed manifest in
an isolated container before enabling the channel. The private key is never
selected. Existing trusted keys and Owner servicing policies are not replaced.
The dialog does not install a release or authorize a migration. A fully signed,
authorized stable release must actually be published first; if missing, the
channel stays disabled. Existing installations without this launcher require
an independently qualified servicing transition, not reinstallation.

On the institute's trusted release workstation, open **Institute Release Key.pyw**
in `tools/release` using the installed Python GUI runtime and OpenSSL. Select a
new private local folder, enter the passphrase twice and click Create institute
key. Copy the public fingerprint from the window; never copy the private key.
This is a release-workstation tool, not a dependency of the central Windows ERP.
Alternatively, from the source checkout, run `python tools/release/create_update_bundle.py init-institute-key --out <new-private-local-folder>`.
The tool prompts twice for a passphrase, creates an encrypted RSA-3072 private
key and the separate public `trust-store.json`, and refuses to overwrite either.
Keep the encrypted key and its recovery copy under institute control; never
upload it to GitHub, distribute it with Setup, or share its passphrase. Windows
commercial certificate purchase is not required for this release-manifest key.
The key's purpose is only `update-manifest`; existing recovery and activation
keys remain independent. Protect the output directory with the owner's OS
permissions and retain the public trust fingerprint separately.

For signing a bundle with an encrypted key, the existing `bundle` command
now accepts `--passphrase-stdin` via a secure input pipe (not an argument,
environment variable or shell history). After a genuine authorized stable
bundle has been built, run:

```text
python tools/release/create_update_bundle.py prepare-institute-channel --bundle-dir <verified-bundle-folder> --trust-store <independent-public-trust-store> --out <new-staging-folder>
```

This verifies the independent trust anchor, manifest signature, all image layers,
the release authorization and index consistency. It stages an enabled GitHub
channel and the public trust store only; it does not edit the installed ERP or
authorize a migration. Keep existing enrolled recovery keys when preparing the
trust store; do not overwrite an installed trust store without checking its
keys. After the exact stable release assets have been published and independently
qualified, the institute's authorized operator enrolls the verified public trust
at `product/data/updates/trust-store.json` and the channel at
`product/updates/channel.json` on the intended central PC. A clean Windows
upgrade, backup and recovery rehearsal is still required; neither a TEST package
nor a bare EXE is an authorized update bundle.

## Provider-only release channel procedure

These steps belong on the release provider's controlled workstation, **not**
on a customer machine. The channel must remain disabled until all release
gates have been independently accepted.

1. Build and qualify the exact source revision and complete customer package.
   Sign the release using the provider-controlled offline signing key:

   ```bash
   python3 tools/release/create_update_bundle.py bundle \
     --release-dir <package>/product/release \
     --private-key <offline-key>.pem --key-id <key-id> \
     --out <channel>/stable --trust-store-out <secure>/trust-store.json \
     --target-schema-version frappe-v16-<release> --copy-archive
   ```

   The tool copies release state and authorization from the verified
   `release-manifest.json`; it cannot promote a **TEST PACKAGE - NO REAL
   DATA / REJECT** candidate to an approved production release. The shipped
   verifier must reject that candidate.

2. For offline delivery, copy the bundle to authorized removable media. For
   an explicitly authorized HTTPS channel, publish the same bundle on the
   provider's allowlisted metadata host.
3. Provision `product/data/updates/trust-store.json` separately on the
   customer computer. **Never** trust an update-server-supplied trust anchor.
4. Configure `product/updates/channel.json` only after approving the
   transport and release channel; then rebuild and independently
   qualify the distributable.
5. Before a migrating update, create one schema-2 recovery authorization
   naming the Course Owner and General Manager or designated authority with
   a single-use `request_id`. Each signs the identical document using their
   own offline key and produces a distinct signature file:

   ```bash
   python3 tools/release/create_update_bundle.py sign \
     --document recovery-authorization.json --private-key <owner-key>.pem \
   --key-id <owner-key-id> --document-type recovery-authorization \
     --out recovery-authorization.sig
   python3 tools/release/create_update_bundle.py sign \
     --document recovery-authorization.json --private-key <manager-key>.pem \
   --key-id <manager-key-id> --document-type recovery-authorization \
     --out recovery-authorization-2.sig
   ```

   The trust store must bind each signing key to the correct distinct
   identity and role. A missing signature, reused request identifier,
   interrupted update or single-person approval is a hard refusal.

## Offline internal delivery

An approved provider can deliver the same signed four-file bundle on local
media. Hosting is unnecessary. The installed channel still ships disabled.
Provision an offline channel only after written Owner release authorization
and independent acceptance. In the approved installed channel entry, use
`"transport": "offline"`, an empty `metadata_url`, and an empty
`allowed_hosts` array. Keep the existing channel identity and fixed
`required_assets` of `update.json`, `update.json.sig` and
`toefl-house-erp-app.tar`. The provider issues the bundle for that channel
using the existing signing tool and `--copy-archive`.

Provision the approved public trust store separately from the update media.
The provider and the two recovery approvers keep their private keys in their
own custody. An authorized operator copies `index.json` and the three assets
into `product/data/updates/offline-inbox`, then uses **Check for Updates** and
**Install Update** in the existing launcher. Local files undergo the same
signature, release-authorization, version, archive, host, encrypted backup
and two-person recovery checks. Installation requires a signed manifest that
specifies verified backup and recovery evidence.

Before importing an approved offline image, the updater retains the
previous verified image by ID and writes `recovery-checkpoint.json` and a
copy of the authorized backup receipt in the protected update run folder.
The checkpoint identifies the prior image, verified backup set and receipt
hash. Keep the referenced encrypted backup available under the approved
retention policy. After a failed or interrupted update, leave the original
site and volumes intact. Trusted support must verify the checkpoint,
separate-drive backup and the prior image, then use the native restore
procedure on an isolated target. The Course Owner and the independent
recovery authority must approve recovery and verify the restored records
before any cutover. The updater never downgrades a live database.

**Release boundary:** This document is a specification for secure updates.
It does not prove that the current Windows installer, updater, recovery
ceremony or any release is production-qualified. Refer to
[Release and documentation authority](DOCUMENTATION.md) for the current
acceptance requirements.
