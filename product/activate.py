#!/usr/bin/env python3
"""Owner-operated site-mode switch (not production release authorization).

Runs inside the ``web`` container and performs the guarded lifecycle
procedure from docs/engineering/LAUNCH-RUNBOOK.md so the Owner double-clicks
instead of typing Bench/Docker commands. It changes no release gate:

* The trust boundary stays server file access — the operational-mode triple is
  written to site_config.json from inside the container, never over HTTP.
* Release authorization remains REJECT until independently qualified evidence
  and Owner/non-engineering gates pass; PRODUCTION site mode is not approval.
* Every hard gate is verified against the app's own resolver
  (toefl_house.security.site_mode / record_synthetic_flag / policy mirror).
* Any failed gate restores the pre-activation site_config backup, so the
  site ends REFUSED rather than half-activated.

Commands:
  status                          print the current site mode
  activate --confirm SITE         runbook steps 0-6 (refuses without a fresh backup)
  internal-context --confirm SITE show the factory installation and backup identity
  internal-enrollment --confirm SITE validate two public key records on stdin
  internal-activate --confirm SITE apply independent approvals and run the activation gates
  customer-activate --confirm SITE apply a developer-authorized factory release after verified backup
  owner-activate --confirm SITE   single-Owner activation of the internal Setup EXE installation
                                  (Owner credentials as JSON on stdin; Owner decision 2026-11-28)
  setup-status                    first-run progress as JSON (setup, Owner, backup, mode)
  setup-institute --confirm SITE  native setup wizard: institute and Course Owner (JSON on stdin)
  setup-recovery-kit --confirm SITE  create the Owner's encrypted recovery kit (JSON on stdin)
  setup-backup --confirm SITE     save the guided backup settings and turn backup on (JSON on stdin)
  deactivate --confirm SITE       runbook step 8 (rollback to REFUSED)
  fee-item --confirm SITE CODE    runbook step 7 (existing native Item only)
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata

_PRODUCT_DIR = Path(__file__).resolve().parent
if str(_PRODUCT_DIR) not in sys.path:
    sys.path.insert(0, str(_PRODUCT_DIR))
from native_gpg import (ReceiptAuthenticationError,
                        read_backup_secret_from_site_config,
                        verify_backup_receipt_authentication)
import time
from datetime import datetime, timezone

BENCH_DIR = Path(os.environ.get("BENCH_DIR", "/home/frappe/bench"))
SITES_DIR = BENCH_DIR / "sites"
SITE_NAME = os.environ.get("SITE_NAME", "toeflhouse.localhost")
ENV_PYTHON = BENCH_DIR / "env" / "bin" / "python"

SYNTHETIC_SITES = {"placement-test.localhost", "placement-second.localhost"}
ACTIVE_KEY = "toefl_house_production_active"
SITE_KEY = "toefl_house_production_site"
INTERNAL_CATALOG_SITE_KEY = "toefl_house_internal_catalog_site"
CUSTOMER_RELEASE_ID_KEY = "toefl_house_customer_release_id"
FEE_ITEM_KEY = "toefl_house_placement_fee_item"
SYNTHETIC_KEYS = ("toefl_house_synthetic_only", "allow_tests")
BACKUP_MAX_AGE_SECONDS = 24 * 3600
PRICE_LIST = "TOEFL House Standard"
PRODUCTION_AUTHORIZATION = "REJECT"
ACTIVATION_DIR = Path(os.environ.get("TOEFL_HOUSE_ACTIVATION_DIR", "/run/activation"))
BACKUP_RECEIPT_PATH = ACTIVATION_DIR / "backup-receipt.json"
EXPECTED_BACKUP_ROLES = {
    "database": "-database-enc.sql.gz",
    "public_files": "-files-enc.tar",
    "private_files": "-private-files-enc.tar",
    "recovery_config": "-site-config.gpg",
}
RETENTION_PRESERVE_ALL = "Preserve all valid backup sets"
RETENTION_DELETE_BEYOND_KEEP = "Delete valid older sets beyond keep count"
EXPECTED_RETENTION_BEHAVIORS = frozenset({
    RETENTION_PRESERVE_ALL,
    RETENTION_DELETE_BEYOND_KEEP,
})
LINUX_SCHEDULER = "systemd"
LINUX_TIMER_NAME = "toefl-house-erp-backup.timer"
_LINUX_ABS_PATH = re.compile(r"/[A-Za-z0-9._/-]{1,4095}\Z")


class Refused(Exception):
    """A precondition or gate failed; the message is shown to the Owner."""


# -- pure helpers (unit-tested offline) ------------------------------------

def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_utc(value: object) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise Refused("backup receipt has no UTC creation time")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise Refused("backup receipt has an invalid UTC creation time") from exc
    if parsed.tzinfo is None:
        raise Refused("backup receipt creation time must include a timezone")
    return parsed.astimezone(timezone.utc)


def _strict_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _validate_linux_backup_profile(receipt: dict) -> None:
    """Validate the platform-native Linux scheduled-backup attestation.

    The Linux equivalent of the separate local drive plus the attested
    Windows scheduled task: distinct absolute site/backup paths on distinct
    filesystems, and a systemd timer installed and enabled by the guarded
    Linux backup runner, which ran the backup itself.
    """
    if receipt.get("platform") != "linux":
        raise Refused("backup receipt declares an unsupported backup platform")
    if receipt.get("scheduler") != LINUX_SCHEDULER:
        raise Refused("backup receipt does not attest platform-native systemd scheduling")
    if receipt.get("timer_name") != LINUX_TIMER_NAME:
        raise Refused("the qualified Linux backup timer is not attested")
    if receipt.get("timer_state") != "enabled":
        raise Refused("the Linux backup timer is not attested enabled")
    if receipt.get("launched_by_systemd") is not True:
        raise Refused("backup did not run under the qualified Linux backup timer")
    evidence = receipt.get("scheduler_evidence")
    if (not isinstance(evidence, dict) or set(evidence) != {
            "version", "invocation_id", "trigger_unit", "trigger_monotonic_us",
            "service_start_monotonic_us"} or type(evidence.get("version")) is not int
            or evidence["version"] != 1
            or not isinstance(evidence.get("invocation_id"), str)
            or not re.fullmatch(r"[a-f0-9]{32}", evidence["invocation_id"])
            or evidence["invocation_id"] == "0" * 32
            or evidence.get("trigger_unit") != LINUX_TIMER_NAME):
        raise Refused("the qualified Linux timer invocation is not attested")
    trigger = evidence.get("trigger_monotonic_us")
    start = evidence.get("service_start_monotonic_us")
    if (type(trigger) is not int or type(start) is not int
            or not 0 < trigger <= start < 2**64):
        raise Refused("the qualified Linux timer trigger time is not attested")
    if receipt.get("retention_behavior") != RETENTION_PRESERVE_ALL:
        raise Refused("Linux backup retention deletion is not qualified")
    source_path = receipt.get("source_path")
    backup_path = receipt.get("backup_path")
    for value, label in ((source_path, "site data"), (backup_path, "backup")):
        if (not isinstance(value, str) or not _LINUX_ABS_PATH.fullmatch(value)
                or os.path.normpath(value) != value or value.endswith("/")):
            raise Refused(f"backup receipt has no valid absolute {label} path")
    if os.path.normpath(source_path) == os.path.normpath(backup_path):
        raise Refused("backup must be on a separate filesystem from the site data")
    devices = []
    for value, label in ((receipt.get("source_device"), "site"),
                         (receipt.get("backup_device"), "backup")):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise Refused(f"backup receipt has no valid {label} filesystem identity")
        devices.append(value)
    if devices[0] == devices[1]:
        raise Refused("site data and backup must be on separate filesystems")


def read_backup_receipt(path: Path | None = None, *, expected_sha256: str | None = None) -> dict | None:
    path = path or BACKUP_RECEIPT_PATH
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 64 * 1024:
            raise Refused("backup receipt is unexpectedly large")
        raw = path.read_bytes()
        if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise Refused("the approved backup receipt has changed")
        value = json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=_strict_json_object,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()))
    except Refused:
        raise
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise Refused("backup receipt is unreadable") from exc
    if not isinstance(value, dict):
        raise Refused("backup receipt must be a JSON object")
    return value


def _validate_backup_receipt(site: str, receipt: object, now: float,
                             backup_dir: Path | None = None,
                             backup_secret: str | None = None) -> dict:
    if not isinstance(receipt, dict) or receipt.get("schema_version") != 1:
        raise Refused("a current verified encrypted backup receipt is required")
    if backup_secret is None:
        try:
            backup_secret = read_backup_secret_from_site_config(
                SITES_DIR / site / "site_config.json")
        except ReceiptAuthenticationError:
            raise Refused("site backup key is unavailable to authenticate the backup receipt") from None
    try:
        verify_backup_receipt_authentication(receipt, backup_secret)
    except ReceiptAuthenticationError:
        raise Refused("backup receipt authenticity could not be verified") from None
    if receipt.get("source_site") != site:
        raise Refused("backup receipt belongs to a different site")
    if receipt.get("encrypted") is not True or receipt.get("verified") is not True:
        raise Refused("backup receipt does not prove encryption and verification")
    if receipt.get("automation_ready") is not True:
        raise Refused("Owner backup schedule and retention are not configured")

    platform = receipt.get("platform")
    if platform is None:
        source_drive = receipt.get("source_drive")
        backup_drive = receipt.get("backup_drive")
        if not isinstance(source_drive, str) or not re.fullmatch(r"[A-Za-z]:", source_drive):
            raise Refused("backup receipt has no valid local source drive")
        if not isinstance(backup_drive, str) or not re.fullmatch(r"[A-Za-z]:", backup_drive):
            raise Refused("backup receipt has no valid separate local backup drive")
        if source_drive.upper() == backup_drive.upper():
            raise Refused("backup must be on a separate local drive")
    else:
        _validate_linux_backup_profile(receipt)

    created = _parse_utc(receipt.get("created_utc"))
    age = datetime.fromtimestamp(now, timezone.utc) - created
    if age.total_seconds() < -300:
        raise Refused("backup receipt timestamp is in the future")
    if age.total_seconds() > BACKUP_MAX_AGE_SECONDS:
        raise Refused("a verified encrypted backup from the last 24 hours is required")

    backup_set = receipt.get("backup_set")
    if (not isinstance(backup_set, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}", backup_set)):
        raise Refused("backup receipt has an invalid backup-set identity")
    manifest_hash = receipt.get("manifest_sha256")
    if not isinstance(manifest_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", manifest_hash):
        raise Refused("backup receipt has no valid manifest digest")
    if not re.fullmatch(r"[a-f0-9]{64}", str(receipt.get("policy_hash", ""))):
        raise Refused("backup receipt has no current Owner backup-policy identity")
    if not re.fullmatch(r"[a-f0-9]{64}", str(receipt.get("recovery_key_sha256", ""))):
        raise Refused("backup receipt has no public recovery-key identity")
    schedule = receipt.get("schedule_time")
    if not isinstance(schedule, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", schedule):
        raise Refused("backup receipt has no valid Owner-selected nightly schedule")
    retention = receipt.get("retention_versions")
    if isinstance(retention, bool) or not isinstance(retention, int) or retention < 2:
        raise Refused("backup receipt has no valid multi-version retention policy")
    retention_behavior = receipt.get("retention_behavior")
    if (not isinstance(retention_behavior, str)
            or retention_behavior not in EXPECTED_RETENTION_BEHAVIORS):
        raise Refused("backup receipt has no explicit Owner-approved retention behavior")
    if platform is None:
        if receipt.get("task_name") != "TOEFL House ERP Backup":
            raise Refused("Windows scheduled backup task is not attested")

    artifacts = receipt.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) != len(EXPECTED_BACKUP_ROLES):
        raise Refused("backup receipt does not contain the complete encrypted backup set")
    artifact_dir = backup_dir or SITES_DIR / site / "private" / "backups"
    try:
        plaintext_sidecar = next(artifact_dir.glob("*-site_config_backup*.json"), None)
    except OSError as exc:
        raise Refused("could not inspect the native backup folder for plaintext site-config sidecars") from exc
    if plaintext_sidecar is not None:
        raise Refused("a plaintext Frappe site-config backup sidecar remains in the native backup folder")
    by_role = {}
    for item in artifacts:
        if not isinstance(item, dict):
            raise Refused("backup receipt contains an invalid artifact entry")
        role = item.get("role")
        if not isinstance(role, str) or role not in EXPECTED_BACKUP_ROLES or role in by_role:
            raise Refused("backup receipt contains an unexpected or duplicate artifact")
        expected_name = backup_set + EXPECTED_BACKUP_ROLES[role]
        if item.get("name") != expected_name:
            raise Refused("backup receipt artifact name does not match its role")
        expected_hash = item.get("sha256")
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_hash):
            raise Refused(f"backup receipt has no valid SHA-256 digest for {role}")
        size = item.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise Refused(f"backup receipt has an invalid size for {role}")
        path = artifact_dir / expected_name
        if path.is_symlink() or not path.is_file():
            raise Refused(f"verified backup artifact is missing or unsafe: {expected_name}")
        if path.stat().st_size != size or _digest_file(path) != expected_hash:
            raise Refused(f"verified backup artifact changed after receipt: {expected_name}")
        by_role[role] = item
    if set(by_role) != set(EXPECTED_BACKUP_ROLES):
        raise Refused("backup receipt is missing an encrypted database or files artifact")
    return receipt


def validate_backup_receipt_for_update(site: str, receipt: object, now: float,
                                       backup_dir: Path | None = None,
                                       backup_secret: str | None = None) -> dict:
    """Public entry point for the safe-update preflight.

    Updates must satisfy exactly the same verified, encrypted, independently
    stored native-backup contract as activation; the update engine reuses this
    validator rather than maintaining a second receipt schema.
    """
    return _validate_backup_receipt(site, receipt, now, backup_dir, backup_secret)


def validate_receipt_policy(receipt: dict, policy: object) -> None:
    if not isinstance(policy, dict) or policy.get("configured") is not True:
        raise Refused("the Course Owner must configure the nightly backup schedule and retention policy")
    for receipt_key in (
            "policy_hash", "schedule_time", "retention_versions",
            "retention_behavior", "recovery_key_sha256"):
        if receipt.get(receipt_key) != policy.get(receipt_key):
            raise Refused("verified backup does not match the current Owner backup policy")


def check_preconditions(site: str, config: dict, receipt: object, now: float,
                        backup_dir: Path | None = None) -> None:
    if site in SYNTHETIC_SITES:
        raise Refused(f"{site} is a qualification hostname and can never be the production site")
    if config.get("db_type", "mariadb") != "mariadb":
        raise Refused("the site does not run on MariaDB")
    for stale in SYNTHETIC_KEYS:
        if stale in config:
            raise Refused(f"test flag {stale} is present in site_config; this site is not a clean production site")
    _validate_backup_receipt(site, receipt, now, backup_dir)


def with_activation(config: dict, site: str) -> dict:
    updated = without_activation(config)
    updated[ACTIVE_KEY] = 1
    updated[SITE_KEY] = site
    return updated


def without_activation(config: dict) -> dict:
    return {key: value for key, value in config.items()
            if key not in (ACTIVE_KEY, SITE_KEY, INTERNAL_CATALOG_SITE_KEY, CUSTOMER_RELEASE_ID_KEY)}


def _recover_interrupted_activation(site: str, config: dict, log=print) -> dict:
    """Roll back the exact state a kill during activate() leaves behind.

    activate() writes the activation triple, then the synthetic flags, then
    removes the flags again; a kill between the second and third writes
    leaves ACTIVE_KEY set plus both synthetic flags. That mixed state
    resolves REFUSED, and check_preconditions then refuses every later
    activation, so the site could never be re-activated without manual
    cleanup. The leftover is unmistakable -- the activation triple names
    this site and both flags carry the values activate() itself writes --
    so rolling it back to the pre-activation state and running the full
    gate sequence again is safe: a failed re-attempt still ends REFUSED,
    and a successful one re-proves every gate including the mixed-mode
    check. Anything else (a lone flag, a flag with value 0, a triple
    naming another site, a qualification hostname) is left untouched for
    check_preconditions to refuse as before.

    The crash window itself cannot be closed by reordering writes: the
    mixed-mode check must write the flags to the live config and probe
    the real resolver, so a kill can always land between the two writes.
    What this closes is the consequence -- the mixed state is now
    recoverable by re-running activate(), instead of terminal.
    """
    if site in SYNTHETIC_SITES:
        return config
    if config.get(ACTIVE_KEY) != 1 or config.get(SITE_KEY) != site:
        return config
    if any(config.get(key) != 1 for key in SYNTHETIC_KEYS):
        return config
    cleaned = {key: value for key, value in config.items()
               if key not in SYNTHETIC_KEYS}
    cleaned = without_activation(cleaned)
    write_config(site, cleaned)
    log("Recovered an interrupted activation: removed the activation triple "
        "and test flags left by a previous run; re-running every gate.")
    return cleaned


def with_synthetic_flags(config: dict) -> dict:
    updated = dict(config)
    for key in SYNTHETIC_KEYS:
        updated[key] = 1
    return updated


def _prove_mixed_mode_refused(site: str) -> None:
    """Prove the mixed-mode gate: with synthetic flags added, the site
    must resolve REFUSED, and with them removed it must return to
    PRODUCTION. This is the same check activate() runs during
    activation; the already-activated branch must re-prove it instead
    of trusting the triple alone (W1). A failed re-proof raises
    Refused and leaves the site triple-only (the flags are removed
    before the check, exactly as in the activation path).
    """
    write_config(site, with_synthetic_flags(read_config(site)))
    mixed = probe(site)["mode"]
    write_config(site, {k: v for k, v in read_config(site).items() if k not in SYNTHETIC_KEYS})
    if mixed != "REFUSED":
        raise Refused(f"mixed-mode check failed: resolved {mixed}, expected REFUSED")
    if probe(site)["mode"] != "PRODUCTION":
        raise Refused("site did not return to PRODUCTION after the mixed-mode check")


def validate_fee_item_code(code: str) -> str:
    code = (code or "").strip()
    if not code or len(code) > 140:
        raise Refused("the Item code is empty or too long")
    if code.startswith("SYN-") or code.startswith("SYNTHETIC"):
        raise Refused("test-fixture Item codes are not accepted on the production site")
    return code


# -- site access -------------------------------------------------------------

def config_path(site: str) -> Path:
    return SITES_DIR / site / "site_config.json"


def read_config(site: str) -> dict:
    try:
        value = json.loads(config_path(site).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise Refused("site_config.json is missing or unreadable") from exc
    if not isinstance(value, dict):
        raise Refused("site_config.json must be a JSON object")
    return value


def write_config(site: str, config: dict) -> None:
    path = config_path(site)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise Refused(f"could not safely write site_config.json: {exc}") from exc


def backup_config(site: str) -> Path:
    # private/ is on the host bind mount; unique private-mode snapshots prevent
    # quick activate/deactivate cycles from overwriting their own recovery copy.
    source = config_path(site)
    target_dir = SITES_DIR / site / "private"
    if not source.is_file():
        raise Refused("site_config.json is missing; cannot preserve activation state")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    target = target_dir / (
        f"site_config.json.{stamp}-{time.time_ns() % 1_000_000_000:09d}.bak")
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output, source.open("rb") as original:
            shutil.copyfileobj(original, output)
        os.chmod(target, 0o600)
    except OSError as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise Refused(f"could not safely preserve site_config.json: {exc}") from exc
    return target


def _restore_saved_config(saved: Path, site: str) -> None:
    """Restore a saved site_config atomically (temp file + os.replace).

    The rollback path must itself survive a kill: ``shutil.copy2`` writes
    the destination in place, so a kill mid-copy leaves a truncated
    site_config.json that no later run can even read. An atomic replace
    leaves either the complete saved bytes or the pre-rollback bytes,
    never a half-written file. The saved bytes are copied verbatim (not
    re-serialized) so the restore is byte-identical to the backup.
    """
    path = config_path(site)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as output, saved.open("rb") as original:
            shutil.copyfileobj(original, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise Refused(f"could not safely restore site_config.json: {exc}") from exc


def list_backups(site: str) -> list[tuple[str, float]]:
    folder = SITES_DIR / site / "private" / "backups"
    if not folder.is_dir():
        return []
    return [(entry.name, entry.stat().st_mtime) for entry in folder.iterdir() if entry.is_file()]


PROBE = r"""
import json, sys
import frappe
frappe.init(site=sys.argv[1], sites_path=".")
frappe.connect()
from toefl_house import security, policy
from toefl_house.operations.owner_configuration import current_backup_policy
result = {"mode": security.site_mode(), "backup_policy": current_backup_policy()}
try:
    result["flag"] = security.record_synthetic_flag()
