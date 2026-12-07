"""Pure, Frappe-free registry, version diffing, and impact previews for the
Universal Policy Management Studio.

Every configurable business policy across Academic, Admission, Placement,
Enrollment, Teaching, Finance, and Operations is declared here with its exact
DocType names, human-readable field labels, live workflow consumers, and
existing guarded command endpoints. Sensitive fields (such as public keys or
internal hashes) are masked before leaving the server.
"""
from __future__ import annotations

from datetime import date, timedelta
import json

from toefl_house.configuration import rules as configuration_rules

MODULES = (
    "Academic",
    "Admission",
    "Placement",
    "Enrollment",
    "Teaching",
    "Finance",
    "Operations",
)

# Policy family registry covering every configurable policy module in the ERP.
POLICY_CATALOG = (
    {
        "key": "assessment",
        "module": "Academic",
        "label": "Assessment & Grading Policy",
        "description": "Effective-dated pass marks, skill weights, continuous/final split, grading scale link, retake rules, and progression thresholds per program family.",
        "doctype": "TH Assessment Policy",
        "version_doctype": "TH Assessment Policy Version",
        "kind": "versioned",
        "singleton": False,
        "supports_effective_date": True,
        "supports_validation": True,
        "supports_duplicate": True,
        "supports_metadata_edit": True,
        "has_family": True,
        "create_endpoint": "toefl_house.academic.create_assessment_policy",
        "edit_endpoint": "toefl_house.academic.set_assessment_policy_version",
        "initial_edit_endpoint": "toefl_house.setup_presets.owner_policy_forms.configure_initial_assessment",
        "weight_edit_endpoint": "toefl_house.setup_presets.owner_policy_forms.revise_grading_weights",
        "status_endpoint": "toefl_house.academic.set_assessment_policy_status",
        "validate_endpoint": "toefl_house.academic.validate_assessment_policy",
        "validate_audit_action": "validate_assessment_policy",
        "setup_route": "th-academic-setup",
        "consumed_by": (
            "Assessment Book Opening",
            "Marks Recording & Weighting",
            "Result Publication",
            "Student Level Progression",
            "Retake Eligibility",
        ),
        "term_fields": (
            ("grading_scale", "Native grading scale"),
            ("pass_mark_percent", "Passing mark (%)"),
            ("continuous_percent", "Continuous assessment (%)"),
            ("final_exam_percent", "Final exam (%)"),
            ("skill_weights_summary", "Skill weights"),
            ("retake_max_attempts", "Maximum total attempts"),
            ("retake_wait_days", "Retake waiting period (days)"),
            ("retake_governing", "Governing retake score"),
            ("components_count", "Configured assessment components"),
            ("progression_summary", "Progression outcomes"),
        ),
        "raw_version_fields": (
            "effective_from", "grading_scale", "components", "weights",
            "pass_rules", "rubrics", "progression", "retakes",
            "level_mapping", "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "catalog_linkage",
        "module": "Academic",
        "label": "Catalog Linkage Policy",
        "description": "Governs whether enrollments and schedules must bind strictly to active governed program levels and native courses.",
        "doctype": "TH Catalog Linkage Policy",
        "version_doctype": "TH Catalog Linkage Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.academic.catalog_linkage.create_catalog_linkage_policy",
        "edit_endpoint": "toefl_house.academic.catalog_linkage.set_catalog_linkage_version",
        "status_endpoint": "toefl_house.academic.catalog_linkage.set_catalog_linkage_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Program Enrollment",
            "Class Creation",
            "Fee Issuance",
        ),
        "term_fields": (
            ("enforcement", "Enforcement mode"),
        ),
        "raw_version_fields": (
            "effective_from", "enforcement", "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "returning_student",
        "module": "Admission",
        "label": "Returning Student Policy",
        "description": "Defines how previously enrolled learners are verified, placed, and re-admitted across semesters.",
        "doctype": "TH Returning Student Policy",
        "version_doctype": "TH Returning Student Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.admission.policies.create_returning_student_policy",
        "edit_endpoint": "toefl_house.admission.policies.set_returning_student_policy_version",
        "status_endpoint": "toefl_house.admission.policies.set_returning_student_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Admission Creation",
            "Applicant Conversion",
            "Re-enrollment Verification",
        ),
        "term_fields": (
            ("mode", "Returning-student handling mode"),
        ),
        "raw_version_fields": (
            "effective_from", "mode", "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "placement_policy",
        "module": "Placement",
        "label": "Placement Exam Policy Revisions",
        "description": "Immutable revision-controlled placement testing rules (Draft -> Review -> Published -> Retired). Draft revisions are directly editable; published revisions spawn a new revision.",
        "doctype": "TH Placement Policy Revision",
        "version_doctype": None,
        "kind": "placement_revision",
        "singleton": False,
        "supports_effective_date": False,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": False,
        "create_endpoint": "toefl_house.api.create_draft_config",
        "edit_endpoint": "toefl_house.api.revise_draft_config",
        "status_endpoint": "toefl_house.api.retire_config",
        "setup_route": "th-placement-authoring",
        "consumed_by": (
            "Placement Attempt Allocation",
            "Supervised Exam Delivery",
            "Placement Scoring & Decision Release",
        ),
        "term_fields": (
            ("revision", "Revision number"),
            ("status", "Lifecycle status"),
            ("review_actor", "Reviewed by"),
            ("definition_summary", "Policy rules summary"),
        ),
        "raw_version_fields": (
            "name", "code", "revision", "version", "status", "review_actor", "definition_json",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "enrollment_exit",
        "module": "Enrollment",
        "label": "Withdrawal & Dismissal Exit Policy",
        "description": "Governs required approval roles and Owner decision references for learner withdrawals and dismissals.",
        "doctype": "TH Enrollment Exit Policy",
        "version_doctype": "TH Enrollment Exit Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.enrollment.exits.create_enrollment_exit_policy",
        "edit_endpoint": "toefl_house.enrollment.exits.set_enrollment_exit_policy_version",
        "status_endpoint": "toefl_house.enrollment.exits.set_enrollment_exit_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Student Withdrawal",
            "Dismissal Approval",
            "Retention Analytics",
        ),
        "term_fields": (
            ("approver_role", "Approver role"),
            ("superseding_owner_decision_reference", "Owner decision reference"),
        ),
        "raw_version_fields": (
            "effective_from", "approver_role", "superseding_owner_decision_reference",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "class_operations",
        "module": "Teaching",
        "label": "Class Operations & Scheduling Policy",
        "description": "Teaching days (Friday off), session lengths, timetable horizon, postponements, cancellations, replacements, suspensions, waiting lists, capacity overrides, and transfers.",
        "doctype": "TH Class Operations Policy",
        "version_doctype": "TH Class Operations Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.class_operations.create_class_operations_policy",
        "edit_endpoint": "toefl_house.teaching.class_operations.set_class_operations_policy_version",
        "status_endpoint": "toefl_house.teaching.class_operations.set_class_operations_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Timetable Batch Generation",
            "Session Postpone / Cancel / Replace",
            "Class & Student Suspensions",
            "Waiting Lists & Capacity Overrides",
            "Class Transfers",
        ),
        "term_fields": (
            ("teaching_days", "Teaching days"),
            ("default_session_minutes", "Default session (minutes)"),
            ("min_session_minutes", "Minimum session (minutes)"),
            ("max_session_minutes", "Maximum session (minutes)"),
            ("max_sessions_per_day", "Max sessions per day"),
            ("timetable_horizon_days", "Generation horizon (days)"),
            ("allow_postponement", "Allow postponement"),
            ("postpone_max_days", "Max postponement (days)"),
            ("allow_session_cancellation", "Allow session cancellation"),
            ("allow_replacement_sessions", "Allow replacement sessions"),
            ("replacement_approver_role", "Replacement approver role"),
            ("replacement_window_days", "Replacement window (days)"),
            ("allow_class_suspension", "Allow class suspension"),
            ("class_suspension_max_days", "Max class suspension (days)"),
            ("allow_student_suspension", "Allow student suspension"),
            ("student_suspension_max_days", "Max student suspension (days)"),
            ("waiting_list_enabled", "Waiting list enabled"),
            ("waiting_offer_valid_days", "Seat offer valid (days)"),
            ("remove_member_allowed", "Allow removing roster member"),
            ("capacity_override_role", "Capacity override role"),
            ("capacity_override_max_seats", "Max override seats"),
            ("capacity_override_expiry_days", "Override expiry (days)"),
            ("allow_transfers", "Allow class transfers"),
            ("allow_program_transfers", "Allow program transfers"),
            ("allow_branch_transfers", "Allow branch transfers"),
            ("transfer_approver_role", "Transfer approver role"),
            ("transfer_window_days", "Transfer window (days)"),
            ("direct_moves_allowed", "Allow direct roster moves"),
        ),
        "raw_version_fields": (
            "effective_from", "teaching_days", "default_session_minutes",
            "min_session_minutes", "max_session_minutes", "max_sessions_per_day",
            "timetable_horizon_days", "allow_postponement", "postpone_max_days",
            "allow_session_cancellation", "allow_replacement_sessions",
            "replacement_approver_role", "replacement_window_days",
            "allow_class_suspension", "class_suspension_max_days",
            "allow_student_suspension", "student_suspension_max_days",
            "waiting_list_enabled", "waiting_offer_valid_days",
            "remove_member_allowed", "capacity_override_role",
            "capacity_override_max_seats", "capacity_override_expiry_days",
            "allow_transfers", "allow_program_transfers",
            "allow_branch_transfers", "transfer_approver_role",
            "transfer_window_days", "direct_moves_allowed",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "roster_change",
        "module": "Teaching",
        "label": "Roster Change Policy",
        "description": "Controls which class lifecycle stages allow adding, moving, or removing learners on a class roster.",
        "doctype": "TH Roster Change Policy",
        "version_doctype": "TH Roster Change Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.policies.create_roster_change_policy",
        "edit_endpoint": "toefl_house.teaching.policies.set_roster_change_policy_version",
        "status_endpoint": "toefl_house.teaching.policies.set_roster_change_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Add / Move / Remove Class Member",
            "Transfer Approval",
        ),
        "term_fields": (
            ("changes_allowed_until", "Changes allowed until stage"),
        ),
        "raw_version_fields": (
            "effective_from", "changes_allowed_until", "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "attendance_correction",
        "module": "Teaching",
        "label": "Attendance Correction Policy",
        "description": "Sets who may approve attendance amendments and the maximum correction window in days.",
        "doctype": "TH Attendance Correction Policy",
        "version_doctype": "TH Attendance Correction Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.attendance_corrections.create_attendance_correction_policy",
        "edit_endpoint": "toefl_house.teaching.attendance_corrections.set_attendance_correction_policy_version",
        "status_endpoint": "toefl_house.teaching.attendance_corrections.set_attendance_correction_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Attendance Correction Request",
            "Attendance Correction Approval",
        ),
        "term_fields": (
            ("approver_role", "Approver role"),
            ("correction_window_days", "Correction window (days)"),
        ),
        "raw_version_fields": (
            "effective_from", "approver_role", "correction_window_days",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "adjustment_posting",
        "module": "Teaching",
        "label": "Compensation Adjustment Posting Policy",
        "description": "Controls handling of instructor compensation adjustments when no base period slip matches.",
        "doctype": "TH Adjustment Posting Policy",
        "version_doctype": "TH Adjustment Posting Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.adjustment_posting.create_adjustment_posting_policy",
        "edit_endpoint": "toefl_house.teaching.adjustment_posting.set_adjustment_posting_version",
        "status_endpoint": "toefl_house.teaching.adjustment_posting.set_adjustment_posting_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Teaching Compensation Calculation",
            "Bonus / Deduction Posting",
        ),
        "term_fields": (
            ("orphan_posting", "Orphan adjustment rule"),
        ),
        "raw_version_fields": (
            "effective_from", "orphan_posting", "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "academic_calendar",
        "module": "Teaching",
        "label": "Academic Calendar (Holidays & Closures)",
        "description": "Official institute holidays, closures, and special session days respected by timetable generation.",
        "doctype": "TH Academic Calendar",
        "version_doctype": None,
        "kind": "calendar",
        "singleton": False,
        "supports_effective_date": False,
        "supports_validation": False,
        "supports_duplicate": True,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.calendars.create_academic_calendar",
        "edit_endpoint": "toefl_house.teaching.calendars.add_academic_calendar_day",
        "status_endpoint": "toefl_house.teaching.calendars.set_academic_calendar_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Timetable Batch Generation",
            "Session Scheduling",
        ),
        "term_fields": (
            ("academic_year", "Academic year"),
            ("branch", "Branch scope"),
            ("days_count", "Recorded holidays / closures"),
        ),
        "raw_version_fields": (),
        "sensitive_fields": (),
    },
    {
        "key": "timetable_template",
        "module": "Teaching",
        "label": "Recurring Timetable Template",
        "description": "Reusable weekly teaching shift patterns (e.g., S001–S007 male/female shifts) applied only to future generated sessions.",
        "doctype": "TH Timetable Template",
        "version_doctype": None,
        "kind": "timetable",
        "singleton": False,
        "supports_effective_date": False,
        "supports_validation": False,
        "supports_duplicate": True,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.teaching.timetables.create_timetable_template",
        "edit_endpoint": "toefl_house.teaching.timetables.set_timetable_slots",
        "status_endpoint": "toefl_house.teaching.timetables.set_timetable_template_status",
        "setup_route": "th-academic-setup",
        "consumed_by": (
            "Timetable Batch Generation",
        ),
        "term_fields": (
            ("program", "Program scope"),
            ("branch", "Branch scope"),
            ("delivery_mode", "Delivery mode"),
            ("slots_count", "Weekly slot count"),
        ),
        "raw_version_fields": (),
        "sensitive_fields": (),
    },
    {
        "key": "billing",
        "module": "Finance",
        "label": "Billing & Installment Policy",
        "description": "Posting date bounds, placement fee timing, Solar Hijri installment schedules, due day (1st or 25th), grace days, and unequal installment rules.",
        "doctype": "TH Billing Policy",
        "version_doctype": "TH Billing Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.finance.policies.create_billing_policy",
        "edit_endpoint": "toefl_house.finance.policies.set_billing_policy_version",
        "status_endpoint": "toefl_house.finance.policies.set_billing_policy_status",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Tuition Fee Issuance",
            "Installment Plan Issuance",
            "Placement Fee Invoicing",
        ),
        "term_fields": (
            ("max_backdate_days", "Max backdate (days)"),
            ("max_future_days", "Max future date (days)"),
            ("placement_fee_timing", "Placement fee timing"),
            ("installments_allowed", "Installments allowed"),
            ("installment_cadence", "Installment cadence"),
            ("max_installments", "Maximum installments"),
            ("installment_due_day", "Afghan month due day"),
            ("installment_interval_days", "Installment interval (days)"),
            ("payment_grace_days", "Payment grace period (days)"),
            ("allow_unequal_installments", "Allow unequal installments"),
        ),
        "raw_version_fields": (
            "effective_from", "max_backdate_days", "max_future_days",
            "placement_fee_timing", "installments_allowed", "max_installments",
            "installment_interval_days", "installment_cadence",
            "payment_grace_days", "installment_due_day",
            "allow_unequal_installments", "reason", "set_by", "set_on",
            "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "discount_rule",
        "module": "Finance",
        "label": "Tuition Discount Rule",
        "description": "Single-discount-per-line rules (5–20% GM approval, 50/100% Owner approval; inactive by default; student-named before activation). Inactive rules are directly editable.",
        "doctype": "TH Discount Rule",
        "version_doctype": None,
        "kind": "discount",
        "singleton": False,
        "supports_effective_date": False,
        "supports_validation": False,
        "supports_duplicate": True,
        "supports_metadata_edit": False,
        "create_endpoint": "toefl_house.academic.create_discount_rule",
        "edit_endpoint": "toefl_house.academic.edit_discount_rule",
        "status_endpoint": "toefl_house.academic.set_discount_rule_status",
        "setup_route": "th-academic-setup",
        "consumed_by": (
            "Tuition Fee Issuance",
            "Installment Plan Pricing",
        ),
        "term_fields": (
            ("discount_percentage", "Discount (%)"),
            ("precedence", "Precedence priority"),
            ("fee_category", "Fee category scope"),
            ("program", "Program scope"),
            ("student", "Named student"),
            ("description", "Approval note"),
        ),
        "raw_version_fields": (),
        "sensitive_fields": (),
    },
    {
        "key": "correction_policy",
        "module": "Finance",
        "label": "Invoice & Fee Correction Policy",
        "description": "Effective-dated approver role and correction window governing credit notes and fee adjustments.",
        "doctype": "TH Correction Policy",
        "version_doctype": None,
        "kind": "flat_versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": True,
        "supports_duplicate": False,
        "supports_metadata_edit": False,
        "create_endpoint": "toefl_house.finance.corrections.configure_correction_policy",
        "edit_endpoint": "toefl_house.finance.corrections.configure_correction_policy",
        "status_endpoint": "toefl_house.finance.corrections.set_correction_policy_status",
        "validate_endpoint": "toefl_house.finance.corrections.validate_correction_policy",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Invoice Correction Requests",
            "Tuition Fee Correction Requests",
            "Credit Note Issuance",
        ),
        "term_fields": (
            ("approver_role", "Approver role"),
            ("correction_window_days", "Correction window (days)"),
        ),
        "raw_version_fields": (
            "name", "effective_from", "approver_role", "correction_window_days",
            "reason", "set_by", "set_on", "superseded_on", "status",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "owner_operations",
        "module": "Operations",
        "label": "Owner Operational & Backup Policy",
        "description": "Master operational settings: reporting cycle, capacity target, tax settings, transfer/withdrawal toggles, calendar notice, nightly backup schedule, and retention versions.",
        "doctype": "TH Owner Operations Policy",
        "version_doctype": "TH Owner Operations Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": True,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.operations.owner_configuration.create_owner_operations_policy",
        "edit_endpoint": "toefl_house.operations.owner_configuration.configure_local_backup_policy",
        "full_edit_endpoint": "toefl_house.operations.owner_configuration.set_owner_operations_policy_version",
        "status_endpoint": "toefl_house.operations.owner_configuration.set_owner_operations_policy_status",
        "validate_endpoint": "toefl_house.operations.owner_configuration.validate_owner_operations_policy",
        "validate_audit_action": "validate_owner_operations_policy",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Scheduled Encrypted Backups",
            "Tax Determination Guard",
            "Transfer & Withdrawal Readiness",
            "Owner Cockpit Health",
        ),
        "term_fields": (
            ("reporting_review_days", "Reporting review cadence (days)"),
            ("capacity_target", "Class capacity target (%)"),
            ("tax_enabled", "Student fee tax enabled"),
            ("tax_rate", "Tax rate (%)"),
            ("tax_inclusive", "Tax inclusive pricing"),
            ("transfer_allowed", "Transfers permitted"),
            ("withdrawal_allowed", "Withdrawals permitted"),
            ("calendar_notice_days", "Calendar notice (days)"),
            ("backup_schedule_time", "Backup schedule (Kabul time)"),
            ("backup_retention_versions", "Retained backup versions"),
            ("backup_retention_behavior", "Retention behavior"),
            ("backup_recovery_public_key", "Recovery public key"),
            ("custody_requirement", "Key custody requirement"),
            ("recovery_quorum", "Recovery quorum"),
        ),
        "raw_version_fields": (
            "effective_from", "reporting_review_days", "capacity_target",
            "tax_enabled", "tax_rate", "tax_inclusive", "transfer_allowed",
            "withdrawal_allowed", "calendar_notice_days",
            "backup_schedule_time", "backup_retention_versions",
            "backup_retention_behavior", "backup_recovery_public_key",
            "custody_requirement", "recovery_quorum",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": ("backup_recovery_public_key",),
    },
    {
        "key": "alerting",
        "module": "Operations",
        "label": "Operational Alerting Policy",
        "description": "Effective-dated notification channel, escalation delay, and alert retention rules.",
        "doctype": "TH Alerting Policy",
        "version_doctype": "TH Alerting Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": True,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.operations.alerting.create_alerting_policy",
        "edit_endpoint": "toefl_house.operations.alerting.set_alerting_policy_version",
        "status_endpoint": "toefl_house.operations.alerting.set_alerting_policy_status",
        "validate_endpoint": "toefl_house.operations.alerting.validate_alerting_policy",
        "validate_audit_action": "validate_alerting_policy",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Operational Exception Escalations",
            "Backup & Health Alerts",
        ),
        "term_fields": (
            ("channel_kind", "Channel type"),
            ("receiver_reference", "Receiver reference"),
            ("escalate_after_minutes", "Escalate after (minutes)"),
            ("retention_days", "Alert retention (days)"),
        ),
        "raw_version_fields": (
            "effective_from", "channel_kind", "receiver_reference",
            "escalate_after_minutes", "retention_days",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "guardian_lifecycle",
        "module": "Operations",
        "label": "Guardian Lifecycle & Consent Policy",
        "description": "Governs guardian consent evidence, delegation windows, proxy permissions, and consent expiry.",
        "doctype": "TH Guardian Lifecycle Policy",
        "version_doctype": "TH Guardian Lifecycle Policy Version",
        "kind": "versioned",
        "singleton": True,
        "supports_effective_date": True,
        "supports_validation": True,
        "supports_duplicate": False,
        "supports_metadata_edit": True,
        "create_endpoint": "toefl_house.operations.guardian_lifecycle.create_guardian_lifecycle_policy",
        "edit_endpoint": "toefl_house.operations.guardian_lifecycle.set_guardian_lifecycle_policy_version",
        "status_endpoint": "toefl_house.operations.guardian_lifecycle.set_guardian_lifecycle_policy_status",
        "validate_endpoint": "toefl_house.operations.guardian_lifecycle.validate_guardian_lifecycle_policy",
        "validate_audit_action": "validate_guardian_lifecycle_policy",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Guardian Portal Access",
            "Guardian Consent Approval",
            "Student Records Visibility",
        ),
        "term_fields": (
            ("delegation_window_days", "Delegation window (days)"),
            ("pre_admission_proxy", "Pre-admission proxy allowed"),
            ("consent_evidence", "Required consent evidence"),
            ("consent_expiry_days", "Consent expiry (days)"),
            ("records_recording_rights", "Records rights"),
        ),
        "raw_version_fields": (
            "effective_from", "delegation_window_days", "pre_admission_proxy",
            "consent_evidence", "consent_expiry_days", "records_recording_rights",
            "reason", "set_by", "set_on", "superseded_on",
        ),
        "sensitive_fields": (),
    },
    {
        "key": "portal_configuration",
        "module": "Operations",
        "label": "Student & Guardian Portals Policy",
        "description": "Enables or disables student portal, guardian portal, dashboards, and external communication channels.",
        "doctype": "TH Portal Configuration",
        "version_doctype": None,
        "kind": "portal",
        "singleton": True,
        "supports_effective_date": False,
        "supports_validation": False,
        "supports_duplicate": False,
        "supports_metadata_edit": False,
        "create_endpoint": "toefl_house.operations.portal_policy.set_portal_flags",
        "edit_endpoint": "toefl_house.operations.portal_policy.set_portal_flags",
        "status_endpoint": "",
        "setup_route": "th-configuration",
        "consumed_by": (
            "Student Portal Routes",
            "Guardian Portal Routes",
            "Notification Dispatch",
        ),
        "term_fields": (
            ("student_portal_enabled", "Student portal"),
            ("guardian_portal_enabled", "Guardian portal"),
            ("dashboard_enabled", "Executive dashboards"),
            ("email_enabled", "Email notifications"),
            ("sms_enabled", "SMS notifications"),
            ("whatsapp_enabled", "WhatsApp notifications"),
        ),
        "raw_version_fields": (),
        "sensitive_fields": (),
    },
)

