"""Platform-native Linux scheduled backup: authenticated receipt and gates.

The Linux equivalent of the attested Windows scheduled task and the separate
local drive: distinct absolute site/backup paths on distinct filesystems and
an enabled qualified systemd timer whose runner produced the backup. The
activation validator must accept the Linux receipt only with every field
present and correct, must keep refusing synthetic and unknown platforms, and
must keep the Windows profile unchanged.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "product"))
from native_gpg import authenticate_backup_receipt  # noqa: E402
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_backup_runner  # noqa: E402

SITE = "toeflhouse.localhost"
BACKUP_SET = "20261202-023000-toeflhouse_localhost"
POLICY = {
    "configured": True,
    "status": "CONFIGURED",
    "schedule_time": "02:30",
    "retention_versions": 3,
    "retention_behavior": "Preserve all valid backup sets",
    "recovery_key_sha256": "b" * 64,
    "effective_from": "2026-12-02",
    "policy_hash": "a" * 64,
}
SOURCE_DEVICE = 65024
BACKUP_DEVICE = 65025


def load_activate():
    spec = importlib.util.spec_from_file_location(
        "activate_under_test", ROOT / "product" / "activate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LinuxReceiptValidation(unittest.TestCase):
    def setUp(self):
        self.act = load_activate()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.act.SITES_DIR = Path(self.tmp.name)
        self.site_dir = self.act.SITES_DIR / SITE
        self.backup_dir = self.site_dir / "private" / "backups"
        self.backup_dir.mkdir(parents=True)
        self.config = {"db_name": "x", "db_type": "mariadb",
                       "backup_encryption_key": "synthetic-backup-key-for-tests"}
        (self.site_dir / "site_config.json").write_text(json.dumps(self.config))

    def linux_receipt(self, **overrides):
        created = datetime.fromtimestamp(time.time(), timezone.utc)
        artifacts = []
        for role, suffix in self.act.EXPECTED_BACKUP_ROLES.items():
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
        manifest_bytes = json.dumps({"backup_set": BACKUP_SET}, sort_keys=True).encode()
        receipt = {
            "schema_version": 1,
            "source_site": SITE,
            "platform": "linux",
            "scheduler": "systemd",
            "timer_name": "toefl-house-erp-backup.timer",
            "timer_state": "enabled",
            "launched_by_systemd": True,
            "source_path": "/srv/toefl-house-erp/product/data/sites",
            "backup_path": "/mnt/backup-usb/toefl-house-erp",
            "source_device": SOURCE_DEVICE,
            "backup_device": BACKUP_DEVICE,
            "backup_set": BACKUP_SET,
            "created_utc": created.isoformat().replace("+00:00", "Z"),
            "encrypted": True,
            "verified": True,
            "automation_ready": True,
            "schedule_time": POLICY["schedule_time"],
            "retention_versions": POLICY["retention_versions"],
            "retention_behavior": POLICY["retention_behavior"],
            "policy_hash": POLICY["policy_hash"],
            "recovery_key_sha256": POLICY["recovery_key_sha256"],
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "artifacts": artifacts,
        }
        receipt.update(overrides)
        for key, value in list(overrides.items()):
            if value is None:
                receipt.pop(key, None)
        authenticate_backup_receipt(receipt, "synthetic-backup-key-for-tests")
        return receipt

    def test_linux_receipt_passes_the_full_activation_contract(self):
        receipt = self.linux_receipt()
        self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                          self.backup_dir,
                                          "synthetic-backup-key-for-tests")

    def test_unknown_platform_is_refused(self):
        receipt = self.linux_receipt(platform="plan9")
        with self.assertRaisesRegex(self.act.Refused, "unsupported backup platform"):
            self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                              self.backup_dir,
                                              "synthetic-backup-key-for-tests")

    def test_windows_profile_still_requires_the_attested_task(self):
        receipt = self.linux_receipt(platform=None, source_drive="C:",
                                     backup_drive="D:",
                                     task_name="Something Else")
        with self.assertRaisesRegex(self.act.Refused, "Windows scheduled backup task"):
            self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                              self.backup_dir,
                                              "synthetic-backup-key-for-tests")

    def test_linux_receipt_is_refused_without_the_scheduler(self):
        for field in ("scheduler", "timer_name", "timer_state",
                      "launched_by_systemd", "source_path", "backup_path",
                      "source_device", "backup_device"):
            with self.subTest(missing=field):
                receipt = self.linux_receipt(**{field: None})
                with self.assertRaisesRegex(self.act.Refused,
                                        "attest|filesystem|absolute|run under"):
                    self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                                      self.backup_dir,
                                                      "synthetic-backup-key-for-tests")

    def test_disabled_timer_or_manual_run_is_refused(self):
        with self.assertRaisesRegex(self.act.Refused, "timer is not attested enabled"):
            self.act._validate_backup_receipt(SITE, self.linux_receipt(timer_state="stopped"),
                                              time.time(), self.backup_dir,
                                              "synthetic-backup-key-for-tests")
        with self.assertRaisesRegex(self.act.Refused, "did not run under"):
            self.act._validate_backup_receipt(
                SITE, self.linux_receipt(launched_by_systemd=False),
                time.time(), self.backup_dir, "synthetic-backup-key-for-tests")

    def test_relative_or_unnormalized_paths_are_refused(self):
        for value in ("mnt/backup/toefl-house-erp", "/mnt/backup/../backup",
                      "/mnt/backup/", "/mnt//backup"):
            with self.subTest(path=value):
                receipt = self.linux_receipt(backup_path=value)
                with self.assertRaisesRegex(self.act.Refused, "absolute backup path"):
                    self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                                      self.backup_dir,
                                                      "synthetic-backup-key-for-tests")

    def test_same_path_or_same_filesystem_is_refused(self):
        receipt = self.linux_receipt(backup_path="/srv/toefl-house-erp/product/data/sites")
        with self.assertRaisesRegex(self.act.Refused, "separate filesystem"):
            self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                              self.backup_dir,
                                              "synthetic-backup-key-for-tests")
        receipt = self.linux_receipt(backup_device=SOURCE_DEVICE)
        with self.assertRaisesRegex(self.act.Refused, "separate filesystem"):
            self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                              self.backup_dir,
                                              "synthetic-backup-key-for-tests")

    def test_fabricated_or_tampered_receipt_is_refused(self):
        receipt = self.linux_receipt()
        receipt["retention_versions"] = 99
        with self.assertRaisesRegex(self.act.Refused, "authenticity"):
            self.act._validate_backup_receipt(SITE, receipt, time.time(),
                                              self.backup_dir,
                                              "synthetic-backup-key-for-tests")


class LinuxRunnerContracts(unittest.TestCase):
    def test_on_calendar_uses_the_owner_kabul_time(self):
        self.assertEqual(linux_backup_runner.on_calendar("02:30"),
                         "*-*-* 02:30:00 Asia/Kabul")
        self.assertEqual(linux_backup_runner.on_calendar("23:05"),
                         "*-*-* 23:05:00 Asia/Kabul")

    def test_on_calendar_refuses_invalid_owner_times(self):
        for value in ("24:00", "2:30", "02:60", "02:3", "", "ab:cd", "02:30:00"):
            with self.subTest(schedule=value):
                with self.assertRaises(ValueError):
                    linux_backup_runner.on_calendar(value)

    def test_units_are_exact_and_persistent(self):
        service, timer = linux_backup_runner.timer_units(
            "02:30",
            runner="/srv/toefl-house-erp/tools/deployment/linux_backup_runner.py",
            destination="/mnt/backup-usb/toefl-house-erp",
            public_key="/mnt/backup-usb/recovery-public.asc",
            fingerprint="A" * 40)
        self.assertIn("OnCalendar=*-*-* 02:30:00 Asia/Kabul", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("WantedBy=timers.target", timer)
        self.assertIn("--scheduled --destination /mnt/backup-usb/toefl-house-erp",
                      service)
        self.assertIn("UMask=0077", service)
        self.assertIn("After=docker.service", service)
        self.assertNotIn("windows", service.lower())

    def test_units_refuse_unsafe_paths_and_fingerprints(self):
        for kwargs in ({"runner": "tools/linux_backup_runner.py"},
                       {"destination": "mnt/backup"},
                       {"public_key": "/mnt/../mnt/backup"},
                       {"destination": "/mnt/backup/"},
                       {"fingerprint": "a" * 40},
                       {"fingerprint": "A" * 39}):
            base = {"runner": "/srv/tools/deployment/linux_backup_runner.py",
                    "destination": "/mnt/backup",
                    "public_key": "/mnt/recovery.asc",
                    "fingerprint": "A" * 40}
            base.update(kwargs)
            with self.subTest(**kwargs):
                with self.assertRaises(ValueError):
                    linux_backup_runner.timer_units("02:30", **base)

    def test_separate_filesystem_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sites"
            destination = Path(tmp) / "backup"
            source.mkdir()
            destination.mkdir()
            with self.assertRaises(ValueError):
                linux_backup_runner.separate_filesystem(source, destination)

            def fake_stat(path_self, *args, **kwargs):
                stat = os.stat(path_self)
                device = (SOURCE_DEVICE if path_self == source
                          else BACKUP_DEVICE if path_self == destination
                          else stat.st_dev)
                return os.stat_result((stat.st_mode, stat.st_ino, device,
                                       stat.st_nlink, stat.st_uid, stat.st_gid,
                                       stat.st_size, stat.st_atime,
                                       stat.st_mtime, stat.st_ctime))

            with patch.object(Path, "stat", autospec=True) as stat:
                stat.side_effect = fake_stat
                devices = linux_backup_runner.separate_filesystem(source, destination)
        self.assertEqual(devices, (SOURCE_DEVICE, BACKUP_DEVICE))

    def test_build_linux_receipt_authenticates_and_matches_schema(self):
        native_artifacts = [
            {"role": role, "name": BACKUP_SET + suffix,
             "sha256": hashlib.sha256(role.encode()).hexdigest(), "bytes": 128}
            for role, suffix in load_activate().EXPECTED_BACKUP_ROLES.items()
        ]
        receipt = linux_backup_runner.build_linux_receipt(
            native_receipt={"backup_set": BACKUP_SET, "artifacts": native_artifacts},
            native_receipt_sha256="c" * 64,
            policy=POLICY,
            source_path="/srv/toefl-house-erp/product/data/sites",
            backup_path="/mnt/backup-usb/toefl-house-erp",
            source_device=SOURCE_DEVICE,
            backup_device=BACKUP_DEVICE,
            created_utc="2026-12-02T02:30:00Z",
            backup_secret="synthetic-backup-key-for-tests")
        load_activate()._validate_linux_backup_profile(receipt)
        self.assertIn("authentication", receipt)
        self.assertEqual(receipt["backup_set"], BACKUP_SET)

    def test_build_linux_receipt_refuses_missing_policy_fields(self):
        with self.assertRaises(ValueError):
            linux_backup_runner.build_linux_receipt(
                native_receipt={"backup_set": BACKUP_SET, "artifacts": []},
                native_receipt_sha256="c" * 64,
                policy={k: v for k, v in POLICY.items() if k != "policy_hash"},
                source_path="/srv/sites", backup_path="/mnt/backup",
                source_device=1, backup_device=2,
                created_utc="2026-12-02T02:30:00Z",
                backup_secret="synthetic-backup-key-for-tests")

    def test_receipt_publication_is_atomic_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "backup-receipt.json"
            receipt = {"schema_version": 1}
            linux_backup_runner.write_activation_receipt(receipt, target)
            first = json.loads(target.read_text())
            self.assertEqual(first["schema_version"], 1)
            linux_backup_runner.write_activation_receipt({"schema_version": 2}, target)
            self.assertEqual(json.loads(target.read_text())["schema_version"], 2)
            leftovers = [p for p in Path(tmp).iterdir() if p.name != target.name]
            self.assertEqual(leftovers, [])

    def test_systemd_context_requires_the_invocation_id(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(linux_backup_runner.systemd_context())
        with patch.dict(os.environ, {"INVOCATION_ID": "abc"}):
            self.assertTrue(linux_backup_runner.systemd_context())


if __name__ == "__main__":
    unittest.main()


class NativeReceiptIntegration(unittest.TestCase):
    def test_native_three_role_receipt_is_not_activation_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            receipt = directory / (BACKUP_SET + "-receipt.json")
            native = {"schema_version": 2, "backup_set": BACKUP_SET,
                      "encrypted": True, "verified": True,
                      "artifacts": [{}, {}, {}]}
            receipt.write_text(json.dumps(native))
            self.assertEqual(linux_backup_runner.read_native_receipt(
                directory, BACKUP_SET), native)
            native.update(schema_version=1, artifacts=[{}, {}, {}, {}])
            receipt.write_text(json.dumps(native))
            with self.assertRaises(ValueError):
                linux_backup_runner.read_native_receipt(directory, BACKUP_SET)

    @unittest.skipUnless(os.name == "posix", "Linux filesystem semantics")
    def test_completed_export_retains_encrypted_recovery_and_preserves_old_sidecars(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, destination = root / "source", root / "destination"
            final = destination / BACKUP_SET
            source.mkdir()
            final.mkdir(parents=True)
            sidecar = source / (BACKUP_SET + "-site_config_backup.json")
            sidecar.write_text("synthetic secret")
            receipt = source / (BACKUP_SET + "-receipt.json")
            artifacts = []
            for role, suffix in linux_backup_runner.SUFFIXES.items():
                filename = BACKUP_SET + suffix
                payload = role.encode()
                (final / filename).write_bytes(payload)
                (source / filename).write_bytes(payload)
                artifacts.append({"role": role, "name": filename,
                                  "bytes": len(payload),
                                  "sha256": hashlib.sha256(payload).hexdigest()})
            native = {"schema_version": 2, "backup_set": BACKUP_SET,
                      "encrypted": True, "verified": True, "artifacts": artifacts}
            receipt.write_text(json.dumps(native))
            (final / receipt.name).write_bytes(receipt.read_bytes())
            recovery = BACKUP_SET + "-site-config.gpg"
            (final / recovery).write_bytes(b"synthetic ciphertext")
            manifest = {"backup_set": BACKUP_SET,
                        "source_receipt_sha256": linux_backup_runner.sha(receipt),
                        "artifacts": artifacts + [{
                            "role": "recovery_config", "name": recovery,
                            "bytes": 20,
                            "sha256": linux_backup_runner.sha(final / recovery)}]}
            manifest["artifacts"][3]["bytes"] = (final / recovery).stat().st_size
            (final / "export-manifest.json").write_text(json.dumps(manifest))
            with patch.object(linux_backup_runner, "authenticated_source",
                              return_value=({role: None for role in linux_backup_runner.SUFFIXES},
                                            sidecar, receipt)):
                result = linux_backup_runner.complete_export(
                    source, destination, BACKUP_SET, manifest)
            self.assertEqual(len(result["artifacts"]), 4)
            self.assertFalse(sidecar.exists())
            self.assertEqual((source / recovery).read_bytes(), (final / recovery).read_bytes())
            self.assertTrue(receipt.exists())
