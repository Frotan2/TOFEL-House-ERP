"""Pure, Frappe-free planner for Automatic Institutional Initialization
("Initialize TOEFL House").

Inspects a read-only site snapshot against the Owner-confirmed Afghanistan 1405
preset (toefl_house_afghanistan_1405.json) and produces a versioned, hash-sealed
plan supporting BOTH fresh and existing installations without duplicates or
overwrites. Separates automated baseline configuration from genuinely variable
Owner inputs (employees, active classes, measured room capacities, opening
financial balances). Never seeds demo students, payments, or salaries.
"""
from __future__ import annotations

import hashlib
import json

from toefl_house.setup_presets.preset import load_preset, preview_catalog, validate_preset

PLAN_VERSION = "toefl-house-afghanistan-1405-v1"

# Approved discount rule templates (always created INACTIVE / Retired; zero
# blanket waivers; 100% scholarships require a named student per Owner policy).
APPROVED_DISCOUNT_TEMPLATES = (
    ("DISC-5", "Approved 5% discount template (GM)", 5, 10,
     "Template only — General Manager approval and named student required before activation."),
    ("DISC-10", "Approved 10% discount template (GM)", 10, 20,
     "Template only — General Manager approval and named student required before activation."),
    ("DISC-15", "Approved 15% discount template (GM)", 15, 30,
     "Template only — General Manager approval and named student required before activation."),
    ("DISC-20", "Approved 20% discount template (GM)", 20, 40,
     "Template only — General Manager approval and named student required before activation."),
    ("DISC-50", "Approved 50% discount template (Owner)", 50, 50,
     "Template only — Course Owner approval and named student required before activation."),
)

# Policy shell definitions across operational modules (no invented terms for
# unconfirmed rules — shell creation prepares each module cleanly in the
# Universal Policy Management Studio without altering enforcement).
BASELINE_POLICY_SHELLS = (
    ("billing", "BILLING-DEFAULT", "TOEFL House Billing & Installment Policy",
     "Solar Hijri monthly billing, due days (1st or 25th), and placement fee timing."),
    ("class_operations", "CLASS-OPS-DEFAULT", "TOEFL House Class Operations Policy",
     "Saturday–Thursday teaching schedule (Friday off), 70-minute sessions, transfers, and waiting lists."),
    ("roster_change", "ROSTER-DEFAULT", "TOEFL House Roster Change Policy",
     "Controls permitted class lifecycle stages for roster additions, moves, and removals."),
    ("attendance_correction", "ATT-CORR-DEFAULT", "TOEFL House Attendance Correction Policy",
     "Approver role and correction window for attendance amendments."),
    ("returning_student", "RETURN-DEFAULT", "TOEFL House Returning Student Policy",
     "Verification and placement handling for returning learners."),
    ("enrollment_exit", "EXIT-DEFAULT", "TOEFL House Withdrawal & Dismissal Policy",
     "Approver role and decision references for student exits."),
    ("catalog_linkage", "CATALOG-DEFAULT", "TOEFL House Catalog Linkage Policy",
     "Links enrollments, classes, and tuition strictly to active governed program levels."),
    ("adjustment_posting", "ADJ-POST-DEFAULT", "TOEFL House Compensation Adjustment Policy",
     "Governs instructor compensation adjustments without base slip rows."),
)

