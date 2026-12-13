#!/usr/bin/env python3
"""Windows host lifecycle: one authoritative install/upgrade/repair/recover path.

This module runs on the *Windows host*.  It never touches Frappe, MariaDB or
site files directly: every operation on institutional data is delegated to
``product/lifecycle.py`` executed **inside the verified application image**,
under that site's own credentials.  The host owns only what a host can own:
the installation folder, the application-image identity, Docker state and the
append-only lifecycle journal.

Commands (all machine readable: one ``TH_HOST`` JSON line on stdout):

    inspect    read-only classification of this computer
    prepare    Windows prerequisites (Docker Desktop / WSL2)
    install    fresh installation of an empty computer
    upgrade    in-place upgrade of an existing installation
    repair     recover application code, never the database
    recover    resume an interrupted upgrade (journal driven)
    open       daily access: start if needed, then open the ERP
    status     version, identity and health summary
    backup     verified snapshot of the institutional data
    rollback   restore a verified upgrade backup

Exit codes are stable and documented in docs/WINDOWS-LIFECYCLE.md:
    0 success, 10 upgraded, 11 no change, 20 safe refusal,
    21 rolled back, 22 rollback required, 23 recovery needs attention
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
import time
import urllib.error
import urllib.request
import uuid

PRODUCT = "TOEFL House ERP"
SITE = "toeflhouse.localhost"
MARKER = "TH_HOST"
IMAGE_TAG = "toefl-house-erp-app:local"
DB_VOLUME = "toefl-house-erp_db-data"
WEB_PORT = 8000
PROJECT = "toefl-house-erp"

EXIT_OK = 0
EXIT_UPGRADED = 10
EXIT_UNCHANGED = 11
EXIT_REFUSED = 20
EXIT_ROLLED_BACK = 21
EXIT_ROLLBACK_REQUIRED = 22
EXIT_RECOVERY = 23

SAFE_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
SAFE_RUN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,120}:[A-Za-z0-9._-]{1,120}$")
SAFE_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
LIVE_RUNTIME = ("docker-compose.yml", "docker-compose.override.yml", "windows")
DATA_FREE_FLOOR = 10 * 1024 ** 3


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

class Refusal(RuntimeError):
    """A safe refusal: nothing was changed."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Failure(RuntimeError):
    """The operation failed; the caller decides whether to roll back."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Reported(RuntimeError):
    """A finished outcome that already carries its own report and exit code."""

    def __init__(self, exit_code: int, document: dict):
        super().__init__(document.get("summary", "reported"))
        self.exit_code = exit_code
        self.document = document


def emit(document: dict) -> None:
    document.setdefault("product", PRODUCT)
    document.setdefault("generated_utc", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    print(MARKER + json.dumps(document, sort_keys=True, separators=(",", ":")), flush=True)


def say(message: str) -> None:
    print(f"[setup] {message}", flush=True)


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------
# Installation layout (unchanged from every previously published Setup)
# ---------------------------------------------------------------------------
#   %LOCALAPPDATA%\TOEFL House ERP\Customer\     <- the one install root
#       product\                                 <- code, runtime and the site
#           docker-compose.yml                   <- Compose reads ./data/...
#           docker-compose.override.yml
#           windows\                             <- launcher scripts
#           host_lifecycle.py, lifecycle.py
#           data\installation.json               <- installation identity
#           data\secrets\db.env                  <- database root password
#           data\sites\toeflhouse.localhost\     <- institutional data
#           data\lifecycle\journal.json          <- transactional journal
#           data\activation\installed-image-identity.json
#           data\upgrades\backup-<run>\          <- verified backups
#
# The verified PowerShell helpers shipped with the product resolve their
# release files relative to product\windows, and their receipts relative to
# product\windows\.., so this layout is a hard contract, not a preference.

def install_root(explicit: str | None = None) -> Path:
    candidate = explicit or os.environ.get("TH_INSTALL_ROOT", "")
    if not candidate:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        candidate = str(Path(base) / PRODUCT / "Customer")
    root = Path(candidate)
    if root.exists() and is_reparse_point(root):
        raise Refusal("install.redirected",
                      "The TOEFL House ERP folder is redirected. It was preserved and nothing was changed.")
    return root


def is_reparse_point(path: Path) -> bool:
    try:
        stat = path.stat(follow_symlinks=False)
    except OSError:
        return False
    return bool(getattr(stat, "st_file_attributes", 0) & 0x400)


def product_root(root: Path) -> Path:
    return root / "product"


def data_root(root: Path) -> Path:
    return product_root(root) / "data"


def job_folder(root: Path) -> Path:
    return data_root(root) / "lifecycle"


def journal_path(root: Path) -> Path:
    return job_folder(root) / "journal.json"


def marker_path(root: Path) -> Path:
    return data_root(root) / "installation.json"


def activation_path(root: Path) -> Path:
    return data_root(root) / "activation" / "installed-image-identity.json"


def site_config_path(root: Path) -> Path:
    return data_root(root) / "sites" / SITE / "site_config.json"


def read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def append_log(root: Path, message: str) -> None:
    try:
        folder = job_folder(root)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "setup.log").open("a", encoding="utf-8") as stream:
            stream.write(utc_now() + " ")
            stream.write(message.replace("\n", " ")[:2000] + "\n")
    except OSError:
        pass


def save_journal(root: Path, document: dict) -> None:
    document["updated_utc"] = utc_now()
    try:
        write_json_atomic(journal_path(root), document)
    except OSError as error:
        append_log(root, f"journal write failed: {type(error).__name__}")
        raise Failure("journal.unwritable", "The upgrade journal could not be recorded.") from None


def load_journal(root: Path) -> dict:
    document = read_json(journal_path(root)) or {}
    document.setdefault("schema_version", 1)
    document.setdefault("document_type", "toefl-house-erp-lifecycle-journal")
    document.setdefault("phase", "idle")
    return document


def clear_journal(root: Path, **extra) -> None:
    document = {"schema_version": 1, "document_type": "toefl-house-erp-lifecycle-journal",
                "phase": "idle", "completed_utc": utc_now()}
    document.update(extra)
    save_journal(root, document)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Docker access
# ---------------------------------------------------------------------------

def docker_executable() -> str:
    """The Docker client this Setup uses, in a fixed, predictable order.

    The client chosen here decides which engine a site runs on, so it is never
    taken from a stray directory on the PATH. ``TH_DOCKER`` exists only for
    the provider acceptance harness, which points it at the runner's engine.
    """
    explicit = os.environ.get("TH_DOCKER")
    if explicit and Path(explicit).is_file():
        return explicit
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker"
        / "resources" / "bin" / "docker.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker"
        / "resources" / "bin" / "docker",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop"
        / "resources" / "bin" / "docker.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Docker" / "cli-plugins" / "docker.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("docker.exe") or shutil.which("docker")
    if found:
        return found
    raise Refusal("docker.missing", "Docker Desktop is not installed on this computer.")


def docker(*arguments: str, timeout: int = 600, check: bool = True) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    # Compose variables from a developer shell would silently retarget the
    # project. A Docker endpoint is kept only for the provider acceptance
    # harness, which sets it explicitly (never inherited on a customer PC).
    for name in ("COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "COMPOSE_PROFILES",
                 "COMPOSE_ENV_FILES", "DOCKER_CONTEXT"):
        environment.pop(name, None)
    if not os.environ.get("TH_ACCEPTANCE"):
        environment.pop("DOCKER_HOST", None)
    command = [docker_executable(), *arguments]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                   check=False, env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refusal("docker.unavailable",
                      f"Docker could not be reached ({type(error).__name__}).") from None
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise Refusal("docker.failed", (detail[-1] if detail else "Docker command failed.")[:300])
    return completed


def engine_ready() -> bool:
    try:
        completed = docker("info", "--format", "{{.OSType}}", timeout=90, check=False)
    except Refusal:
        return False
    return completed.returncode == 0 and completed.stdout.strip() == "linux"


def start_docker(timeout_seconds: int = 300) -> bool:
    if engine_ready():
        return True
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker"
        / "Docker Desktop.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DockerDesktop" / "Docker Desktop.exe",
    ]
    executable = next((path for path in candidates if path.is_file()), None)
    if executable is None:
        return False
    say("Starting Docker Desktop. This takes about a minute the first time.")
    try:
        subprocess.Popen([str(executable)], close_fds=True)
    except OSError:
        return False
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if engine_ready():
            return True
        time.sleep(4)
    return False


def compose(root: Path, *arguments: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    base = product_root(root)
    return docker("compose", "--project-directory", str(base), "--project-name", PROJECT,
                  "-f", str(base / "docker-compose.yml"),
                  "-f", str(base / "docker-compose.override.yml"),
                  *arguments, timeout=timeout)


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------

def installation(root: Path) -> dict | None:
    """The installation identity, including installations made by older Setup."""
    marker = read_json(marker_path(root))
    if isinstance(marker, dict):
        return marker
    # Releases published before this lifecycle wrote these two files instead.
    # They are adopted in place: nothing is moved, renamed or re-created.
    if (data_root(root) / "secrets" / "db.env").is_file() and site_config_path(root).is_file():
        return {"schema_version": 1, "adopted": True, "version": None, "revision": None}
    return None


def volume_present() -> bool | None:
    completed = docker("volume", "ls", "--filter", f"name={DB_VOLUME}", "--format", "{{.Name}}",
                       timeout=120, check=False)
    if completed.returncode != 0:
        return None
    return any(line.strip() == DB_VOLUME for line in completed.stdout.splitlines())


def image_id(tag: str = IMAGE_TAG) -> str | None:
    completed = docker("image", "inspect", tag, "--format", "{{.Id}}", timeout=120, check=False)
    if completed.returncode != 0:
        return None
    value = completed.stdout.strip()
    return value if value.startswith("sha256:") else None


def containers_running() -> bool:
    completed = docker("ps", "--filter", "name=toefl-house-erp-", "--format", "{{.Names}}",
                       timeout=120, check=False)
    if completed.returncode != 0:
        return False
    names = {line.strip() for line in completed.stdout.splitlines() if line.strip()}
    return {"toefl-house-erp-web", "toefl-house-erp-db"}.issubset(names)


def erp_responding(timeout: int = 5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{WEB_PORT}/", timeout=timeout) as response:
            return 200 <= response.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


def classify(root: Path) -> dict:
    """The one decision table used by install, upgrade, repair and open."""
    ours = installation(root)
    journal = load_journal(root)
    state = {
        "root": str(root),
        "folder_exists": root.is_dir(),
        "installation": ours is not None,
        "adopted": bool(ours and ours.get("adopted")),
        "installed_version": (ours or {}).get("version"),
        "installed_revision": (ours or {}).get("revision"),
        "site_present": site_config_path(root).is_file(),
        "journal_phase": journal.get("phase"),
        "journal": journal if journal.get("phase") not in (None, "idle") else None,
        "payload_version": (product_root(root) / "setup-version.txt").read_text().strip()
        if (product_root(root) / "setup-version.txt").is_file() else None,
    }
    if ours is not None:
        state["docker_ready"] = engine_ready()
        if state["docker_ready"]:
            state["image_present"] = image_id() is not None
            state["volume_present"] = volume_present()
            state["containers_running"] = containers_running()
            state["erp_responding"] = erp_responding()
            identity = read_json(activation_path(root)) or {}
            state["installed_image_id"] = identity.get("image_id")
            state["installed_release_version"] = identity.get("release_version")
    if journal.get("phase") in ("applying", "recovery-required"):
        state["action"] = "recover"
    elif ours is None:
        sites = data_root(root) / "sites"
        state["action"] = "refuse" if sites.is_dir() and any(sites.iterdir()) else "install"
    else:
        state["action"] = "existing"
    return state


def disk_free(root: Path) -> int:
    probe = root
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(str(probe)).free
    except OSError:
        return 0


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------

def payload_root() -> Path:
    """This Setup's extracted payload (where this module itself lives)."""
    return Path(__file__).resolve().parent.parent


