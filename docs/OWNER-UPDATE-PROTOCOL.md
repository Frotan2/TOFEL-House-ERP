# Explicit Owner update policy

This protocol preserves the ordinary two-person recovery validator and the
existing financial approvals. For an explicitly enrolled internal single-Owner
installation, a separately signed policy may authorize an exact legacy
transition: either the existing nonmigrating reversible mode, or the opt-in
`single-owner-migration` mode below. There is no caller-controlled bypass flag.
Missing or invalid policy refuses the transition. All signed document types
below use the `toefl-house-erp-` prefix.

## Internal Owner migration (explicit opt-in)

Use the same existing trust enrollment and per-attempt authorization, with
these additional bindings:

- The signed release's `legacy_bridge.authorization_mode` and signed
  Owner policy's `mode` must both be `single-owner-migration`. The transition
  identity fields otherwise remain unchanged.
- The actual signed decision record must contain
  `software_update_scope: single-owner-migration` in addition to the
  existing Owner identity, SID and recovery-key preservation decision.
- The signed attempt approval scope is `exact-owner-migration-update`.
- The database manifest must specify `migration: supported`,
  `reversible: false`, and the exact legacy source version as
  `minimum_source_schema_version`. Existing backup, restore and approval
  requirements remain mandatory and cannot be waived.
- The authenticated encrypted backup, verified recovery-key access,
  verified separate secure key custody, and genuine source-matched restore
  evidence must be present. Separate key custody does not require a second
  human approver; do not mark it verified unless it is actually verified.
- Recheck all bindings at apply time and consume the attempt identifier once.
  Preserve the existing migration census and fail-closed recovery behavior.
  Never automatically downgrade a migrated database.

A prior nonmigrating approval does not authorize this path. This is support for
an exact approved transition, not a published update bundle, an automatic
signing service or authorization to install a TEST package. The qualified
release and authentic signing/enrollment material are still required.

The fixed policy files are `data/updates/owner-policy.json` and
`data/updates/owner-policy.json.sig`. Detached signature envelopes retain the
existing schema/algorithm/key_id/signature_b64 fields and exact raw-byte RSA
PKCS1v1.5/SHA256 verification. The policy envelope document type is
`toefl-house-erp-owner-update-policy-signature`; the approval envelope type is
`toefl-house-erp-owner-update-approval-signature`.

Trust entries retain `approver_identity` and `approver_role`; the additive
`approver_windows_sid` is required for this policy. The key needs explicit
`update-policy`, `owner-update-authorization`, and `update-manifest` purposes.
Factory installation keys remain purpose-restricted and cannot authorize this.
The same trust entry also binds `publisher_thumbprint`; its uppercase value must
equal the policy's publisher. The fixed decision file is
`data/updates/owner-policy-decision.json`, copied byte-for-byte from the actual
Owner approval record. Its digest must match `approval_record_sha256`, with
`status=EXPLICIT_OWNER_POLICY_CHANGE_APPROVED`, matching `owner_email` and
`windows_sid`, and `existing_recovery_key_must_be_preserved=true`.

Policy exact top-level fields:

```text
schema_version: 1
document_type: toefl-house-erp-owner-update-policy
product: TOEFL House ERP
site: toeflhouse.localhost
mode: single-owner-nonmigrating
policy_id: 32 lowercase hex characters
key_id: enrolled signer key identifier
owner_identity: actual verified Owner identity
owner_role: course-owner
owner_windows_sid: actual enrolled Windows SID
publisher_thumbprint: 40 uppercase hexadecimal characters
issued_utc, expires_utc: UTC timestamps
approval_record_sha256: actual explicit Owner policy decision document digest
installation: {storage_sha256, credentials_sha256, site_config_sha256}
transition: {
  source_version, source_revision, source_image_id, source_sequence,
  target_version, target_revision, target_image_config_digest,
  target_image_id, target_archive_sha256, target_sequence
}
```

The Owner approval is supplied through the existing `recovery_authorization`
and `recovery_signature` request paths. `recovery_signature_2` is absent. Its
exact fields are:

```text
schema_version: 1
document_type: toefl-house-erp-owner-update-approval
product, site
operation: site-update
scope: exact-legacy-nonmigrating-update
policy_id, policy_sha256
request_id: single-use 32 lowercase hex characters
key_id, owner_identity, owner_role: course-owner, owner_windows_sid
issued_utc, expires_utc: maximum 30-minute validity
manifest_sha256
backup_receipt_sha256
existing_recovery_key_access_verified: true
separate_key_custody_verified: actual boolean, never silently promoted
restore_rehearsal: {
  report: product-relative existing evidence file path,
  report_sha256, backup_set, verified_utc, source_revision,
  source_image_id, verified: true
}
```

