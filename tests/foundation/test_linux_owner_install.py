"""Owner-controlled local deployment: real OpenPGP and no-pull contract."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_install as installer
host = installer.host
REV = "a" * 40
HASH = "b" * 64
IMAGE = "sha256:" + "c" * 64
MANIFEST = {"image": {"config_digest": IMAGE, "labels": {}},
            "qualification": {"repository": host.REPOSITORY}}


@unittest.skipUnless(shutil.which("gpg") and shutil.which("gpgv"), "OpenPGP tools required")
class RealOwnerSignature(unittest.TestCase):
    def test_real_signature_tamper_wrong_pin_and_missing_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keyhome = root / "signer"
            keyhome.mkdir(mode=0o700)
            trust = root / "trust"
            trust.mkdir(mode=0o700)
            release = root / "release"
            release.mkdir()
            manifest = release / "release-manifest.json"
            manifest.write_text(json.dumps({"source_revision": REV}))
            command = ["gpg", "--batch", "--homedir", str(keyhome)]
            try:
                subprocess.run(command + ["--pinentry-mode", "loopback", "--passphrase", "",
                    "--quick-generate-key", "Synthetic ERP test <test@example.invalid>",
                    "ed25519", "sign", "1d"], check=True, capture_output=True, timeout=30)
                keys = subprocess.check_output(command + ["--with-colons", "--list-keys"], text=True)
                fingerprint = next(line.split(":")[9] for line in keys.splitlines()
                                   if line.startswith("fpr:"))
                (trust / "publisher.gpg").write_bytes(
                    subprocess.check_output(command + ["--export", fingerprint]))
                pin = trust / "publisher.fingerprint"
                pin.write_text(fingerprint + "\n")
                sig = release / "release-manifest.json.sig"
                subprocess.run(command + ["--digest-algo", "SHA256", "--detach-sign",
                    "--output", str(sig), str(manifest)], check=True, capture_output=True, timeout=30)
                with patch.object(host, "OWNER_TRUST_DIRECTORY", trust), \
                     patch.object(host, "assert_trusted_path"):
                    host.verify_owner_signature(release)
                    pin.write_text("A" * 40)
                    with self.assertRaises(host.QualificationRefused):
                        host.verify_owner_signature(release)
                    pin.write_text(fingerprint)
                    manifest.write_text("tampered")
                    with self.assertRaises(subprocess.CalledProcessError):
                        host.verify_owner_signature(release)
                    sig.unlink()
                    with self.assertRaises(OSError):
                        host.verify_owner_signature(release)
            finally:
                subprocess.run(["gpgconf", "--homedir", str(keyhome), "--kill", "gpg-agent"],
                               capture_output=True, timeout=10)


class LocalInstallContract(unittest.TestCase):
    def test_identity_is_only_proposed(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "assert_trusted_path"):
            release = Path(tmp)
            path = release / "release-manifest.json"
            path.write_text(json.dumps({"source_revision": REV}))
            self.assertEqual(host.owner_release_identity(release), (host.digest(path), REV))
            path.write_text(json.dumps({"source_revision": "main"}))
            with self.assertRaises(host.QualificationRefused):
                host.owner_release_identity(release)

    def test_owner_verification_fails_before_git_and_manifest(self):
        with patch.object(host, "assert_trusted_path"), \
             patch.object(host, "verify_owner_signature", side_effect=host.QualificationRefused("bad signature")), \
             patch.object(host, "run") as run, patch.object(host, "verify_release") as verify:
            with self.assertRaises(host.QualificationRefused):
                host.verify_owner_release(Path("/release"), HASH, REV)
            run.assert_not_called()
            verify.assert_not_called()

    def test_local_preflight_missing_dependencies_never_claims_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "product").mkdir()
            with patch.object(host, "ROOT", root), patch.object(host, "assert_local_engine"), \
                 patch.object(host, "assert_trusted_path"), \
                 patch.object(host, "verify_owner_release", return_value=MANIFEST), \
                 patch.object(host, "runtime_dependency_images", side_effect=host.QualificationRefused("missing")), \
                 patch.object(host, "docker") as docker:
                with self.assertRaises(host.QualificationRefused):
                    host._fresh_trial(root, HASH, REV, owner_signed=True)
                self.assertFalse((root / "product/data").exists())
                docker.assert_not_called()

    def test_owner_path_never_calls_github_or_pulls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "product").mkdir()
            image = json.dumps([{"Id": IMAGE, "Config": {"Labels": {}},
                                  "Os": "linux", "Architecture": "amd64"}])
            with patch.object(host, "ROOT", root), \
                 patch.object(host, "assert_local_engine", return_value={"MemTotal": 8 * host.GIB}), \
                 patch.object(host, "assert_trusted_path"), \
                 patch.object(host, "verify_owner_release", return_value=MANIFEST) as verify, \
                 patch.object(host, "verify_publisher") as github, \
                 patch.object(host, "runtime_dependency_images") as dependencies, \
                 patch.object(host.os, "fchown"), \
                 patch.object(host, "docker", side_effect=["", "", "", "", image]), \
                 patch.object(host, "compose") as compose, contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(host._fresh_trial(root, HASH, REV, owner_signed=True), MANIFEST)
                verify.assert_called_once_with(root, HASH, REV)
                github.assert_not_called()
                self.assertEqual(dependencies.call_count, 2)
                compose.assert_called_once_with("up", "-d", "--no-build", "--pull", "never", timeout=3600)
                self.assertEqual(host.read_install_progress(root / "product/data")["stage"], "complete")

    def test_simple_local_cli_derives_identity_without_manual_sha(self):
        with patch.object(installer, "doctor"), \
             patch.object(host, "owner_release_identity", return_value=(HASH, REV)), \
             patch.object(host, "fresh_trial", return_value=MANIFEST) as install, \
             patch.object(installer, "trial_marker", return_value={"revision": REV, "image_id": IMAGE}), \
             patch.object(installer, "wait_ready", return_value={"status": installer.READY}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(installer.main(["install-local", "--release", "/release",
                                             "--synthetic-only"]), 0)
            install.assert_called_once_with(Path("/release"), HASH, REV, owner_signed=True)

    def test_verify_local_is_read_only_and_reports_rejection(self):
        with patch.object(installer, "doctor"), \
             patch.object(host, "owner_release_identity", return_value=(HASH, REV)), \
             patch.object(host, "verify_owner_release", return_value=MANIFEST), \
             patch.object(host, "fresh_trial") as install, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(installer.main(["verify-local", "--release", "/release"]), 0)
            self.assertEqual(json.loads(output.getvalue())["production_authorization"], "REJECT")
            install.assert_not_called()

    @unittest.skipUnless(shutil.which("sh"), "shell required")
    def test_setup_launcher_help_and_invalid_arguments(self):
        script = ROOT / "setup.sh"
        for args, code in [(["--help"], 0), (["install-trial"], 2),
                           (["install-trial", "relative/path"], 2),
                           (["delete"], 2), (["status", "extra"], 2)]:
            result = subprocess.run(["sh", str(script), *args], capture_output=True,
                                    text=True, timeout=10)
            self.assertEqual(result.returncode, code)
            self.assertNotIn("Traceback", result.stdout + result.stderr)

    def test_owner_mode_does_not_bypass_original_release_validation(self):
        with patch.object(host, "assert_trusted_path"), \
             patch.object(host, "verify_owner_signature"), patch.object(host, "run", side_effect=[REV, ""]), \
             patch.object(host, "verify_release", side_effect=host.QualificationRefused("bad gates")):
            with self.assertRaises(host.QualificationRefused):
                host.verify_owner_release(Path("/release"), HASH, REV)


if __name__ == "__main__":
    unittest.main()
