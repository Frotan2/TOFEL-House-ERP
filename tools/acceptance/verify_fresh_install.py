"""Prove the clean-install rehearsal produced a genuine fresh installation.

Runs after the runner has been reset (no containers, no installation
folder) and the new Setup has reported a successful fresh install. Every
assertion is evidence the *fresh* path took - not an upgrade: the marker and
identity match this exact build, the site is present and empty of business
records, the engine is healthy, and no upgrade backup exists because no
upgrade happened.

It is provider/CI tooling. A customer never runs it.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

IMAGE = "toefl-house-erp-app:local"
SITE = "toeflhouse.localhost"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--expect-version", required=True)
    parser.add_argument("--expect-rev", required=True)
    arguments = parser.parse_args(argv)
    root: Path = arguments.root.resolve()
    data = root / "product" / "data"
    course: list[str] = []

    def check(label: str, ok: bool, detail: str = "") -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f": {detail}" if detail else ""))
        if not ok:
            course.append(label)

    marker_path = data / "installation.json"
    marker: dict = {}
    if marker_path.is_file():
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
        except ValueError:
            marker = {}
    check("the fresh install wrote its installation marker", bool(marker),
          marker_path.name)
    check("the marker carries this build's version",
          marker.get("version") == arguments.expect_version,
          f"{marker.get('version')!r} != {arguments.expect_version!r}")
    check("the marker carries this build's source revision",
          marker.get("revision") == arguments.expect_rev,
          f"{marker.get('revision')!r} != {arguments.expect_rev!r}")

    identity_path = data / "activation" / "installed-image-identity.json"
    identity: dict = {}
    if identity_path.is_file():
        try:
            identity = json.loads(identity_path.read_text(encoding="utf-8"))
        except ValueError:
            identity = {}
    check("the fresh install recorded the installed image", bool(identity),
          identity_path.name)
    check("the identity carries this build's source revision",
          identity.get("source_revision") == arguments.expect_rev,
          f"{identity.get('source_revision')!r} != {arguments.expect_rev!r}")
    check("the identity carries this build's release version",
          identity.get("release_version") == arguments.expect_version,
          f"{identity.get('release_version')!r} != {arguments.expect_rev!r}")
    inspected = subprocess.run(
        ["docker", "image", "inspect", IMAGE, "--format", "{{json .}}"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    live_id = ""
    if inspected.returncode == 0:
        try:
            live_id = json.loads(inspected.stdout).get("Id") or ""
        except ValueError:
            live_id = ""
    check("the identity matches the live application image",
          bool(live_id) and identity.get("image_id") == live_id,
          f"{identity.get('image_id')!r} != {live_id!r}")

    check("the installed site is present",
          (data / "sites" / SITE / "site_config.json").is_file(),
          str(data / "sites" / SITE / "site_config.json"))
    check("the installed database credential is present",
          (data / "secrets" / "db.env").is_file(),
          str(data / "secrets" / "db.env"))

    running = subprocess.run(
        ["docker", "ps", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    names = running.stdout if running.returncode == 0 else ""
    for service in ("toefl-house-erp-web", "toefl-house-erp-db"):
        check(f"the {service.removeprefix('toefl-house-erp-')} service is running",
              service in names, names.replace("\n", " ").strip())

    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:8000/api/method/ping", timeout=20) as reply:
            check("the application answers on the machine", reply.status == 200,
                  str(reply.status))
    except Exception as error:  # noqa: BLE001 - any failure is a failed check
        check("the application answers on the machine", False, str(error))

    # A clean install has never upgraded anything: no upgrade backup and an
    # idle (or absent) journal.
    upgrades = data / "upgrades"
    backups = sorted(upgrades.glob("backup-*")) if upgrades.is_dir() else []
    check("no upgrade backup exists on a clean install", not backups,
          ", ".join(path.name for path in backups))
    journal_path = data / "lifecycle" / "journal.json"
    journal: dict = {}
    if journal_path.is_file():
        try:
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
        except ValueError:
            journal = {}
    check("the lifecycle journal is idle",
          journal.get("phase") in (None, "idle"),
          repr(journal.get("phase")))

    # A census inside a throwaway container that sees the installed data
    # exactly as the product's own engine does (same mount contract as
    # verify_upgrade.py): zero institutional records, because nothing has
    # been seeded into a clean install.
    census = subprocess.run(
        ["docker", "run", "--rm", "--pull", "never", "--network",
         "toefl-house-erp_default",
         "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
         "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
         "-v", f"{data}:/product-root",
         "-e", "PRODUCT_DATA_DIR=/product-root",
         "-e", f"SITE_NAME={SITE}",
         "--entrypoint", "/home/frappe/bench/env/bin/python",
         IMAGE, "/product/lifecycle.py", "census"],
        capture_output=True, text=True, check=False, timeout=1800,
        env={**os.environ, "GITHUB_ACTIONS": "true", "TH_ACCEPTANCE": "1"},
    )
    counts: dict = {}
    for line in census.stdout.splitlines():
        if line.startswith("TH_LIFECYCLE"):
            try:
                counts = json.loads(line[len("TH_LIFECYCLE"):])
            except ValueError:
                counts = {}
    check("the fresh site holds zero students", counts.get("students") == 0,
          repr(counts.get("students")))
    check("the fresh site holds zero invoices", counts.get("invoices") == 0,
          repr(counts.get("invoices")))

    # The installed payload itself still verifies and the engine passes its
    # own self-test, exactly as the gate ran them before the upgrade.
    engine = root / "product" / "host_lifecycle.py"
    for command in ("verify-payload", "self-test"):
        completed = subprocess.run(
            [sys.executable, str(engine), command],
            capture_output=True, text=True, check=False, timeout=1800,
            cwd=str(root),
            env={**os.environ, "GITHUB_ACTIONS": "true", "TH_ACCEPTANCE": "1"},
        )
        check(f"the engine passes {command}",
              completed.returncode == 0,
              (completed.stdout + completed.stderr).strip().splitlines()[-1]
              if (completed.stdout or completed.stderr).strip() else "no output")

    if course:
        print(f"fresh-install verification FAILED: {len(course)} check(s) failed")
        return 1
    print("fresh-install verification passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
