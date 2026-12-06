#!/usr/bin/env python3
"""Run one guarded native backup/export on a disposable Linux trial.

No scheduling, activation, retention deletion, service restart or production
backup is authorized here. The operator must fence access and quiesce all
application writers before execution, and keep exclusive host control.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from linux_host import (ROOT, DOCKER, ENV, PROJECT, assert_local_engine,
                        assert_trusted_path, compose_files, docker, require, run)
from linux_cutover_evidence import APPLICATION, SERVICES, IMAGE, read_container
from portable_backup import FPR, SET, encrypt_sidecar, export, regular, sha

SITE = "toeflhouse.localhost"
PRESERVE = "Preserve all valid backup sets"
DATA = ROOT / "product" / "data"
BACKUP_LOCK = DATA / ".linux-backup-runner.lock"

# This code is constant, not an operator-supplied Bench expression. It executes
# as the existing unprivileged web user. The Owner policy and native encryption
# must already be configured by the supported process; never enable them here.
NATIVE = """
import hashlib
import os
import sys
sys.path.insert(0, "/product")
os.chdir("/home/frappe/bench/sites")
import frappe
from toefl_house.security import site_mode
from toefl_house.operations.owner_configuration import (
    current_backup_policy, current_backup_public_key_b64)
import base64
site = "toeflhouse.localhost"
frappe.init(site)
try:
    frappe.connect()
    if site_mode() != "REFUSED":
        raise RuntimeError("Trial must remain refused")
    policy = current_backup_policy()
    if (policy.get("configured") is not True or
            policy.get("retention_behavior") != "Preserve all valid backup sets"):
        raise RuntimeError("Explicit preserve-all Owner policy required")
    public = base64.b64decode(current_backup_public_key_b64(), validate=True)
    if (hashlib.sha256(public).hexdigest() != sys.argv[1] or
            policy.get("recovery_key_sha256") != sys.argv[1]):
        raise RuntimeError("Recovery key does not match current Owner policy")
    if not frappe.get_system_settings("encrypt_backup"):
        raise RuntimeError("Native encryption must already be enabled")
finally:
    frappe.destroy()
