"""Opening Balance and Migration Center commands (native GL only).

Workflow: a Finance Officer prepares a draft batch (manual lines or a
validated Excel import preview), a different Finance Manager approves
it, and posting submits ONE native ``Journal Entry`` (voucher type
``Opening Entry``, dated the day before the configurable cutover date)
plus, when book inventory is counted, one native ``Stock Entry``
(Material Receipt). Historical balances therefore enter the ledger as
opening balances against Opening Balance Equity — never as revenue,
expenses or current-period cash transactions — and every later
settlement, collection and report reconciles from that journal.

Controls mirror ``finance.expenses``: idempotent audited commands
(``toefl_house.api._execute``), separation of duties between preparer
and approver/poster, Company User Permission scope, exact two-decimal
AFN amounts, billing-policy posting-date window, cash-cover checks and
row locks before any native money document is submitted. Direct Desk,
REST, import or cancel writes to a batch or its journals are refused by
the controller guard and the Journal Entry guard.
"""
import csv
import io
import json
from datetime import date, timedelta
from decimal import Decimal

import frappe

from toefl_house.api import _execute
from toefl_house.finance import expenses as expense_commands
from toefl_house.finance import opening_balance as core
from toefl_house.finance.collection_rules import bounded_text
from toefl_house.finance.company_scope import require_finance_company
from toefl_house.finance.payroll_balance import OPENING_LINE, PAYROLL_ENTRY
from toefl_house.policy import digest
from toefl_house.security import (
    opening_command_active,
    record_synthetic_flag,
    require_operational,
)

BATCH = "TH Opening Batch"
LINE = "TH Opening Line"
JOURNAL = "Journal Entry"
ACCOUNT = "Account"
GL = "GL Entry"
MAX_GL_ROWS = 5000
OPENING_CURRENCY = "AFN"


def _text(value, label, maximum=140):
    try:
        return bounded_text(value, label, maximum)
    except ValueError as exc:
        raise frappe.ValidationError(str(exc)) from exc


def _optional_text(value, label, maximum=140):
    if value in (None, ""):
        return ""
    return _text(value, label, maximum)


def schema_ready():
    try:
        return bool(frappe.db.exists("DocType", BATCH)) and all(
            frappe.db.has_column(JOURNAL, field)
            for field in ("th_opening_batch", "th_opening_recorder", "th_opening_synthetic"))
    except Exception:
        return False


def require_schema():
    if not schema_ready():
        raise frappe.ValidationError(
            "The Opening Balance Center needs the supported application migration first; ask the administrator to run Migrate, then retry")


def guard_opening_batch(doc, method=None):
    """Command-only containment for TH Opening Batch (all write seams)."""
    if method in ("validate", "before_cancel", "before_update_after_submit", "on_trash"):
        if not opening_command_active():
            raise frappe.PermissionError(
                "Opening batches are created and changed only from the Opening Balance and Migration Center")


def _company_currency(company):
    currency = frappe.get_cached_value("Company", company, "default_currency")
    if currency != OPENING_CURRENCY:
        raise frappe.ValidationError(
            f"Opening balances post in {OPENING_CURRENCY} (the institute currency). Company {company} is configured in {currency or 'no currency'}; correct the company currency with the Course Owner first")
    return currency


def _accounts_map(company):
    rows = frappe.get_all(ACCOUNT, filters={"company": company},
                          fields=["name", "company", "root_type", "account_type", "is_group",
                                  "disabled", "account_currency"],
                          order_by="name asc", limit_page_length=5000)
    return {row["name"]: row for row in rows}


def _party_exists(company):
    def check(party_type, party):
        if party_type == "Student":
            return bool(frappe.db.exists("Student", party))
        if party_type == "Employee":
            return frappe.db.get_value("Employee", party, "company") == company
        if party_type == "Supplier":
            return bool(frappe.db.exists("Supplier", party))
        if party_type == "Customer":
            return bool(frappe.db.exists("Customer", party))
        return False

    return check


def _parse_rows(raw):
    if isinstance(raw, str):
        if len(raw) > 2_000_000:
            raise frappe.ValidationError("The opening lines are too large for one batch; split the migration")
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise frappe.ValidationError("Opening lines must be sent as structured rows") from exc
    if not isinstance(raw, list):
        raise frappe.ValidationError("Opening lines must be a list of rows")
    return raw


def _preview(company, cutover_date, equity_account, raw_rows):
    """Pure validation with native account/party facts. Writes nothing."""
    currency = _company_currency(company)
    accounts = _accounts_map(company)
    equity_fact = accounts.get(equity_account or "")
    if not equity_fact:
        raise frappe.ValidationError("Choose the company's Opening Balance Equity account (a leaf Equity account such as retained earnings)")
    clean, errors, warnings = core.validate_lines(
        raw_rows, company=company, currency=currency, cutover_date=cutover_date,
        equity_account_fact=equity_fact, accounts=accounts,
        party_exists=_party_exists(company))
    totals = core.preview_totals(clean, equity_account) if clean and not errors else None
    return clean, errors, warnings, totals, currency


def _posted_line_keys(company, exclude_batch=None):
    rows = frappe.db.sql(
        """select line.line_key from `tabTH Opening Line` line
           join `tabTH Opening Batch` batch on batch.name = line.parent
           where batch.company = %s and batch.status = 'Posted'
             and (%s is null or batch.name != %s)""",
        (company, exclude_batch, exclude_batch), as_dict=True)
    return {row["line_key"] for row in rows if row.get("line_key")}


def _duplicate_errors(clean, company, exclude_batch=None):
    posted = _posted_line_keys(company, exclude_batch)
    errors = []
    for index, line in enumerate(clean, start=1):
        if line["line_key"] in posted:
            errors.append({"row": index, "message": "This exact opening line (category, party, account and period/reference) already exists in a posted opening batch for this company. Refused to avoid counting the same historical obligation twice."})
    return errors


def _money_out(value):
    return float(value) if isinstance(value, Decimal) else value


