"""Static contract checks; physical Windows acceptance remains mandatory."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class CentralLaptopContracts(unittest.TestCase):
    def test_windows_features_reboot_before_vendor_installs(self):
        source = (ROOT / "product/windows/Prepare This PC.ps1").read_text(encoding="utf-8-sig")
        assert source.index("Enable-WindowsOptionalFeature") < source.index("$paths = @{}")
        assert source.index("if ($restart) { exit 3010 }") < source.index("Invoke-WebRequest")
        assert "if ($restart) { exit 3010 }\n    }\n    if ($needs.docker)" in source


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
        assert online.index("RefuseExistingInstallation(root);") < online.index("OnlineDownloader.Download(plan, root, worker)")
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
