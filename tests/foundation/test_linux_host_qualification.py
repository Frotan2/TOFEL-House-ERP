import importlib.util
from pathlib import Path
import tempfile
import json
from unittest.mock import patch
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("linux_host", ROOT / "tools/deployment/linux_host.py")
host = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(host)


class LinuxHostQualification(unittest.TestCase):
    def test_fresh_preserves_partial_directory_and_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "data"
            host.assert_fresh(data, [], [])
            data.mkdir()
            with self.assertRaises(ValueError):
                host.assert_fresh(data, [], [])
            data.rmdir()
            data.symlink_to(Path(d) / "missing")
            with self.assertRaises(ValueError):
                host.assert_fresh(data, [], [])

    def test_orphaned_volume_and_container_refused(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "data"
            for volumes, containers in [
                (["toefl-house-erp_db-data"], []),
                ([], ["toefl-house-erp-web"]),
            ]:
                with self.assertRaises(ValueError):
                    host.assert_fresh(data, volumes, containers)

    def test_bad_trusted_identity_refused_before_file_access(self):
        with self.assertRaises(ValueError):
            host.verify_release(Path("/nonexistent"), "untrusted", "a" * 40)
        with self.assertRaises(ValueError):
            host.verify_release(Path("/nonexistent"), "a" * 64, "main")

    def test_mismatched_manifest_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "release-manifest.json").write_text("{}")
            with self.assertRaises(ValueError):
                host.verify_release(p, "a" * 64, "b" * 40)

    def test_no_production_or_destructive_actions(self):
        code = (ROOT / "tools/deployment/linux_host.py").read_text()
        for forbidden in ('"down"', '"rm"', '"prune"', '"activate.py"', '"--build"'):
            self.assertNotIn(forbidden, code)
        self.assertIn('"--no-build", "--pull", "never"', code)
        self.assertIn('"--synthetic-only"', code)

    def test_resources_do_not_start_or_inspect_secrets(self):
        calls = []
        def fake_docker(*args, **kwargs):
            calls.append(args)
            if args[0] == "ps":
                return "toefl-house-erp-web\nunrelated\n"
            if args[0] == "inspect":
                return json.dumps({"Status": "running", "OOMKilled": False,
                                   "Health": {"Status": "healthy",
                                              "Log": ["private diagnostics"]}})
            if args[0] == "stats":
                return json.dumps({"Name": "toefl-house-erp-web",
                                   "CPUPerc": "2%", "MemUsage": "1GiB / 4GiB",
                                   "PrivateField": "not safe to export"})
            raise AssertionError("Unexpected command")
        with patch.object(host, "assert_local_engine") as check, \
             patch.object(host, "docker", side_effect=fake_docker):
            report = host.resource_snapshot()
        check.assert_called_once_with(trial_capacity=False)
        self.assertEqual(report["services"][0]["health"], "healthy")
        self.assertNotIn("private diagnostics", json.dumps(report))
        self.assertNotIn("PrivateField", json.dumps(report))
        self.assertIn("toefl-house-erp-db", report["missing_services"])
        self.assertEqual([c[0] for c in calls], ["ps", "inspect", "stats"])
