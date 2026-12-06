#!/usr/bin/env python3
"""Platform-native Linux nightly backup runner with an authenticated receipt.

This is the Linux equivalent of the Windows scheduled task plus
``Backup TOEFL House ERP.ps1``: a systemd timer runs this script nightly, it
performs the guarded native encrypted backup inside the existing Compose
stack, exports the verified set to a separate filesystem, and atomically
publishes the authenticated activation receipt. No drive letters are
emulated, no acceptance receipt is fabricated, and no production
authorization is granted here: activation still consumes this receipt only
through the unchanged, held ``product/activate.py`` gates.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

from linux_backup_plan import CLOCK, HEX, schedule_plan
from linux_host import (DOCKER, ENV, PROJECT, ROOT, assert_local_engine,
                        assert_trusted_path, compose_files, require, run)
from linux_trial_backup import (BACKUP_LOCK, DATA, new_set, preflight_recovery_key,  # noqa: F401
                                set_names)
from portable_backup import (FPR, SET, SUFFIXES, authenticated_source, copy_verified,
                             export, regular, sha, sync_directory)

sys.path.insert(0, str(ROOT / "product"))
from native_gpg import (authenticate_backup_receipt,  # noqa: E402
                        read_backup_secret_from_site_config)

SITE = "toeflhouse.localhost"
SCHEDULER = "systemd"
TIMER_NAME = "toefl-house-erp-backup.timer"
SERVICE_NAME = TIMER_NAME.removesuffix(".timer") + ".service"
PRESERVE = "Preserve all valid backup sets"
LOCK = BACKUP_LOCK
RECEIPT_PATH = DATA / "activation" / "backup-receipt.json"
INVOCATION = "INVOCATION_ID"
TRIGGER_UNIT = "TRIGGER_UNIT"
TRIGGER_TIME = "TRIGGER_TIMER_MONOTONIC_USEC"
UNIT_PATH = re.compile(r"/[A-Za-z0-9._/-]+\Z")


def current_site_mode_allowed(mode: str) -> bool:
    """Only the two real operational states may run a scheduled backup."""
    return mode in {"REFUSED", "PRODUCTION"}


# Runs inside the existing web container as the unprivileged frappe user.
# Constant guard code, never operator-supplied input.
NATIVE_GUARD = """
import base64, hashlib, os, sys
sys.path.insert(0, "/product")
os.chdir("/home/frappe/bench/sites")
import frappe
from toefl_house.security import site_mode
from toefl_house.operations.owner_configuration import (
    current_backup_policy, current_backup_public_key_b64)
site = "toeflhouse.localhost"
frappe.init(site)
try:
    frappe.connect()
    if site_mode() not in {"REFUSED", "PRODUCTION"}:
        raise RuntimeError("Scheduled backup requires a real operational mode")
    policy = current_backup_policy()
    if (policy.get("configured") is not True
            or policy.get("retention_behavior") != "Preserve all valid backup sets"
            or policy.get("policy_hash") != sys.argv[2]):
        raise RuntimeError("Explicit Owner backup policy required")
    public = base64.b64decode(current_backup_public_key_b64(), validate=True)
    if (hashlib.sha256(public).hexdigest() != sys.argv[1]
            or policy.get("recovery_key_sha256") != sys.argv[1]):
        raise RuntimeError("Recovery key does not match current Owner policy")
    if not frappe.get_system_settings("encrypt_backup"):
        raise RuntimeError("Native encryption must already be enabled")
finally:
    frappe.destroy()
