#!/usr/bin/env python3
"""Clean upstream-only Bench installation on a disposable hosted runner.

No product app, schema modification, gateway or production configuration. Executes
supported upstream commands; records failures and stops rather than patching core.
Only sanitized text/JSON evidence is uploaded, never site config, files or backups.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import shutil
import socket as _socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
PYTHON_CONSTRAINTS = ROOT / "tools" / "foundation" / "python-constraints.txt"
EXPORT_BRANCH = "product-export"
# Imported, not re-implemented, so the hosted harness and the local regression
# tests exercise exactly the same fail-closed restore logic.
from runtime_encryption_key import restore_key_into_config


_HRMS_EDITOR_STAGE_FAILURE = re.compile(
    r"HRMS-EDITOR-STAGE-FAILED ([a-z-]{1,40}) ([A-Za-z]{1,40})")


_DESK_RENDER_STAGE_FAILURE = re.compile(
    r"^DESK-RENDER-STAGE-FAILED ([a-z-]{1,40}) ([A-Za-z]{1,40})(?: ([A-Za-z0-9 .,:'()=_/-]{0,120}))?\s*$",
    re.MULTILINE)


def desk_render_stage_annotation(output: str) -> str | None:
    """Name the Desk render check stage that failed, from the one stage line only.

    The Desk harness prints a single DESK-RENDER-STAGE-FAILED line with the check name, error class and
    a fixed-text message. No page content is printed, and the line is the only diagnostic that reaches
    the check annotations from this environment.
    """
    matches = list(_DESK_RENDER_STAGE_FAILURE.finditer(output or ""))
    if not matches:
        return None
    stage, error, detail = matches[-1].group(1), matches[-1].group(2), (matches[-1].group(3) or "").strip()
    text = f"desk render check failed at stage {stage} ({error}{': ' + detail if detail else ''})"
    return "::error file=tools/foundation/desk_render_check.mjs::" + text


def hrms_editor_stage_annotation(output: str) -> str | None:
    """Name the built-HRMS-editor check stage that failed, never page content.

    The harness prints one stage line on failure. Its full output is only in a
    retained artifact, which hosted runs cannot download, so this line is the
    sole diagnostic that reaches the check annotations.
    """
    matches = list(_HRMS_EDITOR_STAGE_FAILURE.finditer(output or ""))
    if not matches:
        return None
    stage, error = matches[-1].group(1), matches[-1].group(2)
    return ("::error file=tools/foundation/hrms_editor_security.mjs::"
            f"built HRMS editor check failed at stage {stage} ({error})")


_SAFE_NATIVE_SITE_FAILURE = re.compile(
    r"Native Frappe site creation failed: secure native site creation failed"
    r"(?: \(exit [0-9]{1,4}\))?"
    r"(?:; exception type: [A-Za-z_][A-Za-z0-9_]{0,127})?"
    r"(?:; OS error code: (?:0|[1-9][0-9]{0,4}))?"
    r"(?:; frames: [A-Za-z0-9_<>.-]{1,128}:[1-9][0-9]{0,5}"
    r"(?:,[A-Za-z0-9_<>.-]{1,128}:[1-9][0-9]{0,5}){0,5})?"
    r"; sensitive diagnostics were withheld\Z")


def safe_native_site_failure_detail(output: str) -> str | None:
    """Retain one adapter-generated, message-free native failure summary."""
    matches = [line.strip() for line in (output or "").splitlines()
               if _SAFE_NATIVE_SITE_FAILURE.fullmatch(line.strip())]
    return matches[0] if len(matches) == 1 else None


_RESTORE_COMPONENT = r"(?:[A-Za-z0-9][A-Za-z0-9._+-]{0,200}|<path-withheld>|<root>)"
_RESTORE_FRAME = r"[A-Za-z0-9_<>.-]{1,128}:[1-9][0-9]{0,5}"
_SAFE_NATIVE_RESTORE_FAILURE = re.compile(
    r"Native Frappe restore failed; exception type: [A-Za-z_][A-Za-z0-9_]{0,63}"
    r"(?:; reported exception type: [A-Za-z_][A-Za-z0-9_]{0,63})?"
    r"(?:; OS error code: (?:0|[1-9][0-9]{0,4}))?"
    r"(?:; GPG diagnostic category: [a-z][a-z0-9-]{0,63})?"
    rf"(?:; frames: {_RESTORE_FRAME}(?:,{_RESTORE_FRAME}){{0,5}})?"
    rf"(?:; reported frames: {_RESTORE_FRAME}(?:,{_RESTORE_FRAME}){{0,5}})?"
    r"(?:; reported CWD: (?:site-data|bench|bench-parent|other|unknown))?"
    rf"(?:; reported path: (?:restore-temp|site-data|bench|bench-parent|system-bin|relative):"
    rf"{_RESTORE_COMPONENT}(?:/{_RESTORE_COMPONENT}){{0,15}})?"
    rf"(?:; reported parent: (?:restore-temp|site-data|bench|bench-parent|system-bin):"
    rf"{_RESTORE_COMPONENT}(?:/{_RESTORE_COMPONENT}){{0,15}} "
    r"\((?:directory|missing|not-directory|unknown)\))?"
    r"; Sensitive diagnostics were withheld\. Leave the application writers stopped "
    r"and inspect logs through the approved secure procedure\.\Z")


def safe_native_restore_failure_detail(output: str) -> str | None:
    """Retain one adapter-generated restore summary with no raw exception text."""
    matches = [line.strip() for line in (output or "").splitlines()
               if _SAFE_NATIVE_RESTORE_FAILURE.fullmatch(line.strip())]
    return matches[0] if len(matches) == 1 else None


def hosted_failure_annotations(failure: str, last_failed_check: str | None = None,
                               safe_site_detail: str | None = None,
                               safe_restore_detail: str | None = None) -> list[str]:
    """Single-line ``::error::`` commands for GitHub check annotations.

    Job logs and artifact zips EOF from this environment. Annotations are the
    only diagnostic that survives. Multi-line tails are collapsed: a library
    warning dump as an annotation is how the previous blind spot started.
    Only exact, validated, message-free native site-creation or restore
    summaries are eligible as supplemental detail.
    """
    lines: list[str] = []
    if last_failed_check:
        lines.append(
            "::error file=tools/foundation/runtime_install.py::"
            f"last failed check: {last_failed_check}")
    text = " ".join((failure or "runtime_install failed without a recorded exception").split())
    if len(text) > 700:
        text = text[:697] + "..."
    lines.append(f"::error file=tools/foundation/runtime_install.py::{text}")
    if safe_site_detail and _SAFE_NATIVE_SITE_FAILURE.fullmatch(safe_site_detail):
        lines.append(
            "::error file=tools/foundation/runtime_install.py::native site diagnostic: "
            + safe_site_detail)
    if (safe_restore_detail
            and _SAFE_NATIVE_RESTORE_FAILURE.fullmatch(safe_restore_detail)):
        lines.append(
            "::error file=tools/foundation/runtime_install.py::native restore diagnostic: "
            + safe_restore_detail)
    return lines


ANNOTATION_TEXT_LIMIT = 700
ANNOTATION_MAX_LINES = 9  # GitHub keeps at most 10 warning annotations per step


def _advisory_id(finding: dict) -> str:
    """Prefer a public GHSA/CVE/PYSEC identifier; never invent one."""
    candidates = [finding.get("id")] + list(finding.get("aliases") or [])
    url = finding.get("url") or ""
    if "/advisories/" in url:
        candidates.insert(0, url.rstrip("/").rsplit("/", 1)[-1])
    for prefix in ("GHSA-", "CVE-", "PYSEC-"):
        for value in candidates:
            if isinstance(value, str) and value.startswith(prefix):
                return value
    first = candidates[0]
    return str(first) if first not in (None, "") else "unidentified"


def advisory_group_entries(stack_audit: dict | None, frontend_audit: dict | None) -> tuple[int, list[str]]:
    """Every advisory group, unbounded: (total matches, ``label name ids`` entries).

    The annotation writer below is capped by GitHub's annotation budget and says so
    (``+N packages not shown``). This list is the complete set, for the job summary.
    """
    rank = {"critical": 0, "high": 1, "moderate": 2, "medium": 2, "low": 3}
    groups: dict[tuple[str, str], set[tuple[int, str]]] = {}

    def add(key, finding):
        severity = str(finding.get("severity") or "?").lower()
        groups.setdefault(key, set()).add(
            (rank.get(severity, 4), f"{_advisory_id(finding)}({severity})"))

    stack_audit = stack_audit or {}
    for finding in ((stack_audit.get("python") or {}).get("osv") or {}).get("findings") or []:
        add(("0py", f"{finding.get('package')}@{finding.get('version')}"), finding)
    npm_names = set()
    for finding in (stack_audit.get("node") or {}).get("finding_summary") or []:
        npm_names.add(finding.get("package"))
        versions = ",".join(finding.get("installed_versions") or []) or "?"
        add(("1npm", f"{finding.get('package')}@{versions}"), finding)
    for package, matches in sorted(((frontend_audit or {}).get("advisories") or {}).items()):
        if package in npm_names:
            continue  # already named by the full-stack audit
        for finding in matches if isinstance(matches, list) else []:
            if isinstance(finding, dict):
                add(("2fe", package), finding)
    total = sum(len(ids) for ids in groups.values())

    def order(item):
        (kind, name), ids = item
        return (kind, min(r for r, _ in ids), name)

    entries = []
    for (kind, name), ids in sorted(groups.items(), key=order):
        label = {"0py": "py", "1npm": "npm", "2fe": "fe"}[kind]
        entries.append(f"{label}:{name} " + ",".join(i for _, i in sorted(ids)))
    return total, entries


def advisory_finding_annotations(stack_audit: dict | None, frontend_audit: dict | None) -> list[str]:
    """Compact ``::warning::`` lines naming every advisory match by public id.

    Job logs and artifacts EOF from the recording environment, so SEC-DEPS-01
    stayed unreadable (roadmap security slice (a)). Annotations survive; this
    packs "package@version id(severity)" entries into at most
    ANNOTATION_MAX_LINES single-line annotations, sorted and de-duplicated.
    Identifiers come only from scanner output. Truncation is stated, never
    silent. Matches are advisory-version matches, not exploit proof.
    """
    total, entries = advisory_group_entries(stack_audit, frontend_audit)
    if not entries:
        return []
    header = f"advisory matches={total} in {len(entries)} packages: "
    lines: list[str] = []
    current = header
    used = 0
    for entry in entries:
        piece = entry if current == header else "; " + entry
        if len(current) + len(piece) > ANNOTATION_TEXT_LIMIT:
            lines.append(current)
            if len(lines) == ANNOTATION_MAX_LINES:
                break
            current = "advisory matches (cont.): " + entry
        else:
            current += piece
        used += 1
    else:
        lines.append(current)
    if used < len(entries):
        lines[-1] = lines[-1][:ANNOTATION_TEXT_LIMIT - 40] + f" ... +{len(entries) - used} packages not shown"
    return ["::warning file=tools/foundation/runtime_install.py::" + line for line in lines]


def advisory_summary_markdown(stack_audit: dict | None, frontend_audit: dict | None) -> str:
    """Markdown for the GitHub job summary: every advisory group, no annotation budget.

    Annotations keep nine lines of ~700 characters, so on a large advisory set they
    end in ``+N packages not shown``. A job summary has no such cap and the owner can
    read it in the run UI when annotation text is cut off. Empty when there are no matches.
    """
    total, entries = advisory_group_entries(stack_audit, frontend_audit)
    if not entries:
        return ""
    lines = [
        "### Advisory matches (complete list)",
        "",
        f"{total} advisory matches in {len(entries)} package groups. Matches are advisory-version matches, not exploit proof.",
        "",
    ]
    lines.extend(f"- `{entry}`" for entry in entries)
    return "\n".join(lines) + "\n"


def write_advisory_step_summary(stack_audit: dict | None, frontend_audit: dict | None) -> None:
    """Append the full advisory list to ``$GITHUB_STEP_SUMMARY`` when running in Actions."""
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if not target:
        return
    text = advisory_summary_markdown(stack_audit, frontend_audit)
    if text:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text)


def untriaged_advisory_annotations(stack_audit: dict | None) -> list[str]:
    """``::error::`` lines naming the untriaged findings only.

    The match warnings above are truncated by the annotation budget, and job
    logs/artifacts EOF from the recording environment, so the actionable set
    of a SEC-DEPS-01 regression must be readable from annotations alone. The
    audit report already carries the triage verdict per finding; this is that
    verdict, compact (package id pairs only), empty on a green run.
    """
    items = []
    triage = (stack_audit or {}).get("triage") or {}
    for finding in (triage.get("python") or {}).get("untriaged") or []:
        items.append(f"py:{finding.get('package')}@{finding.get('version')} {finding.get('id')}")
    for finding in (triage.get("node") or {}).get("untriaged") or []:
        items.append(f"npm:{finding.get('package')} {finding.get('id')}")
    if not items:
        return []
    lines: list[str] = []
    current = f"STACK-ADVISORY-UNTRIAGED (matches={len(items)}; full set): "
    prefix = "STACK-ADVISORY-UNTRIAGED (cont.): "
    for item in items:
        # A failed security gate cannot omit the tail of the actionable set.
        # These are public package names and advisory IDs only, never site data.
        if len(prefix) + len(item) > ANNOTATION_TEXT_LIMIT:
            raise ValueError("Advisory package/id pair exceeds annotation limit")
        piece = item if current.endswith("full set): ") or current == prefix else "," + item
        if len(current) + len(piece) > ANNOTATION_TEXT_LIMIT:
            lines.append(current)
            current = prefix + item
        else:
            current += piece
    lines.append(current)
    return ["::error file=tools/foundation/runtime_install.py::" + line for line in lines]


def build_proxy_conf(lab, bench_dir):
    """Generate the lab reverse-proxy configuration.

    The 9000 server is the public Socket.IO edge. Frappe's realtime server
    derives every callback URL it makes back into the site from the socket
    Origin header (frappe realtime/utils.js get_url), so this proxy must
    forward an Origin that actually resolves to the desk edge. This lab
    serves that edge on 127.0.0.1:8080 rather than the default port, so the
    port is pinned explicitly; a bare "$scheme://$http_host" would resolve
    to http://<site>:80, where nothing listens, and every authenticated
    socket would be rejected as Unauthorized.

    No part of the routing decision is taken from the client: $host is
    portless, $foundation_site has already returned 444 for unknown hosts,
    and X-Frappe-Site-Name is derived from that map.
    """
    lab_path = Path(lab).as_posix()
    bench_path = Path(bench_dir).as_posix()
    return f"""pid {lab_path}/nginx.pid;