POLICY_BY_KEY = {entry["key"]: entry for entry in POLICY_CATALOG}

_BOOL_FIELDS = frozenset({
    "installments_allowed", "allow_unequal_installments", "tax_enabled",
    "tax_inclusive", "transfer_allowed", "withdrawal_allowed",
    "allow_postponement", "allow_session_cancellation",
    "allow_replacement_sessions", "allow_class_suspension",
    "allow_student_suspension", "waiting_list_enabled",
    "remove_member_allowed", "allow_transfers", "allow_program_transfers",
    "allow_branch_transfers", "direct_moves_allowed", "pre_admission_proxy",
    "student_portal_enabled", "guardian_portal_enabled", "dashboard_enabled",
    "email_enabled", "sms_enabled", "whatsapp_enabled",
})


def get_policy_spec(policy_type: str) -> dict:
    spec = POLICY_BY_KEY.get(str(policy_type or "").strip())
    if not spec:
        raise ValueError(f"Unknown policy type: {policy_type}")
    return spec


def _safe_json_loads(raw):
    if isinstance(raw, (dict, list)):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def summarize_assessment_version(row: dict) -> dict:
    """Project opaque JSON assessment facets into clear human-readable terms."""
    out = {
        "grading_scale": row.get("grading_scale") or "Not linked",
        "pass_mark_percent": "—",
        "continuous_percent": "—",
        "final_exam_percent": "—",
        "skill_weights_summary": "—",
        "retake_max_attempts": "—",
        "retake_wait_days": "—",
        "retake_governing": "—",
        "components_count": "0",
        "progression_summary": "—",
    }
    pass_rules = _safe_json_loads(row.get("pass_rules"))
    if isinstance(pass_rules, dict):
        overall = pass_rules.get("overall")
        if isinstance(overall, dict) and overall.get("value") is not None:
            out["pass_mark_percent"] = f"{overall['value']}%"
    retakes = _safe_json_loads(row.get("retakes"))
    if isinstance(retakes, dict):
        if retakes.get("max_attempts") is not None:
            out["retake_max_attempts"] = str(retakes["max_attempts"])
        if retakes.get("wait_days") is not None:
            out["retake_wait_days"] = f"{retakes['wait_days']} days"
        if retakes.get("governing"):
            out["retake_governing"] = str(retakes["governing"]).capitalize()
    components = _safe_json_loads(row.get("components"))
    if isinstance(components, list):
        out["components_count"] = str(len(components))
    weights = _safe_json_loads(row.get("weights"))
    if isinstance(weights, list) and weights:
        cont_total = 0.0
        final_total = 0.0
        by_skill = {}
        for item in weights:
            if not isinstance(item, dict):
                continue
            code = str(item.get("component") or "")
            try:
                wt = float(item.get("weight") or 0)
            except (TypeError, ValueError):
                continue
            if code.endswith("_CONT") or "CONT" in code:
                cont_total += wt
            elif code.endswith("_FINAL") or "FINAL" in code:
                final_total += wt
            skill = code.split("_", 1)[0].capitalize() if "_" in code else code
            if skill:
                by_skill[skill] = by_skill.get(skill, 0.0) + wt
        if cont_total or final_total:
            out["continuous_percent"] = f"{cont_total:g}%"
            out["final_exam_percent"] = f"{final_total:g}%"
        if by_skill:
            out["skill_weights_summary"] = ", ".join(
                f"{k} {v:g}%" for k, v in sorted(by_skill.items()) if v > 0
            )
    progression = _safe_json_loads(row.get("progression"))
    if isinstance(progression, dict) and progression:
        out["progression_summary"] = ", ".join(sorted(str(k) for k in progression.keys()))
    elif isinstance(progression, list) and progression:
        out["progression_summary"] = f"{len(progression)} rule(s)"
    return out


