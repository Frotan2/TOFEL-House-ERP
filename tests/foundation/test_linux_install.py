import contextlib
import io
import os
import stat
import tempfile
from types import SimpleNamespace
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_install as installer

REV = "a" * 40
HASH = "b" * 64
IMAGE = "sha256:" + "c" * 64
MARKER = {"revision": REV, "image_id": IMAGE}
MANIFEST = {"qualification": {"repository": installer.REPOSITORY},
            "image": {"config_digest": IMAGE}}
ARGS = ["install", "--release", "/release", "--revision", REV,
        "--manifest-sha256", HASH, "--synthetic-only", "--wait-seconds", "0"]


class InstallerContract(unittest.TestCase):
    def invoke(self, args):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            status = installer.main(args)
        return status, out.getvalue(), err.getvalue()

    def test_install_orders_verification_before_any_install(self):
        calls = []
        def record(name, value):
            def call(*args, **kwargs):
                calls.append(name)
                return value
            return call
        with patch.object(installer, "doctor", side_effect=record("doctor", ({"gh": "/usr/bin/gh"}, {}))), \
             patch.object(installer.host, "fresh_trial", side_effect=record("guarded-install", MANIFEST)), \
             patch.object(installer, "trial_marker", side_effect=record("marker", MARKER)), \
             patch.object(installer, "wait_ready", side_effect=record("observe", {"status": installer.READY})):
            self.assertEqual(self.invoke(ARGS)[0], 0)
        self.assertEqual(calls, ["doctor", "guarded-install", "marker", "observe"])

    def test_failed_attestation_never_installs_and_hides_output(self):
        with patch.object(installer, "doctor", return_value=({"gh": "/usr/bin/gh"}, {})), \
             patch.object(installer.host, "fresh_trial", side_effect=subprocess.CalledProcessError(
                 1, "gh", output="private-output")), \
             patch.object(installer, "trial_marker") as marker:
            rc, out, err = self.invoke(ARGS)
            self.assertEqual(rc, 1)
            self.assertNotIn("private-output", out + err)
            marker.assert_not_called()

    def test_exact_identity_and_wait_validated_before_host_calls(self):
        for args in (ARGS[:4] + ["main"] + ARGS[5:], ARGS[:-1] + ["1801"]):
            with patch.object(installer, "doctor") as doctor:
                self.assertEqual(self.invoke(args)[0], 1)
                doctor.assert_not_called()

    def test_publisher_bound_to_official_repository_revision_workflow(self):
        with patch.object(installer.host, "assert_trusted_path"), \
             patch.object(installer.host, "run", side_effect=[REV, ""]), \
             patch.object(installer.host, "verify_release", return_value=MANIFEST), \
             patch.object(installer.subprocess, "run") as run:
            self.assertEqual(installer.host.verify_publisher(Path("/release"), HASH, REV, "/usr/bin/gh"), MANIFEST)
            self.assertEqual(run.call_args.args[0], [
                "/usr/bin/gh", "attestation", "verify", "/release/release-manifest.json",
                "--repo", installer.REPOSITORY, "--signer-workflow", installer.WORKFLOW,
                "--source-digest", REV, "--deny-self-hosted-runners"])
            self.assertTrue(run.call_args.kwargs["check"])
            self.assertNotIn("GH_TOKEN", run.call_args.kwargs["env"])

    def test_wrong_gate_repository_refuses_before_gh(self):
        with patch.object(installer.host, "assert_trusted_path"), \
             patch.object(installer.host, "run", side_effect=[REV, ""]), \
             patch.object(installer.host, "verify_release", return_value={
                 "qualification": {"repository": "other/erp"}}), \
             patch.object(installer.subprocess, "run") as run:
            with self.assertRaises(installer.host.QualificationRefused):
                installer.host.verify_publisher(Path("/release"), HASH, REV, "/usr/bin/gh")
            run.assert_not_called()

    def test_status_never_installs_and_pending_is_nonzero(self):
        with patch.object(installer.host, "assert_local_engine"), \
             patch.object(installer, "installation_state", return_value=(MARKER, {})), \
             patch.object(installer, "wait_ready", return_value={"status": "starting"}), \
             patch.object(installer.host, "fresh_trial") as fresh:
            self.assertEqual(self.invoke(["status"])[0], 2)
            fresh.assert_not_called()

    def test_partial_install_is_preserved(self):
        with patch.object(installer, "doctor", side_effect=installer.host.QualificationRefused("existing")), \
             patch.object(installer.host, "fresh_trial") as fresh:
            self.assertEqual(self.invoke(ARGS)[0], 1)
            fresh.assert_not_called()

    def test_topology_failure_prevents_http_probe(self):
        with patch.object(installer.host, "resource_snapshot", return_value={"services": []}), \
             patch.object(installer.host, "service_readiness", return_value="local-services-observed-ready"), \
             patch.object(installer.cutover, "read_container", return_value={}), \
             patch.object(installer.cutover, "assess", return_value={"status": "LOCAL CHECKS BLOCKED"}), \
             patch.object(installer, "probe") as probe:
            result = installer.observe(MARKER)
            self.assertTrue(result["terminal_failure"])
            self.assertNotEqual(result["status"], installer.READY)
            probe.assert_not_called()

    def test_both_probes_required_and_no_production_approval(self):
        with patch.object(installer.host, "resource_snapshot", return_value={"services": []}), \
             patch.object(installer.host, "service_readiness", return_value="local-services-observed-ready"), \
             patch.object(installer.cutover, "read_container", return_value={"image": IMAGE}), \
             patch.object(installer.host, "runtime_dependency_images", return_value={"db": IMAGE, "redis-queue": IMAGE, "redis-cache": IMAGE}), \
             patch.object(installer.cutover, "assess", return_value={"status": "LOCAL CHECKS PASS"}):
            for outcomes, expected in [([True, False], "local-http-pending"), ([True, True], installer.READY)]:
                with patch.object(installer, "probe", side_effect=outcomes):
                    result = installer.observe(MARKER)
                    self.assertEqual(result["status"], expected)
                    self.assertEqual(result["production_authorization"], "REJECT")

    def test_failed_bootstrap_is_terminal(self):
        with patch.object(installer.host, "resource_snapshot", return_value={
            "services": [{"state": "exited", "exit_code": 1, "oom_killed": False}]}), \
             patch.object(installer.host, "service_readiness", return_value="needs-review"):
            self.assertTrue(installer.observe(MARKER)["terminal_failure"])

    @unittest.skipUnless(sys.platform == "linux", "Linux flock contract")
    def test_real_lock_blocks_concurrent_guarded_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "lock"
            real_fstat = os.fstat
            def root_owned(fd):
                st = real_fstat(fd)
                return SimpleNamespace(st_mode=st.st_mode, st_uid=0, st_nlink=st.st_nlink)
            with patch.object(installer.host, "INSTALL_LOCK_DIRECTORY", directory), \
                 patch.object(installer.host.os, "geteuid", return_value=0), \
                 patch.object(installer.host.os, "fstat", side_effect=root_owned), \
                 patch.object(installer.host, "assert_trusted_path"):
                with installer.host.installation_lock():
                    with self.assertRaisesRegex(installer.host.QualificationRefused, "Another"):
                        with installer.host.installation_lock():
                            self.fail("second lock acquired")
                with installer.host.installation_lock():
                    self.assertTrue((directory / "fresh.lock").is_file())
                self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)

    @unittest.skipUnless(sys.platform == "linux", "Linux engine contract")
    def test_old_docker_engine_refused_before_install(self):
        info = {"OSType": "linux", "Architecture": "x86_64",
                "ServerVersion": "27.5.1"}
        with patch.object(installer.host.os, "geteuid", return_value=0), \
             patch.object(installer.host.Path, "stat", return_value=SimpleNamespace(st_mode=stat.S_IFSOCK)), \
             patch.object(installer.host, "docker", return_value=__import__("json").dumps(info)):
            with self.assertRaisesRegex(installer.host.QualificationRefused, "28 or newer"):
                installer.host.assert_local_engine()

    def test_engine_attestation_failure_is_before_any_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(installer.host, "ROOT", root), \
                 patch.object(installer.host, "assert_local_engine"), \
                 patch.object(installer.host, "assert_trusted_path"), \
                 patch.object(installer.host, "trusted_executable", return_value="/usr/bin/gh"), \
                 patch.object(installer.host, "verify_publisher", side_effect=subprocess.CalledProcessError(1, "gh")), \
                 patch.object(installer.host, "docker") as docker:
                with self.assertRaises(subprocess.CalledProcessError):
                    installer.host._fresh_trial(root, HASH, REV)
                docker.assert_not_called()
                self.assertFalse((root / "product" / "data").exists())

    def test_engine_records_failure_checkpoint_and_refuses_repeat(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "product").mkdir()
            data = root / "product" / "data"
            with patch.object(installer.host, "ROOT", root), \
                 patch.object(installer.host, "assert_local_engine", return_value={"MemTotal": 8 * installer.host.GIB}), \
                 patch.object(installer.host, "assert_trusted_path"), \
                 patch.object(installer.host, "trusted_executable", return_value="/usr/bin/gh"), \
                 patch.object(installer.host, "verify_publisher", return_value=MANIFEST), \
                 patch.object(installer.host.os, "fchown"), \
                 patch.object(installer.host, "docker", side_effect=["", "", "", subprocess.CalledProcessError(1, "docker")]):
                with self.assertRaises(subprocess.CalledProcessError):
                    installer.host._fresh_trial(root, HASH, REV)
                progress = installer.host.read_install_progress(data)
                self.assertEqual(progress["stage"], "image-import")
                self.assertNotIn("PASSWORD", json.dumps(progress))
                self.assertFalse((data / ".linux-trial.json").exists())
                self.assertTrue((data / "secrets" / "db.env").exists())
                with self.assertRaises(installer.host.QualificationRefused):
                    installer.host.assert_fresh(data, [], [])

    def test_complete_engine_install_has_durable_matching_marker_and_clean_stdout(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "product").mkdir()
            data = root / "product" / "data"
            manifest = {"image": {"config_digest": IMAGE, "labels": {"version": "synthetic"}}}
            image_inspect = json.dumps([{"Id": IMAGE, "Config": {"Labels": {"version": "synthetic"}},
                                         "Os": "linux", "Architecture": "amd64"}])
            with patch.object(installer.host, "ROOT", root), \
                 patch.object(installer.host, "assert_local_engine", return_value={"MemTotal": 8 * installer.host.GIB}), \
                 patch.object(installer.host, "assert_trusted_path"), \
                 patch.object(installer.host, "trusted_executable", return_value="/usr/bin/gh"), \
                 patch.object(installer.host, "verify_publisher", return_value=manifest), \
                 patch.object(installer.host.os, "fchown"), \
                 patch.object(installer.host, "docker", side_effect=["", "", "", "", image_inspect]), \
                 patch.object(installer.host, "compose") as compose, \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(installer.host._fresh_trial(root, HASH, REV), manifest)
                progress = installer.host.read_install_progress(data)
                marker = json.loads((data / ".linux-trial.json").read_text())
                self.assertEqual(progress["stage"], "complete")
                for key in ("revision", "image_id", "production_authorization"):
                    self.assertEqual(progress[key], marker[key])
                self.assertEqual(out.getvalue(), "")
                self.assertEqual([c.args for c in compose.call_args_list], [
                    ("pull", "db", "redis-cache", "redis-queue"),
                    ("up", "-d", "--no-build", "--pull", "never")])

    def test_checkpoint_failure_does_not_replace_previous_valid_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            with patch.object(installer.host, "assert_trusted_path"):
                installer.host.write_install_progress(data, REV, IMAGE, "configuration")
                with patch.object(installer.host.os, "replace", side_effect=OSError("injected")):
                    with self.assertRaises(OSError):
                        installer.host.write_install_progress(data, REV, IMAGE, "image-import")
                self.assertEqual(installer.host.read_install_progress(data)["stage"], "configuration")
                self.assertEqual([p.name for p in data.iterdir()], [".linux-install-progress.json"])

    def test_checkpoint_atomic_private_and_validated(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            with patch.object(installer.host, "assert_trusted_path"):
                for stage in installer.host.INSTALL_STAGES:
                    installer.host.write_install_progress(data, REV, IMAGE, stage)
                    self.assertEqual(installer.host.read_install_progress(data)["stage"], stage)
                path = data / ".linux-install-progress.json"
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertEqual(list(data.iterdir()), [path])
                value = json.loads(path.read_text())
                value["extra"] = "private"
                path.write_text(json.dumps(value))
                with self.assertRaises(installer.host.QualificationRefused):
                    installer.host.read_install_progress(data)

    def test_partial_checkpoint_status_is_read_only_and_never_ready(self):
        with patch.object(installer.host, "assert_local_engine"), \
             patch.object(installer.host, "read_install_progress", return_value={"stage": "compose-start"}), \
             patch.object(installer, "trial_marker") as marker, \
             patch.object(installer, "wait_ready") as wait:
            rc, out, _ = self.invoke(["status"])
            self.assertEqual(rc, 2)
            self.assertIn("partial-installation-preserved", out)
            marker.assert_not_called()
            wait.assert_not_called()

    def test_complete_checkpoint_must_match_trial_marker(self):
        with patch.object(installer.host, "assert_local_engine"), \
             patch.object(installer.host, "read_install_progress", return_value={
                 "stage": "complete", "revision": "d" * 40, "image_id": IMAGE}), \
             patch.object(installer.os.path, "lexists", return_value=True), \
             patch.object(installer, "trial_marker", return_value=MARKER), \
             patch.object(installer, "wait_ready") as wait:
            self.assertEqual(self.invoke(["status"])[0], 1)
            wait.assert_not_called()

    def test_realtime_probe_rejects_generic_http_success(self):
        from unittest.mock import Mock
        valid = b'0{"sid":"synthetic","upgrades":["websocket"],"pingInterval":25000,"pingTimeout":20000,"maxPayload":1000000}'
        for payload, expected in [(valid, True), (b"<html>OK</html>", False),
                                  (b"0{}", False), (b"0{", False), (b"x" * 4097, False)]:
            conn = Mock()
            conn.getresponse.return_value.status = 200
            conn.getresponse.return_value.read.return_value = payload
            with patch.object(installer.http.client, "HTTPConnection", return_value=conn):
                self.assertEqual(installer.probe("/socket.io/", realtime=True), expected)
                conn.close.assert_called_once()

    def test_runtime_dependency_mismatch_blocks_probes(self):
        with patch.object(installer.host, "resource_snapshot", return_value={"services": []}), \
             patch.object(installer.host, "service_readiness", return_value="local-services-observed-ready"), \
             patch.object(installer.cutover, "read_container", return_value={"image": IMAGE}), \
             patch.object(installer.cutover, "assess", return_value={"status": "LOCAL CHECKS PASS"}), \
             patch.object(installer.host, "runtime_dependency_images", return_value={
                 "db": "sha256:" + "d" * 64, "redis-queue": IMAGE, "redis-cache": IMAGE}), \
             patch.object(installer, "probe") as probe:
            result = installer.observe(MARKER)
            self.assertEqual(result["status"], "local-runtime-image-blocked")
            self.assertTrue(result["terminal_failure"])
            probe.assert_not_called()

    def test_resolve_runtime_dependencies_uses_reviewed_digests_and_linux_platform(self):
        import json
        matrix = json.loads((ROOT / "docs/engineering/foundation-version-matrix.json").read_text())
        refs = {row["name"]: row["image_digest"] for row in matrix["components"]
                if row.get("name") in ("mariadb", "redis")}
        def inspect(*args):
            self.assertEqual(args[:2], ("image", "inspect"))
            ref = args[2]
            self.assertIn(ref, refs.values())
            return json.dumps([{"Id": IMAGE, "Os": "linux", "Architecture": "amd64",
                                "RepoDigests": ["docker.io/library/" + ref]}])
        with patch.object(installer.host, "assert_trusted_path"), \
             patch.object(installer.host, "docker", side_effect=inspect) as docker:
            self.assertEqual(installer.host.runtime_dependency_images(), {
                "db": IMAGE, "redis-queue": IMAGE, "redis-cache": IMAGE})
            self.assertEqual({c.args[-1] for c in docker.call_args_list}, set(refs.values()))
        with patch.object(installer.host, "assert_trusted_path"), \
             patch.object(installer.host, "docker", return_value=json.dumps([{
                 "Id": IMAGE, "Os": "linux", "Architecture": "amd64", "RepoDigests": []}])):
            with self.assertRaises(installer.host.QualificationRefused):
                installer.host.runtime_dependency_images()

    def test_dead_or_unhealthy_services_stop_polling(self):
        for row in ({"state": "dead", "exit_code": 0}, {"state": "running", "health": "unhealthy"},
                    {"state": "exited", "exit_code": 0, "name": installer.host.PROJECT + "-web"}):
            with patch.object(installer.host, "resource_snapshot", return_value={"services": [row]}), \
                 patch.object(installer.host, "service_readiness", return_value="needs-review"):
                self.assertTrue(installer.observe(MARKER)["terminal_failure"])

    def test_wait_zero_observes_once_and_does_not_retry(self):
        with patch.object(installer, "observe", return_value={"status": "starting", "terminal_failure": False}) as observe, \
             patch.object(installer.time, "sleep") as sleep:
            self.assertTrue(installer.wait_ready(MARKER, 0)["wait_timed_out"])
            observe.assert_called_once()
            sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