error_log {lab_path}/nginx-error.log;
events {{ worker_connections 128; }}
http {{
 include /etc/nginx/mime.types;
 access_log off;
 client_body_temp_path {lab_path}/nginx-body;
 proxy_temp_path {lab_path}/nginx-proxy;
 # SEC-DEPS-01: tight header / body limits drop the ws 8.11 header-count
 # crash (GHSA-3h5v-q93c-6h6q) and oversize requests at the proxy before
 # they reach node. These mirror the pinned bench template defaults.
 client_header_buffer_size 1k;
 large_client_header_buffers 4 4k;
 client_max_body_size 1m;
 client_body_buffer_size 16k;
 map $host $foundation_site {{ default ''; foundation.localhost foundation.localhost; restore.localhost restore.localhost; restore-recovery.localhost restore-recovery.localhost; }}
 server {{
  listen 127.0.0.1:8080;
  if ($foundation_site = '') {{ return 444; }}
  location /assets/ {{ alias {bench_path}/sites/assets/; }}
  location / {{
   proxy_set_header Host $http_host;
   proxy_set_header X-Frappe-Site-Name $foundation_site;
   proxy_pass http://127.0.0.1:8000;
  }}
 }}
  server {{
  listen 127.0.0.1:9000;
  if ($foundation_site = '') {{ return 444; }}
  # Reject only the octet-stream POST payload that triggers engine.io
  # GHSA-r635-g3xr-vw7x (connection hold on invalid binary polling POST).
  # Ordinary polling GET/POST and WebSocket upgrades pass through (socket.io
  # defaults to [polling, websocket]); only the crafted binary POST that
  # engine.io hangs on is refused. The combination $rt_bad=11 means: this is
  # a POST (1), NOT an Upgrade: websocket (stays 1), AND the request body
  # was declared application/octet-stream (1 concatenated -> "11").
  set $rt_bad 0;
  if ($request_method = POST) {{ set $rt_bad 1; }}
  if ($http_upgrade = "websocket") {{ set $rt_bad 0; }}
  if ($content_type = "application/octet-stream") {{ set $rt_bad "${{rt_bad}}1"; }}
  if ($rt_bad = 11) {{ return 400; }}
  location /socket.io {{
   proxy_http_version 1.1;
   proxy_set_header Upgrade $http_upgrade;
   proxy_set_header Connection "upgrade";
   proxy_set_header X-Frappe-Site-Name $foundation_site;
   # The realtime server builds every callback URL it makes back to the site
   # from the Origin header (frappe realtime/utils.js get_url). This lab
   # serves the desk edge on 127.0.0.1:8080 rather than the default port, so
   # a bare "$scheme://$http_host" Origin resolves to
   # http://foundation.localhost:80 which nothing listens on; every
   # frappe_request (get_user_info, has_permission, our authorize) then
   # fails and the socket is rejected as Unauthorized. Pin the edge port
   # here so the callback reaches the same host-whitelisted 8080 server.
   # The value is derived entirely from server state ($host is portless and
   # $foundation_site already rejected unknown hosts), never from the
   # client, so this does not widen the routing trust boundary.
   proxy_set_header Origin $scheme://$host:8080;
   proxy_set_header Host $host;
   proxy_read_timeout 300;
   proxy_buffering off;
   proxy_pass http://127.0.0.1:19000;
  }}
 }}
}}"""


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run only in an ephemeral GitHub Actions runner")
    evidence = ROOT / ".foundation/runtime-evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    lab = Path(os.environ["RUNNER_TEMP"]) / "foundation-runtime"
    lab.mkdir(mode=0o700)
    bench_dir = lab / "bench"
    source_dir = lab / "sources"
    source_dir.mkdir()
    py = Path(os.environ["RUNNER_TEMP"]) / "foundation-runner-probe/python/bin/python3"
    matrix = json.loads((ROOT / "docs/engineering/foundation-version-matrix.json").read_text())
    components = {c["name"]: c for c in matrix["components"]}
    report = {"scope": "Pinned foundation and enumerated security/recovery checks; not full Phase 2 acceptance", "profile": "hardened",
              "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
              "commit": os.environ["GITHUB_SHA"], "ref": os.environ["GITHUB_REF"],
              "runner_image": os.environ.get("ImageOS"), "runner_image_version": os.environ.get("ImageVersion"),
              "status": "running", "checks": [], "phase2_gate_passed": False, "security_gate_passed": False,
              "product_implementation_authorized": False, "created_sites": [], "installed_apps": []}
    passwords = [secrets.token_urlsafe(32) for _ in range(8)]
    for value in passwords:
        print(f"::add-mask::{value}", flush=True)
    root_password, admin_password, db_password, test_password, restore_password, recovery_password, upstream_password, upgrade_password = passwords
    secret_file = lab / "db-password"
    secret_file.write_text(root_password)
    secret_file.chmod(0o600)
    processes = []
    env = dict(os.environ, UV_PYTHON_DOWNLOADS="never", UV_NATIVE_TLS="true",
               PYTHONUNBUFFERED="1", CI="1",
               # Reviewed resolver constraints bind every bench init/get-app (uv or pip).
               UV_CONSTRAINT=str(PYTHON_CONSTRAINTS), PIP_CONSTRAINT=str(PYTHON_CONSTRAINTS))

    def redact(text):
        values = list(passwords)
        captured = lab / "captured-session.json"
        if captured.exists():
            values.extend(json.loads(captured.read_text()).values())
        for config in bench_dir.glob("sites/*/site_config.json"):
            try:
                data = json.loads(config.read_text())
                values.extend(str(v) for k, v in data.items() if any(x in k.lower() for x in ("password", "secret", "encryption_key")) and v)
            except (ValueError, OSError):
                pass
        for value in values:
            text = text.replace(value, "[REDACTED]")
        return text

    def run(name, command, *, cwd=None, timeout=1200, input_text=None, env_overrides=None):
        command = [str(c) for c in command]
        child_env = dict(env)
        child_env.update(env_overrides or {})
        started = time.monotonic()
        print("Running", name, flush=True)
        try:
            options = dict(cwd=cwd or lab, env=child_env, text=True,
                           capture_output=True, timeout=timeout, check=False)
            if input_text is not None:
                options["input"] = input_text
            result = subprocess.run(command, **options)
            output = redact(result.stdout + result.stderr)
            (evidence / (name + ".txt")).write_text(output)
            record = {"name": name, "command": [redact(c) for c in command],
                      "exit_code": result.returncode, "seconds": round(time.monotonic() - started, 3),
                      "status": "pass" if result.returncode == 0 else "fail"}
            report["checks"].append(record)
            if result.returncode:
                report["failure_output_tail"] = output[-10000:]
                raise RuntimeError(f"{name}: exit {result.returncode}")
            return result.stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as exc:
            report["checks"].append({"name": name, "status": "fail", "error_type": type(exc).__name__})
            raise

    def bench(name, *args, timeout=1200):
        return run(name, [lab / "tools/bin/bench", *args], cwd=bench_dir, timeout=timeout)

    def create_site(name, site_name, site_db_password, set_default=False):
        payload = json.dumps({
            "site": site_name,
            "db_root_password": root_password,
            "admin_password": admin_password,
            "db_password": site_db_password,
            "db_host": "127.0.0.1",
            "db_port": 13306,
            "set_default_site": set_default,
        })
        return run(
            name, [py, ROOT / "tools/native/site_setup.py"], input_text=payload,
            env_overrides={
                "SITE_BENCH_DIR": str(bench_dir),
                "SITE_PYTHON": str(bench_dir / "env/bin/python"),
            })

    def product_backup(name, site_name):
        return run(
            name, [bench_dir / "env/bin/python", ROOT / "tools/native/run_product_backup.py", site_name],
            cwd=bench_dir / "sites",
            env_overrides={"BENCH_DIR": str(bench_dir), "SITE_NAME": site_name})

    def product_restore(name, site_name, backup_set, encryption_key, source_backup_dir):
        target_backup_dir = bench_dir / "sites" / site_name / "private/backups"
        target_backup_dir.mkdir(parents=True, exist_ok=True)
        for suffix in ("-database-enc.sql.gz", "-files-enc.tar", "-private-files-enc.tar"):
            source_artifact = source_backup_dir / (backup_set + suffix)
            destination_artifact = target_backup_dir / source_artifact.name
            if destination_artifact.exists() or destination_artifact.is_symlink():
                raise RuntimeError("Refusing to overwrite a pre-existing restore artifact")
            shutil.copy2(source_artifact, destination_artifact)
        payload = json.dumps({
            "site": site_name,
            "backup_set": backup_set,
            "encryption_key": encryption_key,
            "db_root_password": root_password,
            "admin_password": admin_password,
            # This helper is used only for a newly created restore-named
            # isolated CI target. Production remains fail-closed with
            # two independent signatures and a pre-restore backup.
            "target": "disposable",
        })
        return run(
            name, [bench_dir / "env/bin/python", ROOT / "product/restore.py"],
            cwd=bench_dir,
            input_text=payload,
            env_overrides={"BENCH_DIR": str(bench_dir), "SITE_NAME": site_name})

    def surface_gate_failure(label):
        """Echo gate diagnostics to the job log, not only to the artifact.

        Artifact retrieval from this runner has proven unreliable, so the
        evidence a failing gate produced must also be printed to stdout
        where it can be read straight from the Actions log.
        """
        print(f"===== diagnostics for failed gate {label} =====", flush=True)
        # Per-gate report produced by the harness itself (redacted).
        for candidate in (evidence / (label.replace("guardian-browser-authorization", "guardian_browser")
                                      .replace("actual-realtime-authorization", "realtime") + "-result.json"),
                          evidence / (label + "-result.json")):
            if candidate.exists():
                print(f"--- {candidate.name} ---", flush=True)
                print(redact(candidate.read_text())[-6000:], flush=True)
                break
        # Captured stdout/stderr of the gate process.
        stdout_path = evidence / (label + ".txt")
        if stdout_path.exists():
            print(f"--- {stdout_path.name} (tail) ---", flush=True)
            print(redact(stdout_path.read_text())[-6000:], flush=True)
        # Realtime guard boot log (written by foundation_security handlers.js).
        boot_log = Path(env.get("FOUNDATION_REALTIME_BOOT_LOG", ""))
        if boot_log and boot_log.exists():
            print("--- foundation realtime boot log (tail) ---", flush=True)
            print(redact(boot_log.read_text())[-6000:], flush=True)
        # socket.io service log, which carries frappe's own connection errors.
        for name in ("socketio-secured.txt", "socketio.txt"):
            candidate = lab / name
            if candidate.exists():
                print(f"--- {name} (tail) ---", flush=True)
                print(redact(candidate.read_text())[-4000:], flush=True)
        print(f"===== end diagnostics for {label} =====", flush=True)

    try:
        report["docker_version"] = run("docker-version", ["docker", "version", "--format", "{{.Client.Version}} {{.Server.Version}}"])
        report["compose_version"] = run("compose-version", ["docker", "compose", "version", "--short"])
        report["python_version"] = run("python-version", [py, "--version"])
        report["node_version"] = run("node-version", ["node", "--version"])
        report["yarn_version"] = run("yarn-version", ["yarn", "--version"])
        if report["node_version"] != "v" + components["node"]["selected_version"]:
            raise RuntimeError("Unexpected Node version")
        run("bench-tools-venv", [py, "-m", "venv", lab / "tools"])
        run("bench-tools-install", [lab / "tools/bin/python", "-m", "pip", "install",
                                    "frappe-bench==5.31.0", "uv==0.11.6"])
        env["PATH"] = str(lab / "tools/bin") + os.pathsep + env["PATH"]
        # Yarn Classic applies these flags to nested upstream install invocations.
        # The upstream lockfile is never rewritten to get a green install.
        (lab / ".yarnrc").write_text("--install.frozen-lockfile true\n--install.non-interactive true\n")
        for name in ("frappe", "erpnext", "education", "payments", "hrms"):
            c = components[name]
            target = source_dir / name
            run("clone-" + name, ["git", "init", str(target)])
            run("origin-" + name, ["git", "-C", target, "remote", "add", "origin", c["repository"]])
            run("fetch-" + name, ["git", "-C", target, "fetch", "--depth", "1", "origin", c["commit"]])
            run("checkout-" + name, ["git", "-C", target, "checkout", "--detach", "FETCH_HEAD"])
            sha = run("verify-" + name, ["git", "-C", target, "rev-parse", "HEAD"])
            if sha != c["commit"]:
                raise RuntimeError("Source revision mismatch for " + name)
        for name, port in (("mariadb", "13306:3306"), ("redis-queue", "11379:6379"), ("redis-cache", "12379:6379")):
            component = "mariadb" if name == "mariadb" else "redis"
            image = components[component]["image_digest"]
            if not image or "@sha256:" not in image:
                raise RuntimeError("A reviewed image digest is required")
            command = ["docker", "run", "--detach", "--name", "foundation-" + name,
                       "--publish", "127.0.0.1:" + port]
            if component == "mariadb":
                command += ["--mount", f"type=bind,source={secret_file},target=/run/secrets/db-password,readonly",
                            "--env", "MARIADB_ROOT_PASSWORD_FILE=/run/secrets/db-password",
                            "--env", "MARIADB_ROOT_HOST=%", "--health-cmd", "healthcheck.sh --connect --innodb_initialized",
                            "--health-interval", "2s", "--health-retries", "30", image,
                            "--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci"]
            else:
                command += [image]
            run("start-" + name, command)
        for attempt in range(60):
            state = subprocess.run(["docker", "inspect", "foundation-mariadb", "--format", "{{.State.Health.Status}}"],
                                   capture_output=True, text=True, check=True).stdout.strip()
            if state == "healthy":
                break
            if state == "unhealthy":
                raise RuntimeError("MariaDB unhealthy")
            time.sleep(2)
        else:
            raise RuntimeError("MariaDB startup timeout")
        # Redis is supplied by the digest-pinned containers above, not a second
        # host daemon. This upstream option avoids generating host Redis configs;
        # it does not skip Redis service qualification or the connection settings.
        run("bench-init", [lab / "tools/bin/bench", "init", bench_dir, "--frappe-path", source_dir / "frappe",
                           "--python", py, "--no-backups", "--skip-redis-config-generation",
                           "--no-procfile", "--skip-assets", "--verbose"])
        for key, value in {"redis_cache": "redis://127.0.0.1:12379", "redis_queue": "redis://127.0.0.1:11379",
                           "redis_socketio": "redis://127.0.0.1:11379"}.items():
            bench("config-" + key, "set-config", "--global", key, value)
        for name in ("erpnext", "education", "payments", "hrms"):
            bench("get-app-" + name, "get-app", "--skip-assets", str(source_dir / name))
        installed_shas = {}
        for name in ("frappe", "erpnext", "education", "payments", "hrms"):
            path = bench_dir / "apps" / name
            sha = run("installed-revision-" + name, ["git", "-C", path, "rev-parse", "HEAD"])
            if sha != components[name]["commit"]:
                raise RuntimeError("Installed source revision mismatch")
            for relative, expected in components[name].get("source_file_sha256", {}).items():
                if hashlib.sha256((path / relative).read_bytes()).hexdigest() != expected:
                    raise RuntimeError("Upstream input modified during install: " + name + "/" + relative)
            installed_shas[name] = sha
        report["source_revisions"] = installed_shas
        run("patch-frappe-python-security-deps", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_frappe_python.py", bench_dir / "apps/frappe"])
        run("install-frappe-python-security-deps", [lab / "tools/bin/uv", "pip", "install",
            "--python", bench_dir / "env/bin/python", "--no-deps", "--upgrade",
            "GitPython==3.2.1", "Pillow==13.0.0", "PyJWT==2.15.1", "pypdf==6.21.4", "oauthlib==4.0.0",
            "filelock==4.3.3"])
        run("refresh-frappe-security-metadata", [lab / "tools/bin/uv", "pip", "install",
            "--python", bench_dir / "env/bin/python", "--no-deps", "--reinstall",
            "--editable", bench_dir / "apps/frappe"])
        run("verify-frappe-python-security-deps", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_frappe_python.py", bench_dir / "apps/frappe",
            "--verify"])
        run("guard-all-weasyprint-entrypoints", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_weasyprint.py", bench_dir / "apps/frappe"])
        run("patch-hrms-editor-dependencies", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_hrms.py", bench_dir / "apps/hrms"])
        run("lock-banking-dependencies", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_hrms.py", bench_dir / "apps/erpnext", "--banking"])
        run("patch-education-frontend-dependencies", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_education.py", bench_dir / "apps/education"])
        run("patch-frappe-realtime-dependencies", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_realtime.py", bench_dir / "apps/frappe"])
        run("patch-frappe-markdown-input-cap", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_markdown.py", bench_dir / "apps/frappe"])
        run("fix-setup-sidebar-lifecycle", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/fix_setup_sidebar.py", bench_dir / "apps/frappe"])
        run("patch-frappe-untrusted-json-boundary", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_frappe_orjson.py", bench_dir / "apps/frappe"])
        run("security-remediation-regressions", [bench_dir / "env/bin/python", "-m", "unittest",
            "tests.security.test_security_remediation_2026_10_09",
            "tests.security.test_education_locks_2026_10_17",
            "tests.security.test_frappe_python_security_2026_10_22", "-v"], cwd=ROOT)
        run("python-dependency-check", [lab / "tools/bin/uv", "pip", "check", "--python", bench_dir / "env/bin/python"])
        run("python-resolved-dependencies", [lab / "tools/bin/uv", "pip", "freeze", "--python", bench_dir / "env/bin/python"])
        site = "foundation.localhost"
        create_site("new-site", site, db_password, set_default=True)
        report["created_sites"].append(site)
        # Frappe's realtime server resolves the socket Origin hostname itself
        # when it calls back into the site (get_user_info, has_permission, and
        # our own authorize endpoint). A real deployment has these names in
        # DNS; this lab must add them to /etc/hosts instead of relying on the
        # hosted runner's resolver, which is not guaranteed to answer for
        # *.localhost.
        lab_hosts = ("foundation.localhost", "restore.localhost", "restore-recovery.localhost", "upstream-tests.localhost")
        try:
            current_hosts = Path("/etc/hosts").read_text()
        except OSError:
            current_hosts = ""
        missing_hosts = [f"127.0.0.1 {name}" for name in lab_hosts if f"127.0.0.1 {name}" not in current_hosts]
        if missing_hosts:
            run("lab-hosts-entries", ["sudo", "sh", "-c",
                                      "printf '%s\\n' " + " ".join(shlex.quote(m) for m in missing_hosts) + " >> /etc/hosts"])
        report["lab_hosts_entries"] = missing_hosts
        for name in ("erpnext", "education", "payments", "hrms"):
            bench("install-site-" + name, "--site", site, "install-app", name)
            report["installed_apps"].append(name)
        bench("migrate-first", "--site", site, "migrate")
        bench("migrate-replay", "--site", site, "migrate")
        # Frappe creates the site encryption key lazily, on the first call to
        # frappe.utils.password.get_encryption_key(); `bench new-site` does not.
        # A backup taken before that point carries no key material, and restoring
        # it produces a site that cannot decrypt encrypted content. Initialize the
        # key here through the native mechanism - the same call the application's
        # own after_install hook uses - so the entire backup/restore lifecycle is
        # covered and the key cannot be silently absent at restore time.
        env["FOUNDATION_LAB"] = str(lab)
        env["FOUNDATION_ENCRYPTION_KEY_REPORT"] = str(evidence / "encryption-key-initialize.json")
        run("initialize-native-site-encryption-key",
            [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_encryption_key.py",
             "initialize", site], cwd=bench_dir / "sites")
        initialize_result = json.loads((evidence / "encryption-key-initialize.json").read_text())
        if initialize_result["status"] != "pass":
            raise RuntimeError("Native site encryption key was not initialized before the first backup")
        report["site_encryption_key_initialized"] = True
        report["site_encryption_key_sha256"] = initialize_result["checks"][0]["observation"]["sha256"]
        run("secure-deepmerge-before-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_deepmerge.py", bench_dir / "apps", "--apps"])
        run("secure-uri-decoder-before-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_uri_decoder.py", bench_dir / "apps"])
        bench("asset-build", "build", timeout=1800)
        run("verify-deepmerge-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_deepmerge.py", bench_dir / "apps", "--apps", "--verify", "--assets",
            "--report", evidence / "deepmerge-distribution.json"])
        run("verify-uri-decoder-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_uri_decoder.py", bench_dir / "apps", "--verify",
            "--report", evidence / "uri-decoder-distribution.json"])
        run("verify-hrms-editor-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_hrms.py", bench_dir / "apps/hrms", "--verify"])
        run("verify-banking-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_hrms.py", bench_dir / "apps/erpnext", "--banking", "--verify"])
        run("verify-education-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_education.py", bench_dir / "apps/education", "--verify"])
        run("verify-frappe-realtime-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_realtime.py", bench_dir / "apps/frappe", "--verify"])
        run("verify-frappe-markdown-input-cap-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_markdown.py", bench_dir / "apps/frappe", "--verify"])
        run("verify-setup-sidebar-lifecycle-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/fix_setup_sidebar.py", bench_dir / "apps/frappe", "--verify"])
        run("verify-frappe-untrusted-json-boundary-after-build", [bench_dir / "env/bin/python",
            ROOT / "tools/foundation/secure_frappe_orjson.py", bench_dir / "apps/frappe", "--verify"])
        # Inventory resolved dependency trees after their actual asset build.
        # Findings remain REJECT evidence rather than a hidden best-effort scan.
        stack_audit_path = evidence / "stack-dependency-audit.json"
        stack_node_roots = [bench_dir / "apps" / name / "node_modules"
                            for name in ("frappe", "erpnext", "education", "payments", "hrms")]
        for app, tree in (("education", "frontend"), ("hrms", "frontend"),
                          ("hrms", "roster"), ("erpnext", "banking")):
            stack_node_roots.append(bench_dir / "apps" / app / tree / "node_modules")
        # Nested shipped frontends are part of the product, not optional audit
        # inventory. Missing/empty roots must fail rather than silently pass.
        for root in stack_node_roots[-4:]:
            if not root.is_dir() or not any(root.iterdir()):
                raise RuntimeError("Missing required built frontend dependency tree: " + str(root))
        stack_audit_command = [bench_dir / "env/bin/python", ROOT / "tools/foundation/audit_stack.py"]
        for root in stack_node_roots:
            stack_audit_command += ["--node-modules", root]
        for root in stack_node_roots[-4:]:
            stack_audit_command += ["--require-node-modules", root]
        for name in ("mariadb", "redis"):
            stack_audit_command += ["--image", name + "=" + components[name]["image_digest"]]
        stack_audit_command += ["--output", stack_audit_path]
        diagnostic_failures = []
        try:
            run("hosted-full-stack-dependency-audit", stack_audit_command, timeout=2400)
        except RuntimeError as exc:
            diagnostic_failures = [str(exc)]
        else:
            diagnostic_failures = []
        if not stack_audit_path.exists():
            raise RuntimeError("Full-stack dependency audit produced no result")
        stack_audit = json.loads(stack_audit_path.read_text())
        if stack_audit.get("status") == "error":
            raise RuntimeError("Full-stack dependency audit failed to complete: " + stack_audit.get("error", "unknown error"))
        report["stack_dependency_audit"] = {
            "status": stack_audit["status"], "scope": stack_audit["scope"],
            "python_package_names": stack_audit["python"]["package_names"],
            "python_osv_findings": stack_audit["python"]["osv"]["findings"],
            "node_package_names": stack_audit["node"]["package_names"],
            "node_npm_findings": stack_audit["node"]["finding_summary"],
            "container_status": stack_audit["containers"]["status"],
        }
        report["site_apps"] = bench("site-app-list", "--site", site, "list-apps", "--format", "json")
        env["FOUNDATION_TEST_PASSWORD"] = test_password
        env["FOUNDATION_ADMIN_PASSWORD"] = admin_password
        for label in ("business", "restore", "http", "background"):
            env["FOUNDATION_" + label.upper() + "_REPORT"] = str(evidence / (label + "-result.json"))
        run("business-smoke", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_smoke.py", site], cwd=bench_dir / "sites")
        run("mariadb-client-install", ["sudo", "apt-get", "install", "-y", "--no-install-recommends", "mariadb-client", "file"])
        report["mariadb_client_version"] = run("mariadb-client-version", ["mariadb", "--version"])
        # Write a native encrypted Password field BEFORE the backup so the restore
        # has real ciphertext to prove key survival against, not just a key string.
        env["FOUNDATION_ENCRYPTION_KEY_REPORT"] = str(evidence / "encryption-key-prepare.json")
        run("prepare-native-encrypted-fixture-before-backup",
            [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_encryption_key.py",
             "prepare", site], cwd=bench_dir / "sites")
        prepare_result = json.loads((evidence / "encryption-key-prepare.json").read_text())
        if prepare_result["status"] != "pass":
            raise RuntimeError("Native encrypted fixture was not written before the backup")
        report["encrypted_fixture_before_backup"] = prepare_result["checks"][0]["observation"]
        bench("enable-native-backup-encryption", "--site", site, "execute",
              "frappe.db.set_single_value('System Settings', 'encrypt_backup', 1)")
        product_backup("backup-with-files", site)
        backup_dir = bench_dir / "sites" / site / "private/backups"
        database_suffix = "-database-enc.sql.gz"
        database = max(backup_dir.glob("*" + database_suffix), key=lambda path: path.stat().st_mtime_ns)
        backup_set = database.name[:-len(database_suffix)]
        private_files = backup_dir / (backup_set + "-private-files-enc.tar")
        public_files = backup_dir / (backup_set + "-files-enc.tar")
        for artifact in (database, private_files, public_files):
            if not artifact.is_file() or artifact.stat().st_size <= 0:
                raise RuntimeError("Native encrypted backup set is incomplete: " + artifact.name)
        sidecar = backup_dir / (backup_set + "-site_config_backup-enc.json")
        recovered_backup_config = json.loads(sidecar.read_text())
        backup_encryption_key = recovered_backup_config.get("backup_encryption_key")
        if not isinstance(backup_encryption_key, str) or not backup_encryption_key:
            raise RuntimeError("Native site-config sidecar did not preserve backup_encryption_key")
        report["backup"] = {label: {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                            for label, path in (("database", database), ("private_files", private_files), ("public_files", public_files))}
        restored_site = "restore.localhost"
        create_site("new-restore-site", restored_site, restore_password)
        report["created_sites"].append(restored_site)
        product_restore("restore-with-files", restored_site, backup_set,
                        backup_encryption_key, backup_dir)
        original_config = json.loads((bench_dir / "sites" / site / "site_config.json").read_text())
        restore_config_file = bench_dir / "sites" / restored_site / "site_config.json"
        restore_config = json.loads(restore_config_file.read_text())
        # Fail closed through the shared, unit-tested helper: site_config.json is
        # not SQL, so `bench restore` never carries the encryption key across on
        # its own. The previous conditional copy silently no-oped whenever the
        # source site had not yet generated a key, and reported
        # site_encryption_key_restored=false as a passive observation instead of
        # failing. The key is now initialized through the native mechanism before
        # the first backup, so its absence here is a real defect; the helper
        # raises rather than tolerating it, and also refuses a same-database
        # restore or reuse of the source database credentials.
        restore_config = restore_key_into_config(original_config, restore_config)
        restore_config_file.write_text(json.dumps(restore_config, indent=2) + "\n")
        restore_config_file.chmod(0o600)
        if json.loads(restore_config_file.read_text()).get("encryption_key") != original_config["encryption_key"]:
            raise RuntimeError("Restored site_config.json does not hold the source encryption key")
        report["restore_separate_database"] = True
        report["source_db_credentials_copied"] = False
        bench("restore-migrate", "--site", restored_site, "migrate")
        # Prove the key actually survived: SHA-256 fingerprint match against the
        # source plus real decryption of the ciphertext written before the backup.
        # Mere presence of a key string is not accepted as a pass.
        env["FOUNDATION_ENCRYPTION_KEY_REPORT"] = str(evidence / "encryption-key-restore-verify.json")
        run("verify-encryption-key-survived-restore",
            [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_encryption_key.py",
             "verify", restored_site], cwd=bench_dir / "sites")
        key_verify = json.loads((evidence / "encryption-key-restore-verify.json").read_text())
        if key_verify["status"] != "pass":
            raise RuntimeError("Restored site could not decrypt content encrypted before the backup")
        key_observation = key_verify["checks"][0]["observation"]
        report["site_encryption_key_restored"] = bool(
            key_observation["fingerprint_matches_source"]
            and key_observation["encrypted_content_decrypts_after_restore"]
            and key_observation["ciphertext_matches_source"])
        report["encryption_key_restore_proof"] = key_observation
        run("restore-verification", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_restore.py", restored_site], cwd=bench_dir / "sites")

        def launch(name, command, cwd):
            log_path = lab / (name + ".txt")
            stream = log_path.open("w")
            process = subprocess.Popen([str(c) for c in command], cwd=cwd, env=env,
                                       stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            processes.append((process, stream, log_path))
            return process

        launch("web-backend", [bench_dir / "env/bin/gunicorn", "--bind", "127.0.0.1:8000", "--workers", "2", "frappe.app:application"], bench_dir / "sites")
        worker = launch("worker", [lab / "tools/bin/bench", "worker", "--queue", "short,default,long"], bench_dir)
        bench("enable-scheduler", "--site", site, "enable-scheduler")
        scheduler = launch("scheduler", [lab / "tools/bin/bench", "schedule"], bench_dir)
        # SEC-DEPS-01 realtime hardening. The pinned socket.io server (ws 8.11.0 +
        # engine.io 6.5.4) has pre-auth crash / connection-hold paths reachable
        # before the namespace authenticate middleware. We keep the vendor tree
        # untouched and run the real node listener on a loopback-only port via
        # FRAPPE_SOCKETIO_PORT; the public 9000 port is served by an nginx edge
        # that parses and normalises requests first. The browser client reads its
        # port from the default frappe.boot.socketio_port=9000, which now hits
        # the nginx edge rather than the node process directly. Export the
        # FRAPPE_SOCKETIO_PORT setting in the outer env too so that pre-nginx
        # probes (runtime_http.py) can validate the direct listener.
        env["FRAPPE_SOCKETIO_PORT"] = "19000"
        socketio_env = dict(env)
        socketio_env["FRAPPE_SOCKETIO_PORT"] = "19000"
        socketio_log = lab / "socketio.txt"
        socketio_stream = socketio_log.open("w")
        socketio = subprocess.Popen(["node", str(bench_dir / "apps/frappe/socketio.js")],
                                    cwd=str(bench_dir), env=socketio_env, stdout=socketio_stream,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((socketio, socketio_stream, socketio_log))
        # Wait for the node listener to accept connections before we claim
        # liveness; without this the liveness snapshot can race Node bootstrap.
        deadline = time.monotonic() + 20
        last_err = "no connection"
        while time.monotonic() < deadline:
            if socketio.poll() is not None:
                raise RuntimeError("Socket.IO service exited before accepting connections: "
                                   + socketio_log.read_text()[-2000:])
            try:
                with _socket.create_connection(("127.0.0.1", 19000), timeout=1.0):
                    last_err = None
                    break
            except OSError as exc:
                last_err = str(exc)
            time.sleep(0.2)
        if last_err:
            raise RuntimeError("Socket.IO service did not bind 127.0.0.1:19000 within 20s: " + last_err)
        run("background-cache-job", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_background.py", site], cwd=bench_dir / "sites")
        report["process_liveness"] = {"worker": worker.poll() is None, "scheduler": scheduler.poll() is None, "socketio": socketio.poll() is None}
        if not all(report["process_liveness"].values()):
            raise RuntimeError("One or more background processes exited")
        run("native-user-permission-configuration", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_permissions.py", site], cwd=bench_dir / "sites")
        run("restore-native-permission-configuration", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_permissions.py", restored_site], cwd=bench_dir / "sites")
        extension = ROOT / "apps/foundation_security"
        report["security_extension"] = {"name": "foundation_security", "version": "0.2.1", "repository_commit": os.environ["GITHUB_SHA"],
                                        "file_sha256": {str(p.relative_to(extension)): hashlib.sha256(p.read_bytes()).hexdigest() for p in extension.rglob("*") if p.is_file() and "__pycache__" not in p.parts}}
        # Bench 5.31 expects a local app Git root even with --soft-link. Export
        # only our app into the disposable lab; never initialize/move repo .git.
        export = lab / "extension-source" / "foundation_security"
        shutil.copytree(extension, export, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        run("security-export-git-init", ["git", "init", "--initial-branch", EXPORT_BRANCH, export])
        run("security-export-git-add", ["git", "-C", export, "add", "."])
        run("security-export-git-snapshot", ["git", "-C", export, "-c", "user.name=Foundation validation", "-c", "user.email=validation@example.test", "commit", "-m", "Exact security app export from " + os.environ["GITHUB_SHA"]])
        bench("get-security-extension", "get-app", "--soft-link", "--skip-assets", str(export))
        for secured_site in (site, restored_site):
            bench("disable-website-html-cache-" + secured_site, "--site", secured_site, "set-config", "disable_website_cache", "1", "--parse")
            bench("install-security-extension-" + secured_site, "--site", secured_site, "install-app", "foundation_security")
        # Editable installs add interpreter-startup path hooks. A Gunicorn HUP
        # forks the old interpreter and is insufficient: fully restart Python
        # processes AND the Node socketio server (which loads app realtime hooks
        # at process start), retaining their separate pre-extension logs.
        for process, _, _ in processes[:4]:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=30)
        launch("web-backend-secured", [bench_dir / "env/bin/gunicorn", "--bind", "127.0.0.1:8000", "--workers", "2", "frappe.app:application"], bench_dir / "sites")
        worker = launch("worker-secured", [lab / "tools/bin/bench", "worker", "--queue", "short,default,long"], bench_dir)
        scheduler = launch("scheduler-secured", [lab / "tools/bin/bench", "schedule"], bench_dir)
        # Restart socketio with FOUNDATION_REALTIME_BOOT_LOG exported so the
        # foundation_security realtime guard can write diagnostics.
        secured_socketio_env = dict(env)
        secured_socketio_env["FRAPPE_SOCKETIO_PORT"] = "19000"
        secured_socketio_log = lab / "socketio-secured.txt"
        secured_socketio_stream = secured_socketio_log.open("w")
        socketio_secured = subprocess.Popen(["node", str(bench_dir / "apps/frappe/socketio.js")],
                                            cwd=str(bench_dir), env=secured_socketio_env, stdout=secured_socketio_stream,
                                            stderr=subprocess.STDOUT, start_new_session=True)
        processes.append((socketio_secured, secured_socketio_stream, secured_socketio_log))
        # Wait for secured socketio to come up before continuing.
        deadline = time.monotonic() + 20
        last_err = "no connection"
        while time.monotonic() < deadline:
            if socketio_secured.poll() is not None:
                raise RuntimeError("Secured Socket.IO service exited before accepting connections: "
                                   + secured_socketio_log.read_text()[-2000:])
            try:
                with _socket.create_connection(("127.0.0.1", 19000), timeout=1.0):
                    last_err = None
                    break
            except OSError as exc:
                last_err = str(exc)
            time.sleep(0.2)
        if last_err:
            raise RuntimeError("Secured Socket.IO service did not bind 127.0.0.1:19000 within 20s: " + last_err)
        env["FOUNDATION_BACKGROUND_REPORT"] = str(evidence / "background-secured-result.json")
        run("secured-background-cache-job", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_background.py", site], cwd=bench_dir / "sites")
        env["FOUNDATION_HTTP_REPORT"] = str(evidence / "http-restricted-result.json")
        run("http-isolation-with-native-user-permissions", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_http.py"], cwd=bench_dir)
        # A host-whitelisted reverse proxy serves only public assets statically.
        # Private files always go through Frappe permissions, and client-provided
        # routing headers are overwritten rather than trusted.
        run("nginx-install", ["sudo", "apt-get", "install", "-y", "--no-install-recommends", "nginx"])
        proxy_conf = lab / "nginx.conf"
        proxy_conf.write_text(build_proxy_conf(lab, bench_dir))
        run("nginx-config-check", ["nginx", "-t", "-c", proxy_conf])
        proxy = launch("public-proxy", ["nginx", "-c", proxy_conf, "-g", "daemon off;"], lab)
        # Wait for nginx to actually accept on 8080/9000 before running the
        # realtime probe, mirroring the socketio readiness wait above.
        deadline = time.monotonic() + 10
        last_err = "no connection"
        while time.monotonic() < deadline:
            if proxy.poll() is not None:
                raise RuntimeError("nginx public proxy exited early: "
                                   + (lab / "nginx-error.log").read_text()[-2000:])
            ok = 0
            for port in (8080, 9000):
                try:
                    with _socket.create_connection(("127.0.0.1", port), timeout=0.5):
                        ok += 1
                except OSError:
                    pass
            if ok == 2:
                last_err = None
                break
            time.sleep(0.2)
        if last_err:
            raise RuntimeError("nginx public proxy did not bind 127.0.0.1:8080/9000 within 10s: " + last_err)
        # Give nginx and engine.io a beat to finish any post-bind worker
        # startup before sending the first probe; the readiness loop only
        # asserts a TCP accept succeeds, not that engine.io is serving yet.
        time.sleep(2)
        env["FOUNDATION_ISOLATION_REPORT"] = str(evidence / "isolation-result.json")
        realtime_probe_path = evidence / "realtime-exposure-probe.json"
        run("realtime-edge-exposure-probe",
            ["node", ROOT / "tools/foundation/realtime_exposure_probe.js",
             "--target", "127.0.0.1:9000", "--health", "127.0.0.1:19000",
             "--host-header", "foundation.localhost",
             "--pid", str(socketio_secured.pid), "--output", realtime_probe_path],
            cwd=bench_dir, timeout=120)
        realtime_probe = json.loads(realtime_probe_path.read_text())
        if not realtime_probe.get("all_survived"):
            raise RuntimeError("Realtime edge did not neutralise every pre-auth advisory: "
                               + json.dumps(realtime_probe["results"])[:2000])
        report["realtime_edge_mitigation_proven"] = True
        try:
            run("expanded-restricted-http-isolation", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_isolation.py"], cwd=bench_dir / "sites")
        except RuntimeError as exc:
            diagnostic_failures.append(str(exc))
        browser_dir = lab / "browser"
        run("browser-package-install", ["npm", "install", "--prefix", browser_dir, "--save-exact", "--ignore-scripts", "playwright@1.58.2"])
        browser_lock = json.loads((browser_dir / "package-lock.json").read_text())
        assert browser_lock["packages"]["node_modules/playwright"]["integrity"] == "sha512-vA30H8Nvkq/cPBnNw4Q8TWz1EJyqgpuinBcHET0YVJVFldr8JDNiU9LaWAE1KqSkRYazuaBhTpB5ZzShOezQ6A=="
        report["browser_test_tool"] = {"playwright": "1.58.2", "lock_sha256": hashlib.sha256((browser_dir / "package-lock.json").read_bytes()).hexdigest()}
        run("chromium-install", [browser_dir / "node_modules/.bin/playwright", "install", "--with-deps", "chromium"])
        run("built-hrms-editor-security", ["node", ROOT / "tools/foundation/hrms_editor_security.mjs",
            bench_dir / "apps/hrms/frontend", browser_dir / "node_modules/playwright"])
        shutil.copyfile(ROOT / "tools/foundation/runtime_browser.mjs", browser_dir / "check.mjs")
        env["FOUNDATION_BROWSER_REPORT"] = str(evidence / "browser-result.json")
        try:
            run("browser-native-portal-isolation", ["node", browser_dir / "check.mjs"], timeout=300)
        except RuntimeError as exc:
            diagnostic_failures.append(str(exc))
        # 2026-10-18 Desk rendering of a stored hostile HRMS Text Editor value: real login, real Desk
        # form, reload. Synthetic data only. A failure here fails the job (not a diagnostic).
        env["FOUNDATION_DESK_FIXTURE"] = str(lab / "desk-render-fixture.json")
        env["FOUNDATION_DESK_REPORT"] = str(evidence / "desk-render-result.json")
        run("desk-render-fixture", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_desk_render.py", site], cwd=bench_dir / "sites")
        shutil.copyfile(ROOT / "tools/foundation/desk_render_check.mjs", browser_dir / "desk.mjs")
        run("browser-desk-hrms-stored-html", ["node", browser_dir / "desk.mjs"], timeout=600)
        # Restore a backup taken AFTER hardening. No User Permission or singleton
        # re-provisioning is run on the recovered site: those must come from SQL.
        env["FOUNDATION_CAPTURED_SESSION"] = str(lab / "captured-session.json")
        run("capture-source-session-before-security-backup", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_recovery_session.py", "capture"])
        run("prepare-native-encrypted-recovery-fixture", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_recovery_secret.py", "prepare", site], cwd=bench_dir / "sites")
        original_config = json.loads((bench_dir / "sites" / site / "site_config.json").read_text())
        assert original_config.get("encryption_key"), "Native encrypted fixture must initialize the site key"
        # Refresh the recorded key fingerprint and ciphertext digest for THIS
        # backup cycle. Fernet output is randomized per encryption, so the
        # recovery fixture above rewrote the ciphertext; re-recording here lets
        # the recovery-site verification compare against the bytes that actually
        # go into the hardened backup instead of the first cycle's.
        env["FOUNDATION_ENCRYPTION_KEY_REPORT"] = str(evidence / "encryption-key-hardened-prepare.json")
        run("prepare-native-encrypted-fixture-before-hardened-backup",
            [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_encryption_key.py",
             "prepare", site], cwd=bench_dir / "sites")
        hardened_prepare = json.loads((evidence / "encryption-key-hardened-prepare.json").read_text())
        if hardened_prepare["status"] != "pass":
            raise RuntimeError("Native encrypted fixture was not refreshed before the hardened backup")
        product_backup("hardened-backup-with-files", site)
        secured_database = max(backup_dir.glob("*-database-enc.sql.gz"), key=lambda p: p.stat().st_mtime_ns)
        secured_backup_set = secured_database.name[:-len("-database-enc.sql.gz")]
        secured_private = backup_dir / (secured_backup_set + "-private-files-enc.tar")
        secured_public = backup_dir / (secured_backup_set + "-files-enc.tar")
        secured_sidecar = backup_dir / (secured_backup_set + "-site_config_backup-enc.json")
        secured_backup_config = json.loads(secured_sidecar.read_text())
        secured_backup_key = secured_backup_config.get("backup_encryption_key")
        if not isinstance(secured_backup_key, str) or not secured_backup_key:
            raise RuntimeError("Hardened native site-config sidecar lost backup_encryption_key")
        for artifact in (secured_database, secured_private, secured_public):
            if not artifact.is_file() or artifact.stat().st_size <= 0:
                raise RuntimeError("Hardened native encrypted backup set is incomplete: " + artifact.name)
        report["hardened_backup"] = {label: {"bytes": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for label, p in (("database",secured_database),("private_files",secured_private),("public_files",secured_public))}
        recovered_site = "restore-recovery.localhost"
        create_site("new-hardened-recovery-site", recovered_site, recovery_password)
        report["created_sites"].append(recovered_site)
        product_restore("hardened-restore-with-files", recovered_site,
                        secured_backup_set, secured_backup_key, backup_dir)
        recovered_config_file = bench_dir / "sites" / recovered_site / "site_config.json"
        recovered_config = json.loads(recovered_config_file.read_text())
        assert recovered_config["db_name"] not in (original_config["db_name"], restore_config["db_name"])
        assert recovered_config.get("db_password") not in (
            original_config.get("db_password"), restore_config.get("db_password")), \
            "Recovery site must not reuse the source or restore database credentials"
        # Site config is not SQL. Restore the required non-secret policy flag and
        # the encryption key through the same fail-closed helper as the first
        # restore cycle, without copying source database credentials.
        recovered_config = restore_key_into_config(original_config, recovered_config)
        recovered_config["disable_website_cache"] = 1
        recovered_config_file.write_text(json.dumps(recovered_config,indent=2)+"\n")
        recovered_config_file.chmod(0o600)
        bench("hardened-recovery-migrate", "--site", recovered_site, "migrate")
        env["FOUNDATION_RESTORE_REPORT"] = str(evidence / "restore-secured-result.json")
        run("verify-native-encrypted-credential-recovery", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_recovery_secret.py", "verify", recovered_site], cwd=bench_dir / "sites")
        # Apply the same fingerprint-and-decryption proof as the first restore
        # cycle, so the hardened path cannot pass on a key string that merely
        # happens to be present without actually decrypting restored ciphertext.
        env["FOUNDATION_ENCRYPTION_KEY_REPORT"] = str(evidence / "encryption-key-hardened-verify.json")
        run("verify-encryption-key-survived-hardened-recovery",
            [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_encryption_key.py",
             "verify", recovered_site], cwd=bench_dir / "sites")
        hardened_key_verify = json.loads((evidence / "encryption-key-hardened-verify.json").read_text())
        if hardened_key_verify["status"] != "pass":
            raise RuntimeError("Hardened recovery site could not decrypt content encrypted before the backup")
        hardened_key_observation = hardened_key_verify["checks"][0]["observation"]
        report["site_encryption_key_restored_hardened"] = bool(
            hardened_key_observation["fingerprint_matches_source"]
            and hardened_key_observation["encrypted_content_decrypts_after_restore"]
            and hardened_key_observation["ciphertext_matches_source"])
        report["hardened_encryption_key_restore_proof"] = hardened_key_observation
        run("hardened-recovery-invariants", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_restore.py", recovered_site], cwd=bench_dir / "sites")
        run("copied-session-revocation-http-proof", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_recovery_session.py", "verify"])
        env["FOUNDATION_PRIMARY_SITE"] = recovered_site
        env["FOUNDATION_ISOLATION_REPORT"] = str(evidence / "isolation-recovered-result.json")
        try:
            run("recovered-security-regressions", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_isolation.py"], cwd=bench_dir / "sites")
        except RuntimeError as exc:
            diagnostic_failures.append(str(exc))
        # Execute upstream security suites unchanged, on their own Frappe-only
        # site. Their test DocTypes/DDL must never touch lifecycle/recovery sites.
        upstream_site = "upstream-tests.localhost"
        bench("upstream-security-test-dependencies", "setup", "requirements", "--dev", "frappe")
        run("upstream-test-python-consistency", [lab / "tools/bin/uv", "pip", "check", "--python", bench_dir / "env/bin/python"])
        test_freeze = run("upstream-test-python-freeze", [lab / "tools/bin/uv", "pip", "freeze", "--python", bench_dir / "env/bin/python"])
        report["upstream_test_dependency_freeze_sha256"] = hashlib.sha256(test_freeze.encode()).hexdigest()
        create_site("new-upstream-security-test-site", upstream_site, upstream_password)
        report["created_sites"].append(upstream_site)
        bench("upstream-test-allow-tests", "--site", upstream_site, "set-config", "allow_tests", "1", "--parse")
        bench("upstream-test-developer-mode", "--site", upstream_site, "set-config", "developer_mode", "1", "--parse")
        report["upstream_security_suites"] = []
        for doctype in ("user_permission", "docshare"):
            label = "upstream-security-" + doctype
            module = "frappe.core.doctype." + doctype + ".test_" + doctype
            try:
                bench(label, "--site", upstream_site, "run-tests", "--module", module, timeout=600)
                log = (evidence / (label + ".txt")).read_text()
                counts = re.findall(r"Ran (\d+) tests?", log)
                assert counts and int(counts[-1]) > 0, "No executed upstream test count found"
                report["upstream_security_suites"].append({"module":module, "status":"pass", "tests_run":int(counts[-1]), "site":upstream_site})
            except (RuntimeError, AssertionError) as exc:
                report["upstream_security_suites"].append({"module":module, "status":"fail", "reason":str(exc)})
                diagnostic_failures.append(str(exc))
        # Independent remaining gates: failures must not suppress other evidence.
        env.update(FOUNDATION_BENCH_PYTHON=str(bench_dir / "env/bin/python"), FOUNDATION_SITES_DIR=str(bench_dir / "sites"),
                   FOUNDATION_REALTIME_TASK=str(lab / "realtime-task.json"), FOUNDATION_FRONTEND_ROOT=str(bench_dir / "apps/education/frontend"), FOUNDATION_GRAPH_BUILD=str(lab / "graph-assets"), FOUNDATION_AUDIT_REPORT=str(evidence / "frontend-advisories.json"), FOUNDATION_EVENT_HELPER=str(ROOT / "tools/foundation/runtime_publish_event.py"), FOUNDATION_LAB=str(lab), FOUNDATION_REALTIME_BOOT_LOG=str(evidence / "realtime-boot.log"),
                   FOUNDATION_ROOT_PASSWORD=root_password, FOUNDATION_UPGRADE_PASSWORD=upgrade_password)
        for label in ("readiness", "realtime", "upgrade", "guardian_browser", "frontend_graph", "restart"):
            env["FOUNDATION_" + label.upper() + "_REPORT"] = str(evidence / (label + "-result.json"))
        # Controlled replacement, not service liveness: queue a native job with
        # the worker stopped, then prove it completes on the replacement worker.
        try:
            targets = [(p, log) for p, _, log in processes if log.stem in ("web-backend-secured", "worker-secured")]
            assert len(targets) == 2 and all(p.poll() is None for p, _ in targets), "Expected live secured web/worker"
            for process, _ in targets:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=30)
            run("restart-prepare-native-queued-job", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_restart_probe.py", "prepare"], cwd=bench_dir / "sites")
            launch("web-backend-restarted", [bench_dir / "env/bin/gunicorn", "--bind", "127.0.0.1:8000", "--workers", "2", "frappe.app:application"], bench_dir / "sites")
            worker = launch("worker-restarted", [lab / "tools/bin/bench", "worker", "--queue", "short,default,long"], bench_dir)
            run("restart-verify-native-state-and-job", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_restart_probe.py", "verify"], cwd=bench_dir / "sites")
            env["FOUNDATION_PRIMARY_SITE"] = site
            env["FOUNDATION_ISOLATION_REPORT"] = str(evidence / "isolation-restarted-result.json")
            run("restarted-security-regressions", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_isolation.py"], cwd=bench_dir / "sites")
            restart = json.loads((evidence / "restart-result.json").read_text())
            restart["isolation"] = json.loads((evidence / "isolation-restarted-result.json").read_text())
            (evidence / "restart-result.json").write_text(json.dumps(restart, indent=2)+"\n")
        except Exception as exc:
            diagnostic_failures.append("Controlled restart: " + str(exc))
            path = evidence / "restart-result.json"
            restart = json.loads(path.read_text()) if path.exists() else {}
            restart.update(status="fail", failure=str(exc))
            path.write_text(json.dumps(restart, indent=2)+"\n")
        for label, command, directory in (
            ("remaining-role-and-operational-checks", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_readiness.py", site], bench_dir / "sites"),
            ("realtime-client-dependency", ["npm", "install", "--prefix", browser_dir, "--save-exact", "--ignore-scripts", "socket.io-client@4.8.1"], lab),
        ):
            try: run(label, command, cwd=directory)
            except RuntimeError as exc: diagnostic_failures.append(str(exc))
        shutil.copyfile(ROOT / "tools/foundation/runtime_guardian_browser.mjs", browser_dir / "guardian.mjs")
        shutil.copyfile(ROOT / "tools/foundation/runtime_realtime.mjs", browser_dir / "realtime.mjs")
        for label, command in (
            ("guardian-browser-authorization", ["node", browser_dir / "guardian.mjs"]),
            ("actual-realtime-authorization", ["node", browser_dir / "realtime.mjs"]),
            ("hosted-frontend-advisory-audit", [bench_dir / "env/bin/python", ROOT / "tools/foundation/audit_frontend.py", bench_dir / "apps/education/frontend/node_modules", "--output", evidence / "frontend-advisories.json"]),
            ("production-frontend-module-graph", ["node", ROOT / "tools/foundation/runtime_frontend_graph.cjs"]),
            ("isolated-controlled-patch-upgrade", [bench_dir / "env/bin/python", ROOT / "tools/foundation/runtime_upgrade.py"]),
        ):
            try: run(label, command, timeout=2400)
            except RuntimeError as exc:
                diagnostic_failures.append(str(exc))
                surface_gate_failure(label)
        continuation = {"run_id": report["run_id"], "commit": report["commit"], "status":"pass", "security_gate_passed":False, "phase2_gate_passed":False}
        for label in ("readiness", "realtime", "upgrade", "guardian_browser", "frontend_graph", "restart"):
            path=evidence / (label + "-result.json")
            if path.exists(): path.write_text(redact(path.read_text()))
            continuation[label] = json.loads(path.read_text()) if path.exists() else {"status":"blocked","reason":"No completed report"}
            if continuation[label]["status"] != "pass": continuation["status"]="fail"
        continuation["resolved_stack_dependencies"] = {
            "status": stack_audit["status"],
            "scope": stack_audit["scope"],
            "python_packages": stack_audit["python"]["package_names"],
            "python_osv_findings": stack_audit["python"]["osv"]["findings"],
            "node_packages": stack_audit["node"]["package_names"],
            "node_npm_findings": stack_audit["node"]["finding_summary"],
            "container_status": stack_audit["containers"]["status"],
        }
        if stack_audit["status"] != "pass": continuation["status"] = "fail"
        audit_path=evidence / "frontend-advisories.json"
        if audit_path.exists():
            audit=json.loads(audit_path.read_text())
            continuation["advisories"]={"status": audit.get("status","fail"), "source":audit["source"],
                "checked_at_utc":audit["checked_at_utc"], "packages":audit["packages_with_advisories"],
                "findings":audit.get("triage",{}).get("findings",audit.get("advisories",{})),
                "untriaged": audit.get("triage",{}).get("untriaged",[]),
                "scope":"Advisories triaged against SEC-DEPS-01 per-finding dispositions; untriaged advisories fail closed."}
            if audit.get("status","fail") != "pass": continuation["status"]="fail"
        else:
            continuation["advisories"]={"status":"blocked"}; continuation["status"]="fail"
        (evidence / "continuation-result.json").write_text(redact(json.dumps(continuation,indent=2))+"\n")
        report["restricted_diagnostic_failures"] = diagnostic_failures
        if diagnostic_failures:
            raise RuntimeError("Restricted policy regressions failed: " + "; ".join(diagnostic_failures))
        report["status"] = "pass"
        report["hardened_profile_passed"] = True
        report["security_gate_passed"] = False  # broader roles, advisories and remaining security gates still required
        report["remaining_gates"] = ["refunds and legacy Fees duplication", "payroll posting", "full staff role matrix",
                                     "full realtime authorization and browser UI", "frontend advisory remediation", "upstream test suites"]
    except Exception as exc:
        report["status"] = "fail"
        report["failure"] = redact(str(exc))
        print(report["failure"], file=sys.stderr)
    finally:
        for process, stream, log_path in processes:
            try:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
            finally:
                stream.close()
                (evidence / log_path.name).write_text(redact(log_path.read_text()))
        for label in ("business", "restore", "background", "http", "http-restricted", "isolation", "browser", "background-secured", "restore-secured", "isolation-recovered"):
            path = evidence / (label + "-result.json")
            if path.exists():
                sanitized = redact(path.read_text())
                path.write_text(sanitized)
                report[label + "_result"] = json.loads(sanitized)
        for name in ("mariadb", "redis-queue", "redis-cache"):
            try:
                subprocess.run(["docker", "rm", "--force", "--volumes", "foundation-" + name],
                               capture_output=True, check=False, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                report.setdefault("cleanup_errors", []).append(name)
                report["status"] = "fail"
        secret_file.unlink(missing_ok=True)
        (evidence / "runtime-result.json").write_text(redact(json.dumps(report, indent=2)) + "\n")
        audits = []
        for name in ("stack-dependency-audit.json", "frontend-advisories.json"):
            path = evidence / name
            try:
                audits.append(json.loads(path.read_text()) if path.exists() else None)
            except (OSError, ValueError):
                audits.append(None)
        for line in advisory_finding_annotations(*audits):
            print(line, flush=True)
        write_advisory_step_summary(*audits)
        for line in untriaged_advisory_annotations(audits[0] if audits else None):
            print(line, flush=True)
        if report.get("status") != "pass":
            failed_checks = [c.get("name") for c in report.get("checks", [])
                             if isinstance(c, dict) and c.get("status") == "fail"]
            last_failed_check = failed_checks[-1] if failed_checks else None
            site_detail = None
            if last_failed_check and last_failed_check.startswith("new-"):
                site_detail = safe_native_site_failure_detail(
                    report.get("failure_output_tail") or "")
            restore_detail = None
            if last_failed_check in ("restore-with-files", "hardened-restore-with-files"):
                restore_log = evidence / (last_failed_check + ".txt")
                try:
                    restore_detail = safe_native_restore_failure_detail(
                        restore_log.read_text())
                except (OSError, UnicodeError):
                    pass
            for line in hosted_failure_annotations(
                    report.get("failure") or "runtime_install failed",
                    last_failed_check, safe_site_detail=site_detail,
                    safe_restore_detail=restore_detail):
                print(line, flush=True)
            if last_failed_check == "built-hrms-editor-security":
                stage_line = hrms_editor_stage_annotation(report.get("failure_output_tail") or "")
                if stage_line:
                    print(stage_line, flush=True)
            if last_failed_check == "browser-desk-hrms-stored-html":
                desk_line = desk_render_stage_annotation(report.get("failure_output_tail") or "")
                if desk_line:
                    print(desk_line, flush=True)
    return 0 if report["status"] == "pass" else 1

if __name__ == "__main__":
    raise SystemExit(main())
