"""The hosted upgrade gate must compose backup → upgrade → restore in one run.

The customer's requirement is a single confirmable sequence: a previous
install holding data → backup → the new version installed over it → data
preserved → restore from that backup → data returned. The repository already
had the first half (old → new patch upgrade with a preservation check) and,
on different sites, the second half (backup → restore → verify). Neither run
proved the two halves together, which is why "new Setup over a previous
install" could not be claimed. These tests pin the composition in
``tools/foundation/runtime_upgrade.py`` — including ordering, the
disposable restore-named target that ``product/restore.py`` requires, and the
allow-lists the restore phase depends on — so the hosted foundation-runtime
gate cannot drift back to an upgrade-only rehearsal.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UPGRADE = (ROOT / "tools/foundation/runtime_upgrade.py").read_text(encoding="utf-8")
RESTORE_VERIFIER = (ROOT / "tools/foundation/runtime_restore.py").read_text(encoding="utf-8")
ENCRYPTION_PROBE = (ROOT / "tools/foundation/runtime_encryption_key.py").read_text(encoding="utf-8")


class UpgradeRestoreCompositionTests(unittest.TestCase):
    def test_one_run_covers_fixture_backup_upgrade_restore_and_verification(self):
        """Ordered anchors: pass may only be claimed after the restore verifies.

        The backup anchor is the enable-encryption step that immediately
        precedes the backup call, and the fixture anchor is the synthetic
        business smoke run that seeds the data the backup must carry.
        """
        ordered = [
            "runtime_smoke.py",                        # synthetic business fixture
            "initialize-native-site-encryption-key",   # key exists before backup
            "prepare-native-encrypted-fixture-before-backup",
            "enable-upgrade-backup-encryption",        # backup immediately follows
            "fetch-pinned-target",                     # upgrade begins
            "target-migrate",
            "read-native-upgrade-marker",              # data preserved on new version
            "report['business_after']",                # pre-upgrade fixture consumed first
            "target-replay-migrate",
            "restore-pre-upgrade-backup",              # restore of the PRE-upgrade set
            "verify-encryption-key-survived-restore",
            "run('restore-verification'",              # records/files vs pre-upgrade fixture
            "read-restored-upgrade-marker",            # marker written pre-backup returned
            "restore_rollback",
            "report['status']='pass'",
        ]
        positions = [UPGRADE.index(anchor) for anchor in ordered]
        self.assertEqual(positions, sorted(positions),
                         "upgrade gate steps are out of order: " + ", ".join(ordered))

    def test_restore_target_is_disposable_restore_named_and_never_production(self):
        """product/restore.py admits target=disposable only for restore-named,
        non-production sites; the harness must satisfy that gate by naming, not
        by weakening it."""
        self.assertIn("upgrade-restore.localhost", UPGRADE)
        self.assertNotIn("toeflhouse.localhost", UPGRADE)
        self.assertRegex(UPGRADE, r"""["']target["']\s*:\s*["']disposable["']""")
        # Key carry into the restored site_config goes through the shared
        # fail-closed helper, never a hand-rolled conditional copy.
        self.assertIn("restore_key_into_config", UPGRADE)
        self.assertIn("product/restore.py", UPGRADE)

    def test_report_records_the_restore_evidence(self):
        for field in ("restore_source_backup", "restore_rollback",
                      "encryption_key_restore_proof",
                      "encrypted_fixture_before_backup", "business_after"):
            self.assertIn(field, UPGRADE)

    def test_scope_declares_the_restore_rehearsal_without_production_claims(self):
        self.assertIn("disposable restore of the pre-upgrade backup", UPGRADE)
        self.assertNotIn("not rollback", UPGRADE)
        self.assertIn("not full production acceptance", UPGRADE)

    def test_dependent_allowlists_admit_the_upgrade_sites(self):
        """The restore verifier and the encryption probe are separate fail-closed
        gates; both must know the new site names or the composed run dies on a
        refusal that looks like a product defect."""
        self.assertIn('"upgrade-restore.localhost"', RESTORE_VERIFIER)
        self.assertIn('("initialize", "upgrade.localhost")', ENCRYPTION_PROBE)
        self.assertIn('("prepare", "upgrade.localhost")', ENCRYPTION_PROBE)
        self.assertIn('("verify", "upgrade-restore.localhost")', ENCRYPTION_PROBE)
        # The probe must still refuse to "verify" the source site itself.
        self.assertNotIn('("verify", "upgrade.localhost")', ENCRYPTION_PROBE)
        self.assertNotIn('("initialize", "upgrade-restore.localhost")', ENCRYPTION_PROBE)


if __name__ == "__main__":
    unittest.main()
