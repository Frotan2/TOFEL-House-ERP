#!/usr/bin/env python3
"""Bound untrusted orjson parsing in the pinned Frappe checkout (SEC-DEPS-01).

orjson 3.11.9 (locked via the pinned Frappe pyproject ``orjson~=3.11.5``)
carries three advisories with no fixed upstream release as of 2026-12-11:

* PYSEC-2026-4403 (CVE-2026-111182, GHSA-8w9h-qcf8-jg86): ``orjson.loads``
  key-cache hash-collision poisoning. A colliding attacker key parsed in one
  request can silently mis-assign fields for later parses in the same
  process. Trail of Bits' remediation guidance is to move untrusted-input
  loads to the stdlib json parser, which has no shared key cache.
* PYSEC-2026-4405 (CVE-2026-111189, GHSA-xx49-6mph-j9xm): ``orjson.loads``
  use-after-free when handed a released ``memoryview``. Every call site in
  the pinned stack passes ``str``/``bytes`` only, and the Server Script
  sandbox exposes no ``memoryview`` builtin, so no reachable site feeds the
  vulnerable argument shape (see the 2026-12-11 advisory delta evidence).
* PYSEC-2026-4406 (CVE-2026-120506, GHSA-x24x-6cph-g679): ``orjson.dumps``
  out-of-bounds write on closing-bracket capacity checks compiled out via
  ``debug_assert`` on sufficiently deep array nesting. CERT/CC VU#691395
  interim guidance is to keep nesting under 200 levels; this tool's patched
  loader enforces ``UNTRUSTED_JSON_MAX_DEPTH = 199`` on every
  attacker-supplied parse, so hostile input cannot reach the response
  ``orjson.dumps`` path with a hostile depth.

This tool rewrites exactly four files in the disposable Frappe checkout at
the pinned product revision (frappe 988e54f3, v16.33.1):

* ``frappe/app.py`` - ``make_form_dict`` parses raw HTTP JSON request
  bodies with the bounded stdlib loader.
* ``frappe/utils/data.py`` - defines ``untrusted_json_loads`` and routes
  ``validate_json_string`` / ``parse_json`` through it.
* ``frappe/utils/__init__.py`` - ``get_safe_filters`` (desk/API filters)
  and ``safe_json_loads`` (ERPNext Serial No settings) use the loader.
* ``frappe/utils/safe_exec.py`` - the Server Script ``SAFE_ORJSON.loads``
  namespace uses the loader.

Input digests must match either the pinned upstream file (apply) or the
reviewed output (verify). Any other content is refused. Nothing is
resolved or downloaded here. Remaining ``orjson.loads`` sites in the
pinned checkout (module-file import, installed-apps global, internal
``as_json`` round-trips) parse only operator-controlled data and are
enumerated in docs/engineering/evidence/sec-deps-01/
advisory-delta-2026-12-11/README.md.
"""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TargetEdit:
    """One replacement that must occur exactly once in the target file."""

    before: str
    after: str


@dataclass(frozen=True)
class TargetFile:
    """A pinned upstream file, its reviewed patched digest, and the edits."""

    path: str
    upstream_sha256: str
    reviewed_sha256: str
    edits: tuple[TargetEdit, ...]


