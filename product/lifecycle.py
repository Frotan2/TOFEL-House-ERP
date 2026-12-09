#!/usr/bin/env python3
"""Transactional upgrade, rollback and integrity engine for the ERP desktop site.

This module runs *inside the installed application image* (never on the Windows
host). It is the single authority for changing an existing site's schema:

    backup    verified, restorable snapshot of database + site files
    verify    restore the snapshot into a scratch schema and compare records
    migrate   run the pinned native migration and prove records were preserved
    rollback  restore the verified snapshot after any failure
    health    read-only readiness and integrity probe
    census    read-only record census used for before/after comparison

Design rules that the Windows host may rely on:

* Nothing is ever dropped or recreated unless a verified backup exists in the
  same run.  ``migrate`` refuses when ``backup`` did not complete.
* ``census`` is read-only.  It is the *evidence* format, so it is strict:
  an unreadable count is an error, never zero.
* Every command prints exactly one line beginning with ``TH_LIFECYCLE``
  holding a compact JSON result.  Anything else on stdout is diagnostic.
* Exit codes: 0 = success, 20 = safe refusal (nothing changed), 21 = the
  operation failed and a verified backup is available for rollback, 22 = the
  operation failed and recovery needs operator attention.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone

MARKER = "TH_LIFECYCLE"
EXIT_OK = 0
EXIT_REFUSED = 20
EXIT_FAILED_WITH_BACKUP = 21
EXIT_RECOVERY_REQUIRED = 22

PRODUCT = "TOEFL House ERP"
SITE = os.environ.get("SITE_NAME", "toeflhouse.localhost")
BENCH_DIR = Path(os.environ.get("BENCH_DIR", "/home/frappe/bench"))
SITES_DIR = BENCH_DIR / "sites"
DATA_DIR = Path(os.environ.get("PRODUCT_DATA_DIR", "/product-root/data"))
BACKUP_ROOT = DATA_DIR / "upgrades"
BENCH = Path(os.environ.get("BENCH_CLI", "/build/tools/bin/bench"))
ENV_PYTHON = BENCH_DIR / "env" / "bin" / "python"
MAX_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")

# Records that must survive an upgrade.  Native doctrine: a doctype that is
# not installed on an older release is reported as absent, never as zero, so
# the same census works before and after the application set changes.
CENSUS_DOCTYPES = (
    "Student",
    "Student Applicant",
    "Student Group",
    "Program Enrollment",
    "Program",
    "Course",
    "Fees",
    "Sales Invoice",
    "Payment Entry",
    "Journal Entry",
    "Attendance",
    "Salary Slip",
    "Employee",
    "User",
    "Role",
    "Company",
    "Account",
    "Branch",
    "Academic Year",
    "Academic Term",
    "Student Batch Name",
    "Course Schedule",
    "ToDo",
    "File",
    "TH Billing Policy",
    "TH Program Level",
    "TH Assessment Policy",
    "TH Discount Rule",
    "TH Level Duration",
    "TH Enrollment Exit Policy",
    "TH Correction Policy",
)
# Currency and identity evidence: these must be byte-identical after migrate.
SCALAR_QUERIES = {
    "fees_grand_total": "SELECT COALESCE(SUM(grand_total), 0) FROM `tabFees`",
    "invoice_outstanding": "SELECT COALESCE(SUM(outstanding_amount), 0) FROM `tabSales Invoice`",
    "payments_total": "SELECT COALESCE(SUM(paid_amount), 0) FROM `tabPayment Entry`",
    "salary_net_total": "SELECT COALESCE(SUM(net_pay), 0) FROM `tabSalary Slip`",
}


class LifecycleError(RuntimeError):
    """A safe refusal: nothing was changed (or the change was rolled back)."""

    def __init__(self, code: str, detail: str = "", *, exit_code: int = EXIT_REFUSED):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.exit_code = exit_code


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(message: str) -> None:
    print(f"[lifecycle] {message}", flush=True)


def emit(document: dict) -> None:
    """Print exactly one machine-readable result line.

    The Windows host reads only this line, so the process exit code and the
    document must never disagree: a failed command can never be printed as a
    success and vice versa.
    """
    report = dict(document)
    report.setdefault("ok", report.get("status") in ("ok", "healthy", "migrated",
                                                      "backed-up", "verified", "restored"))
    print(MARKER + json.dumps(report, sort_keys=True, separators=(",", ":")), flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _inside(root: Path, candidate: Path) -> Path:
    root = root.resolve()
    resolved = candidate.resolve()
    if resolved != root and root not in resolved.parents:
        raise LifecycleError("path.outside_product", "refused a path outside the product folder")
    return resolved


# ---------------------------------------------------------------------------
# Site configuration and database access
# ---------------------------------------------------------------------------

def site_dir() -> Path:
    path = SITES_DIR / SITE
    if not path.is_dir():
        raise LifecycleError("site.missing", "the installed site folder is missing")
    return path


def site_config() -> dict:
    path = site_dir() / "site_config.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise LifecycleError("site.config_unreadable", "site_config.json is unreadable") from None
    if not isinstance(value, dict):
        raise LifecycleError("site.config_unreadable", "site_config.json is not an object")
    for key in ("db_name", "db_password"):
        if not isinstance(value.get(key), str) or not value[key]:
            raise LifecycleError("site.config_unreadable", f"site_config.json lacks {key}")
    return value


def database_credentials() -> dict:
    config = site_config()
    return {
        "host": str(config.get("db_host") or "db"),
        "port": str(config.get("db_port") or 3306),
        "user": str(config.get("db_user") or config["db_name"]),
        "password": config["db_password"],
        "database": config["db_name"],
    }


def _option_file(directory: Path, credentials: dict) -> Path:
    # Mode-0600 client option file: passwords never appear in child argv,
    # process listings or captured logs.
    handle, name = tempfile.mkstemp(prefix="th-mariadb-", suffix=".cnf", dir=directory)
    path = Path(name)
    try:
        os.fchmod(handle, 0o600)
        password = credentials["password"]
        if any(ord(character) < 0x20 for character in password):
            raise LifecycleError("database.credential_invalid", "the database password is not transportable")
        escaped = password.replace("\\", "\\\\").replace('"', '\\"')
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            handle = -1
            stream.write("[client]\n")
            stream.write(f'password = "{escaped}"\n')
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        if handle >= 0:
            os.close(handle)
        path.unlink(missing_ok=True)
        raise
    return path


def _mysql_base(credentials: dict, options: Path) -> list[str]:
    return [
        "mariadb",
        f"--defaults-extra-file={options}",
        f"--host={credentials['host']}",
        f"--port={credentials['port']}",
        f"--user={credentials['user']}",
        "--protocol=TCP",
    ]


def _run(command: list[str], *, stdin=None, stdout=None, timeout: int = 3600,
         error_code: str = "command.failed") -> subprocess.CompletedProcess:
    environment = {key: value for key, value in os.environ.items()
                   if key not in ("MARIADB_ROOT_PASSWORD", "DB_PASSWORD", "ADMIN_PASSWORD")}
    environment.setdefault("HOME", "/home/frappe")
    try:
        result = subprocess.run(command, stdin=stdin, stdout=stdout,
                                stderr=subprocess.PIPE, text=False, timeout=timeout,
                                check=False, env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LifecycleError(error_code, type(error).__name__) from None
    if result.returncode != 0:
        detail = (result.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise LifecycleError(error_code, " ".join(detail[-2:])[:300])
    return result


def query_value(credentials: dict, sql: str, *, database: str | None = None,
                timeout: int = 900) -> str:
    with tempfile.TemporaryDirectory(prefix="th-query-") as folder:
        options = _option_file(Path(folder), credentials)
        command = _mysql_base(credentials, options) + [
            "--batch", "--skip-column-names", "--raw",
            "--database=" + (database or credentials["database"]),
            "--execute", sql,
        ]
        result = _run(command, timeout=timeout, error_code="database.query_failed")
    text = (result.stdout or b"").decode("utf-8", "replace").strip()
    if not text:
        raise LifecycleError("database.query_failed", "the database returned no value")
    return text


# ---------------------------------------------------------------------------
# Record census (read-only evidence)
# ---------------------------------------------------------------------------

def _quote_identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise LifecycleError("census.invalid", "an identifier in the census is malformed")
    return "`" + value + "`"


def installed_doctypes(credentials: dict) -> set[str]:
    text = query_value(credentials, "SHOW TABLES")
    tables = {line.strip() for line in text.splitlines() if line.strip()}
    return {name[3:] for name in tables if name.startswith("tab") and name != "tabSingles"}


def census(*, database: str | None = None) -> dict:
    """Strict read-only record census plus identity/currency evidence."""
    credentials = database_credentials()
    present = installed_doctypes(credentials)
    counts: dict[str, int | None] = {}
    digests: dict[str, str] = {}
    for doctype in CENSUS_DOCTYPES:
        if doctype not in present:
            counts[doctype] = None
            continue
        table = _quote_identifier("tab" + doctype)
        counts[doctype] = int(query_value(credentials, f"SELECT COUNT(*) FROM {table}",
                                          database=database))
        # Name digests catch a migration that swaps one record for another
        # while every count stays the same.  It only reads primary keys.
        raw = query_value(credentials, f"SELECT name FROM {table} ORDER BY name",
                          database=database)
        digests[doctype] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    scalars: dict[str, str] = {}
    for key, sql in SCALAR_QUERIES.items():
        table = "tab" + sql.split("`tab", 1)[1].split("`", 1)[0]
        name = table[3:]
        if name in present:
            scalars[key] = query_value(credentials, sql, database=database)
    settings = {
        "system_settings_rows": int(query_value(
            credentials, "SELECT COUNT(*) FROM `tabSingles` WHERE doctype = 'System Settings'",
            database=database)),
        "default_values": int(query_value(
            credentials, "SELECT COUNT(*) FROM `tabDefaultValue`", database=database)),
    }
    return {
        "schema_version": 1,
        "document_type": "toefl-house-erp-record-census",
        "site": SITE,
        "generated_utc": utc_now(),
        "doctypes": list(CENSUS_DOCTYPES),
        "counts": counts,
        "name_digests": digests,
        "scalars": scalars,
        "settings": settings,
    }


def compare_census(before: dict, after: dict) -> list[str]:
    """Return human-readable preservation failures (empty means preserved)."""
    problems: list[str] = []
    for doctype in before.get("doctypes", []):
        old = before["counts"].get(doctype)
        new = after["counts"].get(doctype)
        if old is None:
            continue
        if new is None:
            problems.append(f"{doctype}: installed before the upgrade, missing after it")
            continue
        if new < old:
            problems.append(f"{doctype}: {old} records before, {new} after")
        old_digest = before["name_digests"].get(doctype)
        new_digest = after["name_digests"].get(doctype)
        if old_digest and new_digest and old_digest != new_digest:
            problems.append(f"{doctype}: existing record identities changed during the upgrade")
    for key, old in before.get("scalars", {}).items():
        new = after.get("scalars", {}).get(key)
        if new != old:
            problems.append(f"{key}: {old} before, {new} after")
    return problems


# ---------------------------------------------------------------------------
# Backup and restore
# ---------------------------------------------------------------------------

def _new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _site_payload_files(site_root: Path) -> list[Path]:
    """Everything that carries institutional data, excluding rebuildable caches."""
    excluded_roots = {
        site_root / "private" / "backups",
        site_root / "locks",
        site_root / "tasks",
        site_root / ".cache",
    }
    files: list[Path] = []
    for entry in sorted(site_root.rglob("*")):
        if any(entry == root or root in entry.parents for root in excluded_roots):
            continue
        if entry.is_symlink():
            continue
        if entry.is_file():
            files.append(entry)
    return files


def backup_command(run_id: str | None = None) -> dict:
    """Create a verified, restorable snapshot of the site."""
    site_root = site_dir()
    credentials = database_credentials()
    run = run_id or _new_run_id()
    if not MAX_NAME.fullmatch(run):
        raise LifecycleError("backup.invalid_run", "the backup run identifier is malformed")
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    target = BACKUP_ROOT / f"backup-{run}"
    if target.exists():
        raise LifecycleError("backup.exists", "a backup for this run already exists")
    target.mkdir(mode=0o700)
    log(f"recording a record census before the backup ({run})")
    before = census()
    (target / "census-before.json").write_text(json.dumps(before, indent=2) + "\n", encoding="utf-8")

    database_dump = target / "database.sql.gz"
    with tempfile.TemporaryDirectory(prefix="th-backup-") as folder:
        options = _option_file(Path(folder), credentials)
        command = _mysql_base(credentials, options) + [
            "mysqldump", "--single-transaction", "--quick", "--routines", "--events",
            "--triggers", "--hex-blob", "--no-tablespaces", "--skip-comments",
            "--set-gtid-purged=OFF", "--databases", credentials["database"],
        ]
        log("dumping the database")
        with gzip.open(database_dump, "wb", compresslevel=6) as gz:
            _run(command, stdout=gz, timeout=7200, error_code="backup.dump_failed")
    if database_dump.stat().st_size < 1024:
        raise LifecycleError("backup.dump_failed", "the database dump is implausibly small")

    archive = target / "site-files.tar.gz"
    files = _site_payload_files(site_root)
    log(f"archiving {len(files)} site files")
    with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
        for path in files:
            tar.add(path, arcname=str(path.relative_to(site_root)), recursive=False)

    manifest = {
        "schema_version": 1,
        "document_type": "toefl-house-erp-upgrade-backup",
        "site": SITE,
        "run_id": run,
        "created_utc": utc_now(),
        "source_version": os.environ.get("TOEFL_HOUSE_RELEASE_VERSION", "unknown"),
        "source_revision": os.environ.get("TOEFL_HOUSE_SOURCE_REVISION", "unknown"),
        "database": {
            "name": credentials["database"],
            "file": database_dump.name,
            "sha256": sha256_file(database_dump),
            "bytes": database_dump.stat().st_size,
        },
        "files": {
            "file": archive.name,
            "sha256": sha256_file(archive),
            "bytes": archive.stat().st_size,
            "entries": len(files),
        },
        "census": before,
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    log("verifying that the snapshot restores")
    verification = verify_backup(target)
    return {"status": "backed-up", "run_id": run, "path": str(target),
            "manifest": manifest, "verification": verification}


def _backup_dir(run_id: str) -> Path:
    if not MAX_NAME.fullmatch(run_id or ""):
        raise LifecycleError("backup.invalid_run", "the backup run identifier is malformed")
    path = _inside(BACKUP_ROOT, BACKUP_ROOT / f"backup-{run_id}")
    if not (path / "manifest.json").is_file():
        raise LifecycleError("backup.missing", "the upgrade backup is missing")
    return path


def _load_manifest(path: Path) -> dict:
    try:
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LifecycleError("backup.unreadable", "the backup manifest is unreadable") from None
    if not isinstance(manifest, dict) or manifest.get("document_type") != "toefl-house-erp-upgrade-backup":
        raise LifecycleError("backup.unreadable", "the backup manifest is not an upgrade backup")
    for key, name in (("database", "database"), ("files", "files")):
        entry = manifest.get(key)
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            raise LifecycleError("backup.unreadable", f"the backup {name} entry is malformed")
        artifact = path / str(entry.get("file"))
        if not artifact.is_file() or sha256_file(artifact) != entry["sha256"]:
            raise LifecycleError("backup.corrupt", f"the backup {name} artifact does not match its digest")
    return manifest


def verify_backup(path: Path, *, scratch: str | None = None) -> dict:
    """Prove the snapshot restores by loading it into a scratch schema."""
    manifest = _load_manifest(path)
    credentials = database_credentials()
    database = scratch or ("th_verify_" + re.sub(r"[^0-9a-z]", "_", manifest["run_id"].lower()))
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,60}", database):
        raise LifecycleError("backup.invalid_scratch", "the scratch schema name is malformed")
    dump = path / str(manifest["database"]["file"])
    log(f"restoring the snapshot into scratch schema {database}")
    with tempfile.TemporaryDirectory(prefix="th-verify-") as folder:
        options = _option_file(Path(folder), credentials)
        admin = _mysql_base(credentials, options)
        _run(admin + ["--execute", f"DROP DATABASE IF EXISTS `{database}`"], timeout=600,
             error_code="backup.verify_failed")
        _run(admin + ["--execute",
                      f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"],
             timeout=600, error_code="backup.verify_failed")
        try:
            with gzip.open(dump, "rb") as stream:
                _run(admin + [f"--database={database}"], stdin=stream, timeout=7200,
                     error_code="backup.verify_failed")
            counts: dict[str, int] = {}
            for doctype in manifest["census"]["doctypes"]:
                expected = manifest["census"]["counts"].get(doctype)
                if expected is None:
                    continue
                table = "tab" + doctype
                actual = int(query_value(credentials, f"SELECT COUNT(*) FROM `{table}`",
                                         database=database))
                counts[doctype] = actual
                if actual != expected:
                    raise LifecycleError(
                        "backup.verify_failed",
                        f"{doctype}: backup holds {expected} records but restored {actual}")
        finally:
            _run(admin + ["--execute", f"DROP DATABASE IF EXISTS `{database}`"], timeout=600,
                 error_code="backup.cleanup_failed")
    verification = {
        "verified": True,
        "scratch_schema": database,
        "restored_counts": counts,
        "verified_utc": utc_now(),
    }
    record = path / "verification.json"
    record.write_text(json.dumps(verification, indent=2) + "\n", encoding="utf-8")
    return verification


def restore_command(run_id: str) -> dict:
    """Restore a verified snapshot (rollback authority after a failed migration)."""
    path = _backup_dir(run_id)
    manifest = verify_backup(path, scratch="th_rollback_check")
    credentials = database_credentials()
    database = credentials["database"]
    site_root = site_dir()
    log(f"restoring {database} from backup {run_id}")
    with tempfile.TemporaryDirectory(prefix="th-restore-") as folder:
        options = _option_file(Path(folder), credentials)
        admin = _mysql_base(credentials, options)
        _run(admin + ["--execute", f"DROP DATABASE IF EXISTS `{database}`"], timeout=600,
             error_code="restore.drop_failed")
        _run(admin + ["--execute",
                      f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"],
             timeout=600, error_code="restore.create_failed")
        with gzip.open(path / str(manifest["database"]["file"]), "rb") as stream:
            _run(admin + [f"--database={database}"], stdin=stream, timeout=7200,
                 error_code="restore.load_failed")
        # Site files are restored over the current tree; the backup holds the
        # pre-upgrade site_config.json (activation flags) and every upload.
        with tarfile.open(path / str(manifest["files"]["file"]), "r:gz") as tar:
            tar.extractall(site_root, filter="data")
    counts = {}
    for doctype, expected in manifest["census"]["counts"].items():
        if expected is None:
            continue
        counts[doctype] = int(query_value(credentials, f"SELECT COUNT(*) FROM `tab{doctype}`"))
        if counts[doctype] != expected:
            raise LifecycleError("restore.count_mismatch",
                                 f"{doctype}: restored {counts[doctype]} of {expected} records")
    return {"status": "restored", "run_id": run_id, "counts": counts,
            "restored_utc": utc_now()}


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

def _bench(*arguments: str, timeout: int = 7200) -> str:
    log("bench " + " ".join(arguments))
    result = _run([str(BENCH), *arguments], timeout=timeout, error_code="migrate.bench_failed")
    return (result.stdout or b"").decode("utf-8", "replace")


def list_apps() -> list[str]:
    output = _bench("--site", SITE, "list-apps", "--format", "json", timeout=600)
    try:
        value = json.loads(output.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise LifecycleError("migrate.apps_unreadable", "the installed application list is unreadable") from None
    if isinstance(value, dict) and set(value) == {SITE}:
        value = value[SITE]
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise LifecycleError("migrate.apps_unreadable", "the installed application list is malformed")
    return sorted(value)


def migrate_command(run_id: str) -> dict:
    """Migrate the live site after an independently verified backup exists."""
    path = _backup_dir(run_id)
    if not (path / "verification.json").is_file():
        raise LifecycleError("migrate.backup_unverified", "the upgrade backup was never verified")
    before = census()
    apps_before = list_apps()
    # Native migration.  Idempotent replay proves the chain is stable.
    _bench("--site", SITE, "migrate")
    _bench("--site", SITE, "migrate")
    # Restore the provider-compiled browser assets after the schema change.
    try:
        sys.path.insert(0, "/product")
        from bootstrap import ensure_web_assets  # type: ignore

        ensure_web_assets()
    except Exception as error:  # assets are rebuildable; never hide the failure
        raise LifecycleError("migrate.assets_failed", type(error).__name__,
                             exit_code=EXIT_FAILED_WITH_BACKUP) from None
    after = census()
    apps_after = list_apps()
    problems = compare_census(before, after)
    lost = [name for name in apps_before if name not in apps_after]
    if lost:
        problems.append("missing applications: " + ",".join(lost))
    report = {
        "status": "migrated",
        "run_id": run_id,
        "target_version": os.environ.get("TOEFL_HOUSE_RELEASE_VERSION", "unknown"),
        "source_revision": os.environ.get("TOEFL_HOUSE_SOURCE_REVISION", "unknown"),
        "apps_before": apps_before,
        "apps_after": apps_after,
        "census_before": before,
        "census_after": after,
        "problems": problems,
        "migrated_utc": utc_now(),
    }
    (path / "migration.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if problems:
        raise LifecycleError("migrate.records_lost", "; ".join(problems)[:400],
                             exit_code=EXIT_FAILED_WITH_BACKUP)
    return report


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------

def health_command() -> dict:
    config = site_config()
    credentials = database_credentials()
    database_name = query_value(credentials, "SELECT DATABASE()")
    tables = len(installed_doctypes(credentials))
    users = int(query_value(credentials, "SELECT COUNT(*) FROM `tabUser` WHERE enabled = 1"))
    mode = "REFUSED"
    try:
        output = _bench("--site", SITE, "execute", "toefl_house.security.site_mode", timeout=600)
        for line in output.splitlines():
            if line.strip() in ("PRODUCTION", "REFUSED", "TRIAL"):
                mode = line.strip()
    except LifecycleError:
        mode = "UNKNOWN"
    return {
        "status": "healthy",
        "site": SITE,
        "database": database_name,
        "tables": tables,
        "enabled_users": users,
        "site_mode": mode,
        "site_config_present": (site_dir() / "site_config.json").is_file(),
        "db_name": config["db_name"],
        "checked_utc": utc_now(),
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TOEFL House ERP upgrade lifecycle")
    sub = parser.add_subparsers(dest="command", required=True)
    backup_parser = sub.add_parser("backup")
    backup_parser.add_argument("--run-id", default=None)
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--run-id", required=True)
    migrate_parser = sub.add_parser("migrate")
    migrate_parser.add_argument("--run-id", required=True)
    restore_parser = sub.add_parser("restore")
    restore_parser.add_argument("--run-id", required=True)
    sub.add_parser("census")
    sub.add_parser("health")
    arguments = parser.parse_args(argv)
    try:
        # The prototype has not passed the established encrypted backup and
        # rollback contract. No production container may invoke its mutating
        # commands accidentally. This marker is a test-scope guard, not a
        # replacement for real authorization or a security boundary.
        if arguments.command in ("backup", "verify", "migrate", "restore"):
            if os.environ.get("TH_SYNTHETIC_LIFECYCLE") != "1":
                raise LifecycleError("lifecycle.experimental",
                                     "experimental lifecycle mutations are disabled outside disposable rehearsal")
        if arguments.command == "backup":
            result = backup_command(arguments.run_id)
        elif arguments.command == "verify":
            result = {"status": "verified", "run_id": arguments.run_id,
                      "verification": verify_backup(_backup_dir(arguments.run_id))}
        elif arguments.command == "migrate":
            result = migrate_command(arguments.run_id)
        elif arguments.command == "restore":
            result = restore_command(arguments.run_id)
        elif arguments.command == "census":
            result = census()
        else:
            result = health_command()
    except LifecycleError as error:
        log(f"refused {error.code}: {error.detail}")
        emit({"status": "refused", "ok": False, "code": error.code,
              "detail": error.detail, "command": arguments.command})
        return error.exit_code
    except Exception as error:  # never leak a traceback into a customer log
        log(f"failed {type(error).__name__}")
        emit({"status": "failed", "ok": False, "code": "lifecycle.unexpected",
              "detail": type(error).__name__, "command": arguments.command})
        return EXIT_RECOVERY_REQUIRED
    emit(result)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
