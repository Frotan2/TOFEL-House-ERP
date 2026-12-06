"""npm advisory pin regression for the 2026-12-01 Foundation failure.

The four untriaged npm findings from Foundation run 46712827447 are removed by
raising the reviewed lock overlays to the patched releases, not by triage
labels (2026-10-24 precedent):

- cross-spawn 7.0.3/7.0.6 -> 7.1.0  (npm 1250823, GHSA-ghv9-86vm-4v8m, critical)
- engine.io 6.6.11 -> 6.6.12        (npm 1250824, GHSA-v775-f652-7rv6, high)
- react-router 8.4.0 -> 8.5.1       (npm 1250825, GHSA-2rq8-3rm6-2w8f; npm
                                     1250827, GHSA-qhgm-jj2j-75wj; both high)

The live end-to-end npm bulk advisory evidence for the exact baseline versions
lives in docs/engineering/evidence/sec-deps-01/npm-advisory-remediation-2026-12-01/.
These offline contracts keep the reviewed overlays from silently regressing and
keep every installed copy on the patched release.
"""
import hashlib
import json
import re
from pathlib import Path
import unittest

from tools.foundation.advisory_triage import load_triage

ROOT = Path(__file__).resolve().parents[2]
LOCKS = ROOT / "tools" / "foundation"
EVIDENCE = ROOT / "docs" / "engineering" / "evidence" / "sec-deps-01" / "npm-advisory-remediation-2026-12-01"

# package -> (vulnerable baseline versions, patched resolution, new npm advisory ids)
PATCHED = {
    "cross-spawn": (("7.0.3", "7.0.6", "7.1.0"), "7.1.2", (1250823,)),
    "engine.io": (("6.6.11", "6.6.12"), "6.6.13", (1250824,)),
    "react-router": (("8.4.0",), "8.5.1", (1250825, 1250827)),
}

OVERLAYS = [
    LOCKS / "education-locks" / "frontend" / "yarn.lock",
    LOCKS / "hrms-locks" / "frontend" / "yarn.lock",
    LOCKS / "banking-locks" / "banking" / "yarn.lock",
    LOCKS / "realtime-locks" / "yarn.lock",
]

# Lock entry each overlay must resolve for the remediated packages, if the
# package occurs in that tree at all.
EXPECTED_ENTRIES = {
    "cross-spawn": {
        "education-locks/frontend": ("cross-spawn@^7.0.0:", "7.1.2"),
        "hrms-locks/frontend": ("cross-spawn@^7.0.2, cross-spawn@^7.0.6:", "7.1.2"),
        "banking-locks/banking": ("cross-spawn@^7.0.6:", "7.1.2"),
    },
    "engine.io": {
        "realtime-locks": ("engine.io@6.6.13, engine.io@~6.6.0:", "6.6.13"),
    },
    "react-router": {
        "banking-locks/banking": ("react-router@^8.3.0:", "8.5.1"),
    },
}


def _lock_entries(text: str) -> dict[str, str]:
    """header -> resolved version from a Yarn v1 lockfile."""
    out = {}
    for block in re.split(r"\n\n+", text):
        lines = block.strip("\n").splitlines()
        if not lines or lines[0].startswith((" ", "#")) or not lines[0].endswith(":"):
            continue
        version = next((re.match(r'\s+version "([^"]+)"', line).group(1)
                        for line in lines if re.match(r'\s+version "', line)), None)
        if version:
            out[lines[0][:-1]] = version
    return out


