"""Guarded Universal Policy Management Hub endpoints (Course Owner only).

Provides unified, audited, read-and-manage operations over every configurable
business policy in the ERP without creating parallel ledgers or bypassing any
existing domain controller or hash-chained audit trail.
"""
from __future__ import annotations

import hashlib
import json

import frappe

from toefl_house.academic import rules as academic_rules
from toefl_house.configuration import audit as configuration_audit
from toefl_house.configuration import policy_hub_rules as hub
from toefl_house.configuration import rules as configuration_rules
from toefl_house.policy import clock_text, digest, validate_request_key

MAX_POLICIES_PER_FAMILY = 50
MAX_VERSIONS = 100
MAX_AUDIT_EVENTS = 25
CONFIG_AUDIT = "TH Configuration Audit Event"


def _require_owner():
    return configuration_audit.require_authority("business_policy")


def _derived_key(parent_key: str, step: str) -> str:
    raw = hashlib.sha256(f"{parent_key}:{step}".encode("utf-8")).hexdigest()[:44]
    return f"PHUB-{raw}"


def _validation_exists(target: str, action: str, snapshot: str) -> bool:
    if not action or not snapshot:
        return False
    return frappe.db.count(CONFIG_AUDIT, filters={
        "target": target,
        "action": action,
        "after_hash": snapshot,
    }) > 0


def _latest_archive_reason(target: str) -> str:
    rows = frappe.get_all(
        CONFIG_AUDIT,
        filters={"target": target, "action": "archive_policy"},
        fields=["creation", "actor"],
        order_by="creation desc",
        limit_page_length=1,
        ignore_permissions=True,
    )
    if not rows:
        return ""
    row = rows[0]
    return f"Archived on {str(row.get('creation') or '')[:10]} by {row.get('actor') or 'Owner'}"


def _version_summary_items(spec: dict, policy_row: dict, today: str) -> dict:
    key = spec["key"]
    versions = frappe.get_all(
        spec["version_doctype"],
        filters={"parent": policy_row["name"], "parenttype": spec["doctype"]},
        fields=list(spec["raw_version_fields"]),
        order_by="effective_from asc",
        limit_page_length=MAX_VERSIONS,
        ignore_permissions=True,
    )
    snapshot = configuration_rules.snapshot_digest(versions) if versions else ""
    evidence = []
    if spec["supports_validation"] and versions:
        if _validation_exists(policy_row["name"], spec.get("validate_audit_action", ""), snapshot):
            evidence = [{"after_hash": snapshot}]
    elif not spec["supports_validation"] and versions:
        evidence = [{"after_hash": snapshot}]
    try:
        readiness = configuration_rules.compute_readiness(
            status=policy_row.get("status"),
            versions=versions,
            validations=evidence,
            today=today,
            what=spec["label"],
        )
    except ValueError:
        readiness = "integrity_fault"
    governing = configuration_rules.resolve_governing(versions, today) if versions else None
    latest = configuration_rules.latest_version(versions) if versions else None
    scheduled = next(
        (str(v.get("effective_from"))[:10] for v in versions
         if str(v.get("effective_from") or "")[:10] > today),
        "",
    )
    is_retired = policy_row.get("status") == "Retired"
    archived_note = _latest_archive_reason(policy_row["name"]) if is_retired else ""
    if is_retired:
        state_label = "Archived" if archived_note else "Inactive"
        status_bucket = "inactive"
    elif readiness == "effective":
        state_label = "Effective"
        status_bucket = "active"
    elif readiness == "validated":
        state_label = "Scheduled" if scheduled else "Validated"
        status_bucket = "active"
    elif readiness == "configured":
        state_label = "Draft (unvalidated)" if spec["supports_validation"] else (
            "Scheduled" if scheduled else "Effective"
        )
        status_bucket = "draft" if spec["supports_validation"] else "active"
    elif readiness == "incomplete":
        state_label = "Draft (no version)"
        status_bucket = "draft"
    else:
        state_label = "Needs attention"
        status_bucket = "draft"

    focus = governing or latest
    terms = hub.extract_display_terms(key, focus) if focus else {}
    terms_preview = [
        {"label": lbl, "value": terms.get(fld, "—")}
        for fld, lbl in spec["term_fields"][:4]
    ]
    next_date = hub.next_effective_date(versions, today)
    return {
        "policy_type": key,
        "module": spec["module"],
        "category_label": spec["label"],
        "code": policy_row.get("code") or policy_row["name"],
        "title": policy_row.get("title") or spec["label"],
        "description": policy_row.get("description") or spec["description"],
        "family": policy_row.get("family") or "",
        "status": state_label,
        "status_bucket": status_bucket,
        "is_active": not is_retired,
        "is_archived": bool(archived_note),
        "archived_note": archived_note,
        "version_count": len(versions),
        "effective_from": (
            str(governing.get("effective_from"))[:10] if governing
            else (str(latest.get("effective_from"))[:10] if latest else "")
        ),
        "scheduled_from": scheduled,
        "next_effective_date": next_date,
        "last_reason": (latest.get("reason") or "") if latest else "",
        "last_modified": str(policy_row.get("modified") or "")[:19],
        "terms_preview": terms_preview,
        "prefill": hub.safe_prefill_for_edit(key, focus, next_date),
        "consumed_by": list(spec["consumed_by"]),
        "setup_route": spec["setup_route"],
        "endpoints": {
            "create": spec.get("create_endpoint", ""),
            "edit": (
                spec.get("initial_edit_endpoint", spec.get("edit_endpoint", ""))
                if (key == "assessment" and not versions)
                else spec.get("edit_endpoint", "")
            ),
            "weight_edit": spec.get("weight_edit_endpoint", ""),
            "status": spec.get("status_endpoint", ""),
            "validate": spec.get("validate_endpoint", ""),
        },
        "capabilities": {
            "can_create": False,
            "can_view": True,
            "can_edit": not is_retired,
            "can_edit_metadata": bool(spec["supports_metadata_edit"]),
            "can_duplicate": bool(spec["supports_duplicate"]),
            "can_activate": is_retired,
            "can_deactivate": not is_retired,
            "can_archive": not is_retired,
            "can_validate": bool(spec["supports_validation"] and not is_retired and readiness == "configured"),
            "can_history": len(versions) > 0,
            "can_compare": len(versions) >= 2,
            "supports_effective_date": True,
        },
    }


