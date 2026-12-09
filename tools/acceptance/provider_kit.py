"""Build a provider kit for the Windows acceptance job.

The acceptance job must exercise the *real* installer, so the kit has to be
a disposable test variant: the base is built from this exact revision with
the repository's official Dockerfile; the experimental engine is then added
in a separate labeled image layer. This image is never a release input.

This is provider/CI tooling only. It never runs on a customer computer.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
IMAGE = "toefl-house-erp-app:local"
BASE_IMAGE = "toefl-house-erp-app:experimental-base"
DB_SOURCE = "mariadb@sha256:2d2f4095530294735a857cfe22bb101e19b0849b416911c796ec4aa81b164a62"
CACHE_SOURCE = "redis@sha256:75934ddb37bfaebe3b4082ba673cac39f66495244134f33dd0a502ce03cdcd36"
DB_TAG = "toefl-house-erp-db:bundled"
CACHE_TAG = "toefl-house-erp-cache:bundled"

KIT_FILES = (
    "TOEFL House ERP.vbs",
    "product/docker-compose.yml",
    "product/windows/TOEFL House ERP.ps1",
    "product/windows/Run TOEFL House ERP.ps1",
    "product/windows/Prepare This PC.ps1",
    "product/windows/Import Offline Runtime.ps1",
    "product/windows/Check This PC.ps1",
    "product/windows/OWNER ACCEPTANCE GUIDE.txt",
    "product/windows/OWNER HANDBOOK.txt",
    "product/windows/DAILY USE GUIDE.txt",
    "product/windows/Verify Package Image.ps1",
    "product/windows/Test Local Docker.ps1",
    "product/windows/Test Fresh Installation.ps1",
    "product/windows/Test Existing Installation.ps1",
    "product/windows/Test Official Manual Setup.ps1",
    "product/windows/Create ERP Desktop Shortcut.ps1",
    "product/windows/Backup TOEFL House ERP.ps1",
    "product/windows/Backup TOEFL House ERP.cmd",
    "product/windows/Install TOEFL House ERP.cmd",
    "product/windows/Start TOEFL House ERP.cmd",
    "product/windows/Stop TOEFL House ERP.cmd",
    "product/windows/Repair TOEFL House ERP.cmd",
    "product/windows/Update TOEFL House ERP.ps1",
    "product/windows/updater-strings.json",
    "product/windows/toefl-house.ico",
    "product/windows/toefl-house-logo.png",
    "product/updates/channel.json",
    "docs/engineering/foundation-version-matrix.json",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def docker(*arguments: str, timeout: int = 7200) -> str:
    environment = dict(os.environ)
    # Build on the native Linux provider, not a remote Windows/WSL daemon.
    # Preserve the reviewed Dockerfile and pinned dependency inputs.
    environment.pop("DOCKER_HOST", None)
    environment.pop("DOCKER_CONTEXT", None)
    completed = subprocess.run(["docker", *arguments], capture_output=True, text=True,
                               timeout=timeout, check=False, env=environment)
    if completed.returncode != 0:
        sys.stderr.write((completed.stdout or "")[-4000:] + (completed.stderr or "")[-4000:])
        raise SystemExit(f"docker failed: {' '.join(arguments[:3])}")
    return completed.stdout


def build_image(revision: str, version: str, image: Path) -> dict:
    print("building the application image from this revision")
    docker("build",
           "--build-arg", "NODE_TARBALL_SHA256=fd8e59d5a511510f6a298afb548f18c7d2b1be404d8b4a27d94fbe49f56cb2d6",
           "--build-arg", f"TOEFL_HOUSE_SOURCE_REVISION={revision}",
           "--build-arg", f"TOEFL_HOUSE_RELEASE_VERSION={version}",
           "-f", "product/app.Dockerfile", "-t", BASE_IMAGE, ".", timeout=14400)
    # The released Dockerfile must never contain the experimental data engine.
    # Add it only in a disposable, explicit test overlay with a unique label.
    with tempfile.TemporaryDirectory(prefix="th-experimental-image-") as folder:
        context = Path(folder)
        shutil.copy2(ROOT / "product" / "lifecycle.py", context / "lifecycle.py")
        (context / "Dockerfile").write_text(
            f"FROM {BASE_IMAGE}\n"
            "LABEL org.toefl-house.experimental-lifecycle=synthetic-only\n"
            "COPY lifecycle.py /product/lifecycle.py\n", encoding="utf-8")
        docker("build", "--pull=false", "-t", IMAGE, str(context), timeout=3600)
    identity = json.loads(docker("image", "inspect", IMAGE, "--format", "{{json .}}"))
    labels = identity["Config"].get("Labels") or {}
    if (identity.get("Os") != "linux" or identity.get("Architecture") != "amd64"
            or labels.get("org.toefl-house.source-revision") != revision
            or labels.get("org.toefl-house.release-version") != version
            or labels.get("org.toefl-house.source-eol") != "lf-v1"
            or labels.get("org.toefl-house.experimental-lifecycle") != "synthetic-only"):
        raise SystemExit("provider image does not bind the exact source and version")
    docker("save", "--output", str(image), IMAGE, timeout=7200)
    # The compiled seed is taken from the very same image. Never populate it
    # from the host or a prior release.
    seed = image.parent.parent / "assets-seed"
    seed.mkdir()
    container = docker("create", IMAGE).strip()
    try:
        docker("cp", f"{container}:/build/assets-seed/.", str(seed))
    finally:
        docker("rm", container)
    return {
        "tag": IMAGE,
        "archive": f"product/release/{image.name}",
        "sha256": sha256(image),
        "size_bytes": image.stat().st_size,
        "config_digest": identity["Id"],
        "labels": labels,
    }


def save_runtime(source: str, tag: str, destination: Path) -> dict:
    docker("pull", "--platform", "linux/amd64", source, timeout=7200)
    docker("tag", source, tag)
    identity = json.loads(docker("image", "inspect", tag, "--format", "{{json .}}"))
    docker("save", "--output", str(destination), tag, timeout=3600)
    return {
        "key": "db" if tag == DB_TAG else "cache",
        "source": source,
        "tag": tag,
        "file": destination.name,
        "sha256": sha256(destination),
        "config": identity["Config"],
        "layers": identity["RootFS"]["Layers"],
    }


def copy_kit(kit: Path) -> None:
    for relative in KIT_FILES:
        source = ROOT / relative
        target = kit / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--version", default="")
    arguments = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Experimental provider is restricted to disposable hosted CI.")
    revision = arguments.revision.strip().lower()
    if len(revision) != 40 or any(character not in "0123456789abcdef" for character in revision):
        raise SystemExit("a full source revision is required")
    version = arguments.version or "2026.12.1"
    kit = arguments.output.resolve()
    if kit.exists() or kit.is_symlink():
        raise SystemExit("refusing to overwrite an existing provider kit")
    if os.name == "nt":
        raise SystemExit("build provider inputs on the native Linux runner")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if head != revision:
        raise SystemExit("provider checkout revision differs from requested source")
    release = kit / "product" / "release"
    release.mkdir(parents=True)
    copy_kit(kit)

    archive = release / "toefl-house-erp-app.tar"
    image = build_image(revision, version, archive)
    runtime = [save_runtime(DB_SOURCE, DB_TAG, release / "db-image.tar"),
               save_runtime(CACHE_SOURCE, CACHE_TAG, release / "cache-image.tar")]
    (release / "offline-runtime.json").write_text(
        json.dumps({"schema_version": 1, "source_revision": revision, "images": runtime}, indent=2) + "\n", encoding="utf-8")

    manifest = {
        "schema_version": 1,
        "product": "TOEFL House ERP",
        "version": version,
        "release_status": "TEST PACKAGE - NO REAL DATA",
        "production_authorization": "REJECT",
        "release_sequence": 2026120100,
        "source_revision": revision,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "image": image,
        "provider_attestation": {"type": "GitHub Actions artifact attestation",
                                 "required_for_delivery": True},
    }
    (release / "release-manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (release / "release-manifest.json.sha256").write_text(
        sha256(release / "release-manifest.json") + "  release-manifest.json\n", encoding="utf-8")
    (release / "toefl-house-erp-app.tar.sha256").write_text(
        sha256(archive) + "  toefl-house-erp-app.tar\n", encoding="utf-8")
    print(json.dumps({"kit": str(kit), "version": version, "revision": revision,
                      "image_sha256": image["sha256"], "bytes": image["size_bytes"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