except Exception:
    result["flag"] = None
if result["mode"] == security.PRODUCTION:
    mirror = True
    for bad in ("SYN-PLACE-1", "SYNTHETIC-X"):
        try:
            policy.validate_family(bad, 1, production=True)
            mirror = False
        except ValueError:
            pass
    try:
        policy.validate_family("FALL-2026-A", 1, production=True)
    except ValueError:
        mirror = False
    result["mirror"] = mirror
if len(sys.argv) > 2:
    code = sys.argv[2]
    result["item"] = bool(frappe.db.exists("Item", code))
    rate = frappe.db.get_value("Item Price", {"item_code": code, "price_list": sys.argv[3],
                                              "selling": 1}, "price_list_rate")
    result["rate"] = float(rate or 0)
frappe.destroy()
print("PROBE" + json.dumps(result))
"""


def probe(site: str, *extra: str) -> dict:
    try:
        completed = subprocess.run(
            [str(ENV_PYTHON), "-c", PROBE, site, *extra], cwd=SITES_DIR,
            text=True, capture_output=True, check=False)
    except Exception:
        raise Refused("site-mode probe could not start; sensitive diagnostics were withheld") from None
    if completed.returncode:
        raise Refused("site-mode probe failed; sensitive diagnostics were withheld")
    for line in completed.stdout.splitlines():
        if line.startswith("PROBE"):
            try:
                return json.loads(line[len("PROBE"):])
            except json.JSONDecodeError:
                raise Refused("site-mode probe returned invalid data; sensitive diagnostics were withheld") from None
    raise Refused("could not read the site mode; sensitive diagnostics were withheld")


# -- commands -----------------------------------------------------------------

def require_confirm(site: str, confirm: str | None) -> None:
    if confirm != site:
        raise Refused(f"confirmation must be the site name ({site})")


def activate(site: str, log=print, *, expected_backup_sha256: str | None = None,
             verified_internal_catalog: bool = False, customer_release_id: str | None = None) -> None:
    config = read_config(site)
    receipt = read_backup_receipt(expected_sha256=expected_backup_sha256)
    # Recovery writes site_config, so it needs the same fresh verified
    # backup the activation itself requires; without one the leftover
    # state is left exactly as found.
    _validate_backup_receipt(site, receipt, time.time())
    config = _recover_interrupted_activation(site, config, log)
    check_preconditions(site, config, receipt, time.time())
    baseline = probe(site)
    validate_receipt_policy(receipt, baseline.get("backup_policy"))
    if baseline["mode"] == "PRODUCTION":
        # A kill between the activation write and the mirror/flag gates
        # leaves exactly this state (activation triple, no flags): the
        # gates were never proven, so "already activated" must re-prove
        # them instead of trusting the triple. A failed re-proof refuses
        # fail-closed -- the site stays PRODUCTION but unproven, and the
        # Owner must deactivate and re-activate; it is never silently
        # accepted and never implicitly (re-)activated here.
        if baseline.get("flag") != 0 or baseline.get("mirror") is not True:
            raise Refused(
                "site mode is PRODUCTION but the activation gates were "
                "never proven for this state (flag/mirror check failed); "
                "deactivate and re-activate to re-prove every gate")
        # Re-prove the mixed-mode gate too (W1): the triple alone never
        # proves it, and a kill after the activation write leaves
        # exactly this state. A failed re-proof refuses fail-closed —
        # the site stays PRODUCTION but unproven, and the Owner must
        # deactivate and re-activate; it is never silently accepted.
        _prove_mixed_mode_refused(site)
        log("Already activated: site mode is PRODUCTION. Nothing changed.")
        return
    if baseline["mode"] != "REFUSED":
        raise Refused(f"site mode is {baseline['mode']}, expected REFUSED before activation")
    saved = backup_config(site)
    log(f"Saved current settings to {saved.name}")
    try:
        write_config(site, with_activation(config, site))
        state = probe(site)
        if state["mode"] != "PRODUCTION" or state["flag"] != 0 or not state.get("mirror"):
            raise Refused(f"activation gates failed: {state}")
        _prove_mixed_mode_refused(site)
        if verified_internal_catalog:
            # Only the internal wrapper passes this after consuming a
            # host/site/backup-bound, independently verified authorization.
            approved = read_config(site)
            approved[INTERNAL_CATALOG_SITE_KEY] = site
            if customer_release_id is not None:
                approved[CUSTOMER_RELEASE_ID_KEY] = customer_release_id
            write_config(site, approved)
            persisted = read_config(site)
            if (persisted.get(INTERNAL_CATALOG_SITE_KEY) != site
                    or persisted.get(CUSTOMER_RELEASE_ID_KEY) != customer_release_id):
                raise Refused("the internal catalog authorization did not persist")
    except BaseException:
        # BaseException, not Exception: a Ctrl-C/SystemExit during the
        # gate sequence must roll back exactly like a failed gate, or the
        # site is left in the unverified triple-only state (see W1 above).
        # The rollback itself is atomic, so a kill during the rollback
        # cannot leave a half-written site_config behind.
        _restore_saved_config(saved, site)
        log("Activation FAILED; previous settings restored (site stays REFUSED).")
        raise
    log("All gates passed: site mode PRODUCTION, production stamps, fixtures refused, "
        "mixed mode refused.")


def internal_activation_context(site: str, now: datetime) -> dict:
    """Bind approval to the factory image, exact Setup bytes and this installation."""
    from update_engine import load_json_file

    identity = load_json_file(ACTIVATION_DIR / "installed-image-identity.json",
                              "installed image identity")
    if (identity.get("schema_version") != 1
            or identity.get("document_type") != "toefl-house-erp-installed-image"
            or identity.get("provenance") != "factory"):
        raise Refused("internal activation requires a verified factory installation")
    installation = {}
    for key, pattern in (
        ("source_revision", r"[0-9a-f]{40}"),
        ("image_id", r"sha256:[0-9a-f]{64}"),
        ("internal_setup_sha256", r"[0-9a-f]{64}"),
        ("internal_installation_id", r"[0-9a-f]{32}"),
    ):
        value = identity.get(key)
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise Refused("internal activation is missing a verified installation identity")
        installation[key] = value
    backup_sha = _digest_file(BACKUP_RECEIPT_PATH) if BACKUP_RECEIPT_PATH.is_file() else None
    receipt = read_backup_receipt(expected_sha256=backup_sha)
    check_preconditions(site, read_config(site), receipt, now.timestamp())
    validate_receipt_policy(receipt, probe(site).get("backup_policy"))
    return {"site": site, "installation": installation, "backup_receipt_sha256": backup_sha}


def activate_internal(site: str, log=print) -> None:
    from update_engine import (MAX_RECOVERY_MAX_AGE_HOURS, _recovery_consumed_marker,
                               _write_private_file_exclusive, load_trust_store,
                               validate_recovery_authorization)

    now = datetime.now(timezone.utc)
    context = internal_activation_context(site, now)
    if probe(site)["mode"] != "REFUSED":
        raise Refused("internal activation requires a site in REFUSED mode")
    state = config_path(site).parent / "private"
    approval = validate_recovery_authorization(
        ACTIVATION_DIR / "internal-activation.json",
        ACTIVATION_DIR / "internal-activation.owner.sig.json",
        load_trust_store(ACTIVATION_DIR / "internal-activation-trust.json", now=now),
        site=site, receipt_sha256=context["backup_receipt_sha256"], now=now,
        max_age_hours=MAX_RECOVERY_MAX_AGE_HOURS,
        signature_path_2=ACTIVATION_DIR / "internal-activation.reviewer.sig.json",
        state_dir=state, internal_installation=context["installation"],
    )
    marker = _recovery_consumed_marker(state, approval["request_id"])
    try:
        marker.parent.mkdir(mode=0o700, exist_ok=True)
        _write_private_file_exclusive(marker, json.dumps(approval).encode("utf-8"))
    except FileExistsError as exc:
        raise Refused("the internal activation approval was already used") from exc
    except OSError as exc:
        raise Refused("the internal activation approval could not be recorded") from exc
    activate(site, log, expected_backup_sha256=context["backup_receipt_sha256"],
             verified_internal_catalog=True)
    log("Internal activation approved for this installation. Public release status is unchanged.")


def activate_customer(site: str, log=print) -> None:
    from customer_release import verify

    if probe(site)["mode"] != "REFUSED":
        raise Refused("factory first-use activation requires a site in REFUSED mode")
    release_id = verify(ACTIVATION_DIR)
    context = internal_activation_context(site, datetime.now(timezone.utc))
    activate(site, log, expected_backup_sha256=context["backup_receipt_sha256"],
             verified_internal_catalog=True, customer_release_id=release_id)
    log(f"Factory release {release_id} activated after verified Owner backup.")


OWNER_AUTHENTICATION = r"""
import json, sys
import frappe
raw = sys.stdin.read(8193)
frappe.init(site=sys.argv[1], sites_path=".")
frappe.connect()
try:
    from frappe.utils.password import check_password
    try:
        data = json.loads(raw) if len(raw) <= 8192 else {}
    except ValueError:
        data = {}
    login = data.get("user") if isinstance(data, dict) else None
    password = data.get("password") if isinstance(data, dict) else None
    user = None
    if (isinstance(login, str) and isinstance(password, str) and 0 < len(password) <= 512
            and login.strip() and login.strip() not in ("Administrator", "Guest")):
        login = login.strip()
        user = (frappe.db.get_value("User", {"name": login, "enabled": 1}, "name")
                or frappe.db.get_value("User", {"email": login, "enabled": 1}, "name"))
    if user and user not in ("Administrator", "Guest") and frappe.db.exists(
            "Has Role", {"parenttype": "User", "parent": user, "role": "Course Owner"}):
        try:
            check_password(user, password)
        except frappe.AuthenticationError:
            user = None
    else:
        user = None
    if user:
        context = json.loads(sys.argv[2])
        frappe.get_doc({
            "doctype": "Activity Log",
            "subject": ("Course Owner authorized single-Owner activation of TOEFL House ERP "
                        "installation " + context["internal_installation_id"]
                        + " (backup receipt " + context["backup_receipt_sha256"][:16] + ")"),
            "user": user,
            "full_name": frappe.db.get_value("User", user, "full_name") or user,
            "status": "Success",
            "reference_doctype": "User",
            "reference_name": user,
        }).insert(ignore_permissions=True)
        frappe.db.commit()
        print("OWNER" + json.dumps({"user": user}))
