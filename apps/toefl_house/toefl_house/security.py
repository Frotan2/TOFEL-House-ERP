"""Deny-by-default synthetic operation guard and non-serializable command context."""
from contextlib import contextmanager
from contextvars import ContextVar
import frappe

_CONTEXT = ContextVar("toefl_house_content_command", default=None)
KIND_ROLES = {
    "create_draft": "Placement Author",
    "revise_draft": "Placement Author",
    "publish": "Placement Publisher",
    "create_blueprint": "Placement Author",
    "create_policy": "Placement Author",
    "revise_blueprint": "Placement Author",
    "revise_policy": "Placement Author",
    "review_blueprint": "Placement Publisher",
    "review_policy": "Placement Publisher",
    "publish_blueprint": "Placement Publisher",
    "publish_policy": "Placement Publisher",
    "retire_blueprint": "Placement Publisher",
    "retire_policy": "Placement Publisher",
    "create_case": "Placement Publisher",
    "allocate_attempt": "Placement Publisher",
    "verify_attempt": "Placement Invigilator",
    "deliver_attempt": "Placement Invigilator",
    "save_response": "Placement Invigilator",
    "seal_attempt": "Placement Invigilator",
    "score_attempt": "Placement Assessor",
    "review_attempt": "Placement Reviewer",
    "finalize_attempt": "Placement Reviewer",
    "create_course_map": "Placement Author",
    "revise_course_map": "Placement Author",
    "review_course_map": "Placement Publisher",
    "publish_course_map": "Placement Publisher",
    "retire_course_map": "Placement Publisher",
    "release_decision": "Placement Releaser",
    "create_walkin_inquiry": "Reception",
    "update_walkin_inquiry": "Reception",
    "correct_walkin_inquiry": "Reception",
    "record_applicant": "Admission Officer",
    "create_admission": "Admission Officer",
    "review_admission": "Admission Reviewer",
    "decide_admission": "Admission Approver",
    "satisfy_conditions": "Admission Approver",
    "accept_offer": "Admission Officer",
    "withdraw_admission": "Admission Officer",
    "revoke_admission": "Admission Approver",
    "expire_admission": "Admission Officer",
    "convert_applicant": "Admission Approver",
    "enroll_in_program": "Enrollment Officer",
    "migrate_continuing_enrollment": "Course Owner",
    "withdraw_enrollment": "Enrollment Officer",
    "request_enrollment_dismissal": "Enrollment Officer",
    "approve_enrollment_dismissal": "Enrollment Officer",
    "deny_enrollment_dismissal": "Enrollment Officer",
    "create_student_group": "Teaching Scheduler",
    "transition_class": "Teaching Scheduler",
    "schedule_session": "Teaching Scheduler",
    "record_attendance": "Attendance Recorder",
    "record_instructor_attendance": "Instructor",
    "add_class_member": "Teaching Scheduler",
    "move_class_member": "Teaching Scheduler",
    "remove_class_member": "Teaching Scheduler",
    # Class operations (Mission 3): scheduling, calendars, waiting lists,
    # capacity overrides, transfers and suspensions. Policy-gated commands
    # additionally require the role the governing policy pins (checked
    # inside the command, dual key).
    "generate_timetable": "Teaching Scheduler",
    "postpone_session": "Teaching Scheduler",
    "schedule_replacement_session": "Teaching Scheduler",
    "cancel_session": "Teaching Scheduler",
    "suspend_class": "Teaching Scheduler",
    "suspend_student_membership": "Teaching Scheduler",
    "resume_suspension": "Teaching Scheduler",
    "join_waiting_list": "Reception",
    "leave_waiting_list": "Reception",
    "offer_waiting_list_seat": "Teaching Scheduler",
    "admit_from_waiting_list": "Teaching Scheduler",
    "create_capacity_override": "Academic Manager",
    "revoke_capacity_override": "Academic Manager",
    "request_class_transfer": "Teaching Scheduler",
    "approve_class_transfer": "Academic Manager",
    "deny_class_transfer": "Academic Manager",
    "cancel_class_transfer": "Teaching Scheduler",
    "request_attendance_correction": "Attendance Recorder",
    "approve_attendance_correction": "Attendance Recorder",
    "deny_attendance_correction": "Attendance Recorder",
    "issue_tuition_fees": "Finance Officer",
    # Owner-authorized installment plan (billing policy terms); same role.
    "issue_tuition_installment_plan": "Finance Officer",
    "issue_placement_fee": "Finance Officer",
    # Cashier day close: records counted cash against the native ledger.
    "reconcile_cashier_day": "Finance Officer",
    "record_reception_collection": "Reception",
    "accept_reception_handover": "Finance Officer",
    "correct_reception_collection": "Course Owner",
    # Operating expenses (finance.expenses): a Finance Officer records the
    # paid expense; a different Finance Manager voids a mistaken one.
    "record_expense": "Finance Officer",
    "void_expense": "Finance Manager",
    # Opening Balance & Migration Center: a Finance Officer prepares and
    # settles historical obligations; a different Finance Manager approves
    # and posts the opening journal (separation of duties, like expenses).
    "prepare_opening_batch": "Finance Officer",
    "approve_opening_batch": "Finance Manager",
    "post_opening_batch": "Finance Manager",
    "void_opening_batch": "Finance Manager",
    "pay_opening_salary": "Finance Officer",
    "collect_opening_tuition": "Finance Officer",
    "pay_opening_payable": "Finance Officer",
    # D2 teaching compensation: contracts and payroll calculation are the
    # finance/payroll side; skill-area assignment facts stay teaching ops.
    "create_teaching_contract": "Finance Officer",
    "revise_teaching_contract": "Finance Officer",
    "assign_teaching_skill": "Teaching Scheduler",
    "end_teaching_assignment": "Teaching Scheduler",
    "calculate_teaching_compensation": "Finance Officer",
    # D3 correction framework: command access is Finance Officer; the
    # approve/deny commands additionally require the policy-configured
    # approver role (checked in-command, dual key).
    "configure_correction_policy": "Finance Officer",
    "set_correction_policy_status": "Finance Officer",
    "validate_correction_policy": "Finance Officer",
    "request_invoice_correction": "Finance Officer",
    "approve_invoice_correction": "Finance Officer",
    "deny_invoice_correction": "Finance Officer",
    "request_fees_correction": "Finance Officer",
    "approve_fees_correction": "Finance Officer",
    "deny_fees_correction": "Finance Officer",
    # Tuition refund authorities are distinct: the requester is Finance
    # Officer, the approver is General Manager, and the payer is
    # Finance Manager. No actor is required to hold another staff role.
    # Native tuition payouts are permitted only through the atomic,
    # independently authorized paired credit-and-payment command; direct
    # Student Pay outside that pair remains blocked. Production remains HOLD.
    "request_tuition_refund": "Finance Officer",
    "approve_tuition_refund": "General Manager",
    "deny_tuition_refund": "General Manager",
    "void_tuition_refund": "General Manager",
    "pay_tuition_refund": "Finance Manager",
    # Assessment commands require authorized academic / teaching roles.
    "open_assessment_book": "Academic Manager",
    "record_assessment_marks": "Instructor",
    "submit_assessment_book": "Instructor",
    "review_assessment_book": "Academic Manager",
    "correct_assessment_mark": "Academic Manager",
    "approve_assessment_book": "Academic Manager",
    "publish_assessment_results": "Academic Manager",
    "correct_published_result": "Academic Manager",
    "decide_progression": "Academic Manager",
    "override_progression": "General Manager",
}
KINDS = set(KIND_ROLES)
DOCTYPES = {
    "TH Placement Item Revision", "TH Placement Key Revision",
    "TH Placement Audit Event", "TH Placement Operation",
    "TH Placement Blueprint Revision", "TH Placement Policy Revision",
    "TH Placement Case", "TH Placement Attempt", "TH Placement Form Manifest",
    "TH Placement Exposure", "TH Placement Allocation Guard",
    "TH Placement Response", "TH Placement Score",
    "TH Placement Course Map Revision", "TH Placement Decision",
    "TH Admission Decision", "TH Reception Inquiry",
    "TH Enrollment Exit",
    "TH Instructor Contract", "TH Teaching Assignment",
    "TH Correction Policy", "TH Correction Request",
    "TH Tuition Refund Request",
    "TH Attendance Correction Request",
    # Mission 3 class operations (guarded operational records).
    "TH Class Transfer", "TH Class Waiting List",
    "TH Capacity Approval", "TH Class Suspension",
    # Finance cashier session carrier (PR #50).
    "TH Cashier Day",
    "TH Opening Batch",
    "TH Assessment Book", "TH Academic Result", "TH Progression Decision",
}
CONFIG_DOCTYPES = ("TH Placement Blueprint Revision", "TH Placement Policy Revision",
                   "TH Placement Course Map Revision")