OWNER_MANUAL_INPUTS = (
    {
        "key": "staff_accounts",
        "title": "Staff accounts & individual roles",
        "description": "Create named User accounts for real staff (Owner, General Manager, Finance, Reception, Academic Manager, Instructors) with branch and company scope.",
        "route": "List/User",
    },
    {
        "key": "room_capacities",
        "title": "Measured classroom capacities (Rooms 2–17)",
        "description": "Enter actual measured seating capacity per classroom (Owner guidance: 15–30 seats; conservative default 15 until measured).",
        "route": "th-academic-setup",
    },
    {
        "key": "active_classes",
        "title": "Active class cohorts & S001–S007 shift assignments",
        "description": "Open active Student Groups and link approved teachers, rooms, and male/female shift windows (morning female +10m, afternoon female -10m).",
        "route": "th-academic-desk",
    },
    {
        "key": "opening_balances",
        "title": "Legal Company opening balances & tax status",
        "description": "Finance enters verified opening AFN ledger balances and confirms legal tax classification in native ERPNext Company & Accounts forms.",
        "route": "List/Company",
    },
    {
        "key": "employee_contracts",
        "title": "Employee salaries & teacher compensation contracts",
        "description": "Configure real admin salary structures and Fixed / Skill-Based / Hybrid instructor contracts in native HRMS / Finance Desk.",
        "route": "th-finance-desk",
    },
    {
        "key": "backup_custody",
        "title": "Recovery kit & external disk backup verification",
        "description": "Save the encrypted recovery kit separately, confirm the nightly Kabul-time backup schedule and retention count, and verify a backup on an external drive.",
        "route": "th-configuration",
    },
)


def _item(domain: str, kind: str, code: str, title: str, status: str, detail: str) -> dict:
    return {
        "domain": domain,
        "kind": kind,
        "code": code,
        "title": title,
        "status": status,
        "detail": detail,
    }


