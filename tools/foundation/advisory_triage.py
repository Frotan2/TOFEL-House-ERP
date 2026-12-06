#!/usr/bin/env python3
"""Apply the SEC-DEPS-01 per-finding disposition triage to advisory audit results.

The raw `audit_stack.py` / `audit_frontend.py` tools flag every public
advisory-version match. After SEC-DEPS-01, every match has an explicit
runtime_disposition (MITIGATED / NOT_REACHABLE / BUILD_ONLY / DEV_ONLY /
INSTALL_ONLY / BROWSER_SELF_DENIAL, the last one open by owner decision) recorded in
docs/engineering/evidence/sec-deps-01/per-finding-remediation-analysis-2026-09-23.json.

This loader produces a disposition lookup keyed by advisory id (GHSA /
PYSEC / CVE) that audits can apply to raw findings. A brand-new advisory id
not present in the triage JSON is treated as a REGRESSION so that CI fails
if new vulnerabilities enter the tree without triage; pre-existing matches
resolve to their recorded disposition.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

TRIAGE_JSON = Path(__file__).resolve().parents[2] / \
    "docs/engineering/evidence/sec-deps-01/per-finding-remediation-analysis-2026-09-23.json"

# Dispositions that count as "closed" (technical mitigation or proof of
# non-reachability). OWNER_DECISION_REQUIRED / BLOCKED stay failures.
# BROWSER_SELF_DENIAL is deliberately NOT closed: owner decision OD-2026-10-18-A
# keeps all BROWSER_SELF_DENIAL records open until a runtime check proves each
# premise. The 2026-10-18 review found none of the six upheld as written.
CLOSED_DISPOSITIONS = frozenset((
    "MITIGATED", "NOT_REACHABLE", "BUILD_ONLY", "DEV_ONLY",
    "INSTALL_ONLY",
))
OWNER_OPEN_DISPOSITIONS = frozenset(("BROWSER_SELF_DENIAL",))

# Additive, dated deltas. The 2026-09-23 register is immutable evidence and is
# never edited. Advisories published later enter ONLY as new dated delta files
# (advisory-delta-<YYYY-MM-DD>/delta-dispositions.json), each pointing at the
# same reachability classes with pinned-source evidence. A delta can add new
# advisory ids/aliases but may never redefine an id the register or an earlier
# delta already covers — any collision fails the loader loud, never silently.
DELTA_PATTERN = "advisory-delta-*/delta-dispositions.json"

# Advisory id shape. GHSA-xxxx-xxxx-xxxx, CVE-2024-xxxxx, PYSEC-2026-xxxx,
# and arbitrary npm numeric advisory ids.
ADVISORY_ID_RE = re.compile(
    r"((?:GHSA|CVE|PYSEC)-[0-9a-z]{4}(?:-[0-9a-z]+)+)",
    re.IGNORECASE,
)
NUMERIC_ID_RE = re.compile(r"\b(\d{4,})\b")


def _package_basename(pkg: str) -> str:
    """Drop a version, not the scope in `npm:@scope/name@1.2.3`."""
    if pkg.startswith("npm:") or pkg.startswith("py:"):
        pkg = pkg.split(":", 1)[1]
    if pkg.startswith("@"):
        # The first @ is part of the package name; only a second starts
        # the version. No version may be present in the audit's package key.
        return pkg.rsplit("@", 1)[0].lower() if "@" in pkg[1:] else pkg.lower()
    return pkg.split("@", 1)[0].lower()


def _index_package(by_id: dict, by_pkg: dict, pkg: dict, *, fail_on_covered: bool, source: str) -> int:
    base = _package_basename(pkg["package"])
    entries = by_pkg.setdefault(base, [])
    merged = 0
    for adv in pkg["advisories"]:
        keys = [_norm(adv["id"])] + [_norm(a) for a in adv.get("aliases", []) or [] if a]
        duplicates = [key for key in keys if key and key in by_id]
        if duplicates and fail_on_covered:
            raise SystemExit(f"{source} redefines advisory ids already covered elsewhere: {duplicates}")
        record = {"package": pkg["package"], **adv}
        if source != "register":
            record = {**record, "source_delta": source}
        first = keys[0]
        by_id[first] = record
        # Also index aliases (CVE/GHSA cross refs)
        for key in keys[1:]:
            if key:
                by_id.setdefault(key, record)
        entries.append(record)
        merged += 1
    return merged


def load_triage(path: Path | None = None, *, include_deltas: bool = True) -> dict[str, Any]:
    """Return {advisory_id: disposition record}, plus the package index.

    Merges additive, dated delta registers (never modifying the immutable
    2026-09-23 base). Deltas may only *add* advisory ids; redefinition of a
    covered id — from any source, including two deltas — raises immediately.
    """
    path = path or TRIAGE_JSON
    data = json.loads(path.read_text())
    by_id: dict[str, dict[str, Any]] = {}
    by_pkg: dict[str, list[dict[str, Any]]] = {}
    for pkg in data["packages"]:
        _index_package(by_id, by_pkg, pkg, fail_on_covered=False, source="register")
    deltas: list[str] = []
    merged = 0
    withdrawals: list[dict[str, Any]] = []
    if include_deltas:
        for delta_path in sorted(path.parent.glob(DELTA_PATTERN)):
            delta_data = json.loads(delta_path.read_text())
            source = delta_path.parent.name
            for pkg in delta_data["packages"]:
                merged += _index_package(by_id, by_pkg, pkg, fail_on_covered=True, source=source)
            for item in delta_data.get("withdraws", []) or []:
                withdrawals.append({**item, "source_delta": source})
            deltas.append(source)
        for item in withdrawals:
            _apply_withdrawal(by_id, item)
    return {"by_id": by_id, "by_package": by_pkg, "totals": data.get("totals", {}),
            "deltas": deltas, "delta_advisories": merged, "withdrawals": withdrawals}


# A withdrawal can only tighten a covered record. It moves the record to a non-closed
# disposition and keeps the original, so an invalid closure cannot pass the gate silently.
WITHDRAWAL_TARGETS = frozenset(("BLOCKED", "OWNER_DECISION_REQUIRED"))


def _apply_withdrawal(by_id: dict[str, dict[str, Any]], item: dict[str, Any]) -> None:
    key = _norm(item.get("id"))
    record = by_id.get(key)
    if record is None:
        raise SystemExit(f"{item.get('source_delta')} withdraws unknown advisory id: {item.get('id')}")
    if item.get("package") and _package_basename(str(item["package"])) != _package_basename(str(record["package"])):
        raise SystemExit(f"{item.get('source_delta')} withdraws {item.get('id')} for a different package")
    target = item.get("to")
    if target not in WITHDRAWAL_TARGETS:
        raise SystemExit(f"{item.get('source_delta')} withdraw target must be one of {sorted(WITHDRAWAL_TARGETS)}")
    if not item.get("erratum") or not item.get("reason"):
        raise SystemExit(f"{item.get('source_delta')} withdrawal of {item.get('id')} needs erratum and reason")
    record["withdrawn_from"] = record["runtime_disposition"]
    record["withdrawn_by"] = {"source_delta": item["source_delta"], "erratum": item["erratum"],
                              "reason": item["reason"]}
    record["runtime_disposition"] = target


def _extract_ids(text: str) -> list[str]:
    if not text:
        return []
    out: list[str] = []
    for m in ADVISORY_ID_RE.finditer(text):
        out.append(_norm(m.group(1)))
    for m in NUMERIC_ID_RE.finditer(text):
        out.append(m.group(1))
    return out


def _norm(aid: str | None) -> str:
    if not aid:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(aid).upper())


def disposition_for_finding(triage: dict[str, Any], *, package: str,
                            advisories: list[str] | None = None,
                            finding_id: str | None = None) -> dict[str, Any] | None:
    """Return the disposition record covering one finding, or None if untriaged.

    npm advisories are keyed by numeric id (string) inside the npm bulk
    response; OSV/PyPI returns GHSA/CVE/PYSEC ids; we also look in alias
    fields and advisory titles.
    """
    candidates: list[str] = []
    if finding_id:
        candidates.append(_norm(str(finding_id)))
    if advisories:
        for aid in advisories:
            # Accept both raw GHSA/CVE/PYSEC strings (already shaped like an
            # id, with or without dashes) and arbitrary text that might embed
            # an id (e.g. advisory URLs). Only run the regex extractor when the
            # string contains characters outside the id alphabet; otherwise
            # normalize the id directly so we don't double-strip dashes on a
            # value that is already a normalized id.
            aid_s = str(aid)
            if re.fullmatch(r"[A-Z0-9\-]+", aid_s, re.IGNORECASE) and (
                    aid_s.upper().startswith(("GHSA", "CVE", "PYSEC"))
                    or aid_s.isdigit()):
                candidates.append(_norm(aid_s))
            else:
                candidates.extend(_extract_ids(aid_s))
    title_ids = _extract_ids(package or "")
    # A GHSA can affect multiple packages with *different* evidence and
    # dispositions. Never close a finding with another package's record just
    # because its advisory ID (or CVE alias) matches. The by_id index is kept
    # for collision detection, but it cannot decide package-scoped triage.
    entries = triage["by_package"].get(_package_basename(package or ""), [])
    for c in [*candidates, *title_ids]:
        for entry in entries:
            if c == _norm(entry["id"]) or c in {
                    _norm(alias) for alias in entry.get("aliases", []) or []}:
                return entry
    return None


# Owner-accepted residual risks. Each entry is one (package, advisory id) pair and the owner decision that
# authorizes it. The override applies only when that decision exists in docs/owner-decisions.json and says ACCEPT.
# The finding stays visible and is reported as OWNER_ACCEPTED_RISK. It is NOT closed and NOT fixed; the reason
# is a residual the owner accepted. The 2026-09-23 register is never edited.
ACCEPTED_DISPOSITION = "OWNER_ACCEPTED_RISK"
OWNER_ACCEPTED_RISKS: dict[tuple[str, str], str] = {
    # showdown <=2.1.0 ReDoS. No patched version. Compensating control: input cap (secure_markdown.py).
    ("showdown", "GHSARMMHP597PPVV"): "OD-2026-10-20-A",
    # @tiptap/core 2.27.3 mergeAttributes prototype issue. Fixed only in 3.30.4 (major upgrade, not taken).
    ("@tiptap/core", "GHSACP6Q959QF8RH"): "OD-2026-10-19-B",
}
OWNER_DECISIONS_PATH = Path(__file__).resolve().parents[2] / "docs/owner-decisions.json"


def _owner_accepts(decision_id: str) -> bool:
    try:
        decisions = json.loads(OWNER_DECISIONS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    for entry in decisions.get("domain_gate_decisions", []):
        if entry.get("id") == decision_id:
            return "ACCEPT" in str(entry.get("decision", "")).upper()
    return False


def owner_accepted_override(rec: dict[str, Any], package: str) -> dict[str, Any]:
    """Return rec unchanged, or a copy marked OWNER_ACCEPTED_RISK for an authorized pair only."""
    if rec.get("runtime_disposition") not in OWNER_OPEN_DISPOSITIONS:
        return rec
    key = (_package_basename(package), _norm(rec.get("id")))
    decision = OWNER_ACCEPTED_RISKS.get(key)
    if not decision or not _owner_accepts(decision):
        return rec
    return {**rec, "runtime_disposition": ACCEPTED_DISPOSITION,
            "runtime_disposition_evidence": (
                f"Owner-accepted residual risk under {decision}. Register record (immutable) still reads "
                f"{rec.get('runtime_disposition')}. Not closed, not fixed. " + str(rec.get("runtime_disposition_evidence") or ""))}


def triage_npm(advisories: dict, triage: dict[str, Any] | None = None, *,
               installed_versions: dict[str, list[str]] | None = None) -> dict:
    """Apply triage to a raw npm advisory response.

    Returns {"findings": [...], "untriaged": [...], "closed": n, "open": n}.
    Each finding has package/id/severity/disposition/disposition_evidence,
    and `pass` (True when disposition is closed).
    """
    triage = triage or load_triage()
    findings: list[dict] = []
    untriaged: list[dict] = []
    closed = 0
    accepted = 0
    for pkg, matches in (advisories or {}).items():
        for adv in matches:
            ids = [str(adv.get("id"))]
            url = adv.get("url") or ""
            title = adv.get("title") or ""
            ids.extend(_extract_ids(url))
            ids.extend(_extract_ids(title))
            rec = disposition_for_finding(triage, package=pkg, advisories=ids,
                                          finding_id=str(adv.get("id")))
            if rec is not None and "reviewed_installed_versions" in rec:
                # The build-only proof applies only to the reviewed complete
                # inventory. An unknown version or missing evidence must fail.
                observed = set((installed_versions or {}).get(pkg, []))
                reviewed = set(rec["reviewed_installed_versions"])
                if not observed or not observed.issubset(reviewed):
                    rec = None
            if rec is not None:
                rec = owner_accepted_override(rec, pkg)
            out = {"package": pkg, "id": adv.get("id"), "url": url,
                   "title": title, "severity": adv.get("severity")}
            if rec is None:
                out["disposition"] = "REGRESSION"
                out["pass"] = False
                untriaged.append(out)
            else:
                out["disposition"] = rec["runtime_disposition"]
                out["disposition_evidence"] = rec.get("runtime_disposition_evidence")
                out["pass"] = rec["runtime_disposition"] in CLOSED_DISPOSITIONS
                if out["pass"]:
                    closed += 1
                elif rec["runtime_disposition"] == ACCEPTED_DISPOSITION:
                    accepted += 1
            findings.append(out)
    return {"findings": findings, "untriaged": untriaged,
            "closed": closed, "accepted": accepted,
            "open": len(findings) - closed - accepted}


def triage_python(findings: list[dict], triage: dict[str, Any] | None = None) -> dict:
    """Apply triage to an OSV Python findings list.

    OSV entries have {package: {ecosystem, name}, version, id, aliases, ...}.
    """
    triage = triage or load_triage()
    out_findings: list[dict] = []
    untriaged: list[dict] = []
    closed = 0
    accepted = 0
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        pkg_obj = f.get("package") if isinstance(f.get("package"), dict) else {}
        pkg = pkg_obj.get("name", "") or (f.get("package") if isinstance(f.get("package"), str) else "")
        ids = [f.get("id")] + list(f.get("aliases") or [])
        rec = disposition_for_finding(
            triage, package="py:" + pkg,
            advisories=[str(x) for x in ids if x],
            finding_id=f.get("id"))
        if rec is not None:
            rec = owner_accepted_override(rec, "py:" + pkg)
        out = {"package": pkg, "id": f.get("id"), "version": f.get("version"),
               "aliases": f.get("aliases", []), "summary": f.get("summary")}
        if rec is None:
            out["disposition"] = "REGRESSION"
            out["pass"] = False
            untriaged.append(out)
        else:
            out["disposition"] = rec["runtime_disposition"]
            out["disposition_evidence"] = rec.get("runtime_disposition_evidence")
            out["pass"] = rec["runtime_disposition"] in CLOSED_DISPOSITIONS
            if out["pass"]:
                closed += 1
            elif rec["runtime_disposition"] == ACCEPTED_DISPOSITION:
                accepted += 1
        out_findings.append(out)
    return {"findings": out_findings, "untriaged": untriaged,
            "closed": closed, "accepted": accepted,
            "open": len(out_findings) - closed - accepted}


def overall_status(*, npm_result: dict | None = None,
                   py_result: dict | None = None) -> str:
    """Return "pass" when all triaged findings are closed and no regressions exist."""
    npm = npm_result or {"findings": [], "untriaged": [], "open": 0}
    py = py_result or {"findings": [], "untriaged": [], "open": 0}
    if npm["untriaged"] or py["untriaged"]:
        return "fail"
    if npm["open"] or py["open"]:
        return "fail"
    return "pass"
