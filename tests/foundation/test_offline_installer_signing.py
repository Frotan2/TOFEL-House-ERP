"""Fail-closed Windows EXE publisher identity and re-installation contracts.

These static checks support, but do not replace, real Authenticode signing,
Windows executable execution, code-signature trust and offline recovery UAT.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
BUILDER = (ROOT / "tools/release/Build Customer Installer.ps1").read_text(encoding="utf-8")
SETUP = (ROOT / "tools/release/windows/CustomerSetup.cs").read_text(encoding="utf-8")


class OfflineInstallerSigningTests(unittest.TestCase):
    def test_unsigned_output_is_explicitly_test_only(self):
        self.assertIn("$manifest.production_authorization -cne 'REJECT'", BUILDER)
        self.assertIn("UNSIGNED TEST INSTALLER ONLY", BUILDER)
        self.assertIn("SigningCertificateThumbprint", BUILDER)
        self.assertIn("Set-AuthenticodeSignature", BUILDER)
        self.assertIn("4294960000", BUILDER)
        signing = BUILDER.index(
            "Set-VerifiedFileSignature $partial $signingCertificate $TimestampServer"
        )
        verification = BUILDER.index(
            "Start-Process -FilePath $partial -ArgumentList '--verify-payload' -Wait -PassThru"
        )
        self.assertLess(signing, verification)
        self.assertLess(verification, BUILDER.index("if ($verification.ExitCode -ne 0)"))
        self.assertLess(BUILDER.index("if ($verification.ExitCode -ne 0)"),
                        BUILDER.index("Publish-VerifiedInstaller $partial $output"))
        publish = BUILDER.split("function Publish-VerifiedInstaller", 1)[1].split(
            "function Get-InstallerSigningCertificate", 1
        )[0]
        self.assertIn("[IO.File]::Move($Source, $Destination)", publish)
        self.assertIn("$code -notin @(32, 33)", publish)
        self.assertIn("$timer.Elapsed.TotalSeconds -ge $TimeoutSeconds", publish)
        self.assertIn("Test-Path -LiteralPath $Destination", publish)
        self.assertNotIn("Move-Item", publish)
        self.assertIn("The assembled Windows installer failed self-verification (exit", BUILDER)
        self.assertIn("$manifest.source_revision", BUILDER)

    def test_downloaded_powershell_scripts_are_signed_before_packaging(self):
        normalize = BUILDER.index("[IO.File]::WriteAllText($scriptFile.FullName, $filtered")
        sign_scripts = BUILDER.index(
            "Set-VerifiedFileSignature $scriptFile.FullName $signingCertificate $TimestampServer"
        )
        package = BUILDER.index("[IO.Compression.ZipFile]::Open($payload")
        self.assertLess(normalize, sign_scripts)
        self.assertLess(sign_scripts, package)
        self.assertIn("-File -Recurse -Filter '*.ps1'", BUILDER[normalize:sign_scripts])
        verification = BUILDER.split("function Set-VerifiedFileSignature", 1)[1].split(
            "\ntry {", 1
        )[0]
        self.assertIn("Get-AuthenticodeSignature -LiteralPath $Path", verification)
        self.assertIn("$null -eq $identity.TimeStamperCertificate", verification)
        self.assertIn("$identity.SignerCertificate.Thumbprint -ine $Certificate.Thumbprint",
                      verification)

    def test_existing_installer_never_reinitializes_a_site(self):
        self.assertIn("bool existing = Directory.Exists(target);", SETUP)
        existing = SETUP.split("if (existing) {", 1)[1].split(
            "Directory.CreateDirectory(parent);", 1)[0]
        # A same-payload retry can request automatic installation only before
        # any local data exists. The real Windows filesystem test exercises
        # the guard with absent, empty, and occupied data directories.
        self.assertIn("Launch(target, sameFactory && !serviceRequested && CanResumeUnclaimedSetup(target));", existing)
        self.assertNotIn("Launch(target, true);", existing)
        guard = SETUP.split("public static bool CanResumeUnclaimedSetup(", 1)[1].split(
            "public static bool HasServicingPayload(", 1)[0]
        self.assertIn("Directory.GetFileSystemEntries(data).Length == 0", guard)
        self.assertIn("FileAttributes.ReparsePoint", guard)
        self.assertIn("catch (Exception) { return false; }", guard)
        self.assertLess(existing.index("FileAttributes.ReparsePoint"),
                        existing.index("CanResumeUnclaimedSetup(target)"))
        servicing = SETUP.split("if (existing) {", 2)[2].split(
            'File.WriteAllText(Path.Combine(extracted, ".payload-sha256")', 1)[0]
        self.assertIn("if (!HasServicingPayload(extracted))", servicing)
        self.assertIn("ServiceExisting(target, extracted, exe);", servicing)
        self.assertIn("Launch(target, false);", servicing)
        self.assertNotIn("Launch(target, true);", servicing)
        self.assertIn("Launch(target, true);", SETUP)

    def test_archive_validation_runs_before_extracting_any_file(self):
        validator = SETUP.split("public static void ExtractPayload(", 1)[1]
        self.assertIn("MaxPayloadEntries", validator)
        self.assertIn("MaxUnpackedBytes - expanded", validator)
        self.assertIn("IsDeviceName(segment)", validator)
        self.assertIn("segment.TrimEnd(' ', '.') != segment", validator)
        self.assertLess(validator.index("foreach (ZipArchiveEntry entry in archive.Entries)"),
                        validator.index("entry.ExtractToFile(path)"))


if __name__ == "__main__":
    unittest.main()
