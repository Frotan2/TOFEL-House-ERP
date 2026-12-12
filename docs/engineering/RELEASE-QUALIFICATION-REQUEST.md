# Exact-source release qualification

This maintained file is a watched input for the Native lifecycle, Foundation
runtime and Product image workflows. A reviewed change triggers their
qualification of the resulting main revision. Older dated requests and
their results remain in Git history.

## Internal Windows delivery

Qualify the exact main SHA containing the graphical first-run wizard,
single-Owner activation, backup verification, installer resume and current
operator guides. Require all five same-source release workflows to pass.
Use the resulting Setup EXE and its provenance only for that revision.

Do not reuse stale CI receipts, publish a failed build or infer real Windows
acceptance from CI. The institute's actual installation and authenticated
activation must succeed before live records are entered. Existing Owner
test-site preservation, signed updates and emergency recovery remain
separately controlled. No changes to a real Windows host are authorized
by this engineering request.

See [current installation](../INSTALL-NEW-INSTITUTE-PC.md),
[current delivery](../CUSTOMER-DELIVERY.md) and
[documentation authority](../DOCUMENTATION.md).

## Central PC installation qualification (2026-12-01)

Qualify the exact central-laptop candidate and, only following review, the
resulting main revision using the existing full product image and Windows
installer gates. Include compact owner view, first-run choices, disk capacity
and progress, private connector input validation, reversible AC power plan,
and bounded read-only central PC health. Preserve the same production hold,
image and backup authorization checks. Candidate artifacts remain test-only.

## Documentation and packaging consistency

Qualify the exact source with the maintained, device-independent operator
manuals. Verify that the internal package includes the canonical Dari guide,
that signed factory guidance remains separate, and that release instructions
use the trusted release index rather than stale build identifiers. Retain the
existing operational authorization and recovery gates.

## Installer publication qualification (2026-12-02)

Requalify the exact revision with all five gates after bounded Windows
sharing-lock handling and fail-closed installer publication regression tests.
Keep payload verification, signature checks, no-overwrite publication and
production authorization unchanged.

## Cloud-first delivery (2026-12-02)

Linux is the default branch delivery target. Require exact-source Owned,
Native, Foundation and Linux deployment contract, and the full shared
image runtime rehearsal before an attested synthetic-only Linux artifact.
Windows delivery remains an explicit separate target; no cloud artifact
permits production activation or real records.

Requalify the corrected cloud-first revision with the existing annotated-step,
action-pin and Windows no-overwrite publication contracts intact.

## Final consolidation and branch retirement (2026-12-02)

