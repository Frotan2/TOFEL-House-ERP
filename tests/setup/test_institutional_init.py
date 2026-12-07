"""Unit and static security tests for Automatic Institutional Initialization."""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "apps" / "toefl_house"
sys.path.insert(0, str(APP))

from toefl_house.setup_presets import institutional_init_plan as planner  # noqa: E402
from toefl_house.setup_presets.preset import load_preset  # noqa: E402

INIT_PY = APP / "toefl_house/setup_presets/institutional_init.py"
AUDIT_PY = APP / "toefl_house/configuration/audit.py"


class InstitutionalInitPlanTests(unittest.TestCase):
    def test_fresh_empty_site_plan_is_deterministic_with_zero_demo_data(self):
        p1 = planner.plan_institutional_baseline({})
        p2 = planner.plan_institutional_baseline({})
        self.assertEqual(p1["mode"], "READ_ONLY_PREVIEW")
        self.assertEqual(p1["plan_version"], planner.PLAN_VERSION)
        self.assertEqual(p1["plan_hash"], p2["plan_hash"])
        self.assertTrue(p1["zero_demo_data_guaranteed"])
        self.assertTrue(p1["can_apply"])
        self.assertEqual(p1["counts"]["review"], 0)
        self.assertGreater(p1["counts"]["create"], 40)
        self.assertEqual(len(p1["owner_manual_inputs"]), 6)

    def test_existing_matching_records_are_preserved_without_duplicates(self):
        preset = load_preset()
        scale_name = preset["assessment"]["grading_scale"]["name"]
        intervals = [
            (x["grade"], x["min_percent"])
            for x in preset["assessment"]["grading_scale"]["grade_thresholds"]
        ]
        snap = {
            "time_zone": "Asia/Kabul",
            "company_currency": "AFN",
            "holiday_list_has_friday": True,
            "grading_scales": {scale_name: intervals},
            "calendars": ["AFG-1405"],
            "policy_shells": {
                key: [code] for key, code, _title, _desc in planner.BASELINE_POLICY_SHELLS
            },
            "discount_rules": {
                code: {"percentage": pct, "status": "Retired"}
                for code, _t, pct, _p, _d in planner.APPROVED_DISCOUNT_TEMPLATES
            },
            "assessment_policies": {
                fam["assessment_policy_code"]: {"has_versions": True, "validated": True}
                for fam in preset["programs"]
            },
        }
        plan = planner.plan_institutional_baseline(snap, preset)
        by_domain = {d["key"]: d["counts"] for d in plan["domains"]}
        self.assertEqual(by_domain["regional"]["create"], 0)
        self.assertEqual(by_domain["regional"]["match"], 3)
        self.assertEqual(by_domain["grading_scale"]["match"], 1)
        self.assertEqual(by_domain["assessment"]["match"], 4)
        self.assertEqual(by_domain["calendar"]["match"], 1)
        self.assertEqual(by_domain["policies"]["match"], len(planner.BASELINE_POLICY_SHELLS))
        self.assertEqual(by_domain["discounts"]["match"], len(planner.APPROVED_DISCOUNT_TEMPLATES))
        self.assertEqual(plan["counts"]["review"], 0)

    def test_diverging_existing_records_flag_review_and_block_overwrite(self):
        preset = load_preset()
        scale_name = preset["assessment"]["grading_scale"]["name"]
        plan = planner.plan_institutional_baseline({
            "time_zone": "America/New_York",
            "company_currency": "USD",
            "grading_scales": {scale_name: [("A", 95), ("F", 0)]},
            "discount_rules": {"DISC-10": {"percentage": 25, "status": "Retired"}},
        }, preset)
        self.assertFalse(plan["can_apply"])
        self.assertEqual(plan["counts"]["review"], 4)

    def test_no_blanket_100_percent_discount_template(self):
        pcts = [pct for _c, _t, pct, _p, _d in planner.APPROVED_DISCOUNT_TEMPLATES]
        self.assertEqual(pcts, [5, 10, 15, 20, 50])
        self.assertNotIn(100, pcts)

    def test_endpoint_guards_and_audit_binding(self):
        src = INIT_PY.read_text(encoding="utf-8")
        self.assertIn('@frappe.whitelist(methods=["GET"])\ndef preview_institutional_initialization(', src)
        self.assertIn('@frappe.whitelist(methods=["POST"])\ndef initialize_toefl_house(', src)
        self.assertIn('require_authority("business_policy")', src)
        self.assertIn('before_plan["plan_hash"]', src)
        self.assertIn("if conflicts:", src)
        self.assertIn('configuration_audit.execute(\n        "initialize_toefl_house"', src)

        tree = ast.parse(AUDIT_PY.read_text(encoding="utf-8"))
        bound = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == "KIND_AUTHORITY" for t in node.targets
            ):
                bound = {k.value: v.value for k, v in zip(node.value.keys, node.value.values)}
        self.assertEqual(bound.get("initialize_toefl_house"), "business_policy")


if __name__ == "__main__":
    unittest.main()
