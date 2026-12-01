import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("portable_backup", ROOT / "tools/deployment/portable_backup.py")
backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backup)
from native_gpg import authenticate_backup_receipt  # noqa: E402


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