finally:
    frappe.destroy()
"""


def authenticate_owner(site: str, credentials: bytes, context: dict) -> str:
    """Return the enabled Course Owner whose ERP password matches, after auditing it."""
    audit_context = json.dumps({
        "internal_installation_id": context["installation"]["internal_installation_id"],
        "backup_receipt_sha256": context["backup_receipt_sha256"],
    })
    try:
        completed = subprocess.run(
            [str(ENV_PYTHON), "-c", OWNER_AUTHENTICATION, site, audit_context], cwd=SITES_DIR,
            input=credentials.decode("utf-8", "replace"), text=True, capture_output=True,
            check=False, timeout=120)
    except Exception:
        raise Refused("the Owner sign-in could not be checked; sensitive diagnostics were withheld") from None
    if completed.returncode:
        raise Refused("the Owner sign-in could not be checked; sensitive diagnostics were withheld")
    for line in completed.stdout.splitlines():
        if line.startswith("OWNER"):
            try:
                user = json.loads(line[len("OWNER"):]).get("user")
            except (json.JSONDecodeError, AttributeError):
                user = None
            if isinstance(user, str) and user:
                return user
    raise Refused("the email or password is not correct, or the account is not the Course Owner")


def activate_owner(site: str, credentials: bytes, log=print) -> None:
    """Owner decision (2026-11-28): single-Owner activation for the internal deployment.

    Replaces the two-person signed approval on installations made by the
    institute's own Setup EXE. Every safeguard that protects data stays:
    the verified installation identity, a fresh verified encrypted backup bound
    to the Owner backup policy, the authenticated Course Owner, an audit record,
    and the full activation gate sequence with automatic rollback.
    """
    now = datetime.now(timezone.utc)
    context = internal_activation_context(site, now)
    if probe(site)["mode"] != "REFUSED":
        raise Refused("activation requires a site that is not yet in daily use")
    user = authenticate_owner(site, credentials, context)
    state = config_path(site).parent / "private"
    record = {
        "document_type": "toefl-house-erp-owner-activation",
        "owner": user,
        "activated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "installation": context["installation"],
        "backup_receipt_sha256": context["backup_receipt_sha256"],
    }
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = state / f"owner-activation-{now.strftime('%Y%m%dT%H%M%SZ')}-{time.time_ns() % 1_000_000:06d}.json"
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(record, output, sort_keys=True)
    except OSError as exc:
        raise Refused("the Owner activation record could not be saved") from exc
    activate(site, log, expected_backup_sha256=context["backup_receipt_sha256"],
             verified_internal_catalog=True)
    log(f"Activated for daily use by Course Owner {user}.")


FIRST_RUN = r"""
import json, re, secrets, sys
from datetime import date
import frappe