def _totals_out(totals):
    if not totals:
        return None
    return {
        "journal_debit": float(totals["journal_debit"]), "journal_credit": float(totals["journal_credit"]),
        "equity_plug": float(totals["equity_plug"]), "equity_side": totals["equity_side"],
        "inventory_via_stock_entry": float(totals["inventory_via_stock_entry"]),
        "lines": totals["lines"],
        "by_category": {key: {"gross": float(v["gross"]), "already_paid": float(v["already_paid"]),
                              "outstanding": float(v["outstanding"]), "lines": v["lines"]}
                        for key, v in totals["by_category"].items()},
    }


def _batch_facts(doc):
    return {
        "batch": doc.name, "company": doc.company, "cutover_date": str(doc.cutover_date),
        "opening_date": str(doc.get("opening_date") or ""), "status": doc.status,
        "source": doc.source, "currency": doc.currency, "equity_account": doc.equity_account,
        "equity_plug": float(doc.get("equity_plug") or 0), "equity_side": doc.get("equity_side") or "",
        "journal_entry": doc.get("journal_entry") or "", "stock_entry": doc.get("stock_entry") or "",
        "prepared_by": doc.get("prepared_by") or "", "approved_by": doc.get("approved_by") or "",
        "posted_by": doc.get("posted_by") or "", "lines": len(doc.get("lines") or []),
        "synthetic": bool(doc.get("synthetic")),
    }


def _stored_rows(doc):
    rows = []
    for line in doc.get("lines") or []:
        rows.append({
            "category": line.get("category"), "party_type": line.get("party_type") or "",
            "party": line.get("party") or "", "account": line.get("account"),
            "period_from": str(line.get("period_from") or "")[:10] if line.get("period_from") else "",
            "period_to": str(line.get("period_to") or "")[:10] if line.get("period_to") else "",
            "due_date": str(line.get("due_date") or "")[:10] if line.get("due_date") else "",
            "gross_amount": line.get("gross_amount"), "already_paid": line.get("already_paid") or 0,
            "historical_payment_date": str(line.get("historical_payment_date") or "")[:10]
            if line.get("historical_payment_date") else "",
            "reference_text": line.get("reference_text") or "",
            "item_code": line.get("item_code") or "", "warehouse": line.get("warehouse") or "",
            "qty": line.get("qty") or 0, "rate": line.get("rate") or 0,
            "notes": line.get("notes") or "", "reference_name": line.name,
        })
    return rows


def _revalidate_stored(doc):
    clean, errors, _warnings, totals, _currency = _preview(
        doc.company, str(doc.cutover_date), doc.equity_account, _stored_rows(doc))
    errors = errors + _duplicate_errors(clean, doc.company, exclude_batch=doc.name)
    if errors:
        raise frappe.ValidationError(
            "This opening batch no longer validates: " + "; ".join(
                f"Row {e['row']}: {e['message']}" for e in errors[:5]))
    return clean, totals


# ---------------------------------------------------------------------------
# Options, preview, template and Excel import (reads only)
# ---------------------------------------------------------------------------

def _require_finance_reader():
    user = frappe.session.user
    roles = set(frappe.get_roles(user)) if user else set()
    if user in (None, "Guest", "Administrator") or not roles & {"Finance Officer", "Finance Manager", "Course Owner"}:
        raise frappe.PermissionError("A Finance staff account is required for the Opening Balance Center")
    require_operational()
    return user


@frappe.whitelist(methods=["GET"])
def opening_options(company=None):
    """Bounded choices for the Migration Center wizard. Names only."""
    _require_finance_reader()
    permitted = frappe.get_all("User Permission", filters={"user": frappe.session.user, "allow": "Company"},
                               pluck="for_value", limit_page_length=100)
    companies = sorted(set(permitted)) if permitted else frappe.get_all(
        "Company", pluck="name", order_by="name asc", limit_page_length=50)
    if company:
        if company not in companies:
            raise frappe.PermissionError("This login has no finance authority for the selected company")
        companies = [company]
    out = []
    for name in companies[:50]:
        currency = frappe.get_cached_value("Company", name, "default_currency")
        accounts = _accounts_map(name)
        groups = {"Receivable": [], "Payable": [], "Cash": [], "Bank": [], "Stock": [], "Equity": [], "Asset": [], "Liability": []}
        counters = expense_commands._reception_counters(name)
        for account_name, fact in accounts.items():
            if fact.get("is_group") or fact.get("disabled"):
                continue
            if (fact.get("account_currency") or currency) != currency:
                continue
            kind = fact.get("account_type") or ""
            if kind in groups:
                groups[kind].append(account_name)
            if fact.get("root_type") in ("Asset", "Liability") and kind not in groups.get(fact["root_type"], []):
                groups.setdefault(fact["root_type"], [])
                if account_name not in groups[fact["root_type"]]:
                    groups[fact["root_type"]].append(account_name)
        for kind in groups:
            groups[kind] = sorted(groups[kind])[:200]
        centers = frappe.get_all("Cost Center", filters={"company": name}, pluck="name",
                                 order_by="name asc", limit_page_length=200)
        batches = frappe.get_all(BATCH, filters={"company": name},
                                 fields=["name", "cutover_date", "status", "journal_entry"],
                                 order_by="creation desc", limit_page_length=20) if schema_ready() else []
        out.append({
            "company": name, "currency": currency or "", "afn_ready": currency == OPENING_CURRENCY,
            "accounts": groups,
            "paying_accounts": [a for a in groups["Cash"] + groups["Bank"] if a not in counters],
            "cost_centers": centers,
            "default_cost_center": frappe.get_cached_value("Company", name, "cost_center") or "",
            "stock_adjustment_account": frappe.get_cached_value("Company", name, "stock_adjustment_account") or "",
            "batches": [dict(row, cutover_date=str(row.get("cutover_date") or "")) for row in batches],
        })
    return {
        "companies": out, "today": frappe.utils.today(),
        "categories": [{"code": code, "label": label, "side": side, "party": party}
                       for code, (label, side, party, _rule) in core.CATEGORIES.items()],
        "template_headers": core.TEMPLATE_HEADERS,
    }


