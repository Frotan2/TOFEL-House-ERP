app_name = "toefl_house"
app_title = "TOEFL House ERP"
app_publisher = "TOEFL House"
app_description = "TOEFL House institute operations on the native ERP stack: placement testing, admission, enrollment, classes, attendance, tuition and teacher compensation"
app_email = "toeflhouse@toeflhouse.localhost"
app_license = "MIT"
required_apps = ["erpnext", "education", "foundation_security"]

# The native controller keeps all date, duplication and holiday validation.
# Only roster membership inside a guarded teaching command uses the owned
# request-local seam; Education's module-global accessor is never replaced.
override_doctype_class = {
    "Student Attendance": "toefl_house.teaching.native_attendance.THStudentAttendance",
    "Student": "toefl_house.admission.native_student.THEmailOptionalStudent",
}
extend_doctype_class = {
    "Item": ["toefl_house.academic.native_fee_item.FeeItemPermissionMixin"],
}
after_install = "toefl_house.install.after_install"
after_migrate = "toefl_house.install.after_migrate"
setup_wizard_success = "toefl_house.academic.native_setup.setup_wizard_success"
# Release navigation is deliberately split by the native framework boundary.
# Workspaces remain only TH Receipts and TH Finance.  They pass Frappe's
# workspace module gate and do not grant document permission.  D10's
# API-first roles receive native Page records instead: pinned Page.get checks
# only the Page Has Role rows, so a page can launch an existing guarded command
# without widening native document permissions or creating another Workspace.
# `app_home` routes the TOEFL House app tile to the role-filtered command centre;
# every individual page remains independently Page-role-gated server-side.
app_home = "/app/th-command-centre"
# The official TOEFL House logo and its red (docs/brand/README.md), stored
# locally so the desk works offline. Desk app slots are square, so the square
# file is the same logo on a white square (padding only, never resized out of
# proportion). The Owner can still override it in the native Navbar Settings.
app_logo_url = "/assets/toefl_house/images/toefl_house_logo_square.png"
website_context = {
    "favicon": "/assets/toefl_house/images/toefl_house_favicon.png",
    "splash_image": "/assets/toefl_house/images/toefl_house_logo.png",
}
app_include_css = ["/assets/toefl_house/css/th_brand.css"]
web_include_css = ["/assets/toefl_house/css/th_brand.css"]
# The app tile is not the native login destination. Route staff at login and
# root-page resolution too; native Page and document permissions remain intact.
get_website_user_home_page = "toefl_house.navigation.staff_home_page"
on_login = "toefl_house.navigation.on_login"
boot_session = "toefl_house.navigation.boot_session"
after_request = "toefl_house.navigation.after_request"
_COMMAND_PAGES = (
    "th-administration-control-centre",
    "th-command-centre",
    "th-placement-author", "th-placement-publisher", "th-placement-invigilation",
    "th-placement-assessment", "th-placement-review", "th-placement-release",
    "th-admission-officer", "th-admission-review", "th-admission-approval",
    "th-enrollment", "th-teaching-scheduling", "th-attendance-recording",
)
page_js = {name: "public/js/th_command_pages.js" for name in _COMMAND_PAGES}
# Role desks (docs/ROLE-DESKS.md) use the desk client. They are
# separate native Pages, independently role-gated server-side; they share the
# design system stylesheet with the command pages but not the command client.
_DESK_PAGES = (
    "th-reception-desk", "th-academic-desk", "th-finance-desk",
    "th-operations-desk", "th-owner-cockpit", "th-academic-setup",
    "th-teacher-desk", "th-configuration",
)
page_js.update({name: "public/js/th_role_desks.js" for name in _DESK_PAGES})
page_js["th-opening-centre"] = "public/js/th_opening_center.js"
page_js["th-course-assessment"] = "public/js/th_course_assessment.js"
fixtures = [{"dt": "Role", "filters": [["name", "in", ["Placement Author", "Placement Publisher", "Placement Auditor", "Placement Invigilator", "Placement Assessor", "Placement Reviewer", "Placement Releaser", "Admission Officer", "Admission Reviewer", "Admission Approver", "Admission Auditor", "Enrollment Officer", "Enrollment Auditor", "Teaching Scheduler", "Attendance Recorder", "Teaching Auditor", "Finance Officer", "Finance Auditor", "Course Owner", "General Manager", "Academic Manager", "Finance Manager", "Reception", "Instructor"]]]},
            {"dt": "Custom Field", "filters": [["dt", "in", ["Sales Invoice", "Fee Structure", "Fees", "Student Group", "Student Applicant", "Student", "Course Schedule", "Payment Entry", "Journal Entry", "Program Enrollment"]]]},
            {"dt": "Property Setter", "filters": [["doc_type", "=", "Student"], ["field_name", "=", "student_email_id"], ["property", "=", "reqd"]]}]
