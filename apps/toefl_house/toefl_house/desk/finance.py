"""Finance Manager desk: today's money facts and the receivable work list.

Read-only over the native money authorities (Fees, Sales Invoice, Payment
Entry) plus the owned correction queue. Native ERPNext stays the only money
authority: this projection computes no ledger, no balance and no policy. The
charged / paid / outstanding distinction is the native numbers themselves, and
refund/cancel states come only from native docstatus and Sales Invoice status.
Sections are specified in docs/ROLE-DESKS.md.
"""
import frappe
from frappe.utils import today

from toefl_house.configuration import rules as foundation
from toefl_house.desk import (
    BOUNCE_WINDOW,
    DESKS,
    FINANCE_REPORTS,
    LIMIT_QUEUES,
    LIMIT_TODAY,
    count_or_unknown,
    guided_action,
    native_report_links,
    issuable_plans,
    plan_with_components,
    project_count,
    project_rows,
    report_section,
    require_desk_audience,
    scope_filters,
    section,
)

from toefl_house.finance import cashier as cashier_money
from toefl_house.finance.executive_reporting import executive_cash_facts
from toefl_house.finance import taxes as tax_configuration
from toefl_house.finance import shamsi as solar_calendar
from toefl_house.desk.collections import finance_sections
from toefl_house.desk.opening import finance_sections as opening_sections
from toefl_house.desk.expenses import finance_sections as expense_sections
from toefl_house.desk.tuition_refunds import refund_sections

SLUG = "th-finance-desk"

FEES = "Fees"
INVOICE = "Sales Invoice"
PAYMENT = "Payment Entry"
CORRECTION = "TH Correction Request"
POLICY = "TH Correction Policy"
ENROLLMENT = "Program Enrollment"
FEE_STRUCTURE = "Fee Structure"
FEE_ROW = "Fee Component"
ASSIGNMENT = "TH Teaching Assignment"
PLAN_FIELDS = ["name", "program", "academic_year", "company", "docstatus"]
POLICY_FIELDS = ["name", "approver_role", "correction_window_days",
                 "effective_from", "reason", "set_by", "set_on",
                 "superseded_on", "status", "synthetic"]
AUDIT = "TH Placement Audit Event"
POLICY_STREAM = "TH Correction Policy"
VALIDATE_ACTION = "validate_correction_policy"
CONFIGURE_ENDPOINT = "toefl_house.finance.corrections.configure_correction_policy"
VALIDATE_ENDPOINT = "toefl_house.finance.corrections.validate_correction_policy"
STATUS_ENDPOINT = "toefl_house.finance.corrections.set_correction_policy_status"
ASSIGNMENT_FIELDS = ["name", "student_group", "skill", "instructor", "contract",
                     "course_schedule", "effective_start", "effective_end"]
CONTRACT = "TH Instructor Contract"
INSTRUCTOR = "Instructor"
# Identity and window only: no rate, term or amount leaves the desk
# (D12 read containment — the same rule as the assignments section).
CONTRACT_FIELDS = ["name", "instructor", "employee", "compensation_model",
                   "effective_start", "effective_end"]
INSTRUCTOR_FIELDS = ["name", "instructor_name", "employee", "status"]
CREATE_CONTRACT_ENDPOINT = ("toefl_house.teaching.compensation."
                            "create_teaching_contract")
REVISE_CONTRACT_ENDPOINT = ("toefl_house.teaching.compensation."
                            "revise_teaching_contract")
CALCULATE_COMPENSATION_ENDPOINT = ("toefl_house.teaching.compensation."
                                   "calculate_teaching_compensation")
CONTRACT_STAGE_DEFINITION = ("One instructor's active compensation terms; "
                             "a revision supersedes, never rewrites.")
PLAN_ROW_FIELDS = ["name", "parent", "parenttype", "fees_category", "amount", "idx"]
CASHIER_DAY = "TH Cashier Day"
CASHIER_DAY_FIELDS = ["name", "date", "company", "cashier", "total_expected",
                      "total_counted", "total_variance", "reconciled_on",
                      "docstatus"]
RECONCILE_ENDPOINT = "toefl_house.finance.cashier.reconcile_cashier_day"
PLAN_ENDPOINT = "toefl_house.finance.installments.issue_tuition_installment_plan"


def _money_state(row):
    """Fact rows for money documents. Never a projection-local enum."""
    if row.get("docstatus") == 2:
        return "Cancelled"
    outstanding = float(row.get("outstanding_amount") or 0)
    if outstanding <= 0:
        return "Settled"
    if row.get("status") in ("Overdue",) or (
            row.get("due_date") and str(row["due_date"]) < today() and row.get("docstatus") == 1):
        return "Overdue"
    return "Outstanding"


def _invoice_display_state(row):
    """Native Sales Invoice status wins; the fact layer only adds docstatus."""
    if row.get("docstatus") == 2:
        return "Cancelled"
    status = row.get("status") or ""
    if status:
        return status
    return _money_state(row)


def _correction_items(rows, policies=()):
    roles_by_policy = {row.get("name"): row.get("approver_role")
                       for row in (policies or [])}
    fallback_role = None
    fallback_known = False
    items = []
    for row in rows:
        pending = row["status"] == "Requested"
        is_fees = bool(row.get("fees"))
        target = row.get("fees") or row.get("sales_invoice") or ""
        # Each request carries the approver role of the version it pinned;
        # rows that predate versioned policy fall back to the active one.
        approver_role = roles_by_policy.get(row.get("correction_policy") or "")
        if not approver_role and not fallback_known:
            fallback_role = _active_policy_role()
            fallback_known = True
        if not approver_role:
            approver_role = fallback_role
        item = {
            "id": row["name"],
            "person": target,
            "detail": row.get("reason") or "",
            "status": row["status"],
            "stage": "Correction " + str(row["status"] or "").lower(),
            "stage_definition": "Fees correction request." if is_fees else "Invoice correction request from the correction framework.",
            "next": "Approve or deny the request." if pending else "No action; the request is decided.",
            "next_role": (approver_role or "Finance Officer") if pending else None,
            "waiting_since": row.get("modified"),
        }
        if pending and approver_role:
            endpoint = ("toefl_house.finance.corrections.approve_fees_correction"
                        if is_fees else "toefl_house.finance.corrections.approve_invoice_correction")
            item["action"] = guided_action(approver_role, endpoint,
                                           "Approve correction", {"request": row["name"]})
            deny = guided_action(approver_role,
                                 "toefl_house.finance.corrections.deny_fees_correction" if is_fees
                                 else "toefl_house.finance.corrections.deny_invoice_correction",
                                 "Deny correction", {"request": row["name"]})
            item["actions"] = [deny] if deny else []
        elif pending:
            # No active policy: the command would deny every approval. Say so
            # instead of showing a button that can only fail.
            item["next"] = "No active correction policy is configured, so this request cannot be approved. A Finance Officer must configure the policy first."
            item["next_role"] = "Finance Officer"
        items.append(item)
    return items


def _active_policy_role():
    rows = project_rows("finance", POLICY,
                        ["name", "approver_role", "correction_window_days", "status"],
                        filters={"status": "Active"}, order_by="modified desc", limit=1)
    return rows[0]["approver_role"] if rows else None