@frappe.whitelist(methods=["POST"])
def preview_opening_batch(company, cutover_date, equity_account, rows):
    """Validate manual or imported rows and return the full preview."""
    _require_finance_reader()
    require_schema()
    company = require_finance_company(_text(company, "company"))
    _clean, errors, warnings, totals, currency = _preview(
        company, cutover_date, _text(equity_account, "equity account"), _parse_rows(rows))
    return {"company": company, "currency": currency, "errors": errors,
            "warnings": warnings, "totals": _totals_out(totals)}


@frappe.whitelist(methods=["GET"])
def download_opening_template():
    """Downloadable Excel template with example (synthetic) rows."""
    _require_finance_reader()
    try:
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Opening Lines"
        sheet.append(core.TEMPLATE_HEADERS)
        for example in core.template_rows():
            sheet.append([example.get(header, "") for header in core.TEMPLATE_HEADERS])
        guide = workbook.create_sheet("Categories")
        guide.append(["Category", "Label", "Posts To", "Party Type", "Needs"])
        needs = {
            "STUDENT_TUITION_OUTSTANDING": "Due Date, Gross, Already Paid",
            "SALARY_PAYABLE": "Worked Period From/To, Gross, Already Paid",
            "INVENTORY": "Item Code, Warehouse, Quantity, Rate (Gross = Qty x Rate)",
            "CASH_BALANCE": "Gross = counted cash before cutover",
            "BANK_BALANCE": "Gross = bank balance before cutover",
        }
        for code, (label, side, party, _rule) in core.CATEGORIES.items():
            guide.append([code, label, side, party if isinstance(party, str) else " or ".join(party),
                          needs.get(code, "Gross and Already Paid")])
        help_sheet = workbook.create_sheet("Instructions")
        for line in (
            "TOEFL House Opening Balance Template",
            "1. One row per historical obligation or balance, dated BEFORE the cutover date.",
            "2. Gross Amount = amount billed/earned/counted; Already Paid = amount already settled before cutover.",
            "3. Only the outstanding remainder posts, against Opening Balance Equity - never as income or expense.",
            "4. Party must be an existing native Student / Employee / Supplier / Customer record ID.",
            "5. Example rows are synthetic placeholders: delete them and enter the institute's real lines.",
            "6. Import here in the Migration Center to preview totals and errors before anything is saved.",
        ):
            help_sheet.append([line])
        buffer = io.BytesIO()
        workbook.save(buffer)
        frappe.response.filename = "TOEFL_House_Opening_Template.xlsx"
        frappe.response.filecontent = buffer.getvalue()
        frappe.response.type = "download"
        return
    except ImportError:
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=core.TEMPLATE_HEADERS)
        writer.writeheader()
        for example in core.template_rows():
            writer.writerow({header: example.get(header, "") for header in core.TEMPLATE_HEADERS})
        frappe.response.filename = "TOEFL_House_Opening_Template.csv"
        frappe.response.filecontent = output.getvalue().encode("utf-8")
        frappe.response.type = "download"


def _read_import_rows(upload):
    filename = (getattr(upload, "filename", "") or "").lower()
    raw = upload.read()
    if filename.endswith(".csv"):
        text = raw.decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(text)))
    from openpyxl import load_workbook
    workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    sheet = workbook.active
    values = list(sheet.iter_rows(values_only=True))
    if not values:
        return []
    headers = [str(cell or "") for cell in values[0]]
    rows = []
    for values_row in values[1:]:
        rows.append({headers[i]: values_row[i] for i in range(min(len(headers), len(values_row)))})
    return rows


@frappe.whitelist(methods=["POST"])
def import_opening_excel(company, cutover_date, equity_account):
    """Parse an uploaded workbook and return a validated preview (no writes)."""
    _require_finance_reader()
    require_schema()
    company = require_finance_company(_text(company, "company"))
    upload = (frappe.request.files.get("file") or frappe.request.files.get("upload_file")
              or frappe.request.files.get("import_file"))
    if not upload:
        raise frappe.ValidationError("Choose the Excel or CSV file to import")
    try:
        raw_rows = _read_import_rows(upload)
    except frappe.ValidationError:
        raise
    except Exception as exc:
        raise frappe.ValidationError("The file could not be read as Excel/CSV. Download the template and fill it in.") from exc
    mapped, map_errors = core.normalize_import_rows(raw_rows)
    clean, errors, warnings, totals, currency = _preview(
        company, cutover_date, _text(equity_account, "equity account"), mapped)
    jsonable_rows = []
    for row in mapped:
        jsonable_rows.append({
            key: (float(value) if isinstance(value, Decimal) else
                  value.isoformat() if isinstance(value, (date,)) else value)
            for key, value in row.items()})
    return {"company": company, "currency": currency, "rows": jsonable_rows,
            "errors": map_errors + errors, "warnings": warnings, "totals": _totals_out(totals)}


# ---------------------------------------------------------------------------
# Prepare / approve / post / void
# ---------------------------------------------------------------------------

