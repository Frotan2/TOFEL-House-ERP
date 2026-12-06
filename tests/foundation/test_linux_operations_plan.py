from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_backup_plan as backup  # noqa: E402
import linux_cutover_evidence as cutover  # noqa: E402


class BackupPlanTests(unittest.TestCase):
    def setUp(self):
        self.policy = {
            "configured": True, "status": "CONFIGURED",
            "schedule_time": "02:30", "retention_versions": 3,
            "retention_behavior": "Preserve all valid backup sets",
            "policy_hash": "a" * 64, "recovery_key_sha256": "b" * 64,
        }
        self.now = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)

    def test_kabul_schedule_rolls_to_next_day_at_exact_time(self):
        plan = backup.schedule_plan(self.policy, self.now)
        self.assertEqual(plan["next_kabul"], "2026-12-03T02:30:00+04:30")
        self.assertEqual(plan["systemd_on_calendar_candidate"], "*-*-* 02:30:00 Asia/Kabul")
        self.assertEqual(plan["timer_installation"], "NOT AUTHORIZED")
        self.assertEqual(plan["retention_execution"], "DISABLED")

    def test_owner_off_or_incomplete_is_blocked(self):
        for policy in ({"configured": False, "status": "OFF"}, {}):
            self.assertEqual(backup.schedule_plan(policy, self.now)["status"], "BLOCKED")

    def test_policy_rejects_invalid_schedule_retention_and_hash(self):
        for key, value in (("schedule_time", "25:00"), ("retention_versions", True),
                           ("retention_versions", 1), ("policy_hash", "fake"),
                           ("retention_behavior", "Delete everything")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                backup.schedule_plan(dict(self.policy, **{key: value}), self.now)

    def test_only_read_owner_policy(self):
        with patch.object(backup, "compose", return_value='{"configured":false}') as command:
            self.assertFalse(backup.current_policy()["configured"])
        command.assert_called_once_with(
            "exec", "-T", "web", "/build/tools/bin/bench", "--site", backup.SITE,
            "execute", "toefl_house.operations.owner_configuration.current_backup_policy")


class CutoverEvidenceTests(unittest.TestCase):
    image = "sha256:" + "a" * 64

    def fixture(self, stopped=False):
        result = {}
        for service in cutover.SERVICES:
            result[service] = {
                "state": "exited" if stopped or service == "bootstrap" else "running",
                "restart": "no" if stopped or service == "bootstrap" else "unless-stopped",
                "exit_code": 0, "oom_killed": False,
                "image": self.image, "network": "toefl-house-erp_default",
                "networks": ["toefl-house-erp_default"],
                "ports": {p: [{"HostIp": ip, "HostPort": port} for ip, port in bindings]
                          for p, bindings in cutover.EXPECTED_PORTS.get(service, {}).items()},
            }
        return result

    def test_local_success_never_authorizes_production(self):
        report = cutover.assess(self.fixture(), self.image, "destination-trial")
        self.assertEqual(report["status"], "LOCAL CHECKS PASS")
        self.assertEqual(report["production_authorization"], "REJECT")
        self.assertEqual(report["source_fencing"], "REQUIRES INDEPENDENT VERIFICATION")

    def test_source_restarting_or_running_refused(self):
        observed = self.fixture(stopped=True)
        self.assertEqual(cutover.assess(observed, self.image, "source-stopped")["status"],
                         "LOCAL CHECKS PASS")
        observed["worker"]["restart"] = "unless-stopped"
        observed["db"]["state"] = "running"
        self.assertEqual(len(cutover.assess(observed, self.image, "source-stopped")["problems"]), 2)

    def test_public_ports_and_wrong_image_blocked(self):
        observed = self.fixture()
        observed["web"]["ports"]["8000/tcp"][0]["HostIp"] = "0.0.0.0"
        observed["db"]["network"] = "host"
        observed["worker"]["image"] = "sha256:" + "b" * 64
        self.assertEqual(len(cutover.assess(observed, self.image, "destination-trial")["problems"]), 3)

    def test_missing_or_extra_service_is_blocked(self):
        observed = self.fixture()
        del observed["db"]
        observed["another"] = {}
        self.assertEqual(len(cutover.assess(observed, self.image, "destination-trial")["problems"]), 2)

    def test_trial_refuses_failed_bootstrap_oom_and_missing_process_evidence(self):
        for service, key, value in (
            ("bootstrap", "exit_code", 1),
            ("web", "oom_killed", True),
            ("worker", "exit_code", None),
            ("bootstrap", "restart", "always"),
        ):
            with self.subTest(service=service, key=key):
                observed = self.fixture()
                observed[service][key] = value
                report = cutover.assess(observed, self.image, "destination-trial")
                self.assertEqual(report["status"], "LOCAL CHECKS BLOCKED")
                self.assertEqual(report["production_authorization"], "REJECT")

    def test_container_observation_includes_process_result_without_secrets(self):
        values = ["exited", self.image, "no", "bridge", None, 1, False, {"bridge": {"IPAddress": "private"}}]
        with patch.object(cutover, "docker", return_value=" ".join(
                json.dumps(value) for value in values)):
            result = cutover.read_container("bootstrap")
        self.assertEqual(result["exit_code"], 1)
        self.assertIs(result["oom_killed"], False)
        self.assertEqual(result["ports"], {})
        self.assertEqual(result["networks"], ["bridge"])
        self.assertNotIn("private", json.dumps(result))

    def test_destination_rejects_extra_network_and_restart_drift(self):
        for key, value in (
            ("network", "bridge"),
            ("networks", ["toefl-house-erp_default", "extra"]),
            ("networks", []),
            ("restart", "no"),
        ):
            with self.subTest(key=key):
                observed = self.fixture()
                observed["web"][key] = value
                self.assertEqual(cutover.assess(observed, self.image, "destination-trial")["status"],
                                 "LOCAL CHECKS BLOCKED")
