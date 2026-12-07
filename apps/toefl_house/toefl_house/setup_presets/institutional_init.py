"""Guarded one-click institutional initializer ("Initialize TOEFL House").

Audience: Course Owner only (business_policy authority).
Idempotent and safe on BOTH fresh and existing sites: inspects live records,
detects conflicts (refusing to overwrite diverging values), verifies the exact
plan_hash, creates only missing Owner-confirmed baseline records via existing
guarded domain commands, and returns a post-run verification summary.
Never creates students, enrollments, receipts, payments, or salary slips.
"""
from __future__ import annotations

import hashlib
import json

import frappe

from toefl_house.configuration import audit as configuration_audit
from toefl_house.policy import digest, validate_request_key
from toefl_house.setup_presets import institutional_init_plan as planner
from toefl_house.setup_presets.api import _snapshot
from toefl_house.setup_presets.catalog_plan import prepare_catalog_plan
from toefl_house.setup_presets.installer import (
    _finance_preconditions,
    _qualified_site,
    initialize_owner_catalog,
    preview_digest,
)
from toefl_house.setup_presets.preset import load_preset


def _as_bool(value, default=False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _sub_key(parent_key: str, step: str) -> str:
    h = hashlib.sha256(f"{parent_key}:{step}".encode("utf-8")).hexdigest()[:42]
    return f"THINIT-{h}"


def _collect_snapshot(preset: dict) -> dict:
    time_zone = ""
    try:
        time_zone = frappe.db.get_single_value("System Settings", "time_zone") or ""
    except Exception:
        time_zone = ""

    company_currency = ""
    companies = frappe.get_all(
        "Company", fields=["name", "default_currency"],
        limit_page_length=2, ignore_permissions=True,
    )
    if len(companies) == 1:
        company_currency = companies[0].get("default_currency") or ""

    holiday_has_friday = False
    try:
        holiday_has_friday = frappe.db.count(
            "Holiday", filters={"weekly_off": 1, "description": ["like", "%Friday%"]},
        ) > 0
    except Exception:
        holiday_has_friday = False

    catalog_snap = _snapshot()

    scale_name = preset["assessment"]["grading_scale"]["name"]
    grading_scales = {}
    if frappe.db.exists("Grading Scale", scale_name):
        rows = frappe.get_all(
            "Grading Scale Interval",
            filters={"parent": scale_name, "parenttype": "Grading Scale"},
            fields=["grade_code", "threshold"],
            order_by="threshold desc",
            limit_page_length=20,
            ignore_permissions=True,
        )
        grading_scales[scale_name] = [(r["grade_code"], r["threshold"]) for r in rows]

    assessment_policies = {}
    for row in frappe.get_all(
        "TH Assessment Policy",
        fields=["name", "code", "family", "status"],
        limit_page_length=50,
        ignore_permissions=True,
    ):
        versions = frappe.get_all(
            "TH Assessment Policy Version",
            filters={"parent": row["name"], "parenttype": "TH Assessment Policy"},
            fields=["effective_from", "grading_scale", "components", "weights",
                    "pass_rules", "rubrics", "progression", "retakes", "level_mapping"],
            order_by="effective_from asc",
            limit_page_length=50,
            ignore_permissions=True,
        )
        validated = False
        if versions:
            from toefl_house.configuration import rules as config_rules
            snap_digest = config_rules.snapshot_digest(versions)
            validated = frappe.db.count("TH Configuration Audit Event", filters={
                "target": row["name"],
                "action": "validate_assessment_policy",
                "after_hash": snap_digest,
            }) > 0
        assessment_policies[row["code"]] = {
            "name": row["name"],
            "family": row["family"],
            "status": row["status"],
            "has_versions": bool(versions),
            "validated": validated,
        }

    calendars = [
        r["code"] for r in frappe.get_all(
            "TH Academic Calendar", fields=["code"],
            limit_page_length=50, ignore_permissions=True,
        )
    ]

    shell_doctypes = {
        "billing": "TH Billing Policy",
        "class_operations": "TH Class Operations Policy",
        "roster_change": "TH Roster Change Policy",
        "attendance_correction": "TH Attendance Correction Policy",
        "returning_student": "TH Returning Student Policy",
        "enrollment_exit": "TH Enrollment Exit Policy",
        "catalog_linkage": "TH Catalog Linkage Policy",
        "adjustment_posting": "TH Adjustment Posting Policy",
    }
    policy_shells = {}
    for key, dt in shell_doctypes.items():
        if frappe.db.exists("DocType", dt):
            policy_shells[key] = [
                r["code"] for r in frappe.get_all(
                    dt, fields=["code"], limit_page_length=10, ignore_permissions=True,
                )
            ]

    discount_rules = {}
    for row in frappe.get_all(
        "TH Discount Rule",
        fields=["code", "discount_percentage", "status"],
        limit_page_length=100,
        ignore_permissions=True,
    ):
        discount_rules[row["code"]] = {
            "percentage": float(row.get("discount_percentage") or 0),
            "status": row.get("status") or "Retired",
        }

    can_init_catalog = False
    gate_message = ""
    try:
        _qualified_site()
        _finance_preconditions(lock=False)
        can_init_catalog = True
    except Exception as exc:
        can_init_catalog = False
        gate_message = str(exc) or "Fresh-site finance prerequisites not yet met."
    return {
        "time_zone": time_zone,
        "company_currency": company_currency,
        "holiday_list_has_friday": holiday_has_friday,
        "catalog": catalog_snap,
        "grading_scales": grading_scales,
        "assessment_policies": assessment_policies,
        "calendars": calendars,
        "policy_shells": policy_shells,
        "discount_rules": discount_rules,
        "catalog_can_initialize": can_init_catalog,
        "catalog_gate_message": gate_message,
    }


@frappe.whitelist(methods=["GET"])
def preview_institutional_initialization():
    """Read-only full institutional readiness & initialization preview."""
    configuration_audit.require_authority("business_policy")
    preset = load_preset()
    snapshot = _collect_snapshot(preset)
    return planner.plan_institutional_baseline(snapshot, preset)


@frappe.whitelist(methods=["POST"])
def initialize_toefl_house(
    request_key,
    expected_plan_hash,
    effective_from="",
    include_timezone=1,
    include_catalog=1,
    include_grading_scale=1,
    include_assessment=1,
    include_calendar=1,
    include_policies=1,
    include_discount_templates=0,
):
    """Idempotent one-click initialization of approved TOEFL House configuration.

    Supports both fresh and existing installations. Never overwrites existing
    records, never duplicates, never creates demo students/payments/salaries.
    """
    configuration_audit.require_authority("business_policy")
    try:
        validate_request_key(request_key)
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc

    preset = load_preset()
    before_plan = planner.plan_institutional_baseline(_collect_snapshot(preset), preset)
    if str(expected_plan_hash or "").strip() != before_plan["plan_hash"]:
        raise frappe.ValidationError(
            "The site configuration changed since you previewed it. "
            "Refresh the preview before running Initialize TOEFL House."
        )

    eff_date = str(effective_from or "").strip() or str(frappe.utils.today())[:10]
    want_tz = _as_bool(include_timezone, True)
    want_catalog = _as_bool(include_catalog, True)
    want_scale = _as_bool(include_grading_scale, True)
    want_assess = _as_bool(include_assessment, True)
    want_cal = _as_bool(include_calendar, True)
    want_policies = _as_bool(include_policies, True)
    want_discounts = _as_bool(include_discount_templates, False)

    selected_domains = set()
    if want_tz:
        selected_domains.add("regional")
    if want_catalog:
        selected_domains.add("catalog")
    if want_scale:
        selected_domains.add("grading_scale")
    if want_assess:
        selected_domains.add("assessment")
    if want_cal:
        selected_domains.add("calendar")
    if want_policies:
        selected_domains.add("policies")
    if want_discounts:
        selected_domains.add("discounts")

    conflicts = [
        item for domain in before_plan["domains"]
        if domain["key"] in selected_domains
        for item in domain["items"]
        if item["status"] == "review"
    ]
    if conflicts:
        codes = ", ".join(x["code"] for x in conflicts[:8])
        raise frappe.ValidationError(
            f"Existing conflicting settings were preserved and require Owner review first: {codes}"
        )

    created = []
    matched = []
    skipped = []

    by_domain = {d["key"]: d["items"] for d in before_plan["domains"]}

    # 1. Timezone (only when blank or UTC)
    if want_tz:
        tz_item = next((x for x in by_domain["regional"] if x["kind"] == "time_zone"), None)
        if tz_item and tz_item["status"] == "create":
            frappe.db.set_single_value("System Settings", "time_zone", "Asia/Kabul")
            created.append("System Settings time zone -> Asia/Kabul")
        elif tz_item and tz_item["status"] == "match":
            matched.append("Time zone (Asia/Kabul)")

    # 2. Academic catalog (reuse existing strictly gated atomic installer)
    if want_catalog:
        cat_create = [x for x in by_domain["catalog"] if x["status"] == "create"]
        if not cat_create:
            matched.append("Academic catalog (Year 1405, 4 programs, 11 levels, draft fees)")
        elif before_plan["catalog_can_initialize"]:
            cat_plan = prepare_catalog_plan(_snapshot(), preset)
            finance = _finance_preconditions(lock=False)
            res = initialize_owner_catalog(
                expected_plan_hash=preview_digest(cat_plan, finance),
                confirmation="APPLY_TO_NEW_COURSE_SITE",
            )
            if res.get("status") == "CATALOG_DRAFTS_INITIALIZED":
                created.append(f"Academic catalog ({len(cat_plan['actions'])} items initialized)")
            else:
                matched.append("Academic catalog")
        else:
            skipped.append(
                "Academic catalog: " + (before_plan["catalog_gate_message"]
                                        or "requires fresh-site finance prerequisites & activation authorization.")
            )

    # 3. Native Grading Scale
    scale_spec = preset["assessment"]["grading_scale"]
    scale_name = scale_spec["name"]
    if want_scale:
        sc_item = by_domain["grading_scale"][0]
        if sc_item["status"] == "create":
            from toefl_house.setup_presets.native_grading_scale import create_owner_grading_scale
            intervals = json.dumps([
                {"grade_code": x["grade"], "threshold": x["min_percent"]}
                for x in scale_spec["grade_thresholds"]
            ])
            create_owner_grading_scale(
                request_key=_sub_key(request_key, "grading-scale"),
                grading_scale_name=scale_name,
                intervals=intervals,
                reason="Initialize Owner-confirmed TOEFL House 100-point grading scale (1405 preset).",
            )
            created.append(f"Native grading scale: {scale_name}")
        else:
            matched.append(f"Native grading scale: {scale_name}")

    # 4. Assessment policies & initial approved numeric versions
    if want_assess:
        from toefl_house.academic import (
            create_assessment_policy,
            validate_assessment_policy,
        )
        from toefl_house.setup_presets.owner_policy_forms import (
            configure_initial_assessment,
        )
        scale_exists = bool(frappe.db.exists("Grading Scale", scale_name))
        for family in preset["programs"]:
            fcode = family["code"]
            pcode = family["assessment_policy_code"]
            if not frappe.db.exists("TH Academic Program", {"code": fcode, "status": "Active"}):
                skipped.append(f"Assessment policy {pcode}: active program {fcode} not present yet.")
                continue
            existing_name = frappe.db.get_value("TH Assessment Policy", {"code": pcode}, "name")
            if not existing_name:
                create_assessment_policy(
                    request_key=_sub_key(request_key, f"assess-shell-{pcode}"),
                    family=fcode,
                    code=pcode,
                    title=f"{family['title']} grading policy",
                    description="Initialized from Owner-confirmed TOEFL House 1405 preset.",
                )
                created.append(f"Assessment policy: {pcode}")
                existing_name = frappe.db.get_value("TH Assessment Policy", {"code": pcode}, "name")
            if family.get("progression_kind") == "sequential" and existing_name:
                has_ver = frappe.db.count(
                    "TH Assessment Policy Version",
                    filters={"parent": existing_name, "parenttype": "TH Assessment Policy"},
                ) > 0
                if not has_ver:
                    if not scale_exists:
                        skipped.append(f"Assessment version {pcode}: create grading scale {scale_name} first.")
                    else:
                        sw = family["assessment_skill_weights_percent"]
                        configure_initial_assessment(
                            request_key=_sub_key(request_key, f"assess-ver-{pcode}"),
                            policy=pcode,
                            effective_from=eff_date,
                            grading_scale=scale_name,
                            passing_score=preset["assessment"]["overall_pass_percent"],
                            retake_wait_days=preset["assessment"]["retake"]["wait_days"],
                            continuous_percent=preset["assessment"]["continuous_percent"],
                            speaking=sw.get("speaking", 0),
                            listening=sw.get("listening", 0),
                            writing=sw.get("writing", 0),
                            reading=sw.get("reading", 0),
                            grammar=sw.get("grammar", 0),
                            vocabulary=sw.get("vocabulary", 0),
                            reason="Initialize Owner-confirmed 1405 assessment policy version.",
                        )
                        created.append(f"Assessment policy version: {pcode} (effective {eff_date})")
                        has_ver = True
                if has_ver:
                    from toefl_house.configuration import rules as config_rules
                    vrows = frappe.get_all(
                        "TH Assessment Policy Version",
                        filters={"parent": existing_name, "parenttype": "TH Assessment Policy"},
                        fields=["effective_from", "grading_scale", "components", "weights",
                                "pass_rules", "rubrics", "progression", "retakes", "level_mapping"],
                        order_by="effective_from asc", limit_page_length=50,
                        ignore_permissions=True,
                    )
                    sdig = config_rules.snapshot_digest(vrows)
                    already_val = frappe.db.count("TH Configuration Audit Event", filters={
                        "target": existing_name,
                        "action": "validate_assessment_policy",
                        "after_hash": sdig,
                    }) > 0
                    if not already_val:
                        validate_assessment_policy(
                            request_key=_sub_key(request_key, f"assess-val-{pcode}"),
                            policy=pcode,
                        )
                        created.append(f"Validated assessment policy: {pcode}")
                    else:
                        matched.append(f"Assessment policy: {pcode}")
            else:
                matched.append(f"Assessment policy shell: {pcode}")

    # 5. Academic Calendar (Solar Hijri 1405)
    if want_cal:
        cal_item = by_domain["calendar"][0]
        if cal_item["status"] == "create":
            from toefl_house.teaching.calendars import create_academic_calendar
            yr = "1405" if frappe.db.exists("Academic Year", "1405") else ""
            create_academic_calendar(
                request_key=_sub_key(request_key, "calendar-1405"),
                code="AFG-1405",
                title="Afghanistan Solar Hijri 1405 Calendar",
                academic_year=yr,
                description="Official institute calendar for 1405 (Friday weekly off; record public holidays here).",
            )
            created.append("Academic calendar: AFG-1405")
        else:
            matched.append("Academic calendar: AFG-1405")

    # 6. Cross-module operational policy shells
    if want_policies:
        creators = {
            "billing": "toefl_house.finance.policies.create_billing_policy",
            "class_operations": "toefl_house.teaching.class_operations.create_class_operations_policy",
            "roster_change": "toefl_house.teaching.policies.create_roster_change_policy",
            "attendance_correction": "toefl_house.teaching.attendance_corrections.create_attendance_correction_policy",
            "returning_student": "toefl_house.admission.policies.create_returning_student_policy",
            "enrollment_exit": "toefl_house.enrollment.exits.create_enrollment_exit_policy",
            "catalog_linkage": "toefl_house.academic.catalog_linkage.create_catalog_linkage_policy",
            "adjustment_posting": "toefl_house.teaching.adjustment_posting.create_adjustment_posting_policy",
        }
        for pkey, pcode, ptitle, pdesc in planner.BASELINE_POLICY_SHELLS:
            row = next((x for x in by_domain["policies"] if x["kind"] == f"policy_shell_{pkey}"), None)
            if not row or row["status"] == "match":
                matched.append(ptitle)
                continue
            fn = frappe.get_attr(creators[pkey])
            fn(
                request_key=_sub_key(request_key, f"shell-{pkey}"),
                code=pcode,
                title=ptitle,
                description=pdesc,
            )
            created.append(f"Policy shell: {ptitle}")

    # 7. Optional inactive approved discount rule templates (5/10/15/20/50%)
    if want_discounts:
        from toefl_house.academic import create_discount_rule
        for code, title, pct, prec, desc in planner.APPROVED_DISCOUNT_TEMPLATES:
            if frappe.db.exists("TH Discount Rule", {"code": code}):
                matched.append(f"Discount template: {code}")
                continue
            create_discount_rule(
                request_key=_sub_key(request_key, f"disc-{code}"),
                code=code,
                title=title,
                discount_percentage=pct,
                precedence=prec,
                description=desc,
                student="",
            )
            created.append(f"Inactive discount template: {code} ({pct}%)")

    # Post-execution verification snapshot
    after_plan = planner.plan_institutional_baseline(_collect_snapshot(preset), preset)

    def work(actor):
        summary = {
            "status": "INITIALIZED" if created else "ALREADY_MATCHED",
            "plan_version": planner.PLAN_VERSION,
            "created_count": len(created),
            "matched_count": len(matched),
            "skipped_count": len(skipped),
            "created": created,
            "matched": matched,
            "skipped": skipped,
            "verification": {
                "remaining_create": after_plan["counts"]["create"],
                "total_matched": after_plan["counts"]["match"],
                "conflicts": after_plan["counts"]["review"],
                "plan_hash_after": after_plan["plan_hash"],
                "passed": after_plan["counts"]["review"] == 0,
            },
            "remaining_owner_inputs": after_plan["owner_manual_inputs"],
        }
        return summary, {
            "target": planner.PLAN_VERSION,
            "before_hash": before_plan["plan_hash"],
            "after_hash": digest(summary),
        }

    return configuration_audit.execute(
        "initialize_toefl_house", request_key,
        {
            "expected_plan_hash": expected_plan_hash,
            "effective_from": eff_date,
            "include_timezone": want_tz,
            "include_catalog": want_catalog,
            "include_grading_scale": want_scale,
            "include_assessment": want_assess,
            "include_calendar": want_cal,
            "include_policies": want_policies,
            "include_discount_templates": want_discounts,
        },
        work,
    )
