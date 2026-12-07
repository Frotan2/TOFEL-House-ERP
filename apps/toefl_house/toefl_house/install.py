"""Only owned indexes and module installation; never activate operations."""
import frappe


# Canonical default skills seeded at install. Codes are stable identity; titles
# may be renamed by the Course Owner through configuration. The canonical three
# match the originally hard-coded teaching skill vocabulary so existing
# references (if any) keep their identity under the new configurable master.
DEFAULT_SKILLS = (
    ("SL", "Speaking & Listening"),
    ("WG", "Writing & Grammar"),
    ("RV", "Reading & Vocabulary"),
)


def _seed_skills():
    """Seed the three canonical TH Skill masters if they do not exist yet.

    Safe to run on every migrate: existing skill records (by unique code) are
    left untouched; this never overwrites owner configuration.
    """
    for code, title in DEFAULT_SKILLS:
        if frappe.db.exists("TH Skill", code):
            continue
        try:
            doc = frappe.get_doc({
                "doctype": "TH Skill",
                "code": code,
                "title": title,
                "status": "Active",
                "set_by": "Administrator",
                "set_on": frappe.utils.now_datetime(),
            })
            doc.flags.ignore_permissions = True
            doc.insert(ignore_permissions=True)
        except frappe.DuplicateEntryError:
            # Another migrate or parallel process may have created it concurrently.
            # BUG-INST-01: only the duplicate race is swallowed. Any other
            # failure (validation, schema, connectivity) must fail the migrate
            # loudly instead of leaving the masters missing.
            frappe.db.rollback()