from backup import _native_backup
_native_backup(preserve_policy_hash=policy["policy_hash"])
"""


def validate_trial_marker(marker, revision):
    require(isinstance(marker, dict) and marker.get("schema_version") == 1
            and marker.get("scope") == "SYNTHETIC TRIAL ONLY"
            and marker.get("production_authorization") == "REJECT"
            and marker.get("revision") == revision
            and isinstance(marker.get("image_id"), str)
            and IMAGE.fullmatch(marker["image_id"]), "No qualified trial provenance")
    return marker["image_id"]


def assert_quiescent(observed, image_id):
    require(set(observed) == set(SERVICES), "Unexpected or missing containers")
    for service, item in observed.items():
        if service in APPLICATION:
            require(item["state"] == "exited" and item["image"] == image_id
                    and item["restart"] == "no",
                    "Application writers must be stopped and restart-fenced")
        else:
            require(item["state"] == "running",
                    "Database and Redis must be available for native backup")


def observe():
    names = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
    # A disposable, dedicated engine only. No second project or orphan.
    require(set(names) == {PROJECT + "-" + service for service in SERVICES},
            "Dedicated trial engine inventory mismatch")
    return {name[len(PROJECT) + 1:]: read_container(name) for name in names}


def set_names(folder):
    require(folder.is_dir() and not folder.is_symlink(), "Native backup folder unavailable")
    require(not list(folder.glob("*-site_config_backup*.json")),
            "Existing plaintext recovery sidecar requires secure review")
    suffix = "-receipt.json"
    return {p.name[:-len(suffix)] for p in folder.glob("*" + suffix)}


def new_set(folder, before):
    suffix = "-receipt.json"
    after = {p.name[:-len(suffix)] for p in folder.glob("*" + suffix)}
    new = after - before
    require(before <= after and len(new) == 1,
            "Expected exactly one new set; older receipts must be preserved")
    name = new.pop()
    require(SET.fullmatch(name), "Unsafe native backup identity")
    return name


def execute_native(key_hash):
    # No secrets on argv, no raw diagnostics. --pull never and the existing
    # image ensure that the guarded native backup is not a source build.
    args = [*DOCKER, "compose", "--project-name", PROJECT, "--env-file", "/dev/null",
            *compose_files(ROOT),
            "run", "--rm", "--no-deps", "-T", "--pull", "never",
            "--entrypoint", "/home/frappe/bench/env/bin/python", "web",
            "-", key_hash]
    subprocess.run(args, input=NATIVE, text=True, cwd=ROOT, env=ENV,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=3600)


def preflight_recovery_key(public_key, fingerprint, directory):
    """Validate usable Owner public key before creating a native backup."""
    require(FPR.fullmatch(fingerprint), "Pinned public fingerprint required")
    regular(public_key, 256 * 1024)
    public_bytes = public_key.read_bytes().strip()
    require(0 < len(public_bytes) <= 256 * 1024, "Invalid recovery key size")
    require(b"PRIVATE KEY" not in public_bytes, "Public recovery key only")
    snapshot = directory / "recovery-public.asc"
    snapshot.write_bytes(public_bytes + b"\n")
    snapshot.chmod(0o600)
    probe = directory / "probe.txt"
    probe.write_bytes(b"TOEFL House synthetic recovery key preflight\n")
    # No real data is read or encrypted in this preflight.
    encrypt_sidecar(probe, directory / "probe.gpg", snapshot, fingerprint)
    return snapshot, hashlib.sha256(public_bytes).hexdigest()


def backup_trial(destination, public_key, fingerprint):
    assert_local_engine(trial_capacity=False)
    assert_trusted_path(ROOT)
    assert_trusted_path(DATA)
    marker = DATA / ".linux-trial.json"
    assert_trusted_path(marker)
    require(marker.stat().st_size <= 4096, "Trial marker invalid")
    revision = run(["git", "rev-parse", "HEAD"]).strip()
    image_id = validate_trial_marker(json.loads(marker.read_bytes()), revision)
    require(not run(["git", "status", "--porcelain", "--untracked-files=normal"]).strip(),
            "Deployment checkout changed")
    loaded_id = docker("image", "inspect", "--format", "{{.Id}}",
                       "toefl-house-erp-app:local").strip()
    require(loaded_id == image_id, "Local application tag changed")
    assert_quiescent(observe(), image_id)
    destination = destination.absolute()
    assert_trusted_path(destination)
    require(destination.is_dir() and destination.stat().st_uid == os.geteuid()
            and not destination.stat().st_mode & 0o077,
            "Operator-owned private destination required")
    source = DATA / "sites" / SITE / "private" / "backups"
    require(not any(path.is_symlink() for path in (source, *source.parents)),
            "Unsafe native backup path")
    require(source.is_dir() and source.stat().st_dev != destination.stat().st_dev,
            "Separate mounted destination required")
    # Lock only serializes this tool. The operator must maintain exclusive
    # control and keep other backup/maintenance processes stopped.
    fd = os.open(BACKUP_LOCK,
                 os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix="th-trial-key-") as temporary:
            snapshot, key_hash = preflight_recovery_key(public_key, fingerprint, Path(temporary))
            before = set_names(source)
            assert_quiescent(observe(), image_id)
            execute_native(key_hash)
            assert_quiescent(observe(), image_id)
            name = new_set(source, before)
            require(hashlib.sha256(public_key.read_bytes().strip()).hexdigest() == key_hash,
                    "Recovery public key changed")
            export(source, name, destination, snapshot, fingerprint)
            return {"backup_set": name,
                    "export_manifest_sha256": sha(destination / name / "export-manifest.json"),
                    "status": "TRIAL EXPORT COMPLETE - INDEPENDENT RESTORE NOT VERIFIED",
                    "production_authorization": "REJECT",
                    "source_sidecar": "PRESERVED FOR SECURE REVIEW"}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic-only", action="store_true", required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        require(args.synthetic_only, "Trial-only confirmation required")
        print(json.dumps(backup_trial(args.destination, args.public_key.absolute(),
                                     args.fingerprint), indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Trial backup refused or incomplete. Keep writers stopped; preserve source "
              "and partial backup material for secure review.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
