#!/usr/bin/env python3
"""Fail-closed update engine for the TOEFL House ERP desktop product.

This module is the decision layer of the Windows "Check for Updates" workflow.
The Windows launcher owns the GUI, HTTPS transport and Docker orchestration;
this engine owns the security policy that decides whether an already-downloaded
release may modify an installed site, and performs the supported migration.

Design rules enforced here (see docs/engineering/SAFE-UPDATES.md):

* Updates are prebuilt images.  Nothing here builds Frappe, Node assets or an
  application image on the customer's PC.
* A release is only considered when its manifest is signed by a key shipped in
  the package trust store.  A bare SHA-256 sidecar is corruption detection,
  never publisher identity.
* Prebuilt image bytes, exact source revision, exact version, release sequence
  and compatibility are bound together before any Docker import.
* An update is refused unless a current, independently stored, encrypted and
  verified native Frappe backup receipt exists, its artifacts still hash to
  the receipt, the Owner's signed recovery/key-custody authorization is valid,
  disk space is sufficient, the existing site and named database volume are
  intact, and the release is production-authorized.
* Migrations are not assumed to be reversible.  The engine takes a record
  census before ``bench migrate`` and refuses a release that would reduce any
  counted business record.  On failure it reports a recovery-required state;
  it never restores over a live site and never deletes customer data.

The engine is standard-library only so the same file runs inside the pinned
product image (``/product/update_engine.py``), on provider packaging machines,
and in the repository test suite.

Machine protocol (no free-text log parsing):

* request/response are JSON documents read from ``--request`` /
  ``$TH_UPDATE_REQUEST`` and written to ``--response`` / ``$TH_UPDATE_RESPONSE``
  (or stdout).  Secrets are never echoed.
* The Windows launcher only acts on ``decision == "allow"``.
* Every human message is a stable code from :data:`MESSAGE_CODES`; the
  English-language catalog lives in
  ``product/windows/updater-strings.json`` and is verified by tests.
"""
from __future__ import annotations

import argparse
import base64
try:
    import fcntl
except ImportError:  # pragma: no cover - Windows has no flock
    fcntl = None  # type: ignore[assignment]
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Mapping, Sequence

if __package__:
    from . import update_host
else:
    import update_host

PRODUCT = "TOEFL House ERP"
DOCUMENT_UPDATE = "toefl-house-erp-update"
DOCUMENT_UPDATE_SIGNATURE = "toefl-house-erp-update-signature"
DOCUMENT_RECOVERY = "toefl-house-erp-recovery-authorization"
DOCUMENT_RECOVERY_SIGNATURE = "toefl-house-erp-recovery-authorization-signature"
DOCUMENT_TRUST = "toefl-house-erp-update-trust-store"
DOCUMENT_CHANNEL = "toefl-house-erp-update-channels"
DOCUMENT_RESPONSE = "toefl-house-erp-update-engine-response"
DOCUMENT_OWNER_POLICY = "toefl-house-erp-owner-update-policy"
DOCUMENT_OWNER_APPROVAL = "toefl-house-erp-owner-update-approval"
OWNER_POLICY_MODE = "single-owner-nonmigrating"
OWNER_MIGRATION_MODE = "single-owner-migration"
OWNER_POLICY_MODES = (OWNER_POLICY_MODE, OWNER_MIGRATION_MODE)
OWNER_POLICY_PATH = "data/updates/owner-policy.json"
OWNER_POLICY_SIGNATURE_PATH = OWNER_POLICY_PATH + ".sig"
OWNER_POLICY_DECISION_PATH = "data/updates/owner-policy-decision.json"
WINDOWS_SID = re.compile(r"^S-1-(?:[0-9]+-){1,14}[0-9]+$")
PUBLISHER_THUMBPRINT = re.compile(r"^[0-9A-F]{40}$")
HOST_SERVICE_ARCHIVE = "toefl-house-erp-host.zip"
HOST_SERVICE_PATHS = frozenset((
    "docker-compose.yml", "windows/Backup TOEFL House ERP.ps1",
    "windows/Update TOEFL House ERP.ps1", "windows/Owner Host Servicing.ps1",
    "windows/updater-strings.json",
    "windows/TOEFL House ERP.ps1",
    "windows/Create ERP Desktop Shortcut.ps1",
    "windows/Start TOEFL House ERP.cmd",
    "windows/Test Existing Installation.ps1",
    "windows/DAILY USE GUIDE.txt",
    "updates/servicing/update_engine.py", "updates/servicing/update_host.py",
    "updates/servicing/update_entrypoint.sh", "updates/servicing/bootstrap.json",
    "updates/servicing/bootstrap.sig.json",
))
MAX_HOST_SERVICE_BYTES = 64 * 1024 ** 2
ENGINE_SCHEMA_VERSION = 1
MANIFEST_SCHEMA_VERSION = 1
TRUST_SCHEMA_VERSION = 1
CHANNEL_SCHEMA_VERSION = 1
SITE_NAME = "toeflhouse.localhost"
IMAGE_TAG = "toefl-house-erp-app:local"
DB_VOLUME = "toefl-house-erp_db-data"
MAX_JSON_BYTES = 256 * 1024
MAX_ARCHIVE_BYTES = 16 * 1024 ** 3
MIN_ARCHIVE_BYTES = 4096
MAX_METADATA_BYTES = 4 * 1024 * 1024
MIN_FREE_BYTES_FLOOR = 30 * 1024 ** 3
# Release sequence numbers are date-derived build numbers (see
# release_sequence); the ceiling stays inside a signed 32-bit integer.
MAX_SEQUENCE = 2_147_483_647
MAX_BACKUP_MAX_AGE_HOURS = 24
# A migrating release may not accept a stale recovery authorization either.
# Both ceilings are engine constants, not publisher-chosen values.
MAX_RECOVERY_MAX_AGE_HOURS = 168
# A verified transaction is short-lived: apply must follow the image-phase
# authorization quickly, and revalidates everything it can re-read.
TRANSACTION_SCHEMA_VERSION = 2
DOCUMENT_TRANSACTION = "toefl-house-erp-update-transaction"
TRANSACTION_TTL_MINUTES = 30
TRANSACTION_PHASES = ("manifest", "authorized")
# An authorization is only real when the engine itself wrote it into a durable
# state folder.  The caller carries the identifier between phases; it never
# carries the authority.  See _persist_transaction / _load_persisted_transaction.
TRANSACTION_ID = re.compile(r"^[0-9a-f]{32}$")
TRANSACTION_RECORDS_DIR = "authorizations"
TRANSACTION_CONSUMED_DIR = "consumed"
# Two-person recovery authorization (see validate_recovery_authorization).
# Schema 1 recovery documents carried a single signature over two literal
# role strings ("owner" / "toefl-house-support") and therefore proved only
# that one recovery-key holder signed.  Schema 2 requires two distinct
# trusted keys, bound in the trust store to distinct approver identities and
# roles, signing the identical document bytes.  A single-signature document
# is refused for a migrating update; it is not upgraded or excused.
RECOVERY_AUTHORIZATION_SCHEMA_VERSION = 2
RECOVERY_APPROVER_ROLES = ("course-owner", "general-manager", "recovery-authority")
RECOVERY_REQUEST_ID = re.compile(r"^[0-9a-f]{32}$")
RECOVERY_CONSUMED_DIR = "consumed-recovery-requests"
ENGINE_AUTH_KEY_NAME = "engine-auth.key"
ENGINE_AUTH_KEY_LOCK_NAME = "engine-auth.key.lock"
ENGINE_AUTH_KEY_BYTES = 32
SAFE_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
KEY_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
SAFE_TOKEN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,95}$")
SHA256_TAG = re.compile(r"^sha256:[0-9a-f]{64}$")
RELEASE_STATUSES = ("TEST PACKAGE - NO REAL DATA", "PRODUCTION RELEASE")
AUTHORIZATIONS = ("REJECT", "AUTHORIZED")
MIGRATION_MODES = ("supported", "none")
SIGNATURE_ALGORITHMS = ("rsa-pkcs1v15-sha256",)
KEY_PURPOSES = ("update-manifest", "recovery-authorization", "internal-activation",
                "customer-installation-release", "update-policy", "owner-update-authorization")
SAFE_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
SAFE_ASSET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# Business records that must never shrink across a supported migration.  These
# are native doctypes, so the same census works on every supported release; an
# application that is not installed is recorded as absent, never as zero.
CENSUS_DOCTYPES = (
    "Student",
    "Student Group",
    "Course",
    "Program",
    "Sales Invoice",
    "Payment Entry",
    "Attendance",
    "Salary Slip",
    "Employee",
    "User",
    "Role",
    # Native Education billing and enrollment records: a migration that
    # silently drops tuition bills or enrollments must not pass a census
    # that only counts students and invoices.
    "Fees",
    "Program Enrollment",
    "Student Applicant",
    # TH policy masters, each verified against its own doctype JSON "name"
    # field (not guessed from a directory name): losing a policy master
    # silently changes billing, progression, or discount behaviour.
    "TH Billing Policy",
    "TH Program Level",
    "TH Assessment Policy",
    "TH Discount Rule",
    "TH Level Duration",
    "TH Enrollment Exit Policy",
    "TH Correction Policy",
)
# Per-record census content, hashed before and after a supported migration
# (U-02 refinement). Counts plus the Fees grand_total sum cannot see a
# migration that swaps amounts between two Fees rows, renames one row
# while adding another, or edits a non-totalled field: every count and the
# sum stay identical. Each census doctype is therefore also hashed row by
# row over a FIXED, small field set, so a migration that changes any
# hashed cell refuses exactly like a count loss.
#
# Field sets use only column names this repository itself proves against
# the native doctypes (corrections re-read Fees/Sales Invoice
# grand_total/outstanding_amount/posting_date; the desk reads Payment
# Entry payment_type/party_type/party/paid_amount; payroll_periods reads
# Salary Slip employee/start_date/end_date/net_pay; enrollment reads
# Program Enrollment student/program; admission builds Student Applicant
# with first_name/program and Student with student_name). Doctypes with
# no proven extra field hash name + docstatus only: that still catches a
# row replaced by another row under the same count, a rename, or a
# docstatus flip. ``name`` is always the first selected column and is
# part of every row digest; ``docstatus`` exists on every Frappe table.
# Never add ``modified`` or any other migration-touched column here: a
# legitimate migration that re-saves a row would then fail the census.
# A hash mismatch refuses with apply.records_lost, the same code as a
# count loss or a Fees sum change.
CENSUS_HASH_FIELDS: dict[str, tuple[str, ...]] = {
    "Student": ("student_name", "docstatus"),
    "Student Group": ("docstatus",),
    "Course": ("docstatus",),
    "Program": ("docstatus",),
    "Sales Invoice": ("grand_total", "outstanding_amount", "posting_date", "docstatus"),
    "Payment Entry": ("payment_type", "party_type", "party", "paid_amount", "docstatus"),
    "Attendance": ("docstatus",),
    "Salary Slip": ("employee", "start_date", "end_date", "net_pay", "docstatus"),
    "Employee": ("docstatus",),
    "User": ("docstatus",),
    "Role": ("docstatus",),
    "Fees": ("student", "program_enrollment", "grand_total", "outstanding_amount",
             "posting_date", "docstatus"),
    "Program Enrollment": ("student", "program", "docstatus"),
    "Student Applicant": ("first_name", "program", "docstatus"),
    "TH Billing Policy": ("docstatus",),
    "TH Program Level": ("docstatus",),
    "TH Assessment Policy": ("docstatus",),
    "TH Discount Rule": ("docstatus",),
    "TH Level Duration": ("docstatus",),
    "TH Enrollment Exit Policy": ("docstatus",),
    "TH Correction Policy": ("docstatus",),
}
_CENSUS_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CENSUS_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
# The eight role desks must survive every supported update.
ROLE_DESK_PAGES = (
    "th-owner-cockpit",
    "th-reception-desk",
    "th-academic-desk",
    "th-finance-desk",
    "th-teacher-desk",
    "th-operations-desk",
    "th-configuration",
    "th-academic-setup",
)
REQUIRED_APPS = (
    "frappe",
    "erpnext",
    "education",
    "payments",
    "hrms",
    "foundation_security",
    "toefl_house",
)
PLAN_PHASES = (
    "quiesce",
    "verify",
    "import",
    "migrate",
    "verify-data",
    "start",
    "health",
)
JOURNAL_TERMINAL_STATES = ("idle", "completed", "rolled-back")
# Child tables whose orphaned rows must never increase across a migration: a
# count-only census would not notice a broken parent relationship.
ORPHAN_CHECKS = (
    ("Sales Invoice Item", "Sales Invoice"),
    ("Payment Entry Reference", "Payment Entry"),
)
# Marker carried as the first column of every census row bench returns.
# Bench prints each query result as a single JSON line; the parser accepts
# only that one marked line, so a trailing log/warning line or an unrelated
# JSON-looking line can never be mistaken for census evidence.
CENSUS_MARKER = "TH_CENSUS"

# Every code the engine can emit.  The Windows catalog must define English and
# Dari text for each one; tests/foundation/test_update_engine.py enforces it.
MESSAGE_CODES = frozenset({
    "preflight.host.unavailable",
    "trust.not_provisioned",
    "trust.invalid",
    "trust.key_expired",
    "trust.key_unknown",
    "channel.invalid",
    "channel.disabled",
    "release.manifest.missing",
    "release.manifest.invalid",
    "release.signature.invalid",
    "release.archive.missing",
    "release.archive.size_mismatch",
    "release.archive.hash_mismatch",
    "release.archive.identity_mismatch",
    "release.image.labels_mismatch",
    "policy.release_not_authorized",
    "policy.release_not_production",
    "compat.host_updater_too_old",
    "compat.engine_schema_unsupported",
    "compat.installed_version_unknown",
    "compat.installed_too_old",
    "compat.installed_too_new",
    "compat.downgrade",
    "compat.sequence_gap",
    "compat.schema_unsupported",
    "preflight.not_installed",
    "preflight.site.credentials_missing",
    "preflight.site.config_missing",
    "preflight.site.config_unreadable",
    "preflight.volume.missing",
    "preflight.volume.unverified",
    "preflight.disk.insufficient",
    "preflight.services.unhealthy",
    "preflight.image.missing",
    "preflight.image.identity_mismatch",
    "preflight.backup.receipt_missing",
    "preflight.backup.receipt_unreadable",
    "preflight.backup.receipt_invalid",
    "preflight.backup.stale",
    "preflight.backup.artifact_invalid",
    "preflight.recovery.authorization_missing",
    "preflight.recovery.authorization_invalid",
    "preflight.recovery.authorization_expired",
    "preflight.recovery.approval_missing",
    "preflight.recovery.approval_invalid",
    "preflight.recovery.request_replayed",
    "preflight.recovery.binding_mismatch",
    "preflight.recovery.key_custody_unverified",
    "preflight.recovery.rehearsal_unverified",
    "preflight.update_in_progress",
    "apply.site_invalid",
    "apply.counts_unavailable",
    "apply.migrate_failed",
    "apply.records_lost",
    "apply.apps_missing",
    "apply.role_desk_missing",
    "apply.health_failed",
    "apply.identity_mismatch",
    "apply.installed_mismatch",
    "apply.evidence_mismatch",
    "apply.archive_mismatch",
    "transaction.missing",
    "transaction.invalid",
    "transaction.expired",
    "transaction.mismatch",
    "transaction.replayed",
    "transaction.unknown",
    "transaction.tampered",
    "apply.host_unsafe",
    "apply.journal_unsafe",
    "engine.request_invalid",
    "engine.unexpected",
    "warning.backup_age_near_limit",
    "warning.not_rollback_safe",
    "warning.separate_key_custody_pending",
})


# --------------------------------------------------------------------------
# Errors and strict helpers
# --------------------------------------------------------------------------

class UpdateError(ValueError):
    """A safe, categorized update failure with a stable message code."""

    def __init__(self, code: str, detail: str = ""):
        if code not in MESSAGE_CODES:
            raise AssertionError(f"unknown update message code: {code}")
        super().__init__(code + (": " + detail if detail else ""))
        self.code = code
        self.detail = detail[:400]


