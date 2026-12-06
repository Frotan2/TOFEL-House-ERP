#!/usr/bin/env python3
"""Single-entry Linux installation of a qualified synthetic trial.

No OS package installation, public access, deletion, update or activation.
Docker/Compose and either GitHub CLI or independently pinned owner trust are prerequisites.
"""
import argparse
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

import linux_host as host
import linux_cutover_evidence as cutover

REPOSITORY = host.REPOSITORY
WORKFLOW = host.WORKFLOW
READY = "LOCAL TRIAL CHECKS PASS"
ENV = host.GH_ENV


def os_supported():
    # Read only the OS identity. Do not source or execute os-release.
    values = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines()
                  if "=" in line and not line.startswith("#"))
    return values.get("ID", "").strip('"') == "ubuntu" and values.get(
        "VERSION_ID", "").strip('"') == "24.04"


def doctor(*, owner_signed=False):
    host.require(sys.platform == "linux" and os.geteuid() == 0,
                 "Run on the dedicated Linux host with authorized root")
    host.require(os_supported(), "This installer targets Ubuntu 24.04 LTS")
    host.require(sys.version_info >= (3, 11), "Python 3.11 or newer is required")
    host.assert_trusted_path(host.ROOT)
    tools = {name: host.trusted_executable(name) for name in ("git", "docker", "gpgv" if owner_signed else "gh")}
    if owner_signed:
        host.owner_trust_identity()
        report = host.preflight_report()
        host.runtime_dependency_images()
        return tools, {**report, "verification": "owner-signed local release",
                       "next_step": "Run install-local with an independently signed release"}
    # Ensure the CLI actually supports all the provenance flags before any writes.
    help_text = subprocess.run([tools["gh"], "attestation", "verify", "--help"],
                               cwd=host.ROOT, env=ENV, check=True, timeout=20,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               text=True).stdout
    host.require(all(flag in help_text for flag in ("--signer-workflow", "--source-digest",
                 "--deny-self-hosted-runners", "--repo")),
                 "GitHub CLI lacks required attestation verification options")
    report = host.preflight_report()
    return tools, report


def trial_marker():
    path = host.ROOT / "product" / "data" / ".linux-trial.json"
    host.assert_trusted_path(path)
    host.require(stat.S_ISREG(path.stat().st_mode) and path.stat().st_nlink == 1
                 and stat.S_IMODE(path.stat().st_mode) == 0o600 and path.stat().st_size <= 4096,
                 "Invalid trial marker; preserve installation")
    m = json.loads(path.read_text())
    host.require(isinstance(m, dict) and type(m.get("schema_version")) is int
                 and m["schema_version"] == 1 and m.get("scope") == "SYNTHETIC TRIAL ONLY"
                 and m.get("production_authorization") == "REJECT"
                 and isinstance(m.get("revision"), str) and host.REV.fullmatch(m["revision"])
                 and isinstance(m.get("image_id"), str) and cutover.IMAGE.fullmatch(m["image_id"]),
                 "Unknown trial marker; use maintenance procedure")
    host.require(host.run(["git", "rev-parse", "HEAD"]).strip() == m["revision"],
                 "Trial checkout revision changed; use maintenance procedure")
    host.require(not host.run(["git", "--no-optional-locks", "status", "--porcelain",
                               "--untracked-files=normal"]).strip(),
                 "Trial checkout changed; use maintenance procedure")
    return m


def probe(path, *, realtime=False):
    # Direct loopback connection: no environment proxy, redirect, cookies or logs.
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if not realtime:
            return 200 <= response.status < 400
        if response.status != 200:
            return False
        payload = response.read(4097)
        if len(payload) > 4096 or not payload.startswith(b"0{"):
            return False
        packet = json.loads(payload[1:])
        return (isinstance(packet, dict) and isinstance(packet.get("sid"), str)
                and bool(packet["sid"]) and isinstance(packet.get("upgrades"), list)
                and all(type(packet.get(key)) is int and packet[key] > 0
                        for key in ("pingInterval", "pingTimeout", "maxPayload")))
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        conn.close()


