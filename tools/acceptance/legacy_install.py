"""Lay out a disposable installation the way a published Setup leaves it.

The Windows acceptance job must upgrade a *previously installed* site, not a
fresh one. This fixture reproduces the on-disk contract of the published
installer - the same folder, the same `product\\data` tree, the same Compose
project, the same pinned database volume - and then adds realistic
institutional records through the release's own Frappe application.

Two modes:

* the default mode lays the installation out from a provider kit (images,
  secrets, the site itself) and then seeds it;
* ``--seed-only`` skips every layout step and only seeds records into an
  installation the *real published Setup* already created. That is the mode
  the acceptance gate uses: it must never paper over the prior Setup's own
  files, secrets or database.

It is provider/CI tooling. A customer never runs it.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
SITE = "toeflhouse.localhost"
PROJECT = "toefl-house-erp"
VOLUME = "toefl-house-erp_db-data"
IMAGE = "toefl-house-erp-app:local"
DB_TAG = "toefl-house-erp-db:bundled"
CACHE_TAG = "toefl-house-erp-cache:bundled"

SITE_INIT = r"""
import json
import frappe

frappe.init(site="__SITE__", sites_path="__SITES__")
frappe.connect()
frappe.set_user("Administrator")

report = {}

def ensure_doctype(doctype, name, values):
    if frappe.db.exists(doctype, name):
        return name
    document = frappe.get_doc({"doctype": doctype, "name": name, **values})
    document.flags.ignore_permissions = True
    document.flags.ignore_mandatory = True
    document.flags.ignore_links = True
    document.insert()
    return document.name

company = ensure_doctype("Company", "TOEFL House", {
    "abbr": "TH", "default_currency": "AFN", "country": "Afghanistan"})
ensure_doctype("Branch", "Kabul Main", {"branch": "Kabul Main"})
ensure_doctype("Academic Year", "2026-2027", {
    "year_start_date": "2026-01-01", "year_end_date": "2026-12-31"})
ensure_doctype("Academic Term", "Fall 2026", {
    "term_name": "Fall 2026", "academic_year": "2026-2027",
    "term_start_date": "2026-08-01", "term_end_date": "2026-12-20"})
program = ensure_doctype("Program", "English Foundations", {})
course = ensure_doctype("Course", "ENG-101", {})

students = []
for index in range(1, 13):
    student = ensure_doctype("Student", "TH-STU-%03d" % index, {
        "first_name": "Synthetic%d" % index, "last_name": "Learner",
        "student_email_id": "student%d@example.invalid" % index,
        "joining_date": "2026-08-01", "enabled": 1})
    students.append(student)
    ensure_doctype("Student Applicant", "TH-APP-%03d" % index, {
        "first_name": "Applicant%d" % index, "last_name": "Synthetic",
        "status": "Approved", "student_email_id": "applicant%d@example.invalid" % index})

group = ensure_doctype("Student Group", "Fall-2026-A", {
    "program": program, "academic_year": "2026-2027", "academic_term": "Fall 2026",
    "branch": "Kabul Main", "group_based_on": "Manual"})
for student in students:
    if frappe.db.exists("Program Enrollment", {"student": student, "program": program}):
        continue
    enrollment = frappe.get_doc({
        "doctype": "Program Enrollment", "student": student, "program": program,
        "academic_year": "2026-2027", "academic_term": "Fall 2026",
        "enrollment_date": "2026-08-05", "student_group": group})
    enrollment.flags.ignore_permissions = True
    enrollment.flags.ignore_mandatory = True
    enrollment.flags.ignore_links = True
    enrollment.insert()

customer = ensure_doctype("Customer", "TH Families", {"customer_type": "Company"})

try:
    company_doc = frappe.get_doc("Company", company)
    income = company_doc.default_income_account
    receivable = company_doc.default_receivable_account
    cash = company_doc.default_cash_account