def payload_release() -> dict:
    manifest = read_json(payload_root() / "product" / "release" / "release-manifest.json")
    if not isinstance(manifest, dict):
        raise Refusal("package.incomplete",
                      "This Setup does not contain a complete application package.")
    version = manifest.get("version")
    revision = manifest.get("source_revision")
    if not isinstance(version, str) or not SAFE_VERSION.fullmatch(version):
        raise Refusal("package.invalid", "The Setup package version is not supported.")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise Refusal("package.invalid", "The Setup package is not bound to a source revision.")
    if not (payload_root() / "product" / "release" / "toefl-house-erp-app.tar").is_file():
        raise Refusal("package.incomplete", "This Setup does not contain the application image.")
    return manifest


def run_payload_script(script: str, *arguments: str, timeout: int = 1800) -> subprocess.CompletedProcess:
    """Run one of the payload's own verified PowerShell helpers."""
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.isfile(powershell):
        powershell = shutil.which("powershell") or "powershell"
    command = [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(payload_root() / "product" / "windows" / script), *arguments]
    environment = dict(os.environ)
    environment.pop("PSModulePath", None)
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                              check=False, env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Failure("helper.failed", f"The ERP helper could not run ({type(error).__name__}).") from None


def verify_payload() -> None:
    release = payload_release()
    completed = run_payload_script("Verify Package Image.ps1")
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "The package failed verification.").strip()
        raise Refusal("package.verify_failed", detail[-300:])
    append_log(payload_root(), f"payload verified: version={release['version']}")