def format_term_value(field: str, value, *, sensitive: bool = False) -> str:
    if sensitive:
        return "Configured (key stored safely)" if value else "Not configured"
    if value is None or value == "":
        return "—"
    if field in _BOOL_FIELDS:
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("1", "true", "yes", "on", "enabled"):
                return "Yes"
            if low in ("0", "false", "no", "off", "disabled"):
                return "No"
        return "Yes" if bool(int(value) if isinstance(value, (int, float)) else value) else "No"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def extract_display_terms(policy_type: str, row: dict) -> dict:
    """Extract human-readable term map for one version or flat policy record."""
    spec = get_policy_spec(policy_type)
    if policy_type == "assessment":
        return summarize_assessment_version(row)
    if policy_type == "placement_policy":
        parsed = _safe_json_loads(row.get("definition_json"))
        summary = (
            ", ".join(f"{k}: {parsed[k]}" for k in sorted(parsed.keys())[:8]
                      if not isinstance(parsed[k], (dict, list)))
            if isinstance(parsed, dict) else "Structured revision"
        )
        return {
            "revision": format_term_value("revision", row.get("revision")),
            "status": format_term_value("status", row.get("status")),
            "review_actor": format_term_value("review_actor", row.get("review_actor")),
            "definition_summary": summary or "Structured revision",
        }
    sensitive = set(spec.get("sensitive_fields") or ())
    return {
        field: format_term_value(field, row.get(field), sensitive=field in sensitive)
        for field, _label in spec["term_fields"]
    }