@frappe.whitelist(methods=["POST"])
def prepare_opening_batch(request_key, company, cutover_date, equity_account,
                          cost_center=None, stock_adjustment_account=None, source="Manual", rows=None, notes=None):
    """Create a Draft opening batch from validated manual/imported rows."""
    payload = dict(company=company, cutover_date=cutover_date, equity_account=equity_account,
                   cost_center=cost_center, source=source, notes=notes)

    def work(actor):
        require_schema()
        company_clean = require_finance_company(_text(company, "company"))
        cutover = core.parse_day(cutover_date, "cutover date")
        if cutover > date.fromisoformat(frappe.utils.today()):
            raise frappe.ValidationError("The cutover date cannot be in the future")
        source_clean = _text(source or "Manual", "source", 40)
        if source_clean not in ("Manual", "Excel Import", "Mixed"):
            raise frappe.ValidationError("Source must be Manual, Excel Import or Mixed")
        equity_clean = _text(equity_account, "equity account")
        clean, errors, warnings, totals, currency = _preview(
            company_clean, cutover_date, equity_clean, _parse_rows(rows))
        errors = errors + _duplicate_errors(clean, company_clean)
        if errors:
            raise frappe.ValidationError("Fix the opening lines first: " + "; ".join(
                f"Row {e['row']}: {e['message']}" for e in errors[:5]))
        if any(line["category"] == "INVENTORY" for line in clean):
            adjustment = _optional_text(stock_adjustment_account, "stock adjustment account")
            if not adjustment:
                adjustment = frappe.get_cached_value("Company", company_clean, "stock_adjustment_account") or ""
            if not adjustment or adjustment not in _accounts_map(company_clean):
                raise frappe.ValidationError("Inventory lines need the company's Stock Adjustment account configured on the batch")
        else:
            adjustment = _optional_text(stock_adjustment_account, "stock adjustment account")
        center = _optional_text(cost_center, "cost center")
        lines = []
        for line in clean:
            lines.append({
                "category": line["category"], "party_type": line["party_type"], "party": line["party"],
                "account": line["account"],
                "period_from": line["period_from"] or None, "period_to": line["period_to"] or None,
                "due_date": line["due_date"] or None,
                "gross_amount": float(line["gross_amount"]), "already_paid": float(line["already_paid"]),
                "outstanding_amount": float(line["outstanding"]),
                "historical_payment_date": line["historical_payment_date"] or None,
                "reference_text": line["reference_text"], "item_code": line["item_code"],
                "warehouse": line["warehouse"], "qty": float(line["qty"]), "rate": float(line["rate"]),
                "line_key": line["line_key"], "notes": line["notes"],
            })
        doc = frappe.get_doc({
            "doctype": BATCH, "company": company_clean, "cutover_date": cutover.isoformat(),
            "opening_date": (cutover - timedelta(days=1)).isoformat(), "currency": currency,
            "status": "Draft", "source": source_clean, "equity_account": equity_clean,
            "stock_adjustment_account": adjustment, "cost_center": center,
            "prepared_by": actor, "notes": _optional_text(notes, "notes", 500),
            "journal_debit": float(totals["journal_debit"]), "journal_credit": float(totals["journal_credit"]),
            "equity_plug": float(totals["equity_plug"]), "equity_side": totals["equity_side"],
            "synthetic": record_synthetic_flag(), "lines": lines,
        })
        doc.flags.ignore_permissions = True
        doc.insert(ignore_permissions=True)
        result = dict(_batch_facts(doc), warnings=warnings)
        return result, dict(target=doc.name, after_hash=digest(result))

    return _execute("prepare_opening_batch", request_key, payload, work)


def _locked_batch(name):
    doc = frappe.get_doc(BATCH, _text(name, "opening batch"), for_update=True)
    return doc


@frappe.whitelist(methods=["POST"])
def approve_opening_batch(request_key, batch):
    """Finance Manager (not the preparer) approves a validated draft."""
    def work(actor):
        require_schema()
        doc = _locked_batch(batch)
        if doc.status != "Draft":
            raise frappe.ValidationError("Only a Draft opening batch can be approved")
        if doc.prepared_by == actor:
            raise frappe.PermissionError("A different Finance Manager must approve an opening batch you prepared")
        require_finance_company(doc.company)
        _clean, totals = _revalidate_stored(doc)
        doc.journal_debit = float(totals["journal_debit"])
        doc.journal_credit = float(totals["journal_credit"])
        doc.equity_plug = float(totals["equity_plug"])
        doc.equity_side = totals["equity_side"]
        doc.status = "Approved"
        doc.approved_by = actor
        doc.approved_on = frappe.utils.now_datetime()
        doc.save(ignore_permissions=True)
        result = _batch_facts(doc)
        result.update(status="Approved", approved_by=actor)
        return result, dict(target=doc.name, before_hash=digest({"status": "Draft"}), after_hash=digest(result))

    return _execute("approve_opening_batch", request_key, dict(batch=batch), work)


def _fiscal_year_covers(company, day):
    rows = frappe.db.sql(
        """select fy.name from `tabFiscal Year` fy
           join `tabFiscal Year Company` fyc on fyc.parent = fy.name
           where fyc.company = %s and fy.disabled = 0
             and fy.year_start_date <= %s and fy.year_end_date >= %s limit 1""",
        (company, day, day), as_dict=True)
    return bool(rows)