has_permission = {
    name: "toefl_house.permissions.has_permission"
    for name in ("TH Placement Item Revision", "TH Placement Key Revision", "TH Placement Audit Event",
                 "TH Placement Operation", "TH Placement Blueprint Revision", "TH Placement Policy Revision",
                 "TH Placement Case", "TH Placement Attempt", "TH Placement Form Manifest",
                 "TH Placement Exposure", "TH Placement Allocation Guard",
                 "TH Placement Response", "TH Placement Score",
                 "TH Placement Course Map Revision", "TH Placement Decision",
                 "TH Admission Decision", "TH Instructor Contract",
                 "TH Teaching Assignment", "TH Correction Policy",
                 "TH Correction Request", "TH Attendance Correction Request",
                 "TH Tuition Refund Request",
                 "TH Cashier Day", "TH Opening Batch",
                 "TH Enrollment Exit",
                 "TH Academic Program", "TH Program Level",
                 "TH Discount Rule", "TH Skill",
                 "TH Assessment Policy", "TH Returning Student Policy",
                 "TH Roster Change Policy",
                 "TH Attendance Correction Policy",
                 "TH Enrollment Exit Policy",
                 "TH Billing Policy",
                 "TH Catalog Linkage Policy",
                 "TH Adjustment Posting Policy",
                 "TH Alerting Policy",
                 "TH Guardian Lifecycle Policy", "TH Owner Operations Policy",
                 "TH Backup Control", "TH Backup Policy",
                 "TH Notification", "TH Notification Dispatch Rule",
                 "TH Portal Configuration", "TH Guardian Consent",
                 "TH Portal Announcement",
                 "TH Configuration Operation", "TH Configuration Audit Event",
                 "TH Assessment Book", "TH Academic Result", "TH Progression Decision",
                 # Mission 3 class operations: the configurable calendar,
                 # timetable and operations policy (governance), plus the
                 # guarded operational records.
                 "TH Class Operations Policy", "TH Academic Calendar",
                 "TH Timetable Template",
                 "TH Class Transfer", "TH Class Waiting List",
                 "TH Capacity Approval", "TH Class Suspension")
}
has_permission["TH Reception Inquiry"] = "toefl_house.permissions.reception_inquiry_has_permission"
has_permission["TH Academic Program"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Program Level"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Discount Rule"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Skill"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Assessment Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Returning Student Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Roster Change Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Attendance Correction Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Enrollment Exit Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Billing Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Catalog Linkage Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Adjustment Posting Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Alerting Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Guardian Lifecycle Policy"] = "toefl_house.permissions.configuration_has_permission"
for _dt in ("TH Notification", "TH Notification Dispatch Rule",
            "TH Portal Configuration", "TH Guardian Consent",
            "TH Portal Announcement"):
    has_permission[_dt] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Owner Operations Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Backup Control"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Backup Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Configuration Operation"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Configuration Audit Event"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Class Operations Policy"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Academic Calendar"] = "toefl_house.permissions.configuration_has_permission"