def observe(marker):
    report = host.resource_snapshot(include_stats=False)
    readiness = host.service_readiness(report)
    result = {"status": readiness, "revision": marker["revision"],
              "image_id": marker["image_id"], "production_authorization": "REJECT",
              "site_mode": "NOT VERIFIED",
              "local_http": False, "local_realtime_polling": False,
              "topology": "NOT CHECKED", "runtime_dependency_images": "NOT CHECKED",
              "terminal_failure": False}
    if report.get("unrecognized_services") or any(
            row.get("oom_killed") is True or
            row.get("state") == "dead" or
            row.get("health") == "unhealthy" or
            (row.get("state") == "exited" and
             (row.get("name") != host.PROJECT + "-bootstrap" or row.get("exit_code") != 0))
            for row in report["services"]):
        result["terminal_failure"] = True
    if readiness != "local-services-observed-ready":
        return result
    observed = {name: cutover.read_container(host.PROJECT + "-" + name)
                for name in cutover.SERVICES}
    topology = cutover.assess(observed, marker["image_id"], "destination-trial")
    result["topology"] = topology["status"]
    if topology["status"] != "LOCAL CHECKS PASS":
        result["terminal_failure"] = True
        result["status"] = "local-topology-blocked"
        return result
    expected = host.runtime_dependency_images()
    if any(observed[name].get("image") != image_id for name, image_id in expected.items()):
        result["runtime_dependency_images"] = "BLOCKED"
        result["status"] = "local-runtime-image-blocked"
        result["terminal_failure"] = True
        return result
    result["runtime_dependency_images"] = "MATCH"
    result["local_http"] = probe("/")
    result["local_realtime_polling"] = probe("/socket.io/?EIO=4&transport=polling", realtime=True)
    result["status"] = READY if result["local_http"] and result["local_realtime_polling"] else "local-http-pending"
    return result


def wait_ready(marker, seconds):
    deadline = time.monotonic() + seconds
    while True:
        report = observe(marker)
        if report["status"] == READY or report["terminal_failure"]:
            return report
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {**report, "wait_timed_out": True}
        time.sleep(min(10, remaining))


def installation_state():
    """Read persisted state even when Docker is unavailable.

    Absence of a marker is not proof of a fresh host; orphaned Docker
    resources must still be checked separately by the installation engine.
    """
    data = host.ROOT / "product" / "data"
    progress = host.read_install_progress(data)
    if progress is not None and progress["stage"] != "complete":
        return None, {"status": "partial-installation-preserved",
                      "checkpoint": progress, "production_authorization": "REJECT"}
    if not os.path.lexists(data / ".linux-trial.json"):
        host.require(progress is None, "Completed checkpoint lacks trial marker")
        status = ("unclassified-existing-or-partial-storage" if os.path.lexists(data)
                  else "no-local-install-marker")
        return None, {"status": status, "production_authorization": "REJECT"}
    marker = trial_marker()
    if progress is not None:
        host.require(all(progress[key] == marker[key] for key in ("revision", "image_id")),
                     "Trial marker and installation checkpoint differ")
    return marker, {"status": "trial-marker-present", "production_authorization": "REJECT"}