def load_application_image(root: Path) -> None:
    release = payload_release()
    archive = payload_root() / "product" / "release" / "toefl-house-erp-app.tar"
    if image_id() is None:
        say("Importing the ERP application. This can take several minutes.")
        docker("load", "--input", str(archive), timeout=7200)
        append_log(root, "application image imported")
    completed = run_payload_script("Verify Package Image.ps1", "-VerifyLoadedImage")
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise Refusal("package.identity_mismatch", detail[-300:])
    append_log(root, f"loaded image identity verified: version={release['version']}")


def load_runtime_images(root: Path) -> None:
    """Import the pinned MariaDB/Redis images through the verified importer.

    ``Import Offline Runtime.ps1`` checks every archive's SHA-256 and the
    loaded image's config and layer identity before any service starts, so the
    database a site runs on is always byte-identical to the qualified release.
    """
    release_folder = payload_root() / "product" / "release"
    runtime = read_json(release_folder / "offline-runtime.json")
    if not isinstance(runtime, dict) or not isinstance(runtime.get("images"), list):
        raise Refusal("runtime.incomplete", "This Setup does not carry the database runtime.")
    pending = False
    for entry in runtime["images"]:
        if not isinstance(entry, dict):
            raise Refusal("runtime.invalid", "The bundled runtime description is malformed.")
        tag = entry.get("tag")
        if not isinstance(tag, str) or not SAFE_IMAGE.fullmatch(tag):
            raise Refusal("runtime.invalid", "A bundled runtime image identity is malformed.")
        if image_id(tag) is None:
            pending = True
    if not pending:
        return
    say("Preparing the database runtime. This happens once on each computer.")
    completed = run_payload_script("Import Offline Runtime.ps1", timeout=10800)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise Refusal("runtime.import_failed",
                      (detail[-1] if detail else "The bundled database runtime could not be prepared.")[:300])
    for entry in runtime["images"]:
        if image_id(entry["tag"]) is None:
            raise Refusal("runtime.load_failed", f"The runtime image {entry['tag']} did not load.")


# ---------------------------------------------------------------------------
# Code publication
# ---------------------------------------------------------------------------
# Two files are deliberately outside the code payload:
#   data/     institutional data, credentials, journal and backups
#   release/  immutable image archives (kept if the payload is replaced)

def publish_code(root: Path) -> None:
    """Publish this Setup's code beside the data folder, atomically."""
    source = payload_root() / "product"
    if not (source / "docker-compose.yml").is_file():
        raise Refusal("package.incomplete", "This Setup does not carry the ERP runtime.")
    product = product_root(root)
    product.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    for name in LIVE_RUNTIME:
        origin = source / name
        if not origin.exists():
            continue
        target = product / name
        staged = target.with_name(target.name + ".next")
        if staged.exists():
            shutil.rmtree(staged) if staged.is_dir() else staged.unlink()
        (shutil.copytree if origin.is_dir() else shutil.copy2)(origin, staged)
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
        os.replace(staged, target)
    for name in ("host_lifecycle.py", "lifecycle.py", "setup-version.txt"):
        origin = source / name
        if origin.is_file():
            shutil.copy2(origin, product / name)
    release = source / "release"
    if release.is_dir():
        target = product / "release"
        if not (target / "toefl-house-erp-app.tar").is_file():
            shutil.copytree(release, target, dirs_exist_ok=True)
    if not (product_root(root) / "docker-compose.yml").is_file():
        raise Failure("runtime.incomplete", "The ERP runtime files could not be published.")
    ensure_assets_seed(root)


def ensure_runtime_files(root: Path) -> None:
    for name in ("docker-compose.yml", "docker-compose.override.yml"):
        if not (product_root(root) / name).is_file():
            raise Failure("runtime.missing",
                          "The ERP start-up files are missing. Open Setup and choose Repair.")


