"""Cloud receipts cannot qualify Windows delivery, and vice versa."""
from datetime import datetime, timezone
from pathlib import Path
import unittest

from tools.release.verify_ci_gates import (
    REQUIRED_WORKFLOWS, LINUX_WORKFLOWS, evaluate_gate_runs,
    make_gate_evidence, validate_gate_evidence,
)

SHA = "a" * 40
REPO = "example/erp"
ROOT = Path(__file__).resolve().parents[2]


def runs(workflows):
    return [{"path": path, "head_sha": SHA, "id": i + 1, "run_attempt": 1,
             "created_at": datetime.now(timezone.utc).isoformat(),
             "status": "completed", "conclusion": "success"}
            for i, path in enumerate(workflows)]


class LinuxReleaseProfile(unittest.TestCase):
    def test_platform_receipts_are_not_interchangeable(self):
        for target, workflows, other in (
                ("linux", LINUX_WORKFLOWS, "windows"),
                ("windows", REQUIRED_WORKFLOWS, "linux")):
            report = evaluate_gate_runs(runs(workflows), SHA, None, target=target)
            self.assertEqual(report["status"], "passed")
            evidence = make_gate_evidence(report, REPO, target=target)
            self.assertEqual(evidence["production_authorization"], "REJECT")
            validate_gate_evidence(evidence, SHA, target=target)
            with self.assertRaises(ValueError):
                validate_gate_evidence(evidence, SHA, target=other)

    def test_linux_contract_cannot_be_replaced_by_windows(self):
        report = evaluate_gate_runs(runs(REQUIRED_WORKFLOWS), SHA, None, target="linux")
        self.assertEqual(report["status"], "pending")
        rows = runs(LINUX_WORKFLOWS)
        rows[-1]["conclusion"] = "failure"
        self.assertEqual(evaluate_gate_runs(rows, SHA, None, target="linux")["status"], "failed")

    def test_cloud_artifact_precedes_optional_windows_delivery(self):
        workflow = (ROOT / ".github/workflows/product-image.yml").read_text()
        self.assertIn('--target linux --timeout 3600 --scope-ref', workflow)
        self.assertIn("TOEFL-House-ERP-Linux-", workflow)
        self.assertIn("inputs.target == 'windows'", workflow)
        host = (ROOT / "tools/deployment/linux_host.py").read_text()
        self.assertIn('target="linux"', host)
        self.assertIn('m.get("release_target") == "linux"', host)
