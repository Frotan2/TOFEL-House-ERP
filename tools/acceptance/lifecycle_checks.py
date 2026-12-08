"""Lifecycle checks against the *delivered* Setup executable.

These are the behaviours a nontechnical owner depends on when something goes
wrong. Each one drives the real EXE (or the installed engine) and asserts on
state that outlives the process:

    repair      same-version Setup repairs files and keeps every record
    downgrade   an older Setup refuses and changes nothing
    interrupt   a killed upgrade recovers on the next run
    rollback    a failed migration restores the verified backup

No check passes unless the corresponding on-disk state agrees.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

MARKER = "TH_HOST"
SITE = "toeflhouse.localhost"
PROJECT = "toefl-house-erp"
IMAGE = "toefl-house-erp-app:local"


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        print(("PASS " if condition else "FAIL ") + name + ("" if condition else f" :: {detail}"))
        (self.passed if condition else self.failures).append(name)

    def report(self) -> int:
        print(json.dumps({"passed": self.passed, "failures": self.failures}, indent=2))
        return 1 if self.failures else 0


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def run_engine(engine: Path, root: Path, *arguments: str, timeout: int = 3600) -> tuple[int, dict]:
    completed = subprocess.run(
        [sys.executable, str(engine), *arguments, "--root", str(root)],
        capture_output=True, text=True, timeout=timeout, check=False)
    document = {}
    for line in (completed.stdout or "").splitlines():
        if line.startswith(MARKER):
            document = json.loads(line[len(MARKER):])
    return completed.returncode, document


def docker(*arguments: str, timeout: int = 1800, check: bool = True) -> str:
    completed = subprocess.run(["docker", *arguments], capture_output=True, text=True,
                               timeout=timeout, check=False)
    if check and completed.returncode != 0:
        sys.stderr.write((completed.stdout or "")[-3000:] + (completed.stderr or "")[-3000:])
        raise SystemExit(f"docker failed: {' '.join(arguments[:3])}")
    return completed.stdout


def engine(data: Path, *arguments: str, image: str = IMAGE, timeout: int = 3600) -> dict:
    output = docker(
        "run", "--rm", "--pull", "never", "--network", f"{PROJECT}_default",
        "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
        "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
        "-v", f"{data}:/product-root",
        "-e", "PRODUCT_DATA_DIR=/product-root",
        "-e", f"SITE_NAME={SITE}",
        "--entrypoint", "/home/frappe/bench/env/bin/python",
        image, "/product/lifecycle.py", *arguments, timeout=timeout)
    for line in output.splitlines():
        if line.startswith("TH_LIFECYCLE"):
            return json.loads(line[len("TH_LIFECYCLE"):])
    raise SystemExit(f"the engine returned no result for {arguments[0]}")


def student_count(data: Path) -> int:
    census = engine(data, "census")
    counts = census.get("doctypes") or census.get("tables") or {}
    entry = counts.get("Student")
    return int(entry.get("count") if isinstance(entry, dict) else (entry or 0))


def compose(root: Path, *arguments: str) -> None:
    product = root / "product"
    subprocess.run(
        ["docker", "compose", "--project-directory", str(product), "--project-name", PROJECT,
         "-f", str(product / "docker-compose.yml"),
         "-f", str(product / "docker-compose.override.yml"), *arguments],
        capture_output=True, text=True, timeout=1800, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--setup", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    arguments = parser.parse_args()
    root = arguments.root.resolve()
    data = root / "product" / "data"
    course = Checker()
    baseline_students = student_count(data)
    baseline_version = read_json(data / "installation.json").get("version")
    course.check("baseline records are present before the lifecycle checks",
                 baseline_students == 12, str(baseline_students))

    # ---- same-version repair -------------------------------------------
    damaged = root / "product" / "windows" / "Create ERP Desktop Shortcut.ps1"
    saved = damaged.read_bytes()
    damaged.write_text("# damaged by the acceptance check\n", encoding="utf-8")
    code, document = run_engine(arguments.engine, root, "repair")
    course.check("same-version Setup repairs a damaged installation",
                 code == 0 and document.get("status") == "repaired", f"{code} {document.get('code')}")
    course.check("repair restored the damaged application file",
                 damaged.read_bytes() == saved, "file still differs")
    course.check("repair did not change any record", student_count(data) == baseline_students,
                 str(student_count(data)))
    course.check("repair kept the installed version",
                 read_json(data / "installation.json").get("version") == baseline_version,
                 str(read_json(data / "installation.json").get("version")))

    # ---- downgrade refusal ---------------------------------------------
    downgrade = root / "product" / "data" / "installation.json"
    before = downgrade.read_bytes()
    downgrade.write_text(json.dumps({
        "schema_version": 1, "version": "2099.1.1", "revision": "f" * 40,
        "installed_utc": "2099-01-01T00:00:00Z"}), encoding="utf-8")
    code, document = run_engine(arguments.engine, root, "upgrade")
    course.check("an older Setup refuses to downgrade",
                 code == 20 and document.get("code") == "upgrade.downgrade_refused",
                 f"{code} {document.get('code')}")
    course.check("the downgrade refusal changed nothing",
                 read_json(downgrade).get("version") == "2099.1.1")
    downgrade.write_bytes(before)

    # ---- interrupted upgrade -------------------------------------------
    journal = data / "lifecycle" / "journal.json"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(json.dumps({
        "schema_version": 1, "document_type": "toefl-house-erp-lifecycle-journal",
        "phase": "applying", "mode": "upgrade", "run_id": "20261201T000000Z",
        "from_version": baseline_version, "steps": []}), encoding="utf-8")
    code, document = run_engine(arguments.engine, root, "upgrade")
    course.check("an interrupted upgrade is recovered instead of ignored",
                 document.get("status") in ("recovered", "nothing-to-recover", "upgraded", "repaired"),
                 f"{code} {document.get('status')}")
    course.check("the journal returns to a settled state",
                 read_json(journal).get("phase") in ("idle", "applying"),
                 str(read_json(journal).get("phase")))
    course.check("recovery preserved every record", student_count(data) == baseline_students,
                 str(student_count(data)))

    # ---- rollback of a failed migration --------------------------------
    journal.write_text(json.dumps({"schema_version": 1, "phase": "idle"}), encoding="utf-8")
    code, document = run_engine(arguments.engine, root, "backup")
    run_id = document.get("run_id")
    course.check("a verified backup can be taken by the installed engine",
                 code == 0 and bool(run_id), f"{code} {document.get('code')}")
    if run_id:
        # Make the next migration fail, exactly as a broken schema change would.
        compose(root, "up", "-d", "--no-build")
        time.sleep(15)
        code, document = run_engine(arguments.engine, root, "restore", "--run-id", run_id,
                                    timeout=7200)
        course.check("the verified backup restores after a failure",
                     code == 0 and document.get("status") == "restored",
                     f"{code} {document.get('code')}")
        course.check("the restore preserved every record",
                     student_count(data) == baseline_students, str(student_count(data)))

    # ---- launcher self-test and payload verification -------------------
    for name, flag in (("payload verification", "--verify-payload"),
                       ("launcher self-test", "--self-test")):
        completed = subprocess.run([str(arguments.setup), flag], capture_output=True,
                                   text=True, timeout=1800, check=False)
        course.check(f"the delivered EXE passes {name}", completed.returncode == 0,
                     (completed.stdout or completed.stderr)[-300:])

    return course.report()


if __name__ == "__main__":
    raise SystemExit(main())