DIAGNOSTIC_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def diagnostic_report():
    """Read-only, allowlisted support report; never exposes command output.

    Continue independent observations after individual failures so an owner can
    collect all obvious blockers in one command. No package is authenticated
    by this report, and no site activation or production test is performed.
    """
    result = {"schema_version": 1, "scope": "LOCAL DIAGNOSTICS ONLY",
              "observed_utc": datetime.now(timezone.utc).isoformat(),
              "production_authorization": "REJECT", "site_mode": "NOT VERIFIED",
              "release_verification": "NOT PERFORMED", "checks": {}}
    checks = result["checks"]

    def check(name, operation):
        try:
            value = operation()
        except DIAGNOSTIC_ERRORS:
            checks[name] = "BLOCKED"
            return False, None
        checks[name] = "PASS"
        return True, value

    if sys.platform != "linux" or os.geteuid() != 0:
        checks["authorized_linux"] = "BLOCKED"
        result["status"] = "needs-review"
        result["next_action"] = "USE_AUTHORIZED_LINUX_ADMIN"
        return result
    checks["authorized_linux"] = "PASS"
    check("supported_os", lambda: host.require(os_supported(), "Unsupported OS"))
    check("supported_python", lambda: host.require(sys.version_info >= (3, 11), "Unsupported Python"))
    trusted, _ = check("checkout_path", lambda: host.assert_trusted_path(host.ROOT))
    for name in ("git", "docker", "gpgv"):
        check("tool_" + name, lambda name=name: host.trusted_executable(name))
    check("owner_trust_files", host.owner_trust_identity)
    state_ok, state = check("installation_state", installation_state) if trusted else (False, None)
    if trusted:
        engine, _ = check("docker_engine", lambda: host.assert_local_engine(trial_capacity=False))
    else:
        engine = False
        checks["docker_engine"] = "NOT CHECKED"
    if engine:
        check("pinned_runtime_images", host.runtime_dependency_images)
    if state_ok:
        marker, report = state
        result["installation_status"] = report["status"]
        if "checkpoint" in report:
            # read_install_progress validates this enum. Do not export file contents.
            result["checkpoint_stage"] = report["checkpoint"]["stage"]
        if marker is not None and engine:
            observed, observation = check("trial_observation", lambda: observe(marker))
            if observed:
                checks["trial_readiness"] = "PASS" if observation["status"] == READY else "BLOCKED"
                result["local_trial_ready"] = observation["status"] == READY
        elif report["status"] == "no-local-install-marker" and engine:
            check("fresh_host_preflight", host.preflight_report)
    # Only fixed values and booleans are exported; no logs, paths, keys,
    # network addresses, Docker environment, hostnames or exceptions.
    if not state_ok or not all(value == "PASS" for value in checks.values()):
        result["status"] = "needs-review"
        result["next_action"] = "REVIEW_BLOCKED_CHECKS"
    elif result.get("local_trial_ready"):
        result["status"] = "local-trial-observed-ready"
        result["next_action"] = "COMPLETE_OPERATIONAL_ACCEPTANCE"
    elif result.get("installation_status") == "no-local-install-marker":
        result["status"] = "fresh-prerequisites-observed"
        result["next_action"] = "VERIFY_QUALIFIED_RELEASE"
    else:
        result["status"] = "needs-review"
        result["next_action"] = "PRESERVE_EXISTING_OR_PARTIAL_INSTALLATION"
    # A preservation hold is more important than a generic prerequisite error.
    if result.get("installation_status") in ("partial-installation-preserved",
                                             "unclassified-existing-or-partial-storage"):
        result["status"] = "needs-review"
        result["next_action"] = "PRESERVE_EXISTING_OR_PARTIAL_INSTALLATION"
    return result


def wizard():
    """Interactive frontend to the same guarded commands, never an installer fork."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()
            and sys.platform == "linux" and os.geteuid() == 0):
        print("Use an interactive authorized Linux terminal, or the explicit setup commands.",
              file=sys.stderr)
        return 1
    print("""TOEFL House ERP — Setup & diagnostics
  1. Check installation prerequisites
  2. Verify a signed release
  3. Install a NEW synthetic trial
  4. Check existing trial status
  5. Collect read-only diagnostics
  0. Exit