SYNTHETIC_SITES = {"placement-test.localhost", "placement-second.localhost"}

# D16 production activation (owner decision 2026-09-19): the two site_config
# keys that, together with the running site name, form the explicit activation
# triple. Server file access is the trust boundary — the owner controls the
# server — so these flags are read from site_config, never from a request.
PRODUCTION_ACTIVE_CONF_KEY = "toefl_house_production_active"
PRODUCTION_SITE_CONF_KEY = "toefl_house_production_site"

# Site modes resolved by site_mode(). SYNTHETIC is the unchanged qualification
# behavior; PRODUCTION is the D16-activated real site; REFUSED is the default
# for everything else, including any mixed synthetic+production configuration.
SYNTHETIC = "SYNTHETIC"
PRODUCTION = "PRODUCTION"
REFUSED = "REFUSED"


def require_synthetic():
    if (frappe.conf.get("toefl_house_synthetic_only") != 1
            or frappe.conf.get("allow_tests") != 1
            or frappe.local.site not in SYNTHETIC_SITES):
        raise frappe.PermissionError("Placement is disabled outside explicitly isolated synthetic test sites")


def site_mode():
    """Resolve how owned commands may run on this site (D16).

    SYNTHETIC: the unchanged qualification triple (synthetic-only flag,
    allow-tests flag, qualification hostname). PRODUCTION: the explicit
    activation triple (production-active flag plus a configured site name
    equal to the running site). REFUSED: everything else — including a site
    that carries BOTH triples (mixed mode is never allowed) and any attempt
    to name a qualification hostname as the production site.
    """
    site = frappe.local.site
    conf = frappe.conf
    synthetic_flags = (conf.get("toefl_house_synthetic_only") == 1
                       and conf.get("allow_tests") == 1)
    production_claim = (conf.get(PRODUCTION_ACTIVE_CONF_KEY) == 1
                        and isinstance(conf.get(PRODUCTION_SITE_CONF_KEY), str)
                        and conf.get(PRODUCTION_SITE_CONF_KEY) == site)
    # Mixed configuration is never allowed: a site carrying both the
    # synthetic flags and a production claim on itself is refused on either
    # hostname family (this is the copied-site_config fail-closed).
    if synthetic_flags and production_claim:
        return REFUSED
    if synthetic_flags and site in SYNTHETIC_SITES:
        return SYNTHETIC
    if production_claim and site not in SYNTHETIC_SITES:
        return PRODUCTION
    return REFUSED


