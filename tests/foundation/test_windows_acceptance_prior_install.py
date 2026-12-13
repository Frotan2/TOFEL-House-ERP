"""Contract and unit tests for the prior-install acceptance completion.

The Windows acceptance workflow is the only place where a *previous*
published Setup is really executed before the new Setup upgrades it. These
tests pin the parts that make that claim reviewable without running the
four-hour Windows job: the workflow's triggers and step order, the receipt
writer's fail-closed observations, the seeding tool's refusal to touch a
missing installation, and the Setup's non-interactive verdict path.

They never fabricate an installation receipt for the workflow: the unit
tests exercise the writer against a temporary root with a fake ``docker``
on PATH, and the workflow contract asserts that the receipt gate itself is
still enforced.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "windows-acceptance.yml"
RECORD_TOOL = ROOT / "tools" / "acceptance" / "record_prior_installation.py"
LEGACY_TOOL = ROOT / "tools" / "acceptance" / "legacy_install.py"
FRESH_TOOL = ROOT / "tools" / "acceptance" / "verify_fresh_install.py"
UPGRADE_TOOL = ROOT / "tools" / "acceptance" / "verify_upgrade.py"
SETUP_SOURCE = ROOT / "tools" / "release" / "windows" / "HouseSetup.cs"

REVISION = "1c2e386e0a0dd132678674d5c7d1f549342cc0b6"
DIGEST = "fb172fcad1973afb3160b39c93e6a77a2fe05092168f1d6d7e6582f988d2c4ba"
IMAGE_ID = "sha256:" + "0123456789abcdef" * 4


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkflowContractTests(unittest.TestCase):
    """The workflow must really execute the prior Setup and keep every gate."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_acceptance_runs_on_installer_changes_and_on_main(self) -> None:
        self.assertIn("workflow_dispatch:", self.text)
        self.assertIn("pull_request:", self.text)
        self.assertRegex(self.text, r"push:\s*\n\s*branches:\s*\n\s*- main")
        for path_filter in ('".github/workflows/windows-acceptance.yml"',
                            '"tools/acceptance/**"',
                            '"tools/release/**"',
                            '"product/**"'):
            # Every trigger block lists the same paths (push and pull_request).
            self.assertEqual(self.text.count(path_filter), 2, path_filter)

    def test_the_job_budget_covers_prior_install_upgrade_and_clean_install(self) -> None:
        self.assertIn("timeout-minutes: 360", self.text)

    def test_the_engine_serves_the_endpoint_the_published_installer_allows(self) -> None:
        # The prior Setup's guards refuse DOCKER_HOST/DOCKER_CONTEXT/DOCKER_CONFIG
        # overrides and accept only the local Windows Docker pipes - the
        # generic docker_engine pipe among them - so the job must run its
        # proven WSL2 engine behind a relay on that exact pipe and export no
        # override variable at all.
        self.assertIn("tools/acceptance/prepare-engine.sh", self.text)
        self.assertIn("NamedPipeServerStream", self.text)
        self.assertIn("'docker_engine', '127.0.0.1', '2375'", self.text)
        self.assertIn("npipe:////./pipe/docker_engine", self.text)
        self.assertIn("cli-plugins", self.text)
        self.assertIn("TH_ACCEPTANCE=1", self.text)
        self.assertNotIn("DOCKER_HOST=", self.text)
        self.assertNotIn("DOCKER_CONTEXT=", self.text)
        self.assertNotIn("Docker Desktop.exe", self.text)

    def test_the_prior_published_setup_is_executed_before_the_gate(self) -> None:
        self.assertIn("Install the prior published Setup on an empty PC", self.text)
        self.assertIn("--online-install", self.text)
        # The prior Setup's error paths are modal dialogs; the headless
        # action must be proven present before execution.
        self.assertIn("utf-16-le", self.text)
        order = (
            "Install the prior published Setup on an empty PC",
            "Seed the prior installation with synthetic records",
            "Record the observed prior installation for the gate",
            "Prove a distinct previously published installation before upgrading",
            "Run the new Setup over the existing installation",
            "Prove the upgrade preserved every record",
            "Exercise repair, downgrade refusal, interruption and rollback",
            "Reset the runner for the clean-install rehearsal",
            "Run the new Setup as a clean install on an empty PC",
            "Prove the clean install",
            "Collect evidence",
        )
        positions = [self.text.index(step) for step in order]
        self.assertEqual(positions, sorted(positions), order)

    def test_the_receipt_gate_is_still_enforced_and_only_reads_observations(self) -> None:
        self.assertIn("prior-published-installation.json", self.text)
        self.assertIn("setup_executed -ne $true", self.text)
        self.assertIn("no real prior Setup installation was performed", self.text)
        # The pins live once, at workflow level, and the gate re-asserts them
        # against the receipt and the live image.
        self.assertEqual(self.text.count("PRIOR_TAG:"), 1)
        self.assertEqual(self.text.count("PRIOR_REVISION:"), 1)
        self.assertEqual(self.text.count("PRIOR_SETUP_SHA256:"), 1)

    def test_the_tools_that_write_or_read_the_receipt_are_wired(self) -> None:
        self.assertIn("legacy_install.py --root $root --seed-only", self.text)
        self.assertIn("record_prior_installation.py", self.text)
        self.assertIn("verify_fresh_install.py", self.text)
        self.assertIn("--expect-rev $env:GITHUB_SHA", self.text)

    def test_the_upgrade_still_requires_the_engines_upgrade_exit_code(self) -> None:
        self.assertIn("-ne 10", self.text)

    def test_the_lifecycle_checks_use_the_installed_engine(self) -> None:
        # A dangling RUNNER_TEMP\engine path would fail every repair check
        # with a python "cannot open file" error.
        self.assertNotIn("RUNNER_TEMP\\engine", self.text)
        self.assertIn("--engine (Join-Path $root 'product\\host_lifecycle.py')", self.text)


