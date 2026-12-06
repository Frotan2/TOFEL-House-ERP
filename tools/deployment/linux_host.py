#!/usr/bin/env python3
"""Fail-closed, synthetic-only Linux appliance qualification entry point.

Uses the existing product Compose and release-verification contract. Never
activates a site, grants access, changes a firewall or deletes data.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "release"))
from create_customer_package import (archive_identity, dependency_manifest, load_gate_evidence,
                                     MAX_EVIDENCE_BYTES, SAFE_VERSION)  # noqa: E402

TAG = "toefl-house-erp-app:local"
PROJECT = "toefl-house-erp"
HEX = re.compile(r"[0-9a-f]{64}\Z")
REV = re.compile(r"[0-9a-f]{40}\Z")
ENV = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
       "LANG": "C.UTF-8", "HOME": "/root", "DOCKER_CONFIG": "/root/.docker"}
REPOSITORY = "Frotan2/TOFEL-House-ERP"
WORKFLOW = REPOSITORY + "/.github/workflows/product-image.yml"
GH_ENV = {**ENV, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1",
          "GH_HOST": "github.com"}
DOCKER = ["docker", "--host", "unix:///var/run/docker.sock"]
GIB = 1024**3
INSTALL_LOCK_DIRECTORY = Path("/run/toefl-house-erp-installer")
OWNER_TRUST_DIRECTORY = Path("/etc/toefl-house-erp/trust")
FINGERPRINT = re.compile(r"[0-9A-F]{40}(?:[0-9A-F]{24})?\Z")


class QualificationRefused(ValueError):
    """Fixed, credential-free operator diagnostic from a qualification guard."""


def require(ok, message):
    if not ok:
        raise QualificationRefused(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(args, timeout=60, capture=True):
    return subprocess.run(args, env=ENV, cwd=ROOT, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, text=True).stdout


def docker(*args, timeout=60):
    return run([*DOCKER, *args], timeout=timeout)


def release_file(release, name):
    """Refuse aliases, special files and incomplete release directories."""
    require(release.is_dir() and not release.is_symlink(),
            "Use a regular release directory")
    path = release / name
    require(stat.S_ISREG(path.lstat().st_mode), "Use regular release files")
    return path


def verify_release(release, trusted_manifest, revision):
    require(bool(HEX.fullmatch(trusted_manifest)), "A trusted manifest SHA-256 is required")
    require(bool(REV.fullmatch(revision)), "An exact source revision is required")
    manifest_path = release_file(release, "release-manifest.json")
    require(manifest_path.stat().st_size <= 1024**2, "Manifest is too large")
    raw = manifest_path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == trusted_manifest,
            "Manifest differs from independently trusted release record")
    m = json.loads(raw)
    require(isinstance(m, dict) and type(m.get("schema_version")) is int
            and m.get("schema_version") == 1 and m.get("product") == "TOEFL House ERP"
            and m.get("release_status") == "TEST PACKAGE - NO REAL DATA"
            and m.get("production_authorization") == "REJECT"
            and m.get("release_target") == "linux"
            and m.get("source_revision") == revision, "Release identity or safety scope mismatch")
    require(isinstance(m.get("version"), str) and bool(SAFE_VERSION.fullmatch(m["version"])),
            "Invalid release version")
    require(m.get("provider_attestation") == {
        "type": "GitHub Actions artifact attestation", "required_for_delivery": True},
        "Release must require independent publisher attestation")
    matrix_hash, dependencies = dependency_manifest(ROOT)
    require(m.get("dependency_matrix_sha256") == matrix_hash
            and m.get("dependencies") == dependencies,
            "Release dependency matrix differs from the selected source")
    image = m["image"]
    require(isinstance(image, dict), "Invalid image metadata")
    archive = release_file(release, "toefl-house-erp-app.tar")
    require(image["tag"] == TAG and image["archive"] == "product/release/toefl-house-erp-app.tar"
            and image["size_bytes"] == archive.stat().st_size
            and digest(archive) == image["sha256"], "Image archive integrity failed")
    labels = image["labels"]
    require(isinstance(labels, dict), "Invalid image labels")
    require(labels.get("org.toefl-house.source-revision") == revision
            and labels.get("org.toefl-house.release-version") == m["version"]
            and labels.get("org.toefl-house.source-eol") == "lf-v1", "Image labels mismatch")
    actual_labels, config_digest = archive_identity(archive, labels)
    require(actual_labels == labels and config_digest == image["config_digest"],
            "Image config or layer identity mismatch")
    evidence = release_file(release, "ci-gates.json")
    q = m["qualification"]
    require(isinstance(q, dict), "Invalid qualification metadata")
    require(q.get("evidence") == "product/release/ci-gates.json"
            and q.get("source_revision") == revision
            and q.get("real_owner_linux") == "NOT_VERIFIED",
            "Invalid Linux qualification scope")
    require(evidence.stat().st_size <= MAX_EVIDENCE_BYTES, "CI evidence is too large")
    require(digest(evidence) == q["sha256"], "CI evidence hash mismatch")
    gates = load_gate_evidence(evidence, revision, target="linux")
    require(gates["gates"] == q["gates"] and gates["source_revision"] == revision
            and gates["repository"] == q["repository"] and gates["scope"] == q["scope"],
            "Manifest qualification mismatch")
    return m


def trusted_executable(name):
    path = shutil.which(name, path=ENV["PATH"])
    require(path is not None, "Required trusted tool missing: " + name)
    resolved = Path(path).resolve(strict=True)
    assert_trusted_path(resolved)
    require(stat.S_ISREG(resolved.stat().st_mode)
                 and os.access(resolved, os.X_OK), "Invalid trusted tool: " + name)
    return str(resolved)


def verify_publisher(release, manifest_hash, revision, gh):
    # Verify the exact bytes that were independently selected by the operator.
    assert_trusted_path(release)
    for name in ("release-manifest.json", "ci-gates.json", "toefl-house-erp-app.tar"):
        assert_trusted_path(release / name)
    require(run(["git", "rev-parse", "HEAD"]).strip() == revision,
                 "Checkout does not match selected revision")
    require(not run(["git", "status", "--porcelain",
                               "--untracked-files=normal"]).strip(),
                 "Use a clean exact release checkout")
    manifest = verify_release(release, manifest_hash, revision)
    require(manifest["qualification"]["repository"].lower() == REPOSITORY.lower(),
                 "Release gates are not from the official repository")
    subprocess.run([gh, "attestation", "verify", str(release / "release-manifest.json"),
                    "--repo", REPOSITORY, "--signer-workflow", WORKFLOW,
                    "--source-digest", revision, "--deny-self-hosted-runners"],
                   cwd=ROOT, env=GH_ENV, check=True, timeout=180,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # No caller-supplied assertion can substitute for the cryptographic check.
    return manifest



def owner_release_identity(release):
    """Extract proposed identity only; never treat this as authentication."""
    assert_trusted_path(release)
    path = release_file(release, "release-manifest.json")
    assert_trusted_path(path)
    require(path.stat().st_size <= 1024**2, "Manifest is too large")
    raw = path.read_bytes()
    value = json.loads(raw)
    require(isinstance(value, dict) and isinstance(value.get("source_revision"), str)
            and bool(REV.fullmatch(value["source_revision"])), "Invalid source revision")
    return hashlib.sha256(raw).hexdigest(), value["source_revision"]


def owner_trust_identity():
    """Validate locally provisioned trust files without inspecting a release."""
    trust = OWNER_TRUST_DIRECTORY
    assert_trusted_path(trust)
    require(trust.is_dir(), "Owner trust directory is required")
    keyring = trust / "publisher.gpg"
    fingerprint_file = trust / "publisher.fingerprint"
    for path, limit in ((keyring, 1024**2), (fingerprint_file, 256)):
        assert_trusted_path(path)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and 0 < info.st_size <= limit, "Invalid owner trust file")
    fingerprint = fingerprint_file.read_text(encoding="ascii").strip()
    require(bool(FINGERPRINT.fullmatch(fingerprint)), "Invalid owner signing fingerprint")
    return keyring, fingerprint


def verify_owner_signature(release):
    """Verify a qualified manifest against independently provisioned trust."""
    keyring, fingerprint = owner_trust_identity()
    trust = OWNER_TRUST_DIRECTORY
    manifest = release_file(release, "release-manifest.json")
    signature = release_file(release, "release-manifest.json.sig")
    for path, limit in ((manifest, 1024**2), (signature, 65536)):
        assert_trusted_path(path)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and 0 < info.st_size <= limit, "Invalid owner signature file")
    verified = subprocess.run(
        [trusted_executable("gpgv"), "--homedir", str(trust), "--keyring", str(keyring),
         "--status-fd", "1", str(signature), str(manifest)],
        cwd=ROOT, env=ENV, check=True, timeout=60,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    records = [line.split()[1:] for line in verified.stdout.splitlines()
               if line.startswith("[GNUPG:] ")]
    good = [row for row in records if row and row[0] == "VALIDSIG"]
    rejected = {"BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG",
                "KEYEXPIRED", "SIGEXPIRED", "KEYREVOKED", "NO_PUBKEY"}
    require(len(good) == 1 and len(good[0]) >= 10 and good[0][1] == fingerprint
            and good[0][8] in {"8", "9", "10"}  # SHA-256 / SHA-384 / SHA-512
            and not any(row and row[0] in rejected for row in records),
            "Owner signature does not match the independently pinned signing key")


def verify_owner_release(release, manifest_hash, revision):
    """Alternative local verification after the owner's release approval."""
    assert_trusted_path(release)
    for name in ("release-manifest.json", "ci-gates.json", "toefl-house-erp-app.tar"):
        assert_trusted_path(release / name)
    verify_owner_signature(release)
    require(run(["git", "rev-parse", "HEAD"]).strip() == revision,
            "Checkout does not match selected revision")
    require(not run(["git", "status", "--porcelain",
                     "--untracked-files=normal"]).strip(), "Use a clean exact release checkout")
    manifest = verify_release(release, manifest_hash, revision)
    require(manifest["qualification"]["repository"].lower() == REPOSITORY.lower(),
            "Release gates are not from the official repository")
    return manifest