def after_migrate():
    from toefl_house.academic.native_setup import ensure_fee_component_root
    ensure_fee_component_root()
    frappe.db.add_unique("TH Placement Item Revision", ["family", "revision"], "th_item_family_revision")
    frappe.db.add_unique("TH Placement Key Revision", ["item_revision", "key_version"], "th_key_item_version")
    frappe.db.add_unique("TH Placement Blueprint Revision", ["code", "revision"], "th_blueprint_code_revision")
    frappe.db.add_unique("TH Placement Policy Revision", ["code", "revision"], "th_policy_code_revision")
    frappe.db.add_unique("TH Placement Course Map Revision", ["code", "revision"], "th_course_map_code_revision")
    frappe.db.add_index("TH Placement Audit Event", ["item_revision", "creation"])
    frappe.db.add_index("TH Placement Audit Event", ["target", "creation"])
    # Opening Balance & Migration Center lookups. Additive indexes only:
    # migrations never touch posted opening batches or their journals.
    if frappe.db.exists("DocType", "TH Opening Batch"):
        frappe.db.add_index("TH Opening Batch", ["company", "status", "cutover_date"])
        frappe.db.add_index("TH Opening Batch", ["company", "cutover_date"])
    frappe.db.add_index("TH Placement Blueprint Revision", ["status", "creation"])
    frappe.db.add_index("TH Placement Policy Revision", ["status", "creation"])
    frappe.db.add_index("TH Placement Course Map Revision", ["status", "creation"])
    frappe.db.add_unique("TH Placement Case", ["subject"], "th_case_subject")
    frappe.db.add_unique("TH Placement Attempt", ["case_name", "ordinal"], "th_attempt_case_ordinal")
    frappe.db.add_unique("TH Placement Form Manifest", ["attempt"], "th_manifest_attempt")
    frappe.db.add_unique("TH Placement Exposure", ["attempt", "family", "event"], "th_exposure_attempt_family_event")
    frappe.db.add_index("TH Placement Item Revision", ["status", "skill"], "th_item_status_skill")
    frappe.db.add_index("TH Placement Exposure", ["subject"], "th_exposure_subject")
    frappe.db.add_index("TH Placement Exposure", ["family"], "th_exposure_family")
    frappe.db.add_unique("TH Placement Response", ["attempt", "occurrence", "revision"],
                         "th_response_attempt_occurrence_revision")
    frappe.db.add_index("TH Placement Response", ["attempt", "occurrence"], "th_response_attempt_occurrence")
    frappe.db.add_unique("TH Placement Score", ["attempt", "revision"], "th_score_attempt_revision")
    frappe.db.add_index("TH Placement Score", ["attempt"], "th_score_attempt")
    frappe.db.add_unique("TH Placement Decision", ["attempt", "revision"], "th_decision_attempt_revision")
    frappe.db.add_index("TH Placement Decision", ["attempt"], "th_decision_attempt")
    frappe.db.add_index("TH Admission Decision", ["student_applicant"], "th_admission_applicant")
    frappe.db.add_index("TH Admission Decision", ["placement_decision"], "th_admission_placement")
    frappe.db.add_index("TH Admission Decision", ["native_student"], "th_admission_student")
    frappe.db.add_index("TH Admission Decision", ["status"], "th_admission_status")
    # D2 teaching compensation lookups (overlap windows are command-enforced).
    frappe.db.add_index("TH Instructor Contract", ["instructor", "status"], "th_contract_instructor_status")
    frappe.db.add_index("TH Teaching Assignment", ["student_group", "skill"], "th_assignment_group_skill")
    frappe.db.add_index("TH Teaching Assignment", ["contract"], "th_assignment_contract")
    frappe.db.add_index("TH Teaching Assignment", ["instructor", "effective_start"], "th_assignment_instructor_start")
    # TH Skill lookups (config master).
    frappe.db.add_index("TH Skill", ["status"], "th_skill_status")
    # Student Group class lifecycle lookups (operational class fields). These
    # columns come from Custom Field fixtures; during install-app the
    # fixtures have not been applied yet, so adding the index there fails
    # with MySQL 1072 (hosted run 35332459813). Guard on column existence:
    # the next migrate adds the index once the Custom Fields are present.
    for column, index in (("th_class_status", "th_sg_class_status"),
                          ("th_branch", "th_sg_branch"),
                          ("th_class_start_date", "th_sg_start_date")):
        if frappe.db.has_column("Student Group", column):
            frappe.db.add_index("Student Group", [column], index)
    # Mission 3 class operations: session lifecycle and conflict lookups. The
    # Course Schedule columns come from Custom Field fixtures, so guard on
    # existence exactly like the Student Group class facts below.
    if frappe.db.has_column("Course Schedule", "th_session_status"):
        frappe.db.add_index("Course Schedule", ["student_group", "schedule_date"],
                            "th_cs_group_date")
        frappe.db.add_index("Course Schedule", ["th_session_status"], "th_cs_status")
        frappe.db.add_index("Course Schedule", ["th_replaces"], "th_cs_replaces")
    frappe.db.add_index("TH Class Waiting List", ["student_group", "status"],
                        "th_wait_group_status")
    frappe.db.add_index("TH Class Waiting List", ["student", "status"], "th_wait_student")
    frappe.db.add_index("TH Capacity Approval", ["student_group", "status"],
                        "th_approval_group_status")
    frappe.db.add_index("TH Class Suspension", ["student_group", "status"],
                        "th_suspension_group_status")
    frappe.db.add_index("TH Class Transfer", ["student", "status"], "th_transfer_student")
    frappe.db.add_index("TH Class Transfer", ["status"], "th_transfer_status")
    frappe.db.add_index("TH Academic Calendar", ["academic_year", "status"],
                        "th_calendar_year_status")
    # Branch isolation lookups on applicants (branch-scoped admission funnel).
    if frappe.db.has_column("Student Applicant", "th_branch"):
        frappe.db.add_index("Student Applicant", ["th_branch"], "th_sa_branch")
    # D2 compensation locking reads (BUG-PAY-01): the one-off existence probes
    # lock matching Additional Salary rows; the covering index keeps the lock
    # footprint to the referenced rows instead of a table scan.
    frappe.db.add_index("Additional Salary", ["ref_doctype", "ref_docname"], "th_ads_ref")
    # D3 correction framework lookups.
    frappe.db.add_index("TH Correction Policy", ["status"], "th_correction_policy_status")
    frappe.db.add_index("TH Correction Request", ["sales_invoice"], "th_correction_request_invoice")
    frappe.db.add_index("TH Correction Request", ["fees"], "th_correction_request_fees")
    frappe.db.add_index("TH Tuition Refund Request", ["fees"], "th_tuition_refund_fees")
    # Assessment results and progression: every decision and correction
    # looks up the current result of one student in one book.
    frappe.db.add_index("TH Academic Result", ["book", "student", "status"],
                        "th_result_book_student_status")
    frappe.db.add_index("TH Progression Decision", ["academic_result"],
                        "th_progression_result")
    # Cashier day closes: the duplicate-day lock reads (company, date).
    frappe.db.add_index("TH Cashier Day", ["company", "date"], "th_cashier_day_company_date")
    frappe.db.add_index("TH Cashier Day", ["date"], "th_cashier_day_date")
    _seed_skills()
    upgrade_institute_letter_head()


