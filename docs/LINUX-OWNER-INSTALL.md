# Owner-controlled local installation

**Scope:** fresh synthetic-only deployment on the same qualified Ubuntu
24.04 LTS/amd64 Docker runtime. This is not an alternative ERP engine,
a production approval, a full disconnected runtime kit, or an existing-site
maintenance path. The Windows wizard remains a separate existing delivery
channel; this launcher is a terminal interface, not a graphical installer.

## Quick start (prepared server)

From the independently verified, root-owned, clean Git checkout:

```sh
sudo ./setup.sh wizard
```

The interactive terminal menu offers prerequisites, verification, new trial,
status and diagnostics. Installation requires a successful verification and the
exact confirmation `INSTALL TRIAL`. No default choice installs anything.
It requires an interactive authorized Linux terminal. For automation use the
individual commands below, which return JSON rather than interactive prompts.

```sh
sudo ./setup.sh doctor
sudo ./setup.sh verify /opt/toefl-house-release
sudo ./setup.sh install-trial /opt/toefl-house-release
sudo ./setup.sh status
sudo ./setup.sh diagnose
```

`verify` checks the release without creating application data.
`install-trial` performs the same checks again inside the engine's host lock.
The revision and manifest hash are derived automatically from the manifest,
which is then independently authenticated. `resources` is read-only.
No retry, deletion, upgrade, restore, or activation is performed.

`diagnose` provides a versioned, point-in-time support report with fixed check
names and PASS/BLOCKED/NOT CHECKED values. It does not verify a particular
release or site mode. It does not export logs, tokens, file paths, key material,
network addresses or raw exception text. It checks trust-file shape, not whether
the files authenticate any given package. Review the report privately before
sharing. Exit 2 means review is needed; exit 0 is only a local observation.
An incomplete installation checkpoint can be read even if Docker is down.
Absence of the marker is not evidence of freshness; the fresh-host preflight
must still check Docker resources.

## Administrator preparation (once per host)

1. Follow [automated installation prerequisites](LINUX-AUTOMATED-INSTALL.md):
   dedicated Ubuntu 24.04, Python 3.11+, Git, supported Docker Engine 28+ and
   Compose v2. Install the distribution's `gpgv` from its signed repository.
   Use a clean exact root-controlled checkout, independently verified before
   running any script as root. A source ZIP is not that checkout.
2. Obtain the exact qualified official Linux release. The release authority
   must check the original GitHub artifact attestation, original independently
   obtained SHA-256, exact revision and CI gates before approving it locally.
   The upstream provider-attestation contract is unchanged. Do not sign
   unqualified builds, arbitrary manifests or a checksum taken from an
   untrusted download. The existing online route remains supported.
3. On a separate trusted signing workstation, use the owner's existing
   controlled OpenPGP signing key, preferably with protected secret-key
   storage and a recovery plan. For example, after verification:

   ```sh
   gpg --list-secret-keys --with-subkey-fingerprint
   gpg --local-user 'ACTUAL_SIGNING_FINGERPRINT!' --digest-algo SHA256 \
       --output release-manifest.json.sig --detach-sign release-manifest.json
   gpg --export ACTUAL_SIGNING_FINGERPRINT > publisher.gpg
   ```

   Replace the placeholders with the actual signing key/subkey fingerprint.
   Pin the **exact signing fingerprint**, not a short key ID or the primary
   fingerprint if a different subkey made the signature. The exported file
   must be an OpenPGP public keyring, not secret key material.
   The operator must independently verify the fingerprint on a separate
   trusted channel. This source package does not generate or distribute any
   official signing key. Do not copy the secret key onto the server.
4. On the target host, provision the independently obtained public keyring
   and fingerprint file under `/etc/toefl-house-erp/trust` as authorized root.
   All ancestors must be root-owned, non-symlink and not group/other
   writable. Use a separate trusted transfer path (not the release directory).
   The fingerprint file is ASCII uppercase hex, one exact 40- or 64-character
   fingerprint. Do not replace an existing key without authorized rotation.
   Example for a NEW trust directory, from separately trusted files:

   ```sh
   sudo install -d -m 0700 /etc/toefl-house-erp/trust
   sudo install -m 0600 publisher.gpg /etc/toefl-house-erp/trust/publisher.gpg
   sudo install -m 0600 publisher.fingerprint /etc/toefl-house-erp/trust/publisher.fingerprint
   ```

   The example `install` commands can overwrite existing files: do not use
   them for an existing trust configuration. Check it first and use an
   approved rotation procedure.
5. Put the release files plus `release-manifest.json.sig` in a separate
   root-owned directory such as `/opt/toefl-house-release`. Never obtain the
   trusted key from that directory. The signature must cover the exact
   original manifest bytes. The manifest already binds the image archive,
   dependency matrix and CI gate evidence by hash.
6. Before disconnecting the host, prepare the **exact digest-pinned**
   MariaDB and Redis images reviewed in the selected source matrix. On a
   connected dedicated host, the existing Compose pull command can obtain
   them, before creating any volumes or containers:

   ```sh
   sudo docker --host unix:///var/run/docker.sock compose \
       --project-name toefl-house-erp \
       --env-file /dev/null -f product/docker-compose.yml \
       pull db redis-cache redis-queue
   ```

   The Docker engine must resolve the original repository digest and
   linux/amd64 image identity. A generic `docker save/load` roundtrip may
   not preserve repository digests; this release does not claim a fully
   offline dependency transfer kit. Do not weaken digest checks to work
   around missing images. No other container, volume or application image
   may be present.

## Trust boundary

The local route invokes `gpgv` with an independently provisioned keyring and
compares its validated exact signing fingerprint and strong hash algorithm;
missing, tampered, expired/revoked-reported or wrong-key signatures fail closed.
The administrator is responsible for key custody, revocation information,
rotation and deciding which previously qualified release to approve.
No network key retrieval or GitHub CLI call is made by the local verification
route. No pull or build is requested during local installation. It does not
prove that the running application or operating system never accesses the
network. Air-gapped OS and Docker provisioning are not included.

The local route still validates clean exact Git checkout, official CI
repository, qualification receipts, image contents, labels and dependency
matrix. It does not bypass site activation. The owner signature authorizes
deployment of an already qualified upstream artifact; it is not proof that
upstream CI really ran if the release authority signs unverified data.
A test key in automated tests is never a production trust key.

## Existing installation and operations

Use `status` if installation fails or is interrupted. Preserve every
checkpoint, credential, volume and file. Existing ERP data must use the
separate protected maintenance or recovery procedure. Staff connect via
browser only after private HTTPS and access have been qualified.
Complete [the acceptance worksheet](LINUX-ACCEPTANCE-WORKSHEET.md) before
any real data. Backups, restores, updates, networking, and owner activation
remain their existing protected workflows; the simple launcher deliberately
does not expose mutating shortcuts around those protections.
