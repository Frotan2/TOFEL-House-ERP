"""Generate a Linux-only TEST release manifest for the already qualified image."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "release"))
from create_customer_package import (IMAGE_TAG, SAFE_VERSION, HEX40, archive_identity,
                                     dependency_manifest, load_gate_evidence, load_json,
                                     sha256, verify_source_checkout, write_utf8)


def assemble(release, labels_path, evidence_path, version, revision):
    if not SAFE_VERSION.fullmatch(version) or not HEX40.fullmatch(revision):
        raise ValueError("Invalid release identity")
    verify_source_checkout(ROOT, revision)
    # Linux installs the whole checkout, not the Windows customer allowlist.
    # Refuse tracked changes elsewhere in the source used by the Linux build.
    # The hosted image qualification writes untracked diagnostic probes; they
    # are not installed from this checkout or included in the release artifact.
    status = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(ROOT), "status", "--porcelain=v1",
         "--untracked-files=no"], capture_output=True, text=True, check=True)
    if status.stdout.strip():
        raise ValueError("Linux release requires unchanged tracked source files")
    archive = release / "toefl-house-erp-app.tar"
    if not release.is_dir() or release.is_symlink() or not archive.is_file() or archive.is_symlink():
        raise ValueError("A regular prebuilt image archive is required")
    if set(release.iterdir()) != {archive}:
        raise ValueError("A new release directory containing only the archive is required")
    labels = load_json(labels_path)
    if (labels.get("org.toefl-house.source-revision") != revision
            or labels.get("org.toefl-house.release-version") != version
            or labels.get("org.toefl-house.source-eol") != "lf-v1"):
        raise ValueError("Image label identity mismatch")
    qualification = load_gate_evidence(evidence_path, revision, target="linux")
    actual_labels, config_digest = archive_identity(archive, labels)
    matrix_hash, dependencies = dependency_manifest(ROOT)
    evidence = release / "ci-gates.json"
    with evidence_path.open("rb") as source, evidence.open("xb") as target:
        shutil.copyfileobj(source, target)
    if load_gate_evidence(evidence, revision, target="linux") != qualification:
        raise ValueError("CI gate evidence changed during assembly")
    archive_hash = sha256(archive)
    evidence_hash = sha256(evidence)
    manifest = {
        "schema_version": 1, "product": "TOEFL House ERP", "release_target": "linux",
        "version": version, "release_status": "TEST PACKAGE - NO REAL DATA",
        "production_authorization": "REJECT", "source_revision": revision,
        "image": {"tag": IMAGE_TAG, "config_digest": config_digest,
                  "archive": "product/release/toefl-house-erp-app.tar",
                  "sha256": archive_hash, "size_bytes": archive.stat().st_size,
                  "labels": actual_labels},
        "dependency_matrix_sha256": matrix_hash, "dependencies": dependencies,
        "qualification": {"scope": qualification["scope"], "evidence": "product/release/ci-gates.json",
                          "sha256": evidence_hash, "repository": qualification["repository"],
                          "source_revision": revision, "gates": qualification["gates"],
                          "real_owner_linux": "NOT_VERIFIED"},
        "provider_attestation": {"type": "GitHub Actions artifact attestation",
                                 "required_for_delivery": True},
        "generated_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    write_utf8(release / "toefl-house-erp-app.tar.sha256", archive_hash + "  toefl-house-erp-app.tar\n")
    write_utf8(release / "ci-gates.json.sha256", evidence_hash + "  ci-gates.json\n")
    path = release / "release-manifest.json"
    write_utf8(path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    write_utf8(release / "release-manifest.json.sha256", sha256(path) + "  release-manifest.json\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        assemble(args.release, args.labels, args.evidence, args.version, args.revision)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Linux release assembly refused; no production authorization.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