TARGETS: tuple[TargetFile, ...] = (
    TargetFile(
        path="frappe/app.py",
        upstream_sha256="1e910e76bcbf596dc708dbd4d8f682f6a6e37368971afcca5f4512efeaa845f9",
        reviewed_sha256="628598eef755a2e6954ca4296540d2c5597bdbd0d547da1e9388e04be43bcf64",
        edits=(
            TargetEdit(
                before=(
                    "import orjson\n"
                    "from werkzeug.exceptions import HTTPException, NotFound\n"
                ),
                after=(
                    "import json\n"
                    "from werkzeug.exceptions import HTTPException, NotFound\n"
                ),
            ),
            TargetEdit(
                before=(
                    "if request_data and request.is_json:\n"
                    "\t\ttry:\n"
                    "\t\t\targs = orjson.loads(request_data)\n"
                    "\t\texcept orjson.JSONDecodeError:\n"
                    "\t\t\tfrappe.throw(_(\"Invalid request body\"), frappe.DataError)\n"
                ),
                after=(
                    "if request_data and request.is_json:\n"
                    "\t\ttry:\n"
                    "\t\t\targs = untrusted_json_loads(request_data)\n"
                    "\t\texcept ValueError:\n"
                    "\t\t\tfrappe.throw(_(\"Invalid request body\"), frappe.DataError)\n"
                ),
            ),
            TargetEdit(
                before="from frappe.utils.data import escape_html\n",
                after=(
                    "from frappe.utils.data import escape_html, "
                    "untrusted_json_loads\n"
                ),
            ),
        ),
    ),
    TargetFile(
        path="frappe/utils/data.py",
        upstream_sha256="432faeec793c21a62085e311979ac6201b31b1cc0cee9e7310b6d75053063d24",
        reviewed_sha256="743ff72e2939f8677468c33bce2d4d76053c767797ed27c74851a7e3a2af7049",
        edits=(
            TargetEdit(
                before=(
                    "def validate_json_string(string: str) -> None:\n"
                    "\ttry:\n"
                    "\t\torjson.loads(string)\n"
                ),
                after=(
                    "#: SEC-DEPS-01 (orjson PYSEC-2026-4406, CERT/CC VU#691395): parsed\n"
                    "#: attacker input nested at or beyond this many levels is refused so it\n"
                    "#: can never reach the orjson.dumps response path. CERT/CC interim\n"
                    "#: guidance is to keep JSON nesting under 200 levels.\n"
                    "UNTRUSTED_JSON_MAX_DEPTH = 199\n"
                    "\n"
                    "\n"
                    "def _reject_json_constant(name: str):\n"
                    "\t# Match orjson's strict JSON: no NaN / Infinity literals.\n"
                    "\traise json.JSONDecodeError(\"Invalid JSON constant: \" + name, \"\", 0)\n"
                    "\n"
                    "\n"
                    "def _json_depth_exceeds(value, limit: int) -> bool:\n"
                    "\t# Iterative walk: a hostile structure must not exhaust the interpreter\n"
                    "\t# stack while it is being measured (orjson PYSEC-2026-4406).\n"
                    "\tstack = [(value, 1)]\n"
                    "\twhile stack:\n"
                    "\t\tnode, depth = stack.pop()\n"
                    "\t\tif depth > limit:\n"
                    "\t\t\treturn True\n"
                    "\t\tif isinstance(node, dict):\n"
                    "\t\t\tstack.extend((item, depth + 1) for item in node.values())\n"
                    "\t\telif isinstance(node, list):\n"
                    "\t\t\tstack.extend((item, depth + 1) for item in node)\n"
                    "\treturn False\n"
                    "\n"
                    "\n"
                    "def untrusted_json_loads(string):\n"
                    "\t\"\"\"Strict, depth-bounded JSON parse for attacker-supplied strings.\n"
                    "\n"
                    "\torjson 3.11.9 is affected by PYSEC-2026-4403 (loads key-cache hash\n"
                    "\tcollision poisoning), PYSEC-2026-4405 (loads released-memoryview use\n"
                    "\tafter free) and PYSEC-2026-4406 (dumps out-of-bounds write). Stdlib json\n"
                    "\tparses the same documents without a shared key cache, and this wrapper\n"
                    "\tadds orjson's strict constant handling plus the nesting bound that keeps\n"
                    "\tattacker-shaped input off the PYSEC-2026-4406 dumps path.\n"
                    "\t\"\"\"\n"
                    "\ttry:\n"
                    "\t\tvalue = json.loads(string, parse_constant=_reject_json_constant)\n"
                    "\texcept (json.JSONDecodeError, RecursionError) as exc:\n"
                    "\t\traise json.JSONDecodeError(\"Invalid JSON\", \"\", 0) from exc\n"
                    "\tif _json_depth_exceeds(value, UNTRUSTED_JSON_MAX_DEPTH):\n"
                    "\t\traise json.JSONDecodeError(\n"
                    "\t\t\t\"JSON nesting exceeds the reviewed depth bound\", \"\", 0)\n"
                    "\treturn value\n"
                    "\n"
                    "\n"
                    "def validate_json_string(string: str) -> None:\n"
                    "\ttry:\n"
                    "\t\tuntrusted_json_loads(string)\n"
                ),
            ),
            TargetEdit(
                before=(
                    "\tif isinstance(val, str):\n"
                    "\t\tval = orjson.loads(val)\n"
                ),
                after=(
                    "\tif isinstance(val, str):\n"
                    "\t\tval = untrusted_json_loads(val)\n"
                ),
            ),
        ),
    ),
    TargetFile(
        path="frappe/utils/__init__.py",
        upstream_sha256="38add6b24e51727c56002dbe84fc7bce7269aa606265813a2d44a896b7556d85",
        reviewed_sha256="709766520b3ec88630dbceec983f5fd29a584ab3a444886cf2ecb2541e892464",
        edits=(
            TargetEdit(
                before=(
                    "def get_safe_filters(filters):\n"
                    "\ttry:\n"
                    "\t\tparsed = orjson.loads(filters)\n"
                ),
                after=(
                    "def get_safe_filters(filters):\n"
                    "\ttry:\n"
                    "\t\t# SEC-DEPS-01: filters arrive from desk/API requests; parse them\n"
                    "\t\t# with the strict depth-bounded loader, never the orjson shared\n"
                    "\t\t# key cache (PYSEC-2026-4403).\n"
                    "\t\tfrom frappe.utils.data import untrusted_json_loads\n"
                    "\t\tparsed = untrusted_json_loads(filters)\n"
                ),
            ),
            TargetEdit(
                before=(
                    "def safe_json_loads(*args):\n"
                    "\tresults = []\n"
                    "\n"
                    "\tfor arg in args:\n"
                    "\t\ttry:\n"
                    "\t\t\targ = orjson.loads(arg)\n"
                ),
                after=(
                    "def safe_json_loads(*args):\n"
                    "\t# SEC-DEPS-01: ERPNext Serial No exclusion settings feed this parser\n"
                    "\t# (PYSEC-2026-4403); keep it off the orjson shared key cache.\n"
                    "\tfrom frappe.utils.data import untrusted_json_loads\n"
                    "\n"
                    "\tresults = []\n"
                    "\n"
                    "\tfor arg in args:\n"
                    "\t\ttry:\n"
                    "\t\t\targ = untrusted_json_loads(arg)\n"
                ),
            ),
        ),
    ),
    TargetFile(
        path="frappe/utils/safe_exec.py",
        upstream_sha256="2a86cdc80f81b672b7babd2adb783213f0aa619f9229a6cff293c3cdfa35a1d5",
        reviewed_sha256="0503d7f08b1788a6fc70a67bb9955a4b9749d57faeb6323fd4d6f4dc920745bf",
        edits=(
            TargetEdit(
                before=(
                    "SAFE_ORJSON = NamespaceDict(loads=orjson.loads, dumps=orjson.dumps)\n"
                ),
                after=(
                    "SAFE_ORJSON = NamespaceDict(loads=frappe.utils.data."
                    "untrusted_json_loads, dumps=orjson.dumps)\n"
                ),
            ),
        ),
    ),
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def apply_edits(text: str, edits: tuple[TargetEdit, ...], *, label: str) -> str:
    """Apply every edit, refusing any anchor that is not unique."""
    for index, edit in enumerate(edits):
        count = text.count(edit.before)
        if count != 1:
            raise ValueError(
                "%s anchor %d must occur exactly once (found %d)"
                % (label, index, count)
            )
        text = text.replace(edit.before, edit.after)
    return text


def secure_orjson(frappe: Path, *, verify_only: bool = False) -> str:
    """Apply (or verify) the untrusted-loads boundary in the Frappe checkout.

    Returns "applied", "already-applied" or "verified". Raises ValueError on
    any content that is neither the pinned upstream nor the reviewed output.
    """
    results: list[str] = []
    for target in TARGETS:
        path = frappe / target.path
        if path.is_symlink() or not path.is_file():
            raise ValueError(
                "orjson boundary target is missing or not a regular file: "
                + target.path
            )
        current = path.read_bytes()
        digest = _sha256(current)
        if digest == target.reviewed_sha256:
            results.append("verified" if verify_only else "already-applied")
            continue
        if verify_only:
            raise ValueError(
                "orjson boundary is not applied to %s (digest %s)"
                % (target.path, digest)
            )
        if digest != target.upstream_sha256:
            raise ValueError(
                "orjson boundary refused: unreviewed %s content (digest %s)"
                % (target.path, digest)
            )
        patched = apply_edits(
            current.decode("utf-8"), target.edits, label=target.path
        ).encode("utf-8")
        if _sha256(patched) != target.reviewed_sha256:
            raise ValueError(
                "orjson boundary output for %s does not match the reviewed digest"
                % target.path
            )
        path.write_bytes(patched)
        if _sha256(path.read_bytes()) != target.reviewed_sha256:
            raise ValueError(
                "orjson boundary write verification failed: " + target.path
            )
        results.append("applied")
    if verify_only:
        return "verified"
    if all(item == "already-applied" for item in results):
        return "already-applied"
    return "applied"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("frappe", type=Path, help="Frappe app directory (apps/frappe)")
    parser.add_argument("--verify", action="store_true", help="verify only; never write")
    args = parser.parse_args()
    print("orjson boundary: " + secure_orjson(args.frappe, verify_only=args.verify))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