def assert_local_engine(*, trial_capacity=True):
    require(sys.platform == "linux" and os.geteuid() == 0,
            "Use a dedicated Linux host and authorized root administration")
    sock = Path("/var/run/docker.sock")
    require(stat.S_ISSOCK(sock.stat().st_mode), "Local Docker socket is unavailable")
    info = json.loads(docker("info", "--format", "{{json .}}"))
    require(info.get("OSType") == "linux" and info.get("Architecture") in ("x86_64", "amd64"),
            "Linux amd64 Docker Engine is required")
    require(not info.get("Swarm", {}).get("LocalNodeState") == "active",
            "Do not use a shared Swarm host")
    if trial_capacity:
        version = info.get("ServerVersion", "")
        match = re.fullmatch(r"(\d+)\.\d+\.\d+(?:[+~-][A-Za-z0-9.+~-]+)?", version) if isinstance(version, str) else None
        require(match is not None and int(match.group(1)) >= 28,
                "A supported Docker Engine 28 or newer is required for loopback publishing")
        require(info.get("MemTotal", 0) >= 3500 * 1024**2,
                "At least a nominal 4 GiB host is needed for this trial")
        require(info.get("NCPU", 0) >= 2, "At least two vCPUs are required for the trial")
        require(shutil.disk_usage(ROOT).free >= 30 * GIB,
                "At least 30 GiB free in the installation filesystem is required")
        require(shutil.disk_usage(info["DockerRootDir"]).free >= 30 * GIB,
                "At least 30 GiB free in the Docker filesystem is required")
    docker("compose", "version")
    return info