@frappe.whitelist(methods=["POST"])
def post_opening_batch(request_key, batch):
    """Submit the balanced Opening Entry journal (and stock entry)."""
    def work(actor):
        require_schema()
        doc = _locked_batch(batch)
        if doc.status != "Approved":
            raise frappe.ValidationError("Only an Approved opening batch can be posted. Prepare and approve it first")
        if doc.prepared_by == actor or doc.approved_by != actor:
            raise frappe.PermissionError("The approving Finance Manager must post this batch, not its preparer")
        require_finance_company(doc.company)
        # Serialize company cutover with other batches and tuition issuance.
        frappe.db.sql("select name from `tabCompany` where name=%s for update", (doc.company,))
        dates = frappe.db.sql(
            "select distinct cutover_date from `tabTH Opening Batch` "
            "where company=%s and status='Posted' and name!=%s",
            (doc.company, doc.name), as_dict=True)
        if any(str(row["cutover_date"]) != str(doc.cutover_date) for row in dates):
            raise frappe.ValidationError("Opening batches must share the company's established cutover date")
        currency = _company_currency(doc.company)
        opening_date = str(doc.opening_date)
        if not _fiscal_year_covers(doc.company, opening_date):
            raise frappe.ValidationError(
                f"No enabled Fiscal Year for {doc.company} covers the opening date {opening_date}. Ask the Course Owner to create the fiscal year first; opening balances are never backdated around it")
        if frappe.db.exists(JOURNAL, {"th_opening_batch": doc.name}):
            raise frappe.ValidationError("This batch already has an opening journal; refusing to post it twice")
        clean, totals = _revalidate_stored(doc)
        cost_center = doc.get("cost_center") or expense_commands._cost_center(doc.company)
        for line in clean:
            if line["category"] == "INVENTORY" and line["outstanding"] > 0:
                uom = frappe.db.get_value("Item", line["item_code"], "stock_uom")
                line["stock_uom"] = uom or ""
                if not frappe.db.exists("Warehouse", line["warehouse"]):
                    raise frappe.ValidationError(f"Warehouse '{line['warehouse']}' was not found for an inventory line")
        built = core.build_opening_journal(
            company=doc.company, currency=currency, cutover_date=str(doc.cutover_date),
            equity_account=doc.equity_account, cost_center=cost_center, clean_lines=clean,
            stock_adjustment_account=doc.get("stock_adjustment_account") or "")
        stock_payload = core.build_opening_stock_entry(
            company=doc.company, posting_date=opening_date, clean_lines=clean,
            stock_adjustment_account=doc.get("stock_adjustment_account") or "")
        stock_entry_name = ""
        if stock_payload:
            stock_doc = frappe.get_doc(stock_payload)
            stock_doc.flags.ignore_permissions = True
            stock_doc.insert(ignore_permissions=True)
            stock_doc.flags.ignore_permissions = True
            stock_doc.submit()
            if int(stock_doc.docstatus) != 1:
                raise frappe.ValidationError("The opening stock entry did not post; nothing was recorded")
            stock_entry_name = stock_doc.name
        journal_name = ""
        # A fully paid historical batch is an audit record, not a zero-value
        # accounting transaction. Keep its evidence without a fake voucher.
        if built["journal"]["accounts"]:
            journal_payload = built["journal"]
            journal_payload.update(
                th_opening_batch=doc.name, th_opening_recorder=actor,
                th_opening_synthetic=record_synthetic_flag())
            journal_doc = frappe.get_doc(journal_payload)
            journal_doc.flags.ignore_permissions = True
            journal_doc.insert(ignore_permissions=True)
            journal_doc.flags.ignore_permissions = True
            journal_doc.submit()
            posted = frappe.db.get_value(JOURNAL, journal_doc.name,
                                         ["docstatus", "total_debit", "total_credit", "company"], as_dict=True)
            expected_total = max(totals["journal_debit"], totals["journal_credit"])
            if (not posted or int(posted["docstatus"]) != 1 or posted["company"] != doc.company
                    or Decimal(str(posted["total_debit"])) != Decimal(str(posted["total_credit"]))
                    or Decimal(str(posted["total_debit"])) != expected_total):
                raise frappe.ValidationError("The opening journal did not post exactly as previewed; nothing was recorded")
            journal_name = journal_doc.name
        elif stock_entry_name or any(line["outstanding"] for line in clean):
            raise frappe.ValidationError("Nonzero opening balances require a native journal")
        doc.status = "Posted"
        doc.journal_entry = journal_name
        doc.stock_entry = stock_entry_name
        doc.posted_by = actor
        doc.posted_on = frappe.utils.now_datetime()
        doc.save(ignore_permissions=True)
        result = dict(_batch_facts(doc), status="Posted", journal_entry=journal_name,
                      stock_entry=stock_entry_name,
                      equity_plug=float(totals["equity_plug"]), equity_side=totals["equity_side"])
        return result, dict(target=doc.name, after_hash=digest(result))

    return _execute("post_opening_batch", request_key, dict(batch=batch), work)


@frappe.whitelist(methods=["POST"])
def void_opening_batch(request_key, batch, reason):
    """Cancel a posted opening journal that has no settlements yet."""
    def work(actor):
        require_schema()
        doc = _locked_batch(batch)
        if doc.status != "Posted":
            raise frappe.ValidationError("Only a Posted opening batch can be voided")
        if doc.prepared_by == actor:
            raise frappe.PermissionError("A different Finance Manager must void this opening batch")
        explanation = _text(reason, "void reason", 300)
        if len(explanation) < 5:
            raise frappe.ValidationError("Enter a longer void reason")
        line_names = [line.name for line in doc.get("lines") or []]
        if frappe.db.has_column("Program Enrollment", "th_opening_line") and line_names:
            if frappe.db.exists("Program Enrollment", {"th_opening_line": ("in", line_names)}):
                raise frappe.ValidationError("An imported enrollment references this batch; reconcile it before any reversal.")
        settlements = frappe.db.sql(
            """select name from `tabGL Entry` where against_voucher_type = %s
               and against_voucher in %s and is_cancelled = 0
               and not (voucher_type = 'Journal Entry' and voucher_no = %s) limit 1""",
            (OPENING_LINE, tuple(line_names) or ("",), doc.journal_entry or ""), as_dict=True)
        if settlements:
            raise frappe.ValidationError("Settlements already reference this opening batch; it cannot be voided. Reverse the settlements first through their native journals")
        if doc.get("stock_entry") and frappe.db.get_value("Stock Entry", doc.stock_entry, "docstatus") == 1:
            stock_doc = frappe.get_doc("Stock Entry", doc.stock_entry)
            stock_doc.flags.ignore_permissions = True
            stock_doc.cancel()
        if doc.journal_entry:
            journal_doc = frappe.get_doc(JOURNAL, doc.journal_entry)
            journal_doc.flags.ignore_permissions = True
            journal_doc.cancel()
        elif any(Decimal(str(line.get("outstanding_amount") or 0)) for line in doc.get("lines") or []):
            raise frappe.ValidationError("A nonzero opening batch is missing its journal")
        doc.status = "Void"
        doc.voided_by = actor
        doc.void_reason = explanation
        doc.save(ignore_permissions=True)
        result = dict(_batch_facts(doc), status="Void", voided_by=actor, reason=explanation)
        return result, dict(target=doc.name, after_hash=digest(result))

    return _execute("void_opening_batch", request_key, dict(batch=batch, reason=reason), work)


# ---------------------------------------------------------------------------
# Remaining balances and settlements (GL-derived, automatic carry-forward)
# ---------------------------------------------------------------------------

