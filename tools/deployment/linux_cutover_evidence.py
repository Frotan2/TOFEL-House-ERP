#!/usr/bin/env python3
"""Read-only local observations for a single-authority migration.

An observation is NOT a distributed lock or cutover approval. No service,
tunnel, database, or activation settings are changed.
"""
import argparse
from datetime import datetime, timezone
import json
import re
import subprocess
import sys

from linux_host import PROJECT, assert_local_engine, docker, require

SERVICES = ("bootstrap", "web", "worker", "scheduler", "socketio", "db",
            "redis-queue", "redis-cache")
APPLICATION = {"bootstrap", "web", "worker", "scheduler", "socketio"}
EXPECTED_PORTS = {"web": {"8000/tcp": [("127.0.0.1", "8000")]},
                  "socketio": {"9000/tcp": [("127.0.0.1", "9000")]}}
IMAGE = re.compile(r"sha256:[a-f0-9]{64}\Z")


def read_container(name):
    # Only narrow templates; never return env, mounts, labels, or raw logs.
    output = docker("inspect", "--type", "container", "--format",
                    '{{json .State.Status}} {{json .Image}} {{json .HostConfig.RestartPolicy.Name}} {{json .HostConfig.NetworkMode}} {{json .HostConfig.PortBindings}}',
                    name)
    decoder = json.JSONDecoder()
    values = []
    while output.strip():
        value, length = decoder.raw_decode(output.lstrip())
        values.append(value)
        output = output.lstrip()[length:]
    require(len(values) == 5, "Unexpected container observation")
    state, image, restart, network, ports = values
    require(isinstance(state, str) and isinstance(image, str)
            and isinstance(restart, str) and isinstance(network, str),
            "Invalid container observation")
    return {"state": state, "image": image, "restart": restart,
            "network": network, "ports": ports or {}}


def port_bindings_valid(service, item):
    if item["network"] == "host" or item["network"].startswith("container:"):
        return False
    ports = item["ports"]
    if not isinstance(ports, dict):
        return False
    actual = {}
    for port, bindings in ports.items():
        if not bindings:
            continue
        actual[port] = sorted((b["HostIp"], b["HostPort"]) for b in bindings)
    return actual == EXPECTED_PORTS.get(service, {})


def assess(observed, expected_image, role):
    require(bool(IMAGE.fullmatch(expected_image)), "Verified image ID required")
    require(role in ("source-stopped", "destination-trial"), "Unknown role")
    problems = []
    for service in SERVICES:
        item = observed.get(service)
        if item is None:
            problems.append(service + ": missing")
            continue
        if service in APPLICATION and item["image"] != expected_image:
            problems.append(service + ": image mismatch")
        if not port_bindings_valid(service, item):
            problems.append(service + ": unexpected network exposure")
        if role == "source-stopped" and item["state"] != "exited":
            problems.append(service + ": not stopped")
        if role == "source-stopped" and item["restart"] != "no":
            problems.append(service + ": restart policy still permits restart")
        if role == "destination-trial":
            expected_state = "exited" if service == "bootstrap" else "running"
            if item["state"] != expected_state:
                problems.append(service + ": unexpected state")
    extras = sorted(set(observed) - set(SERVICES))
    if extras:
        problems.append("Unrecognized ERP containers present")
    return {"status": "LOCAL CHECKS PASS" if not problems else "LOCAL CHECKS BLOCKED",
            "role": role, "problems": problems,
            "observed_utc": datetime.now(timezone.utc).isoformat(),
            "expected_application_image": expected_image,
            "source_fencing": "REQUIRES INDEPENDENT VERIFICATION",
            "destination_site_mode": "REQUIRES INDEPENDENT VERIFICATION",
            "tunnel_and_access": "REQUIRES INDEPENDENT VERIFICATION",
            "restore_and_financial_reconciliation": "REQUIRES INDEPENDENT VERIFICATION",
            "production_authorization": "REJECT"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True,
                        choices=("source-stopped", "destination-trial"))
    parser.add_argument("--image-id", required=True)
    args = parser.parse_args()
    try:
        assert_local_engine(trial_capacity=False)
        names = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        observed = {}
        for name in names:
            if name.startswith(PROJECT + "-"):
                observed[name[len(PROJECT) + 1:]] = read_container(name)
            elif name.startswith(PROJECT + "_"):
                observed["unrecognized"] = {}
        report = assess(observed, args.image_id, args.role)
        print(json.dumps(report, indent=2))
        return 0 if report["status"] == "LOCAL CHECKS PASS" else 2
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Local observation refused. No cutover performed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
