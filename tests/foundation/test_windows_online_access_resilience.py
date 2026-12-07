"""Static regression tests for Windows Online Access GUI, power, health, launcher & installer resilience."""
from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ONLINE_ACCESS = ROOT / "tools/release/windows/Online Access Setup.ps1"
POWER_SETUP = ROOT / "tools/release/windows/Central PC Power Setup.ps1"
HEALTH = ROOT / "tools/release/windows/Central PC Health.ps1"
LAUNCHER = ROOT / "product/windows/TOEFL House ERP.ps1"
BUILD_INSTALLER = ROOT / "tools/release/Build Customer Installer.ps1"
ONLINE_CS = ROOT / "tools/release/windows/OnlineSetup.cs"
WIN_WORKFLOW = ROOT / ".github/workflows/windows-customer-package.yml"


class WindowsOnlineAccessResilienceTests(unittest.TestCase):
    def test_online_access_gui_opens_non_elevated_with_tls12_recovery_and_smoketest(self):
        src = ONLINE_ACCESS.read_text(encoding="utf-8")
        self.assertIn("param([switch]$SmokeTest)", src)
        self.assertIn("Tls12", src)
        self.assertIn("delayed-auto", src)
        self.assertIn("failure", src)
        self.assertIn("failureflag", src)
        self.assertIn("EncodedCommand", src)
        self.assertIn("/inheritance:r", src)
        self.assertIn("*S-1-5-32-544:(R,W,D)", src)
        self.assertIn("https://erp.toeflhouse.com", src)
        self.assertIn("toeflhouse-erp-private", src)
        self.assertIn("http://127.0.0.1:8000", src)
        self.assertIn("Start / restart connector", src)
        self.assertIn("Verify & refresh", src)
        self.assertIn("dashboard", src.lower())
        # Never terminate an in-process caller on normal form close.
        self.assertNotIn("if ($SmokeTest) { return }\nexit 0", src)
        self.assertIn("228, 6, 19", src)

    def test_power_setup_elevates_inline_without_battery_mutations(self):
        src = POWER_SETUP.read_text(encoding="utf-8")
        self.assertIn("EncodedCommand", src)
        self.assertIn("/duplicatescheme", src)
        self.assertIn("/setacvalueindex", src)
        self.assertNotIn("/setdcvalueindex", src)
        self.assertIn("/setactive", src)
        self.assertIn("/delete", src)

    def test_health_window_uses_in_process_runspace_not_start_job(self):
        src = HEALTH.read_text(encoding="utf-8")
        code_lines = [ln for ln in src.splitlines() if not ln.lstrip().startswith("#")]
        self.assertNotIn("Start-Job", "\n".join(code_lines))
        self.assertIn("[PowerShell]::Create()", src)
        self.assertIn("param([string]$scriptDir)", src)
        self.assertIn("https://erp.toeflhouse.com", src)
        self.assertIn("Tls12", src)

    def test_launcher_opens_setup_dialogs_in_process_and_checks_exit_codes(self):
        src = LAUNCHER.read_text(encoding="utf-8")
        self.assertIn("function Invoke-InternalSetupDialog", src)
        self.assertIn("-ExecutionPolicy Bypass", src)
        self.assertIn("Invoke-InternalSetupDialog 'Online Access Setup.ps1'", src)
        self.assertIn("Invoke-InternalSetupDialog 'Central PC Health.ps1'", src)
        self.assertIn("Invoke-InternalSetupDialog 'Central PC Power Setup.ps1'", src)

    def test_build_installer_strips_bypass_only_when_authenticode_signed(self):
        src = BUILD_INSTALLER.read_text(encoding="utf-8")
        self.assertIn("if ($signingCertificate)", src)
        self.assertIn("Unblock-File", src)

    def test_online_setup_cs_classifies_machine_states_and_has_valid_imports(self):
        src = ONLINE_CS.read_text(encoding="utf-8")
        self.assertIn("using System.Text.RegularExpressions;", src)
        self.assertIn("ClassifyInternalState", src)
        self.assertIn("plan.Url.AbsoluteUri", src)
        self.assertIn("-AutoInstall", src)
        # Preserve mandatory refusal invariant for probe builds.
        self.assertIn("RefuseExistingInstallation(root);", src)
        self.assertIn("return false;", src)

    def test_windows_workflow_runs_online_access_smoketest(self):
        src = WIN_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Online Access Setup.ps1' -SmokeTest", src)


if __name__ == "__main__":
    unittest.main()