has_permission["TH Timetable Template"] = "toefl_house.permissions.configuration_has_permission"
# Branch isolation (the multi-branch operating rule): the four native
# doctypes that are not synthetic-gated gain their own branch hooks. See
# toefl_house.permissions.BRANCH_KINDS / BRANCH_NATIVE_DOCTYPES.
has_permission["Student"] = "toefl_house.permissions.branch_has_permission"
has_permission["Student Group"] = "toefl_house.permissions.branch_has_permission"
has_permission["Student Applicant"] = "toefl_house.permissions.branch_has_permission"
has_permission["Program Enrollment"] = "toefl_house.permissions.branch_has_permission"
permission_query_conditions = {
    name: "toefl_house.permissions.query_" + suffix
    for name, suffix in (
        ("TH Placement Item Revision", "item"), ("TH Placement Key Revision", "key"),
        ("TH Placement Audit Event", "audit"), ("TH Placement Operation", "operation"),
        ("TH Placement Blueprint Revision", "blueprint"), ("TH Placement Policy Revision", "policy"),
        ("TH Placement Case", "case"), ("TH Placement Attempt", "attempt"),
        ("TH Placement Form Manifest", "manifest"), ("TH Placement Exposure", "exposure"),
        ("TH Placement Allocation Guard", "guard"), ("TH Placement Response", "response"),
        ("TH Placement Score", "score"),
        ("TH Placement Course Map Revision", "course_map"),
        ("TH Placement Decision", "decision"),
        ("TH Admission Decision", "admission_decision"),
        ("TH Instructor Contract", "contract"),
        ("TH Teaching Assignment", "assignment"),
        ("TH Correction Policy", "correction_policy"),
        ("TH Correction Request", "correction_request"),
        ("TH Tuition Refund Request", "tuition_refund_request"),
        ("TH Cashier Day", "cashier_day"),
        ("TH Opening Batch", "opening_batch"),
        ("TH Attendance Correction Request", "attendance_correction"),
        ("TH Enrollment Exit", "enrollment_exit"),
        ("TH Assessment Book", "assessment_book"),
        ("TH Academic Result", "academic_result"),
        ("TH Progression Decision", "progression_decision"),
        ("TH Class Transfer", "class_transfer"),
        ("TH Class Waiting List", "class_waiting_list"),
        ("TH Capacity Approval", "capacity_approval"),
        ("TH Class Suspension", "class_suspension"))
}
permission_query_conditions["TH Reception Inquiry"] = "toefl_house.permissions.query_reception_inquiry"
# Governance configuration is queried through the non-synthetic checker.
permission_query_conditions["TH Academic Program"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Program Level"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Discount Rule"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Skill"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Assessment Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Returning Student Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Roster Change Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Attendance Correction Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Enrollment Exit Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Billing Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Catalog Linkage Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Adjustment Posting Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Alerting Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Guardian Lifecycle Policy"] = "toefl_house.permissions.configuration_query"
for _dt in ("TH Notification", "TH Notification Dispatch Rule",
            "TH Portal Configuration", "TH Guardian Consent",
            "TH Portal Announcement"):
    permission_query_conditions[_dt] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Owner Operations Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Backup Control"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Backup Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Configuration Operation"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Configuration Audit Event"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Class Operations Policy"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Academic Calendar"] = "toefl_house.permissions.configuration_query"
