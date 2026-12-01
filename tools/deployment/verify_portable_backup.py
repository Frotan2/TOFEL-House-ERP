#!/usr/bin/env python3
"""Verify an exported set at independent custody; never restore or activate it.

Supply the decrypted recovery config through stdin on the isolated receiving
host. The Owner private key and plaintext config must not be copied to the
deployment host or written to logs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from portable_backup import (FPR, HEX, SET, SUFFIXES, read_json, regular,
                             require, sha, unique, verify_backup_receipt_authentication)
from native_gpg import GpgProbeError, probe_gpg_decrypt  # noqa: E402


def verify(directory, manifest_hash, config, fingerprint, *, probe_native=False):
    require(bool(HEX.fullmatch(manifest_hash)), "Trusted export digest required")
    require(bool(FPR.fullmatch(fingerprint)), "Trusted recovery fingerprint required")
    directory = directory.absolute()
    path = directory / "export-manifest.json"
    regular(path, 64 * 1024)
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == manifest_hash,
            "Export manifest hash mismatch")
    m = json.loads(raw, object_pairs_hook=unique)
    name = m["backup_set"]
    require(SET.fullmatch(name) and directory.name == name
            and m["schema_version"] == 1
            and m["type"] == "portable-native-backup-export"
            and m["recovery_fingerprint"] == fingerprint,
            "Export identity mismatch")
    receipt_path = directory / (name + "-receipt.json")
    require(sha(receipt_path) == m["source_receipt_sha256"], "Receipt hash mismatch")
    receipt = read_json(receipt_path, 64 * 1024)
    verify_backup_receipt_authentication(receipt, config["backup_encryption_key"])
    require(receipt["schema_version"] == 2 and receipt["backup_set"] == name
            and receipt["encrypted"] is True and receipt["verified"] is True,
            "Native receipt identity mismatch")
    require(isinstance(receipt["artifacts"], list) and len(receipt["artifacts"]) == 3
            and isinstance(m["artifacts"], list) and len(m["artifacts"]) == 4,
            "Unexpected artifact count")
    native = {item["role"]: item for item in receipt["artifacts"]}
    require(set(native) == set(SUFFIXES), "Native roles mismatch")
    roles = dict(SUFFIXES, recovery_config="-site-config.gpg")
    seen = set()
    names = {"export-manifest.json", receipt_path.name}
    for item in m["artifacts"]:
        role = item["role"]
        require(role in roles and role not in seen, "Unexpected export role")
        seen.add(role)
        expected_name = name + roles[role]
        require(item["name"] == expected_name and HEX.fullmatch(item["sha256"]),
                "Artifact name or hash invalid")
        if role in native:
            require(item == native[role], "Native authenticated artifact mismatch")
        file = directory / expected_name
        require(type(item["bytes"]) is int and regular(file).st_size == item["bytes"]
                and sha(file) == item["sha256"], "Export artifact integrity failed")
        names.add(expected_name)
    require(seen == set(roles) and {p.name for p in directory.iterdir()} == names,
            "Incomplete export or unexpected files")
    if probe_native:
        # Reuse the native restore preflight: bounded decryption with the
        # key on stdin, no retained plaintext, and tar magic for file sets.
        for role, suffix in SUFFIXES.items():
            artifact = directory / (name + suffix)
            probe_gpg_decrypt(artifact, config["backup_encryption_key"],
                              expect_tar=role != "database")
            require(sha(artifact) == native[role]["sha256"],
                    "Artifact changed during decrypt probe")
    return {"status": "export bytes and native receipt verified; restore not performed",
            "backup_set": name, "verified_artifacts": len(seen),
            "native_decrypt_probes": len(SUFFIXES) if probe_native else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--fingerprint", required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        require(0 < len(raw) <= 1024 * 1024, "Invalid recovery config size")
        config = json.loads(raw, object_pairs_hook=unique)
        result = verify(args.directory, args.manifest_sha256, config, args.fingerprint,
                        probe_native=True)
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, GpgProbeError):
        print("Export verification refused. No restore or activation attempted.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