class SetupVerdictTests(unittest.TestCase):
    """The acceptance Setup must never wait for a dialog nobody clicks."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SETUP_SOURCE.read_text(encoding="utf-8")

    def test_report_returns_the_exit_code_without_a_dialog(self) -> None:
        report = self.text[self.text.index("static int Report("):]
        self.assertIn("if (!interactive)", report)
        self.assertIn("return exitCode;", report.split("if (!interactive)")[1])

    def test_main_passes_the_non_interactive_verdict_down(self) -> None:
        self.assertIn('RunCommand(python, engine, "upgrade", InstallRoot, interactive)',
                      self.text)
        self.assertIn('RunCommand(python, engine, "install", InstallRoot, interactive)',
                      self.text)
        self.assertNotIn('"upgrade", InstallRoot, true', self.text)
        self.assertNotIn('"install", InstallRoot, true', self.text)

    def test_confirm_is_bypassed_only_under_the_rehearsal_guard(self) -> None:
        confirm = self.text[self.text.index("static bool Confirm("):
                            self.text.index("using (Form dialog")]
        self.assertIn("GITHUB_ACTIONS", confirm)
        self.assertIn("TH_ACCEPTANCE", confirm)
        self.assertIn("return true;", confirm)

    def test_failures_reach_the_build_step_instead_of_a_dialog(self) -> None:
        # Main's catch used to unconditionally MessageBox.Show, so the
        # build's -Wait on --verify-payload/--self-test hung forever the
        # first time anything threw. Under the rehearsal guard the cause is
        # now written next to the EXE and the exit code is returned.
        catch = self.text[self.text.index("catch (Exception error)"):
                          self.text.index("MessageBox.Show(error.Message")]
        self.assertIn("GITHUB_ACTIONS", catch)
        self.assertIn("TH_ACCEPTANCE", catch)
        self.assertIn(".error.txt", catch)
        self.assertIn("return 1;", catch)

    def test_self_test_footer_expectation_matches_the_body_it_writes(self) -> None:
        # The self-test wrote a 21-byte body but asserted FindFooter
        # returned 20, so every self-test threw and hung the build.
        self.assertNotIn("!= 20", self.text)
        self.assertIn("FindFooter(stream) != bodyLength", self.text)

    def test_self_test_recreates_each_probe_archive(self) -> None:
        # ZipFile.Open(..., Create) refuses an existing file; the loop's
        # probe archive must be removed before every recreation.
        self.assertIn("if (File.Exists(archive)) File.Delete(archive);", self.text)


class LegacySeedingTests(unittest.TestCase):
    """--seed-only refuses to invent an installation and never writes one."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.text = LEGACY_TOOL.read_text(encoding="utf-8")

    def test_the_fixture_runs_where_the_container_mounts_the_sites(self) -> None:
        self.assertIn('.replace("__SITES__", "/home/frappe/bench/sites")', self.text)
        self.assertNotIn('.replace("__SITES__", str(data / "sites"))', self.text)

    def test_seed_only_returns_before_any_layout_or_marker_write(self) -> None:
        seed_branch = self.text.index("if arguments.seed_only:")
        self.assertLess(seed_branch, self.text.index('"installation.json"'))
        self.assertIn("no installed site to seed", self.text)

    def test_seed_only_refuses_when_the_site_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            completed = subprocess.run(
                [sys.executable, str(LEGACY_TOOL), "--root", temporary, "--seed-only"],
                capture_output=True, text=True, timeout=300, check=False,
            )
        self.assertNotEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("no installed site to seed", completed.stderr)

    def test_the_kit_is_required_unless_seed_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            completed = subprocess.run(
                [sys.executable, str(LEGACY_TOOL), "--root", temporary],
                capture_output=True, text=True, timeout=300, check=False,
            )
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("--kit is required unless --seed-only", completed.stderr)


