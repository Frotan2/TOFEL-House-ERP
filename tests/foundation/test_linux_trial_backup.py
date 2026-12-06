from pathlib import Path
import sys
import tempfile
import unittest
import hashlib
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_trial_backup as trial  # noqa: E402


class TrialBackupContracts(unittest.TestCase):
    image = "sha256:" + "a" * 64

    def test_marker_is_not_production_authorization(self):
        marker = {"schema_version": 1, "scope": "SYNTHETIC TRIAL ONLY",
                  "revision": "b" * 40, "image_id": self.image,
                  "production_authorization": "REJECT"}
        self.assertEqual(trial.validate_trial_marker(marker, "b" * 40), self.image)
        with self.assertRaises(ValueError):
            trial.validate_trial_marker(marker, "c" * 40)
        marker["production_authorization"] = "APPROVE"
        with self.assertRaises(ValueError):
            trial.validate_trial_marker(marker, "b" * 40)

    def test_all_writers_must_be_stopped_and_restart_fenced(self):
        observed = {name: {"state": "exited" if name in trial.APPLICATION else "running",
                           "restart": "no", "image": self.image}
                    for name in trial.SERVICES}
        trial.assert_quiescent(observed, self.image)
        observed["worker"]["restart"] = "unless-stopped"
        with self.assertRaises(ValueError):
            trial.assert_quiescent(observed, self.image)
        observed["worker"]["restart"] = "no"
        observed["web"]["state"] = "running"
        with self.assertRaises(ValueError):
            trial.assert_quiescent(observed, self.image)

    def test_existing_sidecar_refused_and_old_receipts_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            old = source / "older-receipt.json"
            old.write_text("{}")
            before = trial.set_names(source)
            (source / "newer-receipt.json").write_text("{}")
            self.assertEqual(trial.new_set(source, before), "newer")
            old.unlink()
            with self.assertRaises(ValueError):
                trial.new_set(source, before)
            (source / "newer-site_config_backup.json").write_text("{}")
            with self.assertRaises(ValueError):
                trial.set_names(source)

    def test_recovery_preflight_uses_a_private_snapshot_and_probes_encryption(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            public = directory / "owner.asc"
            public.write_bytes(b"synthetic-public-key\n")
            with patch.object(trial, "encrypt_sidecar") as encrypt:
                snapshot, digest = trial.preflight_recovery_key(public, "A" * 40, directory)
            self.assertEqual(snapshot.read_bytes(), b"synthetic-public-key\n")
            self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)
            self.assertEqual(digest, hashlib.sha256(snapshot.read_bytes().strip()).hexdigest())
            encrypt.assert_called_once_with(directory / "probe.txt", directory / "probe.gpg",
                                            snapshot, "A" * 40)
            public.write_bytes(b"changed")
            self.assertEqual(snapshot.read_bytes(), b"synthetic-public-key\n")

    def test_recovery_preflight_rejects_invalid_key_and_failed_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            public = directory / "owner.asc"
            public.write_bytes(b"PRIVATE KEY")
            with patch.object(trial, "encrypt_sidecar") as encrypt:
                with self.assertRaises(ValueError):
                    trial.preflight_recovery_key(public, "A" * 40, directory)
                encrypt.assert_not_called()
            public.write_bytes(b"synthetic-public-key")
            with patch.object(trial, "encrypt_sidecar", side_effect=ValueError("unusable key")):
                with self.assertRaises(ValueError):
                    trial.preflight_recovery_key(public, "A" * 40, directory)

    def test_native_script_uses_existing_backup_and_owner_policy(self):
        compile(trial.NATIVE, "<trial-native>", "exec")
        for expected in ("site_mode()", '!= "REFUSED"', "current_backup_policy()",
                         "Preserve all valid backup sets", "encrypt_backup", "_native_backup(preserve_policy_hash="):
            self.assertIn(expected, trial.NATIVE)
        self.assertNotIn("set_single_value", trial.NATIVE)
        self.assertNotIn("activate(", trial.NATIVE)

    def test_trial_and_scheduled_backup_share_lock_and_compose_profile(self):
        import linux_backup_runner as scheduled
        self.assertEqual(trial.BACKUP_LOCK, scheduled.LOCK)
        profile = ["-f", "/base.yml", "-f", "/verified-override.json"]
        with patch.object(trial, "compose_files", return_value=profile) as files, \
                patch.object(trial.subprocess, "run") as process:
            trial.execute_native("a" * 64)
        files.assert_called_once_with(trial.ROOT)
        self.assertIn("/verified-override.json", process.call_args.args[0])