class NpmAdvisoryPinTests(unittest.TestCase):
    def test_realtime_resolution_pins_patched_engine_io(self):
        package = json.loads((LOCKS / "realtime-locks" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["resolutions"]["engine.io"], "6.6.13")
        manifest = json.loads((LOCKS / "realtime-locks" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["fixed_minimums"]["engine.io"], "6.6.13")

    def test_locks_resolve_the_patched_entries(self):
        for name, (_vulnerable, patched, _ids) in PATCHED.items():
            for overlay_key, (header, expected) in EXPECTED_ENTRIES[name].items():
                with self.subTest(package=name, overlay=overlay_key):
                    root = LOCKS / Path(overlay_key)
                    text = (root / "yarn.lock").read_text(encoding="utf-8")
                    self.assertIn(header, text)
                    block = text.split(header, 1)[1].split("\n\n", 1)[0]
                    self.assertIn(f'version "{expected}"', block)

    def test_no_vulnerable_copy_remains_in_any_reviewed_lock_overlay(self):
        for name, (vulnerable, patched, _ids) in PATCHED.items():
            # Exact registry path segment, so "engine.io" cannot match engine.io-parser
            # and "cross-spawn" cannot match unrelated names.
            package_marker = f"/{name}/-/{name}-"
            for overlay in OVERLAYS:
                with self.subTest(package=name, overlay=overlay.parent.name):
                    text = overlay.read_text(encoding="utf-8")
                    for baseline in vulnerable:
                        self.assertNotIn(package_marker + baseline + ".tgz", text)
                    if package_marker in text:
                        self.assertIn(package_marker + patched + ".tgz", text)

    def test_overlay_manifest_digests_match_the_reviewed_files(self):
        for overlay_key in ("education-locks", "hrms-locks", "banking-locks", "realtime-locks"):
            root = LOCKS / overlay_key
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            for relative, hashes in manifest["files"].items():
                with self.subTest(overlay=overlay_key, file=relative):
                    digest = hashlib.sha256((root / relative).read_bytes()).hexdigest()
                    self.assertEqual(digest, hashes["security_sha256"])

    def test_manifest_purposes_document_the_new_finding_ids(self):
        purposes = {
            "education-locks": ("1250823", "GHSA-ghv9-86vm-4v8m"),
            "hrms-locks": ("1250823", "GHSA-ghv9-86vm-4v8m"),
            "banking-locks": ("1250823", "1250825", "1250827",
                              "GHSA-ghv9-86vm-4v8m", "GHSA-2rq8-3rm6-2w8f", "GHSA-qhgm-jj2j-75wj"),
            "realtime-locks": ("1250824", "GHSA-v775-f652-7rv6"),
        }
        for overlay_key, ids in purposes.items():
            manifest = json.loads((LOCKS / overlay_key / "manifest.json").read_text(encoding="utf-8"))
            with self.subTest(overlay=overlay_key):
                for advisory_id in ids:
                    self.assertIn(advisory_id, manifest["purpose"])

    def test_evidence_records_the_bulk_response_for_the_exact_baselines(self):
        bulk = json.loads((EVIDENCE / "npm-advisory-bulk-vulnerable-versions.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(bulk), sorted(PATCHED))
        for name, (vulnerable, patched, new_ids) in PATCHED.items():
            with self.subTest(package=name):
                by_id = {entry["id"]: entry for entry in bulk[name]}
                for advisory_id in new_ids:
                    self.assertIn(advisory_id, by_id)
                    # Every recorded vulnerable range excludes the pinned release.
                    first_fix = {"cross-spawn": "7.1.0", "engine.io": "6.6.12", "react-router": "8.5.1"}[name]
                    self.assertTrue(by_id[advisory_id]["vulnerable_versions"].endswith(f"<{first_fix}"), by_id[advisory_id])
                    self.assertGreaterEqual(_version_tuple(patched), _version_tuple(first_fix))
                self.assertEqual(by_id[new_ids[0]]["url"].rsplit("/", 1)[-1],
                                 {"cross-spawn": "GHSA-ghv9-86vm-4v8m", "engine.io": "GHSA-v775-f652-7rv6",
                                  "react-router": "GHSA-2rq8-3rm6-2w8f"}[name])

    def test_remediation_is_by_pins_not_by_new_triage_labels(self):
        """The four new advisory ids must stay absent from the disposition register.

        A patched release exists inside the existing ranges for all three
        packages, so the finding must disappear from the installed trees
        entirely. The pre-existing cross-spawn ReDoS record (npm 1104664 /
        GHSA-3xgq-45jj-v275, BUILD_ONLY) stays in the immutable register.
        """
        triage = load_triage()
        # The loader normalizes advisory ids via _norm(): uppercase, non-alphanumerics stripped.
        def norm(identifier: str) -> str:
            return re.sub(r"[^A-Z0-9]", "", identifier.upper())
        new_ghsas = {"GHSA-ghv9-86vm-4v8m", "GHSA-v775-f652-7rv6",
                     "GHSA-2rq8-3rm6-2w8f", "GHSA-qhgm-jj2j-75wj"}
        covered = set(triage["by_id"])
        self.assertEqual({norm(g) for g in new_ghsas} & covered, set())
        self.assertIn(norm("GHSA-3xgq-45jj-v275"), covered)
        self.assertEqual(triage["by_id"][norm("GHSA-3xgq-45jj-v275")]["runtime_disposition"], "BUILD_ONLY")



# Second review, same day: Foundation runtime 46735490757 on the integrated
# candidate 9d2c2a8 failed closed on six advisories published later on
# 2026-12-01. Five are removed by real lock uplifts; minimatch 1251034 has no
# release inside its consumer ranges and is the only new BUILD_ONLY record.
WS_OVERLAYS = {
    "realtime-locks": "ws@8.23.1, ws@^8.23.0, ws@~8.11.0:",
    "education-locks/frontend": "ws@8.23.1, ws@~8.11.0:",
    "banking-locks/banking": "ws@8.23.1, ws@~8.17.1:",
    "hrms-locks/frontend": "ws@8.23.1, ws@~8.21.0:",
    "hrms-locks/roster": "ws@8.23.1, ws@~8.21.0:",
}
HRMS_FRONTEND_ENTRIES = {
    "terser@^5.17.4:": ("5.51.4", "5.51.2"),
    "websocket-driver@>=0.5.1:": ("0.8.3", "0.7.5"),
    "websocket-extensions@>=0.2.0:": ("0.3.0", "0.1.4"),
}
REMEDIATED_BY_PINS = {
    "GHSA-37g9-w4hg-h9qr": "1251030", "GHSA-6jpm-p5cq-9q44": "1251040",
    "GHSA-c4gv-fww2-jp3r": "1251024", "GHSA-v36f-rjg3-3v46": "1251025",
    "GHSA-9g4r-f5gq-qjrr": "1251026", "GHSA-7487-9gcw-9w8w": "1251046",
    "GHSA-v674-7268-hvqh": "1251047",
}
DELTA = (ROOT / "docs" / "engineering" / "evidence" / "sec-deps-01"
         / "advisory-delta-2026-12-01" / "delta-dispositions.json")


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


class SecondReviewPinTests(unittest.TestCase):
    def test_every_overlay_resolves_ws_8_23_1_and_no_8_21_3_remains(self):
        for overlay_key, header in WS_OVERLAYS.items():
            with self.subTest(overlay=overlay_key):
                root = LOCKS / Path(overlay_key)
                package = json.loads((root / "package.json").read_text(encoding="utf-8"))
                self.assertEqual(package["resolutions"]["ws"], "8.23.1")
                text = (root / "yarn.lock").read_text(encoding="utf-8")
                entries = _lock_entries(text)
                self.assertEqual(entries.get(header[:-1]), "8.23.1")
                ws_versions = {v for h, v in entries.items() if h.startswith(("ws@", '"ws@'))}
                self.assertEqual(ws_versions, {"8.23.1"})
                self.assertNotIn("/ws/-/ws-8.21.3.tgz", text)

    def test_realtime_fixed_minimum_is_the_first_patched_ws(self):
        manifest = json.loads((LOCKS / "realtime-locks" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["fixed_minimums"]["ws"], "8.23.0")

    def test_hrms_frontend_resolves_patched_terser_and_websocket_driver(self):
        text = (LOCKS / "hrms-locks" / "frontend" / "yarn.lock").read_text(encoding="utf-8")
        entries = _lock_entries(text)
        for header, (patched, vulnerable) in HRMS_FRONTEND_ENTRIES.items():
            with self.subTest(entry=header):
                self.assertEqual(entries.get(header[:-1]), patched)
                name = header.split("@", 1)[0]
                self.assertNotIn(f"/{name}/-/{name}-{vulnerable}.tgz", text)
        self.assertGreaterEqual(_version_tuple(entries["terser@^5.17.4"]), (5, 51, 3))
        self.assertGreaterEqual(_version_tuple(entries["websocket-driver@>=0.5.1"]), (0, 8, 1))
        block = text.split("websocket-driver@>=0.5.1:", 1)[1].split("\n\n", 1)[0]
        self.assertIn('websocket-extensions ">=0.2.0"', block)

    def test_no_other_overlay_carries_terser_or_websocket_driver(self):
        for overlay in OVERLAYS + [LOCKS / "hrms-locks" / "roster" / "yarn.lock"]:
            if overlay.parent.name == "frontend" and overlay.parent.parent.name == "hrms-locks":
                continue
            with self.subTest(overlay=str(overlay.relative_to(LOCKS))):
                text = overlay.read_text(encoding="utf-8")
                self.assertNotIn("/websocket-driver/-/", text)
                self.assertNotIn("/terser/-/terser-5.51.2.tgz", text)

    def test_manifest_purposes_document_the_second_review_ids(self):
        purposes = {
            "education-locks": ("1251030", "GHSA-37g9-w4hg-h9qr"),
            "banking-locks": ("1251030", "GHSA-37g9-w4hg-h9qr"),
            "realtime-locks": ("1251030", "GHSA-37g9-w4hg-h9qr"),
            "hrms-locks": ("1251030", "1251040", "1251024", "1251025", "1251026",
                           "GHSA-37g9-w4hg-h9qr", "GHSA-6jpm-p5cq-9q44", "GHSA-c4gv-fww2-jp3r",
                           "GHSA-v36f-rjg3-3v46", "GHSA-9g4r-f5gq-qjrr"),
        }
        for overlay_key, ids in purposes.items():
            manifest = json.loads((LOCKS / overlay_key / "manifest.json").read_text(encoding="utf-8"))
            with self.subTest(overlay=overlay_key):
                for advisory_id in ids:
                    self.assertIn(advisory_id, manifest["purpose"])

    def test_fixed_advisories_get_no_disposition_and_minimatch_alone_is_scoped(self):
        triage = load_triage()
        def norm(identifier: str) -> str:
            return re.sub(r"[^A-Z0-9]", "", identifier.upper())
        covered = set(triage["by_id"])
        for ghsa, npm_id in REMEDIATED_BY_PINS.items():
            with self.subTest(advisory=ghsa):
                self.assertNotIn(norm(ghsa), covered)
                self.assertNotIn(npm_id, covered)
        record = triage["by_id"][norm("GHSA-c859-jr93-m5j4")]
        self.assertEqual(record["runtime_disposition"], "BUILD_ONLY")
        self.assertEqual(record["source_delta"], "advisory-delta-2026-12-01")
        self.assertIn("1251034", record["aliases"])
        self.assertTrue(record["package"].startswith("npm:minimatch"))
        delta = json.loads(DELTA.read_text(encoding="utf-8"))
        self.assertEqual([a["id"] for pkg in delta["packages"] for a in pkg["advisories"]],
                         ["GHSA-c859-jr93-m5j4"])
        self.assertNotIn("withdraws", delta)

    def test_second_review_evidence_shows_patched_versions_are_clean(self):
        bulk = json.loads((EVIDENCE / "npm-advisory-bulk-second-review.json").read_text(encoding="utf-8"))
        before_ids = {entry["id"] for entries in bulk["before_response"].values() for entry in entries}
        for npm_id in (1251030, 1251040, 1251024, 1251025, 1251026, 1251034):
            self.assertIn(npm_id, before_ids)
        self.assertEqual(set(bulk["after_response"]), {"minimatch"})
        self.assertEqual(bulk["after_request"]["ws"], ["8.23.1"])
        self.assertEqual(bulk["after_request"]["websocket-driver"], ["0.8.3"])
        self.assertEqual(bulk["after_request"]["terser"], ["5.51.4"])


if __name__ == "__main__":
    unittest.main()