def ensure_assets_seed(root: Path) -> None:
    """Place provider-compiled browser assets where the site expects them."""
    seed = payload_root() / "product" / "assets-seed"
    if not seed.is_dir():
        return
    target = data_root(root) / "sites" / "assets"
    target.mkdir(parents=True, exist_ok=True)
    for entry in seed.iterdir():
        destination = target / entry.name
        if entry.is_dir():
            shutil.copytree(entry, destination, dirs_exist_ok=True)
        else:
            shutil.copy2(entry, destination)


def record_identity(root: Path, release: dict, setup_sha256: str | None) -> None:
    identity = read_json(activation_path(root)) or {}
    identity.update({
        "schema_version": 1,
        "document_type": "toefl-house-erp-installed-image",
        "release_version": release["version"],
        "source_revision": release["source_revision"],
        "image_id": image_id(),
        "updated_utc": utc_now(),
    })
    identity.setdefault("provenance", "factory")
    identity.setdefault("internal_installation_id", uuid.uuid4().hex)
    if setup_sha256 and re.fullmatch(r"[0-9a-f]{64}", setup_sha256):
        identity["internal_setup_sha256"] = setup_sha256
    write_json_atomic(activation_path(root), identity)


def record_installation(root: Path, release: dict) -> None:
    write_json_atomic(marker_path(root), {
        "schema_version": 1,
        "version": release["version"],
        "revision": release["source_revision"],
        "installed_utc": utc_now(),
    })


