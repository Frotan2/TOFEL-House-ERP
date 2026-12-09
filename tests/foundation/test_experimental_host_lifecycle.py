"""Fail-closed identity ordering for the experimental host lifecycle."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "experimental_host_lifecycle", ROOT / "product" / "host_lifecycle.py")
host = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(host)

OLD = "a" * 40
NEW = "b" * 40


def state(version="2026.11.1", revision=OLD):
    return {"installation": True, "site_present": True,
            "installed_version": version, "installed_revision": revision}


def release(version="2026.12.1", revision=NEW):
    return {"version": version, "source_revision": revision}


class TransitionTests(unittest.TestCase):
    def test_strictly_newer_distinct_release(self):
        self.assertEqual(host.classify_release_transition(state(), release()), "upgrade")

    def test_only_exact_identity_is_repair(self):
        self.assertEqual(host.classify_release_transition(
            state(), release("2026.11.1", OLD)), "repair")

    def test_refusals(self):
        cases = [
            (state(), release("2026.10.1"), "upgrade.downgrade_refused"),
            (state(), release("2026.11.1"), "upgrade.version_collision"),
            (state(), release("2026.11.01", OLD), "upgrade.version_collision"),
            (state(), release("2026.12.1", OLD), "upgrade.relabeled_revision"),
            (state(None), release(), "upgrade.identity_unverified"),
            (state(revision="0" * 40), release(), "upgrade.identity_unverified"),
            (state(), release(revision=None), "upgrade.identity_unverified"),
        ]
        for installed, candidate, expected in cases:
            with self.subTest(expected=expected, installed=installed, candidate=candidate):
                with self.assertRaises(host.Refusal) as error:
                    host.classify_release_transition(installed, candidate)
                self.assertEqual(error.exception.code, expected)

    def test_direct_repair_of_newer_release_does_not_mutate(self):
        with tempfile.TemporaryDirectory() as folder:
            args = SimpleNamespace(root=folder, setup_sha256=None)
            with patch.object(host, "load_journal", return_value={}), \
                 patch.object(host, "ensure_prerequisites") as prepare, \
                 patch.object(host, "load_application_image") as load:
                with self.assertRaises(host.Refusal) as error:
                    host.command_repair(args, release=release(), state=state())
                self.assertEqual(error.exception.code, "repair.version_mismatch")
                prepare.assert_not_called()
                load.assert_not_called()

    def test_unverified_volume_refuses_fresh_install_before_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            args = SimpleNamespace(root=folder)
            with patch.object(host, "payload_release", return_value=release()), \
                 patch.object(host, "ensure_prerequisites"), \
                 patch.object(host, "volume_present", return_value=None), \
                 patch.object(host, "save_journal") as save:
                with self.assertRaises(host.Refusal) as error:
                    host.command_install(args)
                self.assertEqual(error.exception.code, "install.database_unverified")
                save.assert_not_called()

    def test_invalid_recovery_journal_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            args = SimpleNamespace(root=folder)
            with patch.object(host, "load_journal", return_value={
                    "phase": "applying", "mode": "upgrade", "run_id": "../bad"}), \
                 patch.object(host, "clear_journal") as clear, \
                 patch.object(host, "command_upgrade") as upgrade, \
                 patch.object(host, "ensure_prerequisites") as prepare:
                with self.assertRaises(host.Failure) as error:
                    host.command_recover(args)
                self.assertEqual(error.exception.code, "recover.journal_invalid")
                clear.assert_not_called()
                upgrade.assert_not_called()
                prepare.assert_not_called()


class ProductionIsolationTests(unittest.TestCase):
    def test_experimental_engine_not_in_official_dockerfile(self):
        dockerfile = (ROOT / "product" / "app.Dockerfile").read_text(encoding="utf-8")
        context = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        self.assertNotIn("product/lifecycle.py", dockerfile)
        self.assertNotIn("!product/lifecycle.py", context)

    def test_factory_packager_does_not_include_experimental_lifecycle(self):
        source = (ROOT / "tools" / "release" / "create_customer_package.py").read_text(encoding="utf-8")
        self.assertNotIn("product/host_lifecycle.py", source)
        self.assertNotIn("product/lifecycle.py", source)

    def test_experimental_provider_uses_an_explicit_separate_overlay(self):
        source = (ROOT / "tools" / "acceptance" / "provider_kit.py").read_text(encoding="utf-8")
        self.assertIn("experimental-base", source)
        self.assertIn("org.toefl-house.experimental-lifecycle=synthetic-only", source)
        self.assertIn('os.environ.get("GITHUB_ACTIONS") != "true"', source)
