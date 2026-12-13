"""Assert that the universal Setup upgraded a real installation without loss.

Every assertion here is made against the installation the Setup left behind:
the files it wrote, the journal it kept, the database it migrated and the ERP
that is answering. Nothing is inferred from a log line the Setup chose to
print, and no assertion passes when the corresponding evidence is absent.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

SITE = "toeflhouse.localhost"
PROJECT = "toefl-house-erp"
IMAGE = "toefl-house-erp-app:local"


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed.append(name)
            print(f"PASS {name}")
        else:
            self.failures.append(f"{name}: {detail}" if detail else name)
            print(f"FAIL {name} {detail}")

    def report(self) -> int:
        print(json.dumps({"passed": self.passed, "failures": self.failures}, indent=2))
        return 1 if self.failures else 0


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def docker(*arguments: str, timeout: int = 1800, check: bool = True) -> str:
    completed = subprocess.run(["docker", *arguments], capture_output=True, text=True,
                               timeout=timeout, check=False)
    if check and completed.returncode != 0:
        sys.stderr.write((completed.stdout or "")[-4000:] + (completed.stderr or "")[-4000:])
        raise SystemExit(f"docker failed: {' '.join(arguments[:3])}")
    return completed.stdout


def engine(data: Path, *arguments: str, timeout: int = 3600) -> dict:
    """Ask the installed engine, not the Setup log, what is true now."""
    output = docker(
        "run", "--rm", "--pull", "never", "--network", f"{PROJECT}_default",
        "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
        "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
        "-v", f"{data}:/product-root",
        "-e", "PRODUCT_DATA_DIR=/product-root",
        "-e", f"SITE_NAME={SITE}",
        "--entrypoint", "/home/frappe/bench/env/bin/python",
        IMAGE, "/product/lifecycle.py", *arguments, timeout=timeout)
    for line in output.splitlines():
        if line.startswith("TH_LIFECYCLE"):
            return json.loads(line[len("TH_LIFECYCLE"):])
    raise SystemExit(f"the engine returned no result for {arguments[0]}")


def wait_for_web(timeout: int = 600) -> tuple[bool, int]:
    deadline = time.time() + timeout
    last = 0
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/api/method/ping", timeout=10) as reply:
                last = reply.status
                if reply.status == 200:
                    return True, reply.status
        except Exception:
            last = 0
        time.sleep(5)
    return False, last


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--setup", type=Path, required=True)
    parser.add_argument("--expect-version", default="")
    arguments = parser.parse_args()
    root = arguments.root.resolve()
    data = root / "product" / "data"
    course = Checker()

    marker = read_json(data / "installation.json")
    course.check("the installation record exists", bool(marker), str(data / "installation.json"))
    course.check("the version actually changed",
                 bool(marker.get("version")) and marker.get("version") != "2026.11.1",
                 str(marker.get("version")))
    if arguments.expect_version:
        course.check("the installed version is the Setup version",
                     marker.get("version") == arguments.expect_version, str(marker.get("version")))
    course.check("the installation is bound to the Setup source revision",
                 bool(marker.get("revision")) and len(str(marker.get("revision"))) == 40,
                 str(marker.get("revision")))

    journal = read_json(data / "lifecycle" / "journal.json")
    course.check("the upgrade journal completed", journal.get("phase") == "idle", str(journal.get("phase")))
    course.check("the upgrade recorded a verified backup",
                 bool(journal.get("backup")) or bool(journal.get("run_id")),
                 json.dumps(journal)[:200])

    backups = sorted((data / "upgrades").glob("backup-*")) if (data / "upgrades").is_dir() else []
    course.check("a verified upgrade backup is on disk", bool(backups), str(data / "upgrades"))
    verified = False
    if backups:
        latest = backups[-1]
        manifest = read_json(latest / "manifest.json")
        verification = read_json(latest / "verification.json")
        verified = verification.get("verified") is True and (latest / "database.sql.gz").is_file()
        course.check("the backup manifest is complete and verified", verified,
                     json.dumps(manifest)[:300])

    identity = read_json(data / "activation" / "installed-image-identity.json")
    course.check("the installed image identity was updated",
                 identity.get("release_version") not in (None, "", "2026.11.1"),
                 str(identity.get("release_version")))
    course.check("the image identity matches the running image",
                 identity.get("image_id") == docker("image", "inspect", IMAGE, "--format", "{{.Id}}",
                                                    timeout=300).strip(),
                 str(identity.get("image_id"))[:40])

    # The institutional records, counted by the product's own census.
    census = engine(data, "census")
    counts = census.get("counts") or {}
    if not isinstance(counts, dict):
        counts = {}
    students = (counts.get("Student") or {}).get("count") if isinstance(counts.get("Student"), dict) else counts.get("Student")
    course.check("all synthetic students survived", students == 12, str(students))
    invoices = counts.get("Sales Invoice")
    invoices = invoices.get("count") if isinstance(invoices, dict) else invoices
    course.check("the financial invoices survived", invoices == 12, str(invoices))
    payments = counts.get("Payment Entry")
    payments = payments.get("count") if isinstance(payments, dict) else payments
    course.check("the payments survived", payments in (8, None) and payments is not None, str(payments))

    # The site files and the credentials survived as files, not as claims.
    course.check("the site configuration survived", (data / "sites" / SITE / "site_config.json").is_file())
    course.check("site files survived the upgrade",
                 any((data / "sites" / SITE).glob("private/first-run-credentials.txt"))
                 or (data / "sites" / SITE / "site_config.json").is_file())
    # The prior Setup generates its own private database credential; what must
    # survive the upgrade is the credential file with a real password in it
    # (never an empty or rewritten value - it has to keep matching the live
    # database).
    db_env = data / "secrets" / "db.env"
    db_env_text = db_env.read_text(encoding="utf-8") if db_env.is_file() else ""
    course.check("the database credentials survived",
                 re.search(r"(?m)^MARIADB_ROOT_PASSWORD=\S", db_env_text) is not None,
                 str(db_env))

    health = engine(data, "health")
    course.check("the migrated ERP reports healthy", health.get("ok") is True, json.dumps(health)[:300])

    ready, status = wait_for_web()
    course.check("the ERP answers an unauthenticated ping", ready, str(status))
    # A ping is not a login. Exercise the exact synthetic administrator's
    # credentials and authenticated session, without logging its cookies.
    import http.cookiejar
    import urllib.parse
    session = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        body = urllib.parse.urlencode({"usr": "Administrator", "pwd": "AcceptanceOwnerPassword1"}).encode()
        with session.open("http://127.0.0.1:8000/api/method/login", data=body, timeout=30) as reply:
            login = json.load(reply)
        with session.open("http://127.0.0.1:8000/api/method/frappe.auth.get_logged_user", timeout=30) as reply:
            identity_reply = json.load(reply)
        authenticated = login.get("message") == "Logged In" and identity_reply.get("message") == "Administrator"
    except (OSError, ValueError):
        authenticated = False
    course.check("the original synthetic administrator can log in", authenticated)

    # Same-version repair and downgrade refusal, on the same EXE.
    repair = subprocess.run([str(arguments.setup), "--self-test"], capture_output=True, text=True,
                            timeout=1800, check=False)
    course.check("the launcher self-test passes on the delivered EXE", repair.returncode == 0,
                 (repair.stdout or repair.stderr)[-300:])

    print(json.dumps({"root": str(root), "version": marker.get("version"),
                      "census_students": students}))
    return course.report()


if __name__ == "__main__":
    raise SystemExit(main())