def _settled_by_line(line_names):
    if not line_names:
        return {}
    rows = frappe.db.sql(
        """select against_voucher as ref, coalesce(sum(debit), 0) as debit,
                  coalesce(sum(credit), 0) as credit
           from `tabGL Entry` where against_voucher_type = %s
             and against_voucher in %s and is_cancelled = 0
           group by against_voucher""",
        (OPENING_LINE, tuple(line_names)), as_dict=True)
    return {row["ref"]: (Decimal(str(row["debit"] or 0)), Decimal(str(row["credit"] or 0))) for row in rows}


def opening_lines_remaining(company, categories=None, party_type=None, party=None, account=None):
    """Posted opening lines with GL-derived remaining outstanding."""
    if not schema_ready():
        return []
    filters = {"company": company, "status": "Posted"}
    batches = frappe.get_all(BATCH, filters=filters,
                             fields=["name", "cutover_date", "journal_entry"], limit_page_length=51)
    if len(batches) > 50:
        raise frappe.ValidationError("Opening batch read exceeds the safe scope; reconcile before continuing")
    if not batches:
        return []
    batch_names = [row["name"] for row in batches]
    cutover_by_batch = {row["name"]: str(row["cutover_date"]) for row in batches}
    line_filters = {"parenttype": BATCH, "parent": ("in", batch_names)}
    if categories:
        line_filters["category"] = ("in", list(categories))
    if party_type:
        line_filters["party_type"] = party_type
    if party:
        line_filters["party"] = party
    if account:
        line_filters["account"] = account
    lines = frappe.get_all(LINE, filters=line_filters,
                           fields=["name", "parent", "category", "party_type", "party", "account",
                                   "period_from", "period_to", "due_date", "gross_amount",
                                   "already_paid", "outstanding_amount", "reference_text", "line_key"],
                           order_by="idx asc", limit_page_length=5001)
    if len(lines) > 5000:
        raise frappe.ValidationError("Opening line read exceeds the safe scope; reconcile before continuing")
    settled = _settled_by_line([row["name"] for row in lines])
    out = []
    for row in lines:
        snapshot = Decimal(str(row.get("outstanding_amount") or 0))
        debit, credit = settled.get(row["name"], (Decimal("0"), Decimal("0")))
        side = core.CATEGORIES.get(row["category"], ("", "debit"))[1]
        applied = debit if side == "credit" else credit
        remaining = snapshot - applied
        if remaining < 0:
            raise frappe.ValidationError("Opening settlements exceed a line's outstanding; reconcile the native ledger before continuing")
        out.append({
            "reference_name": row["name"], "batch": row["parent"],
            "cutover_date": cutover_by_batch.get(row["parent"], ""),
            "category": row["category"], "party_type": row.get("party_type") or "",
            "party": row.get("party") or "", "account": row["account"],
            "period_from": str(row.get("period_from") or "")[:10] if row.get("period_from") else "",
            "period_to": str(row.get("period_to") or "")[:10] if row.get("period_to") else "",
            "due_date": str(row.get("due_date") or "")[:10] if row.get("due_date") else "",
            "gross_amount": Decimal(str(row.get("gross_amount") or 0)),
            "already_paid": Decimal(str(row.get("already_paid") or 0)),
            "outstanding": remaining, "snapshot_outstanding": snapshot,
            "settled": applied, "line_key": row.get("line_key") or "",
        })
    return out


@frappe.whitelist(methods=["GET"])
def opening_batch_facts(batch):
    """Batch header plus per-line remaining balances for the Center page."""
    _require_finance_reader()
    require_schema()
    doc = frappe.get_doc(BATCH, _text(batch, "opening batch"))
    require_finance_company(doc.company)
    remaining = {}
    if doc.status == "Posted":
        for line in opening_lines_remaining(doc.company):
            if line["batch"] == doc.name:
                remaining[line["reference_name"]] = line
    lines = []
    for line in doc.get("lines") or []:
        current = remaining.get(line.name)
        lines.append({
            "name": line.name, "category": line.category, "party_type": line.get("party_type") or "",
            "party": line.get("party") or "", "account": line.account,
            "gross_amount": float(line.gross_amount or 0), "already_paid": float(line.already_paid or 0),
            "opening_outstanding": float(line.outstanding_amount or 0),
            "remaining_outstanding": float(current["outstanding"]) if current else float(line.outstanding_amount or 0),
            "settled": float(current["settled"]) if current else 0.0,
            "period_from": str(line.period_from) if line.get("period_from") else "",
            "period_to": str(line.period_to) if line.get("period_to") else "",
            "due_date": str(line.due_date) if line.get("due_date") else "",
            "reference_text": line.get("reference_text") or "",
        })
    return dict(_batch_facts(doc), lines=lines)


def _payable_fact(name, company):
    doc = frappe.db.get_value(ACCOUNT, name,
                              ["name", "company", "root_type", "account_type", "is_group",
                               "disabled", "account_currency", "account_name"], as_dict=True)
    currency = _company_currency(company)
    if (not doc or doc.company != company or doc.root_type != "Liability" or doc.account_type != "Payable"
            or int(doc.is_group or 0) or int(doc.disabled or 0)
            or (doc.account_currency or currency) != currency):
        raise frappe.ValidationError("Choose the active leaf Payable liability account of this company and currency")
    return doc


def _submit_settlement_journal(*, company, posting_date, voucher_type, legs, actor, remark, reference=None, batch=None):
    payload = {
        "doctype": JOURNAL, "company": company, "posting_date": posting_date,
        "voucher_type": voucher_type, "multi_currency": 0, "docstatus": 0,
        "user_remark": remark, "th_opening_recorder": actor,
        "th_opening_synthetic": record_synthetic_flag(), "accounts": legs,
    }
    if batch:
        payload["th_opening_batch"] = batch
    if reference:
        payload.update(cheque_no=reference, cheque_date=posting_date)
    doc = frappe.get_doc(payload)
    doc.flags.ignore_permissions = True
    doc.insert(ignore_permissions=True)
    doc.flags.ignore_permissions = True
    doc.submit()
    posted = frappe.db.get_value(JOURNAL, doc.name, ["docstatus", "total_debit", "total_credit"], as_dict=True)
    if not posted or int(posted["docstatus"]) != 1 \
            or Decimal(str(posted["total_debit"])) != Decimal(str(posted["total_credit"])):
        raise frappe.ValidationError("The settlement journal did not post exactly; nothing was recorded")
    return doc