def diff_version_terms(policy_type: str, left_row: dict, right_row: dict) -> dict:
    """Compute a deterministic field-by-field comparison between two versions."""
    spec = get_policy_spec(policy_type)
    left = extract_display_terms(policy_type, left_row or {})
    right = extract_display_terms(policy_type, right_row or {})
    rows = []
    counts = {"added": 0, "removed": 0, "changed": 0, "unchanged": 0}
    for field, label in spec["term_fields"]:
        before = left.get(field, "—")
        after = right.get(field, "—")
        if before == after:
            change = "unchanged"
        elif before == "—" and after != "—":
            change = "added"
        elif before != "—" and after == "—":
            change = "removed"
        else:
            change = "changed"
        counts[change] += 1
        rows.append({
            "field": field,
            "label": label,
            "before": before,
            "after": after,
            "change": change,
        })
    return {"rows": rows, "summary": counts}


def next_effective_date(versions: list[dict], today_str: str) -> str:
    """Earliest valid monotone effective_from date for a new policy version."""
    today = date.fromisoformat(str(today_str)[:10])
    latest = configuration_rules.latest_version(versions or [])
    if not latest or not latest.get("effective_from"):
        return today.isoformat()
    latest_day = date.fromisoformat(str(latest["effective_from"])[:10])
    candidate = max(today, latest_day + timedelta(days=1))
    return candidate.isoformat()


