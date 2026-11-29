"""Owner site-mode activation (product/activate.py) preserves every hard gate.

The app's own security.site_mode resolver is loaded with a stubbed frappe
reading the on-disk site_config. Activation also requires a fresh, content-
verified encrypted backup receipt on a separate local drive, matching the
current Owner-configured schedule/retention policy. Release authorization stays
REJECT regardless of operational site mode.
"""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import sys
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from tests.foundation.test_production_activation import load_policy, load_security

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "product"))
from native_gpg import authenticate_backup_receipt  # noqa: E402
SITE = "toeflhouse.localhost"
BACKUP_SET = "20261007-120000-toeflhouse_localhost"
POLICY = {
    "configured": True,
    "status": "CONFIGURED",
    "schedule_time": "02:30",
    "retention_versions": 3,
    "retention_behavior": "Preserve all valid backup sets",
    "recovery_key_sha256": "b" * 64,
    "effective_from": "2026-10-07",
    "policy_hash": "a" * 64,
}


def load_activate():
    spec = importlib.util.spec_from_file_location("activate_under_test", ROOT / "product" / "activate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ActivationFlow(unittest.TestCase):
    def setUp(self):
        self.act = load_activate()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.act.SITES_DIR = Path(self.tmp.name)
        self.site_dir = self.act.SITES_DIR / SITE
        self.backup_dir = self.site_dir / "private" / "backups"
        self.backup_dir.mkdir(parents=True)
        self.receipt_path = self.act.SITES_DIR / "activation" / "backup-receipt.json"
        self.act.BACKUP_RECEIPT_PATH = self.receipt_path
        self.write({"db_name": "x", "db_type": "mariadb",
                    "backup_encryption_key": "synthetic-backup-key-for-tests"})
        self.mirror_ok = True
        self.policy = dict(POLICY)
        patcher = patch.object(self.act, "probe", side_effect=self.fake_probe)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, config):
        config = {**config, "backup_encryption_key": config.get(
            "backup_encryption_key", "synthetic-backup-key-for-tests")}
        (self.site_dir / "site_config.json").write_text(json.dumps(config))

    def config(self):
        return json.loads((self.site_dir / "site_config.json").read_text())

    def fresh_backup(self, age=0, *, encrypted=True, same_drive=False):
        created = datetime.fromtimestamp(time.time() - age, timezone.utc)
        created_text = created.isoformat().replace("+00:00", "Z")
        artifacts = []
        suffixes = self.act.EXPECTED_BACKUP_ROLES
        for role, suffix in suffixes.items():
            name = BACKUP_SET + suffix
            payload = f"verified encrypted fixture for {role}".encode()
            path = self.backup_dir / name
            path.write_bytes(payload)
            artifacts.append({
                "role": role,
                "name": name,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            })
        manifest = {
            "schema_version": 2,
            "backup_set": BACKUP_SET,
            "encrypted": encrypted,
            "verified": True,
            "artifacts": artifacts,
        }
        manifest_bytes = json.dumps(manifest, sort_keys=True).encode()
        receipt = {
            "schema_version": 1,
            "source_site": SITE,
            "source_drive": "C:",
            "backup_drive": "C:" if same_drive else "D:",
            "backup_set": BACKUP_SET,
            "created_utc": created_text,
            "encrypted": encrypted,
            "verified": True,
            "automation_ready": True,
            "task_name": "TOEFL House ERP Backup",
            "schedule_time": POLICY["schedule_time"],
            "retention_versions": POLICY["retention_versions"],
            "retention_behavior": POLICY["retention_behavior"],
            "policy_hash": POLICY["policy_hash"],
            "recovery_key_sha256": POLICY["recovery_key_sha256"],
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "artifacts": artifacts,
        }
        authenticate_backup_receipt(
            receipt, "synthetic-backup-key-for-tests")
        self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
        self.receipt_path.write_text(json.dumps(receipt))
        return receipt

    def fake_probe(self, site, *extra):
        security = load_security(self.config(), site)
        result = {"mode": security.site_mode(), "backup_policy": dict(self.policy)}
        try:
            result["flag"] = security.record_synthetic_flag()
        except Exception:
            result["flag"] = None
        if result["mode"] == "PRODUCTION":
            policy = load_policy()
            try:
                policy.validate_family("SYN-PLACE-1", 1, production=True)
                result["mirror"] = False
            except ValueError:
                result["mirror"] = self.mirror_ok
        if extra:
            result["item"] = extra[0] == "PLACEMENT-FEE"
            result["rate"] = 500.0
        return result

    def test_refuses_without_a_fresh_verified_encrypted_backup(self):
        with self.assertRaises(self.act.Refused):
            self.act.activate(SITE, log=lambda *_: None)
        self.fresh_backup(age=2 * 24 * 3600)
        with self.assertRaises(self.act.Refused):
            self.act.activate(SITE, log=lambda *_: None)
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())

    def test_windows_internal_activation_consumes_approval(self):
        self.fresh_backup()
        self.act.ACTIVATION_DIR = self.receipt_path.parent
        identity = self.act.ACTIVATION_DIR / "installed-image-identity.json"
        identity.write_text(json.dumps({
            "schema_version": 1,
            "document_type": "toefl-house-erp-installed-image",
            "provenance": "factory",
            "source_revision": "a" * 40,
            "image_id": "sha256:" + "b" * 64,
            "internal_setup_sha256": "c" * 64,
            "internal_installation_id": "d" * 32,
        }))
        with patch("builtins.print"):
            self.assertEqual(self.act.main(["activate", "--confirm", SITE]), 2)
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())
        approval = {"request_id": "e" * 32}
        with (patch("update_engine.load_trust_store", return_value={}),
              patch("update_engine.validate_recovery_authorization", return_value=approval)):
            self.act.activate_internal(SITE, log=lambda *_: None)
            self.assertEqual(self.fake_probe(SITE)["mode"], "PRODUCTION")
            self.assertEqual(self.config()[self.act.INTERNAL_CATALOG_SITE_KEY], SITE)
            self.assertNotIn("toefl_house_customer_release_approved", self.config())
            self.assertNotIn("toefl_house_owner_catalog_install_enabled", self.config())
            self.act.deactivate(SITE, log=lambda *_: None)
            self.assertNotIn(self.act.INTERNAL_CATALOG_SITE_KEY, self.config())
            with self.assertRaisesRegex(self.act.Refused, "already used"):
                self.act.activate_internal(SITE, log=lambda *_: None)
            self.assertEqual(self.fake_probe(SITE)["mode"], "REFUSED")

    def test_single_owner_activation_requires_authenticated_owner_and_backup(self):
        # Owner decision 2026-11-28: one authenticated Course Owner replaces
        # the two-person signed approval on the internal Setup EXE install.
        self.act.ACTIVATION_DIR = self.receipt_path.parent
        (self.act.ACTIVATION_DIR).mkdir(parents=True, exist_ok=True)
        (self.act.ACTIVATION_DIR / "installed-image-identity.json").write_text(json.dumps({
            "schema_version": 1,
            "document_type": "toefl-house-erp-installed-image",
            "provenance": "factory",
            "source_revision": "a" * 40,
            "image_id": "sha256:" + "b" * 64,
            "internal_setup_sha256": "c" * 64,
            "internal_installation_id": "d" * 32,
        }))
        credentials = json.dumps({"user": "owner@example.test", "password": "x"}).encode()
        with patch.object(self.act, "authenticate_owner", return_value="owner@example.test") as auth:
            with self.assertRaises(self.act.Refused):
                self.act.activate_owner(SITE, credentials, log=lambda *_: None)
            auth.assert_not_called()
            self.assertNotIn(self.act.ACTIVE_KEY, self.config())
            self.fresh_backup()
            self.act.activate_owner(SITE, credentials, log=lambda *_: None)
        self.assertEqual(self.fake_probe(SITE)["mode"], "PRODUCTION")
        self.assertEqual(self.config()[self.act.INTERNAL_CATALOG_SITE_KEY], SITE)
        records = list((self.site_dir / "private").glob("owner-activation-*.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text())
        self.assertEqual(record["owner"], "owner@example.test")
        self.assertEqual(record["installation"]["internal_installation_id"], "d" * 32)
        self.assertEqual(self.act.PRODUCTION_AUTHORIZATION, "REJECT")

    def test_single_owner_activation_refuses_wrong_credentials(self):
        self.fresh_backup()
        self.act.ACTIVATION_DIR = self.receipt_path.parent
        (self.act.ACTIVATION_DIR / "installed-image-identity.json").write_text(json.dumps({
            "schema_version": 1, "document_type": "toefl-house-erp-installed-image",
            "provenance": "factory", "source_revision": "a" * 40,
            "image_id": "sha256:" + "b" * 64, "internal_setup_sha256": "c" * 64,
            "internal_installation_id": "d" * 32,
        }))
        refused = self.act.Refused("the email or password is not correct")
        with patch.object(self.act, "authenticate_owner", side_effect=refused):
            with self.assertRaisesRegex(self.act.Refused, "not correct"):
                self.act.activate_owner(SITE, b"{}", log=lambda *_: None)
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())
        self.assertEqual(list((self.site_dir / "private").glob("owner-activation-*.json")), [])

    def test_single_owner_activation_requires_internal_setup_identity(self):
        self.fresh_backup()
        self.act.ACTIVATION_DIR = self.receipt_path.parent
        with patch.object(self.act, "authenticate_owner", return_value="owner@example.test") as auth:
            with self.assertRaises(Exception):
                self.act.activate_owner(SITE, b"{}", log=lambda *_: None)
            auth.assert_not_called()
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())

    def test_general_activation_does_not_issue_catalog_authority(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        self.assertNotIn(self.act.INTERNAL_CATALOG_SITE_KEY, self.config())

    @unittest.skipUnless(os.name == "posix",
                         "POSIX mode bits are enforced inside the Linux product container")
    def test_activation_passes_original_mode_mirror_fixture_and_mixed_flag_gates(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        config = self.config()
        self.assertEqual(config[self.act.ACTIVE_KEY], 1)
        self.assertEqual(config[self.act.SITE_KEY], SITE)
        for key in self.act.SYNTHETIC_KEYS:
            self.assertNotIn(key, config)
        self.assertEqual(self.fake_probe(SITE)["mode"], "PRODUCTION")
        self.assertEqual(self.act.PRODUCTION_AUTHORIZATION, "REJECT")
        snapshots = list((self.site_dir / "private").glob("site_config.json.*.bak"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0].stat().st_mode & 0o777, 0o600)

    def test_failed_site_mode_gate_restores_previous_settings(self):
        self.fresh_backup()
        self.mirror_ok = False
        before = self.config()
        with self.assertRaises(self.act.Refused):
            self.act.activate(SITE, log=lambda *_: None)
        self.assertEqual(self.config(), before)
        self.assertEqual(self.fake_probe(SITE)["mode"], "REFUSED")

    def test_already_activated_reproves_mixed_mode_gate(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        # Re-running activate() on the triple-only site must re-prove
        # every gate (including the mixed-mode gate) instead of
        # trusting the triple, and must leave the site triple-only.
        self.act.activate(SITE, log=lambda *_: None)
        config = self.config()
        self.assertEqual(config[self.act.ACTIVE_KEY], 1)
        self.assertEqual(config[self.act.SITE_KEY], SITE)
        for key in self.act.SYNTHETIC_KEYS:
            self.assertNotIn(key, config)
        self.assertEqual(self.fake_probe(SITE)["mode"], "PRODUCTION")

    def test_already_activated_triple_failing_mixed_mode_gate_is_refused(self):
        self.fresh_backup()
        # Triple-only site (as left by a kill after the activation
        # write): the activation gates were never proven for it.
        self.write({"db_type": "mariadb",
                    self.act.ACTIVE_KEY: 1, self.act.SITE_KEY: SITE})
        # A resolver that never refuses fixtures: the mixed-mode check
        # can never observe REFUSED, so the site must be refused, not
        # silently accepted as "Already activated".
        def never_refuses_probe(site, *extra):
            result = self.fake_probe(site, *extra)
            result["mode"] = "PRODUCTION"
            result["flag"] = 0
            result["mirror"] = True
            return result

        with patch.object(self.act, "probe", side_effect=never_refuses_probe):
            with self.assertRaisesRegex(self.act.Refused, "mixed-mode"):
                self.act.activate(SITE, log=lambda *_: None)
        # The refused re-proof must leave the site exactly as found:
        # triple-only, no synthetic flags left behind.
        config = self.config()
        self.assertEqual(config[self.act.ACTIVE_KEY], 1)
        self.assertEqual(config[self.act.SITE_KEY], SITE)
        for key in self.act.SYNTHETIC_KEYS:
            self.assertNotIn(key, config)

    def test_stale_test_flags_block_activation_by_presence(self):
        self.fresh_backup()
        self.write({"db_type": "mariadb", "allow_tests": 0})
        with self.assertRaises(self.act.Refused):
            self.act.activate(SITE, log=lambda *_: None)

    def test_qualification_hostname_and_other_backends_refused(self):
        with self.assertRaises(self.act.Refused):
            self.act.check_preconditions("placement-test.localhost", {}, None, time.time())
        with self.assertRaises(self.act.Refused):
            self.act.check_preconditions(SITE, {"db_type": "postgres"}, None, time.time())

    def test_backup_must_be_encrypted_and_on_another_local_drive(self):
        receipt = self.fresh_backup(same_drive=True)
        with self.assertRaisesRegex(self.act.Refused, "separate local drive"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        receipt = self.fresh_backup(encrypted=False)
        with self.assertRaisesRegex(self.act.Refused, "does not prove encryption"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)

    def test_modified_or_missing_artifact_refuses(self):
        receipt = self.fresh_backup()
        artifact = self.backup_dir / receipt["artifacts"][0]["name"]
        artifact.write_bytes(b"tampered after verification")
        with self.assertRaisesRegex(self.act.Refused, "changed after receipt"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        artifact.unlink()
        with self.assertRaisesRegex(self.act.Refused, "missing or unsafe"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)

    def test_plaintext_native_site_config_sidecar_refuses_activation(self):
        receipt = self.fresh_backup()
        sidecar = self.backup_dir / f"{BACKUP_SET}-site_config_backup-enc.json"
        sidecar.write_text('{"db_password":"synthetic"}', encoding="utf-8")
        with self.assertRaisesRegex(self.act.Refused, "plaintext Frappe site-config backup sidecar"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)

    def test_missing_role_duplicate_traversal_and_retention_below_two_refuse(self):
        receipt = self.fresh_backup()
        receipt["artifacts"] = receipt["artifacts"][:-1]
        authenticate_backup_receipt(
            receipt, "synthetic-backup-key-for-tests")
        with self.assertRaisesRegex(self.act.Refused, "complete encrypted backup set"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        receipt = self.fresh_backup()
        receipt["retention_versions"] = 1
        authenticate_backup_receipt(
            receipt, "synthetic-backup-key-for-tests")
        with self.assertRaisesRegex(self.act.Refused, "multi-version retention"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        for invalid_behavior in ("", [], {"choice": "Preserve all valid backup sets"}):
            receipt = self.fresh_backup()
            receipt["retention_behavior"] = invalid_behavior
            authenticate_backup_receipt(
                receipt, "synthetic-backup-key-for-tests")
            with self.subTest(retention_behavior=invalid_behavior):
                with self.assertRaisesRegex(self.act.Refused, "explicit Owner-approved retention behavior"):
                    self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        receipt = self.fresh_backup()
        receipt["artifacts"][0]["role"] = []
        authenticate_backup_receipt(
            receipt, "synthetic-backup-key-for-tests")
        with self.assertRaisesRegex(self.act.Refused, "unexpected or duplicate artifact"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)
        receipt = self.fresh_backup()
        receipt["backup_set"] = "../escape"
        authenticate_backup_receipt(
            receipt, "synthetic-backup-key-for-tests")
        with self.assertRaisesRegex(self.act.Refused, "invalid backup-set identity"):
            self.act.check_preconditions(SITE, self.config(), receipt, time.time(), self.backup_dir)

    def test_receipt_authenticator_binds_policy_and_artifact_provenance(self):
        self.fresh_backup()
        receipt = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        receipt["policy_hash"] = "f" * 64
        self.receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(self.act.Refused, "authenticity"):
            self.act.activate(SITE, log=lambda *_: None)
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())

    def test_current_owner_backup_policy_must_match_receipt(self):
        self.fresh_backup()
        self.policy["policy_hash"] = "b" * 64
        with self.assertRaisesRegex(self.act.Refused, "does not match"):
            self.act.activate(SITE, log=lambda *_: None)
        self.assertNotIn(self.act.ACTIVE_KEY, self.config())

    def test_deactivate_returns_to_refused(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        self.act.deactivate(SITE, log=lambda *_: None)
        self.assertEqual(self.fake_probe(SITE)["mode"], "REFUSED")

    def test_failed_deactivation_verification_restores_previous_settings(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        before = self.config()
        self.assertIn(self.act.ACTIVE_KEY, before)

        def stale_probe(site, *extra):
            if self.act.ACTIVE_KEY not in self.config():
                return {"mode": "PRODUCTION", "backup_policy": dict(self.policy)}
            return self.fake_probe(site, *extra)

        with patch.object(self.act, "probe", side_effect=stale_probe):
            with self.assertRaises(self.act.Refused):
                self.act.deactivate(SITE, log=lambda *_: None)
        self.assertEqual(self.config(), before)
        self.assertEqual(self.fake_probe(SITE)["mode"], "PRODUCTION")

    def test_fee_item_requires_activation_existing_item_and_positive_native_price(self):
        with self.assertRaises(self.act.Refused):
            self.act.set_fee_item(SITE, "PLACEMENT-FEE", log=lambda *_: None)
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        for bad in ("SYN-PLACEMENT-FEE", "SYNTHETIC-1", "", "MISSING"):
            with self.assertRaises(self.act.Refused):
                self.act.set_fee_item(SITE, bad, log=lambda *_: None)
        self.act.set_fee_item(SITE, "PLACEMENT-FEE", log=lambda *_: None)
        self.assertEqual(self.config()[self.act.FEE_ITEM_KEY], "PLACEMENT-FEE")

    def test_fee_item_verification_interrupt_restores_previous_settings(self):
        self.fresh_backup()
        self.act.activate(SITE, log=lambda *_: None)
        before = self.config()
        orig_read_config = self.act.read_config
        calls = {"n": 0}

        def flaky_read_config(site):
            calls["n"] += 1
            if calls["n"] == 2:
                # The verification read, after the fee-item write.
                raise KeyboardInterrupt(
                    "synthetic interrupt during verification")
            return orig_read_config(site)

        with patch.object(self.act, "read_config",
                          side_effect=flaky_read_config):
            with self.assertRaises(KeyboardInterrupt):
                self.act.set_fee_item(SITE, "PLACEMENT-FEE",
                                      log=lambda *_: None)
        # An interrupt during verification must roll back exactly like
        # a failed gate, not leave a half-written fee item behind.
        self.assertEqual(self.config(), before)
        self.assertNotIn(self.act.FEE_ITEM_KEY, self.config())

    def test_confirmation_must_name_the_site(self):
        with self.assertRaises(self.act.Refused):
            self.act.require_confirm(SITE, None)
        self.act.require_confirm(SITE, SITE)

    @unittest.skipUnless(os.name == "posix",
                         "POSIX mode bits are enforced inside the Linux product container")
    def test_quick_site_config_snapshots_are_unique_and_private(self):
        first = self.act.backup_config(SITE)
        second = self.act.backup_config(SITE)
        self.assertNotEqual(first, second)
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)


class ActivationConstantsMatchApp(unittest.TestCase):
    def test_probe_failure_diagnostics_are_withheld(self):
        act = load_activate()
        secret = "synthetic-probe-secret"
        with patch.object(act.subprocess, "run", return_value=SimpleNamespace(
                returncode=1, stdout="", stderr=secret)):
            with self.assertRaises(act.Refused) as error:
                act.probe(SITE)
        self.assertNotIn(secret, str(error.exception))
        self.assertIn("sensitive diagnostics were withheld", str(error.exception))
        with patch.object(act.subprocess, "run", side_effect=OSError(secret)):
            with self.assertRaises(act.Refused) as error:
                act.probe(SITE)
        self.assertNotIn(secret, str(error.exception))
        self.assertIn("sensitive diagnostics were withheld", str(error.exception))

    def test_keys_hostnames_and_finance_contract_match_app(self):
        act = load_activate()
        security = load_security({}, SITE)
        self.assertEqual(act.ACTIVE_KEY, security.PRODUCTION_ACTIVE_CONF_KEY)
        self.assertEqual(act.SITE_KEY, security.PRODUCTION_SITE_CONF_KEY)
        self.assertEqual(act.SYNTHETIC_SITES, security.SYNTHETIC_SITES)
        finance = (ROOT / "apps/toefl_house/toefl_house/finance/__init__.py").read_text()
        self.assertIn(f'PLACEMENT_FEE_ITEM_CONF_KEY = "{act.FEE_ITEM_KEY}"', finance)
        self.assertIn(f'PRICE_LIST = "{act.PRICE_LIST}"', finance)

    def test_script_is_baked_into_the_image(self):
        self.assertIn("!product/activate.py", (ROOT / ".dockerignore").read_text())
        self.assertIn("COPY product/activate.py /product/activate.py",
                      (ROOT / "product/app.Dockerfile").read_text())


class InternalPublicKeyEnrollment(unittest.TestCase):
    def test_only_two_distinct_approved_public_records_can_be_combined(self):
        act = load_activate()
        now = datetime(2026, 11, 15, tzinfo=timezone.utc)
        def key(role, identity, modulus):
            return {
                "schema_version": 1, "document_type": "toefl-house-erp-update-trust-store",
                "product": "TOEFL House ERP", "provisioned": True, "keys": [{
                    "key_id": role + "-fixture", "algorithm": "rsa-pkcs1v15-sha256",
                    "purposes": ["internal-activation"], "approver_identity": identity,
                    "approver_role": role, "modulus_b64": base64.b64encode(modulus).decode("ascii"),
                    "exponent_b64": "AQAB", "not_before_utc": "2026-01-01T00:00:00Z",
                    "not_after_utc": "2027-01-01T00:00:00Z",
                }],
            }
        def wire(*docs):
            return json.dumps([base64.b64encode(json.dumps(item).encode()).decode()
                               for item in docs]).encode("ascii")
        owner = key("course-owner", "First Approver", b"\x91" * 256)
        gm = key("general-manager", "Second Approver", b"\x93" * 256)
        document, summary = act.validate_internal_enrollment(wire(owner, gm), now)
        self.assertEqual(json.loads(document)["keys"], owner["keys"] + gm["keys"])
        self.assertEqual([item["approver_role"] for item in summary], ["course-owner", "general-manager"])
        for invalid in (wire(gm, owner), wire(owner, key("general-manager", "Second", b"\x91" * 256)),
                        wire(owner, key("general-manager", "FIRST APPROVER", b"\x93" * 256)),
                        wire(owner, key("general-manager", " FIRST  APPROVER ", b"\x93" * 256)),
                        wire(owner, key("general-manager", "   ", b"\x93" * 256)),
                        wire(owner), b'["not base64", "also invalid"]'):
            with self.subTest(wire_length=len(invalid)), self.assertRaises(act.Refused):
                act.validate_internal_enrollment(invalid, now)



class FirstRunCommands(unittest.TestCase):
    """The Windows first-run wizard drives these activate.py commands."""

    def setUp(self):
        self.act = load_activate()

    def completed(self, stdout):
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    def test_result_and_problem_lines_are_parsed_without_leaking_diagnostics(self):
        with patch.object(self.act.subprocess, "run",
                          return_value=self.completed('noise\nRESULT{"status": "complete"}\n')) as run:
            self.assertEqual(self.act.run_first_run(SITE, "institute", b"{}"), {"status": "complete"})
        self.assertEqual(run.call_args.args[0][-2:], [SITE, "institute"])
        with patch.object(self.act.subprocess, "run",
                          return_value=self.completed('PROBLEM{"message": "Enter a valid email address for the Owner."}')):
            with self.assertRaisesRegex(self.act.Refused, "valid email"):
                self.act.run_first_run(SITE, "institute", b"{}")
        with patch.object(self.act.subprocess, "run",
                          return_value=self.completed("Traceback: secret detail")):
            with self.assertRaises(self.act.Refused) as refused:
                self.act.run_first_run(SITE, "institute", b"{}")
        self.assertNotIn("secret", str(refused.exception))

    def test_commands_require_confirmation_and_input(self):
        for command in ("setup-institute", "setup-recovery-kit", "setup-backup"):
            with patch("sys.stdout"):
                self.assertEqual(self.act.main([command]), 2)
        stdin = SimpleNamespace(buffer=SimpleNamespace(read=lambda size: b""))
        with patch.object(self.act.sys, "stdin", stdin), patch("sys.stdout"):
            self.assertEqual(self.act.main(["setup-institute", "--confirm", SITE]), 2)

    def test_status_needs_no_confirmation(self):
        with patch.object(self.act, "run_first_run", return_value={"setup_complete": False}) as step, \
                patch("builtins.print") as printed:
            self.assertEqual(self.act.main(["setup-status"]), 0)
        step.assert_called_once_with(SITE, "status")
        self.assertEqual(json.loads(printed.call_args.args[0]), {"setup_complete": False})

    def test_first_run_script_reuses_native_setup_and_keeps_safeguards(self):
        script = self.act.FIRST_RUN
        compile(script, "first_run", "exec")
        for required in ("guided_first_use()", "check_password(user, password)",
                         "setup_complete({", "fiscal_year_bounds(", "recovery_kit._generate_kit(",
                         "configure_local_backup_policy(", "set_backup_enabled(",
                         'site_mode() != "REFUSED"', "frappe.db.rollback()"):
            self.assertIn(required, script)
        # The wizard never activates by itself; activation stays owner-activate.
        self.assertNotIn("toefl_house_production_active", script)

if __name__ == "__main__":
    unittest.main()