permission_query_conditions["TH Timetable Template"] = "toefl_house.permissions.configuration_query"
# Branch isolation: the four native doctypes' row conditions (see
# toefl_house.permissions.branch_query_*).
permission_query_conditions["Student"] = "toefl_house.permissions.branch_query_student"
permission_query_conditions["Student Group"] = "toefl_house.permissions.branch_query_student_group"
permission_query_conditions["Student Applicant"] = "toefl_house.permissions.branch_query_student_applicant"
permission_query_conditions["Program Enrollment"] = "toefl_house.permissions.branch_query_program_enrollment"
override_whitelisted_methods = {
    "toefl_house.finance.tuition_refund_reversal_commands.request_tuition_refund_reversal": "toefl_house.finance.refund_feature_gate.disabled_paid_recovery",
    "toefl_house.finance.tuition_refund_reversal_commands.approve_tuition_refund_reversal": "toefl_house.finance.refund_feature_gate.disabled_paid_recovery",
    "toefl_house.finance.tuition_refund_reversal_commands.deny_tuition_refund_reversal": "toefl_house.finance.refund_feature_gate.disabled_paid_recovery",
    "toefl_house.finance.tuition_refund_reversal_commands.reverse_tuition_refund": "toefl_house.finance.refund_feature_gate.disabled_paid_recovery",
    "frappe.integrations.oauth2_logins.login_via_office365": "toefl_house.social_login.login_via_office365",
    "education.education.api.enroll_student": "toefl_house.admission.deny_enroll_student",
    # The pinned renderer constructor is guarded for *all* paths by the
    # hash-bound installation patch. These public helper overrides preserve
    # the vendor signatures and route through that same guard.
    "frappe.utils.weasyprint.download_pdf": "toefl_house.printing.download_pdf",
    "frappe.utils.weasyprint.get_html": "toefl_house.printing.get_html",
}
# Containment seam coverage (A13): in pinned frappe (988e54f3c4c2,
# frappe/model/document.py run_before_save_methods), the "validate"
# doc_event fires only for save/submit actions. Cancel runs
# "before_cancel" and post-submit edits run "before_update_after_submit"
# WITHOUT validate, so each command-only doctype pins the same guard on
# all three seams. Delete of submitted documents is natively denied by
# frappe (delete_doc check_permission_and_not_submitted); drafts cannot
# exist outside commands because insert is denied on validate.
doc_events = {
    "Student Applicant": {
        "validate": "toefl_house.admission.native_student.protect_applicant_identity",
    },
    "TH Reception Inquiry": {
        "validate": "toefl_house.reception_intake.protect_inquiry",
        "before_cancel": "toefl_house.reception_intake.protect_inquiry",
        "before_update_after_submit": "toefl_house.reception_intake.protect_inquiry",
        "on_trash": "toefl_house.reception_intake.protect_inquiry",
    },
    # Office 365 identity uniqueness (2026-10-18): one signed subject, at most one User.
    "User": {
        "validate": "toefl_house.identity_links.validate_office365_links",
    },
    # Payroll duplicate-payment guard (U-09 refinement, 2026-11-05): one
    # submitted Salary Slip per employee per exact worked period. Native
    # HRMS owns slip submission; this is the owned boundary that refuses
    # the second slip at submit time instead of only noticing it in
    # worked-month reporting afterwards.
    "Salary Slip": {
        "validate": "toefl_house.teaching.salary_slip_guards.refuse_duplicate_worked_month_slip",
        "before_submit": "toefl_house.teaching.salary_slip_guards.refuse_duplicate_worked_month_slip",
        "before_cancel": "toefl_house.teaching.salary_slip_guards.refuse_duplicate_worked_month_slip",
        "before_update_after_submit": "toefl_house.teaching.salary_slip_guards.refuse_duplicate_worked_month_slip",
    },
    # Governance configuration: unconditional integrity hooks (the rules bind
    # on every write path, native form included). Distinct from the command
    # containment guards below; sanctioned by tests/finance/test_containment_hooks.
    "TH Academic Program": {
        "validate": "toefl_house.academic.doctype.th_academic_program.th_academic_program.validate",
    },
    "TH Program Level": {
        "validate": "toefl_house.academic.doctype.th_program_level.th_program_level.validate",
        "before_save": "toefl_house.academic.doctype.th_program_level.th_program_level.before_save",
    },
    "TH Discount Rule": {
        "validate": "toefl_house.academic.doctype.th_discount_rule.th_discount_rule.validate",
    },
    "TH Skill": {
        "validate": "toefl_house.teaching.doctype.th_skill.th_skill.validate",
        "before_save": "toefl_house.teaching.doctype.th_skill.th_skill.before_save",
    },
    "TH Assessment Policy": {
        "validate": "toefl_house.academic.doctype.th_assessment_policy.th_assessment_policy.validate",
    },
    "TH Returning Student Policy": {
        "validate": "toefl_house.admission.doctype.th_returning_student_policy.th_returning_student_policy.validate",
    },
    "TH Roster Change Policy": {
        "validate": "toefl_house.teaching.doctype.th_roster_change_policy.th_roster_change_policy.validate",
    },
    "TH Attendance Correction Policy": {
        "validate": "toefl_house.teaching.doctype.th_attendance_correction_policy.th_attendance_correction_policy.validate",
    },
    "TH Enrollment Exit Policy": {
        "validate": "toefl_house.enrollment.doctype.th_enrollment_exit_policy.th_enrollment_exit_policy.validate",
    },
    "TH Billing Policy": {
        "validate": "toefl_house.finance.doctype.th_billing_policy.th_billing_policy.validate",
    },
    "TH Catalog Linkage Policy": {
        "validate": "toefl_house.academic.doctype.th_catalog_linkage_policy.th_catalog_linkage_policy.validate",
    },
    "TH Adjustment Posting Policy": {
        "validate": "toefl_house.teaching.doctype.th_adjustment_posting_policy.th_adjustment_posting_policy.validate",
    },
    "TH Alerting Policy": {
        "validate": "toefl_house.operations.doctype.th_alerting_policy.th_alerting_policy.validate",
    },
    "TH Guardian Lifecycle Policy": {
        "validate": "toefl_house.operations.doctype.th_guardian_lifecycle_policy.th_guardian_lifecycle_policy.validate",
    },
    "TH Notification": {
        "validate": "toefl_house.operations.doctype.th_notification.th_notification.validate",
    },
    "TH Notification Dispatch Rule": {
        "validate": "toefl_house.operations.doctype.th_notification_dispatch_rule.th_notification_dispatch_rule.validate",
    },
    "TH Portal Configuration": {
        "validate": "toefl_house.operations.doctype.th_portal_configuration.th_portal_configuration.validate",
    },
    "TH Backup Control": {
        "validate": "toefl_house.operations.doctype.th_backup_control.th_backup_control.validate",
    },
    "TH Backup Policy": {
        "validate": "toefl_house.operations.doctype.th_backup_policy.th_backup_policy.validate",
    },
    "TH Guardian Consent": {
        "validate": "toefl_house.operations.doctype.th_guardian_consent.th_guardian_consent.validate",
    },
    "TH Portal Announcement": {
        "validate": "toefl_house.operations.doctype.th_portal_announcement.th_portal_announcement.validate",
    },
    "TH Configuration Operation": {
        "validate": "toefl_house.operations.doctype.th_configuration_operation.th_configuration_operation.validate",
    },
    "TH Configuration Audit Event": {
        "validate": "toefl_house.operations.doctype.th_configuration_audit_event.th_configuration_audit_event.validate",
    },
    # Mission 3 class-operations configuration: unconditional integrity hooks
    # (the rules bind on every write path, native form included) and the
    # command-context refusal inside each controller.
    "TH Class Operations Policy": {
        "validate": "toefl_house.teaching.doctype.th_class_operations_policy.th_class_operations_policy.validate",
    },
    "TH Academic Calendar": {
        "validate": "toefl_house.teaching.doctype.th_academic_calendar.th_academic_calendar.validate",
    },
    "TH Timetable Template": {
        "validate": "toefl_house.teaching.doctype.th_timetable_template.th_timetable_template.validate",
    },
    "Program Enrollment": {
        "validate": "toefl_house.enrollment.guard_program_enrollment",
        "before_cancel": "toefl_house.enrollment.guard_program_enrollment",
        "before_update_after_submit": "toefl_house.enrollment.guard_program_enrollment",
    },
    "Course Enrollment": {
        "validate": "toefl_house.enrollment.guard_course_enrollment",
        "before_cancel": "toefl_house.enrollment.guard_course_enrollment",
        "before_update_after_submit": "toefl_house.enrollment.guard_course_enrollment",
    },
    "Sales Invoice": {
        # finance.guard_sales_invoice chains the enrollment slice's
        # premature-billing guard first, then applies finance containment.
        "validate": "toefl_house.finance.guard_sales_invoice",
        "before_cancel": "toefl_house.finance.guard_sales_invoice",
        "before_update_after_submit": "toefl_house.finance.guard_sales_invoice",
        # Taxes are computed by the native controller by now and nothing has
        # posted yet: refuse any tax line the owner never configured.
        "before_submit": "toefl_house.finance.taxes.verify_document_taxes",
    },
    # Customer refunds settle credit notes only; every other native payment
    # type passes through untouched (finance.refunds.guard_payment_entry).
    "Payment Entry": {
        "before_validate": "toefl_house.finance.tuition_refund_native.guard_payment",
        "validate": "toefl_house.finance.refunds.guard_payment_entry",
        "before_cancel": "toefl_house.finance.refunds.guard_payment_entry",
        "before_update_after_submit": "toefl_house.finance.refunds.guard_payment_entry",
        "on_trash": ["toefl_house.finance.tuition_refund_native.guard_payment",
                     "toefl_house.finance.collections.guard_collection_fields"],
    },
    "Journal Entry": {
        "before_validate": "toefl_house.finance.student_journals.guard_student_journal",
        "validate": "toefl_house.finance.student_journals.guard_student_journal",
        "before_cancel": "toefl_house.finance.student_journals.guard_student_journal",
        "before_update_after_submit": "toefl_house.finance.student_journals.guard_student_journal",
        "on_trash": "toefl_house.finance.student_journals.guard_student_journal",
    },
    # Book stock integrity (finance.books): receipts need a positive
    # purchase cost, issues/corrections are approved adjustments. Stock
    # documents with no Books lines pass untouched.
    "Stock Entry": {
        "validate": "toefl_house.finance.books.guard_stock_entry",
        "before_cancel": "toefl_house.finance.books.guard_stock_entry",
        "before_update_after_submit": "toefl_house.finance.books.guard_stock_entry",
    },
    "Stock Reconciliation": {
        "validate": "toefl_house.finance.books.guard_stock_reconciliation",
        "before_cancel": "toefl_house.finance.books.guard_stock_reconciliation",
        "before_update_after_submit": "toefl_house.finance.books.guard_stock_reconciliation",
    },
    # The cashier day close is a control record: command-only on all seams.
    "TH Cashier Day": {
        "validate": "toefl_house.finance.cashier.guard",
        "before_cancel": "toefl_house.finance.cashier.guard",
        "before_update_after_submit": "toefl_house.finance.cashier.guard",
    },
    # Opening batches are migration control records: the guarded
    # Migration Center commands are the only write path (all seams).
    "TH Opening Batch": {
        "validate": "toefl_house.finance.opening.guard_opening_batch",
        "before_cancel": "toefl_house.finance.opening.guard_opening_batch",
        "before_update_after_submit": "toefl_house.finance.opening.guard_opening_batch",
        "on_trash": "toefl_house.finance.opening.guard_opening_batch",
    },
    "Fees": {
        "validate": "toefl_house.finance.guard_fees",
        "before_cancel": "toefl_house.finance.guard_fees",
        "before_update_after_submit": "toefl_house.finance.guard_fees",
        "before_print": "toefl_house.printing.format_fee_amount_in_words",
    },
    "Student Group": {
        "validate": "toefl_house.teaching.guard_student_group",
        "before_cancel": "toefl_house.teaching.guard_student_group",
        "before_update_after_submit": "toefl_house.teaching.guard_student_group",
    },
    "Course Schedule": {
        "validate": "toefl_house.teaching.guard_course_schedule",
        "before_cancel": "toefl_house.teaching.guard_course_schedule",
        "before_update_after_submit": "toefl_house.teaching.guard_course_schedule",
    },
    "Student Attendance": {
        "validate": "toefl_house.teaching.guard_student_attendance",
        "before_cancel": "toefl_house.teaching.guard_student_attendance",
        "before_update_after_submit": "toefl_house.teaching.guard_student_attendance",
    },
}
