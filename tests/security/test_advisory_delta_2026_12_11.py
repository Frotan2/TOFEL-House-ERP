"""2026-12-11 advisory delta: orjson PYSEC-2026-4403/4405/4406 and css-what 1252497/1252498/1252499.

Replays the exact foundation-runtime failure set (run 48721944371, job
149770214145, SHA bf870b41cdb843af31941abbef3a94377edd9b31) through the
triage loader, and checks the secure_frappe_orjson.py source boundary wiring
across all three install paths.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "foundation"))
import advisory_triage as t  # noqa: E402
import secure_frappe_orjson as boundary  # noqa: E402

DELTA = ROOT / "docs/engineering/evidence/sec-deps-01/advisory-delta-2026-12-11"
REGISTER = ROOT / (
    "docs/engineering/evidence/sec-deps-01/"
    "per-finding-remediation-analysis-2026-09-23.json"
)
CLOSED = {"MITIGATED", "NOT_REACHABLE", "BUILD_ONLY", "DEV_ONLY", "INSTALL_ONLY"}

NPM_CASES = (
    ("1252497", "GHSA-4x64-245j-54h4", "CVE-2026-141401"),
    ("1252498", "GHSA-2xp8-p559-r942", "CVE-2026-141400"),
    ("1252499", "GHSA-9j36-46c5-8qff", "CVE-2026-141399"),
)
PY_CASES = (
    ("PYSEC-2026-4403", "CVE-2026-111182", "GHSA-8w9h-qcf8-jg86", "MITIGATED"),
    ("PYSEC-2026-4405", "CVE-2026-111189", "GHSA-xx49-6mph-j9xm", "NOT_REACHABLE"),
    ("PYSEC-2026-4406", "CVE-2026-120506", "GHSA-x24x-6cph-g679", "MITIGATED"),
)


def _synthetic_npm() -> dict:
    """Mirror the npm bulk response shape the CI audit sends to triage_npm."""
    return {
        "css-what": [
            {
                "id": int(npm_id),
                "url": "https://github.com/advisories/" + ghsa,
                "title": ghsa + ": css-what advisory",
                "severity": "moderate",
            }
            for npm_id, ghsa, _cve in NPM_CASES
        ]
    }


def _synthetic_python() -> list:
    """Mirror the OSV finding shape the CI audit sends to triage_python."""
    return [
        {
            "package": {"name": "orjson", "ecosystem": "PyPI"},
            "version": "3.11.9",
            "id": pysec,
            "aliases": [cve, ghsa],
            "summary": "orjson advisory " + pysec,
            "severity": None,
        }
        for pysec, cve, ghsa, _disp in PY_CASES
    ]


class December11AdvisoryDeltaTests(unittest.TestCase):
    def test_delta_is_loaded_and_dates_this_failure(self):
        triage = t.load_triage()
        self.assertIn("advisory-delta-2026-12-11", triage["deltas"])
        data = json.loads((DELTA / "delta-dispositions.json").read_text(encoding="utf-8"))
        self.assertEqual(data["date"], "2026-12-11")
        self.assertEqual(data["kind"], "additive_advisory_delta_no_register_mutation")
        self.assertIn("48721944371", data["basis"])
        self.assertIn("149770214145", data["basis"])
        self.assertIn("bf870b41cdb843af31941abbef3a94377edd9b31", data["basis"])

    def test_delta_holds_exactly_the_six_ci_advisories(self):
        data = json.loads((DELTA / "delta-dispositions.json").read_text(encoding="utf-8"))
        ids = sorted(
            adv["id"] for pkg in data["packages"] for adv in pkg["advisories"]
        )
        self.assertEqual(
            ids,
            sorted(
                [case[0] for case in NPM_CASES]
                + [case[0] for case in PY_CASES]
            ),
        )

    def test_delta_does_not_redefine_register_or_earlier_deltas(self):
        register = json.loads(REGISTER.read_text(encoding="utf-8"))
        covered = {
            t._norm(adv["id"])
            for pkg in register["packages"]
            for adv in pkg["advisories"]
        }
        for alias in (
            adv.get("aliases") or []
            for pkg in register["packages"]
            for adv in pkg["advisories"]
        ):
            covered.update(t._norm(item) for item in alias if item)
        data = json.loads((DELTA / "delta-dispositions.json").read_text(encoding="utf-8"))
        for pkg in data["packages"]:
            for adv in pkg["advisories"]:
                keys = [t._norm(adv["id"])] + [
                    t._norm(a) for a in adv.get("aliases", []) if a
                ]
                clash = [key for key in keys if key in covered]
                self.assertEqual(clash, [], (pkg["package"], adv["id"], clash))

    def test_every_advisory_is_closed_with_evidence_and_fix_path(self):
        data = json.loads((DELTA / "delta-dispositions.json").read_text(encoding="utf-8"))
        for pkg in data["packages"]:
            for adv in pkg["advisories"]:
                with self.subTest(package=pkg["package"], advisory=adv["id"]):
                    self.assertIn(adv["runtime_disposition"], CLOSED)
                    self.assertTrue(adv["runtime_disposition_evidence"])
                    self.assertTrue(adv["fix_path"])
                    self.assertTrue(adv["summary"])
                    self.assertTrue(adv["vulnerable_range"])
                    self.assertTrue(adv["reviewed_installed_versions"])

    def test_python_replay_resolves_the_exact_ci_orjson_set(self):
        triage = t.load_triage()
        result = t.triage_python(_synthetic_python(), triage)
        self.assertEqual(result["untriaged"], [])
        self.assertEqual(result["closed"], 3)
        self.assertEqual(result["open"], 0)
        by_id = {finding["id"]: finding for finding in result["findings"]}
        for pysec, _cve, _ghsa, disposition in PY_CASES:
            with self.subTest(advisory=pysec):
                self.assertEqual(by_id[pysec]["disposition"], disposition)
                self.assertTrue(by_id[pysec]["pass"])
        self.assertEqual(t.overall_status(py_result=result), "pass")

    def test_python_replay_matches_by_every_alias(self):
        triage = t.load_triage()
        for pysec, cve, ghsa, disposition in PY_CASES:
            for candidate in (pysec, cve, ghsa):
                with self.subTest(candidate=candidate):
                    record = t.disposition_for_finding(
                        triage, package="py:orjson", advisories=[candidate]
                    )
                    self.assertIsNotNone(record)
                    self.assertEqual(record["runtime_disposition"], disposition)
                    self.assertEqual(record["source_delta"], "advisory-delta-2026-12-11")

    def test_npm_replay_resolves_the_exact_ci_css_what_set(self):
        triage = t.load_triage()
        result = t.triage_npm(
            _synthetic_npm(),
            triage,
            installed_versions={"css-what": ["6.1.0"]},
        )
        self.assertEqual(result["untriaged"], [])
        self.assertEqual(result["closed"], 3)
        self.assertEqual(result["open"], 0)
        for finding in result["findings"]:
            self.assertEqual(finding["disposition"], "BUILD_ONLY")
            self.assertTrue(finding["pass"])
        self.assertEqual(t.overall_status(npm_result=result), "pass")

    def test_npm_replay_matches_by_numeric_id_and_ghsa_alias(self):
        triage = t.load_triage()
        for npm_id, ghsa, cve in NPM_CASES:
            for candidate in (npm_id, ghsa, cve):
                with self.subTest(candidate=candidate):
                    record = t.disposition_for_finding(
                        triage, package="css-what", advisories=[candidate],
                        finding_id=candidate,
                    )
                    self.assertIsNotNone(record)
                    self.assertEqual(record["runtime_disposition"], "BUILD_ONLY")

    def test_unreviewed_version_fails_closed_for_build_only(self):
        triage = t.load_triage()
        result = t.triage_npm(
            {"css-what": [_synthetic_npm()["css-what"][0]]},
            triage,
            installed_versions={"css-what": ["99.0.0"]},
        )
        self.assertEqual(len(result["untriaged"]), 1)
        self.assertEqual(result["untriaged"][0]["disposition"], "REGRESSION")
        self.assertEqual(t.overall_status(npm_result=result), "fail")

    def test_combined_ci_failure_set_passes_overall_status(self):
        triage = t.load_triage()
        npm = t.triage_npm(
            _synthetic_npm(), triage, installed_versions={"css-what": ["6.1.0"]}
        )
        py = t.triage_python(_synthetic_python(), triage)
        self.assertEqual(t.overall_status(npm_result=npm, py_result=py), "pass")

    def test_readme_records_the_boundary_and_build_chain(self):
        readme = (DELTA / "README.md").read_text(encoding="utf-8")
        self.assertIn("48721944371", readme)
        self.assertIn("secure_frappe_orjson.py", readme)
        self.assertIn("cssnano", readme)
        self.assertIn("VU#691395", readme)
        self.assertIn("under 200", readme)
        self.assertIn("PYSEC-2026-4404", readme)


class OrjsonBoundaryWiringTests(unittest.TestCase):
    def test_targets_pin_four_pinned_frappe_files_with_full_digests(self):
        self.assertEqual(
            [target.path for target in boundary.TARGETS],
            [
                "frappe/app.py",
                "frappe/utils/data.py",
                "frappe/utils/__init__.py",
                "frappe/utils/safe_exec.py",
            ],
        )
        for target in boundary.TARGETS:
            with self.subTest(target=target.path):
                self.assertRegex(target.upstream_sha256, r"^[0-9a-f]{64}$")
                self.assertRegex(target.reviewed_sha256, r"^[0-9a-f]{64}$")
                self.assertNotEqual(target.upstream_sha256, target.reviewed_sha256)
                self.assertTrue(target.edits)
                for edit in target.edits:
                    self.assertTrue(edit.before)
                    self.assertNotEqual(edit.before, edit.after)

    def test_apply_edits_requires_unique_anchors(self):
        edits = (boundary.TargetEdit(before="alpha\n", after="beta\n"),)
        self.assertEqual(boundary.apply_edits("alpha\n", edits, label="t"), "beta\n")
        with self.assertRaises(ValueError):
            boundary.apply_edits("alpha\nalpha\n", edits, label="t")
        with self.assertRaises(ValueError):
            boundary.apply_edits("gamma\n", edits, label="t")

    def test_helper_refuses_unreviewed_and_missing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            frappe = Path(tmp)
            with self.assertRaises(ValueError):
                boundary.secure_orjson(frappe, verify_only=True)
            target = frappe / "frappe" / "app.py"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"not the pinned upstream content\n")
            with self.assertRaises(ValueError):
                boundary.secure_orjson(frappe)
            with self.assertRaises(ValueError):
                boundary.secure_orjson(frappe, verify_only=True)

    def test_all_three_install_paths_apply_and_verify(self):
        docker = (ROOT / "product/app.Dockerfile").read_text(encoding="utf-8")
        foundation = (ROOT / "tools/foundation/runtime_install.py").read_text(encoding="utf-8")
        native = (ROOT / "tools/native/run_native.py").read_text(encoding="utf-8")
        for source in (docker, foundation, native):
            self.assertIn("secure_frappe_orjson.py", source)
            self.assertIn("--verify", source)
        self.assertIn(
            "COPY tools/foundation/secure_frappe_orjson.py /product/secure_frappe_orjson.py",
            docker,
        )
        self.assertIn("patch-frappe-untrusted-json-boundary", foundation)
        self.assertIn("verify-frappe-untrusted-json-boundary-after-build", foundation)
        self.assertIn("patch-frappe-untrusted-json-boundary", native)
        self.assertIn("verify-final-untrusted-json-boundary", native)

    def test_native_changed_file_allowlist_includes_the_four_targets(self):
        native = (ROOT / "tools/native/run_native.py").read_text(encoding="utf-8")
        self.assertIn(
            "['frappe/app.py', 'frappe/public/js/frappe/ui/sidebar/sidebar.js', "
            "'frappe/utils/__init__.py', 'frappe/utils/data.py', "
            "'frappe/utils/safe_exec.py', 'frappe/utils/weasyprint.py', "
            "'pyproject.toml']",
            native,
        )

    def test_workflow_and_packaging_guards_know_the_helper(self):
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        self.assertIn("!tools/foundation/secure_frappe_orjson.py", dockerignore)
        packaging = (ROOT / "tests/foundation/test_product_packaging.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"tools/foundation/secure_frappe_orjson.py"', packaging)
        product_image = (ROOT / ".github/workflows/product-image.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("- tools/foundation/secure_frappe_orjson.py", product_image)
        native_lifecycle = (ROOT / ".github/workflows/native-lifecycle.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("- tools/foundation/secure_frappe_orjson.py", native_lifecycle)
        foundation_runtime = (ROOT / ".github/workflows/foundation-runtime.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("- tools/foundation/**", foundation_runtime)
        self.assertIn("- docs/engineering/evidence/sec-deps-01/**", foundation_runtime)


if __name__ == "__main__":
    unittest.main()