def after_install():
    # Initialize the native site key once at install, never race key generation in requests.
    from frappe.utils.password import get_encryption_key
    get_encryption_key()
    after_migrate()
    ensure_institute_letter_head()


LETTER_HEAD_NAME = "The TOEFL House"
# The text-only header seeded by earlier releases. Only this exact, unedited
# value is upgraded to the logo header; an Owner's own header is never changed.
SEEDED_TEXT_LETTER_HEAD = (
    '<div style="text-align:center"><strong>The TOEFL House</strong>'
    '<div dir="rtl" lang="fa-AF">خانه موفقیت</div></div>'
)


def institute_letter_head_html():
    """The official logo, embedded so print and PDF work fully offline."""
    import base64

    path = frappe.get_app_path("toefl_house", "public", "images", "toefl_house_logo_print.jpg")
    with open(path, "rb") as handle:
        logo = base64.b64encode(handle.read()).decode("ascii")
    # Height-limited only: the logo keeps its own proportions. The logo
    # already carries the English and Dari names of the institute.
    return (
        '<div style="text-align:center;border-bottom:2px solid #e40613;padding-bottom:6px">'
        '<img src="data:image/jpeg;base64,' + logo + '" alt="The TOEFL House"'
        ' style="height:72px;width:auto;max-width:100%"></div>'
    )


def upgrade_institute_letter_head():
    """Give an existing, unedited seeded header the official logo."""
    if not frappe.db.exists("Letter Head", LETTER_HEAD_NAME):
        return
    letter_head = frappe.get_doc("Letter Head", LETTER_HEAD_NAME)
    if letter_head.source != "HTML" or (letter_head.content or "") != SEEDED_TEXT_LETTER_HEAD:
        return
    letter_head.content = institute_letter_head_html()
    letter_head.save(ignore_permissions=True)


def ensure_institute_letter_head():
    """Provide the institute's logo header on a fresh installation."""
    name = LETTER_HEAD_NAME
    if frappe.db.exists("Letter Head", name):
        return
    is_default = not frappe.db.exists("Letter Head", {"is_default": 1})
    frappe.get_doc({
        "doctype": "Letter Head",
        "letter_head_name": name,
        "source": "HTML",
        "footer_source": "HTML",
        "content": institute_letter_head_html(),
        "is_default": int(is_default),
    }).insert(ignore_permissions=True)
    if is_default:
        # The packaged wkhtmltopdf renders inline letterheads but cannot
        # render the separate repeating header produced by this setting.
        frappe.db.set_single_value("Print Settings", "repeat_header_footer", 0)
        # The bundled PDF fonts do not cover the standard Afghani symbol.
        # Keep the currency itself and use its readable ISO code as the symbol.
        if frappe.db.get_value("Currency", "AFN", "symbol") == "\u060b":
            currency = frappe.get_doc("Currency", "AFN")
            currency.symbol = "AFN"
            currency.save(ignore_permissions=True)