def assert_fresh(data, volumes, containers):
    # A missing password never establishes freshness. Any partial data
    # directory, named volume or container is a preservation hold.
    require(not os.path.lexists(data), "Existing or partial installation data; stop")
    require(not any(n.startswith(PROJECT + "_") or n.startswith(PROJECT + "-")
                    for n in volumes), "Existing ERP volume; stop")
    require(not any(n.startswith(PROJECT + "-") or n.startswith(PROJECT + "_")
                    for n in containers), "Existing ERP container; stop")


def assert_trusted_path(path):
    # Privileged scripts and release archives must not be replaceable by an
    # unrelated user. The release directory is copied into a root-owned location.
    for part in (path, *path.parents):
        st = part.lstat()
        require(not stat.S_ISLNK(st.st_mode) and st.st_uid == 0
                and not st.st_mode & 0o022, "Use root-owned, non-writable deployment paths")


def lightweight_override():
    """Conservative Linux trial profile, not a production capacity guarantee."""
    return {"services": {
        "web": {"environment": {"ERP_WEB_WORKERS": "1"}},
        "db": {"command": [
            "--character-set-server=utf8mb4",
            "--collation-server=utf8mb4_unicode_ci",
            "--innodb-buffer-pool-size=128M",
            "--max-connections=40",
            "--table-open-cache=400",
        ]},
    }}


