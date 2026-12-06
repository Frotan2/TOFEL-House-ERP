import hashlib
import importlib.util
from pathlib import Path
import tempfile
import io
import tarfile
from datetime import datetime, timezone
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

    def test_release_checks_exact_matrix_and_regular_files(self):
        from tools.release.verify_ci_gates import (
            LINUX_WORKFLOWS, evaluate_gate_runs, make_gate_evidence,
        )
        revision = "a" * 40
        labels = {"org.toefl-house.source-revision": revision,
                  "org.toefl-house.release-version": "test-1",
                  "org.toefl-house.source-eol": "lf-v1"}
        rows = [{"path": path, "head_sha": revision, "id": i + 1,
                 "run_attempt": 1, "created_at": datetime.now(timezone.utc).isoformat(),
                 "status": "completed", "conclusion": "success"}
                for i, path in enumerate(LINUX_WORKFLOWS)]
        q = make_gate_evidence(evaluate_gate_runs(rows, revision, None, target="linux"),
                               "example/erp", target="linux")
        matrix_hash, dependencies = host.dependency_manifest(ROOT)
        layer = b"synthetic test layer"
        config = json.dumps({"os": "linux", "architecture": "amd64",
                             "config": {"Labels": labels},
                             "rootfs": {"type": "layers", "diff_ids": [
                                 "sha256:" + hashlib.sha256(layer).hexdigest()]}}).encode()
        config_hash = hashlib.sha256(config).hexdigest()
        config_name = config_hash + ".json"
        archive_manifest = json.dumps([{"Config": config_name, "RepoTags": [host.TAG],
                                        "Layers": ["layer.tar"]}]).encode()
        with tempfile.TemporaryDirectory() as d:
            release = Path(d)
            archive = release / "toefl-house-erp-app.tar"
            with tarfile.open(archive, "w") as tar:
                for name, payload in (("manifest.json", archive_manifest),
                                      (config_name, config), ("layer.tar", layer)):
                    info = tarfile.TarInfo(name)
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
            evidence = release / "ci-gates.json"
            evidence.write_text(json.dumps(q))
            manifest = {
                "schema_version": 1, "product": "TOEFL House ERP",
                "release_target": "linux", "version": "test-1",
                "release_status": "TEST PACKAGE - NO REAL DATA",
                "production_authorization": "REJECT", "source_revision": revision,
                "provider_attestation": {"type": "GitHub Actions artifact attestation",
                                         "required_for_delivery": True},
                "dependency_matrix_sha256": matrix_hash, "dependencies": dependencies,
                "image": {"tag": host.TAG, "archive": "product/release/toefl-house-erp-app.tar",
                          "size_bytes": archive.stat().st_size, "sha256": host.digest(archive),
                          "labels": labels, "config_digest": "sha256:" + config_hash},
                "qualification": {"evidence": "product/release/ci-gates.json",
                                  "source_revision": revision, "real_owner_linux": "NOT_VERIFIED",
                                  "sha256": host.digest(evidence), "gates": q["gates"],
                                  "scope": q["scope"], "repository": q["repository"]},
            }
            path = release / "release-manifest.json"

            def verify(value):
                path.write_text(json.dumps(value))
                return host.verify_release(release, host.digest(path), revision)

            self.assertEqual(verify(manifest), manifest)
            for key, value in (("dependency_matrix_sha256", "0" * 64),
                               ("dependencies", []), ("provider_attestation", {}),
                               ("schema_version", True), ("version", "../invalid"),
                               ("image", []), ("qualification", [])):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    verify({**manifest, key: value})
            self.assertEqual(verify(manifest), manifest)
            moved = release / "original.tar"
            archive.rename(moved)
            try:
                archive.symlink_to(moved)
            except OSError:
                self.skipTest("symlink creation unavailable")
            with self.assertRaises(ValueError):
                host.verify_release(release, host.digest(path), revision)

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


    def test_capacity_profiles_do_not_authorize_production(self):
        for gib, expected in [(2, "below-trial-minimum"), (4, "lightweight-trial"),
                              (8, "standard-trial"), (16, "higher-capacity-trial")]:
            with self.subTest(gib=gib):
                self.assertEqual(host.capacity_profile(gib * host.GIB), expected)

    def test_preflight_reports_existing_storage_without_mutating(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "product" / "data").mkdir(parents=True)
            with patch.object(host, "ROOT", root), \
                 patch.object(host, "assert_local_engine", return_value={}), \
                 patch.object(host, "assert_trusted_path"), \
                 patch.object(host, "docker", return_value="") as docker:
                with self.assertRaisesRegex(host.QualificationRefused, "Existing or partial"):
                    host.preflight_report()
                self.assertEqual([call.args[:2] for call in docker.call_args_list],
                                 [("volume", "ls"), ("ps", "-a")])
                self.assertTrue((root / "product" / "data").is_dir())

    def test_preflight_fresh_report_is_advisory_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            info = {"MemTotal": 4 * host.GIB, "NCPU": 2, "DockerRootDir": str(root)}
            with patch.object(host, "ROOT", root), \
                 patch.object(host, "assert_local_engine", return_value=info), \
                 patch.object(host, "assert_trusted_path"), \
                 patch.object(host, "docker", return_value=""):
                report = host.preflight_report()
            self.assertEqual(report["profile"], "lightweight-trial")
            self.assertEqual(report["production_authorization"], "REJECT")
            self.assertFalse((root / "product").exists())

    def test_service_readiness_fails_closed(self):
        services = []
        for name in ("bootstrap", "web", "worker", "scheduler", "socketio", "db",
                     "redis-queue", "redis-cache"):
            services.append({"name": host.PROJECT + "-" + name,
                             "state": "exited" if name == "bootstrap" else "running",
                             "health": "not configured" if name in {
                                 "bootstrap", "worker", "scheduler"} else "healthy",
                             "oom_killed": False, "exit_code": 0})
        report = {"services": services, "missing_services": []}
        self.assertEqual(host.service_readiness(report), "local-services-observed-ready")
        services[1]["health"] = "not configured"
        self.assertEqual(host.service_readiness(report), "needs-review")
        services[1]["health"] = "starting"
        self.assertEqual(host.service_readiness(report), "starting")
        services[1]["health"] = "healthy"
        services[2]["oom_killed"] = True
        self.assertEqual(host.service_readiness(report), "needs-review")
        services[2]["oom_killed"] = None
        self.assertEqual(host.service_readiness(report), "needs-review")
        services[2]["oom_killed"] = False
        services[2]["exit_code"] = False
        self.assertEqual(host.service_readiness(report), "needs-review")
        services[2]["exit_code"] = 0
        services[2]["health"] = "unknown"
        self.assertEqual(host.service_readiness(report), "needs-review")
        services[2]["health"] = "not configured"
        report["unrecognized_services"] = [host.PROJECT + "-unexpected"]
        self.assertEqual(host.service_readiness(report), "needs-review")
        report["unrecognized_services"] = []
        services.pop()
        self.assertEqual(host.service_readiness(report), "incomplete")


class LightweightLinuxProfile(unittest.TestCase):
    def test_preserves_required_services_and_database_encoding(self):
        profile = host.lightweight_override()["services"]
        self.assertEqual(set(profile), {"web", "db"})
        self.assertEqual(profile["web"]["environment"]["ERP_WEB_WORKERS"], "1")
        self.assertIn("--character-set-server=utf8mb4", profile["db"]["command"])
        self.assertIn("--collation-server=utf8mb4_unicode_ci", profile["db"]["command"])
        self.assertIn("--innodb-buffer-pool-size=128M", profile["db"]["command"])
        self.assertNotIn("mem_limit", profile["db"])

    def test_compose_override_is_exact_or_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "product" / "data"
            data.mkdir(parents=True)
            path = data / ".linux-compose-profile.json"
            self.assertEqual(len(host.compose_files(root)), 2)
            path.write_text(json.dumps(host.lightweight_override()))
            with patch.object(host, "assert_trusted_path") as trust:
                self.assertEqual(host.compose_files(root)[-1], str(path))
                trust.assert_called_once_with(path)
                path.write_text('{"services":{"db":{"command":["unsafe"]}}}')
                with self.assertRaises(host.QualificationRefused):
                    host.compose_files(root)
