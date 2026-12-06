"""Read-only diagnostics and failure isolation for the unified installer."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_install as installer

host = installer.host


class DiagnosticsContract(unittest.TestCase):
    def test_partial_status_works_with_docker_down(self):
        with patch.object(host, "read_install_progress", return_value={"stage": "image-import"}), \
             patch.object(host, "assert_local_engine", side_effect=OSError("daemon unavailable")) as engine, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(installer.main(["status"]), 2)
            self.assertEqual(json.loads(output.getvalue())["status"], "partial-installation-preserved")
            engine.assert_not_called()

    def test_no_marker_is_not_fresh_authorization(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "ROOT", Path(tmp)):
            marker, report = installer.installation_state()
            self.assertIsNone(marker)
            self.assertEqual(report["status"], "no-local-install-marker")
            self.assertEqual(report["production_authorization"], "REJECT")

    def test_complete_checkpoint_without_marker_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "ROOT", Path(tmp)), \
             patch.object(host, "read_install_progress", return_value={"stage": "complete"}):
            with self.assertRaises(host.QualificationRefused):
                installer.installation_state()

    def test_diagnostics_independent_errors_no_sensitive_output(self):
        with patch.object(installer.os, "geteuid", return_value=0), \
             patch.object(installer.sys, "platform", "linux"), \
             patch.object(installer, "os_supported", return_value=False), \
             patch.object(host, "assert_trusted_path"), \
             patch.object(host, "trusted_executable", side_effect=OSError("PRIVATE-PATH")), \
             patch.object(host, "owner_trust_identity", side_effect=ValueError("PRIVATE-KEY")), \
             patch.object(installer, "installation_state", return_value=(None, {
                 "status": "partial-installation-preserved", "checkpoint": {
                     "stage": "configuration", "private": "SECRET"}})), \
             patch.object(host, "assert_local_engine", side_effect=subprocess.CalledProcessError(
                 1, "docker", output="PRIVATE-OUTPUT")), \
             patch.object(host, "fresh_trial") as install:
            result = installer.diagnostic_report()
        self.assertEqual(result["next_action"], "PRESERVE_EXISTING_OR_PARTIAL_INSTALLATION")
        self.assertEqual(result["checks"]["docker_engine"], "BLOCKED")
        self.assertEqual(result["checks"]["supported_os"], "BLOCKED")
        self.assertEqual(result["checkpoint_stage"], "configuration")
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("SECRET", json.dumps(result))
        install.assert_not_called()

    def test_ready_diagnostics_not_release_or_production_approval(self):
        with patch.object(installer.os, "geteuid", return_value=0), \
             patch.object(installer.sys, "platform", "linux"), \
             patch.object(installer, "os_supported", return_value=True), \
             patch.object(host, "assert_trusted_path"), \
             patch.object(host, "trusted_executable"), \
             patch.object(host, "owner_trust_identity"), \
             patch.object(installer, "installation_state", return_value=({"revision": "a"*40}, {
                 "status": "trial-marker-present"})), \
             patch.object(host, "assert_local_engine"), \
             patch.object(host, "runtime_dependency_images"), \
             patch.object(installer, "observe", return_value={"status": installer.READY}):
            result = installer.diagnostic_report()
        self.assertEqual(result["status"], "local-trial-observed-ready")
        self.assertEqual(result["release_verification"], "NOT PERFORMED")
        self.assertEqual(result["production_authorization"], "REJECT")

    def test_fresh_host_preflight_blocked_by_orphans(self):
        with patch.object(installer.os, "geteuid", return_value=0), \
             patch.object(installer.sys, "platform", "linux"), \
             patch.object(installer, "os_supported", return_value=True), \
             patch.object(host, "assert_trusted_path"), \
             patch.object(host, "trusted_executable"), \
             patch.object(host, "owner_trust_identity"), \
             patch.object(installer, "installation_state", return_value=(None, {
                 "status": "no-local-install-marker"})), \
             patch.object(host, "assert_local_engine"), \
             patch.object(host, "runtime_dependency_images"), \
             patch.object(host, "preflight_report", side_effect=host.QualificationRefused("orphan")):
            result = installer.diagnostic_report()
        self.assertEqual(result["status"], "needs-review")
        self.assertEqual(result["checks"]["fresh_host_preflight"], "BLOCKED")

    def test_unauthorized_diagnostics_does_not_inspect_host(self):
        with patch.object(installer.os, "geteuid", return_value=1000), \
             patch.object(host, "assert_local_engine") as engine:
            result = installer.diagnostic_report()
        self.assertEqual(result["next_action"], "USE_AUTHORIZED_LINUX_ADMIN")
        engine.assert_not_called()

    def test_diagnostic_cli_exit_and_json(self):
        with patch.object(installer, "diagnostic_report", return_value={"status": "needs-review"}), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(installer.main(["diagnose"]), 2)
            self.assertEqual(json.loads(output.getvalue())["status"], "needs-review")

    def test_local_doctor_refuses_missing_trust_before_runtime_preflight(self):
        with patch.object(installer.os, "geteuid", return_value=0), \
             patch.object(installer.sys, "platform", "linux"), \
             patch.object(installer, "os_supported", return_value=True), \
             patch.object(host, "assert_trusted_path"), \
             patch.object(host, "trusted_executable"), \
             patch.object(host, "owner_trust_identity", side_effect=OSError("missing")), \
             patch.object(host, "preflight_report") as preflight:
            with self.assertRaises(OSError):
                installer.doctor(owner_signed=True)
        preflight.assert_not_called()



class WizardContract(unittest.TestCase):
    def invoke(self, answers, *, verify_result=0, tty=True):
        with patch.object(installer.os, "geteuid", return_value=0), \
             patch.object(installer.sys, "platform", "linux"), \
             patch.object(installer.sys.stdin, "isatty", return_value=tty), \
             contextlib.redirect_stderr(io.StringIO()) as err, \
             patch.object(installer.sys.stderr, "isatty", return_value=tty), \
             patch("builtins.input", side_effect=answers) as prompt, \
             patch.object(installer, "main", side_effect=[verify_result, 0]) as action:
            result = installer.wizard()
            calls = [call.args[0] for call in action.call_args_list]
            return result, calls, prompt.call_count

    def test_cancel_after_verification_never_installs(self):
        rc, calls, _ = self.invoke(["3", "", "cancel"])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [["verify-local", "--release=/opt/toefl-house-release"]])

    def test_verify_failure_prevents_confirmation_and_install(self):
        rc, calls, prompts = self.invoke(["3", "/release"], verify_result=1)
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [["verify-local", "--release=/release"]])
        self.assertEqual(prompts, 2)

    def test_confirmed_install_routes_to_existing_guarded_engine(self):
        rc, calls, _ = self.invoke(["3", "/release with spaces", "INSTALL TRIAL"])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [
            ["verify-local", "--release=/release with spaces"],
            ["install-local", "--release=/release with spaces", "--synthetic-only"]])

    def test_noninteractive_and_invalid_path_no_action(self):
        self.assertEqual(self.invoke([], tty=False), (1, [], 0))
        self.assertEqual(self.invoke(["3", "relative"])[:2], (2, []))

    def test_diagnostics_menu_is_read_only(self):
        self.assertEqual(self.invoke(["5"])[:2], (0, [["diagnose"]]))


if __name__ == "__main__":
    unittest.main()
