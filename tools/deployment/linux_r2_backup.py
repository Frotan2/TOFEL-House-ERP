#!/usr/bin/env python3
"""Optional R2 transport for an already encrypted portable backup; no DB writes.

Dedicated private Standard bucket, one uploader, no automatic remote deletion.
No bucket provisioning, no plaintext upload, no activation or restore claim.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from portable_backup import FPR, SET, read_json, require, regular, sha
from verify_portable_backup import verify

CAP = 8_000_000_000
MAX_OBJECT = 4_000_000_000
MAX_KEYS = 10000
CHUNK = 1024 * 1024
BUCKET = re.compile(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]\Z")
ACCOUNT = re.compile(r"[a-f0-9]{32}\Z")
ROOT = Path(__file__).resolve().parents[2]
SITE_CONFIG = ROOT / "product/data/sites/toeflhouse.localhost/site_config.json"


def private_root_path(path):
    for part in (path, *path.parents):
        st = part.lstat()
        require(st.st_uid == 0 and not stat.S_ISLNK(st.st_mode)
                and not st.st_mode & 0o022, "Root-controlled paths required")
    require(not path.stat().st_mode & 0o077, "Private root path required")


def settings(path):
    private_root_path(path)
    config = read_json(path, 8192)
    require(set(config) == {"account_id", "bucket", "access_key_id",
                            "secret_access_key", "recovery_fingerprint"},
            "Invalid R2 settings fields")
    require(ACCOUNT.fullmatch(config["account_id"])
            and BUCKET.fullmatch(config["bucket"])
            and FPR.fullmatch(config["recovery_fingerprint"]),
            "Invalid R2 identity")
    for key in ("access_key_id", "secret_access_key"):
        require(isinstance(config[key], str) and 16 <= len(config[key]) <= 256
                and config[key].isascii() and config[key].isalnum(),
                "Invalid scoped R2 credentials")
    return config


def client_for(config):
    # Explicit credentials and endpoint; never use ambient AWS credentials.
    import boto3
    from botocore.config import Config
    client = boto3.client(
        "s3", endpoint_url="https://" + config["account_id"] + ".r2.cloudflarestorage.com",
        region_name="auto", aws_access_key_id=config["access_key_id"],
        aws_secret_access_key=config["secret_access_key"],
        config=Config(signature_version="s3v4", connect_timeout=15, read_timeout=60,
                      retries={"total_max_attempts": 1},
                      request_checksum_calculation="when_required",
                      response_checksum_validation="when_required",
                      s3={"addressing_style": "path"}))
    require("IfNoneMatch" in client.meta.service_model.operation_model(
        "PutObject").input_shape.members, "S3 client lacks conditional write support")
    return client


def inventory(client, bucket):
    found = {}
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket)
    for page in pages:
        for entry in page.get("Contents", []):
            key, size = entry["Key"], entry["Size"]
            require(isinstance(key, str) and key not in found
                    and type(size) is int and size >= 0
                    and entry.get("StorageClass") == "STANDARD",
                    "Unexpected remote inventory")
            found[key] = size
            require(len(found) <= MAX_KEYS, "Remote inventory limit reached")
    return found


def check_remote(client, bucket, key, size, expected):
    response = client.get_object(Bucket=bucket, Key=key)
    body = response["Body"]
    try:
        require(response["ContentLength"] == size, "Remote size mismatch")
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = body.read(CHUNK)
            if not chunk:
                break
            total += len(chunk)
            require(total <= size, "Remote object exceeds expected size")
            digest.update(chunk)
        require(total == size and digest.hexdigest() == expected,
                "Remote object integrity mismatch")
    finally:
        body.close()


def replicate(client, bucket, directory, site_config, fingerprint):
    """Check all six exact files; publish the manifest last; safe to retry."""
    private_root_path(directory)
    name = directory.name
    require(SET.fullmatch(name), "Unsafe backup set name")
    manifest = directory / "export-manifest.json"
    manifest_hash = sha(manifest)
    verify(directory, manifest_hash, site_config, fingerprint)
    # The producer's root-private export contains four ciphertexts, the
    # authenticated native receipt and the completion manifest. No recursion.
    files = sorted(directory.iterdir(), key=lambda p: (p.name == manifest.name, p.name))
    expected = {}
    for path in files:
        private_root_path(path)
        size = regular(path).st_size
        require(0 < size <= MAX_OBJECT, "Object exceeds single-upload limit")
        expected[name + "/" + path.name] = (path, size, sha(path))
    remote = inventory(client, bucket)
    prefix = name + "/"
    existing = {key for key in remote if key.startswith(prefix)}
    require(existing <= set(expected), "Unexpected object in backup prefix")
    marker = prefix + manifest.name
    require(marker not in existing or existing == set(expected),
            "Previously completed remote set is incomplete")
    missing = set(expected) - existing
    used = sum(remote.values())
    require(used + sum(expected[key][1] for key in missing) <= CAP,
            "Off-site storage ceiling reached; preserve local backups")
    # Verify existing partial uploads before writing anything else.
    for key in sorted(existing):
        _, size, digest = expected[key]
        require(remote[key] == size, "Existing object size differs")
        check_remote(client, bucket, key, size, digest)
    for key, (path, size, digest) in expected.items():
        if key not in missing:
            continue
        require(sha(path) == digest, "Local file changed before upload")
        with path.open("rb") as stream:
            client.put_object(Bucket=bucket, Key=key, Body=stream,
                              ContentLength=size, StorageClass="STANDARD",
                              IfNoneMatch="*")
        check_remote(client, bucket, key, size, digest)
    require(sha(manifest) == manifest_hash, "Local manifest changed")
    return {"backup_set": name, "status": "remote bytes verified; restore not performed",
            "uploaded_objects": len(missing), "verified_objects": len(expected),
            "storage_ceiling_bytes": CAP, "production_authorization": "REJECT"}


def sync(client, config, folder, site_config):
    private_root_path(folder)
    sets = []
    for path in sorted(folder.iterdir()):
        if path.is_dir() and not path.is_symlink() and (path / "export-manifest.json").is_file():
            require(SET.fullmatch(path.name), "Unexpected completed backup directory")
            sets.append(path)
    require(len(sets) <= 1000, "Too many local sets for one pass")
    results = []
    for path in sets:
        results.append(replicate(client, config["bucket"], path, site_config,
                                 config["recovery_fingerprint"]))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--backup-directory", type=Path, required=True)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        import fcntl
        require(sys.platform == "linux" and os.geteuid() == 0, "Authorized Linux root required")
        # No proxy, alternate CA, AWS profile or ambient endpoint override.
        for key in tuple(os.environ):
            if key.lower().endswith("_proxy") or key.startswith(("AWS_", "BOTO_")):
                os.environ.pop(key)
        os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
        os.environ["AWS_CONFIG_FILE"] = "/dev/null"
        os.environ["AWS_SHARED_CREDENTIALS_FILE"] = "/dev/null"
        fd = os.open("/run/toefl-house-erp-r2.lock",
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            config = settings(args.config.absolute())
            folder = args.backup_directory.absolute()
            private_root_path(folder)
            require(folder.is_dir() and folder.stat().st_dev != SITE_CONFIG.stat().st_dev,
                    "Independent mounted backup filesystem required")
            site_config = read_json(SITE_CONFIG, 1024 * 1024)
            results = sync(client_for(config), config, folder, site_config)
            print(json.dumps({"sets": results, "status": "off-site sync completed"}, indent=2))
        finally:
            os.close(fd)
        return 0
    except Exception:  # no credential, endpoint or raw SDK diagnostics in logs
        print("R2 sync refused or incomplete; local backups preserved. "
              "Retry after connectivity, integrity or capacity review.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
