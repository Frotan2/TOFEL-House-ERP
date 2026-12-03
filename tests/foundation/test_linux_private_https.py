import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "linux_private_https", ROOT / "tools/deployment/linux_private_https.py")
https = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(https)


class LinuxPrivateHTTPS(unittest.TestCase):
    def test_exact_private_binding_and_native_ingress(self):
        text = https.render_config("erp.staff.internal", "192.168.44.10", "192.168.44.0/24")
        for expected in ("https://erp.staff.internal", "bind 192.168.44.10",
                         "remote_ip 192.168.44.0/24", "respond @excluded 403",
                         "reverse_proxy 127.0.0.1:8000", "tls internal",
                         "admin off", "skip_install_trust", "strict_sni_host on",
                         "auto_https disable_redirects", "protocols h1 h2"):
            self.assertIn(expected, text)
        self.assertNotIn("0.0.0.0", text)
        self.assertNotIn(":9000", text)

    def test_reject_unsafe_network_or_hostname(self):
        cases = [
            ("*.staff.internal", "192.168.44.10", "192.168.44.0/24"),
            ("erp.staff.internal\nreverse_proxy evil", "192.168.44.10", "192.168.44.0/24"),
            ("127.0.0.1", "192.168.44.10", "192.168.44.0/24"),
            ("erp.staff.internal", "8.8.8.8", "8.8.8.0/24"),
            ("erp.staff.internal", "127.0.0.1", "127.0.0.0/24"),
            ("erp.staff.internal", "100.64.0.5", "100.64.0.0/24"),
            ("erp.staff.internal", "192.168.44.10", "0.0.0.0/0"),
            ("erp.staff.internal", "10.1.1.10", "10.0.0.0/8"),
            ("erp.staff.internal", "192.168.45.10", "192.168.44.0/24"),
            ("erp.staff.internal", "192.168.44.0", "192.168.44.0/24"),
            ("erp.staff.internal", "192.168.44.255", "192.168.44.0/24"),
            ("erp.staff.internal", "192.168.44.10", "192.168.44.2/24"),
            ("erp.staff.internal", "::1", "::/0"),
        ]
        for values in cases:
            with self.subTest(values=values), self.assertRaises(ValueError):
                https.render_config(*values)

    def test_existing_and_symlink_destinations_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Caddyfile"
            https.write_config(path, "first")
            with self.assertRaises(FileExistsError):
                https.write_config(path, "second")
            self.assertEqual(path.read_text(), "first")
            # Windows may not grant symlink creation to the test identity.
            if os.name != "nt":
                alias = Path(directory) / "alias"
                alias.symlink_to(path)
                with self.assertRaises(FileExistsError):
                    https.write_config(alias, "second")
                self.assertEqual(path.read_text(), "first")