def classify_version_state(row: dict, governing_effective: str | None,
                           today_str: str, policy_status: str) -> str:
    if str(policy_status or "") == "Retired":
        return "Retired"
    eff = str(row.get("effective_from") or "")[:10]
    if not eff:
        return "Draft"
    if governing_effective and eff == str(governing_effective)[:10]:
        return "Effective"
    if eff > str(today_str)[:10]:
        return "Scheduled"
    return "Historical"


def build_impact_preview(policy_type: str, is_active: bool,
                         effective_from: str = "", today_str: str = "",
                         diff_summary: dict | None = None) -> dict:
    """Produce a transparent impact preview for editing or publishing a policy."""
    spec = get_policy_spec(policy_type)
    consumers = list(spec["consumed_by"])
    if is_active and spec["supports_effective_date"]:
        mode = "new_version"
        headline = "Creates a new effective-dated policy version"
        historical_note = (
            "This policy is active. Saving appends a new effective-dated version "
            "and automatically supersedes the prior version on that date. All "
            "historical transactions, grades, receipts, and ledger entries remain "
            "preserved under the version that governed them."
        )
    elif is_active and policy_type == "discount_rule":
        mode = "duplicate_or_deactivate"
        headline = "Active discount rule is locked against in-place edits"
        historical_note = (
            "Duplicate this rule into a new draft or deactivate it first so "
            "previously issued tuition bills keep an unambiguous audit trail."
        )
    elif policy_type == "placement_policy":
        mode = "new_revision" if is_active else "direct_draft_edit"
        headline = ("Draft revision editable directly"
                    if not is_active else "Published revision is immutable")
        historical_note = (
            "Published placement policy revisions never alter past attempts. "
            "Create a new draft revision to change exam rules."
        )
    else:
        mode = "direct_draft_edit"
        headline = "Directly updates draft / inactive configuration"
        historical_note = (
            "This rule is not actively governing live transactions yet. "
            "Review and activate or publish when ready."
        )
    timing = "Takes effect immediately upon activation."
    if effective_from and today_str and spec["supports_effective_date"]:
        eff = str(effective_from)[:10]
        tod = str(today_str)[:10]
        if eff > tod:
            timing = f"Scheduled to take effect automatically on {eff}."
        else:
            timing = f"Effective starting {eff}."
    validation_note = (
        "After saving a new version, select Publish / Validate to record "
        "validation evidence covering the updated snapshot."
        if spec["supports_validation"]
        else "Takes effect according to its status and effective date without a separate validation step."
    )
    changed_count = 0
    if isinstance(diff_summary, dict):
        changed_count = (
            int(diff_summary.get("changed") or 0)
            + int(diff_summary.get("added") or 0)
            + int(diff_summary.get("removed") or 0)
        )
    return {
        "mode": mode,
        "headline": headline,
        "historical_note": historical_note,
        "timing": timing,
        "validation_note": validation_note,
        "consumed_by": consumers,
        "changed_fields_count": changed_count,
    }