from backup import _native_backup
_native_backup(preserve_policy_hash=sys.argv[2])
"""


def on_calendar(schedule_time: str) -> str:
    """systemd OnCalendar expression for the Owner-selected Kabul time."""
    require(isinstance(schedule_time, str) and CLOCK.fullmatch(schedule_time),
            "Invalid Owner schedule time")
    hour, minute = schedule_time.split(":")
    require(len(hour) == 2 and hour.isdigit() and int(hour) <= 23
            and len(minute) == 2 and minute.isdigit() and int(minute) <= 59,
            "Invalid Owner schedule time")
    return f"*-*-* {hour}:{minute}:00 Asia/Kabul"


def timer_units(schedule_time: str, *, runner: str, destination: str,
                public_key: str, fingerprint: str) -> tuple[str, str]:
    """Return the exact service and timer unit texts for the Owner policy."""
    for value in (runner, destination, public_key):
        require(isinstance(value, str) and UNIT_PATH.fullmatch(value)
                and os.path.normpath(value) == value and not value.startswith("//"),
                "Absolute unambiguous systemd unit path required")
    require(FPR.fullmatch(fingerprint), "Pinned public fingerprint required")
    exec_line = (f"ExecStart=/usr/bin/python3 {runner} --scheduled "
                 f"--destination {destination} "
                 f"--public-key {public_key} "
                 f"--fingerprint {fingerprint}")
    service = (
        "[Unit]\n"
        "Description=TOEFL House ERP nightly encrypted backup\n"
        "Documentation=file:" + runner + "\n"
        "After=docker.service\n"
        "Requires=docker.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "UMask=0077\n"
        + exec_line + "\n"
        "TimeoutStartSec=3600\n"
    )
    timer = (
        "[Unit]\n"
        "Description=Nightly TOEFL House ERP encrypted backup schedule\n"
        "\n"
        "[Timer]\n"
        "OnCalendar=" + on_calendar(schedule_time) + "\n"
        "Persistent=true\n"
        "AccuracySec=1min\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def validated_policy(policy: dict) -> dict:
    """Validate all current Owner policy fields, never infer a policy."""
    plan = schedule_plan(policy, datetime.now(timezone.utc))
    require(plan["status"].startswith("PLAN ONLY"), "Owner backup policy is not configured")
    require(policy["retention_behavior"] == PRESERVE,
            "Linux retention deletion is not qualified; explicit preserve-all policy required")
    return policy


def assert_policy_unchanged(expected: dict, observed: dict) -> None:
    require(validated_policy(observed) == expected,
            "Owner backup policy changed during scheduled backup")


def _unit_properties(name: str, properties: tuple[str, ...]) -> dict[str, str]:
    output = run(["systemctl", "show", "--all", "--no-pager",
                  *[f"--property={key}" for key in properties], name])
    result = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        require(sep and key in properties and key not in result,
                "Unexpected systemd unit evidence")
        result[key] = value
    require(set(result) == set(properties), "Missing systemd unit evidence")
    return result


def assert_scheduler_evidence(policy: dict, destination: Path, public_key: Path,
                              fingerprint: str) -> dict:
    """Corroborate current unit, process and timer trigger.

    systemd >= 252 reports the triggering unit and timer time. Missing or
    coalesced trigger details fail closed. This is host-local corroboration,
    not a tamper-proof attestation against privileged administrators.
    """
    invocation = os.environ.get(INVOCATION, "")
    require(re.fullmatch(r"[0-9a-f]{32}", invocation) and invocation != "0" * 32,
            "Missing systemd invocation identity")
    trigger_unit = os.environ.get(TRIGGER_UNIT, "")
    trigger_time = os.environ.get(TRIGGER_TIME, "")
    require(trigger_unit == TIMER_NAME and trigger_time.isascii()
            and trigger_time.isdecimal() and len(trigger_time) <= 20
            and 0 < int(trigger_time) < 2**64,
            "Missing qualified systemd timer trigger details")
    expected = timer_units(policy["schedule_time"],
                           runner=str(ROOT / "tools/deployment/linux_backup_runner.py"),
                           destination=str(destination), public_key=str(public_key),
                           fingerprint=fingerprint)
    common = ("LoadState", "FragmentPath", "DropInPaths", "NeedDaemonReload")
    service = _unit_properties(SERVICE_NAME, common + (
        "InvocationID", "ExecMainPID", "ExecMainStartTimestampMonotonic", "TriggeredBy"))
    timer = _unit_properties(TIMER_NAME, common + (
        "ActiveState", "UnitFileState", "Triggers", "LastTriggerUSecMonotonic"))
    for name, properties, content in (
            (SERVICE_NAME, service, expected[0]), (TIMER_NAME, timer, expected[1])):
        path = Path("/etc/systemd/system") / name
        require(properties["LoadState"] == "loaded"
                and properties["FragmentPath"] == str(path)
                and not properties["DropInPaths"]
                and properties["NeedDaemonReload"] == "no",
                "Unexpected or stale systemd unit configuration")
        assert_trusted_path(path)
        require(path.is_file() and path.read_text(encoding="utf-8") == content,
                "Installed systemd unit differs from Owner policy")
    require(timer["ActiveState"] == "active" and timer["UnitFileState"] == "enabled"
            and timer["Triggers"] == SERVICE_NAME and service["TriggeredBy"] == TIMER_NAME,
            "Qualified timer is not active and enabled")
    require(service["InvocationID"] == invocation
            and service["ExecMainPID"] == str(os.getpid()),
            "Current process is not the qualified service invocation")
    start = service["ExecMainStartTimestampMonotonic"]
    trigger = timer["LastTriggerUSecMonotonic"]
    require(start.isascii() and start.isdecimal() and len(start) <= 20
            and trigger.isascii() and trigger.isdecimal() and len(trigger) <= 20,
            "Missing monotonic trigger evidence")
    require(0 < int(trigger) == int(trigger_time) <= int(start) < 2**64,
            "Service start does not corroborate the current timer trigger")
    # A legitimate delayed service start (e.g. Docker startup after reboot)
    # is allowed if the invocation and manager's exact trigger agree.
    return {"version": 1, "invocation_id": invocation, "trigger_unit": trigger_unit,
            "trigger_monotonic_us": int(trigger), "service_start_monotonic_us": int(start)}


def separate_filesystem(source: Path, destination: Path) -> tuple[int, int]:
    require(source.is_dir() and not source.is_symlink(),
            "Site data source directory unavailable")
    require(destination.is_dir() and not destination.is_symlink(),
            "Backup destination directory unavailable")
    source_device = source.stat().st_dev
    destination_device = destination.stat().st_dev
    require(source_device != destination_device,
            "Backup destination must be a separate filesystem from the site data")
    return source_device, destination_device


def read_native_receipt(native_dir: Path, backup_set: str) -> dict:
    require(SET.fullmatch(backup_set), "Unsafe native backup identity")
    path = native_dir / (backup_set + "-receipt.json")
    require(path.is_file() and not path.is_symlink(),
            "Native backup receipt missing")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(receipt, dict) and receipt.get("schema_version") == 2
            and receipt.get("backup_set") == backup_set
            and receipt.get("encrypted") is True and receipt.get("verified") is True
            and isinstance(receipt.get("artifacts"), list)
            and len(receipt.get("artifacts")) == 3,
            "Native backup receipt incomplete")
    return receipt


def complete_export(source: Path, destination: Path, name: str, manifest: dict) -> dict:
    """Use the verified portable export, not a fictional four-role native receipt.

    Publish the encrypted recovery config back beside the native files before
    removing only the exact current run's plaintext sidecar. Older sidecars
    are refused by set_names before backup; interrupted exports are preserved.
    """
    found, sidecar, receipt = authenticated_source(source, name)
    native = read_native_receipt(source, name)
    sidecar_hash = sha(sidecar)
    final = destination / name
    require(manifest.get("backup_set") == name
            and manifest.get("source_receipt_sha256") == sha(receipt)
            and manifest.get("artifacts", [])[:3] == native["artifacts"]
            and len(manifest["artifacts"]) == 4,
            "Export and native receipt disagree")
    require(json.loads((final / "export-manifest.json").read_bytes()) == manifest,
            "Published export manifest changed")
    recovery = manifest["artifacts"][3]
    require(recovery["role"] == "recovery_config"
            and recovery["name"] == name + "-site-config.gpg",
            "Missing encrypted recovery config")
    for item in manifest["artifacts"]:
        path = final / item["name"]
        require(regular(path).st_size == item["bytes"]
                and sha(path) == item["sha256"], "Export artifact changed")
    require(set(found) == set(SUFFIXES)
            and sha(final / receipt.name) == sha(receipt),
            "Native receipt copy changed")
    target = source / recovery["name"]
    copy_verified(final / recovery["name"], target, recovery["sha256"])
    # The existing container identity owns native backup files.
    owner = regular(sidecar)
    os.chown(target, owner.st_uid, owner.st_gid, follow_symlinks=False)
    sync_directory(source)
    require(sha(sidecar) == sidecar_hash and sha(target) == recovery["sha256"],
            "Recovery material changed; preserve sidecar")
    require(list(source.glob("*-site_config_backup*.json")) == [sidecar],
            "Unexpected plaintext sidecars; preserve for review")
    sidecar.unlink()
    sync_directory(source)
    return {"backup_set": name, "artifacts": manifest["artifacts"]}


def build_linux_receipt(*, native_receipt: dict, native_receipt_sha256: str,
                        policy: dict, source_path: str, backup_path: str,
                        source_device: int, backup_device: int,
                        created_utc: str, backup_secret: str, scheduler_evidence: dict) -> dict:
    """Assemble the authenticated platform-aware activation receipt."""
    require(isinstance(native_receipt_sha256, str)
            and re.fullmatch(r"[0-9a-f]{64}", native_receipt_sha256),
            "Invalid native receipt digest")
    for key in ("schedule_time", "retention_versions", "retention_behavior",
                "policy_hash", "recovery_key_sha256"):
        require(key in policy, f"Owner policy is missing {key}")
    validated_policy(policy)
    require(isinstance(source_device, int) and isinstance(backup_device, int)
            and source_device != backup_device,
            "Separate filesystem evidence required")
    receipt = {
        "schema_version": 1,
        "source_site": SITE,
        "platform": "linux",
        "scheduler": SCHEDULER,
        "timer_name": TIMER_NAME,
        "timer_state": "enabled",
        "launched_by_systemd": True,
        "scheduler_evidence": scheduler_evidence,
        "source_path": source_path,
        "backup_path": backup_path,
        "source_device": source_device,
        "backup_device": backup_device,
        "backup_set": native_receipt["backup_set"],
        "created_utc": created_utc,
        "encrypted": True,
        "verified": True,
        "automation_ready": True,
        "schedule_time": policy["schedule_time"],
        "retention_versions": policy["retention_versions"],
        "retention_behavior": policy["retention_behavior"],
        "policy_hash": policy["policy_hash"],
        "recovery_key_sha256": policy["recovery_key_sha256"],
        "manifest_sha256": native_receipt_sha256,
        "artifacts": native_receipt["artifacts"],
    }
    from activate import Refused, _validate_linux_backup_profile
    try:
        _validate_linux_backup_profile(receipt)
    except Refused as exc:
        raise ValueError("Invalid Linux backup receipt profile") from exc
    try:
        return authenticate_backup_receipt(receipt, backup_secret)
    except ValueError:
        raise ValueError("receipt authentication failed") from None


def write_activation_receipt(receipt: dict, destination: Path) -> None:
    """Atomically replace the live activation receipt (fsync file and dir)."""
    require(destination.parent.is_dir() and not destination.parent.is_symlink(),
            "Activation evidence directory unavailable")
    payload = (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode("utf-8")
    require(0 < len(payload) <= 64 * 1024, "Activation receipt unexpectedly large")
    descriptor, temporary = tempfile.mkstemp(prefix=".backup-receipt-",
                                             dir=destination.parent)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = None
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        temporary = None
        directory = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def execute_native(key_hash: str, policy_hash: str) -> None:
    """Run the guarded native backup inside the existing web container."""
    require(HEX.fullmatch(key_hash) and HEX.fullmatch(policy_hash), "Invalid backup policy identity")
    args = [*DOCKER, "compose", "--project-name", PROJECT,
            "--env-file", "/dev/null",
            *compose_files(ROOT),
            "exec", "-T", "web",
            "/home/frappe/bench/env/bin/python", "-", key_hash, policy_hash]
    subprocess.run(args, input=NATIVE_GUARD, text=True, cwd=ROOT, env=ENV,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=3600)


def scheduled_backup(destination: Path, public_key: Path, fingerprint: str) -> dict:
    """One scheduled, evidence-bearing backup; refuses outside systemd."""
    assert_local_engine(trial_capacity=False)
    assert_trusted_path(ROOT)
    assert_trusted_path(DATA)
    assert_trusted_path(destination)
    assert_trusted_path(public_key)
    require(destination.is_dir()
            and destination.stat().st_uid == os.geteuid()
            and not destination.stat().st_mode & 0o077,
            "Operator-owned private destination required")
    source = DATA / "sites" / SITE / "private" / "backups"
    require(not any(path.is_symlink() for path in (source, *source.parents)),
            "Unsafe native backup path")
    require(source.is_dir(), "Native backup folder unavailable")
    source_device, destination_device = separate_filesystem(source, destination)
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        policy = json.loads(json.dumps(validated_policy(_load_policy())))
        evidence = assert_scheduler_evidence(policy, destination, public_key, fingerprint)
        with tempfile.TemporaryDirectory(prefix="th-runner-key-") as temporary:
            snapshot, key_hash = preflight_recovery_key(
                public_key, fingerprint, Path(temporary))
            before = set_names(source)
            require(key_hash == policy["recovery_key_sha256"], "Recovery key differs from Owner policy")
            assert_policy_unchanged(policy, _load_policy())
            execute_native(key_hash, policy["policy_hash"])
            name = new_set(source, before)
            require(hashlib.sha256(public_key.read_bytes().strip()).hexdigest()
                    == key_hash, "Recovery public key changed")
            manifest = export(source, name, destination, snapshot, fingerprint)
            native_receipt = complete_export(source, destination, name, manifest)
            secret = read_backup_secret_from_site_config(
                DATA / "sites" / SITE / "site_config.json")
            receipt = build_linux_receipt(
                native_receipt=native_receipt,
                native_receipt_sha256=sha(destination / name / "export-manifest.json"),
                policy=policy,
                source_path=str(source),
                backup_path=str(destination),
                source_device=source_device,
                backup_device=destination_device,
                created_utc=_utc_now(),
                backup_secret=secret,
                scheduler_evidence=evidence)
            assert_policy_unchanged(policy, _load_policy())
            require(assert_scheduler_evidence(policy, destination, public_key, fingerprint) == evidence,
                    "systemd invocation evidence changed during scheduled backup")
            require(separate_filesystem(source, destination) == (source_device, destination_device),
                    "Backup filesystem changed during scheduled backup")
            write_activation_receipt(receipt, RECEIPT_PATH)
            return {"backup_set": name,
                    "status": "SCHEDULED BACKUP COMPLETE",
                    "receipt": str(RECEIPT_PATH),
                    "production_authorization": "REJECT"}
    finally:
        os.close(fd)


def _load_policy() -> dict:
    from linux_backup_plan import current_policy
    return current_policy()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def install_unit_files(directory: Path, units: dict[str, str]) -> None:
    """Precheck both units and publish create-only; preserve existing files."""
    require(directory.is_dir() and not directory.is_symlink(),
            "systemd unit directory unavailable")
    for name, text in units.items():
        require(name in {TIMER_NAME, TIMER_NAME.removesuffix(".timer") + ".service"},
                "Unexpected systemd unit name")
        path = directory / name
        if os.path.lexists(path):
            require(stat.S_ISREG(path.lstat().st_mode)
                    and path.read_text(encoding="utf-8") == text,
                    "Existing systemd unit differs; review before installing")
    for name, text in units.items():
        path = directory / name
        if os.path.lexists(path):
            continue
        fd, temporary = tempfile.mkstemp(prefix=".th-backup-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o644)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temporary, path, follow_symlinks=False)
        finally:
            os.unlink(temporary)
    sync_directory(directory)


def install_timer(schedule_time: str, *, runner: str, destination: str,
                  public_key: str, fingerprint: str) -> dict:
    """Write and enable the exact qualified units; refuse silent overwrite."""
    require(os.geteuid() == 0, "Timer installation requires root")
    service, timer = timer_units(schedule_time, runner=runner,
                                 destination=destination,
                                 public_key=public_key, fingerprint=fingerprint)
    install_unit_files(Path("/etc/systemd/system"), {
        TIMER_NAME[:-len(".timer")] + ".service": service,
        TIMER_NAME: timer,
    })
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "enable", "--now", TIMER_NAME])
    state = run(["systemctl", "is-enabled", TIMER_NAME]).strip()
    require(state == "enabled", "Timer did not enable")
    return {"timer": TIMER_NAME, "state": state,
            "on_calendar": on_calendar(schedule_time)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scheduled", action="store_true",
                        help="run one scheduled backup (systemd only)")
    parser.add_argument("--install", action="store_true",
                        help="install and enable the qualified systemd units")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--public-key", type=Path)
    parser.add_argument("--fingerprint")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        require(args.scheduled != args.install, "Choose exactly one mode")
        if args.install:
            require(args.destination and args.public_key and args.fingerprint,
                    "Install requires destination, public key and fingerprint")
            require(args.destination.is_dir(),
                    "Backup destination directory must exist")
            print(json.dumps(install_timer(
                validated_policy(_load_policy())["schedule_time"],
                runner=str(ROOT / "tools" / "deployment" / "linux_backup_runner.py"),
                destination=str(args.destination.resolve()),
                public_key=str(args.public_key.resolve()),
                fingerprint=args.fingerprint), indent=2))
            return 0
        require(args.destination and args.public_key and args.fingerprint,
                "Scheduled run requires destination, public key and fingerprint")
        print(json.dumps(scheduled_backup(
            args.destination.absolute(), args.public_key.absolute(),
            args.fingerprint), indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Scheduled backup refused or incomplete. Keep the last verified "
              "encrypted backup; preserve partial material for secure review.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
