import hashlib
import gzip
import io
import os
import tarfile
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("portable_backup", ROOT / "tools/deployment/portable_backup.py")
backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backup)
from native_gpg import GpgProbeError, authenticate_backup_receipt  # noqa: E402

sys.path.insert(0, str(ROOT / 'tools/deployment'))
import verify_portable_backup as receiver  # noqa: E402


class PortableBackupTests(unittest.TestCase):
    def fixture(self, source):
        name = "20261201_120000-synthetic"
        key = "synthetic-only-receipt-key"
        artifacts = []
        for role, suffix in backup.SUFFIXES.items():
            file = source / (name + suffix)
            payload = ("fixture-" + role).encode()
            file.write_bytes(payload)
            artifacts.append({"role": role, "name": file.name, "bytes": len(payload),
                              "sha256": hashlib.sha256(payload).hexdigest()})
        (source / (name + "-site_config_backup.json")).write_text(
            json.dumps({"backup_encryption_key": key}))
        receipt = authenticate_backup_receipt(
            {"schema_version": 2, "backup_set": name, "encrypted": True,
             "verified": True, "artifacts": artifacts}, key)
        (source / (name + "-receipt.json")).write_text(json.dumps(receipt))
        return name

    def test_receipt_binding_and_tampered_artifact(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            name = self.fixture(source)
            found, _, _ = backup.authenticated_source(source, name)
            self.assertEqual(set(found), set(backup.SUFFIXES))
            found["database"][0].write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                backup.authenticated_source(source, name)

    def test_forged_receipt_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            name = self.fixture(source)
            receipt = source / (name + "-receipt.json")
            payload = json.loads(receipt.read_text())
            payload["backup_set"] = "different"
            receipt.write_text(json.dumps(payload))
            with self.assertRaises(ValueError):
                backup.authenticated_source(source, name)

    def test_same_filesystem_and_traversal_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            src, dst = root / "source", root / "destination"
            src.mkdir()
            dst.mkdir(mode=0o700)
            with self.assertRaises(ValueError):
                backup.export(src, "valid", dst, root / "key", "A" * 40)
            with self.assertRaises(ValueError):
                backup.authenticated_source(src, "../other")

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "real"
            real.write_bytes(b"data")
            link = root / "link"
            link.symlink_to(real)
            with self.assertRaises(ValueError):
                backup.regular(link)

    @unittest.skipUnless(shutil.which("gpg"), "GnuPG required for real public key round trip")
    def test_public_key_encryption_and_decryption(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            home = root / "owner"
            home.mkdir(mode=0o700)
            command = ["gpg", "--batch", "--no-tty", "--homedir", str(home)]
            subprocess.run(command + ["--pinentry-mode", "loopback", "--passphrase", "",
                           "--quick-generate-key", "Synthetic Recovery <test@example.invalid>",
                           "rsa2048", "encr", "1d"], check=True, capture_output=True, timeout=60)
            listing = subprocess.check_output(command + ["--with-colons", "--fingerprint",
                                                        "--list-keys"], timeout=30).decode()
            fingerprint = next(line.split(":")[9] for line in listing.splitlines()
                               if line.startswith("fpr:"))
            public = root / "public.asc"
            public.write_bytes(subprocess.check_output(command + ["--armor", "--export",
                                                                 fingerprint], timeout=30))
            source = root / "config.json"
            source.write_bytes(b'{"backup_encryption_key":"synthetic"}')
            target = root / "config.gpg"
            with patch.object(backup.os, "fsync", wraps=os.fsync) as flush:
                backup.encrypt_sidecar(source, target, public, fingerprint)
                flush.assert_called_once()
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            clear = subprocess.check_output(command + ["--decrypt", str(target)],
                                            stderr=subprocess.DEVNULL, timeout=30)
            self.assertEqual(clear, source.read_bytes())
            with self.assertRaises(ValueError):
                backup.encrypt_sidecar(source, root / "wrong.gpg", public, "A" * 40)

    def test_receiver_verifies_exact_artifacts_and_refuses_extra_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            name = self.fixture(source)
            found, sidecar, receipt = backup.authenticated_source(source, name)
            target = root / name
            target.mkdir()
            entries = []
            for path, entry in found.values():
                shutil.copyfile(path, target / path.name)
                entries.append(entry)
            recovery = target / (name + "-site-config.gpg")
            recovery.write_bytes(b"synthetic ciphertext fixture")
            entries.append({"role": "recovery_config", "name": recovery.name,
                            "sha256": backup.sha(recovery), "bytes": recovery.stat().st_size})
            shutil.copyfile(receipt, target / receipt.name)
            manifest = target / "export-manifest.json"
            manifest.write_text(json.dumps({"schema_version": 1,
                                            "type": "portable-native-backup-export",
                                            "backup_set": name,
                                            "source_receipt_sha256": backup.sha(receipt),
                                            "recovery_fingerprint": "A" * 40,
                                            "artifacts": entries}))
            config = json.loads(sidecar.read_text())
            h = backup.sha(manifest)
            self.assertEqual(receiver.verify(target, h, config, "A" * 40)["verified_artifacts"], 4)
            (target / "unexpected.json").write_text("{}")
            with self.assertRaises(ValueError):
                receiver.verify(target, h, config, "A" * 40)

    @unittest.skipUnless(shutil.which("gpg") and Path("/dev/shm").is_dir(),
                         "Linux GnuPG and a second filesystem required")
    def test_full_encrypted_export_and_receiver_probe(self):
        with tempfile.TemporaryDirectory() as folder, \
                tempfile.TemporaryDirectory(dir="/dev/shm") as second:
            root = Path(folder)
            destination = Path(second)
            self.assertNotEqual(root.stat().st_dev, destination.stat().st_dev)
            home = root / "owner"
            home.mkdir(mode=0o700)
            command = ["gpg", "--batch", "--no-tty", "--homedir", str(home)]
            subprocess.run(command + ["--pinentry-mode", "loopback", "--passphrase", "",
                           "--quick-generate-key", "Synthetic Transport <transport@example.invalid>",
                           "rsa2048", "encr", "1d"], check=True, capture_output=True, timeout=60)
            listing = subprocess.check_output(command + ["--with-colons", "--fingerprint",
                                                        "--list-keys"], timeout=30).decode()
            fingerprint = next(line.split(":")[9] for line in listing.splitlines()
                               if line.startswith("fpr:"))
            public = root / "public.asc"
            public.write_bytes(subprocess.check_output(command + ["--armor", "--export",
                                                                 fingerprint], timeout=30))
            source = root / "native"
            source.mkdir(mode=0o700)
            name = "20261201_120001-synthetic"
            secret = "synthetic-fixture-only-key"
            tar_bytes = io.BytesIO()
            with tarfile.open(fileobj=tar_bytes, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                payload = b"synthetic file marker"
                member = tarfile.TarInfo("site/public/files/marker.txt")
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))
            entries = []
            for role, suffix in backup.SUFFIXES.items():
                plaintext = root / (role + ".fixture")
                plaintext.write_bytes(gzip.compress(b"SELECT 1;\n") if role == "database"
                                      else tar_bytes.getvalue())
                file = source / (name + suffix)
                subprocess.run(command + ["--pinentry-mode", "loopback", "--passphrase-fd", "0",
                               "--no-symkey-cache", "--output", str(file), "--symmetric",
                               str(plaintext)], input=(secret + "\n").encode(),
                               check=True, capture_output=True, timeout=30)
                entries.append({"role": role, "name": file.name, "bytes": file.stat().st_size,
                                "sha256": backup.sha(file)})
            sidecar = source / (name + "-site_config_backup.json")
            sidecar.write_text(json.dumps({"backup_encryption_key": secret}))
            receipt = authenticate_backup_receipt(
                {"schema_version": 2, "backup_set": name, "encrypted": True,
                 "verified": True, "artifacts": entries}, secret)
            (source / (name + "-receipt.json")).write_text(json.dumps(receipt))
            prior_umask = os.umask(0o077)
            try:
                snapshots = []
                real_sync = backup.sync_directory

                def observe_sync(path):
                    snapshots.append((path, (destination / name / "export-manifest.json").exists()))
                    real_sync(path)

                with patch.object(backup, "sync_directory", side_effect=observe_sync):
                    backup.export(source, name, destination, public, fingerprint)
                self.assertEqual(snapshots, [(destination / name, False),
                                             (destination / name, True), (destination, True)])
            finally:
                os.umask(prior_umask)
            exported = destination / name
            self.assertTrue(sidecar.is_file(), "Source preservation is required")
            self.assertFalse(any(p.name.endswith("_backup.json") for p in exported.iterdir()))
            clear = subprocess.check_output(command + ["--decrypt",
                                            str(exported / (name + "-site-config.gpg"))],
                                            stderr=subprocess.DEVNULL, timeout=30)
            manifest_hash = backup.sha(exported / "export-manifest.json")
            result = receiver.verify(exported, manifest_hash, json.loads(clear),
                                     fingerprint, probe_native=True)
            self.assertEqual(result["native_decrypt_probes"], 3)
            with self.assertRaises(FileExistsError):
                backup.export(source, name, destination, public, fingerprint)
            with self.assertRaises(GpgProbeError):
                receiver.probe_gpg_decrypt(exported / (name + backup.SUFFIXES["database"]),
                                           "wrong-synthetic-key")