site, action = sys.argv[1], sys.argv[2]
raw = sys.stdin.read(65537) if action != "status" else ""
frappe.init(site=site, sites_path=".")
frappe.connect()


def result(**values):
    print("RESULT" + json.dumps(values))


def problem(message):
    print("PROBLEM" + json.dumps({"message": message}))


def owner_from(data):
    # The Course Owner signs in with the ERP password, checked by Frappe.
    from frappe.utils.password import check_password
    login, password = data.get("user"), data.get("password")
    if not (isinstance(login, str) and isinstance(password, str)
            and 0 < len(password) <= 512 and login.strip()
            and login.strip() not in ("Administrator", "Guest")):
        return None
    login = login.strip()
    user = (frappe.db.get_value("User", {"name": login, "enabled": 1}, "name")
            or frappe.db.get_value("User", {"email": login, "enabled": 1}, "name"))
    if not user or user in ("Administrator", "Guest") or not frappe.db.exists(
            "Has Role", {"parenttype": "User", "parent": user, "role": "Course Owner"}):
        return None
    try:
        check_password(user, password)
    except frappe.AuthenticationError:
        return None
    return user


try:
    from toefl_house.setup_presets.provider_release import guided_first_use
    from toefl_house.security import site_mode
    if action == "status":
        from toefl_house.operations.owner_configuration import (
            _validated_backup_terms, backup_switch_state)
        owners = frappe.get_all("Has Role", filters={"parenttype": "User", "role": "Course Owner"},
                                pluck="parent")
        result(setup_complete=bool(frappe.is_setup_complete()),
               course_owner=any(o not in ("Administrator", "Guest") for o in owners),
               recovery_configured=bool(_validated_backup_terms()),
               backup_on=backup_switch_state()["enabled"] is True,
               guided=bool(guided_first_use()), mode=site_mode())
    else:
        try:
            data = json.loads(raw) if len(raw) <= 65536 else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}
        if not guided_first_use():
            problem("This computer was not installed with the TOEFL House ERP Setup program.")
        elif action == "institute":
            institute = (data.get("institute") or "").strip() if isinstance(data.get("institute"), str) else ""
            full_name = (data.get("full_name") or "").strip() if isinstance(data.get("full_name"), str) else ""
            email = (data.get("email") or "").strip().lower() if isinstance(data.get("email"), str) else ""
            password = data.get("password") if isinstance(data.get("password"), str) else ""
            if frappe.is_setup_complete():
                result(status="already-complete")
            elif not 2 <= len(institute) <= 100 or "<" in institute or ">" in institute:
                problem("Enter the institute name (2 to 100 characters).")
            elif not 2 <= len(full_name) <= 100 or "<" in full_name or ">" in full_name:
                problem("Enter the Owner's full name.")
            elif not re.fullmatch(r"[^@\s<>]{1,64}@[^@\s<>]{1,190}\.[A-Za-z]{2,24}", email):
                problem("Enter a valid email address for the Owner.")
            elif (not 10 <= len(password) <= 128 or not re.search(r"[A-Za-z]", password)
                    or not re.search(r"[0-9]", password) or password.lower() == email):
                problem("Choose a password of at least 10 characters with letters and numbers.")
            elif password != password.strip() or "<" in password or ">" in password:
                # Native setup strips spaces and HTML; the password must arrive unchanged.
                problem("The password cannot start or end with a space or contain < or >.")
            else:
                from frappe.desk.page.setup_wizard.setup_wizard import setup_complete
                from toefl_house.finance.shamsi import fiscal_year_bounds, gregorian_to_shamsi
                # The product's Afghan solar financial year, as used by the
                # native setup of every TOEFL House company.
                start, end = fiscal_year_bounds(gregorian_to_shamsi(date.today())[0])
                abbr = "".join(part[0] for part in institute.split() if part[0].isalnum())[:10].upper() or "TH"
                frappe.set_user("Administrator")
                setup_complete({
                    "language": "English", "country": "Afghanistan", "timezone": "Asia/Kabul",
                    "currency": "AFN", "company_name": institute, "company_abbr": abbr,
                    "chart_of_accounts": "Standard", "fy_start_date": str(start), "fy_end_date": str(end),
                    "full_name": full_name, "email": email, "password": password,
                    "enable_telemetry": 0, "setup_demo": 0})
                frappe.db.commit()
                owner = frappe.db.exists("Has Role", {"parenttype": "User", "parent": email,
                                                      "role": "Course Owner"})
                if not frappe.is_setup_complete() or not owner:
                    problem("Institute setup did not finish. Nothing was activated.")
                else:
                    result(status="complete", owner=email)
        else:
            user = owner_from(data)
            if not user:
                problem("The email or password is not correct, or the account is not the Course Owner.")
            elif site_mode() != "REFUSED":
                problem("Backup settings can be changed by the Owner in Configuration.")
            else:
                frappe.set_user(user)
                from toefl_house.operations import recovery_kit, owner_configuration
                if action == "recovery-kit":
                    passphrase = data.get("passphrase") if isinstance(data.get("passphrase"), str) else ""
                    if recovery_kit._recovery_policy_exists():
                        result(status="already-configured")
                    elif not 16 <= len(passphrase) <= 128 or not passphrase.strip() or not passphrase.isprintable():
                        problem("Use a recovery passphrase of 16 to 128 characters.")
                    else:
                        kit = recovery_kit._generate_kit(passphrase.encode("utf-8"))
                        result(status="created", kit_b64=kit["kit_b64"], public_key=kit["public_key"],
                               fingerprint=kit["fingerprint"])
                elif action == "backup":
                    public_key = data.get("public_key") if isinstance(data.get("public_key"), str) else ""
                    if not recovery_kit._recovery_policy_exists():
                        if not public_key.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----"):
                            raise frappe.ValidationError("The recovery kit is missing.")
                        # The guided defaults of Configuration, Backup & Recovery.
                        # One Owner holds the kit (single-Owner policy, 2026-11-29).
                        owner_configuration.configure_local_backup_policy(
                            "first-run-policy-" + secrets.token_hex(12), "02:30:00", 3,
                            "Delete valid older sets beyond keep count", public_key,
                            "Owner confirms the protected recovery kit is held separately "
                            "from the system and backup drives.", 1,
                            "Owner accepted initial Windows recovery setup.")
                    if owner_configuration.backup_switch_state()["enabled"] is not True:
                        owner_configuration.set_backup_enabled("first-run-backup-on-" + secrets.token_hex(12), True)
                    frappe.db.commit()
                    result(status="configured")
                else:
                    problem("Unknown setup step.")