def restrict_secrets(root: Path) -> None:
    """Keep the database password readable only by this Windows account."""
    folder = data_root(root) / "secrets"
    if os.name != "nt":
        return
    user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    try:
        subprocess.run(["icacls", str(folder), "/inheritance:r", "/grant:r",
                        f"{user}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
                       capture_output=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        append_log(root, "could not restrict the secrets folder permissions")


# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------

def wait_for_web(timeout: int = 2400) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if erp_responding():
            return True
        time.sleep(4)
    return False


def services_up(root: Path, *, timeout: int = 2400) -> None:
    ensure_runtime_files(root)
    compose(root, "up", "-d", "--no-build", timeout=1800)
    say("Starting the ERP. The first start can take several minutes.")
    if not wait_for_web(timeout):
        raise Failure("services.timeout", "The ERP services did not become ready in time.")


def stop_services(root: Path) -> None:
    if (product_root(root) / "docker-compose.yml").is_file():
        # `stop` keeps the containers and the named database volume.
        compose(root, "stop", "--timeout", "60", timeout=900)


# ---------------------------------------------------------------------------
# The data engine (inside the verified image)
# ---------------------------------------------------------------------------

def engine(*arguments: str, timeout: int = 7200) -> dict:
    """Run product/lifecycle.py inside the verified application image."""
    if not engine_ready():
        raise Refusal("docker.not_ready", "Docker Desktop is not running on this computer.")
    root = install_root()
    command = [
        "run", "--rm", "--pull", "never", "--network", f"{PROJECT}_default",
        "--user", "1000:1000",
        "-v", f"{data_root(root)}/sites:/home/frappe/bench/sites",
        "-v", f"{data_root(root)}/logs:/home/frappe/bench/logs",
        "-v", f"{data_root(root)}:/product-root",
        "-e", "PRODUCT_DATA_DIR=/product-root",
        "-e", f"SITE_NAME={SITE}",
        "--entrypoint", "/home/frappe/bench/env/bin/python",
        IMAGE_TAG, "/product/lifecycle.py", *arguments,
    ]
    completed = docker(*command, timeout=timeout, check=False)
    payload = None
    for line in (completed.stdout or "").splitlines():
        if line.startswith("TH_LIFECYCLE"):
            payload = line[len("TH_LIFECYCLE"):]
    if payload is None:
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        raise Failure("engine.no_result",
                      (detail[-1] if detail else "The ERP data engine returned no result.")[:300])
    try:
        document = json.loads(payload)
    except ValueError:
        raise Failure("engine.unreadable", "The ERP data engine returned an unreadable result.") from None
    if not isinstance(document, dict):
        raise Failure("engine.unreadable", "The ERP data engine returned an invalid result.")
    document["exit_code"] = completed.returncode
    return document


def engine_ok(*arguments: str, timeout: int = 7200) -> dict:
    document = engine(*arguments, timeout=timeout)
    if document.get("ok") is True:
        return document
    raise Failure(str(document.get("code") or "engine.failed"),
                  str(document.get("detail") or "The ERP data operation did not succeed.")[:300])


# ---------------------------------------------------------------------------
# Prerequisites
# ---------------------------------------------------------------------------

def verify_publisher(path: Path) -> None:
    """Require a valid Authenticode signature from Microsoft or Docker."""
    if os.name != "nt":
        return
    escaped = str(path).replace("'", "''")
    script = (
        f"$s=Get-AuthenticodeSignature -LiteralPath '{escaped}';"
        "if($s.Status -ne 'Valid' -or $null -eq $s.SignerCertificate){exit 8};"
        "if($s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation|O=Docker Inc'){exit 9}"
    )
    completed = subprocess.run(["powershell", "-NoLogo", "-NoProfile", "-NonInteractive",
                                "-ExecutionPolicy", "Bypass", "-Command", script],
                               capture_output=True, text=True, timeout=300, check=False)
    if completed.returncode != 0:
        raise Refusal("prerequisite.signature",
                      "A bundled Windows component does not carry a valid Microsoft or Docker signature.")


def ensure_prerequisites(root: Path) -> None:
    """Install Docker Desktop (and WSL2) only when this computer has neither."""
    if engine_ready() or start_docker(timeout_seconds=180):
        return
    docker_setup = payload_root() / "prerequisites" / "DockerDesktopInstaller.exe"
    wsl_msi = payload_root() / "prerequisites" / "wsl.msi"
    if not docker_setup.is_file():
        raise Refusal("prerequisite.missing",
                      "Docker Desktop is not installed and this Setup does not carry it. "
                      "Install Docker Desktop from docker.com, then open Setup again.")
    for file in (docker_setup, wsl_msi):
        if file.is_file():
            verify_publisher(file)
    say("Installing Docker Desktop. Accept Docker's terms when its window appears.")
    if wsl_msi.is_file():
        completed = subprocess.run(["msiexec", "/i", str(wsl_msi), "/qn", "/norestart"],
                                   capture_output=True, text=True, timeout=3600, check=False)
        if completed.returncode not in (0, 3010, 1638):
            raise Failure("prerequisite.wsl_failed",
                          "The Windows Subsystem for Linux update could not be installed.")
    # The owner consent is explicit here: Setup runs Docker's own installer
    # only after the signature above proved the publisher, and accepts the
    # Docker agreement on the owner's behalf exactly once per computer.
    completed = subprocess.run([str(docker_setup), "install", "--backend=wsl-2", "--accept-license"],
                               capture_output=True, text=True, timeout=7200, check=False)
    if completed.returncode not in (0, 3010):
        raise Failure("prerequisite.docker_failed",
                      "Docker Desktop installation did not finish. Restart Windows and open Setup again.")
    if not start_docker(timeout_seconds=420):
        raise Failure("prerequisite.restart",
                      "Windows needs one restart to finish preparing this computer. "
                      "Restart Windows, then open Setup again. Nothing else is required.")


# ---------------------------------------------------------------------------
# Rollback
# ---------------------------------------------------------------------------

def rollback(root: Path, run_id: str, reason: str) -> bool:
    """Restore the verified backup and the previous version; True on success."""
    append_log(root, f"rolling back {run_id}: {reason}")
    try:
        stop_services(root)
        previous = data_root(root) / "runtime.previous"
        live = data_root(root) / "runtime"
        if previous.is_dir() and live.is_dir():
            shutil.rmtree(live)
            os.replace(previous, live)
        services_up(root, timeout=1800)
        document = engine("restore", "--run-id", run_id, timeout=7200)
        if document.get("ok") is not True:
            raise Failure(str(document.get("code")), str(document.get("detail")))
        clear_journal(root, rolled_back=True, run_id=run_id, backup=run_id)
        return True
    except Exception as error:  # a failed rollback is never hidden
        append_log(root, f"rollback failed: {type(error).__name__}")
        save_journal(root, {"schema_version": 1,
                            "document_type": "toefl-house-erp-lifecycle-journal",
                            "phase": "recovery-required", "run_id": run_id, "backup": run_id})
        return False


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def command_inspect(arguments) -> dict:
    root = install_root(arguments.root)
    if not root.is_dir() or installation(root) is None:
        return {"status": "inspected", "action": "install", "installation": False,
                "folder_exists": root.is_dir(), "root": str(root)}
    return {"status": "inspected", **classify(root)}


def command_prepare(arguments) -> dict:
    root = install_root(arguments.root)
    if engine_ready():
        return {"status": "prepared", "changed": False,
                "summary": "This computer is already prepared."}
    ensure_prerequisites(root)
    return {"status": "prepared", "changed": True,
            "summary": "Windows is prepared. Open the Setup file again to install the ERP."}


def command_install(arguments) -> dict:
    root = install_root(arguments.root)
    if installation(root) is not None:
        raise Refusal("install.exists",
                      "An existing TOEFL House ERP installation was found. Setup will upgrade or "
                      "repair it instead of installing a second copy.")
    if (data_root(root) / "sites").is_dir() and any((data_root(root) / "sites").iterdir()):
        raise Refusal("install.partial_sites",
                      "ERP site files already exist on this computer but the installation record is "
                      "missing. Nothing was changed. Contact support before reinstalling.")
    release = payload_release()
    ensure_prerequisites(root)
    present = volume_present()
    if present is None:
        raise Refusal("install.database_unverified",
                      "Docker could not confirm whether an ERP database exists. Nothing was recreated.")
    if present:
        raise Refusal("install.database_exists",
                      "An existing ERP database was found on this computer. Nothing was recreated. "
                      "Contact support to attach it safely.")
    if disk_free(root) < DATA_FREE_FLOOR:
        raise Refusal("install.disk_full",
                      "There is not enough free space on this computer. Free at least 10 GB, "
                      "then open Setup again. Nothing was installed.")
    journal = load_journal(root)
    if journal.get("phase") == "applying" and journal.get("mode") == "install":
        run_id = journal.get("run_id")
        if not isinstance(run_id, str) or not SAFE_RUN.fullmatch(run_id):
            raise Failure("install.journal_invalid", "The interrupted installation record is incomplete.")
        say("Continuing the interrupted installation.")
        save_journal(root, {**journal, "phase": "applying", "mode": "install", "run_id": run_id})
    else:
        run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        secrets = data_root(root) / "secrets"
        secrets.mkdir(parents=True, exist_ok=True)
        env_file = secrets / "db.env"
        if not env_file.is_file():
            password = base64.b32encode(os.urandom(32)).decode("ascii")
            env_file.write_text(f"MARIADB_ROOT_PASSWORD={password}\n", encoding="utf-8")
            restrict_secrets(root)
        save_journal(root, {"schema_version": 1,
                            "document_type": "toefl-house-erp-lifecycle-journal",
                            "phase": "applying", "mode": "install", "run_id": run_id,
                            "target_version": release["version"]})
    verify_payload()
    load_application_image(root)
    load_runtime_images(root)
    publish_code(root)
    record_installation(root, release)
    record_identity(root, release, arguments.setup_sha256)
    save_journal(root, {"schema_version": 1,
                        "document_type": "toefl-house-erp-lifecycle-journal",
                        "phase": "applying", "mode": "install", "run_id": run_id,
                        "steps": ["image", "runtime", "code"],
                        "target_version": release["version"]})
    services_up(root)
    health = engine("health", timeout=1800)
    if health.get("ok") is not True:
        raise Failure("install.health_failed",
                      "The ERP started but did not pass its own health check.")
    clear_journal(root, version=release["version"])
    return {"status": "installed", "version": release["version"],
            "revision": release["source_revision"], "run_id": run_id,
            "summary": f"TOEFL House ERP {release['version']} is installed and running."}


def command_upgrade(arguments) -> dict:
    root = install_root(arguments.root)
    journal = load_journal(root)
    if journal.get("phase") in ("applying", "recovery-required"):
        return command_recover(arguments)
    state = classify(root)
    if state["installation"] is not True:
        raise Refusal("upgrade.no_installation",
                      "No existing installation was found. Open Setup to install on this computer.")
    release = payload_release()
    installed_version = state.get("installed_version")
    transition = classify_release_transition(state, release)
    if transition == "repair":
        return command_repair(arguments, release=release, state=state)
    if not state["site_present"]:
        raise Refusal("upgrade.site_missing",
                      "The existing installation has no ERP site. Nothing was changed.")
    ensure_prerequisites(root)
    volume = volume_present()
    if volume is not True:
        raise Refusal("upgrade.database_unverified",
                      "The existing ERP database could not be verified. Nothing was started or changed.")
    if disk_free(root) < DATA_FREE_FLOOR:
        # The verified backup and the migrated database both need room on this
        # volume; fail before any image, code or journal mutation instead of
        # discovering ENOSPC halfway through the upgrade.
        raise Refusal("upgrade.disk_full",
                      "There is not enough free space on this computer. Free at least 10 GB, "
                      "then open Setup again. Nothing was upgraded.")
    verify_payload()
    # The previous application keeps running until the new release is staged.
    load_application_image(root)
    load_runtime_images(root)
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    jobs = {"schema_version": 1, "document_type": "toefl-house-erp-lifecycle-journal",
            "phase": "applying", "mode": "upgrade", "run_id": run_id,
            "from_version": installed_version, "target_version": release["version"],
            "prior_image_id": image_id(), "steps": []}
    say(f"Upgrading TOEFL House ERP from {installed_version or 'an earlier release'} "
        f"to {release['version']}.")
    # The start-up files belong to application code, never to records. They are
    # refreshed before the services start so an adopted older installation uses
    # the current runtime; a copy is kept in case the upgrade must be undone.
    previous = data_root(root) / "runtime.previous"
    if previous.is_dir():
        shutil.rmtree(previous)
    live = data_root(root) / "runtime"
    if live.is_dir():
        shutil.copytree(live, previous)
    publish_code(root)
    jobs["steps"].append("code")
    save_journal(root, jobs)
    try:
        services_up(root, timeout=1800)
        jobs["steps"].append("started")
        save_journal(root, jobs)
        engine_ok("backup", "--run-id", run_id, timeout=10800)
        jobs["backup_verified"] = True
        jobs["steps"].append("backup")
        save_journal(root, jobs)
        append_log(root, f"upgrade backup verified: {run_id}")
    except (Failure, Refusal) as error:
        # No schema change yet: the ERP simply keeps its previous version.
        try:
            services_up(root, timeout=1800)
        except (Failure, Refusal):
            pass
        clear_journal(root, failed_step="backup", error=getattr(error, "code", "backup.failed"))
        raise Failure("upgrade.backup_failed",
                      "The upgrade could not take a verified backup, so nothing was upgraded. "
                      f"Your ERP is unchanged. ({getattr(error, 'message', str(error))[:200]})")
    try:
        stop_services(root)
        services_up(root)
        jobs["steps"].append("services")
        save_journal(root, jobs)
        migration = engine("migrate", "--run-id", run_id, timeout=10800)
        if migration.get("ok") is not True:
            raise Failure(str(migration.get("code") or "migrate.failed"),
                          str(migration.get("detail") or "The ERP schema did not migrate cleanly.")[:300])
        jobs["steps"].append("migrated")
        save_journal(root, jobs)
        record_installation(root, release)
        record_identity(root, release, arguments.setup_sha256)
        clear_journal(root, version=release["version"], run_id=run_id)
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)
        return {"status": "upgraded", "from_version": installed_version,
                "version": release["version"], "revision": release["source_revision"],
                "backup": run_id, "problems": migration.get("problems", []),
                "summary": f"Upgraded from {installed_version or 'an earlier release'} to "
                           f"{release['version']}. Every record was verified."}
    except (Failure, Refusal) as error:
        if rollback(root, run_id, getattr(error, "code", "upgrade.failed")):
            raise Reported(EXIT_ROLLED_BACK, {
                "status": "rolled-back", "code": getattr(error, "code", "upgrade.failed"),
                "detail": str(getattr(error, "message", str(error)))[:300],
                "backup": run_id, "version": installed_version,
                "summary": "The upgrade did not finish, so it was rolled back. Your ERP and all "
                           "records are back to the previous version."})
        raise Reported(EXIT_ROLLBACK_REQUIRED, {
            "status": "rollback-required", "code": getattr(error, "code", "upgrade.failed"),
            "detail": str(getattr(error, "message", str(error)))[:300], "backup": run_id,
            "summary": "The upgrade stopped. A verified backup of your data was kept, but it could "
                       "not be applied automatically. Contact support; do not reinstall."})


def command_repair(arguments, *, release: dict | None = None, state: dict | None = None) -> dict:
    root = install_root(arguments.root)
    state = state or classify(root)
    journal = load_journal(root)
    if journal.get("phase") in ("applying", "recovery-required"):
        raise Refusal("repair.interrupted",
                      "An interrupted upgrade must finish or be recovered first. Open Setup again.")
    if state.get("installation") is not True:
        raise Refusal("repair.no_installation",
                      "No existing installation was found. Open Setup to install on this computer.")
    release = release or payload_release()
    if classify_release_transition(state, release) != "repair":
        raise Refusal("repair.version_mismatch",
                      "Repair requires the exact installed version and source revision. Nothing was changed.")
    verify_payload()
    ensure_prerequisites(root)
    if volume_present() is not True:
        raise Refusal("repair.database_unverified",
                      "The existing ERP database could not be verified. Nothing was changed.")
    installed_version = state.get("installed_version")
    # A repair never migrates or restores: it re-imports the verified
    # application and rewrites only the start-up files.
    load_application_image(root)
    load_runtime_images(root)
    publish_code(root)
    stop_services(root)
    services_up(root)
    health = engine("health", timeout=1800)
    if health.get("ok") is not True:
        raise Failure("repair.health_failed",
                      "The ERP did not pass its own health check after repair.")
    record_identity(root, release, arguments.setup_sha256)
    summary = "TOEFL House ERP was repaired and is running. Your records were not changed."
    return {"status": "repaired", "version": installed_version,
            "package_version": release["version"], "summary": summary,
            "health": health}


def command_recover(arguments) -> dict:
    root = install_root(arguments.root)
    journal = load_journal(root)
    phase = journal.get("phase")
    if phase not in ("applying", "recovery-required"):
        return {"status": "nothing-to-recover",
                "summary": "There is no interrupted operation to recover."}
    run_id = journal.get("run_id")
    if journal.get("mode") == "install":
        say("Finishing the interrupted installation.")
        clear_journal(root)
        return command_install(arguments)
    if not isinstance(run_id, str) or not SAFE_RUN.fullmatch(run_id):
        raise Failure("recover.journal_invalid",
                      "Recovery identity is missing or invalid. The existing journal was preserved; contact support.")
    ensure_prerequisites(root)
    steps = journal.get("steps") or []
    if "backup" not in steps:
        # The schema was never touched: recover the previous application.
        try:
            services_up(root, timeout=1800)
            clear_journal(root, recovered="before-backup")
            state = classify(root)
            return {"status": "recovered", "version": state.get("installed_version"),
                    "summary": "The interrupted preparation was discarded. Your previous ERP is running."}
        except (Failure, Refusal) as error:
            if rollback(root, run_id, "recovery"):
                return {"status": "recovered", "version": journal.get("from_version"),
                        "summary": "The interrupted upgrade was rolled back. Your previous ERP and "
                                   "all records are restored."}
            raise Reported(EXIT_ROLLBACK_REQUIRED, {
                "status": "rollback-required", "code": getattr(error, "code", "recover.failed"),
                "backup": run_id,
                "summary": "The interrupted upgrade could not be recovered automatically. "
                           "A verified backup is kept. Contact support; do not reinstall."})
    # A migration may have started: the backup is the only safe authority.
    if rollback(root, run_id, "recovery"):
        return {"status": "recovered", "version": journal.get("from_version"),
                "summary": "The interrupted upgrade was rolled back. Your previous ERP and all "
                           "records are restored."}
    raise Reported(EXIT_ROLLBACK_REQUIRED, {
        "status": "rollback-required", "backup": run_id,
        "summary": "The interrupted upgrade needs support. A verified backup of your data is kept. "
                   "Do not reinstall or delete data."})


def command_open(arguments) -> dict:
    root = install_root(arguments.root)
    if installation(root) is None:
        raise Refusal("open.no_installation",
                      "TOEFL House ERP is not installed for this Windows account yet.")
    journal = load_journal(root)
    if journal.get("phase") in ("applying", "recovery-required"):
        raise Refusal("open.interrupted",
                      "An upgrade was interrupted. Open Setup to finish or roll it back safely.")
    if not engine_ready() and not start_docker():
        raise Refusal("open.docker_not_ready",
                      "Docker Desktop could not start. Open Docker Desktop, then open ERP again.")
    if containers_running() and erp_responding():
        return {"status": "already-open", "url": f"http://127.0.0.1:{WEB_PORT}/"}
    # Daily opening must never change code or image tags, even if a newer
    # Setup is on disk. A stopped service is handled by the installed launcher.
    raise Refusal("open.use_installed_launcher",
                  "Use the installed daily ERP launcher to start stopped services. No update was attempted.")
 

def command_status(arguments) -> dict:
    root = install_root(arguments.root)
    if installation(root) is None:
        return {"status": "ok", "installation": False,
                "summary": "TOEFL House ERP is not installed on this computer."}
    state = classify(root)
    document = {"status": "ok", **state}
    if state.get("docker_ready"):
        try:
            document["health"] = engine("health", timeout=900)
        except (Failure, Refusal):
            document["health"] = {"ok": False}
    payload = read_json(payload_root() / "product" / "release" / "release-manifest.json") or {}
    document["payload_version"] = payload.get("version")
    return document


def command_backup(arguments) -> dict:
    root = install_root(arguments.root)
    if installation(root) is None:
        raise Refusal("backup.no_installation", "TOEFL House ERP is not installed on this computer.")
    ensure_prerequisites(root)
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    document = engine_ok("backup", "--run-id", run_id, timeout=10800)
    return {"status": "backed-up", "run_id": document.get("run_id") or run_id,
            "path": document.get("path"),
            "summary": "A verified backup of your ERP data was created."}


def command_rollback(arguments) -> dict:
    root = install_root(arguments.root)
    run_id = arguments.run_id
    if not isinstance(run_id, str) or not SAFE_RUN.fullmatch(run_id):
        raise Refusal("rollback.invalid_run", "Choose an existing upgrade backup.")
    if installation(root) is None:
        raise Refusal("rollback.no_installation", "TOEFL House ERP is not installed on this computer.")
    ensure_prerequisites(root)
    engine_ok("restore", "--run-id", run_id)
    return {"status": "restored", "run_id": run_id,
            "summary": "The verified backup was restored."}


def command_shortcuts(arguments) -> dict:
    root = install_root(arguments.root)
    if installation(root) is None:
        raise Refusal("shortcuts.no_installation", "TOEFL House ERP is not installed on this computer.")
    completed = run_payload_script("Create ERP Desktop Shortcut.ps1", timeout=600)
    if completed.returncode != 0:
        raise Failure("shortcuts.failed", (completed.stderr or completed.stdout or "").strip()[-300:])
    return {"status": "shortcuts-installed",
            "summary": "The TOEFL House ERP shortcuts are ready."}


def command_verify_installer(arguments) -> dict:
    release = payload_release()
    verify_payload()
    return {"status": "verified", "version": release["version"],
            "revision": release["source_revision"]}


# ---------------------------------------------------------------------------
# Version ordering
# ---------------------------------------------------------------------------

def version_sequence(version: str | None) -> int | None:
    """Date-derived order: 2026.12.1 -> 2026120100. Same rule as the engine."""
    if not isinstance(version, str):
        return None
    match = re.fullmatch(r"(\d{1,4})(?:\.(\d{1,2}))?(?:\.(\d{1,2}))?", version)
    if not match:
        return None
    numbers = [int(part) if part else 0 for part in match.groups()]
    if numbers[0] < 1 or numbers[0] > 2147 or any(value > 99 for value in numbers[1:]):
        return None
    return numbers[0] * 1_000_000 + numbers[1] * 10_000 + numbers[2] * 100


def classify_release_transition(state: dict, release: dict) -> str:
    """Compare exact identities before any package or service mutation.

    This is an ordering/consistency check, not publisher authentication.
    Legacy installations with no authoritative version need the existing
    guarded adoption/update path; never guess their version.
    """
    old = state.get("installed_version")
    new = release.get("version")
    old_revision = state.get("installed_revision")
    new_revision = release.get("source_revision")
    old_sequence, new_sequence = version_sequence(old), version_sequence(new)

    def valid_revision(value):
        return (isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value)
                and value != "0" * 40)

    if new_sequence is None or not valid_revision(new_revision):
        raise Refusal("upgrade.identity_unverified",
                      "The installed or candidate release identity is incomplete. Nothing was changed.")
    if old_sequence is None:
        # An adopted legacy installation (no marker at all) has no version to
        # compare, so it takes the guarded adoption/update path this function
        # documents: never guess its version, just move it to the verified
        # candidate. A marker that exists but cannot be parsed keeps the
        # refusal - that identity is claimed and unverifiable, not absent.
        if state.get("adopted") and old is None and old_revision is None:
            return "upgrade"
        raise Refusal("upgrade.identity_unverified",
                      "The installed or candidate release identity is incomplete. Nothing was changed.")
    if not valid_revision(old_revision):
        raise Refusal("upgrade.identity_unverified",
                      "The installed or candidate release identity is incomplete. Nothing was changed.")
    if new_sequence < old_sequence:
        raise Refusal("upgrade.downgrade_refused",
                      "An older Setup cannot replace a newer installation. Nothing was changed.")
    if new_sequence == old_sequence:
        if old != new or old_revision != new_revision:
            raise Refusal("upgrade.version_collision",
                          "The release order matches but the exact identity differs. Nothing was changed.")
        return "repair"
    if old_revision == new_revision:
        raise Refusal("upgrade.relabeled_revision",
                      "A relabeled source revision is not a new release. Nothing was changed.")
    return "upgrade"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="TOEFL House ERP Setup")
    parser.add_argument("--root", default=None,
                        help="installation folder (fixed by the installer)")
    parser.add_argument("--setup-sha256", default=None,
                        help="SHA-256 of the Setup executable that started this run")
    parser.add_argument("--json", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "prepare", "install", "upgrade", "recover", "repair",
                 "open", "status", "backup", "install-shortcuts", "verify-installer"):
        commands.add_parser(name)
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--run-id", required=True)
    return parser