def _current_validation(snapshot):
    """Whether a validation event commits to this exact version snapshot.

    Matched by count, never projected: the hash stays in the filter, so no
    hash field ever enters a desk projection (read-boundary discipline).
    """
    return project_count("finance", AUDIT, filters={
        "target": POLICY_STREAM, "action": VALIDATE_ACTION,
        "after_hash": snapshot,
    }) > 0


def _policy_sections(policies, day):
    """Correction-policy configuration: readiness facts + version queue.

    Readiness is COMPUTED from the version rows on every load - never
    stored, never toggled. Each version item states its own terms and
    state; the latest item carries the single next recommended action.
    """
    try:
        rows = [dict(row) for row in (policies or [])]
        snapshot = foundation.snapshot_digest(rows)
        evidence = ([{"after_hash": snapshot}]
                    if rows and _current_validation(snapshot)
                    else [])
        latest = foundation.latest_version(rows)
        status = latest.get("status") if latest else "Active"
        readiness = foundation.compute_readiness(
            status=status, versions=rows, validations=evidence,
            today=day, what="correction policy")
        fault = ""
    except ValueError as exc:
        # Ambiguous history is an integrity fault: surfaced, never
        # hidden, and never rendered as a readiness state.
        rows, readiness, fault = [], "", str(exc)
    if fault:
        facts = [{
            "label": "Policy readiness",
            "definition": "The version history contradicts itself, so no "
                          "readiness state can be computed.",
            "value": "Integrity fault", "owner": "Finance Officer",
        }]
        items = [{
            "id": "fault",
            "person": "Configuration integrity fault",
            "detail": fault,
            "status": "Integrity fault",
            "stage": "Correction policy",
            "stage_definition": ("The version history contradicts itself, "
                                 "so no readiness state can be computed."),
            "next": ("Ask the administrator to repair the version history; "
                     "new requests fail closed until then."),
            "next_role": "Finance Officer",
            "waiting_since": None,
        }]
        return facts, items
    governing = foundation.resolve_governing(rows, day) if rows else None
    facts = [{
        "label": "Policy readiness",
        "definition": ("Computed configuration readiness of the correction "
                       "policy versions. Production readiness is separate "
                       "and is never decided here."),
        "value": readiness.capitalize(), "owner": "Finance Officer",
    }]
    if governing:
        facts.append({
            "label": "Governing version",
            "definition": ("The policy version governing new correction "
                           "requests."),
            "value": (f"Effective {governing.get('effective_from')}; "
                      f"approver {governing.get('approver_role')}; "
                      f"window {governing.get('correction_window_days')} days"),
            "owner": "Finance Officer",
        })
    elif rows:
        facts.append({
            "label": "Governing version",
            "definition": ("The policy version governing new correction "
                           "requests."),
            "value": ("Nothing effective yet; the latest version is "
                      "scheduled for the future"),
            "owner": "Finance Officer",
        })
    else:
        facts.append({
            "label": "Governing version",
            "definition": ("The policy version governing new correction "
                           "requests."),
            "value": "No versions recorded yet",
            "owner": "Finance Officer",
        })
    ordered = foundation.normalize_versions(rows)
    latest_name = latest.get("name") if latest else None
    items = []
    for row in ordered:
        state = foundation.version_state(row, day)
        detail = (f"Approver {row.get('approver_role')}; window "
                  f"{row.get('correction_window_days')} days; {state}")
        is_latest = row.get("name") == latest_name
        if is_latest:
            detail += f"; policy readiness {readiness}"
            next_text, action = _latest_policy_next(
                row, readiness, ordered, day)
        elif state == "scheduled":
            next_text, action = (
                f"Takes effect {row.get('effective_from')}.", None)
        else:
            next_text, action = (
                "No action; superseded by a newer version.", None)
        item = {
            "id": row.get("name"),
            "person": f"Effective {row.get('effective_from')}",
            "detail": detail,
            "status": (row.get("status") or state).capitalize()
            if is_latest else state.capitalize(),
            "stage": "Correction policy",
            "stage_definition": ("One effective-dated correction policy "
                                 "version. Older versions are closed, never "
                                 "rewritten."),
            "next": next_text,
            "next_role": "Finance Officer",
            "waiting_since": row.get("set_on"),
        }
        if action:
            item["action"] = action
        items.append(item)
    return facts, items


def _latest_policy_next(row, readiness, ordered, day):
    """The single next recommended step for the latest version."""
    if readiness == "retired":
        return ("The policy is retired and governs nothing; reactivate it "
                "to allow new requests.",
                guided_action(
                    "Finance Officer", STATUS_ENDPOINT,
                    "Reactivate policy", {"status": "Active"}))
    if readiness == "configured":
        return ("Versions exist but no validation covers the current set; "
                "validate the policy.",
                guided_action(
                    "Finance Officer", VALIDATE_ENDPOINT,
                    "Validate policy", {}))
    if readiness == "validated":
        first = str(row.get("effective_from") or "")
        return (f"The policy is validated and takes effect {first}.",
                guided_action(
                    "Finance Officer", CONFIGURE_ENDPOINT,
                    "Record new version", {}))
    if readiness == "effective":
        governing = foundation.resolve_governing(ordered, day)
        since = (governing.get("effective_from")
                 if governing else row.get("effective_from"))
        return (f"The policy governs since {since}. Record a new version "
                "to change future terms.",
                guided_action(
                    "Finance Officer", CONFIGURE_ENDPOINT,
                    "Record new version", {}))
    return ("Record the first version; the policy governs nothing until "
            "then.",
            guided_action(
                "Finance Officer", CONFIGURE_ENDPOINT,
                "Record new version", {}))