class RecordPriorInstallationTests(unittest.TestCase):
    """The receipt is written only from observations that all pass."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tool = load_module("record_prior_installation_under_test", RECORD_TOOL)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "Customer"
        self.setup = Path(self.temporary.name) / "TOEFL-House-ERP-Setup.exe"
        self.setup.write_bytes(b"MZ fake prior setup payload")
        self.digest = hashlib.sha256(self.setup.read_bytes()).hexdigest()
        site = self.root / "product" / "data" / "sites" / "toeflhouse.localhost"
        site.mkdir(parents=True)
        (site / "site_config.json").write_text("{}", encoding="utf-8")
        secrets = self.root / "product" / "data" / "secrets"
        secrets.mkdir(parents=True)
        (secrets / "db.env").write_text(
            "MARIADB_ROOT_PASSWORD=generated-by-the-prior-setup\n", encoding="utf-8")
        self.state = Path(self.temporary.name) / "docker-inspect.json"
        self.state.write_text(json.dumps({
            "Id": IMAGE_ID,
            "Config": {"Labels": {"org.toefl-house.source-revision": REVISION}},
        }), encoding="utf-8")
        fake_bin = Path(self.temporary.name) / "fake-bin"
        fake_bin.mkdir()
        if os.name == "nt":  # pragma: no cover - foundation gates run on Linux
            shim = fake_bin / "docker.cmd"
            shim.write_text(
                "@echo off\r\n"
                'if "%1"=="image" if "%2"=="inspect" (\r\n'
                '  type "%FAKE_DOCKER_STATE%"\r\n'
                "  exit /b 0\r\n"
                ")\r\n"
                'if "%1"=="ps" (\r\n'
                "  echo toefl-house-erp-web\r\n"
                "  exit /b 0\r\n"
                ")\r\n"
                "exit /b 1\r\n",
                encoding="utf-8",
            )
        else:
            shim = fake_bin / "docker"
            shim.write_text(
                textwrap.dedent(
                    """\
                    #!/usr/bin/env bash
                    set -euo pipefail
                    if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then
                      cat "$FAKE_DOCKER_STATE"
                      exit 0
                    fi
                    if [ "${1:-}" = "ps" ]; then
                      echo "toefl-house-erp-web"
                      exit 0
                    fi
                    exit 1
                    """
                ),
                encoding="utf-8",
            )
            shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.environment = {
            "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_DOCKER_STATE": str(self.state),
        }

    def arguments(self, **overrides) -> list[str]:
        arguments = [
            "--root", str(self.root),
            "--setup", str(self.setup),
            "--expect-rev", REVISION,
            "--expect-digest", self.digest,
        ]
        for key, value in overrides.items():
            flag = "--" + key.replace("_", "-")
            index = arguments.index(flag)
            arguments[index + 1] = value
        return arguments

    def receipt(self) -> Path:
        return self.root / "product" / "data" / "lifecycle" / "prior-published-installation.json"

    def test_the_receipt_records_exactly_what_the_gate_reads(self) -> None:
        with mock.patch.dict(os.environ, self.environment, clear=False):
            code = self.tool.main(self.arguments())
        self.assertEqual(code, 0)
        receipt = json.loads(self.receipt().read_text(encoding="utf-8"))
        self.assertEqual(receipt["document_type"],
                         "toefl-house-erp-prior-published-installation")
        self.assertEqual(receipt["source_revision"], REVISION)
        self.assertEqual(receipt["image_id"], IMAGE_ID)
        self.assertEqual(receipt["setup_sha256"], self.digest)
        self.assertIs(receipt["setup_executed"], True)

    def test_a_digest_mismatch_writes_no_receipt(self) -> None:
        with mock.patch.dict(os.environ, self.environment, clear=False):
            with self.assertRaises(SystemExit) as caught:
                self.tool.main(self.arguments(expect_digest="0" * 64))
        self.assertEqual(caught.exception.code, 1)
        self.assertFalse(self.receipt().exists())

    def test_a_live_image_label_mismatch_writes_no_receipt(self) -> None:
        with mock.patch.dict(os.environ, self.environment, clear=False):
            with self.assertRaises(SystemExit) as caught:
                self.tool.main(self.arguments(expect_rev="f" * 40))
        self.assertEqual(caught.exception.code, 1)
        self.assertFalse(self.receipt().exists())

    def test_a_missing_installation_writes_no_receipt(self) -> None:
        site = self.root / "product" / "data" / "sites" / "toeflhouse.localhost" / "site_config.json"
        site.unlink()
        with mock.patch.dict(os.environ, self.environment, clear=False):
            with self.assertRaises(SystemExit) as caught:
                self.tool.main(self.arguments())
        self.assertEqual(caught.exception.code, 1)
        self.assertFalse(self.receipt().exists())


class VerifierContractTests(unittest.TestCase):
    """The verifiers assert real prior-install evidence, not fixtures."""

    def test_verify_upgrade_accepts_the_prior_sets_own_database_credential(self) -> None:
        text = UPGRADE_TOOL.read_text(encoding="utf-8")
        self.assertNotIn("AcceptanceRootPassword1", text)
        self.assertIn("^MARIADB_ROOT_PASSWORD=\\S", text)

    def test_verify_fresh_install_proves_an_empty_clean_install(self) -> None:
        text = FRESH_TOOL.read_text(encoding="utf-8")
        self.assertIn("zero students", text)
        self.assertIn("no upgrade backup exists on a clean install", text)
        self.assertIn("PRODUCT_DATA_DIR=/product-root", text)
        self.assertIn("--expect-rev", text)


if __name__ == "__main__":
    unittest.main()
