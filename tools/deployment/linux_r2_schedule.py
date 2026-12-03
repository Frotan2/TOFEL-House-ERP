#!/usr/bin/env python3
"""Prepare optional R2 replication units without enabling or provisioning R2.

Only copy the same portable backup. Installation of units is distinct from
activation and never contacts Cloudflare. Root review/enable after a synthetic
end-to-end test and explicit billing approval is required.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

from linux_r2_backup import ROOT, private_root_path, settings
from portable_backup import require, sync_directory

SERVICE = "toefl-house-erp-r2.service"
TIMER = "toefl-house-erp-r2.timer"
UNIT_DIR = Path("/etc/systemd/system")
SAFE = re.compile(r"/[A-Za-z0-9._/-]+\Z")
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")


def safe_path(value):
    value = str(value)
    require(bool(SAFE.fullmatch(value)) and os.path.normpath(value) == value
            and not value.endswith("/"), "Absolute unambiguous unit path required")
    return value


def units(*, python, runner, config, folder, schedule):
    python, runner, config, folder = map(safe_path, (python, runner, config, folder))
    require(isinstance(schedule, str) and CLOCK.fullmatch(schedule),
            "Invalid Kabul schedule time")
    service = (
        "[Unit]\n"
        "Description=TOEFL House ERP encrypted off-site backup replication\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        f"RequiresMountsFor={folder}\n"
        "StartLimitIntervalSec=86400\n"
        "StartLimitBurst=3\n"
        "[Service]\n"
        "Type=oneshot\n"
        "UMask=0077\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "ProtectSystem=strict\n"
        "ProtectHome=read-only\n"
        "ReadWritePaths=/run\n"
        "Nice=15\n"
        "IOSchedulingClass=idle\n"
        "TimeoutStartSec=21600\n"
        "Restart=on-failure\n"
        "RestartSec=7200\n"
        f"ExecStart={python} -B -I {runner} --config {config} --backup-directory {folder}\n"
    )
    # Isolated Python does not add the script directory to sys.path. Use
    # a trusted script-directory import path via ordinary execution instead;
    # Python environment variables and user site packages are still ignored.
    service = service.replace(" -B -I ", " -B -E -s ")
    timer = (
        "[Unit]\n"
        "Description=Daily optional encrypted R2 replication\n"
        "[Timer]\n"
        f"OnCalendar=*-*-* {schedule}:00 Asia/Kabul\n"
        "Persistent=true\n"
        "AccuracySec=5min\n"
        f"Unit={SERVICE}\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return {SERVICE: service, TIMER: timer}


def trusted_executable(path):
    # Ubuntu and venv Python executables may be symlinks. Validate their
    # resolved targets as well as every lexical ancestor.
    path = Path(safe_path(path))
    for candidate in (path, path.resolve(strict=True)):
        for part in (candidate, *candidate.parents):
            st = part.stat()
            require(st.st_uid == 0 and not st.st_mode & 0o022,
                    "Executable path is not root-controlled")
    require(path.is_file() and os.access(path, os.X_OK), "Python executable unavailable")


def install_units(contents, directory):
    directory = Path(directory)
    # Refuse conflicts before writing either unit; never replace an
    # existing unit or follow symlinks.
    require(directory.is_dir() and not directory.is_symlink(), "Unit directory unavailable")
    for name, value in contents.items():
        require(name in {SERVICE, TIMER}, "Unexpected unit name")
        path = directory / name
        if path.exists() or path.is_symlink():
            require(not path.is_symlink() and stat.S_ISREG(path.lstat().st_mode)
                    and path.read_text(encoding="utf-8") == value,
                    "Existing unit differs; no overwrite")
    for name, value in contents.items():
        path = directory / name
        if path.exists():
            continue
        fd, temporary = tempfile.mkstemp(prefix=".th-r2-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o644)
                handle.write(value)
                handle.flush()
                os.fsync(handle.fileno())
            os.link(temporary, path, follow_symlinks=False)
        finally:
            os.unlink(temporary)
    sync_directory(directory)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--backup-directory", required=True, type=Path)
    parser.add_argument("--schedule", required=True, help="Daily HH:MM Asia/Kabul")
    parser.add_argument("--install-disabled", action="store_true")
    args = parser.parse_args(argv)
    try:
        runner = ROOT / "tools/deployment/linux_r2_backup.py"
        contents = units(python=args.python, runner=runner, config=args.config,
                         folder=args.backup_directory, schedule=args.schedule)
        if not args.install_disabled:
            print(json.dumps(contents, indent=2))
            return 0
        require(os.geteuid() == 0 and sys.platform == "linux", "Authorized Linux root required")
        trusted_executable(args.python)
        settings(args.config)
        private_root_path(args.backup_directory)
        # Never enable or start a timer implicitly, including one that
        # already exists and would become active after daemon-reload.
        check = subprocess.run(["/usr/bin/systemctl", "is-enabled", TIMER],
                               capture_output=True, text=True, timeout=15)
        require(check.stdout.strip() in {"disabled", "not-found", ""},
                "Existing enabled timer requires explicit review")
        check = subprocess.run(["/usr/bin/systemctl", "is-active", TIMER],
                               capture_output=True, text=True, timeout=15)
        require(check.stdout.strip() in {"inactive", "unknown", ""},
                "Existing active timer requires explicit review")
        install_units(contents, UNIT_DIR)
        subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, timeout=30)
        print("R2 units installed but disabled. No cloud request performed.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("R2 schedule preparation refused or incomplete; no activation attempted.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