def _compensation_items(contracts, instructors):
    """The compensation readiness queue (P1-6 operational readiness).

    The three guarded compensation commands are Finance Officer commands, but
    a viewer without the acting role must still be able to SEE what is
    waiting and who acts next. This section projects the readiness facts and
    — only when the viewer also holds the acting role — embeds the guided
    action (server decides, client renders):

    - one row per ACTIVE teaching contract (identity + window only), offering
      the revise command;
    - one row per active instructor who has a payroll employee but no active
      contract, offering the create command (the employee is prefilled from
      the native Instructor.employee link so the dialog opens ready);
    - one row per active instructor with NO payroll employee link, failing
      closed (a contract cannot be recorded until the HR record is complete);
    - a recurring payroll-period row offering the calculation command, present
      while at least one active contract exists.

    No rate, term, amount or statutory figure is projected — the desk never
    calculates pay (D12); it only points at the guarded command that does.
    """
    display = {row["name"]: (row.get("instructor_name") or row["name"])
               for row in instructors}
    contracted = {row.get("instructor") for row in contracts}
    items = []
    for row in contracts:
        window = "from " + str(row.get("effective_start"))
        if row.get("effective_end"):
            window += " to " + str(row.get("effective_end"))
        item = {
            "id": row["name"],
            "person": display.get(row.get("instructor")) or row.get("instructor") or "",
            "detail": "{}; effective {}".format(
                row.get("compensation_model") or "Teaching contract", window),
            "status": "Active contract",
            "stage": "Teaching contract",
            "stage_definition": CONTRACT_STAGE_DEFINITION,
            "next": "Revise the contract when the terms change; the revision "
                    "supersedes and never rewrites.",
            "next_role": "Finance Officer",
            "waiting_since": row.get("effective_start"),
        }
        action = guided_action("Finance Officer", REVISE_CONTRACT_ENDPOINT,
                               "Revise teaching contract", {"contract": row["name"]})
        if action:
            item["action"] = action
        items.append(item)
    for row in instructors:
        if row.get("employee") and row["name"] not in contracted:
            item = {
                "id": row["name"],
                "person": display.get(row["name"]),
                "detail": "Payroll employee " + str(row.get("employee")),
                "status": "No active contract",
                "stage": "Teaching contract",
                "stage_definition": CONTRACT_STAGE_DEFINITION,
                "next": "Record the teaching contract before this instructor's "
                        "work is compensated.",
                "next_role": "Finance Officer",
                "waiting_since": None,
            }
            action = guided_action(
                "Finance Officer", CREATE_CONTRACT_ENDPOINT,
                "Record teaching contract",
                {"instructor": row["name"], "employee": row.get("employee")})
            if action:
                item["action"] = action
            items.append(item)
        elif not row.get("employee"):
            items.append({
                "id": row["name"],
                "person": display.get(row["name"]),
                "detail": "No payroll employee linked",
                "status": "No payroll record",
                "stage": "Teaching contract",
                "stage_definition": CONTRACT_STAGE_DEFINITION,
                "next": "Link the payroll employee on this instructor's HR "
                        "record first; a contract needs it to pay the right "
                        "person.",
                "next_role": "Course Owner",
                "waiting_since": None,
            })
    if contracts:
        items.append({
            "id": "payroll-period",
            "person": "Payroll period",
            "detail": "Calculate auditable native Additional Salary drafts for eligible "
                      "teaching facts. These are not submitted wages or payments.",
            "status": "Periodic",
            "stage": "Compensation period",
            "stage_definition": ("Calculation prepares native Additional Salary drafts. "
                                 "Authorized payroll staff must review and submit "
                                 "them before HRMS Salary Slip; fixed-salary "
                                 "instructors stay on native Salary Structure."),
            "next": "Calculate when the period closes. Authorized payroll staff must "
                    "review and submit the Additional Salary drafts, then process "
                    "Salary Slip under normal HRMS approvals.",
            "next_role": "Finance Officer",
            "waiting_since": None,
        })
        action = guided_action(
            "Finance Officer", CALCULATE_COMPENSATION_ENDPOINT,
            "Calculate compensation",
            {"period_start": "", "period_end": "", "company": "",
             "salary_component": "", "deduction_component": ""})
        if action:
            items[-1]["action"] = action
    return items


def _billing_documents_by_enrollment(rows):
    """Distinguish posted receivables from drafts blocking a new issue.

    A draft Fees record is not an issued invoice or a collectible debt.
    Yet the guarded issuance command refuses a duplicate while any live
    draft exists, so Finance must surface it as an explicit blocker.
    """
    issued = set()
    drafts = {}
    for row in rows:
        enrollment = row.get("program_enrollment")
        if not enrollment:
            continue
        if int(row.get("docstatus") or 0) == 1:
            issued.add(enrollment)
        elif int(row.get("docstatus") or 0) == 0:
            drafts.setdefault(enrollment, []).append(row.get("name") or "unnamed draft")
    return issued, drafts


def _billing_blocker(enrollment, drafts, read_complete, has_issued=False):
    """Return a truthful finance exception rather than a non-working Issue action."""
    if not read_complete:
        return ("Billing status needs review",
                "The native tuition bill read is incomplete. Finance Manager "
                "must verify the enrollment's complete Fees history before issuing.",
                "Finance Manager")
    existing = drafts.get(enrollment, [])
    if existing:
        return ("Draft fee needs review",
                "An unsubmitted tuition draft already exists ("
                + ", ".join(existing[:3])
                + "). This draft is NOT a collectible bill."
                + (" A separate submitted tuition bill also exists; do not "
                   "charge again." if has_issued else
                   " A new bill would be rejected by duplicate protection.")
                + " Finance Manager "
                  "must resolve the draft through an authorized workflow "
                  "before any payment or re-issuance.",
                "Finance Manager")
    return None