@frappe.whitelist(methods=["POST"])
def pay_opening_salary(request_key, employee, company, payable_account, source_account,
                       cost_center, posting_date, amount, reference=None):
    """Pay salary arrears FIFO across opening lines and native Payroll Entries."""
    payload = dict(employee=employee, company=company, payable_account=payable_account,
                   source_account=source_account, cost_center=cost_center,
                   posting_date=posting_date, amount=amount, reference=reference)

    def work(actor):
        require_schema()
        company_clean = require_finance_company(_text(company, "company"))
        currency = _company_currency(company_clean)
        employee_clean = _text(employee, "employee")
        frappe.db.sql("select name from `tabEmployee` where name=%s for update", (employee_clean,))
        if frappe.db.get_value("Employee", employee_clean, "company") != company_clean:
            raise frappe.ValidationError("Select an employee of this company")
        posted = expense_commands._posting_date(posting_date, frappe.utils.today())
        payable = _payable_fact(_text(payable_account, "payable account"), company_clean)
        source_doc = expense_commands.paying_account(_text(source_account, "paying account"), company_clean)
        source = dict(source_doc, reception_counter=False)
        center = _text(cost_center, "cost center")
        native_periods = frappe.get_all(
            "Payroll Entry",
            filters={"company": company_clean, "payroll_payable_account": payable["name"], "docstatus": 1},
            fields=["name", "company", "payroll_payable_account", "start_date", "end_date", "docstatus"],
            order_by="end_date asc", limit_page_length=MAX_GL_ROWS + 1)
        if len(native_periods) > MAX_GL_ROWS:
            raise frappe.ValidationError("Payroll history for this account exceeds the safety limit; narrow the account")
        opening_periods = []
        for line in opening_lines_remaining(company_clean, categories=["SALARY_PAYABLE"],
                                            party_type="Employee", party=employee_clean,
                                            account=payable["name"]):
            if line["period_from"] and line["period_to"]:
                opening_periods.append({
                    "reference_type": OPENING_LINE, "reference_name": line["reference_name"],
                    "company": company_clean, "account": payable["name"],
                    "worked_from": line["period_from"], "worked_to": line["period_to"], "docstatus": 1,
                })
        ledger = frappe.get_all(
            GL, filters={"company": company_clean, "account": payable["name"], "party_type": "Employee",
                         "party": employee_clean, "is_cancelled": 0, "posting_date": ("<=", posted)},
            fields=["name", "company", "account", "account_currency", "party_type", "party",
                    "posting_date", "against_voucher_type", "against_voucher", "voucher_type",
                    "voucher_no", "debit", "credit", "is_cancelled", "cost_center", "project", "finance_book"],
            order_by="posting_date asc, name asc", limit_page_length=MAX_GL_ROWS + 1)
        if len(ledger) > MAX_GL_ROWS:
            raise frappe.ValidationError("Payroll ledger history exceeds the safety limit; reconcile in a narrower account")
        if source.get("account_type") == "Cash":
            expense_commands._require_cash_cover(source["name"], company_clean, posted,
                                                 core.exact_money(amount, "settlement amount"), frappe.utils.today())
        from toefl_house.finance.payroll_settlement_draft import build_settlement_draft
        try:
            draft = build_settlement_draft(
                employee=employee_clean, company=company_clean, currency=currency,
                payable=dict(payable), source=source, cost_center=center,
                posting_date=posted, payment=amount, periods=native_periods + opening_periods,
                ledger=ledger, custom_dimensions=[],
                reference=_optional_text(reference, "payment reference") or None)
        except ValueError as exc:
            raise frappe.ValidationError(str(exc)) from exc
        journal_payload = draft["journal"]
        journal_payload.update(th_opening_recorder=actor, th_opening_synthetic=record_synthetic_flag())
        doc = frappe.get_doc(journal_payload)
        doc.flags.ignore_permissions = True
        doc.insert(ignore_permissions=True)
        doc.flags.ignore_permissions = True
        doc.submit()
        posted_row = frappe.db.get_value(JOURNAL, doc.name, ["docstatus", "total_debit", "total_credit"], as_dict=True)
        if not posted_row or int(posted_row["docstatus"]) != 1 \
                or Decimal(str(posted_row["total_debit"])) != Decimal(str(draft["total"])):
            raise frappe.ValidationError("The salary settlement journal did not post exactly; nothing was paid")
        allocations = [{
            "reference_type": item.get("reference_type") or PAYROLL_ENTRY,
            "reference_name": item["reference_name"], "amount": float(item["proposed"]),
            "remaining_after": float(item["remaining_after_proposal"]),
        } for item in draft["allocation"] if item["proposed"]]
        result = {"journal": doc.name, "employee": employee_clean, "company": company_clean,
                  "payable": payable["name"], "paid_from": source["name"], "posting_date": posted,
                  "currency": currency, "total": float(draft["total"]), "allocations": allocations,
                  "status": "Posted"}
        return result, dict(target=doc.name, after_hash=digest(result))

    return _execute("pay_opening_salary", request_key, payload, work)


