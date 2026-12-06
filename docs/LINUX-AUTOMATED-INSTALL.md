# Automated Linux installation — TOEFL House ERP

This is the single recommended operator entry point for a fresh **synthetic-only**
Linux trial. It delegates to the existing guarded `linux_host.py` engine. It is
not an upgrade, restore, OS installer, or production activation mechanism.

For the alternative owner-signed local route and simple `setup.sh` launcher, see
[owner-controlled installation](LINUX-OWNER-INSTALL.md). The online route below
retains its original GitHub attestation requirement.

## 1. Prepare once (administrator)

- Dedicated Ubuntu **24.04 LTS**, amd64, nominal 4 GiB RAM (8–16 GiB recommended
  for initial sizing), 2 vCPU minimum and 30 GiB free on both checkout and
  Docker filesystems. Capacity requires separate workload qualification.
- Supported and security-patched Docker Engine **28+**, Compose v2, Python
  3.11+, Git and a current GitHub CLI (`gh`) with attestation verification.
  Use the vendor's signed repositories and authorized installation procedure:
  [Docker on Ubuntu](https://docs.docker.com/engine/install/ubuntu/) and
  [GitHub CLI](https://github.com/cli/cli/blob/trunk/docs/install_linux.md).
  Engine 28+ is a conservative floor because earlier engines can expose
  localhost-published ports to other machines on the same L2 segment
  ([Docker networking](https://docs.docker.com/engine/network/port-publishing/)).
  Do not use unsigned scripts or automatically modify package repositories.
- No existing containers, volumes or ERP image/data. Never use the fresh path
  on a shared host or an existing installation.
- Independently verify the official source and exact Git revision before
  running any code as root. Use a root-owned, clean Git checkout under
  `/opt/toefl-house-erp` (not a source ZIP without Git metadata).
- Obtain the matching successful `TOEFL-House-ERP-Linux-*` artifact from the
  official Product image workflow. Download it with an authorized account
  and place its `product/release` contents in a separate root-controlled
  directory, e.g. `/opt/toefl-house-release`. Do not extract into the checkout.
  The directory must contain `release-manifest.json`, `ci-gates.json` and
  `toefl-house-erp-app.tar`. Obtain the manifest SHA-256 and 40-character
  source commit independently from trusted release records, not merely
  from a checksum shipped beside an untrusted artifact.
- Arrange authorized GitHub CLI authentication if required. The installer
  uses the root account's existing trusted CLI configuration, suppresses
  prompts and does not accept tokens as arguments or read them from the
  invoking user's environment. Never paste tokens into chat or logs.
- Confirm firewall, administrative access and isolation separately; do
  not expose ERP ports or connect Cloudflare during this trial.

## 2. Run the installer

From the verified checkout:

```sh
cd /opt/toefl-house-erp
sudo python3 tools/deployment/linux_install.py doctor
```

`doctor` is read-only and refuses missing tools, unsupported Ubuntu,
insufficient capacity, existing Docker storage and incompatible CLI options.
It does not prove isolation or production capacity.

Replace the two placeholders below with the independently verified values:

```sh
sudo python3 tools/deployment/linux_install.py install \
  --release /opt/toefl-house-release \
  --revision EXACT_40_CHARACTER_COMMIT \
  --manifest-sha256 TRUSTED_64_CHARACTER_SHA256 \
  --synthetic-only
```

This performs preflight, exact source and manifest/gate/image validation,
cryptographic GitHub attestation verification bound to
`Frotan2/TOFEL-House-ERP`, its `product-image.yml` workflow and source digest,
then the existing guarded fresh installation. The write-capable engine itself
requires publisher verification while holding a host-local exclusive lock,
including when invoked through its legacy CLI. It creates
private credentials, applies the memory profile only on a fresh lightweight
trial, imports the verified image, pulls digest-pinned database/Redis images
and starts Compose without building the app.

After Compose returns, it waits up to 600 seconds by default for local
observations. Use `--wait-seconds 0` for one observation or up to 1800 for a
longer polling budget. Individual Docker/HTTP calls have their own timeouts;
the budget is not an exact wall-clock limit. Image import, pull and bootstrap
have separate limits in `linux_host.py`.

The result includes the local service readiness classification, application
image identity, topology check result and HTTP/realtime polling through the
loopback ingress. Before HTTP probes it compares each running MariaDB and
Redis image ID with the locally resolved reviewed repository digest and
Linux/amd64 platform. Destination observations require the expected Compose
network, no extra network memberships for running services, and the intended
restart policy for all services. This is a local observation, not remote attestation
of the running host. Status refuses a changed checkout. The realtime probe requires a bounded, structurally valid
Engine.IO v4 open packet, not just HTTP 200. Progress messages go to stderr;
successful installation/status reports are a single JSON object on stdout.
`LOCAL TRIAL CHECKS PASS` is **not** proof of site mode, external isolation,
WebSocket upgrade, worker job completion, restart behavior or operational
acceptance. The JSON explicitly reports `production_authorization: REJECT`
and `site_mode: NOT VERIFIED`.

## 3. Check again without reinstalling

```sh
sudo python3 tools/deployment/linux_install.py status --wait-seconds 300
```

Exit codes: `0` local checks pass (or doctor passes); `1` refused/interrupted;
`2` installation observation not ready/blocked. No command automatically
cleans up, rotates credentials, restarts failed containers, enables backup,
changes access or activates production. The installer durably records the current stage in a root-controlled 0600
`.linux-install-progress.json` under `product/data`. Stages are `claimed`,
`configuration`, `image-import`, `dependency-pull`, `compose-start`,
`marker-write`, and `complete`. Each stage indicates the operation being
attempted, not proof of success. `complete` means the initial Compose invocation
and trial-marker write returned successfully, not operational acceptance.

After interruption, run `status` first. It reports
`partial-installation-preserved` for an incomplete checkpoint (exit 2), even
if Docker is unavailable. A missing marker with no local data is not a fresh-host
approval; orphaned Docker resources may still exist.
An existing data directory without a trial marker or checkpoint is also
reported as unclassified storage, not fresh. Older completed trials without
checkpoints retain the existing marker-based observation route. A complete
checkpoint must match the trial marker. No automatic resume, rollback or
credential rotation occurs. For more detail use the existing read-only
diagnostics:

```sh
sudo ./setup.sh diagnose
sudo ./setup.sh resources
# Low-level service inventory only (not trial readiness):
sudo python3 tools/deployment/linux_host.py status
```

Keep all partial state. Do not run install again, delete volumes, or try to
force a pass. Inspect diagnostic output privately and follow the approved
maintenance/recovery process. The installer does not log raw container
output, passwords or tokens; administrative diagnostics can still contain
sensitive material and must not be shared unredacted.

## 4. Acceptance remains mandatory

Follow [Linux deployment](LINUX-DEPLOYMENT.md) and the
[acceptance worksheet](LINUX-ACCEPTANCE-WORKSHEET.md). Independently verify
private TLS, real site mode, staff roles, branch isolation, financial
reconciliation, backup timer and recovery, workload and reboot before
owner-authorized activation. No public DNS, tunnel, billing, backups,
retention or real data authorization is changed by this installer.

The CI contract exercises simulated command order, negative paths and the
actual local flock primitive, atomic checkpoint writes and injected failures; real Docker, GitHub attestation and server
qualification require the exact published release on an isolated Ubuntu
host. Do not claim this source archive is an installable runtime artifact.
