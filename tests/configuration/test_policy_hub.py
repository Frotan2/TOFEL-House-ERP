"""Unit and static contract tests for the Universal Policy Management Studio."""
from __future__ import annotations

import ast
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "apps" / "toefl_house"
sys.path.insert(0, str(APP))

from toefl_house.configuration import policy_hub_rules as hub  # noqa: E402

AUDIT_PY = APP / "toefl_house/configuration/audit.py"
HUB_PY = APP / "toefl_house/configuration/policy_hub.py"
ACADEMIC_PY = APP / "toefl_house/academic/__init__.py"
DISCOUNT_CTRL = APP / "toefl_house/academic/doctype/th_discount_rule/th_discount_rule.py"


def _kind_authority() -> dict[str, str]:
    tree = ast.parse(AUDIT_PY.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) == "KIND_AUTHORITY" for t in node.targets
        ):
            return {k.value: v.value for k, v in zip(node.value.keys, node.value.values)}
    raise AssertionError("KIND_AUTHORITY not found")


class PolicyHubRulesTests(unittest.TestCase):
    def test_catalog_covers_every_erp_module_with_unique_keys(self):
        keys = [entry["key"] for entry in hub.POLICY_CATALOG]
        self.assertEqual(len(keys), len(set(keys)), "Duplicate policy family key")
        self.assertEqual(len(keys), 18)
        covered_modules = {entry["module"] for entry in hub.POLICY_CATALOG}
        self.assertEqual(covered_modules, set(hub.MODULES))
        for entry in hub.POLICY_CATALOG:
            self.assertTrue(entry["consumed_by"], f"{entry['key']} missing consumed_by")
            self.assertTrue(entry["term_fields"], f"{entry['key']} missing term_fields")
            self.assertTrue(entry["doctype"], f"{entry['key']} missing doctype")

    def test_unknown_policy_type_fails_closed(self):
        with self.assertRaises(ValueError):
            hub.get_policy_spec("nonexistent_policy")

    def test_diff_version_terms_billing(self):
        left = {"max_backdate_days": 3, "installments_allowed": 0, "payment_grace_days": 5}
        right = {"max_backdate_days": 7, "installments_allowed": 1, "payment_grace_days": 5, "max_installments": 4}
        diff = hub.diff_version_terms("billing", left, right)
        self.assertEqual(diff["summary"]["changed"], 2)
        self.assertEqual(diff["summary"]["added"], 1)
        by_field = {r["field"]: r for r in diff["rows"]}
        self.assertEqual(by_field["installments_allowed"]["before"], "No")
        self.assertEqual(by_field["installments_allowed"]["after"], "Yes")
        self.assertEqual(by_field["installments_allowed"]["change"], "changed")
        self.assertEqual(by_field["max_installments"]["change"], "added")
        self.assertEqual(by_field["payment_grace_days"]["change"], "unchanged")

    def test_assessment_version_summarizes_facets_without_raw_json(self):
        v1 = {
            "grading_scale": "TOEFL House GE EAP Scale 60 V1",
            "pass_rules": json.dumps({"overall": {"value": 60}}),
            "retakes": json.dumps({"max_attempts": 2, "wait_days": 7, "governing": "best"}),
            "components": json.dumps([{"code": "SPEAKING_CONT"}, {"code": "SPEAKING_FINAL"}]),
            "weights": json.dumps([
                {"component": "SPEAKING_CONT", "weight": 40},
                {"component": "SPEAKING_FINAL", "weight": 60},
            ]),
            "progression": json.dumps({"pass": "advance", "fail": "retake"}),
        }
        v2 = dict(v1, pass_rules=json.dumps({"overall": {"value": 65}}))
        diff = hub.diff_version_terms("assessment", v1, v2)
        by_field = {r["field"]: r for r in diff["rows"]}
        self.assertEqual(by_field["pass_mark_percent"]["before"], "60%")
        self.assertEqual(by_field["pass_mark_percent"]["after"], "65%")
        self.assertEqual(by_field["pass_mark_percent"]["change"], "changed")
        self.assertEqual(by_field["continuous_percent"]["before"], "40%")
        self.assertEqual(by_field["final_exam_percent"]["before"], "60%")
        self.assertEqual(by_field["retake_wait_days"]["before"], "7 days")

    def test_sensitive_backup_public_key_is_masked_and_excluded_from_prefill(self):
        row = {
            "effective_from": "2026-12-01",
            "reporting_review_days": 30,
            "backup_recovery_public_key": "age1secretkeymaterialplaceholder000000",
        }
        terms = hub.extract_display_terms("owner_operations", row)
        self.assertNotIn("age1secret", terms["backup_recovery_public_key"])
        self.assertEqual(terms["backup_recovery_public_key"], "Configured (key stored safely)")
        prefill = hub.safe_prefill_for_edit("owner_operations", row, "2026-12-08")
        self.assertNotIn("backup_recovery_public_key", prefill)
        self.assertEqual(prefill["effective_from"], "2026-12-08")
        self.assertEqual(prefill["reporting_review_days"], 30)

    def test_next_effective_date_is_monotone(self):
        self.assertEqual(hub.next_effective_date([], "2026-12-07"), "2026-12-07")
        self.assertEqual(
            hub.next_effective_date([{"effective_from": "2026-12-07"}], "2026-12-07"),
            "2026-12-08",
        )
        self.assertEqual(
            hub.next_effective_date([{"effective_from": "2026-12-20"}], "2026-12-07"),
            "2026-12-21",
        )
        self.assertEqual(
            hub.next_effective_date([{"effective_from": "2026-01-01"}], "2026-12-07"),
            "2026-12-07",
        )

    def test_classify_version_state(self):
        self.assertEqual(
            hub.classify_version_state({"effective_from": "2026-12-01"}, "2026-12-01", "2026-12-07", "Active"),
            "Effective",
        )
        self.assertEqual(
            hub.classify_version_state({"effective_from": "2026-12-15"}, "2026-12-01", "2026-12-07", "Active"),
            "Scheduled",
        )
        self.assertEqual(
            hub.classify_version_state({"effective_from": "2026-06-01"}, "2026-12-01", "2026-12-07", "Active"),
            "Historical",
        )
        self.assertEqual(
            hub.classify_version_state({"effective_from": "2026-12-01"}, "2026-12-01", "2026-12-07", "Retired"),
            "Retired",
        )

    def test_impact_preview_modes(self):
        active_ver = hub.build_impact_preview("billing", True, "2026-12-15", "2026-12-07", {"changed": 2})
        self.assertEqual(active_ver["mode"], "new_version")
        self.assertIn("2026-12-15", active_ver["timing"])
        self.assertEqual(active_ver["changed_fields_count"], 2)

        active_disc = hub.build_impact_preview("discount_rule", True)
        self.assertEqual(active_disc["mode"], "duplicate_or_deactivate")

        draft_disc = hub.build_impact_preview("discount_rule", False)
        self.assertEqual(draft_disc["mode"], "direct_draft_edit")

    def test_authority_bindings_and_no_wildcard_queries(self):
        bound = _kind_authority()
        for cmd in ("edit_discount_rule", "update_policy_metadata", "archive_policy", "duplicate_policy"):
            self.assertEqual(bound.get(cmd), "business_policy", f"{cmd} must be Course Owner only")

        src = HUB_PY.read_text(encoding="utf-8")
        self.assertNotIn('fields=["*"]', src, "policy_hub must never run wildcard column queries")
        self.assertIn('require_authority("business_policy")', src)

        acad = ACADEMIC_PY.read_text(encoding="utf-8")
        self.assertIn("def edit_discount_rule(", acad)
        self.assertIn('if doc.status == "Active":', acad.split("def edit_discount_rule(", 1)[1].split("def set_discount_rule_status(", 1)[0])

        ctrl = DISCOUNT_CTRL.read_text(encoding="utf-8")
        self.assertIn('"edit_discount_rule"', ctrl)


if __name__ == "__main__":
    unittest.main()