def _unconfigured_entry(spec: dict, today: str) -> dict:
    return {
        "policy_type": spec["key"],
        "module": spec["module"],
        "category_label": spec["label"],
        "code": "",
        "title": spec["label"],
        "description": spec["description"],
        "family": "",
        "status": "Not configured",
        "status_bucket": "missing",
        "is_active": False,
        "is_archived": False,
        "archived_note": "",
        "version_count": 0,
        "effective_from": "",
        "scheduled_from": "",
        "next_effective_date": today,
        "last_reason": "",
        "last_modified": "",
        "terms_preview": [],
        "prefill": {"effective_from": today} if spec["supports_effective_date"] else {},
        "consumed_by": list(spec["consumed_by"]),
        "setup_route": spec["setup_route"],
        "endpoints": {
            "create": spec.get("create_endpoint", ""),
            "edit": spec.get("edit_endpoint", ""),
            "weight_edit": spec.get("weight_edit_endpoint", ""),
            "status": spec.get("status_endpoint", ""),
            "validate": spec.get("validate_endpoint", ""),
        },
        "capabilities": {
            "can_create": bool(spec.get("create_endpoint")),
            "can_view": True,
            "can_edit": False,
            "can_edit_metadata": False,
            "can_duplicate": False,
            "can_activate": False,
            "can_deactivate": False,
            "can_archive": False,
            "can_validate": False,
            "can_history": False,
            "can_compare": False,
            "supports_effective_date": bool(spec["supports_effective_date"]),
        },
    }