All outstanding branch work is merged into a single authoritative main
(PR #201 was blocked by the red owned-suite; the repaired contract landed
through PR #206, and the dead-plumbing/architecture cleanup through PR #207),
and every superseded branch has been deleted after proving zero unmerged
commits. Two one-shot release workflows whose trigger branches no longer
exist and the two superseded branch-retirement scripts were removed; the
README now states the authoritative cloud-first Linux architecture while
keeping every release-hold safety contract.

Requalify the exact main revision containing this request with the complete
Linux release chain: Owned suite, Native lifecycle integration, Foundation
runtime, Linux deployment contract and the Product image runtime rehearsal
ending in an attested synthetic-only Linux release artifact bound to the
same SHA. Windows delivery remains an explicit optional separate target and
is not part of this Linux qualification.

## Platform-native Linux backup scheduling (2026-12-02)

Qualify the exact revision implementing the Linux equivalent of the Windows
scheduled-task and separate-drive activation evidence: the guarded
systemd-driven backup runner, the platform-aware authenticated activation
receipt, and the fail-closed two-profile activation validator. Require the
same complete Linux release chain on the resulting main revision, with the
shared image runtime rehearsal and an attested synthetic-only Linux
artifact. Production authorization remains REJECT; the runner grants no
activation authority.

## Exact-source concurrency correction (2026-12-03)

Requalify the canonical Linux release after isolating Owned suite runs by
ref, SHA, event and run ID. Concurrent push and fallback dispatch must not
cancel each other. Preserve all exact-SHA gates and production holds.

## Local institute host readiness (2026-12-03)

Requalify the existing Linux release after adding safe fresh-host inventory,
resource-profile reporting and local service readiness diagnostics. Preserve
all activation, backup and exact-source verification gates.

## Local offline staff HTTPS preparation (2026-12-03)

Qualify private Linux HTTPS config generation and fail-closed address checks.
No public access, activation, certificate trust, or actual host acceptance
is granted by the preparatory tool.

## Native scheduled backup receipt reconciliation (2026-12-03)

Qualify the actual native three-role receipt to four-role portable export
transition and preserve the existing activation restrictions. No production
or R2 authorization is implied.

## Optional R2 encrypted export transport (2026-12-03)

Qualify the create-only, bounded off-site replication adapter and its mocked
remote tests. The adapter does not authorize actual Cloudflare provisioning,
charges, credentials, data upload, or production activation.

## Integrated operational engineering and security qualification (2026-12-06)

Requalify the complete integrated Windows online installer and Linux owner
installation changes on the exact source SHA. The previous Foundation audit
reported new filelock and npm advisory findings. Raise the pinned filelock
version to 4.3.3 consistently on all three installation paths and require the
live dependency audit, exact-source image and native runtime checks. No
advisory is waived; any remaining npm finding must be remediated or supported
by independently reviewed reachability evidence before publication. Keep the
local activation, existing-site preservation, recovery and signed-update gates.

The next review pins Engine.IO 6.6.13 and cross-spawn 7.1.2 with frozen
integrity-checked lockfile overlays. Glob remains a visible build-tool-only
finding limited to the exact reviewed installed versions; a new version,
missing inventory or runtime/browser inclusion fails the corresponding
security check. Re-run all gates before considering the candidate qualified.

## Signed online installer servicing handoff (2026-12-07)

Qualify the exact candidate containing the managed-installation routing and
its updated regression contracts. Require the existing Owned suite, Native
lifecycle, Foundation runtime, Linux deployment contract, Windows customer
package smoke and Product image workflows on the same source revision before
integration. Revalidate the exact main revision before release. The signed
online bootstrap must authenticate its publisher and hand off only to the
verified signed offline package; unsigned internal setup remains fresh-only.
No update-channel activation, signed servicing bundle, existing-site update,
physical Windows acceptance or real-data authorization is granted by this
qualification request. Preserve all backup, recovery, trust and enrollment
requirements. Do not present a fresh-only installer as a unified updater.

## Institute update center qualification (2026-12-08)

Require exact-source qualification of the isolated Linux enrollment verifier,
Windows update center and signed metadata validation. Run all six existing
release gates on the candidate and again on main. This request grants no
production authorization, signing key custody or physical upgrade acceptance.

### 2026-12-08: exact merged branch retirement

The owner requested a main-only repository. The existing guarded retirement
workflow will archive and retire the five verified merged heads and its own
maintenance branch. Requalify the exact resulting main before claiming that
any new installer matches it; preserve existing release tags and assets.

### 2026-12-08: recover bounded native runner acquisition

Two native runs timed out obtaining Ubuntu libraries before executing ERP
checks. Separate download-only acquisition from dpkg installation; handle
both command errors and timeouts using the existing signed Ubuntu mirror
fallback. Require every original library and all existing release gates.
No product or authorization gate is weakened. Requalify the exact revision.

## Principal ownership audit and final qualification request (2026-12-11)

A full technical audit of the repository, its history, open pull requests,
workflow evidence, releases and documentation was performed against the
exact current main revision before this request. Locally, the complete
Python test tree, the repository static analysis and every Node desk suite
were executed and passed on the candidate; the published
`internal-setup-f6af2b009f87` release assets, their recorded SHA-256
digests, source revision and build attestation were cross-checked against
the release index. The only source changes in this candidate remove dead CI
triggers that pointed at the already-retired research branch, retire the
completed one-shot branch-retirement workflow, and record this request.

Requalify the exact resulting main SHA with the complete release chain:
Owned suite, Native lifecycle integration, Foundation runtime, Linux
deployment contract, Windows customer package and Product image, ending in
the internally published Setup executables bound to that same SHA. This
request grants no production authorization, signing identity, physical
Windows acceptance, existing-site change or real-data permission; those
remain separately controlled gates.

## Exact-SHA requalification after the product-image attestation outage (2026-12-11)

The request above was merged to main as `a24ef47b7cab` (PR #227, squash).
Five of the six gates it forced passed on that exact SHA: Owned suite,
Native lifecycle integration, Foundation runtime, Linux deployment contract
and Windows customer package smoke. Product image run 48737946859 passed
every build and acceptance step (image build, multi-user tailnet contract,
upgrade/rollback rehearsal with `All gates passed`, performance baseline,
first-run wizard, customer package assembly) and then failed in step 31,
`Attest customer release manifest provenance`
(`actions/attest-build-provenance@v2.2.0`), with the external service
error `InternalError: error creating tlog entry - (500) unexpected result
from transparency log`. No repository code, test or gate was involved;
re-running and workflow dispatch are not available to the integration
token (HTTP 403), so this path-filtered request is the authorized way to
restart the chain.

Requalify the next exact main SHA produced by merging this request with
the complete release chain: Owned suite, Native lifecycle integration,
Foundation runtime, Linux deployment contract, Windows customer package
and Product image (Windows target), ending in the internally published
Setup executables bound to that same SHA. If the transparency log is
still unavailable, Product image must be re-run once the external service
recovers; do not weaken, skip or bypass the attestation step. This
request grants no production authorization, signing identity, physical
Windows acceptance, existing-site change or real-data permission.

## Exact-SHA requalification retry after the transparency-log outage (2026-12-12)

Product image run 48750513080 on main `f0639289b6797f0d865b3e0e6a11edee474400f8`
failed with the identical external error as run 48737946859 on `a24ef47b7cab`:
step 31 `Attest customer release manifest provenance`
(`actions/attest-build-provenance@v2.2.0`) reported
`InternalError: error creating tlog entry - (500) unexpected result from
transparency log`. All other gates on `f0639289b679` passed (Owned suite,
Native lifecycle integration, Foundation runtime, Linux deployment
contract, Windows customer package smoke), and every build and acceptance
step inside Product image passed up to the attestation. The failing
component is the shared Sigstore Rekor transparency log; the same
external failure is reported by unrelated public projects, and no
repository code, test or gate is involved.

Attestation must not be weakened, skipped or made non-blocking. Rerun and
workflow dispatch remain unavailable to the integration token (HTTP 403),
so this path-filtered request restarts the chain roughly a day after the
second failure, when the shared log is expected to have recovered.

Requalify the next exact main SHA produced by merging this request with
the complete release chain: Owned suite, Native lifecycle integration,
Foundation runtime, Linux deployment contract, Windows customer package
and Product image (Windows target), ending in the internally published
Setup executables bound to that same SHA. If the transparency log fails
again, re-run after its recovery rather than altering the attestation
step. This request grants no production authorization, signing identity,
physical Windows acceptance, existing-site change or real-data
permission.