def is_production():
    """True only on the explicitly activated production site."""
    return site_mode() == PRODUCTION


def is_internal_production():
    """Identify an activated internal delivery, separate from public production."""
    approved_site = frappe.conf.get("toefl_house_internal_catalog_site")
    return (isinstance(approved_site, str) and bool(approved_site)
            and approved_site == frappe.local.site and is_production())


def require_operational():
    """Accept the synthetic qualification sites or the activated production site.

    This is the D16 command gate: owned business commands run on SYNTHETIC
    (unchanged qualification behavior) or PRODUCTION (explicit owner-authorized
    activation) and are refused everywhere else. require_synthetic() stays
    available for paths that must remain qualification-only.
    """
    if site_mode() == REFUSED:
        raise frappe.PermissionError(
            "TOEFL House commands are disabled on this site: it is neither an "
            "explicitly synthetic test site nor the activated production site")


def record_synthetic_flag():
    """Stamp owned records with the site mode (D16 fixture separation).

    Synthetic qualification records carry synthetic=1 exactly as before; real
    production records carry synthetic=0 so test fixtures can never leak into
    live data and live data is never mistaken for fixtures. The controllers
    enforce the stamp per mode. Refused sites cannot reach this helper past
    the command gate, but it refuses anyway rather than stamping blindly.
    """
    mode = site_mode()
    if mode == SYNTHETIC:
        return 1
    if mode == PRODUCTION:
        return 0
    raise frappe.PermissionError(
        "TOEFL House commands are disabled on this site: it is neither an "
        "explicitly synthetic test site nor the activated production site")


