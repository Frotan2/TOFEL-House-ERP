"""Opening Balance & Migration Center section for the Finance Desk.

Read-only projection: batch status facts and a link to the Migration
Center page. The desk never prepares, approves or posts a batch; those
actions live behind the guarded commands on the Center page itself.
"""
import frappe

from toefl_house.desk import project_rows, section

BATCH = "TH Opening Batch"
BATCH_FIELDS = [
    "name", "company", "cutover_date", "status", "source", "journal_entry",
    "prepared_by", "approved_by", "posted_by", "creation",
]
NEXT_BY_STATUS = {
    "Draft": ("Awaiting Finance Manager approval", "Finance Manager"),
    "Approved": ("Ready to post the Opening Entry journal", "Finance Manager"),
    "Posted": ("Opening evidence finalized; any nonzero balances reconcile with the ledger", "Finance Officer"),
    "Void": ("Voided; prepare a corrected batch if needed", "Finance Officer"),
}


def opening_schema_ready():
    try:
        return bool(frappe.db.exists("DocType", BATCH))
    except Exception:
        return False


def finance_sections():
    if not opening_schema_ready():
        return []
    try:
        batches = project_rows("finance", BATCH, BATCH_FIELDS,
                               filters={}, order_by="creation desc", limit=25)
    except Exception:
        return []
    items = []
    for row in batches:
        nxt, role = NEXT_BY_STATUS.get(row.get("status") or "", ("Open the Migration Center", "Finance Officer"))
        items.append({
            "id": row["name"], "person": row.get("company") or row["name"],
            "detail": f"Cutover {row.get('cutover_date') or ''} · {row.get('status') or ''} · {row.get('source') or ''}",
            "status": row.get("status") or "",
            "stage": "Opening balances",
            "stage_definition": "Historical balances migrated at cutover into the native ledger as an Opening Entry journal.",
            "next": nxt, "next_role": role, "waiting_since": row.get("creation"),
            "drill": {"slug": "th-opening-centre"},
        })
    posted = sum(1 for row in batches if row.get("status") == "Posted")
    facts = [
        {"label": "Opening batches", "value": len(batches),
         "definition": "Migration batches in your company scope. Nonzero posted balances are in the native ledger; fully settled batches preserve audit evidence."},
        {"label": "Posted batches", "value": posted,
         "definition": "Finalized migration batches, including fully settled audit-only batches."},
    ]
    links = [{
        "title": "Opening Balance and Migration Center",
        "slug": "th-opening-centre",
    }]
    return [
        section("opening-facts", "Opening balance facts", "facts", facts=facts,
                empty_title="No opening batches yet",
                empty_body="Posted opening batches appear here with their cutover dates."),
        section("opening-balances", "Opening balances and migration", "queue", items=items,
                empty_title="No opening batch yet",
                empty_body="Open the Migration Center to migrate existing students, salary arrears, cash, debts and stock at your cutover date. Nothing historical is counted as new income or expense.",
                notes="Preparation, approval and posting happen in the Migration Center with separation of duties."),
        section("opening-centre-links", "Migration Center", "links", items=links,
                empty_title="Migration Center unavailable",
                empty_body="A Finance Officer or Finance Manager login is required."),
    ]
