from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/deployment"))
import linux_r2_schedule as r2  # noqa: E402


class Schedule(unittest.TestCase):
    def kwargs(self):
        return dict(python="/opt/th-r2/bin/python", runner="/opt/erp/tools/deployment/linux_r2_backup.py",
                    config="/etc/toefl-house/r2.json", folder="/mnt/backup/erp", schedule="04:30")

    def test_timer_and_resource_priority(self):
        units = r2.units(**self.kwargs())
        self.assertIn("OnCalendar=*-*-* 04:30:00 Asia/Kabul", units[r2.TIMER])
        self.assertIn("Persistent=true", units[r2.TIMER])
        service = units[r2.SERVICE]
        self.assertIn("RequiresMountsFor=/mnt/backup/erp", service)
        self.assertIn("Nice=15", service)
        self.assertIn("Restart=on-failure", service)
        self.assertIn("ProtectSystem=strict", service)
        self.assertNotIn("delete", service)

    def test_reject_unit_injection(self):
        for field, value in (("python", "/tmp/python --evil"), ("runner", "/tmp/../script"),
                             ("config", "/tmp/%n"), ("folder", "/tmp/x\nExecStart=bad"),
                             ("schedule", "25:00")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                r2.units(**dict(self.kwargs(), **{field: value}))

    def test_install_idempotent_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            units = r2.units(**self.kwargs())
            r2.install_units(units, folder)
            r2.install_units(units, folder)
            self.assertEqual((folder / r2.TIMER).read_text(), units[r2.TIMER])
            (folder / r2.TIMER).write_text("preexisting")
            with self.assertRaises(ValueError):
                r2.install_units(units, folder)
            self.assertEqual((folder / r2.TIMER).read_text(), "preexisting")

    def test_refuse_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            target = folder / "target"
            target.write_text("preserve")
            (folder / r2.TIMER).symlink_to(target)
            with self.assertRaises(ValueError):
                r2.install_units(r2.units(**self.kwargs()), folder)
            self.assertFalse((folder / r2.SERVICE).exists())
            self.assertEqual(target.read_text(), "preserve")
