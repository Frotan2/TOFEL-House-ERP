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
    "cross-spawn": (("7.0.3", "7.0.6"), "7.1.0", (1250823,)),
    "engine.io": (("6.6.11",), "6.6.12", (1250824,)),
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
        "education-locks/frontend": ("cross-spawn@^7.0.0:", "7.1.0"),
        "hrms-locks/frontend": ("cross-spawn@^7.0.2, cross-spawn@^7.0.6:", "7.1.0"),
        "banking-locks/banking": ("cross-spawn@^7.0.6:", "7.1.0"),
    },
    "engine.io": {
        "realtime-locks": ("engine.io@6.6.12, engine.io@~6.6.0:", "6.6.12"),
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
        self.assertEqual(package["resolutions"]["engine.io"], "6.6.12")
        manifest = json.loads((LOCKS / "realtime-locks" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["fixed_minimums"]["engine.io"], "6.6.12")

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
                    self.assertTrue(by_id[advisory_id]["vulnerable_versions"].endswith(f"<{patched}"), by_id[advisory_id])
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


if __name__ == "__main__":
    unittest.main()