except Exception:
    income = receivable = cash = None

invoices = []
if income:
    for index, student in enumerate(students, 1):
        invoice = frappe.get_doc({
            "doctype": "Sales Invoice", "customer": customer, "company": company,
            "posting_date": "2026-08-10", "due_date": "2026-09-10",
            "currency": "AFN", "conversion_rate": 1,
            "items": [{"item_code": "ENG-101", "item_name": "Tuition", "qty": 1,
                       "rate": 1000 + index * 25, "income_account": income}],
            "remarks": "synthetic tuition for " + student})
        invoice.flags.ignore_permissions = True
        invoice.flags.ignore_mandatory = True
        invoice.flags.ignore_links = True
        invoice.insert()
        invoice.submit()
        invoices.append(invoice.name)
        receivable, cash = invoice.debit_to, invoice.credit_to

    for index, invoice in enumerate(invoices[:8], 1):
        payment = frappe.get_doc({
            "doctype": "Payment Entry", "payment_type": "Receive",
            "party_type": "Customer", "party": customer, "company": company,
            "paid_from": receivable, "paid_to": cash, "paid_amount": 300,
            "received_amount": 300, "reference_no": "SYN-%03d" % index,
            "reference_date": "2026-08-15",
            "references": [{"reference_doctype": "Sales Invoice",
                            "reference_name": invoice, "allocated_amount": 300}]})
        payment.flags.ignore_permissions = True
        payment.flags.ignore_mandatory = True
        payment.flags.ignore_links = True
        payment.insert()
        payment.submit()