@frappe.whitelist(methods=["GET", "POST"])
def work():
    """Finance desk payload: today, outstanding, awaiting billing, corrections."""
    require_desk_audience(SLUG)
    day = today()

    payments = project_rows("finance", PAYMENT,
                            ["name", "payment_type", "party_type", "party", "paid_amount",
                             "received_amount", "paid_from_account_currency", "company",
                             "posting_date", "docstatus"],
                            filters={"docstatus": 1, "payment_type": "Receive",
                                     "posting_date": day},
                            order_by="posting_date desc, name desc", limit=LIMIT_TODAY)
    invoices_today = project_rows("finance", INVOICE,
                                  ["name", "customer", "customer_name", "th_placement_case",
                                   "posting_date", "due_date", "grand_total", "outstanding_amount",
                                   "currency", "company", "status", "is_return", "docstatus"],
                                  filters={"docstatus": 1, "posting_date": day},
                                  order_by="posting_date desc, name desc", limit=LIMIT_TODAY)
    fees_today = project_rows("finance", FEES,
                              ["name", "student", "student_name", "program",
                               "program_enrollment", "academic_year", "posting_date",
                               "due_date", "grand_total", "outstanding_amount", "currency",
                               "company", "docstatus"],
                              filters={"docstatus": 1, "posting_date": day},
                              order_by="posting_date desc, name desc", limit=LIMIT_TODAY)

    outstanding_invoices = project_rows("finance", INVOICE,
                                        ["name", "customer", "customer_name", "th_placement_case",
                                         "posting_date", "due_date", "grand_total",
                                         "outstanding_amount", "currency", "company", "status",
                                         "is_return", "docstatus"],
                                        filters={"docstatus": 1,
                                                 "outstanding_amount": (">", 0)},
                                        order_by="due_date asc, name asc", limit=LIMIT_QUEUES)
    outstanding_fees = project_rows("finance", FEES,
                                    ["name", "student", "student_name", "program",
                                     "program_enrollment", "academic_year", "posting_date",
                                     "due_date", "grand_total", "outstanding_amount", "currency",
                                     "company", "docstatus"],
                                    filters={"docstatus": 1,
                                             "outstanding_amount": (">", 0)},
                                    order_by="due_date asc, name asc", limit=LIMIT_QUEUES)

    corrections = project_rows("finance", CORRECTION,
                               ["name", "sales_invoice", "fees", "correction_policy",
                                "reason", "requested_amount",
                                "status", "approved_by", "credit_note", "modified"],
                               filters={"status": ("in", ["Requested", "Approved", "Denied", "Posted"])},
                               order_by="modified desc", limit=LIMIT_QUEUES)

    policies = project_rows("finance", POLICY, POLICY_FIELDS,
                            order_by="effective_from asc", limit=LIMIT_QUEUES)
    policy_facts, version_items = _policy_sections(policies, day)

    # Awaiting billing: submitted enrollments with no posted Fees and any
    # unresolved native draft conflict, including a draft beside a posted bill.
    enrollments = project_rows("finance", ENROLLMENT,
                               ["name", "student", "student_name", "program", "academic_year",
                                "enrollment_date", "docstatus"],
                               filters={"docstatus": 1},
                               order_by="enrollment_date asc", limit=BOUNCE_WINDOW)
    fee_rows = []
    if enrollments:
        fee_rows = project_rows(
            "finance", FEES, ["name", "program_enrollment", "docstatus"],
            filters={"program_enrollment": ("in", [row["name"] for row in enrollments]),
                     "docstatus": ("!=", 2)},
            order_by="name asc", limit=BOUNCE_WINDOW)
    billed, drafts = _billing_documents_by_enrollment(fee_rows)
    # Neither a capped enrollment list nor a capped fee list is proof that
    # every native receivable was included. Stop issuing and show a visible
    # exception rather than silently omitting the unexamined second page.
    enrollment_read_complete = len(enrollments) < BOUNCE_WINDOW
    fee_read_complete = len(fee_rows) < BOUNCE_WINDOW
    billing_read_complete = enrollment_read_complete and fee_read_complete
    awaiting_billing = [row for row in enrollments
                        if row["name"] not in billed or row["name"] in drafts]

    assignments = project_rows("finance", ASSIGNMENT, ASSIGNMENT_FIELDS,
                               order_by="effective_start asc", limit=LIMIT_QUEUES)
    contracts = project_rows("finance", CONTRACT, CONTRACT_FIELDS,
                             filters={"status": "Active"},
                             order_by="effective_start desc, name desc",
                             limit=LIMIT_QUEUES)
    instructors = project_rows("finance", INSTRUCTOR, INSTRUCTOR_FIELDS,
                               filters={"status": "Active"},
                               order_by="name asc", limit=LIMIT_QUEUES)

    # Owner installment terms for the billing prefill (read once per load).
    from toefl_house.finance import policies as billing_policy
    installment_terms = billing_policy.governing_billing_terms()

    if ((installment_terms or {}).get("installment_cadence") == "Solar Hijri Month"
            and int(installment_terms.get("installments_allowed") or 0)):
        grace = int(installment_terms.get("payment_grace_days") or 0)
        # The contracted day is the Owner's value (1 unless another day such
        # as the 25th is set). Proposing the month's first day under a 25th
        # policy would offer an action the command must refuse.
        due_day = int(installment_terms.get("installment_due_day") or 1)
        first_solar_due = solar_calendar.monthly_due_dates(
            solar_calendar.month_key(day), 1, grace, due_day)[0].isoformat()
        day_label = ("first of each month" if due_day == 1
                     else f"day {due_day} of each month")
        installment_message = (
            f"Solar Hijri monthly, {day_label} + {grace} grace days; "
            f"up to {int(installment_terms.get('max_installments') or 0)} charges")
    else:
        first_solar_due = None
        installment_message = (
            f"Allowed, up to {int(installment_terms.get('max_installments') or 0)}"
            f" every {int(installment_terms.get('installment_interval_days') or 0)} days"
            if installment_terms and int(installment_terms.get("installments_allowed") or 0)
            else "Not enabled")

    money_facts = [
        {"label": "Collected today",
         "definition": "Money received today from posted payment records, summed per receiving currency.",
         "value": _summarize(payments, "paid_amount",
                              currency_key="paid_from_account_currency"),
         "owner": None},
        {"label": "Invoiced today",
         "definition": "Amounts billed today across invoices and tuition fees, summed per currency.",
         "value": _summarize(invoices_today + fees_today, "grand_total"),
         "owner": None},
        {"label": "Outstanding invoices",
         "definition": "Invoices posted and still owing money.",
         "value": count_or_unknown(
             "finance", INVOICE,
             {"docstatus": 1, "outstanding_amount": (">", 0)},
             preview=outstanding_invoices), "owner": "Finance Officer"},
        {"label": "Outstanding tuition fees",
         "definition": "Issued tuition fees still owing money.",
         "value": count_or_unknown(
             "finance", FEES,
             {"docstatus": 1, "outstanding_amount": (">", 0)},
             preview=outstanding_fees), "owner": "Finance Officer"},
        {"label": "Corrections pending",
         "definition": "Correction requests (invoice or tuition fee) in Requested status.",
         "value": count_or_unknown(
             "finance", CORRECTION, {"status": "Requested"},
             preview=[row for row in corrections
                      if row["status"] == "Requested"]),
         "owner": "Finance Officer"},
        {"label": "Enrollments awaiting billing",
         "definition": "Confirmed enrollments that no issued bill covers; cancelled bills do not count. "
                        "Unavailable when the scoped billing register exceeds the bounded read.",
         "value": len(awaiting_billing) if billing_read_complete else "—",
         "owner": "Finance Officer"},
        {"label": "Installments",
         "definition": ("The governing billing policy's installment terms. The "
                        "Course Owner decides whether a configured price may be "
                        "split and how far apart the due dates fall."),
         "value": installment_message,
         "owner": "Course Owner"},
        {"label": "Teaching assignments on file",
         "definition": "Instructor skill assignments. The contract determines one-off or monthly earnings in native payroll; this desk does not calculate pay.",
         "value": count_or_unknown("finance", ASSIGNMENT, preview=assignments),
         "owner": "Finance Officer"},
    ]

    def money_item(row, kind):
        state = _invoice_display_state(row) if kind == "Sales Invoice" else _money_state(row)
        # An ISO due date is preserved as the native bookkeeping date;
        # the Afghan Solar Hijri month is a read-only human label, never
        # an alternative mutable invoice date or a second receivable.
        due_iso = str(row.get("due_date") or "")
        try:
            due_label = solar_calendar.solar_month_label(
                solar_calendar.month_key(due_iso)) if due_iso else ""
        except ValueError:
            due_label = ""
        return {
            "id": row["name"],
            "person": row.get("customer_name") or row.get("customer")
            or row.get("student_name") or row.get("student") or "",
            "detail": row.get("program") or row.get("th_placement_case") or "",
            "status": state,
            # U5: staff read "Invoice"/"Tuition fee", not the doctype name.
            "stage": {"Sales Invoice": "Invoice", "Fees": "Tuition fee"}.get(kind, kind),
            "stage_definition": (
                "Charged {grand} {currency}; outstanding {outstanding} {currency}. "
                "Solar Hijri due month: {period}. "
                "Amounts are read straight from the posted document; this is "
                "a CURRENT balance, not a historical month-end GL report.").format(
                    grand=row.get("grand_total") or 0, currency=row.get("currency") or "",
                    outstanding=row.get("outstanding_amount") or 0,
                    period=due_label or "Not recorded"),
            "next": ("Record the payment against this document in the finance workspace. "
                     "This desk does not collect money itself.")
            if state in ("Outstanding", "Overdue", "Unpaid")
            else "No action.",
            "next_role": "Finance Officer" if state in ("Outstanding", "Overdue", "Unpaid") else None,
            "waiting_since": row.get("due_date") or row.get("posting_date"),
            "amount": row.get("grand_total") or 0,
            "currency": row.get("currency") or "",
            # A bill issued in error is reversed through the correction
            # framework (full amount, inside the policy window, approved by
            # a different person). The command enforces every rule.
            "actions": [extra for extra in (
                guided_action("Finance Officer",
                              "toefl_house.finance.corrections.request_fees_correction"
                              if kind == "Fees" else
                              "toefl_house.finance.corrections.request_invoice_correction",
                              "Request correction",
                              {("fees" if kind == "Fees" else "sales_invoice"): row["name"],
                               "requested_amount": row.get("grand_total") or 0}),
            ) if extra] if state in ("Outstanding", "Overdue", "Unpaid") else [],
        }

    payment_items = [{
        "id": row["name"],
        "person": row.get("party") or "",
        "detail": row.get("company") or "",
        "status": "Received",
        "stage": "Payment today",
        "stage_definition": "A payment received, posted today.",
        "next": "No action.",
        "next_role": None,
        "waiting_since": row.get("posting_date"),
        "amount": row.get("paid_amount") or row.get("received_amount") or 0,
        "currency": row.get("paid_from_account_currency") or "",
    } for row in payments]

    # §18: resolve the Owner's configured fee plan (Academic Control Plane)
    # into the billing prefill. One source of truth: the plan is the native
    # Fee Structure for (program, academic year); the Officer never types a
    # structure name, and a missing/incomplete plan names its owner.
    plans = project_rows("finance", FEE_STRUCTURE, PLAN_FIELDS,
                         order_by="name asc", limit=LIMIT_QUEUES)
    plan_rows = project_rows("finance", FEE_ROW, PLAN_ROW_FIELDS,
                             filters={"parenttype": FEE_STRUCTURE},
                             order_by="idx asc", limit=LIMIT_QUEUES * 4)
    rows_by_plan = {}
    for plan_row in plan_rows:
        rows_by_plan.setdefault(plan_row.get("parent"), []).append(plan_row)
    plans_by_key = {}
    for plan in plans:
        plans_by_key.setdefault(
            (plan.get("program"), plan.get("academic_year") or ""), []).append(plan)

    def installment_next(plan, row):
        """The installment-plan action, or None when the owner has not enabled it.

        The schedule length and interval are the owner's policy terms: the
        prefill offers a split only inside them, and the command re-judges
        every term on the server anyway.
        """
        if not installment_terms or not int(installment_terms.get("installments_allowed") or 0):
            return None
        maximum = int(installment_terms.get("max_installments") or 1)
        if maximum < 2:
            return None
        return guided_action(
            "Finance Officer", PLAN_ENDPOINT,
            "Issue installment plan",
            {"program_enrollment": row["name"],
             "fee_structure": plan["name"],
             "posting_date": day,
             # For an approved Shamsi cadence the *contractual* date is
             # 1st of the present Afghan month + configured grace, even
             # when a student joins after that date. The server permits
             # current-month arrears only; it never backdates the GL.
             "first_due_date": first_solar_due or day,
             # Propose a two-month plan for the common short semester,
             # not the maximum invoice count. Finance explicitly
             # changes this field for Owner-configured longer courses.
             "installments": min(2, maximum)})

    def billing_guidance(row):
        """Resolve the plan for one unbilled enrollment into next/action.

        U9: the promise matches the command — a plan counts when it is not
        cancelled and carries components, submitted or draft alike. Editing
        stays the Draft-only Owner control; issuance does not care.
        """
        usable = issuable_plans(plans_by_key, row.get("program"),
                                row.get("academic_year"))
        complete = plan_with_components(usable, rows_by_plan)
        if len(complete) == 1:
            plan = complete[0]
            split = installment_next(plan, row)
            if split:
                return ("Split the configured plan into the owner-authorized "
                        "installment schedule, or bill it in one payment.",
                        "Finance Officer", split)
            return ("Issue the tuition fees from the configured plan for this "
                    "level and academic year.", "Finance Officer",
                    guided_action(
                        "Finance Officer", "toefl_house.finance.issue_tuition_fees",
                        "Issue tuition fees",
                        {"program_enrollment": row["name"],
                         "fee_structure": plan["name"],
                         "posting_date": day, "due_date": ""}))
        if complete:
            return ("More than one complete fee plan exists for this level and "
                    "year; billing stays paused until exactly one is kept.",
                    "Finance Officer", None)
        if usable:
            return ("The fee plan for this level and year has no components yet; "
                    "the Course Owner completes it in Academic Setup before this "
                    "enrollment can be billed.", "Course Owner", None)
        return ("No fee plan is configured for this level and academic year "
                "yet; the Course Owner defines fee plans in Academic Setup.",
                "Course Owner", None)

    billing_items = []
    for row in awaiting_billing[:LIMIT_QUEUES]:
        blocker = _billing_blocker(
            row["name"], drafts, billing_read_complete, row["name"] in billed)
        if blocker:
            billing_status, next_text, next_role = blocker
            action = None
        else:
            next_text, next_role, action = billing_guidance(row)
            billing_status = "Unbilled"
        item = {
            "id": row["name"],
            "person": row.get("student_name") or row.get("student") or "",
            "detail": " · ".join(part for part in (row.get("program"), row.get("academic_year")) if part),
            "status": billing_status,
            "stage": "Awaiting billing",
            "stage_definition": (
                "The scoped tuition register is incomplete; do not infer an unbilled state."
                if not billing_read_complete else
                "An unsubmitted tuition draft is not a collectible receivable. "
                "Review any separate submitted bills before accepting payment."
                if billing_status == "Draft fee needs review" else
                "Confirmed enrollment with no issued or draft tuition bill in "
                "the complete scoped register."),
            "next": next_text,
            "next_role": next_role,
            "waiting_since": row.get("enrollment_date"),
        }
        if action:
            item["action"] = action
        billing_items.append(item)

    if not billing_read_complete:
        missing = (
            ("Enrollment" if not enrollment_read_complete else "") +
            (" and " if not enrollment_read_complete and not fee_read_complete else "") +
            ("tuition bill" if not fee_read_complete else "")
        )
        billing_items = [{
            "id": "BILLING-REGISTER-REVIEW",
            "person": "Finance register",
            "status": "Billing status needs review",
            "stage": "Incomplete billing register",
            "stage_definition": (
                "The authorized read reached its safety limit; some native "
                "records have not been examined. A missing row is not proof "
                "that an enrollment has been billed."),
            "next": (missing + " records exceed the bounded desk preview. "
                     "Finance Manager must verify the complete native register "
                     "before issuing tuition from this desk."),
            "next_role": "Finance Manager",
        }] + billing_items
        billing_items = billing_items[:LIMIT_QUEUES]
    assignment_items = [{
        "id": row["name"],
        "person": row.get("instructor") or "",
        "detail": " · ".join(part for part in (row.get("student_group"), row.get("skill")) if part),
        "status": row.get("effective_end") or "open",
        "stage": "Teaching assignment",
        "stage_definition": ("An instructor skill assignment. The contract determines "
                             "one-off or Solar Hijri monthly earnings through native payroll."),
        "next": "Run payroll for this period in HR Payroll. This screen does not calculate pay.",
        "next_role": "Finance Officer",
        "waiting_since": row.get("effective_start"),
    } for row in assignments]

    # Every link must pass both the finance acting-role gate AND the native
    # DocType permission check. Accounts User cannot normally read Bin or
    # create Stock Entry; hiding those shortcuts avoids dead-end access errors
    # without granting stock-management rights to the cashier.
    user = frappe.session.user
    roles = set(frappe.get_roles(user))
    book_shop = []
    if {"Finance Manager", "Finance Officer", "Accounts User"}.issubset(roles):
        native_links = (
            ("Book items", "Item", "read"),
            ("Configure book prices", "Item Price", "create"),
            ("Warehouse stock", "Bin", "read"),
            ("Receive book stock", "Stock Entry", "create"),
            ("Book purchases", "Purchase Receipt", "create"),
            ("Sell books / sales invoices", "Sales Invoice", "create"),
            ("Record a customer payment", "Payment Entry", "create"),
            ("Book stock movements", "Stock Ledger Entry", "read"),
            ("Count and correct book stock", "Stock Reconciliation", "create"),
        )
        links = [
            {"title": title, "slug": "List/" + doctype}
            for title, doctype, action in native_links
            if frappe.has_permission(doctype, action, user=user)
            and frappe.has_permission(doctype, "read", user=user)
        ]
        if links:
            book_shop = [section(
                "book-shop", "Book sales and stock", "links", items=links,
                empty_title="No book-shop shortcuts",
                empty_body="Book sales start once the Books item group and its stock are set up.",
            )]

    payroll_reports = []
    if (not scope_filters("finance").get("branch")
            and all(frappe.has_permission(doctype, "read", user=user)
                    for doctype in ("GL Entry", "Payroll Entry", "Company", "Account", "Employee"))):
        payroll_links = native_report_links((
            ("Employee payroll balance and settlement proposal",
             "TH Employee Payroll Balance", "GL Entry"),
        ))
        if frappe.has_permission("Journal Entry", "read", user=user):
            payroll_links.extend(native_report_links((
                ("Posted payroll settlement voucher", "TH Payroll Settlement Voucher", "GL Entry"),
            )))
        if payroll_links:
            payroll_reports = [section(
                "employee-payroll-report", "Employee payroll account", "links",
                items=payroll_links,
                empty_title="Payroll report not available",
                empty_body="Native payroll and ledger permissions are required.",
            )]

    management_links = native_report_links((
        ("Financial position", "Balance Sheet", "GL Entry"),
        ("Trial balance", "Trial Balance", "GL Entry"),
        ("Cash flow statement", "Cash Flow", "GL Entry"),
        ("Supplier and other payables", "Accounts Payable", "Purchase Invoice"),
        ("Budget versus actual", "Budget Variance Report", "Cost Center"),
    ))
    if (not scope_filters("finance").get("branch")
            and all(frappe.has_permission(doctype, "read", user=user)
                    for doctype in ("GL Entry", "TH Cashier Day", "Company", "Account"))):
        management_links.extend(native_report_links((
            ("Monthly cash control calendar", "TH Monthly Cash Control", "GL Entry"),
        )))
    if (not scope_filters("finance").get("branch")
            and all(frappe.has_permission(dt, "read", user=user)
                    for dt in ("GL Entry", "Company"))):
        management_links.extend(native_report_links((
            ("Solar Hijri annual financial performance", "TH Annual Financial Performance", "GL Entry"),
            ("Daily financial report", "TH Daily Financial Report", "GL Entry"),
            ("Monthly financial report", "TH Monthly Financial Report", "GL Entry"),
            ("Annual financial report", "TH Annual Financial Report", "GL Entry"),
            ("Cash and bank balances", "TH Cash and Bank Balance", "GL Entry"),
            ("Student outstanding tuition", "TH Student Outstanding Tuition", "GL Entry"),
            ("Employee salary balance", "TH Employee Salary Balance", "GL Entry"),
            ("Accounts receivable and payable", "TH Accounts Receivable and Payable", "GL Entry"),
            ("Income and expense report", "TH Income and Expense Report", "GL Entry"),
            ("Profit and loss statement", "TH Profit and Loss Statement", "GL Entry"),
            ("Balance sheet (TH)", "TH Balance Sheet", "GL Entry"),
            ("Cash flow statement (TH)", "TH Cash Flow Statement", "GL Entry"),
            ("Executive financial dashboard", "TH Executive Financial Dashboard", "GL Entry"),
        )))
    management_reports = [section(
        "management-financial-statements", "Financial statements and planning", "links",
        items=management_links,
        empty_title="No authorized statements",
        empty_body="Native report permissions and accounting configuration are required.",
        notes="Select the company and reporting dates in each native report. "
              "Budget variance requires approved budgets; cash movement is not profit.",
    )] if management_links else []

    cash_section, tax_section, history_section = _cash_close_sections(day)

    return {
        "desk": SLUG,
        "title": DESKS[SLUG]["title"],
        "sections": [
            *finance_sections(),
            *opening_sections(),
            *expense_sections(day),
            *refund_sections("finance"),
            section("daily-financial-review", "Daily financial review", "facts",
                    facts=cash_section.pop("executive_facts", []),
                    empty_title="No verified daily cash scope",
                    empty_body="Configure the authorized physical Cash accounts first."),
            section("monthly-financial-review", "Monthly financial review", "facts",
                    facts=history_section.pop("executive_facts", []),
                    empty_title="No monthly cash facts available",
                    empty_body="Native cash scope and GL access are required."),
            *report_section(FINANCE_REPORTS),
            *management_reports,
            *payroll_reports,
            section("today", "Today", "queue", items=payment_items,
                    empty_title="No payments recorded today",
                    empty_body="No payment has been received for today. Payments appear here the moment they are posted."),
            section("facts", "Money facts", "facts", facts=money_facts,
                    empty_title="No money facts yet",
                    empty_body="Totals appear once bills and payments are recorded."),
            section("outstanding", "Outstanding receivables", "queue",
                    items=[money_item(row, "Sales Invoice") for row in outstanding_invoices]
                          + [money_item(row, "Fees") for row in outstanding_fees],
                    empty_title="Nothing is outstanding",
                    empty_body="No invoice or tuition bill you can see has money still owing."),
            section("placement-fees", "Placement fees to bill", "queue",
                    items=_placement_fee_items(),
                    empty_title="No placement case awaits a fee",
                    empty_body="Every open placement case shown here already has a placement invoice."),
            section("billing", "Awaiting billing", "queue", items=billing_items,
                    empty_title="Nothing waiting to be billed",
                    empty_body="No enrolled student shown here is waiting for a tuition bill. This list shows the most recent records only."),
            section("policy", "Correction policy", "facts", facts=policy_facts,
                    empty_title="No correction policy yet",
                    empty_body="No correction rules are set yet. Bill corrections are refused until a Finance Officer records the first rules."),
            section("policy-versions", "Policy versions", "queue", items=version_items,
                    empty_title="No policy versions",
                    empty_body="No correction rules are set yet. Bill corrections are refused until a Finance Officer records the first rules."),
            section("corrections", "Correction queue", "queue",
                    items=_correction_items(corrections, policies),
                    empty_title="No correction requests",
                    empty_body="No correction request (invoice or tuition fee) is open. Requests appear here the moment they are created."),
            section("assignments", "Teaching assignments (native payroll)", "queue",
                    items=assignment_items,
                    empty_title="No teaching assignments",
                    empty_body="No teacher is assigned to a class yet. Assignments appear here from class scheduling; pay is calculated in HR Payroll."),
            section("compensation", "Teaching compensation", "queue",
                    items=_compensation_items(contracts, instructors),
                    empty_title="No teaching compensation work yet",
                    empty_body="No active teaching contract or instructor on file; the queue appears as soon as contracts are recorded or payroll instructors exist."),
            cash_section,
            history_section,
            tax_section,
        ] + book_shop,
    }