def compose_files(root):
    base = root / "product" / "docker-compose.yml"
    override = root / "product" / "data" / ".linux-compose-profile.json"
    files = ["-f", str(base)]
    if os.path.lexists(override):
        assert_trusted_path(override)
        require(override.is_file() and override.stat().st_size <= 16384
                and json.loads(override.read_text()) == lightweight_override(),
                "Unknown Linux capacity override; preserve installation")
        files += ["-f", str(override)]
    return files


def compose(*args, timeout=60):
    return docker("compose", "--project-name", PROJECT, "--env-file", "/dev/null",
                  *compose_files(ROOT), *args, timeout=timeout)


def capacity_profile(ram_bytes):
    """Advisory classification, never a production capacity approval."""
    if ram_bytes < 3500 * 1024**2:
        return "below-trial-minimum"
    if ram_bytes < 7 * GIB:
        return "lightweight-trial"
    if ram_bytes < 14 * GIB:
        return "standard-trial"
    return "higher-capacity-trial"


def preflight_report():
    """Read-only inventory; no removal, installation or activation."""
    info = assert_local_engine()
    data = ROOT / "product" / "data"
    assert_trusted_path(ROOT)
    volumes = docker("volume", "ls", "--format", "{{.Name}}").splitlines()
    containers = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
    assert_fresh(data, volumes, containers)
    require(not volumes and not containers, "Dedicated empty Docker host required; preserve existing workloads")
    require(not docker("image", "ls", "--quiet", TAG).strip(),
            "Existing application image; preserve it and use the recovery or maintenance path")
    return {"status": "fresh-trial preflight only",
            "profile": capacity_profile(info["MemTotal"]),
            "ram_bytes": info["MemTotal"], "cpus": info["NCPU"],
            "installation_free_bytes": shutil.disk_usage(ROOT).free,
            "docker_free_bytes": shutil.disk_usage(info["DockerRootDir"]).free,
            "production_authorization": "REJECT",
            "next_step": "Run linux_install.py install with trusted release identity and --synthetic-only"}


def runtime_dependency_images():
    """Resolve the exact digest references in the reviewed source matrix.

    No pull or mutation: inspect only locally present pinned images.
    """
    path = ROOT / "docs" / "engineering" / "foundation-version-matrix.json"
    assert_trusted_path(path)
    matrix = json.loads(path.read_text())
    expected = {}
    for name in ("mariadb", "redis"):
        rows = [row for row in matrix["components"] if row.get("name") == name]
        require(len(rows) == 1, "Missing or duplicate pinned runtime dependency")
        ref = rows[0].get("image_digest")
        require(isinstance(ref, str) and bool(re.fullmatch(name + r"@sha256:[0-9a-f]{64}", ref)),
                "Invalid pinned runtime dependency")
        images = json.loads(docker("image", "inspect", ref))
        require(isinstance(images, list) and len(images) == 1 and isinstance(images[0], dict),
                "Unexpected pinned runtime image observation")
        image = images[0]
        require(isinstance(image.get("Id"), str)
                and bool(re.fullmatch(r"sha256:[0-9a-f]{64}", image["Id"]))
                and image.get("Os") == "linux" and image.get("Architecture") == "amd64",
                "Invalid pinned runtime image identity")
        # Docker may canonicalize Docker Hub's official repository name.
        repo_digests = image.get("RepoDigests")
        require(isinstance(repo_digests, list) and any(candidate in repo_digests for candidate in (
            ref, "docker.io/library/" + ref, "library/" + ref)),
            "Local runtime image lacks reviewed repository digest")
        expected[name] = image["Id"]
    return {"db": expected["mariadb"], "redis-queue": expected["redis"],
            "redis-cache": expected["redis"]}