report["students"] = frappe.db.count("Student")
report["invoices"] = frappe.db.count("Sales Invoice")
report["payments"] = frappe.db.count("Payment Entry")
frappe.db.commit()
print("FIXTURE " + json.dumps(report, sort_keys=True))
"""

ADMIN_SETUP = r"""
import frappe
frappe.init(site="toeflhouse.localhost", sites_path="/home/frappe/bench/sites")
frappe.connect()
frappe.set_user("Administrator")
# A real login must work after the upgrade, so the fixture sets a known
# password for the owner account instead of relying on a printed link.
user = frappe.get_doc("User", "Administrator")
user.new_password = "AcceptanceOwnerPassword1"
user.save(ignore_permissions=True)
frappe.db.commit()
print("ADMIN-READY")
"""


def run(command: list[str], *, timeout: int = 3600, check: bool = True,
        stdin: str | None = None) -> subprocess.CompletedProcess:
    completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                               input=stdin, check=False)
    if check and completed.returncode != 0:
        sys.stderr.write((completed.stdout or "")[-8000:] + (completed.stderr or "")[-8000:])
        raise SystemExit(f"failed: {' '.join(command[:4])}")
    return completed


def docker(*arguments: str, timeout: int = 3600) -> str:
    return run(["docker", *arguments], timeout=timeout).stdout


def compose_arguments(root: Path) -> list[str]:
    """The installed Compose project, using its own override when present."""
    product = root / "product"
    arguments = ["docker", "compose", "--project-directory", str(product),
                 "--project-name", PROJECT, "-f", str(product / "docker-compose.yml")]
    override = product / "docker-compose.override.yml"
    if override.is_file():
        arguments += ["-f", str(override)]
    return arguments


def db_root_password(root: Path) -> str:
    """The private database credential the installation actually uses."""
    env_file = root / "product" / "data" / "secrets" / "db.env"
    if not env_file.is_file():
        raise SystemExit(f"the installation has no database credential file at {env_file}")
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.startswith("MARIADB_ROOT_PASSWORD="):
            password = line.split("=", 1)[1].strip()
            if password:
                return password
    raise SystemExit(f"no MARIADB_ROOT_PASSWORD in {env_file}")


def ensure_services_running(root: Path) -> None:
    """Make sure the installed database and caches are up, then wait for SQL."""
    probe = run(["docker", "ps", "--filter", "name=toefl-house-erp-db",
                 "--format", "{{.Names}}"], check=False)
    if "toefl-house-erp-db" not in probe.stdout:
        print("the installed services are stopped; starting them")
        run([*compose_arguments(root), "start", "db", "redis-queue", "redis-cache"],
            timeout=1800)
    password = db_root_password(root)
    for _ in range(120):
        probe = run(["docker", "exec", "toefl-house-erp-db", "mariadb", "-uroot",
                     f"-p{password}", "-e", "SELECT 1"], timeout=120, check=False)
        if probe.returncode == 0:
            return
        time.sleep(5)
    raise SystemExit("the installation's database did not become ready")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--kit",
        type=Path,
        help="the runtime kit provider_kit.py built; required unless --seed-only "
             "reuses an installation the published Setup already made",
    )
    parser.add_argument(
        "--seed-only",
        action="store_true",
        help="only seed synthetic records into an existing installation; never "
             "create the layout, the site, the secrets or the marker - the "
             "published Setup's own files stay exactly as it left them, and "
             "the installed services keep running afterwards",
    )
    arguments = parser.parse_args()
    if arguments.kit is None and not arguments.seed_only:
        parser.error("--kit is required unless --seed-only is used")
    root = arguments.root.resolve()
    kit = arguments.kit.resolve() if arguments.kit is not None else None
    data = root / "product" / "data"
    site_dir = data / "sites" / SITE

    if arguments.seed_only:
        if not (site_dir / "site_config.json").is_file():
            raise SystemExit(
                "no installed site to seed; run the published Setup first "
                f"(expected {site_dir / 'site_config.json'})"
            )
        print("seeding the installation the published Setup made")
        ensure_services_running(root)
    else:
        if root.exists() and site_dir.exists():
            raise SystemExit("the disposable installation already exists")
        if kit is None:
            raise SystemExit("the runtime kit is missing")

        # 1. Copy the published payload into place, as the extractor does.
        root.mkdir(parents=True, exist_ok=True)
        for name in ("product", "TOEFL House ERP.vbs"):
            source = kit / name
            if not source.exists():
                continue
            target = root / name
            if target.exists():
                continue
            if source.is_dir():
                shutil.copytree(source, target)
            else:
                shutil.copy2(source, target)

        # 2. Import the pinned application and runtime images.
        print("importing the application image")
        docker("load", "--input", str(root / "product" / "release" / "toefl-house-erp-app.tar"))
        docker("tag", "mariadb@sha256:2d2f4095530294735a857cfe22bb101e19b0849b416911c796ec4aa81b164a62", DB_TAG,
               timeout=600)
        docker("tag", "redis@sha256:75934ddb37bfaebe3b4082ba673cac39f66495244134f33dd0a502ce03cdcd36", CACHE_TAG,
               timeout=600)

        # 3. Creation-time secrets, exactly where the product keeps them.
        secrets = data / "secrets"
        secrets.mkdir(parents=True, exist_ok=True)
        env_file = secrets / "db.env"
        if not env_file.exists():
            env_file.write_text("MARIADB_ROOT_PASSWORD=AcceptanceRootPassword1\n", encoding="utf-8")

        site_dir.mkdir(parents=True, exist_ok=True)
        if not (site_dir / "site_config.json").is_file():
            (site_dir / "site_config.json").write_text(json.dumps({
                "db_name": SITE, "db_password": "AcceptanceSitePassword1",
                "db_host": "db", "db_port": 3306, "db_type": "mariadb",
                "db_user": "root", "host_name": f"http://{SITE}:8000",
            }, indent=2) + "\n", encoding="utf-8")
        (data / "logs").mkdir(parents=True, exist_ok=True)

        override = root / "product" / "docker-compose.override.yml"
        if not override.is_file():
            override.write_text(
                "services:\n"
                "  bootstrap:\n    pull_policy: never\n"
                "  web:\n    pull_policy: never\n"
                "  worker:\n    pull_policy: never\n"
                "  scheduler:\n    pull_policy: never\n"
                "  socketio:\n    pull_policy: never\n"
                f"  db:\n    image: {DB_TAG}\n    pull_policy: never\n"
                f"  redis-queue:\n    image: {CACHE_TAG}\n    pull_policy: never\n"
                f"  redis-cache:\n    image: {CACHE_TAG}\n    pull_policy: never\n",
                encoding="utf-8")

        # 4. Start the database and create the site with the release's own bench.
        print("starting the database")
        run([*compose_arguments(root), "up", "-d", "db", "redis-queue", "redis-cache"],
            timeout=1800)
        ensure_services_running(root)

        print("creating the disposable site")
        create = run(["docker", "run", "--rm", "--network", f"{PROJECT}_default",
                      "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
                      "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
                      "--entrypoint", "/home/frappe/bench/env/bin/python", IMAGE,
                      "/product/bootstrap.py"], timeout=3600, check=False)
        if create.returncode != 0:
            sys.stderr.write((create.stdout or "")[-8000:] + (create.stderr or "")[-8000:])
            raise SystemExit("the disposable site could not be created")

    # The fixture runs inside the product container, where the sites volume is
    # always mounted at the product's own path; a Windows path would make
    # frappe.init look for the site in the wrong place.
    console = site_dir / "synthetic_acceptance_console.py"
    console.write_text(SITE_INIT.replace("__SITE__", SITE)
                       .replace("__SITES__", "/home/frappe/bench/sites"), encoding="utf-8")
    fixture = run(["docker", "run", "--rm", "--network", f"{PROJECT}_default",
                   "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
                   "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
                   "-v", f"{console}:/tmp/fixture.py:ro",
                   "--entrypoint", "/home/frappe/bench/env/bin/python", IMAGE,
                   "/tmp/fixture.py"], timeout=3600)
    account = run(["docker", "run", "--rm", "--network", f"{PROJECT}_default",
                   "-v", f"{data / 'sites'}:/home/frappe/bench/sites",
                   "-v", f"{data / 'logs'}:/home/frappe/bench/logs",
                   "--entrypoint", "/home/frappe/bench/env/bin/python", IMAGE,
                   "-c", ADMIN_SETUP], timeout=3600)
    del account

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if arguments.seed_only:
        # The published Setup owns the layout: no marker, no identity, no
        # stopped services here - the install must look exactly as the Setup
        # left it when the acceptance gate re-reads it.
        print(json.dumps({"status": "seeded", "root": str(root),
                          "fixture": fixture.stdout.strip().splitlines()[-1] if fixture.stdout else ""}))
        return 0

    (data / "installation.json").write_text(json.dumps({
        "schema_version": 1,
        "document_type": "toefl-house-erp-installation",
        "version": "2026.11.1",
        "revision": "0" * 40,
        "installed_utc": stamp,
    }, indent=2) + "\n", encoding="utf-8")
    (data / "activation").mkdir(parents=True, exist_ok=True)
    (data / "activation" / "installed-image-identity.json").write_text(json.dumps({
        "schema_version": 1,
        "document_type": "toefl-house-erp-installed-image",
        "release_version": "2026.11.1",
        "source_revision": "0" * 40,
        "image_id": docker("image", "inspect", IMAGE, "--format", "{{.Id}}", timeout=300).strip(),
        "provenance": "factory",
        "internal_installation_id": "acceptance0000000000000000000000",
        "updated_utc": stamp,
    }, indent=2) + "\n", encoding="utf-8")

    run([*compose_arguments(root), "stop"], timeout=1800)
    print(json.dumps({"status": "installed", "root": str(root), "version": "2026.11.1",
                      "fixture": fixture.stdout.strip().splitlines()[-1] if fixture.stdout else ""}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