def _placement_fee_items():
    """Open placement cases with no active placement invoice yet."""
    cases = project_rows("finance", "TH Placement Case", ["name", "subject", "status", "creation"],
                         filters={"status": "Open"}, order_by="creation desc", limit=LIMIT_QUEUES)
    if not cases:
        return []
    billed = {row.get("th_placement_case") for row in project_rows(
        "finance", INVOICE, ["name", "th_placement_case", "docstatus"],
        filters={"th_placement_case": ("in", [row["name"] for row in cases]),
                 "docstatus": ("!=", 2)},
        order_by="name asc", limit=LIMIT_QUEUES * 2)}
    day = today()
    return [{
        "id": row["name"], "person": row.get("subject") or row["name"],
        "detail": "Placement case opened " + str(row.get("creation") or "")[:10],
        "status": "Not billed", "stage": "Placement fee",
        "stage_definition": "The placement fee uses the configured fee item and price list; the billing policy decides when it may be charged.",
        "next": "Choose the payer (Customer) and issue the placement invoice. Create the Customer in ERPNext first if the person is new.",
        "next_role": "Finance Officer", "waiting_since": row.get("creation"),
        "action": guided_action("Finance Officer", "toefl_house.finance.issue_placement_fee",
                                "Issue placement fee",
                                {"case": row["name"], "customer": "", "posting_date": day,
                                 "due_date": day, "backdate_reason": ""}),
    } for row in cases if row["name"] not in billed]


