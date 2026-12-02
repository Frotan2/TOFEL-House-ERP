#!/usr/bin/env python3
"""Export an existing authenticated native backup for independent custody.

This is an export/transport adapter, not a backup scheduler or activation
receipt. The source is preserved. No database connection or restore occurs.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "product"))
from native_gpg import verify_backup_receipt_authentication  # noqa: E402

SUFFIXES = {"database": "-database-enc.sql.gz", "public_files": "-files-enc.tar",
            "private_files": "-private-files-enc.tar"}
SET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
FPR = re.compile(r"(?:[A-F0-9]{40}|[A-F0-9]{64})\Z")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key")
        result[key] = value
    return result


def regular(path, limit=None):
    for parent in path.parents:
        require(not parent.is_symlink(), "Unsafe parent")
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_size > 0,
            "Missing or unsafe regular file")
    require(limit is None or st.st_size <= limit, "File exceeds metadata limit")
    return st


def read_json(path, limit):
    regular(path, limit)
    return json.loads(path.read_bytes(), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, "Invalid JSON constant"))


def sha(path):
    regular(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def authenticated_source(source, name):
    require(bool(SET.fullmatch(name)), "Unsafe backup set name")
    receipts = source / (name + "-receipt.json")
    regular(receipts, 64 * 1024)
    receipt_bytes = receipts.read_bytes()
    require(len(receipt_bytes) <= 64 * 1024, "Receipt exceeds metadata limit")
    receipt = json.loads(receipt_bytes, object_pairs_hook=unique)
    matches = list(source.glob(name + "-site_config_backup*.json"))
    require(len(matches) == 1, "Exactly one source recovery sidecar required")
    sidecar = matches[0]
    config = read_json(sidecar, 1024 * 1024)
    key = config.get("backup_encryption_key")
    verify_backup_receipt_authentication(receipt, key)
    require(receipt.get("schema_version") == 2 and receipt.get("backup_set") == name
            and receipt.get("encrypted") is True and receipt.get("verified") is True,
            "Native receipt identity mismatch")
    entries = receipt.get("artifacts")
    require(isinstance(entries, list) and len(entries) == 3, "Incomplete native backup")
    found = {}
    for entry in entries:
        role = entry["role"]
        require(role in SUFFIXES and role not in found, "Invalid backup role")
        expected = name + SUFFIXES[role]
        require(entry["name"] == expected and HEX.fullmatch(entry["sha256"]),
                "Native artifact identity mismatch")
        path = source / expected
        require(type(entry["bytes"]) is int and regular(path).st_size == entry["bytes"]
                and sha(path) == entry["sha256"], "Native artifact integrity failed")
        found[role] = (path, entry)
    require(sha(receipts) == hashlib.sha256(receipt_bytes).hexdigest(),
            "Receipt changed during validation")
    return found, sidecar, receipts


def gpg(home, *args, capture=False):
    # No secrets in argv or environment. Only a public key is imported.
    result = subprocess.run(
        ["gpg", "--no-options", "--batch", "--no-tty", "--homedir", str(home), *args],
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, check=True, timeout=120)
    return result.stdout.decode("utf-8", errors="replace") if capture else ""


def encrypt_sidecar(sidecar, destination, public_key, fingerprint):
    require(bool(FPR.fullmatch(fingerprint)), "Pinned public-key fingerprint required")
    regular(public_key, 256 * 1024)
    armored = public_key.read_bytes()
    require(b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in armored
            and b"PRIVATE KEY" not in armored, "Public recovery key required")
    with tempfile.TemporaryDirectory(prefix="th-recovery-public-") as directory:
        home = Path(directory)
        gpg(home, "--import", str(public_key))
        listing = gpg(home, "--with-colons", "--fingerprint", "--list-keys", capture=True)
        primary = []
        expect = False
        for line in listing.splitlines():
            fields = line.split(":")
            if fields[0] == "pub":
                expect = True
            elif fields[0] == "fpr" and expect:
                primary.append(fields[9])
                expect = False
        require(primary == [fingerprint], "Recovery public key fingerprint mismatch")
        gpg(home, "--trust-model", "always", "--recipient", fingerprint,
            "--output", str(destination), "--encrypt", str(sidecar))
        regular(destination)
        # GPG closes its output, but that does not guarantee durable ciphertext.
        with destination.open("rb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            os.fsync(stream.fileno())
    # Successful public-key encryption is not proof the Owner can decrypt.


def copy_verified(source, target, expected):
    with source.open("rb") as reader, target.open("xb") as writer:
        os.fchmod(writer.fileno(), 0o600)
        shutil.copyfileobj(reader, writer, length=1024 * 1024)
        writer.flush()
        os.fsync(writer.fileno())
    require(sha(target) == expected, "Copied artifact hash mismatch")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def export(source, name, destination, public_key, fingerprint):
    source = source.absolute()
    destination = destination.absolute()
    require(source.is_dir() and destination.is_dir(), "Existing directories required")
    for path in (source, destination, *source.parents, *destination.parents):
        require(not path.is_symlink(), "Symlink path refused")
    require(not (destination == source or destination.is_relative_to(source)
                 or source.is_relative_to(destination)), "Independent destination required")
    require(source.stat().st_dev != destination.stat().st_dev,
            "Use a separately mounted export destination")
    mode = destination.stat().st_mode
    require(destination.stat().st_uid == os.geteuid() and not mode & 0o077,
            "Export destination must be owned by the operator and private")
    found, sidecar, receipt = authenticated_source(source, name)
    receipt_hash = sha(receipt)
    sidecar_hash = sha(sidecar)
    final = destination / name
    # Reserve a new final directory atomically; never overwrite another set.
    final.mkdir(mode=0o700)
    try:
        entries = []
        for role, (path, entry) in found.items():
            copy_verified(path, final / path.name, entry["sha256"])
            entries.append(dict(entry))
        encrypted = final / (name + "-site-config.gpg")
        encrypt_sidecar(sidecar, encrypted, public_key, fingerprint)
        require(sha(sidecar) == sidecar_hash and sha(receipt) == receipt_hash,
                "Source metadata changed during export")
        entries.append({"role": "recovery_config", "name": encrypted.name,
                        "sha256": sha(encrypted), "bytes": encrypted.stat().st_size})
        copy_verified(receipt, final / receipt.name, receipt_hash)
        copied_receipt = read_json(final / receipt.name, 64 * 1024)
        config = read_json(sidecar, 1024 * 1024)
        verify_backup_receipt_authentication(copied_receipt, config["backup_encryption_key"])
        require(copied_receipt["artifacts"] == entries[:3]
                and copied_receipt["backup_set"] == name
                and sha(sidecar) == sidecar_hash, "Export receipt or config changed")
        manifest = {"schema_version": 1, "type": "portable-native-backup-export",
                    "backup_set": name, "source_receipt_sha256": receipt_hash,
                    "recovery_fingerprint": fingerprint, "artifacts": entries,
                    "status": "exported; independent restore not verified"}
        # Flush artifact directory entries before publishing the completion marker.
        sync_directory(final)
        # Manifest last is the completion marker. Never an activation receipt.
        with (final / "export-manifest.json").open("x", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(manifest, stream, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(final)
        # Persist the newly created set directory in its parent before success.
        sync_directory(destination)
        return manifest
    except BaseException:
        # Preserve incomplete exports for explicit review; never delete source.
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--backup-set", required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--fingerprint", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        export(args.source, args.backup_set, args.destination,
               args.public_key.absolute(), args.fingerprint)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        print("Export refused or incomplete. Preserve source and partial output; "
              "no activation or restore was attempted.", file=sys.stderr)
        return 1
    print("Encrypted export completed. Independent recovery and off-site custody remain unverified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