COMMANDS = {
    "inspect": command_inspect,
    "prepare": command_prepare,
    "install": command_install,
    "upgrade": command_upgrade,
    "recover": command_recover,
    "repair": command_repair,
    "open": command_open,
    "status": command_status,
    "backup": command_backup,
    "rollback": command_rollback,
    "install-shortcuts": command_shortcuts,
    "verify-installer": command_verify_installer,
}


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    arguments = build_parser().parse_args(argv)
    handler = COMMANDS[arguments.command]
    try:
        if arguments.command not in ("inspect", "status", "verify-installer"):
            if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("TH_ACCEPTANCE") != "1":
                raise Refusal("lifecycle.experimental",
                              "Experimental lifecycle is limited to disposable hosted rehearsal. No mutation was attempted.")
        document = handler(arguments)
        if document.get("status") == "upgraded":
            code = EXIT_UPGRADED
        elif document.get("status") in ("already-open", "opened", "nothing-to-recover"):
            code = EXIT_UNCHANGED
        else:
            code = EXIT_OK
        emit(document)
        return code
    except Reported as reported:
        emit(reported.document)
        return reported.exit_code
    except Refusal as refusal:
        emit({"status": "refused", "ok": False, "code": refusal.code,
              "message": refusal.message, "summary": refusal.message})
        return EXIT_REFUSED
    except Failure as failure:
        emit({"status": "failed", "ok": False, "code": failure.code,
              "message": failure.message, "summary": failure.message})
        return EXIT_RECOVERY
    except KeyboardInterrupt:
        emit({"status": "cancelled", "ok": False,
              "summary": "Setup was cancelled. Check the transaction journal before reopening ERP."})
        return EXIT_REFUSED
    except Exception as error:  # never leak a traceback to a nontechnical operator
        emit({"status": "failed", "ok": False, "code": "setup.unexpected",
              "detail": type(error).__name__,
              "summary": "Setup stopped unexpectedly. The transaction state is not verified. "
                         "Do not reinstall or delete data; contact support."})
        return EXIT_RECOVERY


if __name__ == "__main__":
    sys.exit(main())