def _scope_companies():
    """The viewer's native Company scope, or None for an unrestricted viewer."""
    allowed = scope_filters("finance").get("company")
    return None if allowed is None else list(allowed)


def _cash_close_sections(day):
    """Cashiers' drawer position, close history and native tax readiness.

    Every number here is computed from the native ledger (or is the control
    record's own stored count); the desk never posts, and the guided action is
    the existing guarded close command, offered only to a Finance Officer.
    """
    companies = _scope_companies()
    position = cashier_money.cashier_position(day, companies=companies)
    history = cashier_money.cashier_history(companies=companies, limit=LIMIT_TODAY)

    drawers = [(row["company"], drawer) for row in position
               for drawer in row.get("drawers", [])]
    closed = [row for row in position if row.get("close")]
    variance_companies = [row["company"] for row in closed
                          if row.get("drawer_variance")]
    integrity_companies = [row["company"] for row in closed
                           if row.get("integrity_review")]
    drifted = [row["company"] for row in position if row.get("drift")]
    currency_blocked = {row["company"]: row["currency_issue"]
                        for row in position if row.get("currency_issue")}
    # In multi-company mode, a close in ONE company is never a global close.
    # Add each closed company's recorded expectation and each still-open
    # company's current native ledger position, without dropping either.
    expected_total = round(sum(
        float((row["close"] or {}).get("total_expected") or 0)
        if row.get("close") else sum(d["closing"] for d in row.get("drawers", []))
        for row in position), 2)
    variance_total = round(sum(
        float(row.get("close", {}).get("total_variance") or 0) for row in closed), 2)

    facts = [
        {"label": "Drawers in scope",
         "definition": ("Native physical Cash accounts of the companies in your "
                        "scope. Expected money is their ledger closing balance."),
         "value": len(drawers), "owner": None},
        {"label": "Cash close today",
         "definition": ("All in-scope companies must have a submitted close to show Closed. "
                        "Partial company closes and posting drift are never reported as Closed."),
         "value": ("Cash account review" if currency_blocked else
                   "Integrity review" if integrity_companies else
                   "No drawers" if not drawers else
                   "Drift" if drifted else
                   "Closed with variance" if (len(closed) == len(position)
                                              and variance_companies) else
                   "Closed" if len(closed) == len(position) else
                   "Partially closed" if closed else "Open"),
         "owner": "Finance Officer"},
        {"label": "Expected at close",
         "definition": ("Native GL expected balance for eligible Cash drawers. "
                        "Submitted closes retain the expected balance at closure; "
                        "open positions show the current ledger balance."),
         "value": ("Cash-account review required" if currency_blocked else
                   "Integrity review required" if integrity_companies
                   else f"{expected_total:.2f}"), "owner": None},
        {"label": "Cash account safety",
         "definition": ("Physical Cash accounts must be Assets and use the "
                        "company base currency (or inherit it if unset). "
                        "Foreign-currency cash requires separate reconciliation."),
         "value": ("; ".join(f"{name}: {reason}"
                            for name, reason in sorted(currency_blocked.items()))
                   if currency_blocked else
                   "No active Cash drawer; existing close needs Finance Auditor review"
                   if integrity_companies and not drawers
                   else "Eligible for base-currency count"),
         "owner": "Finance Officer"},
        {"label": "Variance recorded",
         "definition": ("Counted minus expected on the submitted close, exactly "
                        "as the control record states it."),
         "value": ("Cash-account review required" if currency_blocked else
                   "Integrity review required" if integrity_companies else
                   f"{variance_total:.2f} net; drawer discrepancies in "
                   + ", ".join(variance_companies) if variance_companies else
                   f"{variance_total:.2f}" if closed else "Not closed"),
         "owner": "Finance Officer"},
        {"label": "Ledger drift",
         "definition": ("A posting dated on or before a closed day was created "
                        "after the close, so the counted figures are stale."),
         "value": ", ".join(drifted) if drifted else "None",
         "owner": "Finance Auditor"},
    ]

    closing_window = cashier_money.day_window_hint()
    items = []
    closes = {row["company"]: row.get("close") for row in position}
    for company, drawer in drawers:
        close = closes.get(company)
        if company in currency_blocked:
            state, next_text = "Cash account review", currency_blocked[company]
        elif close and company in integrity_companies:
            state, next_text = "Integrity review", (
                "Saved counted amounts, drawer variances or close totals do "
                "not reconcile. Finance Auditor must review the immutable "
                "cash close; do not treat this day as balanced.")
        elif close and drifted and company in drifted:
            state, next_text = "Drift", ("Re-check the drawer against the ledger; "
                                         "the day was posted to after the close. "
                                         "The Finance Auditor reviews the difference.")
        elif close and company in variance_companies:
            state = "Closed with variance"
            next_text = ("Review every drawer shortage or overage even if the "
                         "company net is zero. The submitted close cannot be restated.")
        elif close:
            state = "Closed"
            next_text = "No action; the day is closed and cannot be re-stated."
        else:
            state = "Open"
            next_text = ("Count the drawer and record the close for today "
                         + ("within " + closing_window + "." if closing_window
                            else "; no billing policy governs the closing window yet."))
        item = {
            "id": f"{company}:{drawer['account']}",
            "person": drawer["account"],
            "detail": (currency_blocked[company] if company in currency_blocked
                       else f"{company} · opening {drawer['opening']:.2f}, "
                            f"today {drawer['movement']:.2f}"),
            "status": state,
            "stage": "Cash drawer",
            "stage_definition": ("Expected money is the native ledger closing "
                                 "balance of this account; counted money is what "
                                 "the cashier records."),
            "next": next_text,
            "next_role": ("Finance Auditor"
                          if state in ("Integrity review", "Drift",
                                       "Closed with variance")
                          else "Finance Officer"),
            "waiting_since": day,
            "amount": (None if company in currency_blocked
                       else drawer["closing"]),
            "currency": "",
        }
        items.append(item)

    # If the only cash drawer was disabled after a saved close, there is no
    # current drawer row to carry its exception. Surface the saved close as a
    # distinct Finance Auditor item rather than an empty "No drawers" queue.
    for row in position:
        company = row["company"]
        if row.get("close") and not row.get("drawers"):
            items.append({
                "id": f"{company}:missing-active-cash-drawer",
                "person": company,
                "detail": (f"{company} · submitted cash close exists, "
                           "but no active physical Cash drawer remains"),
                "status": "Integrity review",
                "stage": "Cash drawer",
                "stage_definition": ("The saved close remains auditable even "
                                     "when its physical Cash account is disabled."),
                "next": ("Finance Auditor must review the stored close, "
                         "the disabled cash accounts and the original ledger. "
                         "Do not treat this day as balanced or create a new close."),
                "next_role": "Finance Auditor",
                "waiting_since": day,
                "amount": None,
                "currency": "",
            })

    # Offer ONE guarded company/day close, never independent row closes:
    # the accounting command requires a real count of ALL enabled drawers
    # for the company. Ledger expected amounts are read-only comparison
    # hints and MUST NOT be submitted as cashier-count defaults.
    for row in position:
        company = row["company"]
        company_drawers = row.get("drawers", [])
        if (row.get("close") or company in drifted
                or company in currency_blocked or not closing_window
                or not company_drawers
                or len(company_drawers) > cashier_money.MAX_DRAWERS):
            continue
        action = guided_action(
            "Finance Officer", RECONCILE_ENDPOINT,
            "Close today's company cash drawers",
            {"company": company, "date": day,
             "drawers": [{"account": d["account"],
                          "expected": d["closing"]}
                         for d in company_drawers]})
        if not action:
            continue
        target = next((item for item in items
                       if item["id"] == f"{company}:{company_drawers[0]['account']}"),
                      None)
        if target is not None:
            target["action"] = action
            target["next"] = (
                "Count every enabled drawer for this company, then enter "
                "actual physical amounts. The ERP compares them with the "
                "native ledger; no expected amount is prefilled")

    cash = section("cash-close", "Cash close", "queue", items=items,
                   facts=facts,
                   empty_title="No cash drawer set up",
                   empty_body="This company has no Cash account yet. Bank balances are checked separately against the bank statement.")

    history_items = [{
        "id": row["name"],
        "person": row.get("cashier") or "",
        "detail": (f"{row.get('date')} · Stored cash totals require integrity review"
                   if row.get("integrity_review") else
                   f"{row.get('date')} · expected {float(row.get('total_expected') or 0):.2f}, "
                   f"counted {float(row.get('total_counted') or 0):.2f}"),
        "status": ("Integrity review" if row.get("integrity_review") else
                   "Drift" if row.get("drift") else
                   "Variance" if (row.get("drawer_variance")
                                  or abs(float(row.get("total_variance") or 0)) > 0.005)
                   else "Balanced"),
        "stage": "Cash close",
        "stage_definition": ("A submitted cashier day close: the counted drawer "
                             "against the native ledger for that business day."),
        "next": ("Finance Auditor must review the original counted drawers, "
                 "account identity, and cash ledger. Do not rewrite this close."
                 if row.get("integrity_review") else
                 "Finance Auditor must review backdated or cancelled native "
                 "cash ledger entries against the original close; saved "
                 "amounts may now be stale. Do not rewrite the close."
                 if row.get("drift") else
                 "Finance Auditor must review each drawer's shortage or overage "
                 "and its written explanation; do not net them away."
                 if row.get("drawer_variance") else
                 "No action; this submitted close is not overwritten."),
        "next_role": ("Finance Auditor" if (row.get("integrity_review")
                                           or row.get("drift")
                                           or row.get("drawer_variance"))
                      else None),
        "waiting_since": row.get("date"),
        # A corrupt historical parent total is evidence for the auditor, not
        # a trusted amount for operational dashboards. Keep its original
        # submitted record available; never alter financial history here.
        "amount": (None if row.get("integrity_review")
                   else (row.get("total_variance") or 0)),
        "currency": "",
    } for row in history]
    history_section = section(
        "cash-history", "Cash close history", "queue", items=history_items,
        empty_title="No cash close recorded",
        empty_body="No cashier day has been closed yet; closes appear here the moment they are submitted.")

    tax_rows = [tax_configuration.describe_tax_configuration(name)
                for name in (companies if companies is not None else [])
                if name]
    if not tax_rows:
        tax_rows = [tax_configuration.describe_tax_configuration()]
    tax_facts = []
    for entry in tax_rows:
        for row in entry.get("companies", []) or []:
            tax_facts.append({
                "label": f"Native tax — {row['company']}",
                "definition": ("Whether the owner has configured a native sales "
                               "tax template. Unconfigured means the explicit "
                               "zero the owner decision records; no rate is "
                               "invented here."),
                "value": row["state"] + (
                    f" ({row['configured_tax_lines']} lines)" if row["configured_tax_lines"] else ""),
                "owner": "Course Owner",
            })
    tax_section = section(
        "tax", "Tax configuration", "facts", facts=tax_facts,
        empty_title="No company tax state",
        empty_body="No company is assigned to you, so there is no tax setting to show.")

    # Use the same already scoped cashier records. Additional month-opening
    # GL reads are only available to a login with native GL read permission.
    def month_opening(company, accounts, first_day):
        if len(accounts) > cashier_money.MAX_DRAWERS:
            return []
        try:
            return cashier_money.drawer_balances(company, accounts, first_day)
        except (frappe.PermissionError, frappe.ValidationError):
            return []

    reader = month_opening if frappe.has_permission("GL Entry", "read", user=frappe.session.user) else None
    daily_facts, monthly_facts = executive_cash_facts(day, position, history, reader)
    cash["executive_facts"] = daily_facts
    history_section["executive_facts"] = monthly_facts
    return cash, tax_section, history_section


def _summarize(rows, field, currency_key="currency"):
    """Per-currency totals of an existing row list. No new query, no rounding
    policy beyond two decimals for display. Payment rows carry the paying
    account's currency, not a flat `currency` column (pinned authority)."""
    totals = {}
    for row in rows:
        currency = row.get(currency_key) or ""
        totals[currency] = totals.get(currency, 0) + float(row.get(field) or 0)
    if not totals:
        return "0"
    return ", ".join(f"{value:.2f} {code}".strip() for code, value in sorted(totals.items()))
