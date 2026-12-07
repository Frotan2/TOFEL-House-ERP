"""Opening Settlement Voucher: printable evidence of a settlement journal.

Derives allocations from the submitted journal's GL legs (party legs
referencing TH Opening Lines or Payroll Entries, one cash/bank leg).
For opening lines it also shows the remaining balance immediately
after this journal; for Payroll Entry references it points to the
salary balance report. Draft or cancelled journals never issue.
"""
from decimal import Decimal

import frappe

from toefl_house.finance.report_reads import OPERATIONAL_ROLES, authorize, require_company


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    journal = (filters.get("journal") or "").strip()
    if not company or not journal or len(journal) > 140:
        raise frappe.ValidationError("Select the company and the submitted settlement Journal Entry.")
    authorize(company, OPERATIONAL_ROLES)
    currency = require_company(company)
    header = frappe.db.get_value(
        "Journal Entry", journal,
        ["name", "company", "posting_date", "docstatus", "voucher_type", "total_debit", "total_credit", "cheque_no"],
        as_dict=True)
    if not header or header["company"] != company:
        raise frappe.PermissionError("Journal outside the selected company or unavailable.")
    if int(header["docstatus"]) != 1:
        raise frappe.ValidationError("A draft or cancelled journal cannot produce a settlement voucher.")
    if Decimal(str(header["total_debit"])) != Decimal(str(header["total_credit"])) or not Decimal(str(header["total_debit"])):
        raise frappe.ValidationError("The native journal totals do not balance.")
    legs = frappe.db.sql(
        """select gle.account, gle.party_type, gle.party, gle.against_voucher_type,
                  gle.against_voucher, gle.debit, gle.credit, acc.account_type, acc.root_type
           from `tabGL Entry` gle join `tabAccount` acc on acc.name = gle.account
           where gle.company = %s and gle.voucher_type = 'Journal Entry'
             and gle.voucher_no = %s and gle.is_cancelled = 0
           order by gle.name asc""",
        (company, journal), as_dict=True)
    allocations = []
    paid_through = ""
    total = Decimal("0")
    for leg in legs:
        debit, credit = Decimal(str(leg["debit"] or 0)), Decimal(str(leg["credit"] or 0))
        is_cash = leg["root_type"] == "Asset" and leg["account_type"] in ("Cash", "Bank")
        if is_cash and not leg.get("party"):
            paid_through = leg["account"]
            continue
        amount = debit if debit else credit
        if not amount or not leg.get("against_voucher"):
            continue
        allocations.append({
            "journal": journal, "posting_date": str(header["posting_date"]),
            "party_type": leg.get("party_type") or "", "party": leg.get("party") or "",
            "account": leg["account"], "reference_type": leg.get("against_voucher_type") or "",
            "reference_name": leg["against_voucher"], "amount": float(amount),
            "direction": "Paid" if debit else "Collected", "currency": currency,
            "reference": header.get("cheque_no") or "",
        })
        total += amount
    if not allocations or not paid_through:
        raise frappe.ValidationError("This journal does not prove an opening/payroll settlement (needs party allocation legs and one cash/bank leg).")
    if total != Decimal(str(header["total_debit"])):
        raise frappe.ValidationError("Settlement legs do not sum to the journal total; reconcile before printing.")
    # Remaining after this journal for opening lines (snapshot minus
    # settlements dated on or before this journal).
    from toefl_house.finance.opening import opening_lines_remaining
    remaining_now = {line["reference_name"]: line for line in opening_lines_remaining(company)}
    for item in allocations:
        item["paid_through"] = paid_through
        current = remaining_now.get(item["reference_name"])
        if current and item["reference_type"] == "TH Opening Line":
            # Settlements after this journal are not in this voucher's
            # evidence; remaining_now is today's balance. Recompute the
            # as-of-journal remaining from GL sums up to the journal date.
            settled_after = frappe.db.sql(
                """select coalesce(sum(case when %s = 'credit' then gle.debit else gle.credit end), 0)
                   from `tabGL Entry` gle
                   join `tabTH Opening Line` line on line.name = gle.against_voucher
                   where gle.against_voucher_type = 'TH Opening Line'
                     and gle.against_voucher = %s and gle.is_cancelled = 0
                     and gle.posting_date > %s""",
                (current["side"] if "side" in current else ("credit" if current["category"] in
                 ("SALARY_PAYABLE", "SUPPLIER_PAYABLE", "UNPAID_EXPENSE", "OTHER_LIABILITY", "STUDENT_ADVANCE") else "debit"),
                 item["reference_name"], str(header["posting_date"])))
            later = Decimal(str((settled_after and settled_after[0][0]) or 0))
            item["remaining_after"] = float(current["outstanding"] + later)
        else:
            item["remaining_after"] = ""
    columns = [
        {"label": "Journal", "fieldname": "journal", "fieldtype": "Link", "options": "Journal Entry", "width": 170},
        {"label": "Date", "fieldname": "posting_date", "fieldtype": "Date", "width": 105},
        {"label": "Party", "fieldname": "party", "width": 180},
        {"label": "Account", "fieldname": "account", "fieldtype": "Link", "options": "Account", "width": 210},
        {"label": "Reference Type", "fieldname": "reference_type", "width": 150},
        {"label": "Reference", "fieldname": "reference_name", "width": 200},
        {"label": "Direction", "fieldname": "direction", "width": 100},
        {"label": "Amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Remaining After", "fieldname": "remaining_after", "fieldtype": "Currency", "options": "currency", "width": 140},
        {"label": "Paid Through", "fieldname": "paid_through", "fieldtype": "Link", "options": "Account", "width": 190},
        {"label": "Currency", "fieldname": "currency", "width": 85},
    ]
    summary = [{"label": "Total posted settlement", "value": float(total),
                "datatype": "Currency", "currency": currency}]
    message = (
        "TOEFL House Opening Settlement Voucher. Current submitted native accounting evidence; "
        "use the original Journal Entry number for all reprints. Remaining-after figures for opening "
        "lines are as of this journal's posting date. Not proof of physical cash delivery or bank clearance.")
    return columns, allocations, message, None, summary