def safe_prefill_for_edit(policy_type: str, row: dict | None,
                          next_date: str) -> dict:
    """Return non-sensitive prefill arguments for editing / versioning a policy."""
    spec = get_policy_spec(policy_type)
    prefill = {}
    if spec["supports_effective_date"] and next_date:
        prefill["effective_from"] = next_date
    if not row:
        return prefill
    sensitive = set(spec.get("sensitive_fields") or ())
    skip = {"effective_from", "reason", "set_by", "set_on", "superseded_on", "name"}
    if policy_type == "assessment":
        if row.get("grading_scale"):
            prefill["grading_scale"] = row["grading_scale"]
        pass_rules = _safe_json_loads(row.get("pass_rules"))
        if isinstance(pass_rules, dict) and isinstance(pass_rules.get("overall"), dict):
            val = pass_rules["overall"].get("value")
            if val is not None:
                prefill["passing_score"] = val
        retakes = _safe_json_loads(row.get("retakes"))
        if isinstance(retakes, dict) and retakes.get("wait_days") is not None:
            prefill["retake_wait_days"] = retakes["wait_days"]
        return prefill
    for field in spec.get("raw_version_fields") or ():
        if field in skip or field in sensitive:
            continue
        val = row.get(field)
        if val is not None:
            prefill[field] = val
    return prefill