def plan_institutional_baseline(snapshot: dict, preset: dict | None = None) -> dict:
    """Compare live site snapshot against Owner-confirmed Afghanistan 1405 preset.

    ``snapshot`` keys (all read-only):
      - ``time_zone``: current System Settings time_zone string
      - ``catalog``: snapshot dict accepted by ``preview_catalog``
      - ``grading_scales``: {scale_name: [(grade_code, threshold), ...]}
      - ``assessment_policies``: {code: {"has_versions": bool, "validated": bool, "family": str}}
      - ``calendars``: set/list of TH Academic Calendar codes
      - ``policy_shells``: {policy_key: [codes...]}
      - ``discount_rules``: {code: {"percentage": float, "status": str}}
      - ``catalog_can_initialize``: bool (from fresh-site installer gate)
      - ``catalog_gate_message``: str
      - ``company_currency``: str
      - ``holiday_list_has_friday``: bool
    """
    preset = validate_preset(preset or load_preset())
    items = []

    # 1. Regional & calendar settings
    tz = str(snapshot.get("time_zone") or "").strip()
    expected_tz = preset["institution"]["timezone"]
    if tz == expected_tz:
        tz_status, tz_detail = "match", f"System time zone is already {expected_tz}."
    elif tz in ("", "UTC", "Etc/UTC"):
        tz_status, tz_detail = "create", f"Will set System Settings time zone to {expected_tz}."
    else:
        tz_status, tz_detail = "review", f"Current time zone is '{tz}' (expected '{expected_tz}'). Confirm manually in System Settings."
    items.append(_item("regional", "time_zone", expected_tz,
                       f"Time zone ({expected_tz})", tz_status, tz_detail))

    currency = str(snapshot.get("company_currency") or "").strip()
    if currency == "AFN":
        items.append(_item("regional", "currency", "AFN", "Company default currency (AFN)",
                           "match", "Verified native Company uses AFN."))
    elif not currency:
        items.append(_item("regional", "currency", "AFN", "Company default currency (AFN)",
                           "manual", "Create or verify the legal Company with default currency AFN in native ERPNext."))
    else:
        items.append(_item("regional", "currency", "AFN", "Company default currency (AFN)",
                           "review", f"Company currency is '{currency}', expected AFN."))

    if snapshot.get("holiday_list_has_friday"):
        items.append(_item("regional", "weekly_off", "FRIDAY", "Weekly day off (Friday)",
                           "match", "A Holiday List already records Friday weekly-off dates."))
    else:
        items.append(_item("regional", "weekly_off", "FRIDAY", "Weekly day off (Friday)",
                           "manual", "Add Friday as the weekly day off in native Holiday List."))

    # 2. Academic catalog (Year 1405, 4 programs, 11 levels, tuition fee plans)
    cat_preview = preview_catalog(snapshot.get("catalog") or {}, preset)
    for row in cat_preview["actions"]:
        items.append(_item(
            "catalog", row["kind"], row["code"],
            f"{row['kind'].replace('_', ' ').title()}: {row['code']}",
            row["status"], row["details"],
        ))

    # 3. Native Grading Scale
    scale_spec = preset["assessment"]["grading_scale"]
    scale_name = scale_spec["name"]
    expected_intervals = [
        (x["grade"], float(x["min_percent"])) for x in scale_spec["grade_thresholds"]
    ]
    existing_scales = snapshot.get("grading_scales") or {}
    if scale_name not in existing_scales:
        items.append(_item(
            "grading_scale", "grading_scale", scale_name,
            f"Native grading scale ({scale_name})", "create",
            "A≥90, B≥80, C≥70, D≥60, F≥0 (60% pass mark).",
        ))
    else:
        actual = sorted(
            [(str(g), float(t)) for g, t in existing_scales[scale_name]],
            key=lambda pair: -pair[1],
        )
        if actual == sorted(expected_intervals, key=lambda pair: -pair[1]):
            items.append(_item(
                "grading_scale", "grading_scale", scale_name,
                f"Native grading scale ({scale_name})", "match",
                "Thresholds match Owner-confirmed scale (A=90, B=80, C=70, D=60, F=0).",
            ))
        else:
            items.append(_item(
                "grading_scale", "grading_scale", scale_name,
                f"Native grading scale ({scale_name})", "review",
                "Existing grading scale thresholds differ from the preset. Preserved without overwriting.",
            ))

    # 4. Assessment policies & initial approved numeric versions
    existing_assess = snapshot.get("assessment_policies") or {}
    for family in preset["programs"]:
        pcode = family["assessment_policy_code"]
        sequential = family.get("progression_kind") == "sequential"
        found = existing_assess.get(pcode)
        if not found:
            detail = (
                "Creates policy shell and approved initial numeric version (60% pass, 40% continuous / 60% final, 1 retake ≥7 days, best governing)."
                if sequential
                else "Creates assessment policy shell for this track (configure weights in Policy Studio)."
            )
            items.append(_item(
                "assessment", "assessment_policy", pcode,
                f"{family['title']} grading policy", "create", detail,
            ))
        elif sequential and not found.get("has_versions"):
            items.append(_item(
                "assessment", "assessment_policy_version", pcode,
                f"{family['title']} initial version", "create",
                "Adds initial Owner-confirmed numeric version (60% pass, 40/60 split, 7-day retake).",
            ))
        elif sequential and not found.get("validated"):
            items.append(_item(
                "assessment", "assessment_policy_validate", pcode,
                f"{family['title']} policy validation", "create",
                "Records validation evidence for the existing policy snapshot.",
            ))
        else:
            items.append(_item(
                "assessment", "assessment_policy", pcode,
                f"{family['title']} grading policy", "match",
                "Already configured and preserved.",
            ))

    # 5. Academic calendar (Solar Hijri 1405)
    calendars = set(snapshot.get("calendars") or ())
    cal_code = "AFG-1405"
    items.append(_item(
        "calendar", "academic_calendar", cal_code,
        "Afghanistan Solar Hijri 1405 Calendar",
        "match" if cal_code in calendars else "create",
        "Already present." if cal_code in calendars else "Creates calendar linked to Academic Year 1405 (add official public holidays in Policy Studio).",
    ))

    # 6. Operational policy shells across modules
    shells = snapshot.get("policy_shells") or {}
    for pkey, pcode, ptitle, pdesc in BASELINE_POLICY_SHELLS:
        existing_codes = list(shells.get(pkey) or ())
        if existing_codes:
            items.append(_item(
                "policies", f"policy_shell_{pkey}", existing_codes[0], ptitle,
                "match", f"Existing policy '{existing_codes[0]}' preserved.",
            ))
        else:
            items.append(_item(
                "policies", f"policy_shell_{pkey}", pcode, ptitle,
                "create", pdesc,
            ))

    # 7. Optional inactive approved discount rule templates (5/10/15/20/50%)
    existing_discounts = snapshot.get("discount_rules") or {}
    for code, title, pct, _prec, desc in APPROVED_DISCOUNT_TEMPLATES:
        found = existing_discounts.get(code)
        if not found:
            items.append(_item(
                "discounts", "discount_template", code, title,
                "create", f"Inactive template ({pct}%) — never auto-applies until linked to a named student and approved.",
            ))
        elif abs(float(found.get("percentage") or 0) - float(pct)) < 0.001:
            items.append(_item(
                "discounts", "discount_template", code, title,
                "match", f"Existing {pct}% rule preserved ({found.get('status', 'Retired')}).",
            ))
        else:
            items.append(_item(
                "discounts", "discount_template", code, title,
                "review", f"Existing rule {code} has {found.get('percentage')}% (preset is {pct}%). Preserved.",
            ))

    counts = {
        state: sum(1 for x in items if x["status"] == state)
        for state in ("create", "match", "review", "deferred", "manual")
    }
    counts["manual_owner_input"] = len(OWNER_MANUAL_INPUTS)

    domain_titles = {
        "regional": "Regional, Calendar & AFN Currency",
        "catalog": "Academic Catalog & Semester Tuition (Year 1405)",
        "grading_scale": "Native Grading Scale (A–F)",
        "assessment": "Program Assessment & Retake Policies",
        "calendar": "Academic Calendar (Solar Hijri 1405)",
        "policies": "Cross-Module Operational Policy Shells",
        "discounts": "Approved Discount Templates (Inactive by Default)",
    }
    domains = []
    for dkey, dtitle in domain_titles.items():
        ditems = [x for x in items if x["domain"] == dkey]
        domains.append({
            "key": dkey,
            "title": dtitle,
            "counts": {
                st: sum(1 for x in ditems if x["status"] == st)
                for st in ("create", "match", "review", "deferred", "manual")
            },
            "items": ditems,
        })

    canonical = json.dumps(
        {
            "version": PLAN_VERSION,
            "preset_id": preset["preset_id"],
            "items": [
                [x["domain"], x["kind"], x["code"], x["status"]] for x in items
            ],
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    plan_hash = hashlib.sha256(canonical.encode("ascii")).hexdigest()

    return {
        "mode": "READ_ONLY_PREVIEW",
        "plan_version": PLAN_VERSION,
        "preset_id": preset["preset_id"],
        "plan_hash": plan_hash,
        "counts": counts,
        "domains": domains,
        "catalog_preview": cat_preview,
        "catalog_can_initialize": bool(snapshot.get("catalog_can_initialize")),
        "catalog_gate_message": str(snapshot.get("catalog_gate_message") or ""),
        "daily_timetable": preset.get("daily_timetable"),
        "confirmed_settings": {
            "display_name": preset["institution"]["display_name"],
            "currency": preset["institution"]["currency"],
            "time_zone": preset["institution"]["timezone"],
            "academic_calendar": preset["institution"]["calendar"],
            "friday_weekly_off": bool(preset["institution"].get("friday_weekly_off", True)),
            "academic_years": preset["academic_years"],
            "placement_fee_afn": preset["assessment"]["placement"]["fee_afn_per_attempt"],
            "backup_schedule": f"{preset['backup']['requested_backup_local_time']} {preset['institution']['timezone']} ({preset['backup']['keep_count_for_optional_deletion_mode']} verified versions)",
        },
        "owner_manual_inputs": list(OWNER_MANUAL_INPUTS),
        "zero_demo_data_guaranteed": True,
        "can_apply": counts["review"] == 0 and counts["create"] > 0,
    }