""", file=sys.stderr)
    choice = input("Select [0-5]: ").strip()
    if choice in ("", "0"):
        return 0
    commands = {"1": "doctor-local", "4": "status", "5": "diagnose"}
    if choice in commands:
        return main([commands[choice]])
    if choice not in ("2", "3"):
        print("Unknown selection. No action taken.", file=sys.stderr)
        return 2
    release = input("Absolute release directory [/opt/toefl-house-release]: ").strip()
    release = release or "/opt/toefl-house-release"
    if not Path(release).is_absolute():
        print("An absolute release directory is required.", file=sys.stderr)
        return 2
    argument = "--release=" + release
    result = main(["verify-local", argument])
    if choice == "2" or result != 0:
        return result
    print("This is a new synthetic-only trial. Existing data will not be replaced.",
          file=sys.stderr)
    if input("Type INSTALL TRIAL to continue: ").strip() != "INSTALL TRIAL":
        print("Cancelled. No installation started.", file=sys.stderr)
        return 0
    # The write-capable engine independently repeats all checks under its lock.
    return main(["install-local", argument, "--synthetic-only"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Read-only host and freshness preflight")
    sub.add_parser("doctor-local", help="Read-only local-install prerequisites")
    sub.add_parser("diagnose", help="Read-only support report with fixed diagnostic codes")
    sub.add_parser("wizard", help="Interactive local installation and diagnostic menu")
    install = sub.add_parser("install", help="Verify publisher, install and wait for local trial")
    install.add_argument("--release", type=Path, required=True)
    install.add_argument("--manifest-sha256", required=True)
    install.add_argument("--revision", required=True)
    install.add_argument("--synthetic-only", action="store_true", required=True)
    install.add_argument("--wait-seconds", type=int, default=600)
    verify = sub.add_parser("verify-local", help="Read-only signed release and local prerequisites")
    verify.add_argument("--release", type=Path, required=True)
    local = sub.add_parser("install-local", help="Install owner-signed release without network pulls")
    local.add_argument("--release", type=Path, required=True)
    local.add_argument("--synthetic-only", action="store_true", required=True)
    local.add_argument("--wait-seconds", type=int, default=600)
    status = sub.add_parser("status", help="Read-only local trial observation")
    status.add_argument("--wait-seconds", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        if args.command == "wizard":
            return wizard()
        if args.command == "diagnose":
            report = diagnostic_report()
            print(json.dumps(report, indent=2))
            return 2 if report["status"] == "needs-review" else 0
        if args.command == "doctor":
            _, report = doctor()
            print(json.dumps(report, indent=2))
            return 0
        if args.command == "doctor-local":
            _, report = doctor(owner_signed=True)
            print(json.dumps(report, indent=2))
            return 0
        if args.command == "verify-local":
            doctor(owner_signed=True)
            release = args.release.absolute()
            manifest_hash, revision = host.owner_release_identity(release)
            manifest = host.verify_owner_release(release, manifest_hash, revision)
            print(json.dumps({"status": "OWNER SIGNED RELEASE CHECKS PASS",
                              "revision": revision, "manifest_sha256": manifest_hash,
                              "image_id": manifest["image"]["config_digest"],
                              "production_authorization": "REJECT"}, indent=2))
            return 0
        host.require(0 <= args.wait_seconds <= 1800, "Wait must be between 0 and 1800 seconds")
        if args.command == "install":
            host.require(bool(host.HEX.fullmatch(args.manifest_sha256))
                         and bool(host.REV.fullmatch(args.revision)),
                         "Exact revision and independently trusted SHA-256 required")
            doctor()
            release = args.release.absolute()
            print("Checking release identity and publisher attestation.", file=sys.stderr)
            manifest = host.fresh_trial(release, args.manifest_sha256, args.revision)
            marker = trial_marker()
            host.require(marker["revision"] == args.revision
                         and marker["image_id"] == manifest["image"]["config_digest"],
                         "Trial marker differs from verified release")
        elif args.command == "install-local":
            doctor(owner_signed=True)
            release = args.release.absolute()
            manifest_hash, revision = host.owner_release_identity(release)
            print("Checking independently registered owner signing key.", file=sys.stderr)
            manifest = host.fresh_trial(release, manifest_hash, revision, owner_signed=True)
            marker = trial_marker()
            host.require(marker["revision"] == revision
                         and marker["image_id"] == manifest["image"]["config_digest"],
                         "Trial marker differs from verified release")
        else:
            marker, report = installation_state()
            if marker is None:
                print(json.dumps(report, indent=2))
                return 2
            host.assert_local_engine(trial_capacity=False)
        report = wait_ready(marker, args.wait_seconds)
        print(json.dumps(report, indent=2))
        return 0 if report["status"] == READY else 2
    except host.QualificationRefused as exc:
        print("Installer refused: " + str(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, KeyboardInterrupt, EOFError):
        print("Installer refused or interrupted. Review privately.", file=sys.stderr)
    print("No cleanup or retry attempted. Preserve existing and partial storage.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
