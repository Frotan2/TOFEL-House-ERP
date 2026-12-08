"""Windows delivery finalization contracts (Agent 4 scope).

Covers the Windows installer/launcher, Start/Stop/Repair lifecycle, package
integrity and exact-version checks, updater failure semantics and customer
onboarding documents. These are static, Linux-safe contracts: they pin the
fail-closed wording and ordering that a nontechnical operator depends on.
They do not substitute for real Windows + Docker Desktop qualification.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / "product" / "windows"


def read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


INSTALL = read_utf8(WINDOWS / "Install TOEFL House ERP.cmd")
START = read_utf8(WINDOWS / "Start TOEFL House ERP.cmd")
STOP = read_utf8(WINDOWS / "Stop TOEFL House ERP.cmd")
REPAIR = read_utf8(WINDOWS / "Repair TOEFL House ERP.cmd")
GUI = read_utf8(WINDOWS / "TOEFL House ERP.ps1")
WORKER = read_utf8(WINDOWS / "Run TOEFL House ERP.ps1")
CHECK_PC = read_utf8(WINDOWS / "Check This PC.ps1")
FRESH_PREFLIGHT = read_utf8(WINDOWS / "Test Fresh Installation.ps1")
EXISTING_PREFLIGHT = read_utf8(WINDOWS / "Test Existing Installation.ps1")
VERIFY = read_utf8(WINDOWS / "Verify Package Image.ps1")
PS1_PACKAGER = read_utf8(WINDOWS / "Prepare Customer Package.ps1")
PY_PACKAGER = read_utf8(ROOT / "tools" / "release" / "create_customer_package.py")
FACTORY_BUILDER = read_utf8(ROOT / "tools" / "release" / "Build Customer Installer.ps1")
FACTORY_DARI_GUIDE = "Factory Owner Guide - Dari.md"
FACTORY_HTTPS_GUIDE = "Factory Private HTTPS Setup.md"
UPDATE = read_utf8(WINDOWS / "Update TOEFL House ERP.ps1")
CATALOG = json.loads(read_utf8(WINDOWS / "updater-strings.json"))
HANDBOOK = read_utf8(WINDOWS / "OWNER HANDBOOK.txt")
OWNER_GUIDE = read_utf8(WINDOWS / "OWNER ACCEPTANCE GUIDE.txt")
DAILY_GUIDE = read_utf8(WINDOWS / "DAILY USE GUIDE.txt")

CUSTOMER_CMDS = (("Install", INSTALL), ("Start", START),
                 ("Stop", STOP), ("Repair", REPAIR))
CUSTOMER_PS1 = (("GUI", GUI), ("worker", WORKER), ("Check This PC", CHECK_PC),
                ("fresh preflight", FRESH_PREFLIGHT),
                ("existing preflight", EXISTING_PREFLIGHT),
                ("verifier", VERIFY), ("updater", UPDATE))


def code_lines(script: str) -> str:
    """CMD source without REM comments (comments may discuss FOR freely)."""
    kept = []
    for line in script.splitlines():
        if re.match(r"(?i)^\s*rem(\s|$)", line):
            continue
        kept.append(line)
    return "\n".join(kept)


class InstalledImageIdentityTests(unittest.TestCase):
    def test_factory_install_records_loaded_image_before_starting_compose(self):
        self.assertIn("-VerifyLoadedImage -RecordFactoryImage", INSTALL)
        self.assertLess(INSTALL.index("-RecordFactoryImage"), INSTALL.index("docker compose up -d --no-build"))
        self.assertIn("installed-image-identity.json", VERIFY)
        self.assertIn("[IO.File]::Move($temporaryIdentity, $Path)", VERIFY)
        self.assertIn("-CreateOnly:$RecordFactoryImage", VERIFY)
        self.assertIn("The verified installed-image record is missing", VERIFY)

    def test_start_requires_pinned_image_id_not_just_labels(self):
        self.assertIn('Verify Package Image.ps1" -VerifyLoadedImage', START)
        self.assertIn("$identity.image_id -cne [string]$loaded.Id", VERIFY)
        self.assertIn("Loaded Docker image does not match the recorded", VERIFY)
        self.assertIn("journal.phase -cne 'completed'", VERIFY)
        self.assertIn("journal.version -cne $releaseVersion", VERIFY)

    def test_signed_update_records_identity_before_marking_completed(self):
        self.assertLess(UPDATE.index("-RecordSignedUpdateImage -ExpectedUpdatedImageId"),
                        UPDATE.index('Set-JournalState "completed" $Check.Version'))
        self.assertIn("Set-JournalState \"recovery-required\" $Check.Version", UPDATE)
        self.assertIn("[IO.File]::Replace($temporaryIdentity, $Path, $identityBackup)", VERIFY)
        self.assertIn("Test-InstalledIdentityContents -Path $Path -Contents $Contents", VERIFY)
        self.assertIn("if ($committed -and [IO.File]::Exists($identityBackup))", VERIFY)

    def test_factory_repair_refuses_signed_update_journal(self):
        self.assertIn(r"if exist data\updates\journal.json goto :updaterepairhold", REPAIR)
        self.assertLess(REPAIR.index(r"if exist data\updates\journal.json goto :updaterepairhold"),
                        REPAIR.index(r'docker load -i "release\toefl-house-erp-app.tar"'))

    def test_repair_must_not_mutate_protected_activation_acls(self):
        self.assertIn(r"if not exist data\activation\installed-image-identity.json goto :failed", REPAIR)
        self.assertNotIn("icacls data\\activation", REPAIR.lower())
        self.assertNotIn("mkdir data\\activation", REPAIR.lower())
        self.assertIn("-VerifyLoadedImage", REPAIR)

    def test_daily_start_must_not_mutate_protected_activation_acls(self):
        self.assertNotIn("icacls data\\activation", START.lower())
        self.assertNotIn("mkdir data\\activation", START.lower())
        self.assertIn("-VerifyLoadedImage", START)
        self.assertLess(START.index("-VerifyLoadedImage"), START.index("docker compose up -d --no-build"))


class DailyAccessTests(unittest.TestCase):
    def test_daily_link_is_separate_from_management(self):
        vbs = read_utf8(ROOT / "TOEFL House ERP.vbs")
        shortcut = read_utf8(WINDOWS / "Create ERP Desktop Shortcut.ps1")
        self.assertIn('command = command & " -DailyOpen"', vbs)
        self.assertIn('"--manage"', vbs)
        self.assertIn("TOEFL House ERP - Management.lnk", shortcut)
        self.assertIn("An unrelated management shortcut was preserved.", shortcut)

    def test_daily_open_requires_verified_local_identity_not_a_generic_page(self):
        probe = GUI[GUI.index("function Get-DailyOpenState"):
                    GUI.index("function Start-LauncherAction")]
        for required in ("Assert-LocalDockerEngine", "Test-ExistingInstallation",
                         "-VerifyLoadedImage -GetVerifiedWebContainer",
                         "127.0.0.1:8000", "Test-ProductServicesReady",
                         "return 'web-only'"):
            self.assertIn(required, probe)
        self.assertNotIn("compose up", probe)
        self.assertNotIn("Start-LauncherAction", probe)
        self.assertIn("No automatic installation was started.", GUI)
        self.assertIn("Check System health before operational use.", GUI)

    def test_legacy_launcher_and_new_management_launch_remain_compatible(self):
        self.assertIn("TH_MANAGEMENT_LAUNCH", GUI)
        for relative in ("CustomerSetup.cs", "OnlineSetup.cs"):
            code = read_utf8(ROOT / "tools/release/windows" / relative)
            self.assertIn('EnvironmentVariables["TH_MANAGEMENT_LAUNCH"] = "1"', code)
        shortcut = read_utf8(WINDOWS / "Create ERP Desktop Shortcut.ps1")
        self.assertIn("-Management", shortcut)
        self.assertIn("$manage.TargetPath = $managementPowerShell", shortcut)
        host_engine = read_utf8(ROOT / "product/update_engine.py")
        host_observer = read_utf8(ROOT / "product/update_host.py")
        host_apply = read_utf8(WINDOWS / "Owner Host Servicing.ps1")
        for relative in ("windows/TOEFL House ERP.ps1","windows/Create ERP Desktop Shortcut.ps1","windows/Start TOEFL House ERP.cmd","windows/Test Existing Installation.ps1","windows/DAILY USE GUIDE.txt"):
            for source in (host_engine, host_observer, host_apply):
                self.assertIn(relative, source)

    def test_ready_start_skips_compose_but_preserves_preflight(self):
        fast = START.index("-VerifyLoadedImage -GetVerifiedWebContainer")
        ready = START.index("if not errorlevel 1 goto :ready")
        self.assertLess(START.index("Test Existing Installation.ps1"), fast)
        self.assertLess(fast, ready)
        self.assertLess(ready, START.index("docker compose up -d --no-build"))
        self.assertIn("Product services are not ready:", EXISTING_PREFLIGHT)


class OwnerHandbookDeliveryTests(unittest.TestCase):
    def test_gui_opens_the_handbook_read_only(self):
        self.assertIn('$handbookFile = Join-Path $PSScriptRoot "OWNER HANDBOOK.txt"', GUI)
        self.assertIn('"Owner Handbook"', GUI)
        self.assertIn("$handbookButton.Add_Click", GUI)
        self.assertIn("$handbookButton.Enabled", GUI)
        self.assertIn("Owner handbook is missing. Ask your provider for a complete installer.", GUI)
        # The smoke test must fail if the handbook wiring regresses.
        self.assertIn('$handbookButton.Text -ne "Owner Handbook"', GUI)
        self.assertIn("-not (Test-Path -LiteralPath $handbookFile -PathType Leaf)", GUI)

    def test_both_packagers_ship_handbook_and_guarded_backup_without_activation(self):
        ps1_section = PS1_PACKAGER.split("$files = @(", 1)[1].split("\n    )", 1)[0]
        self.assertIn('"product/windows/OWNER HANDBOOK.txt"', ps1_section)
        self.assertIn('"product/windows/OWNER HANDBOOK.txt"', PY_PACKAGER)
        for name, section in (("PS1 packager", ps1_section), ("Python packager", PY_PACKAGER)):
            for required in ("Backup TOEFL House ERP.cmd", "Backup TOEFL House ERP.ps1"):
                self.assertIn(required, section, name)
            for forbidden in ("Activate TOEFL House ERP",
                              "Deactivate TOEFL House ERP"):
                self.assertNotIn(forbidden, section, name)

    def test_handbook_describes_the_gated_updater_without_authorizing_it(self):
        for phrase in ("Check for Updates", "Install Update", "signed release",
                       "verified", "backup", "recovery", "NO-GO"):
            self.assertIn(phrase, HANDBOOK, phrase)
        # The updater exists but is safety-gated and channel-disabled; the old
        # "no updater" wording must not contradict the shipped launcher.
        self.assertNotIn("Do not install an updater", HANDBOOK)
        self.assertNotIn("PR #46 remains", HANDBOOK)

    def test_signed_factory_package_stages_customer_guide_without_internal_approval_tools(self):
        staged_tools = FACTORY_BUILDER.split("$operatorFiles = @(", 1)[1].split(
            "$utf8 = New-Object Text.UTF8Encoding", 1
        )[0]
        common, variants = staged_tools.split("if ($CustomerReleaseGrant) {", 1)
        factory, engineering = variants.split("} else {", 1)
        self.assertIn("Private HTTPS Setup.ps1", common)
        self.assertIn("$httpsGuide = 'Private HTTPS Setup.md'", common)
        self.assertIn(FACTORY_DARI_GUIDE, factory)
        self.assertIn(FACTORY_HTTPS_GUIDE, factory)
        self.assertIn("'LICENSE'", factory)
        self.assertIn("'Owner Guide - Dari.md'", staged_tools)
        for internal_tool in (
            "Owner Activation Request.ps1",
            "Prepare Internal Activation.ps1",
            "Apply Internal Activation.ps1",
            "'Activate TOEFL House ERP.cmd'",
            "'Approval Signing'",
        ):
            self.assertNotIn(internal_tool, common + factory)
            self.assertIn(internal_tool, engineering)
        guide = read_utf8(ROOT / "tools" / "release" / "windows" / FACTORY_DARI_GUIDE)
        for action in ("Course Owner", "Create and save recovery kit",
                       "Back Up Now", "Verify Backup", "Private HTTPS"):
            self.assertIn(action, guide)
        for internal_action in ("Administrator Login", "Activation Request", "Apply Approvals"):
            self.assertNotIn(internal_action, guide)

        https_guide = read_utf8(ROOT / "tools" / "release" / "windows" / FACTORY_HTTPS_GUIDE)
        for action in ("Prepare proxy files", "Export public CA certificate",
                       "Windows Defender Firewall", "approved staff subnet"):
            self.assertIn(action, https_guide)
        for internal_action in ("Activation Request", "Apply Approvals"):
            self.assertNotIn(internal_action, https_guide)

    def test_factory_completion_distinguishes_builder_verification_from_windows_acceptance(self):
        output = FACTORY_BUILDER.split("Publish-VerifiedInstaller $partial $output", 1)[1].split(
            "} finally {", 1
        )[0]
        factory, engineering = output.split("} else {", 1)
        self.assertIn("if ($CustomerReleaseGrant) {", factory)
        self.assertIn("Built signed factory Windows installer", factory)
        self.assertIn("Qualify this exact executable on Windows before distribution.", factory)
        self.assertNotIn("Production authorization: REJECT", factory)
        self.assertIn("Built offline TEST installer", engineering)
        self.assertIn("Production authorization: REJECT", engineering)


class LifecyclePreservationTests(unittest.TestCase):
    def test_no_customer_script_contains_a_destructive_command(self):
        for name, script in CUSTOMER_CMDS:
            with self.subTest(script=name):
                lowered = script.lower()
                self.assertNotIn("docker compose down -v", lowered)
                self.assertNotIn("docker volume rm", lowered)
                self.assertNotIn("docker system prune", lowered)
                self.assertNotIn("git reset --hard", lowered)
        for name, script in CUSTOMER_PS1:
            with self.subTest(script=name):
                self.assertNotIn("docker compose down -v", script)
                self.assertNotIn("docker volume rm", script)
                self.assertNotIn("docker system prune", script)
                self.assertNotIn("git reset --hard", script)

    def test_cmd_launchers_keep_the_proven_linear_style(self):
        # Multiline parenthesized blocks and FOR commands parse differently
        # under LF vs CRLF delivery; the launchers stay linear by design.
        for name, script in CUSTOMER_CMDS:
            with self.subTest(script=name):
                code = code_lines(script)
                self.assertIsNone(
                    re.search(r"(?im)^\s*for[\s/]", code),
                    f"{name} must not use a FOR command",
                )

    def test_customer_retry_loops_use_numeric_values_and_stop_at_zero(self):
        # CMD does not expand bare names in IF comparisons. Comparing a
        # literal such as DAEMON_TRIES to 0 can loop forever on failed Docker
        # startup, leaving the GUI indefinitely at a preparing state.
        # These linear batch scripts must expand %%NAME%% on every iteration.
        for name, script, loops in (
            ("Install", INSTALL, (("DAEMON_TRIES", "waitdaemon"), ("READY_TRIES", "waitready"))),
            ("Start", START, (("DAEMON_TRIES", "waitdaemon"), ("READY_TRIES", "waitready"))),
            ("Repair", REPAIR, (("READY_TRIES", "waitready"),)),
        ):
            for counter, label in loops:
                with self.subTest(script=name, counter=counter):
                    self.assertRegex(script, rf"(?m)^set {counter}=[1-9][0-9]*$")
                    self.assertRegex(script, rf"(?m)^set /a {counter}-=1$")
                    self.assertRegex(script, rf"(?m)^if %{counter}% GTR 0 goto :{label}$")
                    self.assertNotRegex(script, rf"(?m)^if {counter} GTR 0 goto")

    @unittest.skipUnless(os.name == "nt", "Requires Windows cmd.exe")
    def test_windows_cmd_actually_exits_each_retry_loop(self):
        # Execute the actual counter decrement and IF line in a two-iteration
        # disposable CMD harness. If the IF accidentally compares a bare
        # variable name, CMD will loop until subprocess timeout and fail CI.
        for name, script, loops in (
            ("Install", INSTALL, (("DAEMON_TRIES", "waitdaemon"), ("READY_TRIES", "waitready"))),
            ("Start", START, (("DAEMON_TRIES", "waitdaemon"), ("READY_TRIES", "waitready"))),
            ("Repair", REPAIR, (("READY_TRIES", "waitready"),)),
        ):
            for counter, label in loops:
                with self.subTest(script=name, counter=counter):
                    decrement = re.search(rf"(?m)^set /a {counter}-=1$", script)
                    condition = re.search(rf"(?m)^if .* GTR 0 goto :{label}$", script)
                    self.assertIsNotNone(decrement)
                    self.assertIsNotNone(condition)
                    harness = "\n".join((
                        "@echo off",
                        "setlocal",
                        f"set {counter}=2",
                        f":{label}",
                        decrement.group(0),
                        condition.group(0),
                        f'if not "%{counter}%"=="0" exit /b 4',
                        "exit /b 0",
                        "",
                    ))
                    with tempfile.TemporaryDirectory(prefix="th-cmd-retry-") as tmp:
                        runner = Path(tmp) / "bounded-retry.cmd"
                        runner.write_text(harness, encoding="ascii")
                        result = subprocess.run(
                            ["cmd.exe", "/d", "/c", str(runner)],
                            capture_output=True, text=True, timeout=5, check=False,
                        )
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_install_orders_verification_before_credentials_and_data(self):
        self.assertLess(
            INSTALL.index("Checking package integrity before local installation"),
            INSTALL.index("if not exist data\\secrets mkdir data\\secrets"),
        )
        self.assertLess(
            INSTALL.index("Test Fresh Installation.ps1"),
            INSTALL.index("Generating a private database password"),
        )
        self.assertLess(
            INSTALL.index('docker load -i "release\\toefl-house-erp-app.tar"'),
            INSTALL.index("docker compose up -d --no-build"),
        )

    def test_first_install_checks_storage_and_claims_before_docker_import(self):
        # Importing a runtime image mutates shared Docker tags. Even this
        # must be refused when a prior site or database volume exists.
        preflight = INSTALL.index("Checking that no prior database or site exists")
        first_check = INSTALL.index("Test Fresh Installation.ps1")
        verify = INSTALL.index("Checking package integrity before local installation")
        claim = INSTALL.index(r'mkdir "data\.installation-claim"')
        runtime = INSTALL.index("Import Offline Runtime.ps1")
        app = INSTALL.index(r'docker load -i "release\toefl-house-erp-app.tar"')
        self.assertLess(preflight, first_check)
        self.assertLess(first_check, verify)
        self.assertLess(verify, claim)
        self.assertLess(claim, runtime)
        self.assertLess(runtime, app)
        self.assertIn(r'if exist "data\.installation-claim" goto :alreadyinstalled', INSTALL)
        self.assertIn('if errorlevel 1 goto :alreadyinstalled', INSTALL)
        self.assertIn(r'if exist data\secrets\db.env goto :alreadyinstalled', INSTALL)
        self.assertNotIn('goto :secretok', INSTALL)

    @unittest.skipUnless(os.name == "nt", "Requires Windows cmd.exe")
    def test_install_claim_is_exclusive_on_windows(self):
        # Actual CMD/NTFS behavior: a second installer cannot create the
        # same claim directory in the disposable test location.
        with tempfile.TemporaryDirectory(prefix="th-install-claim-") as tmp:
            claim = Path(tmp) / ".installation-claim"
            command = ["cmd.exe", "/d", "/c", "mkdir", str(claim)]
            first = subprocess.run(command, capture_output=True, text=True, timeout=5)
            second = subprocess.run(command, capture_output=True, text=True, timeout=5)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertNotEqual(second.returncode, 0, "Duplicate install claim was accepted")

    def test_install_reports_a_changed_package_with_partial_state_guidance(self):
        self.assertIn("if errorlevel 1 goto :packagechanged", INSTALL)
        self.assertIn("\n:packagechanged", INSTALL)
        changed = INSTALL.split("\n:packagechanged", 1)[1].split("exit /b 1", 1)[0]
        for phrase in ("A partial installation was preserved",
                       "do NOT run Install again",
                       "Check This PC", "Copy Safe Support Status"):
            self.assertIn(phrase, changed, phrase)

    def test_repair_binds_the_loaded_image_to_the_verified_manifest(self):
        self.assertLess(
            REPAIR.index('docker load -i "release\\toefl-house-erp-app.tar"'),
            REPAIR.index("-VerifyLoadedImage"),
        )
        self.assertLess(
            REPAIR.index("-VerifyLoadedImage"),
            REPAIR.index("docker compose up -d"),
        )
        # A bare tag-existence check cannot prove exact-version identity.
        self.assertNotIn("docker image inspect toefl-house-erp-app:local >nul", REPAIR)

    def test_start_refuses_unverified_loaded_image_before_compose(self):
        # Daily start must not auto-pull or run a substituted application tag.
        # The manifest identity check is read-only and follows volume/site
        # preservation checks, but precedes all Compose service mutations.
        self.assertLess(
            START.index("Test Existing Installation.ps1"),
            START.index('Verify Package Image.ps1" -VerifyLoadedImage'),
        )
        self.assertLess(
            START.index('Verify Package Image.ps1" -VerifyLoadedImage'),
            START.index("docker compose up -d --no-build"),
        )
        self.assertIn("if errorlevel 1 goto :imageidentityhold", START)
        self.assertIn("Start refused an absent or mismatched verified application image", START)
        self.assertIn("Your existing database and student records were not changed", START)

    def test_unknown_storage_is_never_classified_as_disposable(self):
        self.assertIn("Could not check existing database storage", FRESH_PREFLIGHT)
        self.assertIn("no password was generated", FRESH_PREFLIGHT.lower())
        self.assertIn("Do NOT assume a fresh installation", CHECK_PC)
        self.assertIn("could not be ruled out", CHECK_PC)
        for name, script in (("Start", START), ("Repair", REPAIR)):
            self.assertIn("Test Fresh Installation.ps1", script, name)
            self.assertIn("NOT proof that old data cannot exist elsewhere", script, name)


class PackageIntegrityTests(unittest.TestCase):
    def test_verifier_keeps_the_non_production_safety_gate(self):
        self.assertIn("TEST PACKAGE - NO REAL DATA", VERIFY)
        self.assertIn("production_authorization", VERIFY)
        self.assertIn('"REJECT"', VERIFY)
        self.assertIn("org.toefl-house.source-eol", VERIFY)
        self.assertIn("toefl-house-erp-app:local", VERIFY)
        self.assertNotIn("docker load", VERIFY)

    def test_customer_kit_never_builds_from_source(self):
        for name, script in (("Install", INSTALL), ("Repair", REPAIR)):
            with self.subTest(script=name):
                self.assertNotIn("docker build", script)
                self.assertNotIn("docker compose build", script)
                self.assertNotIn("--build", script)
                self.assertNotIn("Normalize Product Sources.ps1", script)
                self.assertIn(":packagemissing", script)


class UpdaterFailureSemanticsTests(unittest.TestCase):
    def test_documented_exit_codes_are_stable(self):
        self.assertIn("$script:ExitAllowed = 0", UPDATE)
        self.assertIn("$script:ExitRefused = 3", UPDATE)
        self.assertIn("$script:ExitRequestInvalid = 4", UPDATE)
        self.assertIn("$script:ExitFailed = 5", UPDATE)
        self.assertIn("$script:ExitRecoveryRequired = 6", UPDATE)

    def test_a_failed_update_demands_a_recovery_decision(self):
        self.assertIn('Set-JournalState "recovery-required"', UPDATE)
        self.assertIn('"updater.recovery_required"', UPDATE)
        self.assertIn('"updater.recovery_steps"', UPDATE)
        # Best-effort retag of the previous image is not an automatic restart.
        self.assertIn("never means safe automatic restart", UPDATE)
        self.assertIn("Never start the", UPDATE)

    def test_recovery_catalogue_entries_are_english_only(self):
        for key in ("updater.recovery_required", "updater.recovery_steps",
                    "updater.rollback_done", "updater.rollback_blocked",
                    "updater.completed", "updater.failed"):
            entry = CATALOG["launcher"][key]
            self.assertEqual(set(entry), {"en"}, key)
            self.assertTrue(entry["en"].strip(), key)
            self.assertNotRegex(entry["en"], r"[\u0600-\u06FF\u200c]", key)


if __name__ == "__main__":
    unittest.main()