except (frappe.ValidationError, frappe.PermissionError) as error:
    frappe.db.rollback()
    problem(str(error) or "This setup step was refused. Nothing was changed.")
except Exception:
    frappe.db.rollback()
    problem("This setup step could not finish. Nothing was activated. Try again.")
finally:
    frappe.destroy()
"""


def run_first_run(site: str, action: str, payload: bytes = b"") -> dict:
    """Run one first-run step with the app's own setup, recovery and backup commands."""
    try:
        completed = subprocess.run(
            [str(ENV_PYTHON), "-c", FIRST_RUN, site, action], cwd=SITES_DIR,
            input=payload.decode("utf-8", "replace"), text=True, capture_output=True,
            check=False, timeout=1800)
    except Exception:
        raise Refused("this setup step could not start; sensitive diagnostics were withheld") from None
    for line in completed.stdout.splitlines():
        if line.startswith("RESULT"):
            try:
                value = json.loads(line[len("RESULT"):])
            except json.JSONDecodeError:
                break
            if isinstance(value, dict):
                return value
        if line.startswith("PROBLEM"):
            try:
                message = json.loads(line[len("PROBLEM"):]).get("message")
            except (json.JSONDecodeError, AttributeError):
                message = None
            raise Refused(message if isinstance(message, str) and message
                          else "this setup step was refused")
    raise Refused("this setup step did not finish; sensitive diagnostics were withheld")