def service_readiness(report):
    """Classify local observations; never authorize real data."""
    expected = {PROJECT + "-" + name for name in (
        "bootstrap", "web", "worker", "scheduler", "socketio", "db",
        "redis-queue", "redis-cache")}
    services = report["services"]
    by_name = {item["name"]: item for item in services}
    if set(by_name) != expected or len(by_name) != len(services) or report["missing_services"]:
        return "incomplete"
    if report.get("unrecognized_services"):
        return "needs-review"
    if any(item["oom_killed"] is not False
           or type(item["exit_code"]) is not int or item["exit_code"] != 0
           for item in services):
        return "needs-review"
    bootstrap = by_name[PROJECT + "-bootstrap"]
    if bootstrap["state"] != "exited":
        return "starting"
    for name in expected - {PROJECT + "-bootstrap"}:
        item = by_name[name]
        if item["state"] != "running":
            return "needs-review"
        if item["health"] not in ("healthy", "starting", "not configured"):
            return "needs-review"
        if item["health"] == "starting":
            return "starting"
        if name.rsplit(PROJECT + "-", 1)[-1] in {
                "web", "socketio", "db", "redis-queue", "redis-cache"}:
            if item["health"] != "healthy":
                return "needs-review"
    return "local-services-observed-ready"


@contextmanager
def installation_lock():
    """One guarded fresh installation per host, even across source checkouts."""
    require(sys.platform == "linux" and os.geteuid() == 0,
            "Use authorized root administration on Linux")
    import fcntl
    directory = INSTALL_LOCK_DIRECTORY
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    assert_trusted_path(directory)
    require(directory.is_dir() and stat.S_IMODE(directory.stat().st_mode) == 0o700,
            "Invalid installation lock directory")
    fd = os.open(directory / "fresh.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        state = os.fstat(fd)
        require(stat.S_ISREG(state.st_mode) and state.st_uid == 0
                and stat.S_IMODE(state.st_mode) == 0o600 and state.st_nlink == 1,
                "Invalid installation lock file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise QualificationRefused("Another guarded installation is running") from None
        yield
    finally:
        os.close(fd)


INSTALL_STAGES = ("claimed", "configuration", "image-import", "dependency-pull",
                  "compose-start", "marker-write", "complete")


def write_install_progress(data, revision, image_id, stage):
    """Durable non-secret checkpoint. A partial install is never auto-resumed."""
    require(stage in INSTALL_STAGES and bool(REV.fullmatch(revision))
            and bool(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)),
            "Invalid installation checkpoint")
    payload = {"schema_version": 1, "revision": revision, "image_id": image_id,
               "stage": stage, "updated_utc": datetime.now(timezone.utc).isoformat(),
               "production_authorization": "REJECT"}
    target = data / ".linux-install-progress.json"
    if os.path.lexists(target):
        assert_trusted_path(target)
        require(stat.S_ISREG(target.lstat().st_mode), "Invalid installation checkpoint file")
    # Atomic replacement ensures a killed process leaves either the previous
    # checkpoint or the next one, never a partly written JSON record.
    fd, name = tempfile.mkstemp(prefix=".install-progress-", dir=data)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, target)
        directory = os.open(data, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def read_install_progress(data):
    target = data / ".linux-install-progress.json"
    if os.path.lexists(data):
        assert_trusted_path(data)
        require(data.is_dir(), "Invalid installation data directory")
    if not os.path.lexists(target):
        return None
    assert_trusted_path(target)
    st = target.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o600 and st.st_size <= 4096,
            "Invalid installation checkpoint file")
    value = json.loads(target.read_text())
    require(isinstance(value, dict) and set(value) == {
        "schema_version", "revision", "image_id", "stage", "updated_utc",
        "production_authorization"} and type(value["schema_version"]) is int
        and value["schema_version"] == 1 and isinstance(value["revision"], str)
        and bool(REV.fullmatch(value["revision"])) and isinstance(value["image_id"], str)
        and bool(re.fullmatch(r"sha256:[0-9a-f]{64}", value["image_id"]))
        and value["stage"] in INSTALL_STAGES
        and value["production_authorization"] == "REJECT"
        and isinstance(value["updated_utc"], str), "Invalid installation checkpoint")
    # Emit only allowlisted validated fields; do not echo arbitrary file content.
    timestamp = datetime.fromisoformat(value["updated_utc"])
    require(timestamp.tzinfo is not None, "Invalid installation checkpoint timestamp")
    return {**value, "updated_utc": timestamp.isoformat()}