def authorize(role):
    require_operational()
    user = frappe.session.user
    if user in (None, "Guest", "Administrator") or role not in frappe.get_roles(user):
        raise frappe.PermissionError("An explicitly assigned non-administrator actor is required")
    if not frappe.db.get_value("User", user, "enabled"):
        raise frappe.PermissionError("Actor has been disabled")
    return user


@contextmanager
def command(kind, actor):
    if kind not in KINDS or _CONTEXT.get() is not None:
        raise frappe.PermissionError("Invalid or nested placement command")
    token = _CONTEXT.set((kind, actor))
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def require_command(doctype):
    require_operational()
    context = _CONTEXT.get()
    if doctype not in DOCTYPES or context is None or context[1] != frappe.session.user:
        raise frappe.PermissionError("Protected records require an authorized domain command")
    authorize(KIND_ROLES[context[0]])
    return context


ENROLLMENT_COMMANDS = {
    # the exit commands cancel the Program Enrollment (and delete its
    # derived Course Enrollments) inside the guarded context
    "enroll_in_program",
    "migrate_continuing_enrollment",
    "withdraw_enrollment",
    "approve_enrollment_dismissal",
}


def enrollment_command_active():
    context = _CONTEXT.get()
    return bool(context and context[0] in ENROLLMENT_COMMANDS and context[1] == frappe.session.user)


TEACHING_COMMANDS = {
    "create_student_group": "Student Group",
    "transition_class": "Student Group",
    "schedule_session": "Course Schedule",
    "record_attendance": "Student Attendance",
    "record_instructor_attendance": "Student Attendance",
    # a roster addition may also consume an approved capacity override
    "add_class_member": ("Student Group", "TH Capacity Approval"),
    "move_class_member": "Student Group",
    "remove_class_member": "Student Group",
    # the approval command voids the erroneous mark and submits the
    # replacement (both Student Attendance) inside the guarded context
    "approve_attendance_correction": "Student Attendance",
    # Mission 3 class operations. A command lists every guarded doctype it
    # may write; anything else is refused by the same controller seam.
    "generate_timetable": "Course Schedule",
    "postpone_session": "Course Schedule",
    "schedule_replacement_session": "Course Schedule",
    "cancel_session": "Course Schedule",
    "suspend_class": "TH Class Suspension",
    "suspend_student_membership": "TH Class Suspension",
    "resume_suspension": "TH Class Suspension",
    "join_waiting_list": "TH Class Waiting List",
    "leave_waiting_list": "TH Class Waiting List",
    "offer_waiting_list_seat": "TH Class Waiting List",
    # admission moves the waiting entry AND appends the native roster row,
    # consuming the override in the same transaction
    "admit_from_waiting_list": ("TH Class Waiting List", "Student Group",
                                "TH Capacity Approval"),
    "create_capacity_override": "TH Capacity Approval",
    "revoke_capacity_override": "TH Capacity Approval",
    "request_class_transfer": "TH Class Transfer",
    "deny_class_transfer": "TH Class Transfer",
    "cancel_class_transfer": "TH Class Transfer",
    # approval executes the move (both class rosters) and consumes a seat
    # override when the target class is full
    "approve_class_transfer": ("TH Class Transfer", "Student Group",
                               "TH Capacity Approval"),
}