def validate_internal_enrollment(raw: bytes, now: datetime) -> tuple[bytes, list[dict]]:
    """Validate purpose-bound public records and produce the combined trust bytes."""
    from update_engine import load_json_file, load_trust_store, select_key

    try:
        documents = json.loads(raw.decode("ascii"))
        if not isinstance(documents, list) or len(documents) != 2:
            raise ValueError
        records = [base64.b64decode(entry, validate=True) for entry in documents]
        if any(not 1 <= len(entry) <= 8192 for entry in records):
            raise ValueError
    except (ValueError, TypeError, UnicodeError):
        raise Refused("expected exactly two bounded public key records") from None

    def comparison_name(name: str) -> str:
        # Keep the registered spelling in the document. Ignore cosmetic
        # variations when deciding whether enrollment names two people.
        plain = unicodedata.normalize("NFKC", name).replace("\u200c", "").replace("\u200d", "")
        return " ".join(plain.split()).casefold()

    parsed = []
    roles = ("course-owner", "general-manager")
    with tempfile.TemporaryDirectory(prefix="toefl-public-enrollment-") as temp:
        path = Path(temp) / "record.json"
        original = []
        for expected_role, record in zip(roles, records):
            path.write_bytes(record)
            store = load_trust_store(path, now=now)
            if len(store["keys"]) != 1:
                raise Refused("select one public key record for each approver")
            key = select_key(store, store["keys"][0]["key_id"], "internal-activation", now=now)
            identity = key["approver_identity"]
            if (key["approver_role"] != expected_role or not any(char.isalpha() for char in identity)
                    or any(not char.isprintable() and char not in "\u200c\u200d" for char in identity)):
                raise Refused("the chosen record does not identify the expected approver role")
            parsed.append(key)
            original.append(load_json_file(path, "trust store", limit=8192))
        owner, reviewer = parsed
        if (owner["key_id"] == reviewer["key_id"] or owner["modulus"] == reviewer["modulus"]
                or comparison_name(owner["approver_identity"]) == comparison_name(reviewer["approver_identity"])):
            raise Refused("enrollment requires two different people and two different keys")
        combined = {**original[0], "keys": [row["keys"][0] for row in original]}
        encoded = (json.dumps(combined, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
        path.write_bytes(encoded)
        load_trust_store(path, now=now)
    summary = [{name: key[name] for name in ("approver_role", "approver_identity", "key_id")}
               for key in parsed]
    return encoded, summary


def deactivate(site: str, log=print) -> None:
    saved = backup_config(site)
    log(f"Saved current settings to {saved.name}")
    try:
        config = read_config(site)
        # A crash during activate() can leave synthetic flags behind; the
        # production site never legitimately carries them, so dropping them
        # here keeps a deactivated site re-activatable. Qualification
        # hostnames keep their flags: deactivation must still refuse there.
        if site not in SYNTHETIC_SITES:
            config = {key: value for key, value in config.items()
                      if key not in SYNTHETIC_KEYS}
        write_config(site, without_activation(config))
        mode = probe(site)["mode"]
        if mode != "REFUSED":
            raise Refused(f"after deactivation the site resolved {mode}, expected REFUSED")
    except BaseException:
        # Same contract as activation: a failed verification must not leave
        # the site in an ambiguous state. Restore the saved settings, so the
        # site deterministically returns to the state it had before this
        # attempt (still ACTIVE) and the owner can inspect and retry. The
        # restore is atomic, and a Ctrl-C rolls back exactly like a
        # failed gate.
        _restore_saved_config(saved, site)
        log("Deactivation FAILED verification; previous settings restored (site stays ACTIVE).")
        raise
    log("Deactivated: site mode REFUSED.")


def set_fee_item(site: str, code: str, log=print) -> None:
    code = validate_fee_item_code(code)
    if probe(site)["mode"] != "PRODUCTION":
        raise Refused("activate the site first")
    state = probe(site, code, PRICE_LIST)
    if not state.get("item"):
        raise Refused(f"Item {code} does not exist; Finance must create it in ERPNext first")
    if state.get("rate", 0) <= 0:
        raise Refused(f"Item {code} has no positive selling rate on the '{PRICE_LIST}' price list")
    saved = backup_config(site)
    config = read_config(site)
    config[FEE_ITEM_KEY] = code
    write_config(site, config)
    # Prove the key landed and the site is still PRODUCTION; a failed
    # verification restores the pre-write settings instead of leaving a
    # half-written fee item behind.
    try:
        if read_config(site).get(FEE_ITEM_KEY) != code:
            raise Refused(f"placement fee Item {code} was not recorded in site_config")
        if probe(site)["mode"] != "PRODUCTION":
            raise Refused("site did not stay PRODUCTION after setting the fee item")
    except BaseException:
        # BaseException, not Refused: an interrupt during verification
        # must roll back exactly like a failed gate (same contract as
        # activate()/deactivate()), or a half-written fee item is left
        # behind.
        _restore_saved_config(saved, site)
        raise
    log(f"Placement fee Item set to {code}.")


def main(argv=None) -> int:
    from update_engine import UpdateError

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("status", "activate", "deactivate", "fee-item",
                                            "internal-context", "internal-enrollment",
                                            "internal-activate", "customer-activate",
                                            "owner-activate", "setup-status", "setup-institute",
                                            "setup-recovery-kit", "setup-backup"))
    parser.add_argument("--confirm")
    parser.add_argument("code", nargs="?")
    args = parser.parse_args(argv)
    site = SITE_NAME
    try:
        if args.command == "status":
            state = probe(site)
            backup_policy = state.get("backup_policy") or {"status": "NOT CONFIGURED"}
            print(f"Site operational mode: {state['mode']}")
            print(f"Production authorization: {PRODUCTION_AUTHORIZATION}")
            print(f"Owner backup policy: {backup_policy.get('status', 'NOT CONFIGURED')}")
            return 0
        if args.command == "setup-status":
            print(json.dumps(run_first_run(site, "status")))
            return 0
        require_confirm(site, args.confirm)
        if args.command == "internal-context":
            print(json.dumps(internal_activation_context(site, datetime.now(timezone.utc))))
        elif args.command == "internal-enrollment":
            raw = sys.stdin.buffer.read(32769)
            if len(raw) > 32768:
                raise Refused("the public key enrollment input is too large")
            encoded, summary = validate_internal_enrollment(raw, datetime.now(timezone.utc))
            print(json.dumps({"trust_b64": base64.b64encode(encoded).decode("ascii"), "approvers": summary}))
        elif args.command == "internal-activate":
            activate_internal(site)
        elif args.command == "customer-activate":
            activate_customer(site)
        elif args.command == "owner-activate":
            credentials = sys.stdin.buffer.read(8193)
            if not credentials or len(credentials) > 8192:
                raise Refused("enter the Course Owner email and password")
            activate_owner(site, credentials)
        elif args.command in ("setup-institute", "setup-recovery-kit", "setup-backup"):
            payload = sys.stdin.buffer.read(65537)
            if not payload or len(payload) > 65536:
                raise Refused("the setup details are missing")
            step = {"setup-institute": "institute", "setup-recovery-kit": "recovery-kit",
                    "setup-backup": "backup"}[args.command]
            print(json.dumps(run_first_run(site, step, payload)))
        elif args.command == "activate":
            identity = ACTIVATION_DIR / "installed-image-identity.json"
            if identity.exists() or identity.is_symlink():
                raise Refused("Windows installations require separately authorized internal activation")
            activate(site)
        elif args.command == "deactivate":
            deactivate(site)
        else:
            set_fee_item(site, args.code or "")
    except (Refused, UpdateError) as error:
        print(f"REFUSED: {error}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