def fresh_trial(release, manifest_hash, revision, *, owner_signed=False):
    with installation_lock():
        return _fresh_trial(release, manifest_hash, revision, owner_signed=owner_signed)


def _fresh_trial(release, manifest_hash, revision, *, owner_signed=False):
    info = assert_local_engine()
    assert_trusted_path(ROOT)
    assert_trusted_path(release)
    for f in (ROOT / "product" / "docker-compose.yml",
              ROOT / "tools" / "release" / "create_customer_package.py",
              ROOT / "tools" / "release" / "verify_ci_gates.py",
              release / "release-manifest.json", release / "ci-gates.json",
              release / "toefl-house-erp-app.tar"):
        assert_trusted_path(f)
    # Every write-capable entry point must verify publisher identity while
    # holding the host lock. Byte-only verification is diagnostic, not trust.
    if owner_signed:
        m = verify_owner_release(release, manifest_hash, revision)
        # Offline mode never pulls: refuse missing or unqualified digest references
        # before claiming any application storage.
        runtime_dependency_images()
    else:
        m = verify_publisher(release, manifest_hash, revision, trusted_executable("gh"))
    data = ROOT / "product" / "data"
    # The directory is an atomic, durable fresh-install claim. Never remove it
    # on failure. The next invocation refuses instead of rotating credentials.
    volumes = docker("volume", "ls", "--format", "{{.Name}}").splitlines()
    containers = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
    assert_fresh(data, volumes, containers)
    require(not volumes and not containers,
            "Dedicated empty Docker host required; preserve existing workloads")
    require(not docker("image", "ls", "--quiet", TAG).strip(),
            "Existing application image; use a clean dedicated trial host")
    data.mkdir(mode=0o700)
    # Persist the fresh-install claim itself before creating credentials.
    parent_fd = os.open(data.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)
    (data / ".installation-claim").mkdir(mode=0o700)
    image_id = m["image"]["config_digest"]

    def checkpoint(stage):
        write_install_progress(data, revision, image_id, stage)

    checkpoint("claimed")
    checkpoint("configuration")
    # Only fresh synthetic trials use the automatic capacity profile.
    # Existing deployments are never rewritten or tuned by this entry point.
    if capacity_profile(info["MemTotal"]) == "lightweight-trial":
        with (data / ".linux-compose-profile.json").open("x", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(lightweight_override(), stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
    for name in ("sites", "logs", "activation", "secrets"):
        (data / name).mkdir(mode=0o700 if name == "secrets" else 0o755)
    # Bootstrap runs as frappe (UID 1000). Its bind-mounted credential file
    # must be readable by that UID, while host traversal stays root-only.
    secret = data / "secrets" / "db.env"
    with secret.open("x", encoding="ascii") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write("MARIADB_ROOT_PASSWORD=" + secrets.token_hex(32) + "\n")
        f.flush()
        os.fsync(f.fileno())
        os.fchown(f.fileno(), 1000, 1000)
    checkpoint("image-import")
    docker("load", "-i", str(release / "toefl-house-erp-app.tar"), timeout=1800)
    loaded = json.loads(docker("image", "inspect", TAG))[0]
    require(loaded["Id"] == m["image"]["config_digest"]
            and loaded["Config"]["Labels"] == m["image"]["labels"]
            and loaded["Os"] == "linux" and loaded["Architecture"] == "amd64",
            "Imported image identity mismatch; preserved trial storage")
    # Resolve only the two digest-pinned infrastructure images; no app build.
    checkpoint("dependency-pull")
    if not owner_signed:
        compose("pull", "db", "redis-cache", "redis-queue", timeout=1800)
    else:
        runtime_dependency_images()
    checkpoint("compose-start")
    compose("up", "-d", "--no-build", "--pull", "never", timeout=3600)
    # This local provenance marker is intentionally outside activation/. It
    # identifies a fresh, non-production trial; it grants no site privileges.
    checkpoint("marker-write")
    with (data / ".linux-trial.json").open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump({"schema_version": 1, "scope": "SYNTHETIC TRIAL ONLY",
                   "revision": revision, "image_id": m["image"]["config_digest"],
                   "production_authorization": "REJECT"}, stream, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    checkpoint("complete")
    print("Synthetic trial started. Readiness, activation and recovery are NOT established.",
          file=sys.stderr)
    return m


def resource_snapshot(*, include_stats=True):
    """Observe existing containers only. No configuration, restart or repair."""
    assert_local_engine(trial_capacity=False)
    expected = {PROJECT + "-" + name for name in (
        "bootstrap", "web", "worker", "scheduler", "socketio", "db",
        "redis-queue", "redis-cache")}
    names = set(docker("ps", "-a", "--format", "{{.Names}}").splitlines())
    present = sorted(expected & names)
    services = []
    for name in present:
        # Do not request container environment, labels, logs or mount details.
        state = json.loads(docker("inspect", "--type", "container",
                                  "--format", "{{json .State}}", name))
        health = state.get("Health") or {}
        services.append({"name": name, "state": state.get("Status", "unknown"),
                         "health": health.get("Status", "not configured"),
                         "oom_killed": state.get("OOMKilled"),
                         "exit_code": state.get("ExitCode")})
    stats = []
    running = [item["name"] for item in services if item["state"] == "running"]
    if running and include_stats:
        output = docker("stats", "--no-stream", "--format", "{{json .}}",
                        *running, timeout=45)
        for line in output.splitlines():
            row = json.loads(line)
            require(row.get("Name") in running, "Unexpected stats container")
            stats.append({key: row.get(key) for key in
                          ("Name", "CPUPerc", "MemUsage", "MemPerc", "PIDs")})
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
            mem[key + "_kib"] = int(value.split()[0])
    return {"status": "point-in-time observation; not workload qualification",
            "host_memory": mem, "host_load": os.getloadavg(),
            "installation_free_bytes": shutil.disk_usage(ROOT).free,
            "missing_services": sorted(expected - names),
            "unrecognized_services": sorted(name for name in names - expected
                                            if name.startswith((PROJECT + "-", PROJECT + "_"))),
            "services": services, "container_stats": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("verify", "preflight", "fresh-trial", "resources", "status"))
    parser.add_argument("--release", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--revision")
    parser.add_argument("--synthetic-only", action="store_true")
    a = parser.parse_args()
    try:
        if a.command == "resources":
            print(json.dumps(resource_snapshot(), indent=2))
            return 0
        if a.command == "status":
            report = resource_snapshot()
            readiness = service_readiness(report)
            print(json.dumps({"readiness": readiness, "observations": report,
                              "scope": "SERVICE OBSERVATION ONLY",
                              "site_mode": "NOT VERIFIED",
                              "next_step": "Use setup.sh status for trial checks",
                              "production_authorization": "REJECT"}, indent=2))
            return 0 if readiness == "local-services-observed-ready" else 1
        if a.command == "preflight":
            print(json.dumps(preflight_report(), indent=2))
            return 0
        require(a.release and a.manifest_sha256 and a.revision, "Release identity arguments required")
        if a.command == "verify":
            verify_release(a.release.absolute(), a.manifest_sha256, a.revision)
            print("Release bytes and recorded gates match the supplied trusted identity.")
        else:
            require(a.synthetic_only, "Explicit --synthetic-only is required")
            fresh_trial(a.release.absolute(), a.manifest_sha256, a.revision)
        return 0
    except QualificationRefused as exc:
        # Only the fixed messages passed to require() are emitted. Never emit
        # arbitrary subprocess output, paths, malformed input or secret data.
        print("Qualification refused: " + str(exc), file=sys.stderr)
        print("No cleanup attempted; preserve existing and partial storage.", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, KeyboardInterrupt):
        print("Qualification refused or interrupted. No cleanup attempted; "
              "preserve existing and partial storage. Review securely.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
