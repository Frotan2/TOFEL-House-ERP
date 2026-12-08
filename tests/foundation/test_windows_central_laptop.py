"""Static contract checks; physical Windows acceptance remains mandatory."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class CentralLaptopContracts(unittest.TestCase):
    def test_windows_features_reboot_before_vendor_installs(self):
        source = (ROOT / "product/windows/Prepare This PC.ps1").read_text(encoding="utf-8-sig")
        # Verify the actual staged loop rather than its obsolete two-pass map.
        feature = source.index("Enable-WindowsOptionalFeature")
        reboot = source.index("if ($restart) { exit 3010 }", feature)
        loop = source.index("foreach ($entry in $entries)", reboot)
        download = source.index("Receive-PrerequisiteFile $uri $path", loop)
        verify = source.index("Get-VerifiedPrerequisite $entry $path", download)
        wsl = source.index("if ($entry.key -eq 'wsl')", verify)
        docker = source.index("'--backend=wsl-2'", wsl)
        vendor_reboot = source.index("if ($process.ExitCode -eq 3010) { exit 3010 }", docker)
        assert feature < reboot < loop < download < verify < wsl < docker < vendor_reboot
        assert source.index("@{ key = 'wsl';") < source.index("@{ key = 'docker';")
        assert "if (-not $needs[$entry.key]) { continue }" in source[loop:download]
        assert "if ($process.ExitCode -notin @(0, 3010))" in source[wsl:docker]
        assert "if ($process.ExitCode -notin @(0, 3010))" in source[docker:vendor_reboot]
        assert source[vendor_reboot:].startswith("if ($process.ExitCode -eq 3010) { exit 3010 }\n    }")


    def test_single_install_route_and_connector_are_separate_from_database(self):
        setup = (ROOT / "tools/release/windows/CustomerSetup.cs").read_text(encoding="utf-8-sig")
        assert setup.index("!ConfirmFreshInstallation()") < setup.index("Directory.CreateDirectory(parent)")
        assert 'Name = "InstallSetup"' in setup
        assert 'DialogResult = DialogResult.OK' in setup
        assert "ChooseInstallationMode()" not in setup
        assert "CreateStaffShortcut" not in setup
        assert "RadioButton" not in setup
        assert "SupportsEmbeddedServicing()" in setup
        guide = (ROOT / "docs/INSTALL-NEW-INSTITUTE-PC.md").read_text(encoding="utf-8")
        assert "Staff use a browser" in guide
        online = (ROOT / "tools/release/windows/OnlineSetup.cs").read_text(encoding="utf-8")
        # Both download and process launch must revalidate the initially
        # selected route; unsigned builds still refuse existing installations.
        download = online.index("OnlineDownloader.Download(plan, root, worker)")
        worker = online[online.index("worker.DoWork +="):download]
        assert "RequireSameRoute();" in worker
        launch = online[online.index("worker.RunWorkerCompleted +="):online.index("start.Click +=")]
        assert launch.index("RequireSameRoute();") < launch.index("Process.Start(")
        recheck = online.split("private void RequireSameRoute()", 1)[1].split("private static void RefuseLinkedRoutePath", 1)[0]
        assert "DetermineRoute(root, plan) != existing" in recheck
        assert "throw new InvalidDataException" in recheck
        route = online.split("private static bool DetermineRoute(", 1)[1].split("[STAThread]", 1)[0]
        unsigned, signed = route.split("#else", 1)
        assert "#if INTERNAL_ONLINE_SETUP || TEST_BUILD" in unsigned
        assert "RefuseExistingInstallation(root);" in unsigned
        assert "return false;" in unsigned
        assert "InstallerTrust.VerifySignedInstaller(Application.ExecutablePath, plan.Signer);" in signed
        assert signed.index("VerifySignedInstaller") < signed.index("return managed;")
        refusal = online.split("private static void RefuseExistingInstallation(", 1)[1].split("private static bool DetermineRoute", 1)[0]
        assert "DetectInstallation(root, Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), false);" in refusal
        detection = online.split("private static bool DetectInstallation(", 1)[1].split("private static void RefuseExistingInstallation(", 1)[0]
        assert "if (managed && !allowManagedUpdate)" in detection
        assert "Existing portable ERP data was detected" in detection
        assert "RefuseLinkedRoutePath(target);" in detection
        assert online.index("CheckHostCapacity(plan, root);") < online.index("OnlineDownloader.Download(plan, root, worker)")
        connector = (ROOT / "tools/release/windows/Online Access Setup.ps1").read_text(encoding="utf-8-sig")
        assert "Get-FileHash" in connector
        assert "UseSystemPasswordChar = $true" in connector
        assert "Get-PastedTunnelToken $tokenBox.Text" in connector
        assert "Test-TunnelToken $token" in connector
        assert "service install " in connector
        assert "Get-ConnectorService" in connector
        assert "cloudflare.com/" in connector
        assert "2026.11.2" in connector
        assert "555b46c85582461d189cac30d14ad05480d612613801be9f110b8ce08c5b2113" in connector

    def test_compact_view_and_power_safety(self):
        launcher = (ROOT / "product/windows/TOEFL House ERP.ps1").read_text(encoding="utf-8-sig")
        assert "function Set-OwnerView" in launcher
        assert "Advanced settings and support" in launcher
        power = (ROOT / "tools/release/windows/Central PC Power Setup.ps1").read_text(encoding="utf-8-sig")
        assert "/duplicatescheme" in power
        assert "/setacvalueindex" in power
        assert "/setdcvalueindex" not in power
        assert "/setactive" in power
        assert "/delete" in power
        assert "if ($SmokeTest)" in power