@frappe.whitelist(methods=["GET"])
def list_policies(module_filter="", status_filter="", search=""):
    """Read-only unified policy inventory across every ERP module."""
    _require_owner()
    today = str(frappe.utils.today())[:10]
    mod_clean = str(module_filter or "").strip()
    stat_clean = str(status_filter or "").strip().lower()
    query = str(search or "").strip().lower()

    all_items = []
    for spec in hub.POLICY_CATALOG:
        kind = spec["kind"]
        key = spec["key"]
        dt = spec["doctype"]
        if not frappe.db.exists("DocType", dt):
            continue

        if kind == "versioned":
            fields = ["name", "code", "title", "status", "description", "modified"]
            if spec.get("has_family"):
                fields.append("family")
            rows = frappe.get_all(
                dt, fields=fields, order_by="code asc",
                limit_page_length=MAX_POLICIES_PER_FAMILY, ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                for row in rows:
                    all_items.append(_version_summary_items(spec, row, today))

        elif kind == "discount":
            rows = frappe.get_all(
                dt,
                fields=["name", "code", "title", "discount_percentage", "precedence",
                        "status", "fee_category", "program", "student", "description", "modified"],
                order_by="precedence desc, code asc",
                limit_page_length=MAX_POLICIES_PER_FAMILY,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                for row in rows:
                    active = row.get("status") == "Active"
                    archived_note = _latest_archive_reason(row["name"]) if not active else ""
                    terms = hub.extract_display_terms(key, row)
                    all_items.append({
                        "policy_type": key,
                        "module": spec["module"],
                        "category_label": spec["label"],
                        "code": row["code"],
                        "title": row["title"],
                        "description": row.get("description") or spec["description"],
                        "family": "",
                        "status": "Active" if active else ("Archived" if archived_note else "Draft / Inactive"),
                        "status_bucket": "active" if active else ("inactive" if archived_note else "draft"),
                        "is_active": active,
                        "is_archived": bool(archived_note),
                        "archived_note": archived_note,
                        "version_count": 1,
                        "effective_from": "",
                        "scheduled_from": "",
                        "next_effective_date": today,
                        "last_reason": row.get("description") or "",
                        "last_modified": str(row.get("modified") or "")[:19],
                        "terms_preview": [
                            {"label": "Discount", "value": f"{float(row.get('discount_percentage') or 0):g}%"},
                            {"label": "Precedence", "value": str(int(row.get("precedence") or 1))},
                            {"label": "Student", "value": terms.get("student", "—")},
                            {"label": "Program", "value": terms.get("program", "—")},
                        ],
                        "prefill": {
                            "code": row["code"],
                            "title": row["title"],
                            "discount_percentage": float(row.get("discount_percentage") or 0),
                            "precedence": int(row.get("precedence") or 1),
                            "fee_category": row.get("fee_category") or "",
                            "program": row.get("program") or "",
                            "student": row.get("student") or "",
                            "description": row.get("description") or "",
                        },
                        "consumed_by": list(spec["consumed_by"]),
                        "setup_route": spec["setup_route"],
                        "endpoints": {
                            "create": spec["create_endpoint"],
                            "edit": spec["edit_endpoint"],
                            "status": spec["status_endpoint"],
                            "validate": "",
                        },
                        "capabilities": {
                            "can_create": False,
                            "can_view": True,
                            "can_edit": not active,
                            "can_edit_metadata": False,
                            "can_duplicate": True,
                            "can_activate": not active and bool(row.get("student")),
                            "can_deactivate": active,
                            "can_archive": active,
                            "can_validate": False,
                            "can_history": True,
                            "can_compare": False,
                            "supports_effective_date": False,
                        },
                    })

        elif kind == "calendar":
            rows = frappe.get_all(
                dt,
                fields=["name", "code", "title", "status", "academic_year",
                        "branch", "description", "modified"],
                order_by="code asc",
                limit_page_length=MAX_POLICIES_PER_FAMILY,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                for row in rows:
                    active = row.get("status") == "Active"
                    archived_note = _latest_archive_reason(row["name"]) if not active else ""
                    days_count = frappe.db.count(
                        "TH Academic Calendar Day",
                        filters={"parent": row["name"], "parenttype": dt},
                    )
                    all_items.append({
                        "policy_type": key,
                        "module": spec["module"],
                        "category_label": spec["label"],
                        "code": row["code"],
                        "title": row["title"],
                        "description": row.get("description") or spec["description"],
                        "family": "",
                        "status": "Active" if active else ("Archived" if archived_note else "Inactive"),
                        "status_bucket": "active" if active else "inactive",
                        "is_active": active,
                        "is_archived": bool(archived_note),
                        "archived_note": archived_note,
                        "version_count": 1,
                        "effective_from": "",
                        "scheduled_from": "",
                        "next_effective_date": today,
                        "last_reason": "",
                        "last_modified": str(row.get("modified") or "")[:19],
                        "terms_preview": [
                            {"label": "Academic year", "value": row.get("academic_year") or "Any"},
                            {"label": "Branch", "value": row.get("branch") or "All branches"},
                            {"label": "Holidays / closures", "value": str(days_count)},
                        ],
                        "prefill": {"calendar": row["code"]},
                        "consumed_by": list(spec["consumed_by"]),
                        "setup_route": spec["setup_route"],
                        "endpoints": {
                            "create": spec["create_endpoint"],
                            "edit": spec["edit_endpoint"],
                            "status": spec["status_endpoint"],
                            "validate": "",
                        },
                        "capabilities": {
                            "can_create": False,
                            "can_view": True,
                            "can_edit": active,
                            "can_edit_metadata": True,
                            "can_duplicate": True,
                            "can_activate": not active,
                            "can_deactivate": active,
                            "can_archive": active,
                            "can_validate": False,
                            "can_history": True,
                            "can_compare": False,
                            "supports_effective_date": False,
                        },
                    })

        elif kind == "timetable":
            rows = frappe.get_all(
                dt,
                fields=["name", "code", "title", "status", "program",
                        "branch", "delivery_mode", "description", "modified"],
                order_by="code asc",
                limit_page_length=MAX_POLICIES_PER_FAMILY,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                for row in rows:
                    active = row.get("status") == "Active"
                    archived_note = _latest_archive_reason(row["name"]) if not active else ""
                    slot_count = frappe.db.count(
                        "TH Timetable Slot",
                        filters={"parent": row["name"], "parenttype": dt},
                    )
                    all_items.append({
                        "policy_type": key,
                        "module": spec["module"],
                        "category_label": spec["label"],
                        "code": row["code"],
                        "title": row["title"],
                        "description": row.get("description") or spec["description"],
                        "family": "",
                        "status": "Active" if active else ("Archived" if archived_note else "Inactive"),
                        "status_bucket": "active" if active else "inactive",
                        "is_active": active,
                        "is_archived": bool(archived_note),
                        "archived_note": archived_note,
                        "version_count": 1,
                        "effective_from": "",
                        "scheduled_from": "",
                        "next_effective_date": today,
                        "last_reason": "",
                        "last_modified": str(row.get("modified") or "")[:19],
                        "terms_preview": [
                            {"label": "Program", "value": row.get("program") or "Any"},
                            {"label": "Branch", "value": row.get("branch") or "All"},
                            {"label": "Delivery", "value": row.get("delivery_mode") or "In-Person"},
                            {"label": "Weekly slots", "value": str(slot_count)},
                        ],
                        "prefill": {"template": row["code"]},
                        "consumed_by": list(spec["consumed_by"]),
                        "setup_route": spec["setup_route"],
                        "endpoints": {
                            "create": spec["create_endpoint"],
                            "edit": spec["edit_endpoint"],
                            "status": spec["status_endpoint"],
                            "validate": "",
                        },
                        "capabilities": {
                            "can_create": False,
                            "can_view": True,
                            "can_edit": False,
                            "can_edit_metadata": True,
                            "can_duplicate": True,
                            "can_activate": not active,
                            "can_deactivate": active,
                            "can_archive": active,
                            "can_validate": False,
                            "can_history": True,
                            "can_compare": False,
                            "supports_effective_date": False,
                        },
                    })

        elif kind == "flat_versioned":
            rows = frappe.get_all(
                dt,
                fields=list(spec["raw_version_fields"]),
                order_by="effective_from asc",
                limit_page_length=MAX_VERSIONS,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                latest = rows[-1]
                active = latest.get("status") != "Retired"
                governing = configuration_rules.resolve_governing(rows, today) if active else None
                focus = governing or latest
                next_date = hub.next_effective_date(rows, today)
                all_items.append({
                    "policy_type": key,
                    "module": spec["module"],
                    "category_label": spec["label"],
                    "code": "CORRECTION-POLICY",
                    "title": spec["label"],
                    "description": spec["description"],
                    "family": "",
                    "status": "Effective" if governing else ("Scheduled" if active else "Inactive"),
                    "status_bucket": "active" if active else "inactive",
                    "is_active": active,
                    "is_archived": False,
                    "archived_note": "",
                    "version_count": len(rows),
                    "effective_from": str(focus.get("effective_from") or "")[:10],
                    "scheduled_from": "",
                    "next_effective_date": next_date,
                    "last_reason": focus.get("reason") or "",
                    "last_modified": str(focus.get("set_on") or "")[:19],
                    "terms_preview": [
                        {"label": "Approver role", "value": focus.get("approver_role") or "—"},
                        {"label": "Window (days)", "value": str(focus.get("correction_window_days") or "—")},
                    ],
                    "prefill": hub.safe_prefill_for_edit(key, focus, next_date),
                    "consumed_by": list(spec["consumed_by"]),
                    "setup_route": spec["setup_route"],
                    "endpoints": {
                        "create": spec["create_endpoint"],
                        "edit": spec["edit_endpoint"],
                        "status": spec["status_endpoint"],
                        "validate": spec["validate_endpoint"],
                    },
                    "capabilities": {
                        "can_create": False,
                        "can_view": True,
                        "can_edit": False,
                        "can_edit_metadata": False,
                        "can_duplicate": False,
                        "can_activate": False,
                        "can_deactivate": False,
                        "can_archive": False,
                        "can_validate": False,
                        "can_history": True,
                        "can_compare": len(rows) >= 2,
                        "supports_effective_date": True,
                    },
                })

        elif kind == "placement_revision":
            rows = frappe.get_all(
                dt,
                fields=["name", "code", "revision", "version", "status", "review_actor", "modified"],
                order_by="code asc, revision asc",
                limit_page_length=MAX_VERSIONS,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                grouped = {}
                for row in rows:
                    grouped.setdefault(row["code"], []).append(row)
                for code, revs in grouped.items():
                    published = [r for r in revs if r.get("status") == "Published"]
                    latest = revs[-1]
                    focus = published[-1] if published else latest
                    st = focus.get("status") or "Draft"
                    all_items.append({
                        "policy_type": key,
                        "module": spec["module"],
                        "category_label": spec["label"],
                        "code": code,
                        "title": f"Placement policy {code}",
                        "description": spec["description"],
                        "family": "",
                        "status": st,
                        "status_bucket": (
                            "active" if st == "Published"
                            else ("inactive" if st == "Retired" else "draft")
                        ),
                        "is_active": st == "Published",
                        "is_archived": st == "Retired",
                        "archived_note": "",
                        "version_count": len(revs),
                        "effective_from": "",
                        "scheduled_from": "",
                        "next_effective_date": today,
                        "last_reason": f"Revision {focus.get('revision')}",
                        "last_modified": str(focus.get("modified") or "")[:19],
                        "terms_preview": [
                            {"label": "Latest revision", "value": str(latest.get("revision"))},
                            {"label": "Status", "value": st},
                            {"label": "Revisions", "value": str(len(revs))},
                        ],
                        "prefill": {},
                        "consumed_by": list(spec["consumed_by"]),
                        "setup_route": spec["setup_route"],
                        "endpoints": {"create": "", "edit": "", "status": "", "validate": ""},
                        "capabilities": {
                            "can_create": False,
                            "can_view": True,
                            "can_edit": False,
                            "can_edit_metadata": False,
                            "can_duplicate": False,
                            "can_activate": False,
                            "can_deactivate": False,
                            "can_archive": False,
                            "can_validate": False,
                            "can_history": True,
                            "can_compare": len(revs) >= 2,
                            "supports_effective_date": False,
                        },
                    })

        elif kind == "portal":
            rows = frappe.get_all(
                dt,
                fields=["name", "code", "title", "status", "description",
                        "student_portal_enabled", "guardian_portal_enabled",
                        "dashboard_enabled", "email_enabled", "sms_enabled",
                        "whatsapp_enabled", "modified"],
                order_by="modified desc",
                limit_page_length=1,
                ignore_permissions=True,
            )
            if not rows:
                all_items.append(_unconfigured_entry(spec, today))
            else:
                row = rows[0]
                terms = hub.extract_display_terms(key, row)
                all_items.append({
                    "policy_type": key,
                    "module": spec["module"],
                    "category_label": spec["label"],
                    "code": row.get("code") or "PORTALS",
                    "title": row.get("title") or spec["label"],
                    "description": row.get("description") or spec["description"],
                    "family": "",
                    "status": "Active" if row.get("status") != "Retired" else "Inactive",
                    "status_bucket": "active" if row.get("status") != "Retired" else "inactive",
                    "is_active": row.get("status") != "Retired",
                    "is_archived": False,
                    "archived_note": "",
                    "version_count": 1,
                    "effective_from": "",
                    "scheduled_from": "",
                    "next_effective_date": today,
                    "last_reason": "",
                    "last_modified": str(row.get("modified") or "")[:19],
                    "terms_preview": [
                        {"label": "Student portal", "value": terms["student_portal_enabled"]},
                        {"label": "Guardian portal", "value": terms["guardian_portal_enabled"]},
                        {"label": "Dashboards", "value": terms["dashboard_enabled"]},
                        {"label": "Email", "value": terms["email_enabled"]},
                    ],
                    "prefill": {
                        "student_portal": int(bool(row.get("student_portal_enabled"))),
                        "guardian_portal": int(bool(row.get("guardian_portal_enabled"))),
                        "dashboard": int(bool(row.get("dashboard_enabled"))),
                        "email": int(bool(row.get("email_enabled"))),
                        "sms": int(bool(row.get("sms_enabled"))),
                        "whatsapp": int(bool(row.get("whatsapp_enabled"))),
                    },
                    "consumed_by": list(spec["consumed_by"]),
                    "setup_route": spec["setup_route"],
                    "endpoints": {
                        "create": spec["create_endpoint"],
                        "edit": spec["edit_endpoint"],
                        "status": "",
                        "validate": "",
                    },
                    "capabilities": {
                        "can_create": False,
                        "can_view": True,
                        "can_edit": True,
                        "can_edit_metadata": False,
                        "can_duplicate": False,
                        "can_activate": False,
                        "can_deactivate": False,
                        "can_archive": False,
                        "can_validate": False,
                        "can_history": True,
                        "can_compare": False,
                        "supports_effective_date": False,
                    },
                })

    module_counts = {m: 0 for m in hub.MODULES}
    bucket_counts = {"active": 0, "draft": 0, "inactive": 0, "missing": 0}
    for item in all_items:
        module_counts[item["module"]] = module_counts.get(item["module"], 0) + 1
        b = item["status_bucket"]
        if b in bucket_counts:
            bucket_counts[b] += 1

    filtered = all_items
    if mod_clean and mod_clean != "All":
        filtered = [i for i in filtered if i["module"].lower() == mod_clean.lower()]
    if stat_clean and stat_clean != "all":
        filtered = [i for i in filtered if i["status_bucket"] == stat_clean]
    if query:
        filtered = [
            i for i in filtered
            if query in " ".join([
                i["title"], i["code"], i["category_label"],
                i["module"], i["status"], i["description"],
                " ".join(i["consumed_by"]),
            ]).lower()
        ]

    # Always return quick-create templates for multi-instance policy families.
    create_options = [
        {
            "policy_type": s["key"],
            "module": s["module"],
            "label": s["label"],
            "endpoint": s["create_endpoint"],
            "singleton": s["singleton"],
        }
        for s in hub.POLICY_CATALOG
        if not s["singleton"] and s.get("create_endpoint") and s["kind"] != "placement_revision"
    ]

    return {
        "modules": list(hub.MODULES),
        "module_counts": module_counts,
        "status_counts": bucket_counts,
        "total_count": len(all_items),
        "items": filtered,
        "create_options": create_options,
        "as_of": today,
    }


def _resolve_versions(spec: dict, policy_code: str, today: str):
    key = spec["key"]
    kind = spec["kind"]
    dt = spec["doctype"]
    clean_code = str(policy_code or "").strip()
    if kind == "versioned":
        rows = frappe.get_all(
            dt, filters={"code": clean_code},
            fields=["name", "code", "title", "status", "description"],
            limit_page_length=1, ignore_permissions=True,
        )
        if not rows:
            raise frappe.ValidationError(f"{spec['label']} '{clean_code}' was not found.")
        parent = rows[0]
        raw_versions = frappe.get_all(
            spec["version_doctype"],
            filters={"parent": parent["name"], "parenttype": dt},
            fields=list(spec["raw_version_fields"]),
            order_by="effective_from asc",
            limit_page_length=MAX_VERSIONS,
            ignore_permissions=True,
        )
        governing = configuration_rules.resolve_governing(raw_versions, today) if raw_versions else None
        gov_eff = str(governing.get("effective_from"))[:10] if governing else None
        versions = []
        for idx, row in enumerate(raw_versions, start=1):
            versions.append({
                "version_number": idx,
                "label": f"v{idx} ({str(row.get('effective_from') or '')[:10]})",
                "effective_from": str(row.get("effective_from") or "")[:10],
                "superseded_on": str(row.get("superseded_on") or "")[:10],
                "state": hub.classify_version_state(row, gov_eff, today, parent.get("status")),
                "reason": row.get("reason") or "",
                "set_by": row.get("set_by") or "",
                "set_on": str(row.get("set_on") or "")[:19],
                "terms": hub.extract_display_terms(key, row),
                "_raw": row,
            })
        return parent, versions, raw_versions

    if kind == "flat_versioned":
        raw_versions = frappe.get_all(
            dt, fields=list(spec["raw_version_fields"]),
            order_by="effective_from asc", limit_page_length=MAX_VERSIONS,
            ignore_permissions=True,
        )
        if not raw_versions:
            raise frappe.ValidationError("No correction policy versions exist yet.")
        latest_status = raw_versions[-1].get("status") or "Active"
        governing = configuration_rules.resolve_governing(raw_versions, today) if latest_status != "Retired" else None
        gov_eff = str(governing.get("effective_from"))[:10] if governing else None
        versions = [{
            "version_number": idx,
            "label": f"v{idx} ({str(r.get('effective_from') or '')[:10]})",
            "effective_from": str(r.get("effective_from") or "")[:10],
            "superseded_on": str(r.get("superseded_on") or "")[:10],
            "state": hub.classify_version_state(r, gov_eff, today, r.get("status") or latest_status),
            "reason": r.get("reason") or "",
            "set_by": r.get("set_by") or "",
            "set_on": str(r.get("set_on") or "")[:19],
            "terms": hub.extract_display_terms(key, r),
            "_raw": r,
        } for idx, r in enumerate(raw_versions, start=1)]
        parent = {"name": raw_versions[-1]["name"], "code": "CORRECTION-POLICY",
                  "title": spec["label"], "status": latest_status,
                  "description": spec["description"]}
        return parent, versions, raw_versions

    if kind == "placement_revision":
        raw_versions = frappe.get_all(
            dt, filters={"code": clean_code},
            fields=list(spec["raw_version_fields"]) + ["modified"],
            order_by="revision asc", limit_page_length=MAX_VERSIONS,
            ignore_permissions=True,
        )
        if not raw_versions:
            raise frappe.ValidationError(f"Placement policy '{clean_code}' was not found.")
        versions = [{
            "version_number": idx,
            "label": f"rev {r.get('revision')} ({r.get('status')})",
            "effective_from": "",
            "superseded_on": "",
            "state": r.get("status") or "Draft",
            "reason": f"Revision {r.get('revision')}",
            "set_by": r.get("review_actor") or "",
            "set_on": str(r.get("modified") or "")[:19],
            "terms": hub.extract_display_terms(key, r),
            "_raw": r,
        } for idx, r in enumerate(raw_versions, start=1)]
        parent = {"name": raw_versions[-1]["name"], "code": clean_code,
                  "title": f"Placement policy {clean_code}",
                  "status": raw_versions[-1].get("status") or "Draft",
                  "description": spec["description"]}
        return parent, versions, raw_versions

    # Non-versioned policy records (discount, calendar, timetable, portal)
    explicit_fields = {
        "discount": ["name", "code", "title", "discount_percentage", "precedence",
                     "status", "fee_category", "program", "student", "description",
                     "modified", "modified_by"],
        "calendar": ["name", "code", "title", "status", "academic_year", "branch",
                     "description", "modified", "modified_by"],
        "timetable": ["name", "code", "title", "status", "program", "branch",
                      "delivery_mode", "description", "modified", "modified_by"],
        "portal": ["name", "code", "title", "status", "description",
                   "student_portal_enabled", "guardian_portal_enabled",
                   "dashboard_enabled", "email_enabled", "sms_enabled",
                   "whatsapp_enabled", "modified", "modified_by"],
    }[kind]
    flt = {"code": clean_code} if kind != "portal" else {}
    rows = frappe.get_all(dt, filters=flt, fields=explicit_fields, limit_page_length=1, ignore_permissions=True)
    if not rows:
        raise frappe.ValidationError(f"{spec['label']} '{clean_code}' was not found.")
    doc = rows[0]
    if kind == "calendar":
        doc["days_count"] = frappe.db.count(
            "TH Academic Calendar Day", filters={"parent": doc["name"], "parenttype": dt}
        )
    elif kind == "timetable":
        doc["slots_count"] = frappe.db.count(
            "TH Timetable Slot", filters={"parent": doc["name"], "parenttype": dt}
        )
    versions = [{
        "version_number": 1,
        "label": "Current",
        "effective_from": "",
        "superseded_on": "",
        "state": doc.get("status") or "Active",
        "reason": doc.get("description") or "",
        "set_by": doc.get("modified_by") or "",
        "set_on": str(doc.get("modified") or "")[:19],
        "terms": hub.extract_display_terms(key, doc),
        "_raw": doc,
    }]
    parent = {"name": doc["name"], "code": doc.get("code") or clean_code,
              "title": doc.get("title") or spec["label"],
              "status": doc.get("status") or "Active",
              "description": doc.get("description") or spec["description"]}
    return parent, versions, [doc]


@frappe.whitelist(methods=["GET"])
def policy_history(policy_type, policy_code):
    """Read-only version history, terms, impact preview, and hash-free audit log."""
    _require_owner()
    try:
        spec = hub.get_policy_spec(policy_type)
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc
    today = str(frappe.utils.today())[:10]
    parent, versions, raw_versions = _resolve_versions(spec, policy_code, today)
    clean_versions = [{k: v for k, v in row.items() if k != "_raw"} for row in versions]
    events = frappe.get_all(
        CONFIG_AUDIT,
        filters={"target": parent["name"]},
        fields=["action", "actor", "creation"],
        order_by="creation desc",
        limit_page_length=MAX_AUDIT_EVENTS,
        ignore_permissions=True,
    )
    audit_log = [{
        "action": str(e.get("action") or "").replace("_", " ").capitalize(),
        "actor": e.get("actor") or "",
        "recorded_on": str(e.get("creation") or "")[:19],
    } for e in events]
    next_date = hub.next_effective_date(raw_versions, today) if spec["supports_effective_date"] else ""
    is_active = parent.get("status") in ("Active", "Published")
    impact = hub.build_impact_preview(spec["key"], is_active, next_date, today)
    return {
        "policy_type": spec["key"],
        "module": spec["module"],
        "category_label": spec["label"],
        "code": parent["code"],
        "title": parent["title"],
        "status": parent["status"],
        "description": parent["description"],
        "field_labels": [{"field": f, "label": lbl} for f, lbl in spec["term_fields"]],
        "versions": clean_versions,
        "next_effective_date": next_date,
        "consumed_by": list(spec["consumed_by"]),
        "impact_preview": impact,
        "audit_log": audit_log,
    }


@frappe.whitelist(methods=["GET"])
def compare_policy_versions(policy_type, policy_code, from_version, to_version):
    """Side-by-side field comparison between any two versions of a policy."""
    _require_owner()
    try:
        spec = hub.get_policy_spec(policy_type)
        left_num = int(from_version)
        right_num = int(to_version)
    except (ValueError, TypeError) as exc:
        raise frappe.ValidationError("Choose two valid version numbers to compare.") from exc
    today = str(frappe.utils.today())[:10]
    parent, versions, _raw = _resolve_versions(spec, policy_code, today)
    by_num = {v["version_number"]: v for v in versions}
    if left_num not in by_num or right_num not in by_num:
        raise frappe.ValidationError("Selected policy version was not found.")
    left = by_num[left_num]
    right = by_num[right_num]
    diff = hub.diff_version_terms(spec["key"], left["_raw"], right["_raw"])
    impact = hub.build_impact_preview(
        spec["key"],
        parent.get("status") in ("Active", "Published"),
        right.get("effective_from") or "",
        today,
        diff["summary"],
    )
    return {
        "policy_type": spec["key"],
        "code": parent["code"],
        "title": parent["title"],
        "from_version": {k: v for k, v in left.items() if k != "_raw"},
        "to_version": {k: v for k, v in right.items() if k != "_raw"},
        "diff": diff["rows"],
        "summary": diff["summary"],
        "impact_preview": impact,
    }


@frappe.whitelist(methods=["POST"])
def update_policy_metadata(request_key, policy_type, policy_code, title,
                           description="", reason=""):
    """Edit title & description of a policy without altering versioned rules."""
    def work(actor):
        try:
            validate_request_key(request_key)
            spec = hub.get_policy_spec(policy_type)
            if not spec["supports_metadata_edit"]:
                raise ValueError(f"{spec['label']} metadata is updated through its main edit form.")
            clean_code = academic_rules.validate_code(policy_code)
            clean_title = academic_rules.validate_title(title, "Policy title")
            clean_desc = academic_rules.validate_reason(description or "")
            clean_reason = configuration_rules.validate_change_reason(
                reason or "Updated policy title or description")
        except ValueError as exc:
            raise frappe.ValidationError(str(exc)) from exc
        dt = spec["doctype"]
        names = frappe.db.get_value(dt, {"code": clean_code}, "name")
        if not names:
            raise frappe.ValidationError(f"{spec['label']} '{clean_code}' was not found.")
        doc = frappe.get_doc(dt, names, for_update=True)
        before = configuration_audit.latest_after_hash(doc.name)
        doc.title = clean_title
        doc.description = clean_desc
        doc.save(ignore_permissions=True)
        result = {
            "policy_type": spec["key"],
            "name": doc.name,
            "code": doc.code,
            "title": doc.title,
            "description": doc.description or "",
            "status": doc.status,
            "reason": clean_reason,
        }
        return result, {
            "target": doc.name,
            "before_hash": before,
            "after_hash": digest(result),
        }

    return configuration_audit.execute(
        "update_policy_metadata", request_key,
        {"policy_type": policy_type, "policy_code": policy_code,
         "title": title, "description": description, "reason": reason},
        work,
    )


@frappe.whitelist(methods=["POST"])
def archive_policy(request_key, policy_type, policy_code, reason):
    """Archive a policy safely with mandatory reason; never deletes historical rows."""
    _require_owner()
    try:
        validate_request_key(request_key)
        spec = hub.get_policy_spec(policy_type)
        clean_code = academic_rules.validate_code(policy_code)
        clean_reason = configuration_rules.validate_change_reason(reason)
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc

    status_endpoint = spec.get("status_endpoint")
    if not status_endpoint or spec["kind"] in ("flat_versioned", "placement_revision", "portal"):
        raise frappe.ValidationError(
            f"{spec['label']} cannot be archived from this command; open {spec['setup_route']}.")

    dt = spec["doctype"]
    doc_name = frappe.db.get_value(dt, {"code": clean_code}, "name")
    if not doc_name:
        raise frappe.ValidationError(f"{spec['label']} '{clean_code}' was not found.")

    current_status = frappe.db.get_value(dt, doc_name, "status")
    if current_status != "Retired":
        status_fn = frappe.get_attr(status_endpoint)
        sub_key = _derived_key(request_key, "retire")
        if spec["key"] == "discount_rule":
            status_fn(request_key=sub_key, code=clean_code, active="0")
        elif spec["key"] == "academic_calendar":
            status_fn(request_key=sub_key, calendar=clean_code, active="0")
        elif spec["key"] == "timetable_template":
            status_fn(request_key=sub_key, template=clean_code, active="0")
        else:
            status_fn(request_key=sub_key, policy=clean_code, active="0")

    def work(actor):
        before = configuration_audit.latest_after_hash(doc_name)
        result = {
            "policy_type": spec["key"],
            "name": doc_name,
            "code": clean_code,
            "status": "Archived",
            "reason": clean_reason,
            "historical_records_preserved": True,
        }
        return result, {
            "target": doc_name,
            "before_hash": before,
            "after_hash": digest(result),
        }

    return configuration_audit.execute(
        "archive_policy", request_key,
        {"policy_type": policy_type, "policy_code": policy_code, "reason": reason},
        work,
    )


@frappe.whitelist(methods=["POST"])
def duplicate_policy(request_key, policy_type, source_code, new_code,
                     new_title, description=""):
    """Safely clone a multi-instance policy into a new Draft / Inactive copy."""
    _require_owner()
    try:
        validate_request_key(request_key)
        spec = hub.get_policy_spec(policy_type)
        if not spec["supports_duplicate"]:
            raise ValueError(
                f"{spec['label']} is an institute-wide singleton policy. "
                "Use Edit / New Version to create a new effective-dated version instead of duplicating."
            )
        src_code = academic_rules.validate_code(source_code)
        dst_code = academic_rules.validate_code(new_code)
        dst_title = academic_rules.validate_title(new_title, "New policy title")
        dst_desc = academic_rules.validate_reason(description or "")
        if src_code == dst_code:
            raise ValueError("Choose a different code for the duplicated policy.")
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc

    key = spec["key"]
    created = None
    note = ""
    if key == "discount_rule":
        from toefl_house.academic import create_discount_rule
        src = frappe.db.get_value(
            "TH Discount Rule", {"code": src_code},
            ["discount_percentage", "precedence", "fee_category", "program", "description"],
            as_dict=True,
        )
        if not src:
            raise frappe.ValidationError(f"Source discount rule '{src_code}' was not found.")
        created = create_discount_rule(
            request_key=_derived_key(request_key, "create-discount"),
            code=dst_code,
            title=dst_title,
            discount_percentage=src.discount_percentage,
            precedence=src.precedence,
            fee_category=src.fee_category or "",
            program=src.program or "",
            description=dst_desc or (src.description or f"Duplicated from {src_code}"),
            student="",
        )
        note = "Created as an inactive draft rule with no student attached. Edit details and assign a named student before activation."

    elif key == "assessment":
        from toefl_house.academic import create_assessment_policy
        src = frappe.db.get_value(
            "TH Assessment Policy", {"code": src_code},
            ["family", "description"], as_dict=True,
        )
        if not src:
            raise frappe.ValidationError(f"Source assessment policy '{src_code}' was not found.")
        family_code = frappe.db.get_value("TH Academic Program", src.family, "code") or src.family
        created = create_assessment_policy(
            request_key=_derived_key(request_key, "create-assess"),
            family=family_code,
            code=dst_code,
            title=dst_title,
            description=dst_desc or (src.description or f"Duplicated from {src_code}"),
        )
        note = "Created new assessment policy shell. Use Set up grading (simple form) to save its initial effective-dated version."

    elif key == "academic_calendar":
        from toefl_house.teaching.calendars import (
            add_academic_calendar_day,
            create_academic_calendar,
        )
        src = frappe.db.get_value(
            "TH Academic Calendar", {"code": src_code},
            ["name", "academic_year", "branch", "description"], as_dict=True,
        )
        if not src:
            raise frappe.ValidationError(f"Source calendar '{src_code}' was not found.")
        created = create_academic_calendar(
            request_key=_derived_key(request_key, "create-cal"),
            code=dst_code,
            title=dst_title,
            academic_year=src.academic_year or "",
            branch=src.branch or "",
            description=dst_desc or (src.description or f"Duplicated from {src_code}"),
        )
        days = frappe.get_all(
            "TH Academic Calendar Day",
            filters={"parent": src.name, "parenttype": "TH Academic Calendar"},
            fields=["date", "kind", "description"],
            order_by="date asc",
            limit_page_length=200,
            ignore_permissions=True,
        )
        for idx, day in enumerate(days):
            add_academic_calendar_day(
                request_key=_derived_key(request_key, f"day-{idx}"),
                calendar=dst_code,
                day=str(day["date"]),
                kind=day["kind"],
                description=day.get("description") or "",
            )
        note = f"Duplicated calendar with {len(days)} holiday/closure day(s)."

    elif key == "timetable_template":
        from toefl_house.teaching.timetables import (
            create_timetable_template,
            set_timetable_slots,
        )
        src = frappe.db.get_value(
            "TH Timetable Template", {"code": src_code},
            ["name", "program", "branch", "delivery_mode", "description"], as_dict=True,
        )
        if not src:
            raise frappe.ValidationError(f"Source timetable template '{src_code}' was not found.")
        created = create_timetable_template(
            request_key=_derived_key(request_key, "create-tt"),
            code=dst_code,
            title=dst_title,
            program=src.program or "",
            branch=src.branch or "",
            delivery_mode=src.delivery_mode or "On-site",
            description=dst_desc or (src.description or f"Duplicated from {src_code}"),
        )
        slots = frappe.get_all(
            "TH Timetable Slot",
            filters={"parent": src.name, "parenttype": "TH Timetable Template"},
            fields=["weekday", "from_time", "to_time", "course", "room", "instructor"],
            order_by="idx asc",
            limit_page_length=40,
            ignore_permissions=True,
        )
        if slots:
            payload_slots = [{
                "weekday": s["weekday"],
                "from_time": clock_text(s["from_time"]),
                "to_time": clock_text(s["to_time"]),
                "course": s["course"],
                "room": s.get("room") or "",
                "instructor": s.get("instructor") or "",
            } for s in slots]
            set_timetable_slots(
                request_key=_derived_key(request_key, "slots"),
                template=dst_code,
                slots=json.dumps(payload_slots),
                reason=f"Duplicated weekly pattern from {src_code}",
            )
        note = f"Duplicated timetable template with {len(slots)} weekly slot(s)."

    def work(actor):
        target = (created or {}).get("name") or dst_code
        before = configuration_audit.latest_after_hash(target)
        result = {
            "policy_type": key,
            "source_code": src_code,
            "code": dst_code,
            "title": dst_title,
            "note": note,
        }
        return result, {
            "target": target,
            "before_hash": before,
            "after_hash": digest(result),
        }

    return configuration_audit.execute(
        "duplicate_policy", request_key,
        {"policy_type": policy_type, "source_code": source_code,
         "new_code": new_code, "new_title": new_title, "description": description},
        work,
    )
