"""Fail-closed identity ordering for the experimental host lifecycle."""
import importlib.util
from contextlib import ExitStack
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


class AdoptionUpgradeTests(unittest.TestCase):
    """A real installation made by an older published Setup carries no marker.

    ``installation()`` adopts it in place (db.env + site_config, version and
    revision both absent), and the upgrade must then follow the guarded
    adoption path instead of refusing every legacy customer as unverifiable.
    """

    def adopted(self):
        return {"installation": True, "site_present": True, "adopted": True,
                "installed_version": None, "installed_revision": None}

    def test_adopted_legacy_installation_takes_the_guarded_upgrade_path(self):
        self.assertEqual(host.classify_release_transition(self.adopted(), release()), "upgrade")

    def test_a_marker_with_an_absent_identity_still_refuses(self):
        # Same shape, but the installation record exists: claimed-but-empty
        # identity is not adoption, so it must not silently upgrade.
        claimed = dict(self.adopted(), adopted=False)
        with self.assertRaises(host.Refusal) as error:
            host.classify_release_transition(claimed, release())
        self.assertEqual(error.exception.code, "upgrade.identity_unverified")

    def test_candidate_identity_is_always_required_even_for_adoption(self):
        for candidate in ({"version": "2026.12.1", "source_revision": "0" * 40},
                          {"version": None, "source_revision": NEW},
                          {"version": "not-a-version", "source_revision": NEW}):
            with self.subTest(candidate=candidate):
                with self.assertRaises(host.Refusal) as error:
                    host.classify_release_transition(self.adopted(), candidate)
                self.assertEqual(error.exception.code, "upgrade.identity_unverified")


class UpgradeGuardTests(unittest.TestCase):
    """Pre-mutation guards and the rollback contract of command_upgrade."""

    @staticmethod
    def installed_state():
        return {"installation": True, "site_present": True, "adopted": False,
                "installed_version": "2026.11.1", "installed_revision": OLD}

    def run_upgrade(self, folder, *, disk_free=host.DATA_FREE_FLOOR * 2,
                    engine=None, rollback=None):
        """Drive command_upgrade under full stubbing.

        Returns (outcome_kind, outcome, mocks, engine_calls, rollback_calls)
        where outcome_kind is one of "returned", "refusal", "reported".
        """
        args = SimpleNamespace(root=folder, setup_sha256=None)
        engine_calls, rollback_calls = [], []
        mocks = {}
        kind = "returned"
        outcome = None

        def fake_engine(*arguments, timeout=None):
            engine_calls.append(arguments[0])
            if arguments[0] == "backup":
                return {"ok": True}
            if arguments[0] == "migrate":
                return {"ok": False, "code": "migrate.synthetic_failure",
                        "detail": "synthetic migration failure for the acceptance test"}
            raise AssertionError("unexpected engine call: " + repr(arguments))

        def fake_rollback(root, run_id, reason):
            rollback_calls.append((run_id, reason))
            return rollback

        with ExitStack() as stack:
            for name in ("load_journal", "classify", "payload_release",
                         "ensure_prerequisites", "volume_present", "disk_free",
                         "verify_payload", "load_application_image",
                         "load_runtime_images", "publish_code", "image_id",
                         "services_up", "stop_services", "save_journal",
                         "clear_journal", "append_log", "record_installation",
                         "record_identity", "say"):
                mocks[name] = stack.enter_context(patch.object(host, name))
            mocks["load_journal"].return_value = {}
            mocks["classify"].return_value = self.installed_state()
            mocks["payload_release"].return_value = release()
            mocks["volume_present"].return_value = True
            mocks["disk_free"].return_value = disk_free
            mocks["image_id"].return_value = "sha256:" + "c" * 64
            if engine is not None:
                stack.enter_context(patch.object(host, "engine", side_effect=fake_engine))
            if rollback is not None:
                stack.enter_context(patch.object(host, "rollback", side_effect=fake_rollback))
            try:
                outcome = host.command_upgrade(args)
            except host.Refusal as error:
                kind, outcome = "refusal", error
            except host.Reported as error:
                kind, outcome = "reported", error
        return kind, outcome, mocks, engine_calls, rollback_calls

    def test_low_disk_refuses_before_any_upgrade_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            kind, outcome, mocks, engine_calls, rollback_calls = self.run_upgrade(
                folder, disk_free=host.DATA_FREE_FLOOR - 1)
        self.assertEqual(kind, "refusal")
        self.assertEqual(outcome.code, "upgrade.disk_full")
        self.assertEqual(engine_calls, [])
        self.assertEqual(rollback_calls, [])
        for name in ("verify_payload", "load_application_image", "load_runtime_images",
                     "publish_code", "save_journal", "clear_journal",
                     "record_installation", "record_identity"):
            mocks[name].assert_not_called()

    def test_backup_is_taken_and_verified_before_the_migration_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            _, _, _, engine_calls, _ = self.run_upgrade(
                folder, engine=True, rollback=True)
        self.assertEqual(engine_calls, ["backup", "migrate"],
                         "the verified backup must complete before any schema change")

    def test_failed_migration_rolls_back_to_the_verified_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            kind, outcome, mocks, _, rollback_calls = self.run_upgrade(
                folder, engine=True, rollback=True)
        self.assertEqual(kind, "reported")
        self.assertEqual(outcome.exit_code, host.EXIT_ROLLED_BACK)
        self.assertEqual(outcome.document.get("status"), "rolled-back")
        self.assertEqual(outcome.document.get("code"), "migrate.synthetic_failure")
        self.assertEqual(len(rollback_calls), 1)
        self.assertTrue(outcome.document.get("backup"),
                        "the rolled-back outcome must name the verified backup run")
        mocks["record_installation"].assert_not_called()
        mocks["record_identity"].assert_not_called()
        mocks["clear_journal"].assert_not_called()

    def test_migration_failure_without_rollback_keeps_the_backup_and_reports_support(self):
        with tempfile.TemporaryDirectory() as folder:
            kind, outcome, mocks, _, rollback_calls = self.run_upgrade(
                folder, engine=True, rollback=False)
        self.assertEqual(kind, "reported")
        self.assertEqual(outcome.exit_code, host.EXIT_ROLLBACK_REQUIRED)
        self.assertEqual(outcome.document.get("status"), "rollback-required")
        self.assertEqual(len(rollback_calls), 1)
        self.assertTrue(outcome.document.get("backup"),
                        "a support escalation must still carry the verified backup run")
        mocks["record_installation"].assert_not_called()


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