The rehearsal may describe the honestly recorded earlier restored set; it does
not claim the new backup was restored. The report bytes must match its digest,
the rehearsal must precede approval and match the unchanged source image/revision,
and fresh backup receipt/artifact authentication remains mandatory. Pending
separate custody is retained as a warning, not replaced by a false attestation.
The policy validity is at most 31 days. Approval validity is at most 30 minutes
and must lie inside the policy's validity window. The prior rehearsal evidence
may be at most 168 hours old. A normalized evidence JSON has `status=PASS`,
`verified=true` and the exact `backup_set`, `verified_utc`, `source_revision`
and `source_image_id` declared in the approval. Additional provenance fields
should identify the original genuine evidence; normalization does not turn a
failed or unperformed restore into a successful one.

The signed update manifest optionally adds:

```text
legacy_bridge: {
  source_version, source_revision, source_image_id, source_sequence,
  target_sequence
}
image.runtime_id: signed actual OCI Engine ID, distinct from archive config_digest
host_service: {
  archive: toefl-house-erp-host.zip,
  sha256, size_bytes,
  files: [{path, old_sha256: hex or null, new_sha256, size_bytes}]
}
```

Only these host paths are allowed: `docker-compose.yml`,
`windows/Backup TOEFL House ERP.ps1`, `windows/Update TOEFL House ERP.ps1`,
`windows/Owner Host Servicing.ps1`, `windows/updater-strings.json`,
`updates/servicing/update_engine.py`, `updates/servicing/update_host.py`, and
`updates/servicing/update_entrypoint.sh`, `updates/servicing/bootstrap.json`,
and `updates/servicing/bootstrap.sig.json`. Null old_sha256 requires absence. The
host verifies every old/new file and archive hash and retains rollback bytes.
The manifest phase may bind the signed host plan before its ZIP is downloaded;
it still checks the old host files. Authorize, recheck and apply require the
actual ZIP, its exact signed file set, all hashes and the bounded expanded size.
The response exposes the normalized plan in `target.host_service` for the
launcher to retrieve this small asset before image authorization.
Source/target sequence values come only from the signed exact transition;
image labels and original factory identity are never rewritten.

The persisted transaction binds authorization mode, policy/approval/signature
hashes, restore report digest and host-service plan digest. Apply revalidates
them, then consumes the existing durable request/transaction markers before
mutation. New authenticated engine bytes must run; an unchanged engine inside
the installed/candidate image cannot interpret this new policy.

## Daily-access host servicing

The authenticated host plan may now include the exact graphical launcher,
startup script, existing-installation probe, shortcut creator and daily guide
paths. The broker independently observes their old hashes; the signed plan
binds the new hashes; host servicing preserves rollback copies and checks
PowerShell publisher signatures. No general file or data paths are allowed.
The upgraded graphical launcher also understands legacy no-argument desktop
shortcuts; new Setup selects management explicitly without passing an unknown
switch to an older installed launcher. A real signed servicing bundle and
source-matched backup/recovery authorization remain necessary to deliver these
changes to an existing PC; a factory EXE does not perform this transition.

## Manual existing-site installer (Video-Generator lifecycle model)

The owner explicitly launches the new installer over the same installed product
root; no fresh site is initialized. `tools/release/Build Institute Upgrade.ps1`
packages the existing authenticated bootstrap/enrollment and release inputs
into a single upgrade-only EXE. The builder requires the actual enrolled
publisher, authorized release manifest, exact archive hashes and signed
bootstrap/enrollment; it does not generate authority or include database data.
This is separate from unattended channel checking and unsigned factory Setup.
It still requires physical old-to-new acceptance, and an older unsigned
installation that has no authenticated publisher needs a separately reviewed
owner enrollment transition. Do not label an unsigned factory EXE as this
upgrade or claim this builder alone qualifies actual upgrades.

### Unified private institute Setup

The manual builder accepts an optional already authorized, independently
SHA-256-identified factory EXE (`-FactorySetup`, `-FactorySetupSHA256`). It
checks its enrolled publisher, exact payload hash and safe extraction, then
requires the factory and servicing image bytes to be identical. The unified
EXE chooses the existing-install branch or the ordinary fresh-install branch;
no automatic update channel is needed for the embedded manual bundle. Fresh
installation discards only the staging copy of owner transition material,
retaining original factory authorization. This owner-bound installer is
private, never a public GitHub asset. This is an intermediate implementation:
legacy unsigned installations cannot use the existing certificate-bound bridge,
and the new official-release-digest manual authority plus transactional
migration and rollback must still be implemented and qualified before the
requested certificate-free experience is ready.
