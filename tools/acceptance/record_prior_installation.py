"""Evidence a genuinely executed prior-published Setup installation.

The acceptance gate refuses to upgrade a machine without proof that the
*previous* published Setup actually ran there. This tool never invents that
proof: it re-observes what the Setup left behind - the digest of the exact
EXE that was executed, the live application image with its
``org.toefl-house.source-revision`` label, the installed site and its
credentials - and only then writes the receipt the gate reads.

Every check fails closed. On any mismatch nothing is written, so a stale or
fabricated receipt can never satisfy the gate.

It is provider/CI tooling. A customer never runs it.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

IMAGE = "toefl-house-erp-app:local"
SITE = "toeflhouse.localhost"
RECEIPT = Path("product/data/lifecycle/prior-published-installation.json")


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f": {detail}" if detail else ""))
    if not ok:
        raise SystemExit(1)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_state() -> dict:
    completed = subprocess.run(
        ["docker", "image", "inspect", IMAGE, "--format", "{{json .}}"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    if completed.returncode != 0:
        raise SystemExit(f"cannot inspect {IMAGE}: {completed.stderr.strip()}")
    return json.loads(completed.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True,
                        help="the installation root the prior Setup created")
    parser.add_argument("--setup", type=Path, required=True,
                        help="the exact Setup EXE that was executed")
    parser.add_argument("--expect-rev", required=True,
                        help="the pinned prior release's source revision")
    parser.add_argument("--expect-digest", required=True,
                        help="the pinned prior release's Setup sha256")
    arguments = parser.parse_args(argv)
    root: Path = arguments.root.resolve()
    setup: Path = arguments.setup.resolve()
    data = root / "product" / "data"

    check("the executed Setup exists", setup.is_file(), str(setup))
    digest = sha256(setup)
    check("the executed Setup matches the pinned release digest",
          digest == arguments.expect_digest.lower(),
          f"observed {digest}")
    check("the installed site is present",
          (data / "sites" / SITE / "site_config.json").is_file(),
          str(data / "sites" / SITE / "site_config.json"))
    check("the installed database credential is present",
          (data / "secrets" / "db.env").is_file(),
          str(data / "secrets" / "db.env"))

    inspected = image_state()
    labels = ((inspected.get("Config") or {}).get("Labels") or {})
    observed_revision = labels.get("org.toefl-house.source-revision")
    check("the live application image carries the pinned prior revision",
          observed_revision == arguments.expect_rev,
          f"label {observed_revision!r}")
    image_id = inspected.get("Id") or ""
    check("the live application image has an identity", bool(image_id), image_id)

    running = subprocess.run(
        ["docker", "ps", "--filter", "name=toefl-house-erp-web", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False, timeout=300,
    )
    check("the installed web service is running",
          running.returncode == 0 and "toefl-house-erp-web" in running.stdout,
          running.stdout.strip())

    receipt_path = root / RECEIPT
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt = {
        "schema_version": 1,
        "document_type": "toefl-house-erp-prior-published-installation",
        "source_revision": observed_revision,
        "image_id": image_id,
        "setup_sha256": digest,
        "setup_executed": True,
        "observed_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "site": SITE,
        "root": str(root),
    }
    # Write only after every observation passed, atomically, so a crashed run
    # can never leave a partial receipt behind for the gate to trust.
    descriptor, temporary = tempfile.mkstemp(prefix="prior-installation-",
                                             dir=str(receipt_path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(temporary, receipt_path)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
    print(f"[PASS] receipt written to {receipt_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
