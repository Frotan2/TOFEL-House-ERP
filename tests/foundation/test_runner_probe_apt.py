"""Offline regression tests for bounded, authenticated runner acquisition."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.foundation.runner_probe import NATIVE_LIBRARIES, install_native_libraries


class RunnerAptTests(unittest.TestCase):
    def exercise(self, failure=None, error=None):
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "os.txt").write_text("VERSION_CODENAME=noble\n")

            def run(name, command, **kwargs):
                calls.append((name, command, kwargs))
                if name == failure:
                    raise error

            with patch("tools.foundation.runner_probe.Path.is_file", return_value=True):
                source = install_native_libraries(run, root, root)
            return source, calls

    def test_default_download_before_install(self):
        source, calls = self.exercise()
        self.assertIn("default", source)
        self.assertEqual([row[0] for row in calls], [
            "apt-update", "apt-download", "native-libraries"])
        self.assertIn("--download-only", calls[1][1])
        self.assertIn("--no-download", calls[2][1])
        self.assertEqual(calls[2][1][-len(NATIVE_LIBRARIES):], NATIVE_LIBRARIES)

    def test_update_or_download_timeout_uses_authenticated_fallback(self):
        for stage in ("apt-update", "apt-download"):
            for error in (RuntimeError("mirror failed"), subprocess.TimeoutExpired("apt", 480)):
                with self.subTest(stage=stage, error=type(error).__name__):
                    source, calls = self.exercise(stage, error)
                    self.assertIn("alternate", source)
                    names = [row[0] for row in calls]
                    self.assertIn("apt-fallback-update", names)
                    self.assertIn("apt-fallback-download", names)
                    self.assertEqual(names.count("native-libraries"), 1)
                    command = calls[-1][1]
                    self.assertIn("--no-download", command)
                    self.assertIn("Acquire::AllowInsecureRepositories=false", command)
                    self.assertIn("Dir::Etc::sourceparts=-", command)
                    self.assertIn("--kill-after=10s", command)

    def test_dpkg_failure_never_retries_with_another_mirror(self):
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "os.txt").write_text("VERSION_CODENAME=noble\n")

            def run(name, command, **kwargs):
                calls.append(name)
                if name == "native-libraries":
                    raise subprocess.TimeoutExpired(command, 480)

            with self.assertRaises(subprocess.TimeoutExpired):
                install_native_libraries(run, root, root)
        self.assertEqual(calls, ["apt-update", "apt-download", "native-libraries"])
