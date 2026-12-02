#!/usr/bin/env python3
"""Read-only Linux backup schedule preparation; no backup or activation."""
import argparse
from datetime import datetime, timedelta
import json
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from linux_host import assert_local_engine, compose, require

SITE = "toeflhouse.localhost"
KABUL = ZoneInfo("Asia/Kabul")
HEX = re.compile(r"[0-9a-f]{64}\Z")
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")
BEHAVIORS = {"Preserve all valid backup sets",
             "Delete valid older sets beyond keep count"}


def current_policy():
    output = compose("exec", "-T", "web", "/build/tools/bin/bench",
                     "--site", SITE, "execute",
                     "toefl_house.operations.owner_configuration.current_backup_policy")
    lines = [line.strip() for line in output.splitlines()
             if line.strip().startswith("{")]
    require(len(lines) == 1, "Expected exactly one policy record")
    return json.loads(lines[0])


def schedule_plan(policy, now):
    require(isinstance(policy, dict), "Invalid policy record")
    require(now.tzinfo is not None and now.utcoffset() is not None,
            "An aware observation time is required")
    if policy.get("configured") is not True:
        return {"status": "BLOCKED", "reason": "Owner backup policy is off or incomplete",
                "timer_installation": "NOT AUTHORIZED",
                "native_backup_execution": "NOT AUTHORIZED"}
    require(policy.get("status") == "CONFIGURED", "Conflicting policy state")
    schedule = policy["schedule_time"]
    versions = policy["retention_versions"]
    behavior = policy["retention_behavior"]
    require(isinstance(schedule, str) and CLOCK.fullmatch(schedule),
            "Invalid Owner schedule")
    require(type(versions) is int and 2 <= versions <= 10000,
            "Invalid Owner retention count")
    require(behavior in BEHAVIORS, "Invalid Owner retention behavior")
    for key in ("policy_hash", "recovery_key_sha256"):
        require(isinstance(policy.get(key), str) and HEX.fullmatch(policy[key]),
                "Missing policy or recovery identity")
    local = now.astimezone(KABUL)
    hour, minute = map(int, schedule.split(":"))
    next_run = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if next_run <= local:
        next_run += timedelta(days=1)
    return {"status": "PLAN ONLY - PLATFORM ACCEPTANCE REQUIRED",
            "policy_hash": policy["policy_hash"],
            "recovery_key_sha256": policy["recovery_key_sha256"],
            "timezone": "Asia/Kabul", "schedule_time": schedule,
            "next_kabul": next_run.isoformat(),
            "systemd_on_calendar_candidate": "*-*-* " + schedule + ":00 Asia/Kabul",
            "retention_versions": versions, "retention_behavior": behavior,
            "retention_execution": "DISABLED",
            "timer_installation": "NOT AUTHORIZED",
            "native_backup_execution": "NOT AUTHORIZED"}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        assert_local_engine(trial_capacity=False)
        result = schedule_plan(current_policy(), datetime.now(KABUL))
        print(json.dumps(result, indent=2))
        return 0 if result["status"].startswith("PLAN ONLY") else 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Backup schedule planning refused. No site or timer changed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