def refuse(code: str, detail: str = "") -> UpdateError:
    return UpdateError(code, detail)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_object(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise refuse("engine.request_invalid", f"{label} must be a JSON object")
    return value


def _require_exact_keys(value: Mapping[str, object], allowed: Sequence[str], required: Sequence[str],
                        label: str, *, code: str = "engine.request_invalid") -> None:
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise refuse(code, f"{label} has unsupported keys: {','.join(unknown)}")
    missing = [key for key in required if key not in value]
    if missing:
        raise refuse(code, f"{label} is missing keys: {','.join(missing)}")


def _text(value: object, label: str, *, pattern: re.Pattern[str] | None = None,
          maximum: int = 512, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise refuse("engine.request_invalid", f"{label} must be a string")
    if not allow_empty and not value:
        raise refuse("engine.request_invalid", f"{label} must not be empty")
    if len(value) > maximum:
        raise refuse("engine.request_invalid", f"{label} is too long")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        raise refuse("engine.request_invalid", f"{label} contains control characters")
    if pattern is not None and not pattern.fullmatch(value):
        raise refuse("engine.request_invalid", f"{label} has an unsupported format")
    return value


def _integer(value: object, label: str, minimum: int, maximum: int) -> int:
    if not _is_int(value) or value < minimum or value > maximum:
        raise refuse("engine.request_invalid", f"{label} must be an integer in [{minimum}, {maximum}]")
    return value


def _boolean(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise refuse("engine.request_invalid", f"{label} must be true or false")
    return value


def parse_utc(value: object, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise refuse("engine.request_invalid", f"{label} has no UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise refuse("engine.request_invalid", f"{label} has an invalid UTC timestamp") from None
    if parsed.tzinfo is None:
        raise refuse("engine.request_invalid", f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def parse_utc_iso(value: datetime) -> str:
    """Render an aware datetime the way every signed document is dated."""
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_inside(root: Path, relative: object, label: str) -> Path:
    """Resolve a caller-supplied relative path without leaving ``root``."""
    value = _text(relative, label, maximum=512)
    if "\\" in value:
        raise refuse("engine.request_invalid", f"{label} must use forward slashes")
    pure = PurePosixPath(value)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise refuse("engine.request_invalid", f"{label} must stay inside the product folder")
    candidate = (root / Path(*pure.parts)).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        raise refuse("engine.request_invalid", f"{label} escapes the product folder") from None
    return candidate


_MISSING_CODES = {
    "release manifest": "release.manifest.missing",
    "release signature": "release.signature.invalid",
    "trust store": "trust.not_provisioned",
    "update channel": "channel.invalid",
    "backup receipt": "preflight.backup.receipt_missing",
    "recovery authorization": "preflight.recovery.authorization_missing",
    "recovery signature": "preflight.recovery.authorization_missing",
}
_INVALID_CODES = {
    "release manifest": "release.manifest.invalid",
    "release signature": "release.signature.invalid",
    "trust store": "trust.invalid",
    "update channel": "channel.invalid",
    "backup receipt": "preflight.backup.receipt_unreadable",
    "recovery authorization": "preflight.recovery.authorization_invalid",
    "recovery signature": "preflight.recovery.authorization_invalid",
}


def load_json_file(path: Path, label: str, *, limit: int = MAX_JSON_BYTES) -> dict:
    return _read_json_file(path, label, limit=limit)[0]


def _read_json_file(path: Path, label: str, *, limit: int = MAX_JSON_BYTES) -> tuple[dict, bytes]:
    if path.is_symlink() or not path.is_file():
        raise UpdateError(_MISSING_CODES.get(label, "release.manifest.missing"), f"{label} is missing")
    try:
        size = path.stat().st_size
    except OSError:
        raise UpdateError(_MISSING_CODES.get(label, "release.manifest.missing"), f"{label} is unreadable") from None
    if size <= 0 or size > limit:
        raise UpdateError(_INVALID_CODES.get(label, "release.manifest.invalid"), f"{label} has an unsupported size")
    try:
        raw = path.read_bytes()
    except OSError:
        raise UpdateError(_MISSING_CODES.get(label, "release.manifest.missing"), f"{label} is unreadable") from None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise UpdateError(_INVALID_CODES.get(label, "release.manifest.invalid"),
                          f"{label} is not valid UTF-8 JSON") from None
    if not isinstance(value, dict):
        raise UpdateError(_INVALID_CODES.get(label, "release.manifest.invalid"),
                          f"{label} must be a JSON object")
    return value, raw


# --------------------------------------------------------------------------
# Minimal DER reader and RSA PKCS#1 v1.5 / SHA-256 verification
# --------------------------------------------------------------------------

def _der_tlv(data: bytes, offset: int, label: str) -> tuple[int, bytes, int]:
    """Read one DER tag/length/value triple with strict bounds checking."""
    if offset + 2 > len(data):
        raise refuse("trust.invalid", f"{label}: truncated DER header")
    tag = data[offset]
    length_byte = data[offset + 1]
    cursor = offset + 2
    if length_byte & 0x80:
        count = length_byte & 0x7F
        if count == 0 or count > 4 or cursor + count > len(data):
            raise refuse("trust.invalid", f"{label}: unsupported DER length")
        length = int.from_bytes(data[cursor:cursor + count], "big")
        cursor += count
    else:
        length = length_byte
    end = cursor + length
    if end > len(data) or length < 0:
        raise refuse("trust.invalid", f"{label}: truncated DER value")
    return tag, data[cursor:end], end


def parse_rsa_public_key(der: bytes) -> tuple[int, int]:
    """Extract (modulus, exponent) from a PKIX SubjectPublicKeyInfo DER blob.

    The trust store ships ``modulus_b64``/``exponent_b64``; the provider tool
    derives them from a PEM key through this function, so both sides agree on
    one encoding and no PEM parser is needed at update time.
    """
    if not isinstance(der, bytes) or not 200 <= len(der) <= 2048:
        raise refuse("trust.invalid", "public key DER has an unsupported size")
    tag, sequence, end = _der_tlv(der, 0, "public key")
    if tag != 0x30 or end != len(der):
        raise refuse("trust.invalid", "public key is not a single DER sequence")
    tag, algorithm, sequence_cursor = _der_tlv(sequence, 0, "algorithm")
    if tag != 0x30:
        raise refuse("trust.invalid", "public key algorithm is malformed")
    tag, oid, algorithm_cursor = _der_tlv(algorithm, 0, "algorithm OID")
    if tag != 0x06 or oid != bytes.fromhex("2a864886f70d010101"):
        raise refuse("trust.invalid", "public key is not RSA")
    if algorithm_cursor < len(algorithm):
        # RSA AlgorithmIdentifier parameters are the DER NULL value.
        tag, parameters, algorithm_cursor = _der_tlv(algorithm, algorithm_cursor, "algorithm parameters")
        if tag != 0x05 or parameters or algorithm_cursor != len(algorithm):
            raise refuse("trust.invalid", "public key algorithm parameters are unexpected")
    tag, bit_string, cursor = _der_tlv(sequence, sequence_cursor, "bit string")
    if tag != 0x03 or not bit_string or bit_string[0] != 0x00:
        raise refuse("trust.invalid", "public key bit string is malformed")
    if cursor != len(sequence):
        raise refuse("trust.invalid", "public key has trailing data")
    tag, rsa_sequence, end = _der_tlv(bit_string[1:], 0, "RSA key")
    if tag != 0x30 or end != len(bit_string) - 1:
        raise refuse("trust.invalid", "RSA public key is malformed")
    tag, modulus, cursor = _der_tlv(rsa_sequence, 0, "modulus")
    if tag != 0x02 or not modulus:
        raise refuse("trust.invalid", "RSA modulus is malformed")
    tag, exponent, cursor = _der_tlv(rsa_sequence, cursor, "exponent")
    if tag != 0x02 or not exponent or cursor != len(rsa_sequence):
        raise refuse("trust.invalid", "RSA exponent is malformed")
    if modulus[0] & 0x80:
        raise refuse("trust.invalid", "RSA modulus is not a positive integer")
    return int.from_bytes(modulus, "big"), int.from_bytes(exponent, "big")


def rsa_pkcs1v15_sha256_verify(modulus: int, exponent: int, message: bytes, signature: bytes) -> bool:
    """Strict RSA PKCS#1 v1.5 / SHA-256 detached-signature verification."""
    if not _is_int(modulus) or not _is_int(exponent):
        return False
    if modulus <= 0 or exponent <= 0 or exponent % 2 == 0:
        return False
    key_bytes = (modulus.bit_length() + 7) // 8
    if key_bytes < 256 or len(signature) != key_bytes:
        return False
    signature_int = int.from_bytes(signature, "big")
    if signature_int >= modulus:
        return False
    encoded = pow(signature_int, exponent, modulus).to_bytes(key_bytes, "big")
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    padding = key_bytes - len(digest_info) - 3
    if padding < 8:
        return False
    expected = b"\x00\x01" + (b"\xff" * padding) + b"\x00" + digest_info
    return len(encoded) == len(expected) and _constant_time_equal(encoded, expected)


def _constant_time_equal(left: bytes, right: bytes) -> bool:
    if len(left) != len(right):
        return False
    result = 0
    for first, second in zip(left, right):
        result |= first ^ second
    return result == 0


# --------------------------------------------------------------------------
# Trust store and update channel
# --------------------------------------------------------------------------

def load_trust_store(path: Path, *, now: datetime) -> dict:
    try:
        return _load_trust_store(path, now=now)
    except UpdateError as error:
        if error.code == "engine.request_invalid":
            raise UpdateError("trust.invalid", error.detail) from None
        raise


def _load_trust_store(path: Path, *, now: datetime) -> dict:
    store = load_json_file(path, "trust store")
    _require_exact_keys(store, ("schema_version", "document_type", "product", "provisioned", "keys"),
                        ("schema_version", "document_type", "product", "provisioned", "keys"),
                        "trust store", code="trust.invalid")
    if (store["schema_version"] != TRUST_SCHEMA_VERSION
            or store["document_type"] != DOCUMENT_TRUST
            or store["product"] != PRODUCT):
        raise refuse("trust.invalid", "trust store header is not supported")
    provisioned = _boolean(store["provisioned"], "trust.provisioned")
    keys = store["keys"]
    if not isinstance(keys, list):
        raise refuse("trust.invalid", "trust store keys must be a list")
    if not provisioned:
        if keys:
            raise refuse("trust.invalid", "an unprovisioned trust store must not list keys")
        raise refuse("trust.not_provisioned",
                     "no provider release signing key is installed; updates stay disabled")
    if not 1 <= len(keys) <= 8:
        raise refuse("trust.invalid", "trust store must contain between 1 and 8 keys")
    seen: set[str] = set()
    parsed: list[dict] = []
    for entry in keys:
        entry = _require_object(entry, "trust key")
        _require_exact_keys(entry, ("key_id", "algorithm", "purposes", "modulus_b64", "exponent_b64",
                                    "not_before_utc", "not_after_utc",
                                    "approver_identity", "approver_role", "approver_windows_sid",
                                    "publisher_thumbprint"),
                            ("key_id", "algorithm", "purposes", "modulus_b64", "exponent_b64",
                             "not_before_utc", "not_after_utc"), "trust key", code="trust.invalid")
        key_id = _text(entry["key_id"], "trust.key_id", pattern=KEY_ID, maximum=64)
        # Approver binding is optional for manifest keys, but a recovery key
        # without it cannot satisfy two-person recovery: the engine refuses
        # such a key at recovery-validation time, so an unbound key never
        # silently counts as an independent approver.
        approver_identity = entry.get("approver_identity")
        approver_role = entry.get("approver_role")
        if (approver_identity is None) != (approver_role is None):
            raise refuse("trust.invalid",
                         "a trust key approver binding must carry both identity and role")
        if approver_identity is not None:
            approver_identity = _text(approver_identity, "trust.approver_identity", maximum=140)
            if approver_role not in RECOVERY_APPROVER_ROLES:
                raise refuse("trust.invalid", "a trust key approver role is not supported")
        windows_sid = entry.get("approver_windows_sid")
        if windows_sid is not None:
            if approver_identity is None:
                raise refuse("trust.invalid", "a Windows-bound key also needs an approver identity")
            windows_sid = _text(windows_sid, "trust.approver_windows_sid", pattern=WINDOWS_SID, maximum=184)
        publisher = entry.get("publisher_thumbprint")
        if publisher is not None:
            publisher = _text(publisher, "trust.publisher_thumbprint", pattern=PUBLISHER_THUMBPRINT,
                              maximum=40)
        if key_id in seen:
            raise refuse("trust.invalid", "trust store contains a duplicate key id")
        seen.add(key_id)
        if entry["algorithm"] not in SIGNATURE_ALGORITHMS:
            raise refuse("trust.invalid", "trust store contains an unsupported signature algorithm")
        purposes = entry["purposes"]
        if (not isinstance(purposes, list) or not purposes or len(purposes) > 4
                or not all(isinstance(item, str) and item in KEY_PURPOSES for item in purposes)
                or len(set(purposes)) != len(purposes)):
            raise refuse("trust.invalid", "trust key purposes are invalid")
        if "internal-activation" in purposes and (
                purposes != ["internal-activation"] or approver_identity is None):
            raise refuse("trust.invalid", "an internal activation key must have its own purpose and approver")
        if "customer-installation-release" in purposes and purposes != ["customer-installation-release"]:
            raise refuse("trust.invalid", "a customer release key must have its own purpose")
        try:
            modulus_bytes = base64.b64decode(_text(entry["modulus_b64"], "trust.modulus_b64", maximum=1024),
                                             validate=True)
            exponent_bytes = base64.b64decode(_text(entry["exponent_b64"], "trust.exponent_b64", maximum=16),
                                              validate=True)
        except (ValueError, TypeError):
            raise refuse("trust.invalid", "trust key material is not valid base64") from None
        if len(modulus_bytes) < 256 or len(modulus_bytes) > 512 or modulus_bytes[0] == 0:
            raise refuse("trust.invalid", "trust key modulus has an unsupported size")
        modulus = int.from_bytes(modulus_bytes, "big")
        exponent = int.from_bytes(exponent_bytes, "big")
        if exponent != 65537:
            raise refuse("trust.invalid", "trust key exponent must be 65537")
        not_before = parse_utc(entry["not_before_utc"], "trust.not_before_utc")
        not_after = parse_utc(entry["not_after_utc"], "trust.not_after_utc")
        if not_after <= not_before:
            raise refuse("trust.invalid", "trust key validity window is inverted")
        parsed.append({
            "key_id": key_id,
            "algorithm": entry["algorithm"],
            "approver_identity": approver_identity,
            "approver_role": approver_role,
            "purposes": tuple(purposes),
            "modulus": modulus,
            "exponent": exponent,
            "not_before": not_before,
            "not_after": not_after,
        })
        if windows_sid is not None:
            parsed[-1]["approver_windows_sid"] = windows_sid
        if publisher is not None:
            parsed[-1]["publisher_thumbprint"] = publisher
    return {"provisioned": True, "keys": parsed, "now": now}


def select_key(store: dict, key_id: str, purpose: str, *, now: datetime) -> dict:
    if purpose not in KEY_PURPOSES:
        raise AssertionError("unsupported key purpose")
    for key in store["keys"]:
        if key["key_id"] != key_id or purpose not in key["purposes"]:
            continue
        if now < key["not_before"] or now > key["not_after"]:
            raise refuse("trust.key_expired", f"signing key {key_id} is outside its validity window")
        return key
    raise refuse("trust.key_unknown", f"signing key {key_id} is not trusted for {purpose}")


def _valid_host(host: object) -> bool:
    if not isinstance(host, str) or not 1 <= len(host) <= 253 or host != host.strip().lower():
        return False
    if not SAFE_HOST.fullmatch(host):
        return False
    return not host.endswith((".local", ".localhost", ".internal", ".invalid", ".test", ".example"))


def parse_https_url(url: object, allowed_hosts: Sequence[str]) -> str:
    from urllib.parse import urlsplit
    value = _text(url, "channel URL", maximum=512, pattern=None)
    try:
        parts = urlsplit(value)
    except ValueError:
        raise refuse("channel.invalid", "update URL is not parseable") from None
    if parts.scheme != "https":
        raise refuse("channel.invalid", "update URLs must use https")
    if parts.username or parts.password:
        raise refuse("channel.invalid", "update URLs must not embed credentials")
    if not parts.hostname or parts.hostname.lower() not in {host.lower() for host in allowed_hosts}:
        raise refuse("channel.invalid", "update URL host is not on the channel allowlist")
    if parts.port not in (None, 443):
        raise refuse("channel.invalid", "update URL uses an unsupported port")
    if parts.fragment:
        raise refuse("channel.invalid", "update URL must not contain a fragment")
    if not parts.path.startswith("/"):
        raise refuse("channel.invalid", "update URL path is invalid")
    return value


def load_channel_config(path: Path, *, channel_id: str | None) -> dict:
    try:
        return _load_channel_config(path, channel_id=channel_id)
    except UpdateError as error:
        if error.code == "engine.request_invalid":
            raise UpdateError("channel.invalid", error.detail) from None
        raise


def _load_channel_config(path: Path, *, channel_id: str | None) -> dict:
    config = load_json_file(path, "update channel")
    _require_exact_keys(config, ("schema_version", "document_type", "product", "default_channel", "channels"),
                        ("schema_version", "document_type", "product", "default_channel", "channels"),
                        "update channel", code="channel.invalid")
    if (config["schema_version"] != CHANNEL_SCHEMA_VERSION
            or config["document_type"] != DOCUMENT_CHANNEL
            or config["product"] != PRODUCT):
        raise refuse("channel.invalid", "update channel header is not supported")
    channels = config["channels"]
    if not isinstance(channels, list) or not 1 <= len(channels) <= 4:
        raise refuse("channel.invalid", "update channel list is invalid")
    default = _text(config["default_channel"], "channel.default_channel", pattern=KEY_ID, maximum=64)
    wanted = channel_id or default
    selected = None
    for entry in channels:
        entry = _require_object(entry, "channel")
        fields = ("id", "provider", "metadata_url", "allowed_hosts", "required_assets", "enabled")
        _require_exact_keys(entry, fields + ("transport",), fields,
                            "channel", code="channel.invalid")
        if entry.get("id") == wanted:
            selected = entry
            break
    if selected is None:
        raise refuse("channel.invalid", "the requested update channel is not configured")
    if not _boolean(selected["enabled"], "channel.enabled"):
        raise refuse("channel.disabled", "this update channel is disabled by the provider")
    provider = _text(selected["provider"], "channel.provider", maximum=120)
    transport = selected.get("transport", "https")
    allowed = selected["allowed_hosts"]
    assets = selected["required_assets"]
    if (not isinstance(assets, list) or not assets or len(assets) > 8
            or not all(isinstance(name, str) and SAFE_ASSET.fullmatch(name) for name in assets)
            or len(set(assets)) != len(assets)):
        raise refuse("channel.invalid", "channel required_assets is invalid")
    if transport == "offline":
        if (allowed != [] or selected["metadata_url"] != ""
                or set(assets) != {"update.json", "update.json.sig", "toefl-house-erp-app.tar"}):
            raise refuse("channel.invalid", "offline channel must use the fixed bundle files and no URLs")
        metadata_url = ""
    elif transport == "https":
        if (not isinstance(allowed, list) or not 1 <= len(allowed) <= 8
                or not all(_valid_host(host) for host in allowed)
                or len(set(allowed)) != len(allowed)):
            raise refuse("channel.invalid", "channel allowed_hosts is invalid")
        metadata_url = parse_https_url(selected["metadata_url"], tuple(allowed))
    else:
        raise refuse("channel.invalid", "channel transport is not supported")
    return {
        "id": wanted,
        "provider": provider,
        "transport": transport,
        "metadata_url": metadata_url,
        "allowed_hosts": tuple(host.lower() for host in allowed),
        "required_assets": tuple(assets),
        "enabled": True,
    }


# --------------------------------------------------------------------------
# Signed release manifest
# --------------------------------------------------------------------------

def canonical_manifest_bytes(manifest: Mapping[str, object]) -> bytes:
    """Canonical JSON used by the provider tool to author manifest bytes.

    Signatures are always verified against the exact bytes on disk; this helper
    exists so the provider and the tests can create those bytes reproducibly.
    """
    return (json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def validate_manifest(manifest: object, *, now: datetime) -> dict:
    try:
        return _validate_manifest(manifest, now=now)
    except UpdateError as error:
        if error.code == "engine.request_invalid":
            raise UpdateError("release.manifest.invalid", error.detail) from None
        raise


def _validate_manifest(manifest: object, *, now: datetime) -> dict:
    manifest = _require_object(manifest, "release manifest")
    _require_exact_keys(manifest, (
        "schema_version", "document_type", "product", "channel", "version", "release_sequence",
        "source_revision", "release_status", "production_authorization", "issued_utc", "notes",
        "requirements", "database", "image", "updater", "signature", "legacy_bridge", "host_service",
    ), (
        "schema_version", "document_type", "product", "channel", "version", "release_sequence",
        "source_revision", "release_status", "production_authorization", "issued_utc",
        "requirements", "database", "image", "updater", "signature",
    ), "release manifest", code="release.manifest.invalid")
    if (manifest["schema_version"] != MANIFEST_SCHEMA_VERSION
            or manifest["document_type"] != DOCUMENT_UPDATE
            or manifest["product"] != PRODUCT):
        raise refuse("release.manifest.invalid", "release manifest header is not supported")
    version = _text(manifest["version"], "manifest.version", pattern=SAFE_VERSION, maximum=64)
    sequence = _integer(manifest["release_sequence"], "manifest.release_sequence", 1, MAX_SEQUENCE)
    revision = _text(manifest["source_revision"], "manifest.source_revision", pattern=HEX40, maximum=40)
    channel = _text(manifest["channel"], "manifest.channel", pattern=KEY_ID, maximum=64)
    if manifest["release_status"] not in RELEASE_STATUSES:
        raise refuse("release.manifest.invalid", "release status is not supported")
    if manifest["production_authorization"] not in AUTHORIZATIONS:
        raise refuse("release.manifest.invalid", "production authorization is not supported")
    issued = parse_utc(manifest["issued_utc"], "manifest.issued_utc")
    if issued > now + timedelta(minutes=10):
        raise refuse("release.manifest.invalid", "release manifest is dated in the future")
    notes = manifest.get("notes", "")
    if (not isinstance(notes, str) or len(notes) > 2000
            or any(ord(char) < 0x20 and char not in "\n\t" for char in notes)):
        raise refuse("release.manifest.invalid", "release notes are invalid")

    requirements = _require_object(manifest["requirements"], "manifest.requirements")
    _require_exact_keys(requirements, ("minimum_host_updater_version", "engine_schema", "minimum_installed_version",
                                       "minimum_installed_sequence", "maximum_installed_sequence",
                                       "minimum_free_bytes", "backup", "recovery_authorization"),
                        ("minimum_host_updater_version", "engine_schema", "minimum_installed_version",
                         "minimum_free_bytes", "backup", "recovery_authorization"),
                        "manifest.requirements", code="release.manifest.invalid")
    host_version = _text(requirements["minimum_host_updater_version"], "requirements.minimum_host_updater_version",
                         pattern=SAFE_VERSION, maximum=64)
    engine_schema = _integer(requirements["engine_schema"], "requirements.engine_schema", 1, 100)
    installed_version = _text(requirements["minimum_installed_version"], "requirements.minimum_installed_version",
                              pattern=SAFE_VERSION, maximum=64)
    minimum_sequence = requirements.get("minimum_installed_sequence")
    maximum_sequence = requirements.get("maximum_installed_sequence")
    if minimum_sequence is not None:
        minimum_sequence = _integer(minimum_sequence, "requirements.minimum_installed_sequence", 0, MAX_SEQUENCE)
    if maximum_sequence is not None:
        maximum_sequence = _integer(maximum_sequence, "requirements.maximum_installed_sequence", 1, MAX_SEQUENCE)
    if minimum_sequence is not None and maximum_sequence is not None and minimum_sequence > maximum_sequence:
        raise refuse("release.manifest.invalid", "installed sequence window is inverted")
    minimum_free = _integer(requirements["minimum_free_bytes"], "requirements.minimum_free_bytes", 0, 100 * 1024 ** 4)
    backup = _require_object(requirements["backup"], "requirements.backup")
    _require_exact_keys(backup, ("required", "max_age_hours", "require_restore_verification"),
                        ("required", "max_age_hours", "require_restore_verification"),
                        "requirements.backup", code="release.manifest.invalid")
    backup_required = _boolean(backup["required"], "requirements.backup.required")
    backup_age = _integer(backup["max_age_hours"], "requirements.backup.max_age_hours", 1, MAX_BACKUP_MAX_AGE_HOURS)
    restore_required = _boolean(backup["require_restore_verification"],
                                "requirements.backup.require_restore_verification")
    recovery = _require_object(requirements["recovery_authorization"], "requirements.recovery_authorization")
    _require_exact_keys(recovery, ("required", "max_age_hours"), ("required", "max_age_hours"),
                        "requirements.recovery_authorization", code="release.manifest.invalid")
    recovery_required = _boolean(recovery["required"], "requirements.recovery_authorization.required")
    recovery_age = _integer(recovery["max_age_hours"], "requirements.recovery_authorization.max_age_hours",
                            1, MAX_RECOVERY_MAX_AGE_HOURS)

    database = _require_object(manifest["database"], "manifest.database")
    _require_exact_keys(database, ("migration", "reversible", "requires_verified_backup", "target_schema_version",
                                   "minimum_source_schema_version"),
                        ("migration", "reversible", "requires_verified_backup", "target_schema_version"),
                        "manifest.database", code="release.manifest.invalid")
    if database["migration"] not in MIGRATION_MODES:
        raise refuse("release.manifest.invalid", "database migration mode is not supported")
    reversible = _boolean(database["reversible"], "database.reversible")
    requires_backup = _boolean(database["requires_verified_backup"], "database.requires_verified_backup")
    target_schema = _text(database["target_schema_version"], "database.target_schema_version",
                          pattern=SAFE_TOKEN, maximum=64)
    minimum_source_schema = database.get("minimum_source_schema_version")
    if minimum_source_schema is not None:
        minimum_source_schema = _text(minimum_source_schema, "database.minimum_source_schema_version",
                                      pattern=SAFE_TOKEN, maximum=64)

    # The engine, not the publisher, owns the minimum data protection of a
    # migration.  A signed manifest can never weaken these; a contradictory
    # manifest is refused outright instead of being silently upgraded.
    if database["migration"] == "supported":
        if not backup_required:
            raise refuse("release.manifest.invalid",
                         "a migrating release must require a verified backup")
        if not restore_required:
            raise refuse("release.manifest.invalid",
                         "a migrating release must require a verified restore rehearsal")
        if not requires_backup:
            raise refuse("release.manifest.invalid",
                         "a migrating release must require a verified backup")
        if not recovery_required:
            raise refuse("release.manifest.invalid",
                         "a migrating release must require a signed Owner recovery authorization")
        if reversible:
            raise refuse("release.manifest.invalid",
                         "database migrations are not assumed reversible")
        if backup_age > MAX_BACKUP_MAX_AGE_HOURS:
            raise refuse("release.manifest.invalid", "the backup age limit is outside the engine policy")
        if recovery_age > MAX_RECOVERY_MAX_AGE_HOURS:
            raise refuse("release.manifest.invalid",
                         "the recovery authorization age limit is outside the engine policy")

    image = _require_object(manifest["image"], "manifest.image")
    _require_exact_keys(image, ("tag", "archive", "sha256", "size_bytes", "config_digest", "labels", "runtime_id"),
                        ("tag", "archive", "sha256", "size_bytes", "config_digest", "labels"),
                        "manifest.image", code="release.manifest.invalid")
    if image["tag"] != IMAGE_TAG:
        raise refuse("release.manifest.invalid", "the image tag must remain the reviewed local tag")
    archive_name = _text(image["archive"], "image.archive", maximum=128)
    if archive_name != PurePosixPath(archive_name).name or not SAFE_ASSET.fullmatch(archive_name):
        raise refuse("release.manifest.invalid", "image archive name is unsafe")
    image_hash = _text(image["sha256"], "image.sha256", pattern=HEX64, maximum=64)
    image_size = _integer(image["size_bytes"], "image.size_bytes", MIN_ARCHIVE_BYTES, MAX_ARCHIVE_BYTES)
    config_digest = _text(image["config_digest"], "image.config_digest", pattern=SHA256_TAG, maximum=71)
    runtime_id = image.get("runtime_id", config_digest)
    runtime_id = _text(runtime_id, "image.runtime_id", pattern=SHA256_TAG, maximum=71)
    labels = _require_object(image["labels"], "image.labels")
    _require_exact_keys(labels, ("org.toefl-house.source-eol", "org.toefl-house.source-revision",
                                 "org.toefl-house.release-version"),
                        ("org.toefl-house.source-eol", "org.toefl-house.source-revision",
                         "org.toefl-house.release-version"), "image.labels", code="release.manifest.invalid")
    if (labels["org.toefl-house.source-eol"] != "lf-v1"
            or labels["org.toefl-house.source-revision"] != revision
            or labels["org.toefl-house.release-version"] != version):
        raise refuse("release.image.labels_mismatch", "image labels do not match the signed release identity")

    updater = _require_object(manifest["updater"], "manifest.updater")
    _require_exact_keys(updater, ("engine_schema", "strings_schema"), ("engine_schema", "strings_schema"),
                        "manifest.updater", code="release.manifest.invalid")
    _integer(updater["engine_schema"], "updater.engine_schema", 1, 100)
    _integer(updater["strings_schema"], "updater.strings_schema", 1, 100)

    signature = _require_object(manifest["signature"], "manifest.signature")
    _require_exact_keys(signature, ("key_id", "algorithm"), ("key_id", "algorithm"),
                        "manifest.signature", code="release.manifest.invalid")
    key_id = _text(signature["key_id"], "signature.key_id", pattern=KEY_ID, maximum=64)
    if signature["algorithm"] not in SIGNATURE_ALGORITHMS:
        raise refuse("release.manifest.invalid", "signature algorithm is not supported")

    legacy_bridge = None
    if "legacy_bridge" in manifest:
        bridge = _require_object(manifest["legacy_bridge"], "legacy_bridge")
        fields = ("source_version", "source_revision", "source_image_id", "source_sequence", "target_sequence")
        _require_exact_keys(bridge, fields + ("authorization_mode",), fields, "legacy_bridge", code="release.manifest.invalid")
        legacy_bridge = {
            "source_version": _text(bridge["source_version"], "bridge.source_version", pattern=SAFE_VERSION, maximum=64),
            "source_revision": _text(bridge["source_revision"], "bridge.source_revision", pattern=HEX40, maximum=40),
            "source_image_id": _text(bridge["source_image_id"], "bridge.source_image_id", pattern=SHA256_TAG, maximum=71),
            "source_sequence": _integer(bridge["source_sequence"], "bridge.source_sequence", 0, MAX_SEQUENCE),
            "target_sequence": _integer(bridge["target_sequence"], "bridge.target_sequence", 1, MAX_SEQUENCE),
        }
        mode = bridge.get("authorization_mode", OWNER_POLICY_MODE)
        if mode not in OWNER_POLICY_MODES:
            raise refuse("release.manifest.invalid", "legacy bridge authorization mode is unsupported")
        if (legacy_bridge["target_sequence"] != sequence
                or sequence <= legacy_bridge["source_sequence"]
                or (mode == OWNER_POLICY_MODE and (database["migration"] != "none" or not reversible))
                or (mode == OWNER_MIGRATION_MODE and (database["migration"] != "supported" or reversible))):
            raise refuse("release.manifest.invalid", "legacy bridge must be an increasing transition matching its signed migration policy")
        if "authorization_mode" in bridge:
            legacy_bridge["authorization_mode"] = mode
        if mode == OWNER_MIGRATION_MODE and minimum_source_schema != legacy_bridge["source_version"]:
            raise refuse("release.manifest.invalid", "Owner migration requires an explicit exact source schema")
        # A long-lived policy establishes the exact legacy identity mapping;
        # it is never the short-lived approval for an update attempt. Keep
        # these protections non-waivable even for a correctly signed manifest.
        if not (backup_required and restore_required and requires_backup and recovery_required):
            raise refuse("release.manifest.invalid",
                         "legacy Owner bridges must require a fresh verified backup, "
                         "restore evidence and a signed per-attempt Owner approval")
    host_service = _parse_host_service(manifest.get("host_service"))
    normalized = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "version": version,
        "release_sequence": sequence,
        "source_revision": revision,
        "channel": channel,
        "release_status": manifest["release_status"],
        "production_authorization": manifest["production_authorization"],
        "issued_utc": issued,
        "notes": notes,
        "requirements": {
            "minimum_host_updater_version": host_version,
            "engine_schema": engine_schema,
            "minimum_installed_version": installed_version,
            "minimum_installed_sequence": minimum_sequence,
            "maximum_installed_sequence": maximum_sequence,
            "minimum_free_bytes": minimum_free,
            "backup_required": backup_required,
            "backup_max_age_hours": backup_age,
            "restore_verification_required": restore_required,
            "recovery_required": recovery_required,
            "recovery_max_age_hours": recovery_age,
        },
        "database": {
            "migration": database["migration"],
            "reversible": reversible,
            "requires_verified_backup": requires_backup,
            "target_schema_version": target_schema,
            "minimum_source_schema_version": minimum_source_schema,
        },
        "image": {
            "tag": IMAGE_TAG,
            "archive": archive_name,
            "sha256": image_hash,
            "size_bytes": image_size,
            "config_digest": config_digest,
            "runtime_id": runtime_id,
            "labels": {key: labels[key] for key in sorted(labels)},
        },
        "updater": {"engine_schema": updater["engine_schema"], "strings_schema": updater["strings_schema"]},
        "signature": {"key_id": key_id, "algorithm": signature["algorithm"]},
        "raw_sha256": None,
    }
    if legacy_bridge is not None:
        normalized["legacy_bridge"] = legacy_bridge
    if host_service is not None:
        normalized["host_service"] = host_service
    return normalized


def _load_signature_envelope(path: Path, document_type: str, *, code: str, label: str = "release signature") -> dict:
    envelope = load_json_file(path, label)
    _require_exact_keys(envelope, ("schema_version", "document_type", "algorithm", "key_id", "signature_b64"),
                        ("schema_version", "document_type", "algorithm", "key_id", "signature_b64"),
                        "signature envelope", code=code)
    if envelope["schema_version"] != ENGINE_SCHEMA_VERSION or envelope["document_type"] != document_type:
        raise refuse(code, "signature envelope is not supported")
    if envelope["algorithm"] not in SIGNATURE_ALGORITHMS:
        raise refuse(code, "signature algorithm is not supported")
    key_id = _text(envelope["key_id"], "signature.key_id", pattern=KEY_ID, maximum=64)
    try:
        signature = base64.b64decode(_text(envelope["signature_b64"], "signature.signature_b64", maximum=2048),
                                     validate=True)
    except (ValueError, TypeError):
        raise refuse(code, "signature is not valid base64") from None
    return {"key_id": key_id, "algorithm": envelope["algorithm"], "signature": signature}


def verify_manifest_signature(manifest_path: Path, signature_path: Path, store: dict, *, now: datetime) -> dict:
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise refuse("release.manifest.missing", "the signed release manifest is missing")
    if signature_path.is_symlink() or not signature_path.is_file():
        raise refuse("release.signature.invalid", "the release signature document is missing")
    manifest = load_json_file(manifest_path, "release manifest")
    normalized = validate_manifest(manifest, now=now)
    envelope = _load_signature_envelope(signature_path, DOCUMENT_UPDATE_SIGNATURE,
                                        code="release.signature.invalid")
    if envelope["key_id"] != normalized["signature"]["key_id"]:
        raise refuse("release.signature.invalid", "signature key id does not match the signed manifest")
    if envelope["algorithm"] != normalized["signature"]["algorithm"]:
        raise refuse("release.signature.invalid", "signature algorithm does not match the signed manifest")
    key = select_key(store, normalized["signature"]["key_id"], "update-manifest", now=now)
    raw = manifest_path.read_bytes()
    if not rsa_pkcs1v15_sha256_verify(key["modulus"], key["exponent"], raw, envelope["signature"]):
        raise refuse("release.signature.invalid", "release manifest signature did not verify")
    normalized["raw_sha256"] = hashlib.sha256(raw).hexdigest()
    return normalized


# --------------------------------------------------------------------------
# Docker image archive identity (no Docker daemon required)
# --------------------------------------------------------------------------

def inspect_image_archive(path: Path, *, expected: Mapping[str, object] | None = None,
                          verify_layers: bool = True) -> dict:
    """Bind saved image bytes to their labels/config digest without Docker.

    Layer contents are verified by default: the config digest and labels
    alone cannot bind the layer bytes, so a tampered layer under a
    re-signed manifest must never pass. A caller must explicitly opt out
    with ``verify_layers=False``; no in-repo caller does.
    """
    if path.is_symlink() or not path.is_file():
        raise refuse("release.archive.missing", "the prebuilt image archive is missing")
    try:
        size = path.stat().st_size
    except OSError:
        raise refuse("release.archive.missing", "the prebuilt image archive is unreadable") from None
    if not MIN_ARCHIVE_BYTES <= size <= MAX_ARCHIVE_BYTES:
        raise refuse("release.archive.size_mismatch", "the image archive size is outside the supported range")
    digest = sha256_file(path)
    try:
        with tarfile.open(path, "r:*") as archive:
            members: dict[str, tarfile.TarInfo] = {}
            for member in archive:
                if member.name in members:
                    raise refuse("release.archive.identity_mismatch", "duplicate image archive member")
                members[member.name] = member

            def regular(name: str, limit: int = MAX_METADATA_BYTES) -> tarfile.TarInfo:
                if (not isinstance(name, str) or not name or "\\" in name
                        or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts):
                    raise refuse("release.archive.identity_mismatch", "unsafe image archive member path")
                member = members.get(name)
                if member is None or not member.isfile() or member.size > limit:
                    raise refuse("release.archive.identity_mismatch",
                                 "missing, linked or oversized image archive member")
                return member

            def read(name: str, limit: int = MAX_METADATA_BYTES) -> bytes:
                member = regular(name, limit)
                handle = archive.extractfile(member)
                if handle is None:
                    raise refuse("release.archive.identity_mismatch", "unreadable image archive member")
                with handle:
                    data = handle.read(limit + 1)
                if len(data) != member.size or len(data) > limit:
                    raise refuse("release.archive.identity_mismatch", "truncated image archive member")
                return data

            entry_manifest = json.loads(read("manifest.json").decode("utf-8"))
            if (not isinstance(entry_manifest, list) or len(entry_manifest) != 1
                    or not isinstance(entry_manifest[0], dict)):
                raise refuse("release.archive.identity_mismatch",
                             "the archive must describe exactly one image")
            entry = entry_manifest[0]
            if entry.get("RepoTags") != [IMAGE_TAG]:
                raise refuse("release.archive.identity_mismatch",
                             "the archive must carry only the reviewed image tag")
            config_name = entry.get("Config")
            if not isinstance(config_name, str):
                raise refuse("release.archive.identity_mismatch", "the archive image config is missing")
            config_bytes = read(config_name)
            config_hash = hashlib.sha256(config_bytes).hexdigest()
            if config_name not in (f"{config_hash}.json", f"blobs/sha256/{config_hash}"):
                raise refuse("release.archive.identity_mismatch",
                             "image config filename does not match its digest")
            config = json.loads(config_bytes.decode("utf-8"))
            if not isinstance(config, dict) or not isinstance(config.get("config"), dict):
                raise refuse("release.archive.identity_mismatch", "image config is malformed")
            labels = config["config"].get("Labels")
            if (not isinstance(labels, dict)
                    or not all(isinstance(key, str) and isinstance(value, str)
                               for key, value in labels.items())):
                raise refuse("release.archive.identity_mismatch", "image labels are malformed")
            layers = entry.get("Layers")
            rootfs = config.get("rootfs")
            if (not isinstance(layers, list) or not isinstance(rootfs, dict)
                    or rootfs.get("type") != "layers"
                    or not isinstance(rootfs.get("diff_ids"), list)
                    or len(rootfs["diff_ids"]) != len(layers)
                    or not all(isinstance(item, str) and SHA256_TAG.fullmatch(item)
                               for item in rootfs["diff_ids"])):
                raise refuse("release.archive.identity_mismatch", "image layer metadata is malformed")
            if verify_layers:
                for layer, expected_id in zip(layers, rootfs["diff_ids"]):
                    member = regular(layer, MAX_ARCHIVE_BYTES)
                    handle = archive.extractfile(member)
                    if handle is None:
                        raise refuse("release.archive.identity_mismatch", "unreadable image layer")
                    hasher = hashlib.sha256()
                    with handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            hasher.update(chunk)
                    if "sha256:" + hasher.hexdigest() != expected_id:
                        raise refuse("release.archive.identity_mismatch", "image layer content changed")
            runtime_id = "sha256:" + config_hash
            wanted_runtime = expected.get("runtime_id", runtime_id) if expected is not None else runtime_id
            if not isinstance(wanted_runtime, str) or not SHA256_TAG.fullmatch(wanted_runtime):
                raise refuse("release.archive.identity_mismatch", "signed runtime image identity is invalid")
            if wanted_runtime != runtime_id:
                # Containerd can expose the OCI manifest digest as Docker Id.
                # Bind that digest to this exact config and verified layer
                # graph; a caller-supplied second image ID is not sufficient.
                manifest_bytes = read("blobs/sha256/" + wanted_runtime.removeprefix("sha256:"))
                if "sha256:" + hashlib.sha256(manifest_bytes).hexdigest() != wanted_runtime:
                    raise refuse("release.archive.identity_mismatch", "OCI runtime manifest digest differs")
                oci = json.loads(manifest_bytes.decode("utf-8"))
                if (not isinstance(oci, dict) or oci.get("schemaVersion") != 2
                        or not isinstance(oci.get("config"), dict)
                        or oci["config"].get("digest") != "sha256:" + config_hash
                        or oci["config"].get("size") != len(config_bytes)
                        or not isinstance(oci.get("layers"), list) or len(oci["layers"]) != len(layers)):
                    raise refuse("release.archive.identity_mismatch", "OCI runtime manifest is not this image config")
                for descriptor, layer, diff_id in zip(oci["layers"], layers, rootfs["diff_ids"]):
                    if (not isinstance(descriptor, dict) or descriptor.get("digest") != diff_id
                            or descriptor.get("size") != regular(layer, MAX_ARCHIVE_BYTES).size):
                        raise refuse("release.archive.identity_mismatch", "OCI runtime layer graph differs")
                runtime_id = wanted_runtime
    except UpdateError:
        raise
    except (tarfile.TarError, UnicodeError, json.JSONDecodeError, OSError):
        raise refuse("release.archive.identity_mismatch",
                     "the image archive is not a valid Docker save archive") from None
    identity = {
        "config_digest": "sha256:" + config_hash,
        "labels": {key: labels[key] for key in sorted(labels)},
        "archive_sha256": digest,
        "size_bytes": size,
        "runtime_id": runtime_id,
        "rootfs_layers": list(rootfs["diff_ids"]),
    }
    if expected is not None:
        if identity["config_digest"] != expected["config_digest"]:
            raise refuse("release.archive.identity_mismatch",
                         "image config digest differs from the signed manifest")
        if identity["labels"] != dict(expected["labels"]):
            raise refuse("release.image.labels_mismatch", "image labels differ from the signed manifest")
        if digest != expected["sha256"]:
            raise refuse("release.archive.hash_mismatch", "the image archive failed its signed SHA-256 check")
        if size != expected["size_bytes"]:
            raise refuse("release.archive.size_mismatch",
                         "the image archive size differs from the signed manifest")
    return identity


# --------------------------------------------------------------------------
# Version and compatibility policy
# --------------------------------------------------------------------------

def release_sequence(version: str) -> int:
    """Return the date-derived build number for a plain numeric release.

    ``2026.11.01`` becomes ``2026110100``: one number that orders releases the
    same way their dates do.  The provider signs the same number in the release
    manifest, and the Windows updater derives the installed number from the
    image version label with this identical rule, so no extra local state is
    trusted.  Pre-release or ad-hoc versions have no sequence and therefore
    cannot take part in an update; they fail closed instead of guessing.
    """
    if not isinstance(version, str):
        raise refuse("compat.installed_version_unknown", "release version is not text")
    match = re.fullmatch(r"(\d{1,4})(?:\.(\d{1,2}))?(?:\.(\d{1,2}))?(?:\.(\d{1,2}))?", version)
    if not match:
        raise refuse("compat.installed_version_unknown",
                     "only a plain numeric release has an update sequence")
    numbers = [int(part) if part is not None else 0 for part in match.groups()]
    if numbers[0] < 1 or numbers[0] > 2147 or any(value > 99 for value in numbers[1:]):
        raise refuse("compat.installed_version_unknown",
                     "release version components are outside the supported range")
    value = numbers[0] * 1_000_000 + numbers[1] * 10_000 + numbers[2] * 100 + numbers[3]
    if not 1 <= value <= MAX_SEQUENCE:
        raise refuse("compat.installed_version_unknown", "release sequence is outside the supported range")
    return value


def version_key(version: str) -> tuple:
    """Order dotted numeric versions with an optional build suffix."""
    if not isinstance(version, str) or not SAFE_VERSION.fullmatch(version):
        raise refuse("compat.installed_version_unknown", "release version format is unsupported")
    match = re.fullmatch(r"[vV]?(\d+(?:\.\d+){0,3})(?:[-+]([A-Za-z0-9][A-Za-z0-9.-]*))?", version)
    if not match:
        raise refuse("compat.installed_version_unknown", "release version format is unsupported")
    numbers = tuple(int(part) for part in match.group(1).split("."))
    while len(numbers) < 4:
        numbers += (0,)
    suffix = match.group(2) or ""
    return numbers, (1, suffix) if suffix else (0, "")


def _block(code: str, detail: str = "") -> dict:
    if code not in MESSAGE_CODES:
        raise AssertionError(f"unknown update message code: {code}")
    return {"code": code, "detail": str(detail)[:400]}


def evaluate_compatibility(manifest: dict, installed: Mapping[str, object] | None,
                           host_updater_version: str, owner_policy: dict | None = None) -> list[dict]:
    blockers: list[dict] = []
    requirements = manifest["requirements"]
    try:
        if version_key(host_updater_version) < version_key(requirements["minimum_host_updater_version"]):
            blockers.append(_block("compat.host_updater_too_old",
                                   f"host updater {host_updater_version} is older than this release requires"))
    except UpdateError:
        blockers.append(_block("compat.host_updater_too_old", "this updater cannot verify its own version"))
    if requirements["engine_schema"] != ENGINE_SCHEMA_VERSION:
        blockers.append(_block("compat.engine_schema_unsupported",
                               "this release needs a different update engine"))
    if manifest["database"]["migration"] == "none" and not manifest["database"]["reversible"]:
        blockers.append(_block("compat.schema_unsupported", "release declares no migration path"))

    if installed is None:
        blockers.append(_block("preflight.not_installed", "no installed release identity was supplied"))
        return blockers
    installed = _require_object(installed, "installed")
    _require_exact_keys(installed, ("version", "release_sequence", "source_revision", "image_labels", "image_id"),
                        ("version", "release_sequence", "source_revision", "image_labels", "image_id"),
                        "installed", code="compat.installed_version_unknown")
    if manifest.get("legacy_bridge") is not None:
        # Only an independently verified, installation-bound local policy may
        # establish ordering for these exact historical nonnumeric labels.
        # The signed manifest alone does not create that authority.
        if owner_policy is None:
            return blockers + [_block("compat.installed_version_unknown", "legacy bridge needs its signed Owner policy")]
        bridge = manifest["legacy_bridge"]
        labels = installed.get("image_labels")
        if (installed.get("version") != bridge["source_version"]
                or installed.get("source_revision") != bridge["source_revision"]
                or installed.get("image_id") != bridge["source_image_id"]
                or (installed.get("release_sequence") is not None and
                    (not _is_int(installed.get("release_sequence")) or
                     installed.get("release_sequence") != bridge["source_sequence"]))
                or not isinstance(labels, Mapping)
                or labels.get("org.toefl-house.release-version") != bridge["source_version"]
                or labels.get("org.toefl-house.source-revision") != bridge["source_revision"]
                or labels.get("org.toefl-house.source-eol") != "lf-v1"):
            blockers.append(_block("compat.installed_version_unknown", "live source differs from the signed legacy transition"))
        if (requirements["minimum_installed_version"] != bridge["source_version"]
                or manifest["release_sequence"] <= bridge["source_sequence"]):
            blockers.append(_block("compat.downgrade", "legacy transition ordering is not established"))
        for field, lower in (("minimum_installed_sequence", True), ("maximum_installed_sequence", False)):
            limit = requirements[field]
            if limit is not None and ((bridge["source_sequence"] < limit) if lower else (bridge["source_sequence"] > limit)):
                blockers.append(_block("compat.sequence_gap", "legacy source is outside the signed sequence window"))
        if requirements["minimum_installed_version"] != owner_policy["transition"]["source_version"]:
            blockers.append(_block("compat.installed_too_old", "legacy source is outside its Owner policy"))
        if manifest["database"]["minimum_source_schema_version"] not in (None, bridge["source_version"]):
            blockers.append(_block("compat.schema_unsupported", "legacy schema is outside the signed source path"))
        return blockers
    try:
        installed_version = _text(installed["version"], "installed.version", pattern=SAFE_VERSION, maximum=64)
        installed_key = version_key(installed_version)
    except UpdateError:
        blockers.append(_block("compat.installed_version_unknown",
                               "the installed release version is not established"))
        return blockers
    if not isinstance(installed["image_id"], str) or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", installed["image_id"]):
        # Without a known image identity the updater cannot prove which build is
        # running, so it cannot prove a rollback would restore it either.
        blockers.append(_block("compat.installed_version_unknown",
                               "the installed image identity is not established"))
        return blockers
    labels = installed["image_labels"]
    if (not isinstance(labels, Mapping)
            or labels.get("org.toefl-house.release-version") != installed_version):
        blockers.append(_block("compat.installed_version_unknown",
                               "the installed image labels do not match the installed version"))
        return blockers
    sequence = installed["release_sequence"]
    if sequence is not None:
        try:
            sequence = _integer(sequence, "installed.release_sequence", 0, MAX_SEQUENCE)
        except UpdateError:
            blockers.append(_block("compat.installed_version_unknown",
                                   "the installed release sequence is invalid"))
            return blockers
    if sequence is None:
        # An unknown installed sequence cannot prove the candidate is newer, so
        # the update fails closed exactly like a downgrade attempt.
        blockers.append(_block("compat.downgrade",
                               "the installed release sequence is not established"))
    target_key = version_key(manifest["version"])
    target_sequence = manifest["release_sequence"]
    if target_key < installed_key:
        blockers.append(_block("compat.downgrade", "the candidate release is older than the installed release"))
    elif target_key == installed_key and (sequence is None or target_sequence <= sequence):
        blockers.append(_block("compat.downgrade", "the candidate release is already installed"))
    if target_sequence <= (sequence if isinstance(sequence, int) else 0):
        blockers.append(_block("compat.downgrade", "the candidate release sequence is not newer"))
    try:
        if installed_key < version_key(requirements["minimum_installed_version"]):
            blockers.append(_block("compat.installed_too_old",
                                   "the installed release is older than the supported upgrade path"))
    except UpdateError:
        blockers.append(_block("compat.installed_too_old", "the supported upgrade path could not be evaluated"))
    minimum_sequence = requirements["minimum_installed_sequence"]
    maximum_sequence = requirements["maximum_installed_sequence"]
    if isinstance(sequence, int):
        if minimum_sequence is not None and sequence < minimum_sequence:
            blockers.append(_block("compat.sequence_gap",
                                   f"installed sequence {sequence} is below the supported upgrade path"))
        if maximum_sequence is not None and sequence > maximum_sequence:
            blockers.append(_block("compat.installed_too_new",
                                   f"installed sequence {sequence} is newer than this release supports"))
    source_schema = manifest["database"]["minimum_source_schema_version"]
    if source_schema is not None and installed_version != source_schema:
        blockers.append(_block("compat.schema_unsupported",
                               "the installed schema does not match the supported migration source"))
    return blockers


# --------------------------------------------------------------------------
# Evidence: verified encrypted backup and signed recovery authorization
# --------------------------------------------------------------------------

def _parse_host_service(value: object) -> dict | None:
    if value is None:
        return None
    plan = _require_object(value, "host_service")
    fields = ("archive", "sha256", "size_bytes", "files")
    _require_exact_keys(plan, fields, fields, "host_service", code="release.manifest.invalid")
    if plan["archive"] != HOST_SERVICE_ARCHIVE:
        raise refuse("release.manifest.invalid", "host servicing archive name is not supported")
    digest = _text(plan["sha256"], "host_service.sha256", pattern=HEX64, maximum=64)
    size = _integer(plan["size_bytes"], "host_service.size_bytes", 1, MAX_HOST_SERVICE_BYTES)
    files = plan["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= len(HOST_SERVICE_PATHS):
        raise refuse("release.manifest.invalid", "host servicing file list is invalid")
    parsed = []
    seen = set()
    for entry in files:
        entry = _require_object(entry, "host servicing file")
        keys = ("path", "old_sha256", "new_sha256", "size_bytes")
        _require_exact_keys(entry, keys, keys, "host servicing file", code="release.manifest.invalid")
        path = entry["path"]
        if not isinstance(path, str) or path not in HOST_SERVICE_PATHS or path in seen:
            raise refuse("release.manifest.invalid", "host servicing path is unsupported or duplicated")
        seen.add(path)
        old = entry["old_sha256"]
        if old is not None:
            old = _text(old, "host old hash", pattern=HEX64, maximum=64)
        parsed.append({"path": path, "old_sha256": old,
                       "new_sha256": _text(entry["new_sha256"], "host new hash", pattern=HEX64, maximum=64),
                       "size_bytes": _integer(entry["size_bytes"], "host file size", 1, MAX_HOST_SERVICE_BYTES)})
    if sum(entry["size_bytes"] for entry in parsed) > MAX_HOST_SERVICE_BYTES:
        raise refuse("release.manifest.invalid", "host servicing expanded code exceeds its fixed budget")
    return {"archive": HOST_SERVICE_ARCHIVE, "sha256": digest, "size_bytes": size, "files": parsed}


def _unlinked_product_path(root: Path, relative: object, label: str) -> Path:
    resolved = resolve_inside(root, relative, label)
    raw = root / str(relative)
    for path in (raw, *raw.parents):
        if path.is_symlink():
            raise refuse("apply.evidence_mismatch", f"{label} contains a symbolic link")
        if path == root:
            break
    return resolved


def _validate_host_service_archive(product_root: Path, manifest: dict,
                                   manifest_path: Path | None = None, *,
                                   require_archive: bool = True) -> dict | None:
    """Verify the bounded code ZIP and exact pre-update files without writing."""
    plan = manifest.get("host_service")
    if plan is None:
        return None
    if manifest_path is None:
        raise refuse("release.manifest.invalid", "host servicing needs the signed manifest location")
    relative = (manifest_path.parent / plan["archive"]).relative_to(product_root.resolve()).as_posix()
    archive = _unlinked_product_path(product_root, relative, "host servicing archive")
    details = {"plan_sha256": hashlib.sha256(canonical_manifest_bytes(plan)).hexdigest(),
               "archive_sha256": plan["sha256"]}
    for entry in plan["files"]:
        path = _unlinked_product_path(product_root, entry["path"], "host servicing path")
        actual = sha256_file(path) if path.is_file() else None
        if path.exists() and not path.is_file():
            raise refuse("release.archive.identity_mismatch", "host servicing source is not a regular file")
        if actual != entry["old_sha256"]:
            raise refuse("apply.evidence_mismatch", "host code changed before servicing authorization")
    if not archive.exists() and not require_archive:
        # Manifest phase binds the signed plan and old source files before
        # downloading. Authorize/recheck/apply must inspect the actual ZIP.
        return details
    if (not archive.is_file() or archive.stat().st_size != plan["size_bytes"]
            or sha256_file(archive) != plan["sha256"]):
        raise refuse("release.archive.hash_mismatch", "host servicing archive differs from the signed manifest")
    entries = {entry["path"]: entry for entry in plan["files"]}
    try:
        with zipfile.ZipFile(archive) as z:
            items = z.infolist()
            if len(items) != len(entries) or len({i.filename for i in items}) != len(items):
                raise refuse("release.archive.identity_mismatch", "host servicing archive file set differs")
            for item in items:
                entry = entries.get(item.filename)
                if (entry is None or item.is_dir() or ((item.external_attr >> 16) & 0o170000) not in (0, 0o100000)
                        or item.file_size != entry["size_bytes"]):
                    raise refuse("release.archive.identity_mismatch", "host servicing archive contains an unsafe entry")
                with z.open(item) as handle:
                    h = hashlib.sha256()
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        h.update(chunk)
                if h.hexdigest() != entry["new_sha256"]:
                    raise refuse("release.archive.hash_mismatch", "host servicing code hash differs")
    except (OSError, zipfile.BadZipFile, RuntimeError):
        raise refuse("release.archive.identity_mismatch", "host servicing archive is unreadable") from None
    return details


def _load_activate_module():
    """Import the product's existing guarded activation receipt validator.

    ``product/activate.py`` owns the single native-backup receipt contract.
    Reusing it makes update preconditions identical to activation instead of
    introducing a second, drifting receipt schema.
    """
    product_dir = Path(__file__).resolve().parent
    if str(product_dir) not in sys.path:
        sys.path.insert(0, str(product_dir))
    import activate  # deliberate late import; activate.py imports only stdlib
    return activate


def validate_backup_receipt(path: Path, *, site: str, backup_dir: Path,
                            product_root: Path, now: datetime,
                            max_age_hours: int) -> dict:
    activate = _load_activate_module()
    from native_gpg import (ReceiptAuthenticationError,
                            read_backup_secret_from_site_config)
    try:
        backup_secret = read_backup_secret_from_site_config(
            product_root / "data" / "sites" / site / "site_config.json")
    except ReceiptAuthenticationError:
        raise refuse("preflight.backup.receipt_invalid",
                     "the site backup key is unavailable to authenticate the backup receipt") from None
    try:
        receipt = activate.read_backup_receipt(path)
    except activate.Refused as error:
        raise refuse("preflight.backup.receipt_unreadable", str(error)) from None
    if receipt is None:
        raise refuse("preflight.backup.receipt_missing",
                     "no verified encrypted backup receipt exists for this site")
    try:
        activate.validate_backup_receipt_for_update(
            site, receipt, now.timestamp(), backup_dir, backup_secret)
    except activate.Refused as error:
        message = str(error)
        if "last 24 hours" in message or "age" in message or "future" in message:
            raise refuse("preflight.backup.stale", message) from None
        if "artifact" in message:
            raise refuse("preflight.backup.artifact_invalid", message) from None
        raise refuse("preflight.backup.receipt_invalid", message) from None
    created = activate._parse_utc(receipt.get("created_utc"))
    age_hours = (now - created).total_seconds() / 3600
    if age_hours > max_age_hours:
        raise refuse("preflight.backup.stale",
                     f"the verified backup is older than the release allows ({max_age_hours}h)")
    return {"receipt": receipt, "sha256": sha256_file(path), "age_hours": age_hours}


def _recovery_consumed_marker(state_dir: Path | None, request_id: str) -> Path | None:
    """Durable single-use marker for a recovery request, or ``None``.

    Anti-replay only holds when the caller supplies the durable engine state
    folder (the normal customer path, via ``--state-dir``).  Without it the
    check is skipped and the transaction single-use marker remains the only
    replay protection; callers must not present a stateless validation as
    replay proof.
    """
    if state_dir is None:
        return None
    folder = Path(state_dir) / RECOVERY_CONSUMED_DIR
    if folder.is_symlink():
        raise refuse("preflight.recovery.request_replayed",
                     "the recovery request store is unsafe")
    return folder / (request_id + ".json")


def validate_recovery_authorization(path: Path, signature_path: Path, store: dict, *, site: str,
                                    receipt_sha256: str, now: datetime, max_age_hours: int,
                                    signature_path_2: Path | None = None,
                                    state_dir: Path | None = None,
                                    internal_installation: dict | None = None) -> dict:
    """Validate a two-person recovery authorization, before any mutation.

    Schema 1 documents are refused outright: they carried one signature over
    two literal role strings, so they cannot prove two independent people
    approved.  Schema 2 binds, in one document signed by both approvers:

    * ``request_id`` — a single-use identifier, consumed at apply time;
    * ``operation`` / ``scope`` / ``site`` — exactly ``site-update`` here;
    * ``backup_receipt_sha256`` — the verified backup receipt;
    * ``approvals`` — exactly two entries, one Course Owner and one General
      Manager or designated recovery authority, with distinct identities,
      distinct roles, distinct trusted key ids and distinct RSA public keys;
    * two detached RSA signatures over the identical document bytes, each by
      a trust-store key whose stored approver identity and role match the
      approval entry for that key.  A key without an approver binding, a
      duplicate identity or key, a self-approval (the same person twice), a
      swapped signature, an altered document, an expired window or a replayed
      request id is refused before any migration, restore or data mutation.
    """
    document, raw = _read_json_file(path, "recovery authorization")
    fields = (
        "schema_version", "document_type", "site", "scope", "operation", "request_id",
        "issued_utc", "expires_utc", "owner_key_custody_verified",
        "rehearsal_restore_verified", "backup_receipt_sha256", "approvals",
    )
    operation = "site-update"
    document_type = DOCUMENT_RECOVERY
    if internal_installation is not None:
        operation = "internal-activation"
        document_type = "toefl-house-erp-internal-activation"
        fields += ("installation", "windows_host_acceptance_verified")
    _require_exact_keys(document, fields, fields, "recovery authorization",
                        code="preflight.recovery.authorization_invalid")
    if (document["schema_version"] != RECOVERY_AUTHORIZATION_SCHEMA_VERSION
            or document["document_type"] != document_type):
        raise refuse("preflight.recovery.authorization_invalid",
                     "single-signature recovery authorization is superseded; "
                     "a two-person recovery authorization is required")
    if document["site"] != site or document["scope"] != operation \
            or document["operation"] != operation:
        raise refuse("preflight.recovery.binding_mismatch",
                     "recovery authorization is for another site, scope or operation")
    if internal_installation is not None and document["installation"] != internal_installation:
        raise refuse("preflight.recovery.binding_mismatch",
                     "internal authorization is for a different installation or package")
    if internal_installation is not None and document["windows_host_acceptance_verified"] is not True:
        raise refuse("preflight.recovery.rehearsal_unverified",
                     "clean Windows host acceptance is not verified")
    request_id = document["request_id"]
    if not isinstance(request_id, str) or not RECOVERY_REQUEST_ID.fullmatch(request_id):
        raise refuse("preflight.recovery.approval_invalid",
                     "recovery request identifier is malformed")
    if not _boolean(document["owner_key_custody_verified"], "recovery.owner_key_custody_verified"):
        raise refuse("preflight.recovery.key_custody_unverified",
                     "Owner encryption-key custody is not verified")
    if not _boolean(document["rehearsal_restore_verified"], "recovery.rehearsal_restore_verified"):
        raise refuse("preflight.recovery.rehearsal_unverified", "a rehearsal restore is not verified")
    if document["backup_receipt_sha256"] != receipt_sha256:
        raise refuse("preflight.recovery.binding_mismatch",
                     "recovery authorization is bound to a different backup")
    issued = parse_utc(document["issued_utc"], "recovery.issued_utc")
    expires = parse_utc(document["expires_utc"], "recovery.expires_utc")
    if issued > now + timedelta(minutes=10):
        raise refuse("preflight.recovery.authorization_invalid",
                     "recovery authorization is dated in the future")
    if expires <= issued:
        raise refuse("preflight.recovery.authorization_invalid",
                     "recovery authorization validity window is inverted")
    if expires <= now:
        raise refuse("preflight.recovery.authorization_expired", "recovery authorization has expired")
    if (now - issued) > timedelta(hours=max_age_hours):
        raise refuse("preflight.recovery.authorization_expired",
                     "recovery authorization is too old for this release")
    approvals = document["approvals"]
    if not isinstance(approvals, list) or len(approvals) != 2:
        raise refuse("preflight.recovery.approval_invalid",
                     "recovery requires exactly two approvers")
    parsed_approvals = []
    for entry in approvals:
        entry = _require_object(entry, "recovery approval")
        _require_exact_keys(entry, ("approver_identity", "approver_role", "key_id"),
                            ("approver_identity", "approver_role", "key_id"),
                            "recovery approval", code="preflight.recovery.approval_invalid")
        identity = _text(entry["approver_identity"], "recovery.approver_identity", maximum=140)
        role = entry["approver_role"]
        key_id = _text(entry["key_id"], "recovery.approver_key_id", pattern=KEY_ID, maximum=64)
        if role not in RECOVERY_APPROVER_ROLES:
            raise refuse("preflight.recovery.approval_invalid",
                         "recovery approver role is not supported")
        parsed_approvals.append({"approver_identity": identity, "approver_role": role,
                                 "key_id": key_id})
    identities = [entry["approver_identity"].lower() for entry in parsed_approvals]
    if len(set(identities)) != 2 or len({entry["key_id"] for entry in parsed_approvals}) != 2:
        raise refuse("preflight.recovery.approval_invalid",
                     "recovery approvers must be two distinct people with distinct keys")
    roles = {entry["approver_role"] for entry in parsed_approvals}
    if roles != {"course-owner"} | (roles & {"general-manager", "recovery-authority"}) \
            or "course-owner" not in roles or len(roles) != 2:
        raise refuse("preflight.recovery.approval_invalid",
                     "recovery requires one Course Owner and one independent "
                     "General Manager or designated recovery authority")
    if signature_path_2 is None:
        raise refuse("preflight.recovery.approval_missing",
                     "the second recovery approval signature is missing")
    envelopes = []
    for signature_file in (signature_path, signature_path_2):
        envelope = _load_signature_envelope(signature_file, DOCUMENT_RECOVERY_SIGNATURE,
                                            code="preflight.recovery.authorization_invalid",
                                            label="recovery signature")
        envelopes.append(envelope)
    if envelopes[0]["key_id"] == envelopes[1]["key_id"]:
        raise refuse("preflight.recovery.approval_invalid",
                     "both recovery approvals must be signed by distinct keys")
    approval_by_key = {entry["key_id"]: entry for entry in parsed_approvals}
    verified_moduli = set()
    for envelope in envelopes:
        # Purpose is checked before any approval-name comparison, so a
        # manifest-only key still fails with trust.key_unknown, as before.
        purpose = "recovery-authorization" if internal_installation is None else operation
        key = select_key(store, envelope["key_id"], purpose, now=now)
        if key["modulus"] in verified_moduli:
            raise refuse("preflight.recovery.approval_invalid",
                         "both recovery approvals require distinct RSA public keys")
        verified_moduli.add(key["modulus"])
        approval = approval_by_key.get(envelope["key_id"])
        if approval is None:
            raise refuse("preflight.recovery.approval_invalid",
                         "a recovery signature key is not one of the named approvers")
        if key.get("approver_identity") is None or key.get("approver_role") is None:
            raise refuse("preflight.recovery.approval_invalid",
                         "a recovery signing key is not bound to an approver identity")
        if (key["approver_identity"] != approval["approver_identity"]
                or key["approver_role"] != approval["approver_role"]):
            raise refuse("preflight.recovery.approval_invalid",
                         "a recovery signature key does not match its named approver")
        if not rsa_pkcs1v15_sha256_verify(key["modulus"], key["exponent"], raw,
                                          envelope["signature"]):
            raise refuse("preflight.recovery.authorization_invalid",
                         "recovery authorization signature did not verify")
    marker = _recovery_consumed_marker(state_dir, request_id)
    if marker is not None and marker.is_file():
        raise refuse("preflight.recovery.request_replayed",
                     "this recovery request was already used")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "expires_utc": expires.isoformat(),
            "request_id": request_id, "approvals": parsed_approvals}


# --------------------------------------------------------------------------
# Preflight decision
# --------------------------------------------------------------------------

def _signed_owner_document(path: Path, signature_path: Path, store: dict, *,
                           document_type: str, purpose: str, now: datetime) -> tuple[dict, bytes, dict]:
    document, raw = _read_json_file(path, "recovery authorization")
    envelope = _load_signature_envelope(signature_path, document_type + "-signature",
                                        code="preflight.recovery.authorization_invalid",
                                        label="recovery signature")
    if envelope["key_id"] != document.get("key_id"):
        raise refuse("preflight.recovery.authorization_invalid", "Owner document signer differs from its key binding")
    key = select_key(store, envelope["key_id"], purpose, now=now)
    if not rsa_pkcs1v15_sha256_verify(key["modulus"], key["exponent"], raw, envelope["signature"]):
        raise refuse("preflight.recovery.authorization_invalid", "Owner document signature did not verify")
    return document, raw, key


def validate_owner_update_policy(product_root: Path, store: dict, manifest: dict, *,
                                 installed: Mapping[str, object], host_identity: dict,
                                 now: datetime) -> dict:
    """Authenticate a separately enrolled, exact one-Owner legacy transition.

    This never upgrades or excuses the existing two-person recovery format.
    It needs a new signed policy and the real explicit decision record on disk.
    """
    path = _unlinked_product_path(product_root, OWNER_POLICY_PATH, "Owner policy")
    signature_path = _unlinked_product_path(product_root, OWNER_POLICY_SIGNATURE_PATH, "Owner policy signature")
    doc, raw, key = _signed_owner_document(path, signature_path, store,
                                          document_type=DOCUMENT_OWNER_POLICY,
                                          purpose="update-policy", now=now)
    fields = ("schema_version", "document_type", "product", "site", "mode", "policy_id", "key_id",
              "owner_identity", "owner_role", "owner_windows_sid", "publisher_thumbprint",
              "issued_utc", "expires_utc", "approval_record_sha256", "installation", "transition")
    _require_exact_keys(doc, fields, fields, "Owner policy", code="preflight.recovery.authorization_invalid")
    if (not _is_int(doc["schema_version"]) or doc["schema_version"] != 1 or doc["document_type"] != DOCUMENT_OWNER_POLICY
            or doc["product"] != PRODUCT or doc["site"] != SITE_NAME or doc["mode"] not in OWNER_POLICY_MODES):
        raise refuse("preflight.recovery.authorization_invalid", "Owner policy header is unsupported")
    _text(doc["policy_id"], "Owner policy id", pattern=RECOVERY_REQUEST_ID, maximum=32)
    _text(doc["owner_identity"], "Owner identity", maximum=140)
    _text(doc["owner_windows_sid"], "Owner Windows SID", pattern=WINDOWS_SID, maximum=184)
    _text(doc["publisher_thumbprint"], "Owner publisher", pattern=PUBLISHER_THUMBPRINT, maximum=40)
    if (doc["key_id"] != manifest["signature"]["key_id"] or doc["owner_role"] != "course-owner"
            or key.get("approver_role") != "course-owner"
            or key.get("approver_identity") != doc["owner_identity"]
            or key.get("approver_windows_sid") != doc["owner_windows_sid"]
            or key.get("publisher_thumbprint") != doc["publisher_thumbprint"]):
        raise refuse("preflight.recovery.approval_invalid", "Owner policy does not match the enrolled Owner and publisher")
    # One existing key is enrolled for these distinct, explicit purposes. A
    # factory-only or manifest-only key cannot acquire either authority here.
    select_key(store, doc["key_id"], "owner-update-authorization", now=now)
    select_key(store, doc["key_id"], "update-manifest", now=now)
    issued = parse_utc(doc["issued_utc"], "Owner policy issued")
    expires = parse_utc(doc["expires_utc"], "Owner policy expires")
    if (issued > now + timedelta(minutes=10) or expires <= issued
            or expires - issued > timedelta(days=31)):
        raise refuse("preflight.recovery.authorization_invalid", "Owner policy validity is unsupported")
    if expires <= now:
        raise refuse("preflight.recovery.authorization_expired", "Owner policy expired")
    decision_path = _unlinked_product_path(product_root, OWNER_POLICY_DECISION_PATH, "Owner decision")
    decision, decision_raw = _read_json_file(decision_path, "recovery authorization")
    decision_hash = _text(doc["approval_record_sha256"], "Owner decision hash", pattern=HEX64, maximum=64)
    if (hashlib.sha256(decision_raw).hexdigest() != decision_hash
            or decision.get("status") != "EXPLICIT_OWNER_POLICY_CHANGE_APPROVED"
            or decision.get("owner_email") != doc["owner_identity"]
            or decision.get("windows_sid") != doc["owner_windows_sid"]
            or decision.get("existing_recovery_key_must_be_preserved") is not True):
        raise refuse("preflight.recovery.binding_mismatch", "actual Owner policy decision is missing or differs")
    install = _require_object(doc["installation"], "Owner installation")
    hashes = ("storage_sha256", "credentials_sha256", "site_config_sha256")
    _require_exact_keys(install, hashes, hashes, "Owner installation", code="preflight.recovery.binding_mismatch")
    for name in hashes:
        _text(install[name], "Owner installation hash", pattern=HEX64, maximum=64)
    if install != host_identity:
        raise refuse("preflight.recovery.binding_mismatch", "Owner policy belongs to a different live installation")
    trans = _require_object(doc["transition"], "Owner transition")
    transition_fields = ("source_version", "source_revision", "source_image_id", "source_sequence",
                         "target_version", "target_revision", "target_image_config_digest", "target_image_id",
                         "target_archive_sha256", "target_sequence")
    _require_exact_keys(trans, transition_fields, transition_fields, "Owner transition",
                        code="preflight.recovery.binding_mismatch")
    _integer(trans["source_sequence"], "Owner source sequence", 0, MAX_SEQUENCE)
    _integer(trans["target_sequence"], "Owner target sequence", 1, MAX_SEQUENCE)
    bridge = manifest.get("legacy_bridge")
    if bridge is None or doc["mode"] != bridge.get("authorization_mode", OWNER_POLICY_MODE):
        raise refuse("preflight.recovery.binding_mismatch", "Owner policy does not match the signed transition mode")
    if doc["mode"] == OWNER_MIGRATION_MODE:
        if (decision.get("software_update_scope") != OWNER_MIGRATION_MODE
                or manifest["database"]["migration"] != "supported"
                or manifest["database"]["reversible"]
                or manifest["database"]["minimum_source_schema_version"] != bridge["source_version"]):
            raise refuse("preflight.recovery.binding_mismatch", "explicit Owner migration decision and exact source schema required")
    elif manifest["database"]["migration"] != "none" or not manifest["database"]["reversible"]:
        raise refuse("preflight.recovery.binding_mismatch", "Owner policy is limited to its nonmigrating reversible bridge")
    wanted = {**{k: v for k, v in bridge.items() if k != "authorization_mode"},
              "target_version": manifest["version"], "target_revision": manifest["source_revision"],
              "target_image_config_digest": manifest["image"]["config_digest"],
              "target_image_id": manifest["image"].get("runtime_id", manifest["image"]["config_digest"]),
              "target_archive_sha256": manifest["image"]["sha256"]}
    if (trans != wanted or installed.get("version") != trans["source_version"]
            or installed.get("source_revision") != trans["source_revision"]
            or installed.get("image_id") != trans["source_image_id"]
            or installed.get("release_sequence") not in (None, trans["source_sequence"])):
        raise refuse("preflight.recovery.binding_mismatch", "Owner policy does not bind this exact source and target")
    return {**doc, "sha256": hashlib.sha256(raw).hexdigest(),
            "signature_sha256": sha256_file(signature_path)}


def validate_owner_update_approval(path: Path, signature_path: Path, store: dict, *,
                                   policy: dict, manifest: dict, product_root: Path,
                                   receipt_sha256: str, now: datetime,
                                   state_dir: Path | None = None) -> dict:
    doc, raw, key = _signed_owner_document(path, signature_path, store,
                                          document_type=DOCUMENT_OWNER_APPROVAL,
                                          purpose="owner-update-authorization", now=now)
    fields = ("schema_version", "document_type", "product", "site", "operation", "scope",
              "policy_id", "policy_sha256", "request_id", "key_id", "owner_identity", "owner_role",
              "owner_windows_sid", "issued_utc", "expires_utc", "manifest_sha256", "backup_receipt_sha256",
              "existing_recovery_key_access_verified", "separate_key_custody_verified", "restore_rehearsal")
    _require_exact_keys(doc, fields, fields, "Owner approval", code="preflight.recovery.authorization_invalid")
    if (not _is_int(doc["schema_version"]) or doc["schema_version"] != 1 or doc["document_type"] != DOCUMENT_OWNER_APPROVAL
            or doc["product"] != PRODUCT or doc["site"] != SITE_NAME or doc["operation"] != "site-update"
            or doc["scope"] != ("exact-owner-migration-update" if policy["mode"] == OWNER_MIGRATION_MODE
                                else "exact-legacy-nonmigrating-update")):
        raise refuse("preflight.recovery.authorization_invalid", "Owner approval header is unsupported")
    for name in ("policy_id", "key_id", "owner_identity", "owner_role", "owner_windows_sid"):
        if doc[name] != policy[name]:
            raise refuse("preflight.recovery.binding_mismatch", "Owner approval differs from its signed policy")
    if (key.get("approver_identity") != doc["owner_identity"] or key.get("approver_role") != "course-owner"
            or key.get("approver_windows_sid") != doc["owner_windows_sid"]
            or doc["policy_sha256"] != policy["sha256"]
            or doc["manifest_sha256"] != manifest["raw_sha256"]
            or doc["backup_receipt_sha256"] != receipt_sha256):
        raise refuse("preflight.recovery.binding_mismatch", "Owner approval is bound to different release or backup evidence")
    request_id = _text(doc["request_id"], "Owner request id", pattern=RECOVERY_REQUEST_ID, maximum=32)
    issued = parse_utc(doc["issued_utc"], "Owner approval issued")
    expires = parse_utc(doc["expires_utc"], "Owner approval expires")
    if issued > now + timedelta(minutes=10) or expires <= issued or expires - issued > timedelta(minutes=30):
        raise refuse("preflight.recovery.authorization_invalid", "Owner approval validity is unsupported")
    if expires <= now:
        raise refuse("preflight.recovery.authorization_expired", "Owner approval expired")
    if (issued < parse_utc(policy["issued_utc"], "Owner policy issued")
            or expires > parse_utc(policy["expires_utc"], "Owner policy expires")):
        raise refuse("preflight.recovery.authorization_invalid", "Owner approval is outside its policy validity")
    if doc["existing_recovery_key_access_verified"] is not True:
        raise refuse("preflight.recovery.key_custody_unverified", "existing recovery key access was not verified")
    custody = _boolean(doc["separate_key_custody_verified"], "separate key custody")
    if policy["mode"] == OWNER_MIGRATION_MODE and not custody:
        raise refuse("preflight.recovery.key_custody_unverified", "migration requires verified separate recovery key custody")
    restore = _require_object(doc["restore_rehearsal"], "prior restore")
    restore_fields = ("report", "report_sha256", "backup_set", "verified_utc", "source_revision", "source_image_id", "verified")
    _require_exact_keys(restore, restore_fields, restore_fields, "prior restore",
                        code="preflight.recovery.rehearsal_unverified")
    if (restore["verified"] is not True or restore["source_revision"] != policy["transition"]["source_revision"]
            or restore["source_image_id"] != policy["transition"]["source_image_id"]):
        raise refuse("preflight.recovery.rehearsal_unverified", "prior restore does not prove this unchanged source")
    verified_at = parse_utc(restore["verified_utc"], "prior restore date")
    if verified_at > issued or verified_at > now:
        raise refuse("preflight.recovery.rehearsal_unverified", "prior restore date is after Owner approval")
    if now - verified_at > timedelta(hours=MAX_RECOVERY_MAX_AGE_HOURS):
        raise refuse("preflight.recovery.rehearsal_unverified", "prior restore evidence is too old for this update")
    _text(restore["backup_set"], "prior restored set", maximum=180)
    report_path = _unlinked_product_path(product_root, restore["report"], "prior restore report")
    report, report_raw = _read_json_file(report_path, "recovery authorization")
    expected_report = {name: restore[name] for name in ("backup_set", "verified_utc", "source_revision", "source_image_id")}
    if (hashlib.sha256(report_raw).hexdigest() != restore["report_sha256"]
            or report.get("status") != "PASS" or report.get("verified") is not True
            or any(report.get(name) != value for name, value in expected_report.items())):
        raise refuse("preflight.recovery.rehearsal_unverified", "prior restore report is missing or changed")
    marker = _recovery_consumed_marker(state_dir, request_id)
    if marker is not None and marker.exists():
        raise refuse("preflight.recovery.request_replayed", "this Owner update approval was already used")
    return {"sha256": hashlib.sha256(raw).hexdigest(), "signature_sha256": sha256_file(signature_path),
            "request_id": request_id, "authorization_mode": policy["mode"],
            "policy_sha256": policy["sha256"], "policy_signature_sha256": policy["signature_sha256"],
            "restore_evidence_sha256": restore["report_sha256"], "separate_key_custody_verified": custody,
            "approvals": [{"approver_identity": doc["owner_identity"], "approver_role": "course-owner", "key_id": doc["key_id"]}]}


def _host_facts(request: Mapping[str, object]) -> dict:
    facts = _require_object(request.get("host"), "host facts")
    _require_exact_keys(facts, ("disk_free_bytes", "volume_present", "volume_verified", "services",
                                "image_present", "image_id", "image_labels", "site_credentials_present",
                                "site_config_present"),
                        ("disk_free_bytes", "volume_present", "volume_verified", "services",
                         "image_present", "image_id", "image_labels", "site_credentials_present",
                         "site_config_present"), "host facts")
    disk = _integer(facts["disk_free_bytes"], "host.disk_free_bytes", 0, 1024 ** 5)
    services = _require_object(facts["services"], "host.services")
    _require_exact_keys(services, ("db", "redis_cache", "redis_queue", "web"),
                        ("db", "redis_cache", "redis_queue", "web"), "host.services")
    for name, value in services.items():
        if value not in (True, False, None):
            raise refuse("engine.request_invalid", f"host.services.{name} must be boolean or null")
    labels = facts["image_labels"]
    if labels is not None:
        labels = _require_object(labels, "host.image_labels")
        if not all(isinstance(key, str) and isinstance(value, str) for key, value in labels.items()):
            raise refuse("engine.request_invalid", "host.image_labels must be a string mapping")
    return {
        "disk_free_bytes": disk,
        "volume_present": _boolean(facts["volume_present"], "host.volume_present"),
        "volume_verified": _boolean(facts["volume_verified"], "host.volume_verified"),
        "services": dict(services),
        "image_present": _boolean(facts["image_present"], "host.image_present"),
        "image_id": _text(facts["image_id"], "host.image_id", maximum=80, allow_empty=True),
        "image_labels": labels,
        "site_credentials_present": _boolean(facts["site_credentials_present"], "host.site_credentials_present"),
        "site_config_present": _boolean(facts["site_config_present"], "host.site_config_present"),
    }


def _observe_host() -> dict:
    try:
        return update_host.observe()
    except update_host.ObservationError:
        raise refuse("preflight.host.unavailable", "the trusted live host observer is unavailable") from None


def _live_identity(request: Mapping[str, object], manifest: dict, *,
                   transaction: dict | None = None) -> dict:
    """Read a privileged local broker, never caller-carried host snapshots.

    The broker can only inspect fixed Docker objects and installation files.
    It cannot accept an API path or perform a Docker mutation. Its Unix peer
    credentials authenticate root; the migrating frappe process cannot read
    the raw Docker socket or impersonate that peer.
    """
    observation = _observe_host()
    if observation.get("schema_version") != 1:
        raise refuse("preflight.host.unavailable", "unsupported live host observation")
    facts = _host_facts({"host": observation.get("facts")})
    installed = request.get("installed") if transaction is None else transaction["installed"]
    if (not isinstance(installed, dict) or facts["image_id"] != installed.get("image_id")
            or facts["image_labels"] != installed.get("image_labels")):
        raise refuse("apply.installed_mismatch", "the actual installed container image changed")
    identity = observation.get("identity")
    fields = {"storage_sha256", "credentials_sha256", "site_config_sha256"}
    if (not isinstance(identity, dict) or set(identity) != fields
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                   for value in identity.values())):
        raise refuse("preflight.host.unavailable", "live installation identity is incomplete")
    required_free = max(manifest["requirements"]["minimum_free_bytes"], MIN_FREE_BYTES_FLOOR)
    if (facts["disk_free_bytes"] < required_free or not facts["volume_present"]
            or not facts["volume_verified"] or not facts["site_credentials_present"]
            or not facts["site_config_present"] or not facts["image_present"]):
        raise refuse("apply.host_unsafe", "the actual installation is no longer safe to update")
    states = observation.get("states")
    expected = {key: "running" for key in update_host.CONTAINERS}
    if transaction is not None:
        expected.update({key: "exited" for key in ("web", "worker", "scheduler", "socketio")})
    if states != expected:
        raise refuse("apply.host_unsafe", "actual service states do not match the update phase")
    journal = observation.get("journal")
    if not isinstance(journal, dict):
        raise refuse("apply.journal_unsafe", "the actual update journal is unavailable")
    if transaction is None:
        if journal.get("phase") not in JOURNAL_TERMINAL_STATES:
            raise refuse("apply.journal_unsafe", "the actual update journal is unfinished")
        expected_image = installed.get("image_id")
        expected_labels = installed.get("image_labels")
    else:
        if (journal.get("phase") != "applying"
                or journal.get("version") != manifest["version"]
                or journal.get("transaction_id") != transaction["transaction_id"]):
            raise refuse("apply.journal_unsafe", "the actual journal belongs to another update phase")
        if identity != transaction.get("host_identity"):
            raise refuse("apply.host_unsafe", "actual storage or site credentials changed after authorization")
        expected_image = transaction["target"].get("image_runtime_id", transaction["target"].get("image_config_digest"))
        expected_labels = manifest["image"]["labels"]
    if (observation.get("tag_image_id") != expected_image
            or observation.get("tag_image_labels") != expected_labels):
        raise refuse("apply.installed_mismatch", "the actual tagged image does not match this update phase")
    if transaction is not None and expected_image != transaction["target"].get("image_config_digest"):
        expected_layers = transaction["target"].get("image_rootfs_layers")
        if not expected_layers or observation.get("tag_rootfs_layers") != expected_layers:
            raise refuse("apply.installed_mismatch", "actual OCI image filesystems differ from the authorized archive")
    if manifest.get("host_service") is not None:
        host_files = observation.get("host_files")
        if not isinstance(host_files, dict) or any(
                entry["path"] not in host_files or host_files[entry["path"]] != entry["old_sha256"]
                for entry in manifest["host_service"]["files"]):
            raise refuse("apply.host_unsafe", "independent host code observation differs from the authorized servicing source")
    return dict(identity)


def preflight(request: Mapping[str, object], *, now: datetime,
              state_dir: Path | None = None) -> dict:
    """Return an allow/refuse decision.  This function never mutates anything.

    ``archive`` is optional.  Without it the decision covers the signed
    manifest, the installed installation, the backup/recovery evidence and the
    host facts only, so a customer PC can refuse an update **before** any large
    image is downloaded.  When ``archive`` is supplied the image identity is
    verified too.  When a durable ``state_dir`` is supplied the manifest-phase
    transaction is written there so ``authorize`` can authenticate it.
    """
    response, _context = _evaluate(request, now=now, action="preflight", require_archive=False,
                                   state_dir=state_dir)
    return response


def authorize(request: Mapping[str, object], *, now: datetime,
              state_dir: Path | None = None) -> dict:
    """Bind the downloaded archive to the manifest-phase decision.

    This is phase B: the image exists, so the archive identity is verified and
    every mutable condition is re-read.  The manifest-phase transaction is
    loaded from the engine's own durable state folder -- never from the
    caller's copy -- and a fresh, short-lived ``authorized`` transaction is
    issued there.  ``apply`` accepts nothing else.
    """
    request = _require_object(request, "request")
    try:
        supplied = request.get("transaction")
        if supplied is None:
            raise refuse("transaction.missing", "no verified update transaction was supplied")
        supplied = _require_object(supplied, "transaction")
        transaction_id = supplied.get("transaction_id")
        if not isinstance(transaction_id, str) or not TRANSACTION_ID.fullmatch(transaction_id):
            raise refuse("transaction.invalid", "the transaction identifier is malformed")
        transaction = _load_persisted_transaction(state_dir, transaction_id, now=now)
        if transaction["phase"] != "manifest":
            raise refuse("transaction.invalid", "the transaction is already authorized")
    except UpdateError as error:
        return _refusal("authorize", error, request)
    response, context = _evaluate(request, now=now, action="authorize", require_archive=True,
                                  state_dir=state_dir)
    if response["decision"] != "allow":
        return response
    assert context is not None
    _bind_transaction(transaction, context)
    try:
        if state_dir is not None:
            _invalidate_transaction(Path(state_dir), transaction["transaction_id"])
        response["transaction"] = _persist_authorization(state_dir, context, phase="authorized",
                                                         now=now)
    except UpdateError as error:
        return _refusal("authorize", error, request)
    return response


def recheck(request: Mapping[str, object], *, now: datetime,
            state_dir: Path | None = None) -> dict:
    """Revalidate an issued image authorization before any host mutation."""
    supplied = _require_object(request.get("transaction"), "transaction")
    transaction_id = supplied.get("transaction_id")
    if not isinstance(transaction_id, str) or not TRANSACTION_ID.fullmatch(transaction_id):
        raise refuse("transaction.invalid", "the transaction identifier is malformed")
    transaction = _load_persisted_transaction(state_dir, transaction_id, now=now)
    if transaction["phase"] != "authorized":
        raise refuse("transaction.invalid", "an image authorization is required")
    response, context = _evaluate({**request, "action": "authorize"}, now=now, action="authorize",
                                  require_archive=True, state_dir=state_dir)
    response["action"] = "recheck"
    if response["decision"] == "allow":
        assert context is not None
        _bind_transaction(transaction, context)
        response["transaction"] = transaction
    return response


def _evaluate(request: Mapping[str, object], *, now: datetime, action: str,
              require_archive: bool, state_dir: Path | None = None) -> tuple[dict, dict | None]:
    """Shared read-only evaluation for the manifest and image phases."""
    request = _require_object(request, "request")
    allowed = ("action", "now_utc", "site", "product_root", "host_updater_version",
               "trust_store", "channel", "manifest", "signature", "archive",
               "backup_receipt", "backup_dir", "recovery_authorization",
               "recovery_signature", "recovery_signature_2", "installed", "journal_state", "host")
    required = ("action", "site", "product_root", "host_updater_version", "trust_store",
                "channel", "manifest", "signature", "installed", "host")
    if action == "authorize":
        allowed = allowed + ("transaction",)
        required = required + ("transaction",)
    _require_exact_keys(request, allowed, required, "request")
    if request["action"] != action:
        raise refuse("engine.request_invalid", "request action is not an evaluation")
    if request["site"] != SITE_NAME:
        raise refuse("preflight.site.config_unreadable", "the site name is not the supported product site")
    product_root = Path(_text(request["product_root"], "request.product_root", maximum=1024))
    if product_root.is_symlink() or not product_root.is_dir():
        raise refuse("preflight.site.config_unreadable", "the product folder is missing or unsafe")
    host_version = _text(request["host_updater_version"], "request.host_updater_version",
                         pattern=SAFE_VERSION, maximum=64)
    blockers: list[dict] = []

    # Defense in depth: the engine re-checks the site files even though the
    # launcher already reported them in the host facts.
    if not (product_root / "data" / "secrets" / "db.env").is_file():
        blockers.append(_block("preflight.site.credentials_missing",
                               "local database credentials are missing"))
    if not (product_root / "data" / "sites" / SITE_NAME / "site_config.json").is_file():
        blockers.append(_block("preflight.site.config_missing",
                               "the Frappe site configuration is missing"))

    try:
        store = load_trust_store(resolve_inside(product_root, request["trust_store"], "request.trust_store"),
                                 now=now)
        channel = load_channel_config(resolve_inside(product_root, request["channel"], "request.channel"),
                                      channel_id=None)
    except UpdateError as error:
        blockers.append(_block(error.code, error.detail))
        return _finish(blockers, [], None, None, request, None, None, state_dir)

    try:
        manifest = verify_manifest_signature(
            resolve_inside(product_root, request["manifest"], "request.manifest"),
            resolve_inside(product_root, request["signature"], "request.signature"),
            store, now=now)
    except UpdateError as error:
        blockers.append(_block(error.code, error.detail))
        return _finish(blockers, [], None, None, request, None, None, state_dir)

    if manifest["channel"] != channel["id"]:
        blockers.append(_block("policy.release_not_authorized",
                               "the release is signed for a different update channel"))
    if manifest["production_authorization"] != "AUTHORIZED":
        blockers.append(_block("policy.release_not_authorized",
                               "this release is not authorized for a real installation"))
    if manifest["release_status"] != "PRODUCTION RELEASE":
        blockers.append(_block("policy.release_not_production",
                               "this release is a non-production test package"))
    requirements = manifest["requirements"]
    if channel["transport"] == "offline" and not (
        requirements["backup_required"] and requirements["restore_verification_required"]
        and requirements["recovery_required"]
    ):
        blockers.append(_block("release.manifest.invalid",
                               "offline updates require a verified backup, restore rehearsal "
                               "and two-person recovery authorization"))

    # Phase A deliberately carries no image bytes.  When the caller supplies an
    # archive it is verified here as well; otherwise the image is verified by
    # the authorize phase, before it is ever imported.  Layer contents are
    # always verified whenever an archive is inspected: config digest and
    # labels alone cannot bind the layer bytes, so a tampered layer must
    # never pass a manifest-phase preflight as ``allow``.
    identity = None
    archive_value = request.get("archive")
    if (isinstance(archive_value, str) and archive_value) or require_archive:
        try:
            if not isinstance(archive_value, str) or not archive_value:
                raise refuse("release.archive.missing", "the downloaded image archive is required here")
            identity = inspect_image_archive(
                resolve_inside(product_root, archive_value, "request.archive"),
                expected=manifest["image"],
                verify_layers=True)
        except UpdateError as error:
            blockers.append(_block(error.code, error.detail))

    owner_policy = None
    if manifest.get("legacy_bridge") is not None:
        try:
            live_identity = _live_identity(request, manifest)
            owner_policy = validate_owner_update_policy(
                product_root, store, manifest, installed=request.get("installed"),
                host_identity=live_identity, now=now)
        except UpdateError as error:
            blockers.append(_block(error.code, error.detail))
        except (OSError, ValueError):
            blockers.append(_block("preflight.recovery.authorization_invalid", "Owner policy could not be read"))
    host_service_details = None
    if manifest.get("host_service") is not None:
        try:
            host_service_details = _validate_host_service_archive(
                product_root, manifest, resolve_inside(product_root, request["manifest"], "request.manifest"),
                require_archive=require_archive)
        except UpdateError as error:
            blockers.append(_block(error.code, error.detail))
        except (OSError, ValueError):
            blockers.append(_block("release.archive.identity_mismatch", "host servicing code could not be verified"))
    blockers.extend(evaluate_compatibility(manifest, request.get("installed"), host_version, owner_policy))

    journal_state = request.get("journal_state", "idle")
    if journal_state not in JOURNAL_TERMINAL_STATES:
        blockers.append(_block("preflight.update_in_progress", "an update transaction is not finished"))

    facts = _host_facts(request)
    required_free = max(requirements["minimum_free_bytes"], MIN_FREE_BYTES_FLOOR)
    if facts["disk_free_bytes"] < required_free:
        blockers.append(_block("preflight.disk.insufficient",
                               f"{facts['disk_free_bytes']} free bytes < {required_free} required"))
    if not facts["volume_present"]:
        blockers.append(_block("preflight.volume.missing",
                               "the named database volume is missing"))
    elif not facts["volume_verified"]:
        blockers.append(_block("preflight.volume.unverified",
                               "the named database volume could not be verified"))
    if not facts["site_credentials_present"]:
        blockers.append(_block("preflight.site.credentials_missing", "local database credentials are missing"))
    if not facts["site_config_present"]:
        blockers.append(_block("preflight.site.config_missing", "the Frappe site configuration is missing"))
    if not facts["image_present"]:
        blockers.append(_block("preflight.image.missing", "the installed application image was not found"))
    else:
        installed = request.get("installed") if isinstance(request.get("installed"), dict) else {}
        expected_labels = installed.get("image_labels")
        if isinstance(expected_labels, dict) and facts["image_labels"] is not None \
                and facts["image_labels"] != expected_labels:
            blockers.append(_block("preflight.image.identity_mismatch",
                                   "the running image identity differs from the installed release record"))
    unhealthy = [name for name, value in facts["services"].items() if value is not True]
    if unhealthy:
        blockers.append(_block("preflight.services.unhealthy",
                               "services are not healthy before the update: " + ",".join(sorted(unhealthy))))

    warnings: list[dict] = []
    receipt_details = None
    recovery_details = None
    # A migrating release always needs the evidence: the engine, not the
    # signed manifest, decides the minimum protection for customer data.
    backup_needed = (manifest["database"]["migration"] == "supported"
                     or requirements["backup_required"]
                     or manifest["database"]["requires_verified_backup"])
    if backup_needed:
        receipt_value = request.get("backup_receipt")
        if not isinstance(receipt_value, str) or not receipt_value:
            blockers.append(_block("preflight.backup.receipt_missing",
                                   "no verified backup receipt was supplied"))
        else:
            if request.get("backup_dir"):
                backup_dir = resolve_inside(product_root, request["backup_dir"], "request.backup_dir")
            else:
                backup_dir = product_root / "data" / "sites" / SITE_NAME / "private" / "backups"
            try:
                receipt_details = validate_backup_receipt(
                    resolve_inside(product_root, receipt_value, "request.backup_receipt"),
                    site=SITE_NAME, backup_dir=backup_dir,
                    product_root=product_root, now=now,
                    max_age_hours=requirements["backup_max_age_hours"])
                if receipt_details["age_hours"] > requirements["backup_max_age_hours"] * 0.75:
                    warnings.append(_block("warning.backup_age_near_limit",
                                           f"verified backup is {receipt_details['age_hours']:.1f}h old"))
            except UpdateError as error:
                blockers.append(_block(error.code, error.detail))

    if manifest["database"]["migration"] != "none" and not manifest["database"]["reversible"]:
        warnings.append(_block("warning.not_rollback_safe",
                               "database migrations are not reversible; recovery uses the verified backup"))

    recovery_needed = (manifest["database"]["migration"] == "supported"
                       or requirements["recovery_required"])
    if recovery_needed:
        if owner_policy is not None:
            try:
                if not request.get("recovery_authorization") or not request.get("recovery_signature"):
                    raise refuse("preflight.recovery.approval_missing", "signed Owner approval is missing")
                if receipt_details is None:
                    raise refuse("preflight.recovery.binding_mismatch", "Owner approval needs an authenticated backup")
                recovery_details = validate_owner_update_approval(
                    _unlinked_product_path(product_root, request["recovery_authorization"], "Owner approval"),
                    _unlinked_product_path(product_root, request["recovery_signature"], "Owner approval signature"),
                    store, policy=owner_policy, manifest=manifest, product_root=product_root,
                    receipt_sha256=receipt_details["sha256"], now=now, state_dir=state_dir)
                if not recovery_details["separate_key_custody_verified"]:
                    warnings.append(_block("warning.separate_key_custody_pending",
                                           "existing key access is verified; separate secure custody remains pending"))
            except UpdateError as error:
                blockers.append(_block(error.code, error.detail))
            except (OSError, ValueError):
                blockers.append(_block("preflight.recovery.authorization_invalid", "Owner approval could not be read"))
        elif (not request.get("recovery_authorization") or not request.get("recovery_signature")
                or not request.get("recovery_signature_2")):
            blockers.append(_block("preflight.recovery.approval_missing",
                                   "two-person recovery authorization is not present: "
                                   "both approval signatures are required"))
        elif receipt_details is None:
            blockers.append(_block("preflight.recovery.binding_mismatch",
                                   "recovery authorization cannot be bound without a verified backup"))
        else:
            try:
                recovery_details = validate_recovery_authorization(
                    resolve_inside(product_root, request["recovery_authorization"],
                                   "request.recovery_authorization"),
                    resolve_inside(product_root, request["recovery_signature"],
                                   "request.recovery_signature"),
                    store, site=SITE_NAME, receipt_sha256=receipt_details["sha256"], now=now,
                    max_age_hours=requirements["recovery_max_age_hours"],
                    signature_path_2=resolve_inside(product_root, request["recovery_signature_2"],
                                                    "request.recovery_signature_2"),
                    state_dir=state_dir)
            except UpdateError as error:
                blockers.append(_block(error.code, error.detail))
            except (OSError, ValueError):
                blockers.append(_block("preflight.recovery.authorization_invalid",
                                       "recovery authorization could not be read"))

    context = None
    if not blockers:
        host_identity = _live_identity(request, manifest)
        context = _build_context(request, product_root, manifest, identity, receipt_details,
                                 recovery_details, now)
        if host_service_details is not None:
            context["evidence"]["host_service_plan_sha256"] = host_service_details["plan_sha256"]
            context["evidence"]["host_service_archive_sha256"] = host_service_details["archive_sha256"]
        context["host_identity"] = host_identity
        if require_archive and (identity is None or context is None):
            blockers.append(_block("release.archive.missing", "the downloaded image archive is required here"))
            context = None
    return _finish(blockers, warnings, manifest, identity, request, receipt_details, context,
                   state_dir if action == "preflight" else None)


def _finish(blockers: list[dict], warnings: list[dict], manifest: dict | None,
            identity: dict | None, request: Mapping[str, object],
            receipt_details: dict | None, context: dict | None,
            state_dir: Path | None = None) -> tuple[dict, dict | None]:
    response = _decision(blockers, warnings, manifest, identity, request, receipt_details)
    if response["decision"] == "allow" and context is not None:
        response["transaction"] = _persist_authorization(
            state_dir, context, phase="manifest", now=context["now"])
    else:
        response["transaction"] = None
    return response, context


def _refusal(action: str, error: UpdateError, request: Mapping[str, object]) -> dict:
    """A refused evaluation that never reached a signed release."""
    document = _decision([_block(error.code, error.detail)], [], None, None, request, None)
    document["action"] = action
    document["transaction"] = None
    return document


def _build_context(request: Mapping[str, object], product_root: Path, manifest: dict,
                   identity: dict | None, receipt_details: dict | None,
                   recovery_details: dict | None, now: datetime) -> dict:
    """Everything a later phase must prove again before it may act."""
    installed = request.get("installed") if isinstance(request.get("installed"), dict) else {}
    signature_path = resolve_inside(product_root, request.get("signature"), "request.signature")
    context = {
        "now": now,
        "site": SITE_NAME,
        "installed": {
            "version": installed.get("version"),
            "release_sequence": installed.get("release_sequence"),
            "source_revision": installed.get("source_revision"),
            "image_id": installed.get("image_id"),
            "image_labels": installed.get("image_labels"),
        },
        "target": {
            "version": manifest["version"],
            "release_sequence": manifest["release_sequence"],
            "source_revision": manifest["source_revision"],
            "manifest_sha256": manifest.get("raw_sha256"),
            "signature_sha256": sha256_file(signature_path),
            "archive_sha256": None if identity is None else identity["archive_sha256"],
            "archive_size_bytes": None if identity is None else identity["size_bytes"],
            "image_config_digest": None if identity is None else identity["config_digest"],
            "image_runtime_id": manifest["image"].get("runtime_id", manifest["image"]["config_digest"]),
            "image_rootfs_layers": None if identity is None else identity.get("rootfs_layers"),
        },
        "evidence": {
            "backup_receipt_sha256": None if receipt_details is None else receipt_details["sha256"],
            "backup_set": None if receipt_details is None else receipt_details["receipt"].get("backup_set"),
            "recovery_authorization_sha256": None if recovery_details is None else recovery_details["sha256"],
            "recovery_request_id": None if recovery_details is None else recovery_details.get("request_id"),
            "recovery_approvals": None if recovery_details is None else recovery_details.get("approvals"),
        },
        "migration": {
            "mode": manifest["database"]["migration"],
            "target_schema_version": manifest["database"]["target_schema_version"],
        },
    }
    if recovery_details is not None and recovery_details.get("authorization_mode") in OWNER_POLICY_MODES:
        for key in ("authorization_mode", "signature_sha256", "policy_sha256", "policy_signature_sha256",
                    "restore_evidence_sha256", "separate_key_custody_verified"):
            context["evidence"][key] = recovery_details[key]
    return context


def _state_directory(state_dir: Path | None) -> Path | None:
    """The durable engine state folder, or ``None`` when it was not supplied."""
    if state_dir is None:
        return None
    path = Path(state_dir)
    if path.is_symlink():
        raise refuse("transaction.invalid", "the engine state folder is unsafe")
    return path


def _fsync_directory(path: Path) -> None:
    """Fsync a directory's entry table where the platform allows it.

    POSIX (including the pinned product image) supports opening a directory
    and fsyncing it, which is what makes a creation or deletion durable, not
    merely visible.  Platforms without ``O_DIRECTORY`` have no stdlib
    equivalent, so the file fsync in :func:`_write_private_file_exclusive`
    remains the durable step there.
    """
    if not hasattr(os, "O_DIRECTORY"):
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_private_file_exclusive(path: Path, data: bytes) -> None:
    """Create ``path`` exclusively with mode 0o600 and make it durable.

    ``os.open`` with ``O_EXCL`` and mode 0o600 means the bytes are never
    visible through a world-readable temporary: the umask can only narrow
    0o600, never widen it.  The file and its parent directory are both
    fsynced, so a power loss cannot lose a record the engine already relied
    on.  ``FileExistsError`` propagates so callers can fail closed (or, for
    use markers, report a replay) instead of overwriting an existing record.
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, NotImplementedError, OSError):
            pass
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written == 0:  # pragma: no cover - a regular file cannot stall here
                raise OSError("short write while creating a private engine file")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    _fsync_directory(path.parent)


class _EngineKeyLock:
    """Serialize engine-auth key creation with a lock file.

    On platforms with ``fcntl`` the lock is an advisory ``flock`` on the lock
    file, which the operating system releases if the holder dies, so a crash
    can never leave a stale lock behind.  Without ``fcntl`` the lock file
    itself is claimed exclusively; a claim whose owner process is dead is
    stolen, and a live holder fails the creation closed rather than waiting.
    The lock file is created with mode 0o600 and never followed through a
    symlink.
    """

    def __init__(self, state_dir: Path) -> None:
        self._lock_path = state_dir / ENGINE_AUTH_KEY_LOCK_NAME
        self._fd: int | None = None
        self._exclusive_claim = False

    def __enter__(self) -> "_EngineKeyLock":
        if self._lock_path.is_symlink():
            raise refuse("transaction.invalid", "the engine authentication key lock is unsafe")
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        if fcntl is not None:
            try:
                self._fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR | nofollow, 0o600)
            except OSError:
                raise refuse("transaction.invalid",
                             "the engine authentication key lock could not be opened") from None
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX)
            except OSError:
                os.close(self._fd)
                self._fd = None
                raise refuse("transaction.invalid",
                             "the engine authentication key lock could not be acquired") from None
            return self
        for _attempt in range(3):
            try:
                fd = os.open(self._lock_path,
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600)
            except FileExistsError:
                if not self._stale_claim():
                    raise refuse("transaction.invalid",
                                 "the engine authentication key is already being created") from None
                try:
                    self._lock_path.unlink()
                except OSError:
                    raise refuse("transaction.invalid",
                                 "the engine authentication key lock could not be recovered") from None
                continue
            except OSError:
                raise refuse("transaction.invalid",
                             "the engine authentication key lock could not be opened") from None
            self._fd = fd
            self._exclusive_claim = True
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            except OSError:
                pass
            return self
        raise refuse("transaction.invalid",
                     "the engine authentication key lock could not be acquired") from None

    def _stale_claim(self) -> bool:
        """True only when the lock file names a process that is dead.

        An unreadable or unparseable lock file is treated as live: stealing
        it could break a creator that is mid-write.
        """
        try:
            pid = int(self._lock_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        return False

    def __exit__(self, *exc: object) -> bool:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        if self._exclusive_claim:
            try:
                self._lock_path.unlink()
            except OSError:
                pass
            self._exclusive_claim = False
        return False


def _read_authentication_key(key_path: Path) -> bytes:
    try:
        raw = key_path.read_bytes()
    except OSError:
        raise refuse("transaction.invalid", "the engine authentication key is unreadable") from None
    try:
        value = base64.b64decode(raw, validate=True)
    except ValueError:
        raise refuse("transaction.invalid", "the engine authentication key is malformed") from None
    if len(value) != ENGINE_AUTH_KEY_BYTES:
        raise refuse("transaction.invalid", "the engine authentication key is malformed")
    return value


def _authentication_key(state_dir: Path) -> bytes:
    """Load (or create once) the engine's own HMAC key for transaction records.

    The key lives only inside the durable state folder the engine was given.
    It authenticates records the engine wrote and is never returned to the
    caller, so a fabricated ``authorized`` document cannot carry a valid tag.

    Creation is serialized with a lock file and the key file itself is
    created exclusively with mode 0o600, so the key bytes are never visible
    through a world-readable temporary and two racing creators cannot each
    return a different key.
    """
    key_path = state_dir / ENGINE_AUTH_KEY_NAME
    if key_path.is_symlink():
        raise refuse("transaction.invalid", "the engine authentication key is unsafe")
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise refuse("transaction.invalid", "the engine state folder could not be prepared") from None
    with _EngineKeyLock(state_dir):
        if key_path.is_symlink():
            raise refuse("transaction.invalid", "the engine authentication key is unsafe")
        if key_path.is_file():
            return _read_authentication_key(key_path)
        value = secrets.token_bytes(ENGINE_AUTH_KEY_BYTES)
        try:
            _write_private_file_exclusive(key_path, base64.b64encode(value))
        except FileExistsError:
            # A creator outside the lock won the race; trust only the file
            # that is actually on disk, after the usual validation.
            return _read_authentication_key(key_path)
        return value


def _transaction_mac(key: bytes, transaction: Mapping[str, object]) -> str:
    payload = json.dumps(transaction, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def _persist_transaction(state_dir: Path, transaction: dict) -> dict:
    """Write an engine-issued transaction where ``apply`` can authenticate it.

    The record is created exclusively with mode 0o600 and fsynced with its
    directory: an existing record is never overwritten, so a second issue
    cannot silently replace the authenticated record ``apply`` will read.
    """
    key = _authentication_key(state_dir)
    folder = state_dir / TRANSACTION_RECORDS_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise refuse("transaction.invalid",
                     "the update transaction folder could not be prepared") from None
    record = dict(transaction)
    record["auth_mac"] = _transaction_mac(key, transaction)
    path = folder / (transaction["transaction_id"] + ".json")
    payload = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode("utf-8")
    try:
        _write_private_file_exclusive(path, payload)
    except FileExistsError:
        raise refuse("transaction.invalid",
                     "the update transaction record already exists") from None
    except OSError:
        raise refuse("transaction.invalid",
                     "the update transaction record could not be written") from None
    return record


def _load_persisted_transaction(state_dir: Path | None, transaction_id: str, *,
                                now: datetime) -> dict:
    """Read back an engine-issued transaction and prove it was not altered.

    A caller-supplied document is never trusted here: only the record the
    engine wrote, authenticated with its own key, can authorize a migration.
    """
    if state_dir is None:
        raise refuse("transaction.invalid", "the engine state folder is not established")
    key = _authentication_key(state_dir)
    path = state_dir / TRANSACTION_RECORDS_DIR / (transaction_id + ".json")
    if path.is_symlink() or not path.is_file():
        raise refuse("transaction.unknown",
                     "no engine-issued update transaction matches this request")
    try:
        raw = path.read_bytes()
    except OSError:
        raise refuse("transaction.unknown", "the update transaction record is unreadable") from None
    if not raw or len(raw) > MAX_JSON_BYTES:
        raise refuse("transaction.tampered", "the update transaction record has an unsupported size")
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise refuse("transaction.tampered", "the update transaction record is not valid JSON") from None
    if not isinstance(record, dict):
        raise refuse("transaction.tampered", "the update transaction record is malformed")
    stored_mac = record.pop("auth_mac", None)
    if not isinstance(stored_mac, str) or not re.fullmatch(r"[0-9a-f]{64}", stored_mac):
        raise refuse("transaction.tampered", "the update transaction record is missing its authentication tag")
    if not hmac.compare_digest(stored_mac, _transaction_mac(key, record)):
        raise refuse("transaction.tampered",
                     "the update transaction record was modified after it was issued")
    return _load_transaction(record, now=now)


def _persist_authorization(state_dir: Path | None, context: dict, *, phase: str,
                           now: datetime) -> dict:
    """Issue a transaction and, when a state folder exists, durably authenticate it."""
    transaction = _issue_transaction(context, phase=phase, now=now)
    if state_dir is not None:
        _persist_transaction(state_dir, transaction)
    return transaction


def _invalidate_transaction(state_dir: Path, transaction_id: str) -> None:
    """Atomically retire a manifest-phase record before its replacement is issued.

    ``authorize`` calls this after the image-phase evaluation allows and
    after the evidence binding proves, but before the ``authorized``
    transaction is persisted.  That delete-then-issue order is deliberate:
    a crash between the two steps leaves no usable transaction at all
    (fail-closed; a fresh preflight is required) instead of two live
    transactions minted from one preflight.  The deletion itself is the
    atomic claim against a concurrent authorize: only the caller whose
    unlink succeeds may proceed, and the loser is refused because the
    record is already gone.  The directory fsync makes the retirement
    durable before any authorized record exists.

    Residual race: true single-step atomicity of delete-plus-create is not
    available with plain files, so a concurrent authorize that already
    loaded the record may still run its (read-only) evaluation after the
    deletion -- but it cannot issue, because its own unlink then fails.
    """
    path = state_dir / TRANSACTION_RECORDS_DIR / (transaction_id + ".json")
    if path.is_symlink():
        raise refuse("transaction.invalid", "the update transaction record is unsafe")
    try:
        path.unlink()
    except FileNotFoundError:
        raise refuse("transaction.invalid",
                     "the manifest transaction was already authorized") from None
    except OSError:
        raise refuse("transaction.invalid",
                     "the manifest transaction could not be retired; nothing was authorized") from None
    try:
        _fsync_directory(path.parent)
    except OSError:
        raise refuse("transaction.invalid",
                     "the manifest transaction retirement could not be made durable; "
                     "nothing was authorized") from None


def _issue_transaction(context: dict, *, phase: str, now: datetime) -> dict:
    expires = now + timedelta(minutes=TRANSACTION_TTL_MINUTES)
    return {
        "schema_version": TRANSACTION_SCHEMA_VERSION,
        "document_type": DOCUMENT_TRANSACTION,
        "phase": phase,
        "transaction_id": secrets.token_hex(16),
        "site": context["site"],
        "issued_utc": parse_utc_iso(now),
        "expires_utc": parse_utc_iso(expires),
        "installed": dict(context["installed"]),
        "host_identity": dict(context["host_identity"]),
        "target": dict(context["target"]),
        "evidence": dict(context["evidence"]),
        "migration": dict(context["migration"]),
    }


def _load_transaction(value: object, *, now: datetime) -> dict:
    """Validate a transaction document the engine itself issued earlier."""
    if value is None:
        raise refuse("transaction.missing", "no verified update transaction was supplied")
    document = _require_object(value, "transaction")
    fields = ("schema_version", "document_type", "phase", "transaction_id", "site", "issued_utc",
              "expires_utc", "installed", "target", "evidence", "migration", "host_identity")
    _require_exact_keys(document, fields, fields, "transaction", code="transaction.invalid")
    if (document["schema_version"] != TRANSACTION_SCHEMA_VERSION
            or document["document_type"] != DOCUMENT_TRANSACTION):
        raise refuse("transaction.invalid", "the update transaction is not supported")
    if document["phase"] not in TRANSACTION_PHASES:
        raise refuse("transaction.invalid", "the update transaction phase is invalid")
    if document["site"] != SITE_NAME:
        raise refuse("transaction.mismatch", "the transaction belongs to another site")
    if not isinstance(document["transaction_id"], str) or not re.fullmatch(
            r"[0-9a-f]{32}", document["transaction_id"]):
        raise refuse("transaction.invalid", "the transaction identifier is malformed")
    issued = parse_utc(document["issued_utc"], "transaction.issued_utc")
    expires = parse_utc(document["expires_utc"], "transaction.expires_utc")
    if expires <= issued or (expires - issued) > timedelta(minutes=TRANSACTION_TTL_MINUTES):
        raise refuse("transaction.invalid", "the transaction lifetime is not supported")
    if issued > now + timedelta(minutes=10):
        raise refuse("transaction.invalid", "the transaction is dated in the future")
    if expires <= now:
        raise refuse("transaction.expired", "the verified update transaction has expired")
    for name in ("installed", "target", "evidence", "migration", "host_identity"):
        document[name] = _require_object(document[name], f"transaction.{name}")
    return document


def _bind_transaction(transaction: dict, context: dict) -> None:
    """Prove this transaction was issued for exactly the current evidence.

    The manifest phase deliberately runs before the image is downloaded, so the
    archive identity it saw is empty.  Everything it did establish must match
    exactly; the image fields are the ones this phase adds.
    """
    for section in ("installed", "evidence", "migration", "host_identity"):
        if transaction[section] != context[section]:
            raise refuse("transaction.mismatch",
                         f"the update transaction does not match the current {section} evidence")
    image_fields = ("archive_sha256", "archive_size_bytes", "image_config_digest", "image_rootfs_layers")
    for name, value in context["target"].items():
        if value is None:
            continue
        prior = transaction["target"].get(name)
        if prior is None and name in image_fields:
            # The manifest phase ran before the download on purpose, so only
            # this phase could ever establish the image identity.
            continue
        if prior != value:
            raise refuse("transaction.mismatch",
                         f"the update transaction does not match the release {name}")
    for name, value in transaction["target"].items():
        if value is not None and context["target"].get(name) is None:
            raise refuse("transaction.mismatch",
                         f"the update transaction cannot drop the release {name}")


def _decision(blockers: list[dict], warnings: list[dict], manifest: dict | None,
              identity: dict | None, request: Mapping[str, object],
              receipt_details: dict | None = None) -> dict:
    installed = request.get("installed") if isinstance(request.get("installed"), dict) else None
    required_free = None
    if manifest is not None:
        required_free = max(manifest["requirements"]["minimum_free_bytes"], MIN_FREE_BYTES_FLOOR)
    return {
        "schema_version": ENGINE_SCHEMA_VERSION,
        "document_type": DOCUMENT_RESPONSE,
        "action": "preflight",
        "decision": "allow" if not blockers else "refuse",
        "blockers": blockers,
        "warnings": warnings,
        "current": _public_installed(installed),
        "target": None if manifest is None else {
            "version": manifest["version"],
            "release_sequence": manifest["release_sequence"],
            "source_revision": manifest["source_revision"],
            "release_status": manifest["release_status"],
            "production_authorization": manifest["production_authorization"],
            "notes": manifest["notes"],
            "image": identity,
            "host_service": manifest.get("host_service"),
            "legacy_bridge": manifest.get("legacy_bridge"),
        },
        "plan": {
            "phases": list(PLAN_PHASES),
            "required_free_bytes": required_free,
            "database_migration": None if manifest is None else manifest["database"]["migration"],
            "reversible": None if manifest is None else manifest["database"]["reversible"],
            "backup_set": None if receipt_details is None else receipt_details["receipt"].get("backup_set"),
            "rollback": ("image-only" if manifest is not None and manifest["database"]["reversible"]
                         else "recovery-required"),
        },
    }


def _public_installed(installed: Mapping[str, object] | None) -> dict:
    if not isinstance(installed, Mapping):
        return {"version": None, "release_sequence": None, "source_revision": None}
    return {
        "version": installed.get("version"),
        "release_sequence": installed.get("release_sequence"),
        "source_revision": installed.get("source_revision"),
        "image_id": installed.get("image_id"),
    }


# --------------------------------------------------------------------------
# Apply: supported migration plus a preservation census
# --------------------------------------------------------------------------

# These database columns have numeric semantics. Textual IDs, including
# leading zeroes, must retain their exact value in preservation hashes.
_CENSUS_NUMERIC_FIELDS = frozenset({
    "docstatus", "grand_total", "outstanding_amount", "paid_amount", "net_pay",
})


def _canonical_census_value(value: object, *, numeric: bool = False) -> str:
    """Type-preserving census cell encoding with explicit numeric columns."""
    if value is None:
        return "null"
    if numeric:
        if isinstance(value, bool):
            raise ValueError("Boolean in numeric census column")
        try:
            decimal_value = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Non-numeric value in numeric census column") from None
        if not decimal_value.is_finite():
            raise ValueError("Non-finite value in numeric census column")
        return "number:" + format(decimal_value.normalize(), "f")
    if isinstance(value, str):
        return "text:" + value
    if isinstance(value, bool):
        return "boolean:true" if value else "boolean:false"
    return "other:" + type(value).__name__ + ":" + str(value)


def _census_row_digest(row: Sequence[object], *,
                       numeric_columns: frozenset[int] = frozenset()) -> str:
    """Hash typed, JSON-delimited cells; never concatenate ambiguous text."""
    canonical = [
        _canonical_census_value(cell, numeric=index in numeric_columns)
        for index, cell in enumerate(row)
    ]
    data = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _census_digest(rows: Sequence[Sequence[object]], *,
                   numeric_columns: frozenset[int] = frozenset()) -> str:
    """Order-independent digest of every row and its typed values."""
    digest = hashlib.sha256()
    for row_digest in sorted(_census_row_digest(row, numeric_columns=numeric_columns)
                             for row in rows):
        digest.update(row_digest.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


class BenchRunner:
    """Run the pinned bench entrypoint and parse only structured output."""

    def __init__(self, bench: str, sites_dir: Path, *, timeout: int = 1800):
        self.bench = bench
        self.sites_dir = sites_dir
        self.timeout = timeout

    def _run(self, arguments: Sequence[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
        command = [self.bench, *arguments]
        environment = {key: value for key, value in os.environ.items()
                       if key not in ("MARIADB_ROOT_PASSWORD", "DB_PASSWORD", "ADMIN_PASSWORD")}
        environment.setdefault("HOME", "/home/frappe")
        try:
            return subprocess.run(command, cwd=self.sites_dir, env=environment, text=True,
                                  capture_output=True, timeout=timeout or self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise refuse("apply.counts_unavailable", f"bench could not run: {type(error).__name__}") from None

    def list_apps(self, site: str) -> list[str]:
        result = self._run(["--site", site, "list-apps", "--format", "json"], timeout=300)
        if result.returncode != 0:
            raise refuse("apply.counts_unavailable", "the installed application list is unavailable")
        try:
            value = json.loads((result.stdout or "").strip())
        except json.JSONDecodeError:
            raise refuse("apply.counts_unavailable", "the installed application list is unreadable") from None
        # Pinned Frappe 16 groups JSON list-apps output by the requested site.
        # Accept only that exact single-site envelope, then apply the same
        # strict app-name list validation used by the legacy bare-list format.
        if isinstance(value, dict) and set(value) == {site}:
            value = value[site]
        if not isinstance(value, list) or not all(
                isinstance(item, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]{0,63}", item)
                for item in value):
            raise refuse("apply.counts_unavailable", "the installed application list is malformed")
        return sorted(value)

    @staticmethod
    def _marked_rows(stdout: str | None) -> list[list] | None:
        """Parse the single marked JSON line bench must print for a census.

        The whole stdout must be exactly one non-empty line holding one JSON
        list whose every row starts with CENSUS_MARKER. Anything else -- no
        output, extra log lines, several JSON lines, an unmarked row -- is
        absence or ambiguity, and returns None: the caller refuses instead
        of guessing which line was the census. The last line of bench
        stdout and the first JSON-looking line are never parsed.
        """
        text = (stdout or "").strip()
        if not text or "\n" in text:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None
        if not isinstance(payload, list):
            return None
        rows: list[list] = []
        for row in payload:
            if (not isinstance(row, list) or not row
                    or row[0] != CENSUS_MARKER):
                return None
            rows.append(row[1:])
        return rows

    def count(self, site: str, doctype: str) -> int | None:
        # The doctype is interpolated into the query, so only the fixed
        # census allowlist is ever counted; anything else is unavailable.
        if doctype not in CENSUS_DOCTYPES:
            return None
        result = self._run(["--site", site, "execute", "frappe.db.sql",
                            "--kwargs", json.dumps({"query":
                                "SELECT 'TH_CENSUS' AS marker, "
                                "CAST(COUNT(*) AS CHAR) AS total "
                                f"FROM `tab{doctype}`"})], timeout=180)
        if result.returncode != 0:
            return None
        rows = self._marked_rows(result.stdout)
        if rows is None or len(rows) != 1 or len(rows[0]) != 1:
            return None
        cell = rows[0][0]
        if not isinstance(cell, str) or not re.fullmatch(r"[0-9]+", cell):
            return None
        return int(cell)

    def census(self, site: str) -> dict[str, int | None]:
        return {doctype: self.count(site, doctype) for doctype in CENSUS_DOCTYPES}

    def orphans(self, site: str) -> dict[str, int]:
        """Rows whose parent document is missing, per checked child table.

        This is a read-only query: it can only count, never modify.  A failed or
        unreadable answer is a hard refusal, because an unverified relationship
        is not evidence that records were preserved.
        """
        query = " UNION ALL ".join(
            f"SELECT 'TH_CENSUS' AS marker, '{child}' AS child, CAST(COUNT(*) AS CHAR) AS orphans FROM `tab{child}` c "
            f"LEFT JOIN `tab{parent}` p ON p.name = c.parent WHERE p.name IS NULL"
            for child, parent in ORPHAN_CHECKS)
        result = self._run(["--site", site, "execute", "frappe.db.sql",
                            "--kwargs", json.dumps({"query": query})], timeout=600)
        if result.returncode != 0:
            raise refuse("apply.counts_unavailable", "referential integrity could not be verified")
        rows = self._marked_rows(result.stdout)
        if rows is None:
            raise refuse("apply.counts_unavailable", "the referential integrity report is unreadable")
        if len(rows) != len(ORPHAN_CHECKS):
            raise refuse("apply.counts_unavailable", "the referential integrity report is malformed")
        counts: dict[str, int] = {}
        for row in rows:
            if len(row) != 2:
                raise refuse("apply.counts_unavailable", "the referential integrity report is malformed")
            name, value = row[0], row[1]
            if not isinstance(name, str):
                raise refuse("apply.counts_unavailable", "the referential integrity report is malformed")
            if name in counts or name not in {child for child, _parent in ORPHAN_CHECKS}:
                raise refuse("apply.counts_unavailable", "the referential integrity report is malformed")
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
                raise refuse("apply.counts_unavailable",
                             "the referential integrity report is malformed")
            counts[name] = int(value)
        for child, _parent in ORPHAN_CHECKS:
            if child not in counts:
                raise refuse("apply.counts_unavailable",
                             "the referential integrity report is incomplete")
        return counts

    def fees_total(self, site: str) -> str:
        """Exact sum of Fees.grand_total, as a decimal string.

        Counts alone cannot catch content loss: a migration could keep
        every Fees row while zeroing or rescaling amounts. The sum is
        compared exactly before and after; an unreadable answer is a hard
        refusal, like the orphan check, never evidence of preservation.
        """
        result = self._run(["--site", site, "execute", "frappe.db.sql",
                            "--kwargs", json.dumps({"query":
                                "SELECT 'TH_CENSUS' AS marker, CAST(COALESCE(SUM(grand_total), 0) AS CHAR) "
                                "FROM `tabFees`"})], timeout=300)
        if result.returncode != 0:
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total could not be verified")
        rows = self._marked_rows(result.stdout)
        if rows is None or len(rows) != 1 or len(rows[0]) != 1:
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total report is unreadable")
        raw_total = rows[0][0]
        if not isinstance(raw_total, str) or not raw_total.strip():
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total report is malformed")
        try:
            total = Decimal(raw_total)
        except (InvalidOperation, ValueError):
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total report is malformed") from None
        # Decimal('Infinity') otherwise passes the nonnegative check and
        # returns a forged preservation value. Decimal('NaN') can raise an
        # unhandled InvalidOperation during comparison instead of a safe
        # update refusal. Every nonfinite value must fail closed.
        if not total.is_finite():
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total report is non-finite")
        if total < 0:
            raise refuse("apply.counts_unavailable",
                         "the Fees billing total is negative")
        return format(total.normalize(), "f")

    def census_hashes(self, site: str) -> dict[str, str]:
        """Per-record canonical hash of every census doctype.

        One read-only ``SELECT name, <fixed fields> ... ORDER BY name``
        per doctype; the digest is computed locally from the returned
        rows. Cheap by design: only the fixed field set in
        ``CENSUS_HASH_FIELDS`` is fetched, never ``*``. An unreadable or
        malformed answer is a hard refusal, like the orphan check, never
        evidence of preservation.
        """
        return {doctype: self._census_hash(site, doctype)
                for doctype in CENSUS_DOCTYPES}

    def _census_hash(self, site: str, doctype: str) -> str:
        fields = CENSUS_HASH_FIELDS[doctype]
        columns = ["name", *fields]
        for column in columns:
            if not _CENSUS_COLUMN.fullmatch(column):
                raise refuse("apply.counts_unavailable",
                             f"the census hash for {doctype} is misconfigured")
        query = ("SELECT 'TH_CENSUS' AS marker, " + ", ".join(columns)
                 + f" FROM `tab{doctype}` ORDER BY name")
        result = self._run(["--site", site, "execute", "frappe.db.sql",
                            "--kwargs", json.dumps({"query": query})], timeout=600)
        if result.returncode != 0:
            raise refuse("apply.counts_unavailable",
                         f"the {doctype} census hash could not be verified")
        rows = self._marked_rows(result.stdout)
        if rows is None or not all(len(row) == len(columns) for row in rows):
            raise refuse("apply.counts_unavailable",
                         f"the {doctype} census hash report is unreadable")
        numeric_columns = frozenset(
            index for index, column in enumerate(columns)
            if column in _CENSUS_NUMERIC_FIELDS)
        try:
            return _census_digest(rows, numeric_columns=numeric_columns)
        except (ValueError, InvalidOperation):
            raise refuse("apply.counts_unavailable",
                         f"the {doctype} census hash contains invalid values") from None

    def migrate(self, site: str) -> None:
        result = self._run(["--site", site, "migrate"], timeout=self.timeout)
        if result.returncode != 0:
            raise refuse("apply.migrate_failed", f"bench migrate exited {result.returncode}")

    def role_desk_pages(self, site: str) -> list[str]:
        result = self._run(["--site", site, "execute", "frappe.client.get_list", "--kwargs", json.dumps({
            "doctype": "Page", "filters": {"name": ["in", list(ROLE_DESK_PAGES)]},
            "fields": ["name"], "limit_page_length": len(ROLE_DESK_PAGES),
        })], timeout=300)
        if result.returncode != 0:
            raise refuse("apply.health_failed", "the role desk endpoints could not be read")
        try:
            value = json.loads((result.stdout or "").strip())
        except json.JSONDecodeError:
            raise refuse("apply.health_failed", "the role desk response is unreadable") from None
        if not isinstance(value, list):
            raise refuse("apply.health_failed", "the role desk response is malformed")
        names = []
        for item in value:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                names.append(item["name"])
        return sorted(set(names))


def apply_update(request: Mapping[str, object], *, now: datetime,
                 state_dir: Path | None = None) -> dict:
    """Run the supported migration, but only inside a verified transaction.

    Nothing here trusts the caller.  The signed manifest, the downloaded image,
    the backup receipt, the Owner recovery authorization, the installed image
    identity and the transaction issued by ``authorize`` are all re-read and
    compared again; any difference stops the update before the first migration.
    """
    request = _require_object(request, "request")
    try:
        _require_exact_keys(request, (
            "action", "site", "product_root", "manifest", "signature", "trust_store", "sites_dir", "bench",
            "host_updater_version", "migrate_replays", "command_timeout_seconds", "transaction", "archive",
            "backup_receipt", "backup_dir", "recovery_authorization", "recovery_signature",
            "recovery_signature_2",
        ), (
            "action", "site", "product_root", "manifest", "signature", "trust_store", "sites_dir", "bench",
            "host_updater_version", "transaction", "archive", "backup_receipt",
            "recovery_authorization", "recovery_signature",
        ), "request")
        if request["action"] != "apply":
            raise refuse("engine.request_invalid", "request action is not apply")
        if request["site"] != SITE_NAME:
            raise refuse("apply.site_invalid", "the site name is not the supported product site")
        product_root = Path(_text(request["product_root"], "request.product_root", maximum=1024))
        sites_dir = Path(_text(request["sites_dir"], "request.sites_dir", maximum=1024))
        if sites_dir.is_symlink() or not sites_dir.is_dir():
            raise refuse("apply.site_invalid", "the sites directory is missing or unsafe")
        site_dir = sites_dir / SITE_NAME
        if site_dir.is_symlink() or not site_dir.is_dir():
            raise refuse("apply.site_invalid", "the installed site directory is missing or unsafe")
        if not (site_dir / "site_config.json").is_file():
            raise refuse("apply.site_invalid", "the Frappe site configuration is missing")
        migrate_replays = request.get("migrate_replays", 2)
        if not _is_int(migrate_replays) or not 1 <= migrate_replays <= 3:
            raise refuse("engine.request_invalid", "migrate_replays must be 1, 2 or 3")
        timeout = request.get("command_timeout_seconds", 1800)
        if not _is_int(timeout) or not 60 <= timeout <= 7200:
            raise refuse("engine.request_invalid", "command_timeout_seconds is out of range")
    except UpdateError as error:
        return _apply_report("failed", "pre-migrate", blockers=[_block(error.code, error.detail)])

    try:
        # The caller only carries the identifier.  The authority is the record
        # the engine wrote at authorize time, authenticated with its own key;
        # a fabricated or edited ``authorized`` document is never accepted.
        supplied = _require_object(request["transaction"], "transaction")
        transaction_id = supplied.get("transaction_id")
        if not isinstance(transaction_id, str) or not TRANSACTION_ID.fullmatch(transaction_id):
            raise refuse("transaction.invalid", "the transaction identifier is malformed")
        transaction = _load_persisted_transaction(state_dir, transaction_id, now=now)
        if transaction["phase"] != "authorized":
            raise refuse("transaction.invalid",
                         "apply needs the image-phase authorization, not a manifest-only decision")
    except UpdateError as error:
        return _apply_report("failed", "pre-migrate", blockers=[_block(error.code, error.detail)])

    target_version = transaction["target"].get("version")
    try:
        store = load_trust_store(resolve_inside(product_root, request["trust_store"], "request.trust_store"),
                                 now=now)
        manifest = verify_manifest_signature(
            resolve_inside(product_root, request["manifest"], "request.manifest"),
            resolve_inside(product_root, request["signature"], "request.signature"), store, now=now)
        blockers = []
        if manifest["production_authorization"] != "AUTHORIZED":
            blockers.append(_block("policy.release_not_authorized",
                                   "release is not production-authorized"))
        if manifest["release_status"] != "PRODUCTION RELEASE":
            blockers.append(_block("policy.release_not_production", "release is a test package"))
        if blockers:
            return _apply_report("failed", "pre-migrate", blockers=blockers,
                                 target_version=manifest["version"])
        _rebind_apply(request, product_root, transaction, manifest, store, now, state_dir=state_dir)
    except UpdateError as error:
        return _apply_report("failed", "pre-migrate", blockers=[_block(error.code, error.detail)],
                             target_version=target_version)

    # A transaction is single use.  The marker lives inside the update data
    # folder (mounted writable for apply only) and is created exclusively, so a
    # replayed request can never migrate twice.
    if state_dir is None:
        return _apply_report("failed", "pre-migrate",
                             blockers=[_block("transaction.invalid",
                                              "the update run folder is not established")],
                             target_version=manifest["version"])
    try:
        _consume_transaction(state_dir, transaction)
    except UpdateError as error:
        return _apply_report("failed", "pre-migrate", blockers=[_block(error.code, error.detail)],
                             target_version=manifest["version"])

    runner = BenchRunner(_text(request["bench"], "request.bench", maximum=512), sites_dir, timeout=timeout)

    counts_before: dict[str, int | None] = {}
    apps_before: list[str] = []
    fees_total_before: str | None = None
    fees_total_after: str | None = None
    hashes_before: dict[str, str] = {}
    hashes_after: dict[str, str] = {}
    try:
        apps_before = runner.list_apps(SITE_NAME)
        counts_before = _strict_census(runner.census(SITE_NAME), "before")
        fees_total_before = runner.fees_total(SITE_NAME)
        hashes_before = _strict_hashes(runner.census_hashes(SITE_NAME), "before")
        orphans_before = runner.orphans(SITE_NAME)
    except UpdateError as error:
        return _apply_report("failed", "pre-migrate", blockers=[_block(error.code, error.detail)],
                             counts_before=counts_before, apps_before=apps_before,
                             census_hashes_before=hashes_before,
                             target_version=manifest["version"])

    if manifest["database"]["migration"] == "supported":
        try:
            for _ in range(migrate_replays):
                _live_identity(request, manifest, transaction=transaction)
                runner.migrate(SITE_NAME)
        except UpdateError as error:
            return _apply_report("failed", "migrating", blockers=[_block(error.code, error.detail)],
                                 counts_before=counts_before, apps_before=apps_before,
                                 target_version=manifest["version"])

    try:
        apps_after = runner.list_apps(SITE_NAME)
        counts_after = _strict_census(runner.census(SITE_NAME), "after")
        fees_total_after = runner.fees_total(SITE_NAME)
        hashes_after = _strict_hashes(runner.census_hashes(SITE_NAME), "after")
        orphans_after = runner.orphans(SITE_NAME)
        pages = runner.role_desk_pages(SITE_NAME)
    except UpdateError as error:
        return _apply_report("failed", "verify-data", blockers=[_block(error.code, error.detail)],
                             counts_before=counts_before, apps_before=apps_before,
                             census_hashes_before=hashes_before,
                             census_hashes_after=hashes_after,
                             target_version=manifest["version"])

    for doctype in CENSUS_DOCTYPES:
        before = counts_before[doctype]
        after = counts_after[doctype]
        if after < before:
            blockers.append(_block("apply.records_lost",
                                   f"{doctype}: {before} before, {after} after the migration"))
    if fees_total_before is not None and fees_total_after != fees_total_before:
        blockers.append(_block("apply.records_lost",
                               "Fees grand_total sum changed: "
                               f"{fees_total_before} before, {fees_total_after} after the migration"))
    for doctype in CENSUS_DOCTYPES:
        if hashes_after[doctype] != hashes_before[doctype]:
            blockers.append(_block(
                "apply.records_lost",
                f"{doctype}: per-record content changed during the migration"))
    lost_apps = [app for app in apps_before if app not in apps_after]
    missing_apps = [app for app in REQUIRED_APPS if app not in apps_after]
    if lost_apps or missing_apps:
        blockers.append(_block("apply.apps_missing",
                               "missing applications: " + ",".join(sorted(set(lost_apps + missing_apps)))))
    for table, before in orphans_before.items():
        after = orphans_after.get(table)
        if not isinstance(after, int) or after > before:
            blockers.append(_block("apply.identity_mismatch",
                                   f"{table}: {before} orphaned rows before, {after} after the migration"))
    lost_pages = [page for page in ROLE_DESK_PAGES if page not in pages]
    if lost_pages:
        blockers.append(_block("apply.role_desk_missing", "missing role desks: " + ",".join(lost_pages)))
    try:
        _live_identity(request, manifest, transaction=transaction)
    except UpdateError as error:
        blockers.append(_block(error.code, error.detail))
    status = "succeeded" if not blockers else "failed"
    return _apply_report(status, "verified" if status == "succeeded" else "verify-data",
                         blockers=blockers, counts_before=counts_before, counts_after=counts_after,
                         apps_before=apps_before, apps_after=apps_after, role_pages=pages,
                         fees_total_before=fees_total_before, fees_total_after=fees_total_after,
                         census_hashes_before=hashes_before, census_hashes_after=hashes_after,
                         target_version=manifest["version"])


def _strict_census(values: object, phase: str) -> dict[str, int]:
    """Every mandatory business count must be a real, non-negative integer.

    A missing count is not evidence of preservation, so it fails the update
    before any migration instead of being treated as success.
    """
    if not isinstance(values, Mapping):
        raise refuse("apply.counts_unavailable", f"the {phase}-migration census is unavailable")
    required: dict[str, int] = {}
    for doctype in CENSUS_DOCTYPES:
        value = values.get(doctype)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise refuse("apply.counts_unavailable",
                         f"the {phase}-migration count for {doctype} is unavailable")
        required[doctype] = value
    return required


def _strict_hashes(values: object, phase: str) -> dict[str, str]:
    """Every census hash must be a real 64-hex digest.

    A missing or malformed hash is not evidence of preservation, so it
    fails the update before any migration instead of being treated as
    success, exactly like a missing count.
    """
    if not isinstance(values, Mapping):
        raise refuse("apply.counts_unavailable",
                     f"the {phase}-migration census hashes are unavailable")
    required: dict[str, str] = {}
    for doctype in CENSUS_DOCTYPES:
        value = values.get(doctype)
        if not isinstance(value, str) or not HEX64.fullmatch(value):
            raise refuse("apply.counts_unavailable",
                         f"the {phase}-migration census hash for {doctype} is unavailable")
        required[doctype] = value
    return required


def _rebind_apply(request: Mapping[str, object], product_root: Path, transaction: dict,
                  manifest: dict, store: dict, now: datetime, *, state_dir: Path | None = None) -> None:
    """Prove the apply request acts on exactly the authorized transaction."""
    target = transaction["target"]
    if target.get("manifest_sha256") != manifest.get("raw_sha256"):
        raise refuse("transaction.mismatch", "the signed manifest changed after authorization")
    for name, value in (("version", manifest["version"]),
                        ("release_sequence", manifest["release_sequence"]),
                        ("source_revision", manifest["source_revision"])):
        if target.get(name) != value:
            raise refuse("transaction.mismatch", f"the authorized {name} does not match the manifest")
    migration = transaction["migration"]
    if (migration.get("mode") != manifest["database"]["migration"]
            or migration.get("target_schema_version") != manifest["database"]["target_schema_version"]):
        raise refuse("transaction.mismatch", "the authorized migration plan does not match the release")

    archive = resolve_inside(product_root, request["archive"], "request.archive")
    if sha256_file(archive) != target.get("archive_sha256"):
        raise refuse("apply.archive_mismatch", "the image archive changed after authorization")
    identity = inspect_image_archive(archive, expected=manifest["image"], verify_layers=True)
    if (identity["archive_sha256"] != target.get("archive_sha256")
            or identity["size_bytes"] != target.get("archive_size_bytes")
            or identity["config_digest"] != target.get("image_config_digest")
            or identity["runtime_id"] != target.get("image_runtime_id", target.get("image_config_digest"))
            or (target.get("image_rootfs_layers") is not None and identity["rootfs_layers"] != target["image_rootfs_layers"])):
        raise refuse("apply.archive_mismatch", "the image identity does not match the authorized release")

    evidence = transaction["evidence"]
    # A release that needs no backup and no recovery authorization carries
    # None evidence for both: there is no receipt or authorization document
    # to rebind, and resolving an empty request path would dead-end the
    # apply. Only rebind evidence the authorize phase actually recorded.
    if evidence.get("backup_receipt_sha256") is not None:
        receipt_path = resolve_inside(product_root, request["backup_receipt"], "request.backup_receipt")
        if sha256_file(receipt_path) != evidence.get("backup_receipt_sha256"):
            raise refuse("apply.evidence_mismatch", "the backup receipt changed after authorization")
        # Default exactly as _evaluate does: an omitted backup_dir means the
        # site's own backup folder, not a KeyError.
        if request.get("backup_dir"):
            backup_dir = resolve_inside(product_root, request["backup_dir"], "request.backup_dir")
        else:
            backup_dir = product_root / "data" / "sites" / SITE_NAME / "private" / "backups"
        validate_backup_receipt(
            receipt_path, site=SITE_NAME, backup_dir=backup_dir,
            product_root=product_root, now=now,
            max_age_hours=manifest["requirements"]["backup_max_age_hours"])
    if evidence.get("recovery_authorization_sha256") is not None:
        authorization_path = resolve_inside(product_root, request["recovery_authorization"],
                                            "request.recovery_authorization")
        if sha256_file(authorization_path) != evidence.get("recovery_authorization_sha256"):
            raise refuse("apply.evidence_mismatch", "the recovery authorization changed after authorization")
    if evidence.get("recovery_authorization_sha256") is not None and evidence.get("authorization_mode") in OWNER_POLICY_MODES:
        policy = validate_owner_update_policy(
            product_root, store, manifest, installed=transaction["installed"],
            host_identity=transaction["host_identity"], now=now)
        revalidated = validate_owner_update_approval(
            authorization_path,
            _unlinked_product_path(product_root, request["recovery_signature"], "Owner approval signature"),
            store, policy=policy, manifest=manifest, product_root=product_root,
            receipt_sha256=evidence["backup_receipt_sha256"], now=now, state_dir=state_dir)
        for key in ("request_id", "authorization_mode", "signature_sha256", "policy_sha256",
                    "policy_signature_sha256", "restore_evidence_sha256", "separate_key_custody_verified"):
            expected_key = "recovery_request_id" if key == "request_id" else key
            if revalidated[key] != evidence.get(expected_key):
                raise refuse("apply.evidence_mismatch", "Owner authorization evidence changed after authorization")
    elif evidence.get("recovery_authorization_sha256") is not None:
        if not request.get("recovery_signature_2"):
            raise refuse("preflight.recovery.approval_missing",
                         "the second recovery approval signature is missing at apply time")
        revalidated = validate_recovery_authorization(
            authorization_path,
            resolve_inside(product_root, request["recovery_signature"], "request.recovery_signature"),
            store, site=SITE_NAME, receipt_sha256=evidence.get("backup_receipt_sha256"), now=now,
            max_age_hours=manifest["requirements"]["recovery_max_age_hours"],
            signature_path_2=resolve_inside(product_root, request["recovery_signature_2"],
                                            "request.recovery_signature_2"))
        if revalidated.get("request_id") != evidence.get("recovery_request_id"):
            raise refuse("apply.evidence_mismatch",
                         "the recovery request changed after authorization")

    host_service = _validate_host_service_archive(
        product_root, manifest, resolve_inside(product_root, request["manifest"], "request.manifest"))
    if host_service is not None:
        if (host_service["plan_sha256"] != evidence.get("host_service_plan_sha256")
                or host_service["archive_sha256"] != evidence.get("host_service_archive_sha256")):
            raise refuse("apply.evidence_mismatch", "host servicing plan changed after authorization")

    # No host, installed-image or journal snapshot is accepted in apply JSON.
    # Query the independently authenticated broker after all evidence hashing.
    _live_identity(request, manifest, transaction=transaction)


def _consume_transaction(state_dir: Path, transaction: dict) -> None:
    """Record the transaction as used in the durable state; refuse a replay.

    The marker lives in the engine's durable state folder, which is shared by
    every update run on this PC, so a replay from a later run folder is refused
    before any migration.  A replay would otherwise need a fresh authorization,
    which needs every piece of evidence again.
    """
    # A recovery approval is single-use for the whole update attempt, not
    # merely for one transaction phase: once apply starts, the request id is
    # spent even if the migration then fails, so a retry needs fresh
    # approvals from both approvers.  A later preflight with the same
    # request id is refused by validate_recovery_authorization.
    request_id = (transaction.get("evidence") or {}).get("recovery_request_id")
    if request_id:
        recovery_folder = state_dir / RECOVERY_CONSUMED_DIR
        try:
            recovery_folder.mkdir(parents=True, exist_ok=True)
            recovery_marker = recovery_folder / (request_id + ".json")
            _write_private_file_exclusive(recovery_marker, (json.dumps({
                "schema_version": 1,
                "document_type": "toefl-house-erp-recovery-request-use",
                "request_id": request_id,
                "consumed_utc": parse_utc_iso(datetime.now(timezone.utc)),
                "transaction_id": transaction["transaction_id"],
            }, sort_keys=True) + "\n").encode("utf-8"))
        except FileExistsError:
            raise refuse("transaction.replayed", "this recovery request was already used") from None
        except OSError:
            raise refuse("transaction.invalid",
                         "the recovery request could not be recorded; nothing was migrated") from None
    # Consume the recovery approval before the transaction marker. If the
    # process crashes between writes, the approval must remain spent;
    # otherwise a new transaction could reuse the same two signatures.
    # Both markers are created exclusively with mode 0o600 and fsynced with
    # their directory, so a power loss cannot lose a "spent" marker and
    # allow a replay.
    folder = state_dir / TRANSACTION_CONSUMED_DIR
    try:
        folder.mkdir(parents=True, exist_ok=True)
        marker = folder / (transaction["transaction_id"] + ".json")
        _write_private_file_exclusive(marker, (json.dumps({
            "schema_version": 1,
            "document_type": "toefl-house-erp-update-transaction-use",
            "transaction_id": transaction["transaction_id"],
            "consumed_utc": parse_utc_iso(datetime.now(timezone.utc)),
            "target_version": transaction["target"].get("version"),
        }, sort_keys=True) + "\n").encode("utf-8"))
    except FileExistsError:
        raise refuse("transaction.replayed", "this update transaction was already used") from None
    except OSError:
        raise refuse("transaction.invalid",
                     "the update transaction could not be recorded; nothing was migrated") from None

def _apply_report(status: str, phase: str, *, blockers: list[dict] | None = None,
                  counts_before: dict | None = None, counts_after: dict | None = None,
                  apps_before: list | None = None, apps_after: list | None = None,
                  role_pages: list | None = None, target_version: str | None = None,
                  fees_total_before: str | None = None,
                  fees_total_after: str | None = None,
                  census_hashes_before: dict | None = None,
                  census_hashes_after: dict | None = None) -> dict:
    return {
        "schema_version": ENGINE_SCHEMA_VERSION,
        "document_type": DOCUMENT_RESPONSE,
        "action": "apply",
        "status": status,
        "decision": "allow" if status == "succeeded" else "refuse",
        "phase": phase,
        "blockers": blockers or [],
        "warnings": [],
        "counts_before": counts_before or {},
        "counts_after": counts_after or {},
        "apps_before": apps_before or [],
        "apps_after": apps_after or [],
        "role_desk_pages": role_pages or [],
        "fees_total_before": fees_total_before,
        "fees_total_after": fees_total_after,
        "census_hashes_before": census_hashes_before or {},
        "census_hashes_after": census_hashes_after or {},
        "target_version": target_version,
        "transaction_outcome": ("completed" if status == "succeeded"
                                else ("recovery-required"
                                      if phase in ("migrating", "verify-data") else "safe-abort")),
    }


# --------------------------------------------------------------------------
# Provider/CI bundle verification (same rules the customer updater applies)
# --------------------------------------------------------------------------

def verify_release(request: Mapping[str, object], *, now: datetime) -> dict:
    request = _require_object(request, "request")
    _require_exact_keys(request, ("action", "product_root", "trust_store", "manifest", "signature",
                                  "archive", "verify_layers"),
                        ("action", "product_root", "trust_store", "manifest", "signature", "archive"),
                        "request")
    if request["action"] != "verify-release":
        raise refuse("engine.request_invalid", "request action is not verify-release")
    product_root = Path(_text(request["product_root"], "request.product_root", maximum=1024))
    store = load_trust_store(resolve_inside(product_root, request["trust_store"], "request.trust_store"),
                             now=now)
    manifest = verify_manifest_signature(
        resolve_inside(product_root, request["manifest"], "request.manifest"),
        resolve_inside(product_root, request["signature"], "request.signature"), store, now=now)
    # The ``verify_layers`` request flag is accepted for compatibility but
    # never honoured as an opt-out: a ``verified`` answer must always mean
    # the layer contents matched the signed config's diff_ids.
    identity = inspect_image_archive(
        resolve_inside(product_root, request["archive"], "request.archive"),
        expected=manifest["image"], verify_layers=True)
    return {
        "schema_version": ENGINE_SCHEMA_VERSION,
        "document_type": DOCUMENT_RESPONSE,
        "action": "verify-release",
        "status": "verified",
        "decision": "allow",
        "blockers": [],
        "warnings": [],
        "target": {
            "version": manifest["version"],
            "release_sequence": manifest["release_sequence"],
            "source_revision": manifest["source_revision"],
            "release_status": manifest["release_status"],
            "production_authorization": manifest["production_authorization"],
            "signing_key_id": manifest["signature"]["key_id"],
            "image": identity,
        },
    }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def run(request: Mapping[str, object], *, now: datetime | None = None,
        state_dir: Path | None = None) -> tuple[dict, int]:
    now = now or datetime.now(timezone.utc)
    action = request.get("action") if isinstance(request, Mapping) else None
    try:
        if action == "preflight":
            response = preflight(request, now=now, state_dir=state_dir)
            return response, 0 if response["decision"] == "allow" else 3
        if action == "apply":
            response = apply_update(request, now=now, state_dir=state_dir)
            return response, 0 if response["status"] == "succeeded" else 5
        if action == "recheck":
            response = recheck(request, now=now, state_dir=state_dir)
            return response, 0 if response["decision"] == "allow" else 3
        if action == "authorize":
            response = authorize(request, now=now, state_dir=state_dir)
            return response, 0 if response["decision"] == "allow" else 3
        if action == "verify-release":
            return verify_release(request, now=now), 0
        raise refuse("engine.request_invalid", "unsupported action")
    except UpdateError as error:
        if error.code == "engine.request_invalid":
            status = 4
        elif action == "apply":
            status = 5
        else:
            status = 3
        return _error_response(action, error.code, error.detail), status
    except Exception as error:  # never leak internals to the customer UI
        return _error_response(action, "engine.unexpected", type(error).__name__), 5


def _error_response(action: object, code: str, detail: str) -> dict:
    if code not in MESSAGE_CODES:
        code, detail = "engine.unexpected", ""
    return {
        "schema_version": ENGINE_SCHEMA_VERSION,
        "document_type": DOCUMENT_RESPONSE,
        "action": action if isinstance(action, str) else None,
        "status": "failed",
        "decision": "refuse",
        "blockers": [{"code": code, "detail": detail[:400]}],
        "warnings": [],
        "current": {"version": None, "release_sequence": None, "source_revision": None},
        "target": None,
        "plan": None,
    }


def _read_request(arguments: argparse.Namespace) -> dict:
    path_value = arguments.request or os.environ.get("TH_UPDATE_REQUEST", "")
    if not path_value:
        raise refuse("engine.request_invalid", "no request document was supplied")
    path = Path(path_value)
    try:
        size = path.stat().st_size
    except OSError:
        raise refuse("engine.request_invalid", "the request document is missing") from None
    if path.is_symlink() or not path.is_file() or size > MAX_JSON_BYTES:
        raise refuse("engine.request_invalid", "the request document is missing or too large")
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        raise refuse("engine.request_invalid", "the request document is not valid JSON") from None
    if not isinstance(request, dict):
        raise refuse("engine.request_invalid", "the request document must be an object")
    return request


def _write_response(arguments: argparse.Namespace, response: dict) -> None:
    text = json.dumps(response, indent=2, sort_keys=True) + "\n"
    path_value = arguments.response or os.environ.get("TH_UPDATE_RESPONSE", "")
    if not path_value:
        sys.stdout.write(text)
        return
    target = Path(path_value)
    temporary = target.with_name(target.name + ".partial")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, target)


def verify_institute_channel(directory: Path, *, now: datetime) -> None:
    """Verify enrollment metadata only. No state, socket, credentials or site access."""
    def source(name: str) -> Path:
        return resolve_inside(directory, name, "enrollment input")

    store = load_trust_store(source("trust-store.json"), now=now)
    channel = load_channel_config(source("channel.json"), channel_id="stable")
    if (channel["transport"] != "https"
            or channel["metadata_url"] != "https://github.com/Frotan2/TOFEL-House-ERP/releases/latest/download/index.json"
            or channel["allowed_hosts"] != ("github.com",)
            or set(channel["required_assets"]) != {"update.json", "update.json.sig", "toefl-house-erp-app.tar"}):
        raise refuse("channel.invalid", "unexpected institute channel")
    manifest = verify_manifest_signature(source("update.json"), source("update.json.sig"), store, now=now)
    if (manifest["channel"] != "stable" or manifest["release_status"] != "PRODUCTION RELEASE"
            or manifest["production_authorization"] != "AUTHORIZED"):
        raise refuse("release.manifest.invalid", "institute release is not authorized")
    index = load_json_file(source("index.json"), "release index")
    latest = index.get("latest")
    expected = {
        "version": manifest["version"], "release_sequence": manifest["release_sequence"],
        "source_revision": manifest["source_revision"], "manifest": "update.json",
        "signature": "update.json.sig", "archive": "toefl-house-erp-app.tar",
        "archive_sha256": manifest["image"]["sha256"], "archive_size_bytes": manifest["image"]["size_bytes"],
    }
    if (index.get("schema_version") != 1
            or index.get("document_type") != "toefl-house-erp-update-index"
            or index.get("product") != PRODUCT or index.get("channel") != "stable"
            or not isinstance(latest, dict) or any(latest.get(k) != v for k, v in expected.items())):
        raise refuse("release.manifest.invalid", "index differs from signed manifest")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TOEFL House ERP safe update engine")
    parser.add_argument("--request", default="")
    parser.add_argument("--response", default="")
    parser.add_argument("--state-dir", default="",
                        help="durable engine state folder (defaults to the request folder)")
    parser.add_argument("--self-check", action="store_true",
                        help="validate the engine and its message catalog, then exit")
    parser.add_argument("--verify-institute-channel", action="store_true",
                        help="verify the read-only enrollment mount and exit")
    arguments = parser.parse_args(argv)
    if arguments.verify_institute_channel:
        if arguments.request or arguments.response or arguments.state_dir or arguments.self_check:
            return 4
        try:
            verify_institute_channel(Path("/enrollment"), now=datetime.now(timezone.utc))
        except Exception:
            # No attacker-controlled contents or secret material in the host log.
            sys.stderr.write("Institute channel verification refused\n")
            return 3
        sys.stdout.write("TH_INSTITUTE_CHANNEL_VERIFIED\n")
        return 0
    if arguments.self_check:
        invalid = [code for code in MESSAGE_CODES if not SAFE_TOKEN.fullmatch(code)]
        if invalid:
            sys.stderr.write("invalid message codes\n")
            return 5
        sys.stdout.write(json.dumps({"status": "ok", "engine_schema": ENGINE_SCHEMA_VERSION,
                                     "message_codes": len(MESSAGE_CODES)}, sort_keys=True) + "\n")
        return 0
    try:
        request = _read_request(arguments)
    except UpdateError as error:
        _write_response(arguments, _error_response(None, error.code, error.detail))
        return 4
    # The engine writes only inside its durable state folder.  The Windows
    # updater mounts a persistent one and passes --state-dir; when it is not
    # supplied the request folder is used so a direct CLI run still works.
    request_path = arguments.request or os.environ.get("TH_UPDATE_REQUEST", "")
    state_dir_value = arguments.state_dir or os.environ.get("TH_UPDATE_STATE_DIR", "")
    if state_dir_value:
        state_dir = Path(state_dir_value)
    elif request_path:
        state_dir = Path(request_path).resolve().parent
    else:
        state_dir = None
    response, code = run(request, state_dir=state_dir)
    _write_response(arguments, response)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
