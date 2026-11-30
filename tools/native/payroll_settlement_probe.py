"""Disposable native HRMS payroll accrual, partial settlement and cancellation.

This is acceptance tooling, not an installed application endpoint. All
transactions belong to an explicitly synthetic qualification site and actor.
"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from decimal import Decimal
import threading
import time

import frappe

from toefl_house.finance.payroll_balance import reconcile_payroll
from toefl_house.finance.payroll_settlement_draft import build_settlement_draft
from toefl_house.security import require_synthetic


def run(company):
    require_synthetic()
    if frappe.local.site not in ("placement-test.localhost", "placement-second.localhost"):
        raise RuntimeError("Refusing payroll qualification outside the disposable native site.")
    if company != "SYN Teaching House":
        raise RuntimeError("Refusing payroll qualification on a non-fixture company.")
    frappe.set_user("Administrator")
    currency = frappe.db.get_value("Company", company, "default_currency")
    center = frappe.db.get_value("Company", company, "cost_center")
    assert currency and center
    from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import get_accounting_dimensions
    assert not get_accounting_dimensions(), "Fixture requires no additional dimensions"

    def leaf(kind):
        rows = frappe.get_all("Account", filters={"company": company, "is_group": 0,
                              "disabled": 0, **kind}, fields=["name", "parent_account"],
                              order_by="name asc", limit_page_length=1)
        assert rows, kind
        return rows[0]

    template = leaf({"account_type": "Payable", "root_type": "Liability"})
    expense = leaf({"root_type": "Expense"}).name
    cash = leaf({"account_type": "Cash", "root_type": "Asset"}).name
    income = frappe.db.get_value("Company", company, "default_income_account")
    assert income and template.parent_account
    payable = frappe.get_doc({
        "doctype": "Account", "account_name": "SYN Settlement Payroll Payable",
        "company": company, "parent_account": template.parent_account,
        "account_type": "Payable", "root_type": "Liability",
        "report_type": "Balance Sheet", "is_group": 0, "account_currency": currency,
    }).insert().name
    employee = frappe.get_doc({
        "doctype": "Employee", "naming_series": "HR-EMP-",
        "first_name": "SYN Settlement Employee", "employee_name": "SYN Settlement Employee",
        "company": company, "status": "Active", "gender": "Other",
        "date_of_birth": "1990-01-01", "date_of_joining": "2026-01-01",
    }).insert().name
    component = frappe.get_doc({
        "doctype": "Salary Component", "salary_component": "SYN Settlement Fixed Pay",
        "salary_component_abbr": "SYNST", "type": "Earning",
        "depends_on_payment_days": 0, "is_tax_applicable": 0,
        "accounts": [{"company": company, "account": expense}],
    }).insert()
    structure = frappe.get_doc({
        "doctype": "Salary Structure", "name": "SYN Settlement Salary Structure",
        "company": company, "currency": currency, "is_active": "Yes",
        "payroll_frequency": "Monthly",
        "earnings": [{"salary_component": component.name, "amount": 10000,
                      "amount_based_on_formula": 0, "depends_on_payment_days": 0,
                      "is_tax_applicable": 0}],
    }).insert()
    structure.submit()
    assignment = frappe.get_doc({
        "doctype": "Salary Structure Assignment", "employee": employee,
        "salary_structure": structure.name, "from_date": "2026-01-01",
        "company": company, "currency": currency, "base": 0,
        "payroll_payable_account": payable,
        "payroll_cost_centers": [{"cost_center": center, "percentage": 100}],
    }).insert()
    assignment.submit()

    settings = ("process_payroll_accounting_entry_based_on_employee",
                "email_salary_slip_to_employee")
    original = {key: frappe.db.get_single_value("Payroll Settings", key) for key in settings}
    runs = []
    payment_docs = []

    def read_ledger():
        return frappe.get_all("GL Entry", filters={
            "company": company, "account": payable, "is_cancelled": 0,
        }, fields=["name", "company", "account", "account_currency", "party_type",
                   "party", "posting_date", "against_voucher_type", "against_voucher",
                   "voucher_type", "voucher_no", "debit", "credit", "is_cancelled",
                   "cost_center", "project", "finance_book"], limit_page_length=100)

    def read_periods():
        return frappe.get_all("Payroll Entry", filters={"name": ["in", runs]},
                              fields=["name", "company", "payroll_payable_account",
                                      "docstatus", "start_date", "end_date"],
                              limit_page_length=10)

    def state(day):
        return reconcile_payroll(employee, company, payable, currency, day,
                                 read_periods(), read_ledger())

    def account(name):
        result = dict(frappe.db.get_value("Account", name,
            ["name", "company", "account_currency", "root_type", "account_type",
             "disabled", "is_group"], as_dict=True))
        result["reception_counter"] = False  # isolated non-reception fixture
        return result

    def accrue(start, end, posting):
        payroll = frappe.get_doc({
            "doctype": "Payroll Entry", "company": company, "currency": currency,
            "exchange_rate": 1, "posting_date": posting, "start_date": start,
            "end_date": end, "payroll_frequency": "Monthly", "cost_center": center,
            "payroll_payable_account": payable, "payment_account": cash,
            "validate_attendance": 0, "employees": [{"employee": employee}],
        }).insert()
        payroll.submit()
        payroll.reload()
        assert payroll.salary_slips_created, payroll.error_message
        payroll.submit_salary_slips()
        payroll.reload()
        assert payroll.salary_slips_submitted, payroll.error_message
        slip = frappe.db.get_value("Salary Slip", {"payroll_entry": payroll.name,
            "employee": employee, "docstatus": 1}, ["name", "net_pay", "journal_entry"], as_dict=True)
        assert slip and slip.journal_entry and Decimal(str(slip.net_pay)) == Decimal("10000"), slip
        assert frappe.db.get_value("Journal Entry", slip.journal_entry, "docstatus") == 1
        runs.append(payroll.name)

    def pay(value, day):
        proposal = build_settlement_draft(
            employee=employee, company=company, currency=currency,
            payable=account(payable), source=account(cash), cost_center=center,
            posting_date=day, payment=value, periods=read_periods(), ledger=read_ledger(),
            custom_dimensions=[])
        journal = frappe.get_doc(proposal["journal"]).insert()
        journal.submit()
        assert journal.docstatus == 1
        rows = frappe.get_all("GL Entry", filters={"company": company, "voucher_no": journal.name,
            "voucher_type": "Journal Entry", "is_cancelled": 0},
            fields=["account", "party_type", "party", "against_voucher_type",
                    "against_voucher", "debit", "credit"], limit_page_length=10)
        debit = sum(Decimal(str(row.debit)) for row in rows)
        credit = sum(Decimal(str(row.credit)) for row in rows)
        assert debit == credit == Decimal(str(value)), rows
        assert sum(Decimal(str(row.credit)) for row in rows if row.account == cash) == credit
        observed = {row.against_voucher: Decimal(str(row.debit)) for row in rows
                    if row.account == payable and row.party_type == "Employee"
                    and row.party == employee and row.against_voucher_type == "Payroll Entry"}
        expected = {item["payroll_entry"]: item["proposed"]
                    for item in proposal["allocation"] if item["proposed"]}
        assert observed == expected, (observed, expected)
        payment_docs.append(journal.name)
        return journal

    def race_native_submissions():
        # Both real documents exist before the race. Only submit races; do not
        # take a database lock outside the production payroll hook.
        drafts = []
        for _ in range(2):
            doc = frappe.get_doc({
                "doctype": "Journal Entry", "company": company,
                "voucher_type": "Cash Entry", "posting_date": "2026-11-25",
                "accounts": [
                    {"account": payable, "party_type": "Employee", "party": employee,
                     "reference_type": "Payroll Entry", "reference_name": runs[1],
                     "debit_in_account_currency": 8000, "cost_center": center},
                    {"account": cash, "credit_in_account_currency": 8000, "cost_center": center},
                ]}).insert()
            drafts.append(doc.name)
        frappe.db.commit()
        site, sites_path = frappe.local.site, str(frappe.local.sites_path)
        acquired, contender_entered, release = threading.Event(), threading.Event(), threading.Event()

        def worker(name, first):
            import frappe as worker_frappe
            from toefl_house.security import SYNTHETIC, site_mode
            from tuition_refund_races import _connect_worker
            _connect_worker(worker_frappe, site, sites_path, None)
            try:
                worker_frappe.local.doc_events_hooks = worker_frappe._load_app_hooks()["doc_events"]
                assert site_mode() == SYNTHETIC and not worker_frappe.conf.get("toefl_house_production_active")
                worker_frappe.set_user("Administrator")
                connection = worker_frappe.db.sql("select connection_id()")[0][0]
                original_sql = worker_frappe.db.sql
                def trace_lock(query, *args, **kwargs):
                    is_lock = "from `tabPayroll Entry`" in query and "for update" in query.lower()
                    result = original_sql(query, *args, **kwargs)
                    if is_lock and first:
                        acquired.set()
                        if not release.wait(30):
                            raise RuntimeError("Timed out waiting to release first payroll lock")
                    return result
                worker_frappe.db.sql = trace_lock
                doc = worker_frappe.get_doc("Journal Entry", name)
                started = time.monotonic()
                if not first:
                    contender_entered.set()
                try:
                    doc.submit()
                    worker_frappe.db.commit()
                    return {"status": "committed", "connection": connection, "started": started, "finished": time.monotonic()}
                except worker_frappe.ValidationError as exc:
                    worker_frappe.db.rollback()
                    return {"status": "refused", "message": str(exc), "connection": connection, "started": started, "finished": time.monotonic()}
                except worker_frappe.QueryDeadlockError as exc:
                    # Report the actual database conflict, never treat it as a
                    # business refusal. A separate session must re-submit after
                    # complete rollback and prove the guard rejects overdraw.
                    worker_frappe.db.rollback()
                    return {"status": "transaction_conflict", "message": str(exc), "connection": connection, "started": started, "finished": time.monotonic()}
            finally:
                worker_frappe.db.rollback()
                worker_frappe.destroy()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(worker, drafts[0], True)
            try:
                if not acquired.wait(30):
                    raise AssertionError("First native submit never acquired the guard row lock")
                second = pool.submit(worker, drafts[1], False)
                if not contender_entered.wait(30):
                    raise AssertionError("Second native submit did not start")
                try:
                    second.result(timeout=2)
                except TimeoutError:
                    pass  # The native submit remains pending while the first holds the guard lock.
                else:
                    raise AssertionError("Second native submit completed while the guard lock was held")
            finally:
                release.set()
            outcomes = [first.result(timeout=90), second.result(timeout=90)]
        assert len({result["connection"] for result in outcomes}) == 2, outcomes
        assert outcomes[0]["status"] == "committed", outcomes
        assert outcomes[1]["status"] in ("refused", "transaction_conflict"), outcomes
        retry = None
        if outcomes[1]["status"] == "transaction_conflict":
            # Model an explicit retry only in a new session/transaction after the
            # failed one was completely rolled back and destroyed. This does not
            # add automatic retry to production or hide the conflict outcome.
            with ThreadPoolExecutor(max_workers=1) as pool:
                retry = pool.submit(worker, drafts[1], False).result(timeout=90)
            assert retry["connection"] not in {r["connection"] for r in outcomes}, retry
            refusal = retry
        else:
            refusal = outcomes[1]
        assert refusal["status"] == "refused" and "Payroll settlement exceeds" in refusal["message"], (outcomes, retry)
        assert max(r["started"] for r in outcomes) < min(r["finished"] for r in outcomes), outcomes
        frappe.db.rollback()  # discard the observer's old repeatable-read snapshot
        posted = frappe.get_all("GL Entry", filters={"company": company, "account": payable,
            "party_type": "Employee", "party": employee, "against_voucher_type": "Payroll Entry",
            "against_voucher": runs[1], "voucher_type": "Journal Entry", "voucher_no": ["in", drafts],
            "is_cancelled": 0}, fields=["voucher_no", "debit", "credit"], limit_page_length=10)
        assert len(posted) == 1 and Decimal(str(posted[0].debit)) == Decimal(8000), posted
        assert [r["outstanding"] for r in state("2026-11-25")] == [Decimal(2500), Decimal(2000)]
        return {"outcomes": outcomes, "fresh_session_retry": retry,
                "guard_lock_held_while_second_submit_pending": True,
                "posted_payroll_debit": 8000, "remaining_liability": 2000}

    try:
        frappe.db.set_single_value("Payroll Settings", settings[0], 1)
        frappe.db.set_single_value("Payroll Settings", settings[1], 0)
        frappe.clear_cache(doctype="Payroll Settings")
        # Actual native funding on a disposable test site only.
        funding = frappe.get_doc({"doctype": "Journal Entry", "company": company,
            "voucher_type": "Journal Entry", "posting_date": "2026-10-23",
            "user_remark": "SYN payroll settlement funding fixture",
            "accounts": [{"account": cash, "debit_in_account_currency": 30000, "cost_center": center},
                         {"account": income, "credit_in_account_currency": 30000, "cost_center": center}]})
        funding.insert()
        funding.submit()
        accrue("2026-09-23", "2026-10-22", "2026-10-23")
        for value, day, balance in ((500, "2026-10-24", 9500),
                                    (2000, "2026-10-27", 7500),
                                    (5000, "2026-11-02", 2500)):
            pay(value, day)
            assert [r["outstanding"] for r in state(day)] == [Decimal(balance)]
        accrue("2026-10-23", "2026-11-21", "2026-11-22")
        assert [r["outstanding"] for r in state("2026-11-22")] == [Decimal(2500), Decimal(10000)]
        combined = pay(5000, "2026-11-25")
        assert [r["outstanding"] for r in state("2026-11-25")] == [Decimal(0), Decimal(7500)]
        # Re-read native liabilities: a repeat for more than the actual open
        # amount must be refused by the builder, not create a journal.
        before = frappe.db.count("Journal Entry", {"company": company})
        try:
            pay(7501, "2026-11-25")
        except ValueError:
            pass
        else:
            raise AssertionError("Overpayment proposal was accepted")
        assert frappe.db.count("Journal Entry", {"company": company}) == before
        # Bypass the proposal builder deliberately. The native document
        # hook must refuse an excessive debit even through normal native UI.
        frappe.db.savepoint("payroll_overdraw_probe")
        try:
            direct = frappe.get_doc({
                "doctype": "Journal Entry", "company": company,
                "voucher_type": "Cash Entry", "posting_date": "2026-11-25",
                "accounts": [
                    {"account": payable, "party_type": "Employee", "party": employee,
                     "reference_type": "Payroll Entry", "reference_name": runs[1],
                     "debit_in_account_currency": 7501, "cost_center": center},
                    {"account": cash, "credit_in_account_currency": 7501, "cost_center": center},
                ]}).insert()
            direct.submit()
        except frappe.ValidationError as exc:
            assert "Payroll settlement exceeds" in str(exc), str(exc)
        else:
            raise AssertionError("Direct native payroll overdraw was submitted")
        finally:
            frappe.db.rollback(save_point="payroll_overdraw_probe")
        assert [r["outstanding"] for r in state("2026-11-25")] == [Decimal(0), Decimal(7500)]
        from toefl_house.finance.payroll_receipt import posted_receipt
        receipt_header = dict(frappe.db.get_value("Journal Entry", combined.name,
            ["name", "company", "posting_date", "docstatus", "voucher_type",
             "total_debit", "total_credit", "cheque_no"], as_dict=True))
        receipt_ledger = frappe.get_all("GL Entry", filters={
            "company": company, "voucher_type": "Journal Entry", "voucher_no": combined.name,
            "is_cancelled": 0}, fields=["name", "company", "posting_date", "voucher_type",
                "voucher_no", "account", "account_currency", "party_type", "party",
                "against_voucher_type", "against_voucher", "debit", "credit", "is_cancelled"])
        receipt = posted_receipt(receipt_header, receipt_ledger, read_periods(),
                                 [account(payable), account(cash)], currency)
        assert receipt["total"] == Decimal(5000)
        assert [row["amount"] for row in receipt["allocations"]] == [Decimal(2500), Decimal(2500)]
        combined.cancel()
        assert combined.docstatus == 2
        receipt_header["docstatus"] = 2
        try:
            posted_receipt(receipt_header, receipt_ledger, read_periods(),
                           [account(payable), account(cash)], currency)
        except ValueError:
            pass
        else:
            raise AssertionError("Cancelled native journal produced a receipt")
        assert [r["outstanding"] for r in state("2026-11-25")] == [Decimal(2500), Decimal(10000)]
        race = race_native_submissions()
        return {"currency": currency, "native_payroll_entries": runs,
                "native_payment_journals": payment_docs, "combined_journal": combined.name,
                "balance_before_combined": 12500, "balance_after_combined": 7500,
                "balance_after_cancel": 12500, "overpayment_refused": True, "direct_native_overdraw_refused": True,
                "native_gl_balanced": True, "posted_receipt_verified": True,
                "cancelled_receipt_refused": True, "independent_session_race": race,
                "production_authorized": False}
    finally:
        for key, value in original.items():
            frappe.db.set_single_value("Payroll Settings", key, value)
        frappe.clear_cache(doctype="Payroll Settings")
        # HRMS payroll helpers can commit on a synthetic site. Restore the
        # fixture settings even when a later check raises.
        frappe.db.commit()