def teaching_command_active(doctype):
    """Return True only inside the matching teaching command for this actor.

    A command may be bound to one doctype (the common case) or to a tuple of
    the guarded doctypes it is allowed to write; every other doctype stays
    refused, so a command cannot become a general write backdoor.
    """
    context = _CONTEXT.get()
    if not context or context[1] != frappe.session.user:
        return False
    allowed = TEACHING_COMMANDS.get(context[0])
    if isinstance(allowed, str):
        return allowed == doctype
    return bool(allowed) and doctype in allowed


def active_command_kind():
    """Return the kind name of the currently active command, or None.

    Public, read-only inspection; callers use this to vary invariants within
    a shared guard (e.g. transition_class is the only Student Group command
    that may mutate th_class_status after insert).
    """
    context = _CONTEXT.get()
    return context[0] if context and context[1] == frappe.session.user else None


FINANCE_COMMANDS = {
    "issue_tuition_fees": "Fees",
    # The installment plan submits N native Fees rows inside one guarded
    # command, so guard_fees must see the plan as the authorizing command.
    "issue_tuition_installment_plan": "Fees",
    "issue_placement_fee": "Sales Invoice",
    # the approval command posts the native credit note (a Sales Invoice
    # with is_return=1) inside the guarded context
    "approve_invoice_correction": "Sales Invoice",
    "approve_fees_correction": "Fees",
    # Issue #115: only the pay command writes a native money document
    # (Payment Entry, once a verified native mechanism exists — until
    # then it refuses before any money movement). The request/approve/
    # deny commands write the TH Tuition Refund Request control record,
    # which ProtectedRecord guards via DOCTYPES + KIND_ROLES; as a
    # draft-only record it has no cancel or post-submit-edit seam, so
    # it needs no doc_events guard (same as TH Correction Request).
    "pay_tuition_refund": "Payment Entry",
    # the close records counted cash against the ledger; it posts nothing
    "reconcile_cashier_day": "TH Cashier Day",
    # Opening migration writes the TH Opening Batch control record and
    # settles historical lines through native Journal Entries.
    "prepare_opening_batch": "TH Opening Batch",
    "approve_opening_batch": "TH Opening Batch",
    "post_opening_batch": "TH Opening Batch",
    "void_opening_batch": "TH Opening Batch",
    "pay_opening_salary": "Journal Entry",
    "collect_opening_tuition": "Journal Entry",
    "pay_opening_payable": "Journal Entry",
}

OPENING_COMMANDS = frozenset({
    "prepare_opening_batch", "approve_opening_batch", "post_opening_batch",
    "void_opening_batch", "pay_opening_salary", "collect_opening_tuition",
    "pay_opening_payable",
})


def opening_command_active():
    """True only inside an Opening Balance command for this actor."""
    context = _CONTEXT.get()
    return bool(context and context[0] in OPENING_COMMANDS and context[1] == frappe.session.user)


def finance_command_active(doctype):
    """Return True only inside the matching finance command for this actor."""
    context = _CONTEXT.get()
    return bool(context and context[1] == frappe.session.user
                and FINANCE_COMMANDS.get(context[0]) == doctype)