def _settle_opening_lines(*, actor, company, categories, party_type, party, account_name,
                          source_name, posting_date, amount, reference, kind, remark):
    """Shared FIFO settlement for tuition collection and payable payment."""
    currency = _company_currency(company)
    posted = expense_commands._posting_date(posting_date, frappe.utils.today())
    lines = [line for line in opening_lines_remaining(
        company, categories=categories, party_type=party_type, party=party, account=account_name)
        if line["outstanding"] > 0]
    if not lines:
        raise frappe.ValidationError("No outstanding opening balance remains for this party and account")
    plan = core.allocate_settlement(lines, amount)
    for allocation in plan["allocations"]:
        if allocation["allocated"]:
            line = next(item for item in lines if item["reference_name"] == allocation["reference_name"])
            if posted < line["cutover_date"]:
                raise frappe.ValidationError("A settlement cannot be dated before the opening cutover date")
    source_doc = expense_commands.paying_account(_text(source_name, "paying account"), company)
    total = plan["total"]
    if source_doc["account_type"] == "Cash" and kind == "pay":
        expense_commands._require_cash_cover(source_doc["name"], company, posted, total, frappe.utils.today())
    if source_doc["account_type"] == "Bank" and not (reference or "").strip():
        raise frappe.ValidationError("A bank settlement requires a transfer reference")
    legs = []
    by_ref = {line["reference_name"]: line for line in lines}
    batch = ""
    for allocation in plan["allocations"]:
        value = allocation["allocated"]
        if not value:
            continue
        line = by_ref[allocation["reference_name"]]
        batch = batch or line["batch"]
        party_leg = {
            "account": account_name, "party_type": party_type, "party": party,
            "reference_type": OPENING_LINE, "reference_name": allocation["reference_name"],
            "cost_center": "", "exchange_rate": 1,
        }
        if kind == "collect":
            party_leg.update(debit_in_account_currency=0, credit_in_account_currency=float(value))
        else:
            party_leg.update(debit_in_account_currency=float(value), credit_in_account_currency=0)
        legs.append(party_leg)
    center = expense_commands._cost_center(company)
    for leg in legs:
        leg["cost_center"] = center
    if kind == "collect":
        legs.insert(0, {"account": source_doc["name"],
                        "debit_in_account_currency": float(total), "credit_in_account_currency": 0,
                        "cost_center": center, "exchange_rate": 1})
    else:
        legs.append({"account": source_doc["name"],
                     "debit_in_account_currency": 0, "credit_in_account_currency": float(total),
                     "cost_center": center, "exchange_rate": 1})
    voucher_type = "Cash Entry" if source_doc["account_type"] == "Cash" else "Bank Entry"
    doc = _submit_settlement_journal(
        company=company, posting_date=posted, voucher_type=voucher_type, legs=legs,
        actor=actor, remark=remark,
        reference=_optional_text(reference, "payment reference") or None, batch=batch or None)
    allocations = [{"reference_name": item["reference_name"], "amount": float(item["allocated"]),
                    "remaining_after": float(item["remaining_after"])}
                   for item in plan["allocations"] if item["allocated"]]
    return {"journal": doc.name, "company": company, "party_type": party_type, "party": party,
            "account": account_name, "paid_through": source_doc["name"], "posting_date": posted,
            "currency": currency, "total": float(total), "allocations": allocations,
            "total_outstanding_after": float(plan["total_outstanding_after"]), "status": "Posted"}


@frappe.whitelist(methods=["POST"])
def collect_opening_tuition(request_key, student, company, receivable_account, cash_account,
                            posting_date, amount, reference=None):
    """Collect historical tuition arrears FIFO; receipt = the journal."""
    payload = dict(student=student, company=company, receivable_account=receivable_account,
                   cash_account=cash_account, posting_date=posting_date, amount=amount, reference=reference)

    def work(actor):
        require_schema()
        company_clean = require_finance_company(_text(company, "company"))
        student_clean = _text(student, "student")
        if not frappe.db.exists("Student", student_clean):
            raise frappe.ValidationError("Select an existing native Student record")
        frappe.db.sql("select name from `tabStudent` where name=%s for update", (student_clean,))
        account_name = _text(receivable_account, "receivable account")
        fact = frappe.db.get_value(ACCOUNT, account_name,
                                   ["name", "company", "root_type", "account_type", "is_group", "disabled", "account_currency"],
                                   as_dict=True)
        currency = _company_currency(company_clean)
        if (not fact or fact["company"] != company_clean or fact["root_type"] != "Asset"
                or fact["account_type"] != "Receivable" or int(fact["is_group"] or 0)
                or int(fact["disabled"] or 0) or (fact["account_currency"] or currency) != currency):
            raise frappe.ValidationError("Choose the active leaf Student Receivable account of this company and currency")
        result = _settle_opening_lines(
            actor=actor, company=company_clean, categories=["STUDENT_TUITION_OUTSTANDING"],
            party_type="Student", party=student_clean, account_name=account_name,
            source_name=cash_account, posting_date=posting_date, amount=amount,
            reference=reference, kind="collect",
            remark=f"Opening tuition collection for {student_clean}")
        return result, dict(target=result["journal"], after_hash=digest(result))

    return _execute("collect_opening_tuition", request_key, payload, work)


@frappe.whitelist(methods=["POST"])
def pay_opening_payable(request_key, supplier, company, payable_account, source_account,
                        posting_date, amount, reference=None):
    """Pay a historical supplier/other payable FIFO against its opening lines."""
    payload = dict(supplier=supplier, company=company, payable_account=payable_account,
                   source_account=source_account, posting_date=posting_date, amount=amount, reference=reference)

    def work(actor):
        require_schema()
        company_clean = require_finance_company(_text(company, "company"))
        supplier_clean = _text(supplier, "supplier")
        if not frappe.db.exists("Supplier", supplier_clean):
            raise frappe.ValidationError("Select an existing native Supplier record")
        account_name = _text(payable_account, "payable account")
        _payable_fact(account_name, company_clean)
        result = _settle_opening_lines(
            actor=actor, company=company_clean,
            categories=["SUPPLIER_PAYABLE", "UNPAID_EXPENSE", "OTHER_LIABILITY"],
            party_type="Supplier", party=supplier_clean, account_name=account_name,
            source_name=source_account, posting_date=posting_date, amount=amount,
            reference=reference, kind="pay",
            remark=f"Opening payable settlement for {supplier_clean}")
        return result, dict(target=result["journal"], after_hash=digest(result))

    return _execute("pay_opening_payable", request_key, payload, work)
