import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_r2_backup as r2  # noqa: E402


class Remote:
    def __init__(self):
        self.objects = {}
        self.puts = []

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return self

    def paginate(self, **kwargs):
        yield {"Contents": [{"Key": key, "Size": len(data), "StorageClass": "STANDARD"}
                            for key, data in self.objects.items()]}

    def get_object(self, **kwargs):
        data = self.objects[kwargs["Key"]]
        return {"ContentLength": len(data), "Body": io.BytesIO(data)}

    def put_object(self, **kwargs):
        assert kwargs["IfNoneMatch"] == "*"
        assert kwargs["StorageClass"] == "STANDARD"
        key = kwargs["Key"]
        assert key not in self.objects
        data = kwargs["Body"].read()
        assert len(data) == kwargs["ContentLength"]
        self.objects[key] = data
        self.puts.append(key)


class R2Transport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "backup-1"
        self.directory.mkdir()
        for filename in ("backup-1-database-enc.sql.gz", "backup-1-files-enc.tar",
                         "backup-1-private-files-enc.tar", "backup-1-site-config.gpg",
                         "backup-1-receipt.json", "export-manifest.json"):
            (self.directory / filename).write_bytes(filename.encode())
        self.remote = Remote()
        for name in ("private_root_path", "verify"):
            mocked = patch.object(r2, name)
            mocked.start()
            self.addCleanup(mocked.stop)

    def replicate(self):
        return r2.replicate(self.remote, "private-bucket", self.directory, {}, "A" * 40)

    def test_manifest_last_and_retry_no_overwrite(self):
        result = self.replicate()
        self.assertEqual(result["uploaded_objects"], 6)
        self.assertTrue(self.remote.puts[-1].endswith("/export-manifest.json"))
        result = self.replicate()
        self.assertEqual(result["uploaded_objects"], 0)
        self.assertEqual(len(self.remote.puts), 6)

    def test_partial_retry(self):
        path = self.directory / "backup-1-database-enc.sql.gz"
        self.remote.objects["backup-1/" + path.name] = path.read_bytes()
        self.assertEqual(self.replicate()["uploaded_objects"], 5)

    def test_conflict_detected_without_upload(self):
        path = self.directory / "backup-1-database-enc.sql.gz"
        self.remote.objects["backup-1/" + path.name] = b"x" * path.stat().st_size
        with self.assertRaises(ValueError):
            self.replicate()
        self.assertEqual(self.remote.puts, [])

    def test_capacity_refuses_before_writes(self):
        with patch.object(r2, "CAP", 1):
            with self.assertRaisesRegex(ValueError, "ceiling"):
                self.replicate()
        self.assertEqual(self.remote.puts, [])

    def test_missing_object_after_manifest_refused(self):
        self.remote.objects["backup-1/export-manifest.json"] = (
            self.directory / "export-manifest.json").read_bytes()
        with self.assertRaises(ValueError):
            self.replicate()
        self.assertEqual(self.remote.puts, [])

    def test_remote_hash_mismatch(self):
        self.remote.objects["x"] = b"wrong"
        with self.assertRaises(ValueError):
            r2.check_remote(self.remote, "private-bucket", "x", 5,
                            hashlib.sha256(b"right").hexdigest())

    def test_invalid_export_never_contacts_remote(self):
        with patch.object(r2, "verify", side_effect=ValueError("invalid export")):
            with self.assertRaises(ValueError):
                self.replicate()
        self.assertEqual(self.remote.puts, [])
