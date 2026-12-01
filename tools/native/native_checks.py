"""Real native DB/controller/HTTP acceptance on isolated synthetic sites only."""
import concurrent.futures
from datetime import date, timedelta
import hashlib
import json
import math
import os
import re
from pathlib import Path
import tempfile
import time
import traceback
from unittest.mock import patch
from urllib.parse import quote


HEALTH_ITEM_FIELDS = {"id", "person", "detail", "status", "stage", "stage_definition",
                      "next", "next_role", "waiting_since"}


def validate_health_projection(items, forbidden_values=(), required_identities=()):
    """Allow explanatory help, but reject private fields and native body values."""
    if not isinstance(items, list):
        raise ValueError("Native health items must be a list")
    for item in items:
        if not isinstance(item, dict) or set(item) != HEALTH_ITEM_FIELDS:
            raise ValueError("Native health item contains unexpected or private fields")
        if (any(not isinstance(item[key], str) for key in HEALTH_ITEM_FIELDS - {"waiting_since"})
                or not isinstance(item["waiting_since"], (str, date, type(None)))):
            raise ValueError("Native health items must contain count-and-identity text only")
        if item["id"].startswith("condition:"):
            definition = item["stage_definition"].lower()
            if (item["stage"] != "Alert condition" or item["status"] != "observed"
                    or item["next_role"] != "General Manager" or "generated" not in definition
                    or "never delivered" not in definition
                    or not re.search(r"\bno (?:alert )?receiver\b", definition)):
                raise ValueError("Native alert condition does not preserve the delivery boundary")
    identities = {item["id"] for item in items}
    if not set(required_identities).issubset(identities):
        raise ValueError("Native health source identities were not observed")
    projected_text = [value for item in items for value in item.values() if isinstance(value, str)]
    if any(not isinstance(value, str) or not value for value in forbidden_values):
        raise ValueError("Native health private controls must be nonempty strings")
    if any(private in value for private in forbidden_values for value in projected_text):
        raise ValueError("Native health projection leaked a private native value")
    return {"items_verified": len(items), "private_fields_absent": True,
            "private_values_absent": True, "source_identities_observed": len(set(required_identities))}


def seed_health_privacy_controls(frappe):
    """Keep real private error/job controls only in this synthetic native site."""
    from rq.job import Job, JobStatus
    from rq.results import Result
    from toefl_house import security as health_security
    from frappe.core.doctype.rq_job.rq_job import serialize_job
    from frappe.utils.background_jobs import get_queue

    if (health_security.site_mode() != health_security.SYNTHETIC or frappe.local.site not in (
            "placement-test.localhost", "placement-second.localhost")
            or frappe.conf.get("toefl_house_production_active")):
        raise RuntimeError("Native health controls require an isolated synthetic site")
    token = hashlib.sha256(os.urandom(32)).hexdigest()
    private_error = "SYN_PRIVATE_ERROR_BODY_" + token
    private_trace = "SYN_PRIVATE_JOB_TRACE_" + token
    private_arguments = "SYN_PRIVATE_JOB_ARGUMENTS_" + token
    error = frappe.get_doc({"doctype": "Error Log", "method": "SYN native health privacy control",
                            "error": private_error, "seen": 0}).insert()
    queue = get_queue("default")
    job = Job.create("frappe.utils.background_jobs.execute_job", connection=queue.connection,
                     id=frappe.local.site + "||native-health-" + token, origin=queue.name,
                     kwargs={"site": frappe.local.site, "user": "Administrator",
                             "job_name": "SYN native health privacy control",
                             "kwargs": {"synthetic_private_argument": private_arguments}},
                     status=JobStatus.FAILED, timeout=60, failure_ttl=86400)
    job.started_at = job.created_at
    job.ended_at = job.created_at
    assert not queue.connection.exists(job.key), "Refusing to replace a native job"
    job.save()
    queue.failed_job_registry.add(job, ttl=86400, exc_string=private_trace)
    Result.create(job, Result.Type.FAILED, ttl=86400, exc_string=private_trace)
    # Verify the native authorities actually retain the private controls.
    # Nothing is enqueued or executed, and no existing job or row is changed.
    assert frappe.db.get_value("Error Log", error.name, "error") == private_error
    native_job = serialize_job(Job.fetch(job.id, connection=queue.connection))
    assert native_job.exc_info == private_trace and private_arguments in native_job.arguments
    frappe.db.commit()
    return {"identities": (error.name, job.id),
            "private_values": (private_error, private_trace, private_arguments)}


def previous_fixture_teaching_day(reference):
    """Past attendance fixture within seven days, respecting the Friday holiday."""
    candidate = date.fromisoformat(str(reference)) - timedelta(days=1)
    while candidate.weekday() == 4:
        candidate -= timedelta(days=1)
    return candidate.isoformat()


ROLE_PAGE_API = '/api/method/frappe.desk.desk_page.getpage'
ROLE_PAGE_CSS = '/assets/toefl_house/css/th_design_system.css'
ROLE_PAGE_CASES = {
    'th-reception-desk': ('receptionist', 'toefl_house.desk.reception.work'),
    'th-academic-desk': ('academic_manager', 'toefl_house.desk.academic.work'),
    'th-finance-desk': ('finance_manager', 'toefl_house.desk.finance.work'),
    'th-operations-desk': ('general_manager', 'toefl_house.desk.operations.work'),
    'th-owner-cockpit': ('course_owner', 'toefl_house.desk.owner.cockpit'),
    'th-academic-setup': ('course_owner', 'toefl_house.desk.setup.work'),
    'th-teacher-desk': ('teacher_one', 'toefl_house.desk.teacher.work'),
    'th-configuration': ('course_owner', 'toefl_house.desk.configuration.work'),
}
CONFIGURATION_API = '/api/method/toefl_house.desk.configuration.work'
CONFIGURATION_DENIED_USERS = tuple('synthetic-' + label.replace('_', '-') + '@example.test' for label in (
    'receptionist', 'academic_manager', 'finance_manager', 'general_manager', 'teacher_one',
    'outsider', 'academic_scheduler', 'finance_officer', 'teaching_scheduler')) + ('Guest',)
CONFIGURATION_SECTIONS = {'academic', 'owner-policies', 'backup-recovery', 'student-guardian', 'operations', 'system-readiness'}
BOOK_INVOICE_API = '/api/resource/Sales%20Invoice'
BOOK_PAYMENT_API = '/api/resource/Payment%20Entry'
BOOK_SUBMIT_API = '/api/method/frappe.client.submit'
BOOK_PAYMENT_BUILDER = '/api/method/erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry'
BOOK_RETURN_BUILDER = '/api/method/erpnext.accounts.doctype.sales_invoice.sales_invoice.make_sales_return'


def seed_native_party_types(frappe):
    """Restore the pinned wizard's accounting prerequisites on the synthetic site."""
    from erpnext.setup.setup_wizard.operations.install_fixtures import get_preset_records

    for record in get_preset_records('Afghanistan'):
        if record.get('doctype') != 'Party Type':
            continue
        party_type = record['party_type']
        if not frappe.db.exists('Party Type', party_type):
            frappe.get_doc(dict(record)).insert()
        actual = frappe.db.get_value('Party Type', party_type, 'account_type')
        if actual != record['account_type']:
            raise ValueError(f'Native Party Type {party_type}: expected {record["account_type"]}, got {actual}')


def validate_configuration_http(observation, denied=False):
    def require(condition):
        if not condition:
            raise ValueError('Invalid Configuration HTTP evidence')
    require(isinstance(observation, dict))
    require(observation.get('method') == 'GET' and observation.get('endpoint') == CONFIGURATION_API)
    if denied:
        rows = observation.get('denials')
        require(isinstance(rows, list) and len(rows) == len(CONFIGURATION_DENIED_USERS))
        seen = set()
        for row in rows:
            require(isinstance(row, dict) and isinstance(row.get('user'), str))
            require(row['user'] in CONFIGURATION_DENIED_USERS and row['user'] not in seen)
            seen.add(row['user'])
            require(row.get('http_status') == 403 and row.get('exc_type') == 'PermissionError')
            require(row.get('docs') == [] and not isinstance(row.get('message'), (dict, list)))
        require(seen == set(CONFIGURATION_DENIED_USERS))
        return
    require(observation.get('user') == 'synthetic-course-owner@example.test' and observation.get('http_status') == 200)
    message = observation.get('message')
    require(isinstance(message, dict) and message.get('desk') == 'th-configuration')
    sections = message.get('sections')
    require(isinstance(sections, list))
    seen = set()
    for section in sections:
        require(isinstance(section, dict) and isinstance(section.get('id'), str))
        require(section['id'] not in seen and isinstance(section.get('title'), str))
        seen.add(section['id'])
        require(section.get('kind') in ('queue', 'facts', 'links'))
        require(isinstance(section.get('facts' if section['kind'] == 'facts' else 'items'), list))
    require(CONFIGURATION_SECTIONS <= seen)


def native_book_state(frappe, context):
    def balance(account, party=None):
        where = 'company=%s and account=%s and is_cancelled=0'
        args = [context['company'], account]
        if party:
            where += " and party_type='Customer' and party=%s"
            args.append(party)
        return float(frappe.db.sql('select coalesce(sum(debit-credit),0) from `tabGL Entry` where ' + where, args)[0][0])
    stock = frappe.db.get_value('Bin', {'item_code': context['item'], 'warehouse': context['warehouse']},
                                ['actual_qty', 'stock_value'], as_dict=True)
    assert stock and stock.actual_qty is not None and stock.stock_value is not None, 'Missing book stock snapshot'
    return {'cash': balance(context['accounts']['cash']),
            'customer': balance(context['accounts']['receivable'], context['customer']),
            'stock_qty': float(stock.actual_qty), 'stock_value': float(stock.stock_value)}


def collect_book_reconciliation(frappe, context, documents, stages):
    docs = {key: frappe.get_doc('Sales Invoice' if key in ('sale', 'return') else 'Payment Entry', name)
            for key, name in documents.items()}
    result = dict(context, documents=dict(documents), stages=dict(stages),
                  document_status={key: int(doc.docstatus) for key, doc in docs.items()},
                  invoice_totals={key: float(docs[key].grand_total) for key in ('sale', 'return')},
                  outstanding={key: float(docs[key].outstanding_amount) for key in ('sale', 'return')},
                  gl_entries={}, stock_entries={}, payment_details={})
    for key, doc in docs.items():
        result['gl_entries'][key] = frappe.get_all('GL Entry',
            filters={'voucher_type': doc.doctype, 'voucher_no': doc.name, 'is_cancelled': 0},
            fields=['company', 'voucher_type', 'voucher_no', 'account', 'party_type', 'party', 'debit', 'credit', 'is_cancelled'])
        for row in result['gl_entries'][key]:
            row['debit'], row['credit'] = float(row['debit']), float(row['credit'])
        if key in ('sale', 'return'):
            result['stock_entries'][key] = frappe.get_all('Stock Ledger Entry',
                filters={'voucher_type': 'Sales Invoice', 'voucher_no': doc.name, 'is_cancelled': 0},
                fields=['voucher_no', 'item_code', 'warehouse', 'actual_qty', 'stock_value_difference', 'is_cancelled'])
            for row in result['stock_entries'][key]:
                row['actual_qty'], row['stock_value_difference'] = float(row['actual_qty']), float(row['stock_value_difference'])
        else:
            result['payment_details'][key] = {
                'payment_type': doc.payment_type, 'party_type': doc.party_type, 'party': doc.party,
                'paid_from': doc.paid_from, 'paid_to': doc.paid_to,
                'paid_amount': float(doc.paid_amount), 'received_amount': float(doc.received_amount),
                'references': [{'reference_doctype': row.reference_doctype, 'reference_name': row.reference_name,
                                'allocated_amount': float(row.allocated_amount)} for row in doc.references]}
    validate_book_reconciliation(result)
    return result


def validate_book_reconciliation(observation):
    """Recompute conservation from actual voucher/account and stage receipts."""
    def require(condition):
        if not condition:
            raise ValueError('Invalid book accounting reconciliation')
    def number(value):
        require(not isinstance(value, bool) and isinstance(value, (int, float)))
        require(math.isfinite(value))
        return float(value)
    def close(actual, expected):
        require(abs(number(actual) - expected) < 0.005)
    require(isinstance(observation, dict))
    require(observation.get('user') == 'synthetic-book-seller@example.test')
    for key in ('company', 'currency', 'customer', 'item', 'warehouse'):
        require(isinstance(observation.get(key), str) and bool(observation[key]))
    amount, qty = number(observation.get('amount')), number(observation.get('quantity'))
    require(amount > 0 and qty > 0)
    close(amount, qty * number(observation.get('unit_price')))
    value = qty * number(observation.get('unit_cost'))
    require(value > 0)
    accounts, documents = observation.get('accounts'), observation.get('documents')
    require(isinstance(accounts, dict) and set(accounts) == {'cash', 'receivable', 'income'})
    require(all(isinstance(account, str) and account for account in accounts.values()) and len(set(accounts.values())) == 3)
    require(isinstance(documents, dict) and set(documents) == {'sale', 'payment', 'return', 'refund'})
    require(all(isinstance(name, str) and name for name in documents.values()) and len(set(documents.values())) == 4)
    require(observation.get('document_status') == dict.fromkeys(documents, 1))
    totals, outstanding = observation.get('invoice_totals'), observation.get('outstanding')
    require(isinstance(totals, dict) and isinstance(outstanding, dict))
    for key, sign in (('sale', 1), ('return', -1)):
        close(totals.get(key), sign * amount)
        close(outstanding.get(key), 0)
    stages = observation.get('stages')
    require(isinstance(stages, dict) and isinstance(stages.get('baseline'), dict))
    baseline = stages['baseline']
    for stage, offsets in (('sale', (0, amount, -qty, -value)), ('payment', (amount, 0, -qty, -value)),
                           ('return', (amount, -amount, 0, 0)), ('refund', (0, 0, 0, 0))):
        require(isinstance(stages.get(stage), dict))
        for field, delta in zip(('cash', 'customer', 'stock_qty', 'stock_value'), offsets):
            close(stages[stage].get(field), number(baseline.get(field)) + delta)
    gl = observation.get('gl_entries')
    require(isinstance(gl, dict))
    posting = {'sale': {'receivable': amount, 'income': -amount},
               'payment': {'cash': amount, 'receivable': -amount},
               'return': {'income': amount, 'receivable': -amount},
               'refund': {'receivable': amount, 'cash': -amount}}
    for key, expected in posting.items():
        rows = gl.get(key)
        require(isinstance(rows, list) and bool(rows))
        actual = {}
        for row in rows:
            require(isinstance(row, dict) and row.get('is_cancelled') == 0)
            require(row.get('company') == observation['company'] and row.get('voucher_no') == documents[key])
            require(row.get('voucher_type') == ('Sales Invoice' if key in ('sale', 'return') else 'Payment Entry'))
            account = row.get('account')
            require(account in {accounts[role] for role in expected})
            if account == accounts['receivable']:
                require(row.get('party_type') == 'Customer' and row.get('party') == observation['customer'])
            debit, credit = number(row.get('debit')), number(row.get('credit'))
            # A net balance alone would also accept a forged row that posts
            # both sides (or uses negative debits/credits). Real ERPNext GL
            # entries in this tax-free book cycle must be one-sided and the
            # posting direction must match the exact account role.
            require(debit >= 0 and credit >= 0 and (debit > 0) != (credit > 0))
            direction = {accounts[role]: value for role, value in expected.items()}[account]
            require((debit > 0) == (direction > 0))
            actual[account] = actual.get(account, 0) + debit - credit
        require(set(actual) == {accounts[role] for role in expected})
        for role, expected_amount in expected.items():
            close(actual[accounts[role]], expected_amount)
        close(sum(actual.values()), 0)
    stock = observation.get('stock_entries')
    require(isinstance(stock, dict))
    for key, sign in (('sale', -1), ('return', 1)):
        rows = stock.get(key)
        require(isinstance(rows, list) and bool(rows))
        for row in rows:
            require(isinstance(row, dict) and row.get('is_cancelled') == 0 and row.get('voucher_no') == documents[key])
            require(row.get('item_code') == observation['item'] and row.get('warehouse') == observation['warehouse'])
        # Reject offsetting fake SLE movements that happen to sum to the
        # expected net inventory change but conceal an extra transaction.
        for row in rows:
            require(sign * number(row.get('actual_qty')) > 0)
            require(sign * number(row.get('stock_value_difference')) > 0)
        close(sum(number(row.get('actual_qty')) for row in rows), sign * qty)
        close(sum(number(row.get('stock_value_difference')) for row in rows), sign * value)
    details = observation.get('payment_details')
    require(isinstance(details, dict))
    for key, kind, source, target, reference, sign in (
        ('payment', 'Receive', 'receivable', 'cash', 'sale', 1), ('refund', 'Pay', 'cash', 'receivable', 'return', -1),
    ):
        detail = details.get(key)
        require(isinstance(detail, dict) and detail.get('payment_type') == kind)
        require(detail.get('party_type') == 'Customer' and detail.get('party') == observation['customer'])
        require(detail.get('paid_from') == accounts[source] and detail.get('paid_to') == accounts[target])
        close(detail.get('paid_amount'), amount)
        close(detail.get('received_amount'), amount)
        refs = detail.get('references')
        require(isinstance(refs, list) and len(refs) == 1 and isinstance(refs[0], dict))
        require(refs[0].get('reference_doctype') == 'Sales Invoice' and refs[0].get('reference_name') == documents[reference])
        close(refs[0].get('allocated_amount'), sign * amount)


def validate_book_http(observation):
    def require(condition):
        if not condition:
            raise ValueError('Invalid book HTTP transport evidence')
    require(isinstance(observation, dict) and observation.get('transport') == 'HTTP')
    reconciliation = observation.get('reconciliation')
    validate_book_reconciliation(reconciliation)
    sale = reconciliation['documents']['sale']
    expected = {
        'invoice-create': ('POST', BOOK_INVOICE_API),
        'invoice-save': ('PUT', BOOK_INVOICE_API + '/' + quote(sale, safe='')),
        'invoice-submit': ('POST', BOOK_SUBMIT_API),
        'payment-build': ('GET', BOOK_PAYMENT_BUILDER),
        'payment-create': ('POST', BOOK_PAYMENT_API), 'payment-submit': ('POST', BOOK_SUBMIT_API),
        'return-build': ('GET', BOOK_RETURN_BUILDER),
        'return-create': ('POST', BOOK_INVOICE_API), 'return-submit': ('POST', BOOK_SUBMIT_API),
        'refund-build': ('GET', BOOK_PAYMENT_BUILDER),
        'refund-create': ('POST', BOOK_PAYMENT_API), 'refund-submit': ('POST', BOOK_SUBMIT_API),
    }
    denied = {'csrf-create': ('POST', BOOK_INVOICE_API), 'outsider-create': ('POST', BOOK_INVOICE_API),
              'outsider-save': expected['invoice-save'], 'outsider-submit': expected['invoice-submit'],
              'outsider-payment': expected['payment-create'], 'outsider-return': expected['return-create'],
              'outsider-refund': expected['refund-create']}
    for key, wanted in (('requests', expected), ('denials', denied)):
        rows = observation.get(key)
        require(isinstance(rows, list) and len(rows) == len(wanted))
        seen = set()
        for row in rows:
            require(isinstance(row, dict) and isinstance(row.get('stage'), str))
            stage = row['stage']
            require(stage in wanted and stage not in seen)
            seen.add(stage)
            require((row.get('method'), row.get('endpoint')) == wanted[stage])
            if key == 'requests':
                require(row.get('user') == 'synthetic-book-seller@example.test' and row.get('http_status') == 200)
                require(row.get('method') == 'GET' or row.get('csrf') is True)
            else:
                csrf = stage == 'csrf-create'
                require(row.get('user') == ('synthetic-book-seller@example.test' if csrf else 'synthetic-outsider@example.test'))
                require(row.get('http_status') in ((400, 403) if csrf else (403,)))
                require(row.get('exc_type') == ('CSRFTokenError' if csrf else 'PermissionError'))
                before, after = row.get('writes_before'), row.get('writes_after')
                require(isinstance(before, dict) and before == after
                        and set(before) == {'Sales Invoice', 'Payment Entry', 'GL Entry', 'Stock Ledger Entry'})
                require(all(type(value) is int and value >= 0 for value in before.values()))
        require(seen == set(wanted))


def native_book_http_cycle(frappe, session, outsider, base, context, invoice_payload):
    """Write the whole cashier cycle exclusively through authenticated HTTP."""
    requests_done, denials, documents, stages = [], [], {}, {}

    def counts():
        frappe.db.rollback()  # HTTP workers commit independently of this observer.
        return {dt: frappe.db.count(dt) for dt in ('Sales Invoice', 'Payment Entry', 'GL Entry', 'Stock Ledger Entry')}

    def snapshot():
        frappe.db.rollback()
        return native_book_state(frappe, context)

    def request(stage, method, endpoint, payload=None, params=None, reject=False):
        actor = session if not stage.startswith('outsider-') else outsider
        user = context['user'] if actor is session else 'synthetic-outsider@example.test'
        assert actor.headers.get('X-Frappe-CSRF-Token'), 'Fresh authenticated cashier sessions require CSRF tokens'
        before = counts() if reject else None
        headers = {'Accept': 'application/json'}
        if stage == 'csrf-create':
            headers['X-Frappe-CSRF-Token'] = 'invalid-native-cashier-csrf'
        response = actor.request(method, base + endpoint, json=payload, params=params,
                                 headers=headers, timeout=40, allow_redirects=False)
        result = response.json()
        observed = {'stage': stage, 'method': method, 'endpoint': endpoint, 'user': user,
                    'http_status': response.status_code, 'csrf': stage != 'csrf-create'}
        if reject:
            expected = 'CSRFTokenError' if stage == 'csrf-create' else 'PermissionError'
            assert response.status_code in ((400, 403) if stage == 'csrf-create' else (403,)), (stage, response.status_code)
            assert result.get('exc_type') == expected, (stage, result.get('exc_type'))
            assert not result.get('data') and not result.get('docs'), (stage, 'denied document leaked')
            observed.update(exc_type=result['exc_type'], writes_before=before, writes_after=counts())
            assert observed['writes_before'] == observed['writes_after'], (stage, 'denied request wrote business records')
            denials.append(observed)
            return None
        assert response.status_code == 200, (stage, response.status_code, response.text[:300])
        assert not any(result.get(key) for key in ('exc_type', 'exception', 'exc')), (stage, 'HTTP exception')
        doc = result.get('data') if endpoint.startswith('/api/resource/') else result.get('message')
        assert isinstance(doc, dict), (stage, 'native document output missing')
        requests_done.append(observed)
        return doc

    def clean(doc):
        # Native mapper/payment builders return unsaved documents. Remove only
        # document identity metadata; native business fields remain intact.
        omitted = {'name', 'owner', 'creation', 'modified', 'modified_by', 'parent', 'parenttype', 'parentfield',
                   'docstatus', '__islocal', '__unsaved'}
        return {key: [clean(row) if isinstance(row, dict) else row for row in value] if isinstance(value, list) else value
                for key, value in doc.items() if key not in omitted}

    def submit(stage, doc):
        result = request(stage, 'POST', BOOK_SUBMIT_API, payload={'doc': doc})
        assert int(result['docstatus']) == 1, (stage, 'native submit did not submit')
        return result

    # Initial controller defaults can contain date/time/Decimal objects;
    # subsequent mapper/payment documents already came through JSON over HTTP.
    invoice_payload = clean(json.loads(frappe.as_json(invoice_payload)))
    stages['baseline'] = snapshot()
    request('csrf-create', 'POST', BOOK_INVOICE_API, payload=invoice_payload, reject=True)
    request('outsider-create', 'POST', BOOK_INVOICE_API, payload=invoice_payload, reject=True)
    sale = request('invoice-create', 'POST', BOOK_INVOICE_API, payload=invoice_payload)
    documents['sale'] = sale['name']
    sale_url = BOOK_INVOICE_API + '/' + quote(sale['name'], safe='')
    request('outsider-save', 'PUT', sale_url, payload={'remarks': 'SYN unauthorized cashier edit'}, reject=True)
    sale = request('invoice-save', 'PUT', sale_url, payload={'remarks': 'SYN authenticated cashier HTTP save'})
    request('outsider-submit', 'POST', BOOK_SUBMIT_API, payload={'doc': sale}, reject=True)
    sale = submit('invoice-submit', sale)
    stages['sale'] = snapshot()

    payment = request('payment-build', 'GET', BOOK_PAYMENT_BUILDER,
                      params={'dt': 'Sales Invoice', 'dn': sale['name'], 'bank_account': context['accounts']['cash']})
    request('outsider-payment', 'POST', BOOK_PAYMENT_API, payload=clean(payment), reject=True)
    payment = request('payment-create', 'POST', BOOK_PAYMENT_API, payload=clean(payment))
    documents['payment'] = submit('payment-submit', payment)['name']
    stages['payment'] = snapshot()

    credit = request('return-build', 'GET', BOOK_RETURN_BUILDER, params={'source_name': sale['name']})
    credit = clean(credit)
    credit['update_outstanding_for_self'] = 1
    request('outsider-return', 'POST', BOOK_INVOICE_API, payload=credit, reject=True)
    credit = request('return-create', 'POST', BOOK_INVOICE_API, payload=credit)
    documents['return'] = submit('return-submit', credit)['name']
    stages['return'] = snapshot()

    refund = request('refund-build', 'GET', BOOK_PAYMENT_BUILDER,
                     params={'dt': 'Sales Invoice', 'dn': documents['return'], 'bank_account': context['accounts']['cash']})
    request('outsider-refund', 'POST', BOOK_PAYMENT_API, payload=clean(refund), reject=True)
    refund = request('refund-create', 'POST', BOOK_PAYMENT_API, payload=clean(refund))
    documents['refund'] = submit('refund-submit', refund)['name']
    stages['refund'] = snapshot()
    observed = {'transport': 'HTTP', 'requests': requests_done, 'denials': denials,
                'reconciliation': collect_book_reconciliation(frappe, context, documents, stages)}
    validate_book_http(observed)
    return observed


def role_page_identity(session, base, expected_user):
    response = session.get(base + '/api/method/frappe.auth.get_logged_user', timeout=30, allow_redirects=False)
    assert response.status_code == 200, ('Page API identity', response.status_code)
    assert response.json().get('message') == expected_user, ('Page API identity mismatch', expected_user)


def role_page_api_observation(session, base, page_name, user):
    """Qualify the HTTP getpage wrapper, including its top-level docs/assets."""
    response = session.get(base + ROLE_PAGE_API, params={'name': page_name},
                           headers={'Accept': 'application/json'}, timeout=30, allow_redirects=False)
    assert response.status_code == 200, (page_name, user, response.status_code, response.text[:300])
    payload = response.json()
    assert not any(payload.get(key) for key in ('exc_type', 'exception', 'exc')), (page_name, 'Page API exception')
    docs = payload.get('docs')
    assert isinstance(docs, list) and len(docs) == 1, (page_name, 'getpage must return top-level docs')
    page = docs[0]
    assert isinstance(page, dict), (page_name, 'invalid Page document')
    assert page.get('doctype') == 'Page' and page.get('name') == page_name, (page_name, 'wrong Page returned')
    assert page.get('page_name') == page_name, (page_name, 'wrong page_name returned')
    script = page.get('script')
    assert isinstance(script, str) and script.strip(), (page_name, 'empty Page script')
    for marker in ('toefl_house.role_desks', 'frappe.pages', 'on_page_load',
                   page_name, ROLE_PAGE_CASES[page_name][1], ROLE_PAGE_CSS):
        assert marker in script, (page_name, 'missing Page script marker', marker)
    return {'method': 'GET', 'endpoint': ROLE_PAGE_API, 'page': page_name, 'user': user,
            'http_status': response.status_code,
            'docs': [{key: page[key] for key in ('doctype', 'name', 'page_name', 'script')}]}


def role_page_css_observation(session, base, user, expected_css):
    response = session.get(base.rstrip('/') + ROLE_PAGE_CSS, timeout=30, allow_redirects=False)
    assert response.status_code == 200, ('role Page CSS', response.status_code, response.text[:200])
    content_type = response.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
    assert content_type == 'text/css', ('role Page CSS content type', content_type)
    assert response.content == expected_css, 'Delivered CSS differs from the installed app asset'
    body = response.content.decode('utf-8')
    assert all(selector in body for selector in ('.th-page', '.th-section')), 'Missing role Page CSS selectors'
    assert '<html' not in body.lower() and '<!doctype' not in body.lower(), 'HTML returned instead of CSS'
    return {'method': 'GET', 'endpoint': ROLE_PAGE_CSS, 'user': user, 'http_status': response.status_code,
            'content_type': content_type, 'body': body, 'sha256': hashlib.sha256(response.content).hexdigest(),
            'installed_sha256': hashlib.sha256(expected_css).hexdigest()}


def configuration_http_observation(session, base, user):
    response = session.get(base + CONFIGURATION_API, headers={'Accept': 'application/json'}, timeout=30, allow_redirects=False)
    assert response.status_code == 200, ('Configuration RPC', response.status_code, response.text[:300])
    payload = response.json()
    assert not any(payload.get(key) for key in ('exc_type', 'exception', 'exc')), 'Configuration RPC exception'
    observed = {'method': 'GET', 'endpoint': CONFIGURATION_API, 'user': user,
                'http_status': response.status_code, 'message': payload.get('message')}
    validate_configuration_http(observed)
    return observed


def main():
    if __package__:
        from .acceptance_context import execution_context
    else:
        from acceptance_context import execution_context
    context = execution_context()
    import frappe
    import requests
    from toefl_house import api
    from toefl_house import admission as adm
    from toefl_house.admission import policies as admp
    from toefl_house import enrollment as enr
    from toefl_house.enrollment import exits as enrx
    from toefl_house import teaching as tea
    from toefl_house.teaching import policies as teap
    from toefl_house.teaching import attendance_corrections as teac
    from toefl_house import finance as fin_m
    from toefl_house.finance import policies as billp
    from toefl_house.policy import digest
    output=Path(os.environ['PLACEMENT_REPORT'])
    report={'scope':'Hosted synthetic placement, admission, enrollment, classes, attendance, tuition, role desks, branch access and teaching compensation; NOT final customer acceptance','status':'running','checks':[],
            'commit':context.source_revision,'runtime_kind':'Frappe/MariaDB/Redis/HTTP','production':'REJECT',
            'note':'Business checks use pinned native ERPNext/Education/HRMS records and synthetic owner-policy fixtures. Live Owner Windows, staff devices, book-sale end-to-end and backup-drive recovery remain unverified'}
    if context.local:
        report['scope'] = 'Local Windows/Docker synthetic native ERP checks; NOT final customer or production acceptance'
        report.update(context.metadata())
    users={'author':'synthetic-author@example.test','other':'synthetic-other@example.test',
           'publisher':'synthetic-publisher@example.test','publisher2':'synthetic-publisher2@example.test',
           'second_author':'synthetic-second-author@example.test','auditor':'synthetic-auditor@example.test','outsider':'synthetic-outsider@example.test',
           'invigilator':'synthetic-invigilator@example.test',
           'assessor':'synthetic-assessor@example.test',
           'reviewer':'synthetic-reviewer@example.test',
           'reviewer2':'synthetic-reviewer2@example.test',
           'releaser':'synthetic-releaser@example.test',
           'candidate':'synthetic-candidate@example.test','candidate2':'synthetic-candidate2@example.test',
           'candidate3':'synthetic-candidate3@example.test','candidate4':'synthetic-candidate4@example.test',
           'candidate5':'synthetic-candidate5@example.test',
           'candidate6':'synthetic-candidate6@example.test','candidate7':'synthetic-candidate7@example.test',
           'candidate8':'synthetic-candidate8@example.test',
           'officer':'synthetic-officer@example.test',
           'admissions_reviewer':'synthetic-admissions-reviewer@example.test',
           'approver':'synthetic-approver@example.test',
           'admissions_auditor':'synthetic-admissions-auditor@example.test',
           'enrollment_officer':'synthetic-enrollment-officer@example.test',
           'enrollment_auditor':'synthetic-enrollment-auditor@example.test',
           'candidate9':'synthetic-candidate9@example.test',
           'book_seller':'synthetic-book-seller@example.test',
           'book_unauthorized':'synthetic-book-unauthorized@example.test',
           'branch_candidate_a':'synthetic-branch-candidate-a@example.test',
           'branch_candidate_b':'synthetic-branch-candidate-b@example.test',
           'teaching_scheduler':'synthetic-teaching-scheduler@example.test',
           'attendance_recorder':'synthetic-attendance-recorder@example.test',
           'teaching_auditor':'synthetic-teaching-auditor@example.test',
           'finance_officer':'synthetic-finance-officer@example.test',
           'refund_officer':'synthetic-refund-officer@example.test',
           'finance_auditor':'synthetic-finance-auditor@example.test',
           'containment_probe':'synthetic-containment-probe@example.test',
           'course_owner':'synthetic-course-owner@example.test',
           'receptionist':'synthetic-receptionist@example.test',
           'branch_a_staff':'synthetic-branch-a-staff@example.test',
           'branch_b_staff':'synthetic-branch-b-staff@example.test',
           'academic_manager':'synthetic-academic-manager@example.test',
           'finance_manager':'synthetic-finance-manager@example.test',
           'general_manager':'synthetic-general-manager@example.test',
           'academic_scheduler':'synthetic-academic-scheduler@example.test',
           'teacher_one':'synthetic-teacher-one@example.test',
           'teacher_two':'synthetic-teacher-two@example.test',
           'teacher_unlinked':'synthetic-teacher-unlinked@example.test'}
    item=None
    def check(name,fn):
        start=time.monotonic()
        try:
            value=fn();frappe.db.commit()
            report['checks'].append({'name':name,'status':'pass','observation':value,'seconds':round(time.monotonic()-start,3)})
            return value
        except Exception as exc:
            frappe.db.rollback()
            report['checks'].append({'name':name,'status':'fail','exception':type(exc).__name__,'message':str(exc)[:600]})
            raise
        finally:output.write_text(json.dumps(report,indent=2,default=str)+'\n')
    def denied(fn):
        frappe.db.savepoint('denial')
        try:fn()
        except (frappe.PermissionError,frappe.ValidationError,frappe.DuplicateEntryError) as exc:return {'denied':type(exc).__name__}
        else:raise AssertionError('Expected denial was accepted')
        finally:frappe.db.rollback(save_point='denial')
    def content(answer='a'):
        return dict(skill='Grammar',difficulty='Entry',question_type='Single Choice',prompt='SYNTHETIC: select the fixture option.',options=[{'id':'a','text':'Fixture A'},{'id':'b','text':'Fixture B'}],answer=answer)
    def family(actor,tail):return 'SYN-'+digest(actor)[:12].upper()+'-'+tail
    def as_user(label,fn):frappe.set_user(users[label]);return fn()
    def connect(site):
        # The native runner uses TWO disposable, wizard-less synthetic sites
        # and deliberately creates more than sixty isolated test accounts.
        # Frappe's default user-creation throttle protects real sites but can
        # stop this hosted stress fixture late in the suite. Increase it only
        # for this exact hosted site, never in shipped app code/site_config.
        if site not in ('placement-test.localhost','placement-second.localhost'):
            raise RuntimeError('Refusing to connect to a non-synthetic site')
        frappe.init(site=site,sites_path=str(Path.cwd()))
        context.guard_connection(frappe, site, str(Path.cwd()))
        frappe.connect()
        frappe.set_user('Administrator')
        frappe.local.conf.throttle_user_limit=500
    # Synthetic configuration fixtures. Structural values are fixture data, not
    # approved operational policy (P1-P5 remain owner deliverables).
    bp_code='SYN-BP-MAIN-1'
    pol_code='SYN-POL-MAIN-1'
    good_bp=dict(mode='Digital',
                 sections=[dict(id='listening',skill='Listening',minutes=30,item_count=10),
                           dict(id='reading',skill='Reading',minutes=40,item_count=12)],
                 total_minutes=70)
    revised_bp=dict(mode='Digital',
                    sections=[dict(id='listening',skill='Listening',minutes=20,item_count=8),
                              dict(id='reading',skill='Reading',minutes=50,item_count=14)],
                    total_minutes=70)
    conflict_bp=dict(good_bp,total_minutes=71)
    bad_mode_bp=dict(good_bp,mode='Remote')
    good_pol=dict(result_validity_days=90,retest_wait_days=14,
                  release_working_days=2,appeal_working_days=5,retention_years=3)
    bad_pol=dict(good_pol,retention_years=11)
    good_map=dict(algorithm='course-map-v1',entries=[dict(internal_level='SYN-LEVEL-GENERAL',course_code='SYN-COURSE-GENERAL',match='any_correct')])
    bad_map=dict(algorithm='course-map-v1',entries=[dict(internal_level='B1',course_code='SYN-COURSE-GENERAL',match='any_correct')])
    try:
        for site in ('placement-test.localhost','placement-second.localhost'):
            connect(site)
            assert frappe.conf.allow_tests==1 and frappe.conf.toefl_house_synthetic_only==1
            def setup():
                # `author` is dual-role (Author+Publisher) for increment-1/2 SoD
                # (self-publish/self-review denied despite role union). It is a
                # Publisher for increment-3 operational commands. Author-only
                # denials must use `other` / `second_author`, never `author`.
                mapping={'author':['Placement Author','Placement Publisher'],'other':['Placement Author'],
                         'publisher':['Placement Publisher'],'publisher2':['Placement Publisher'],
                         'second_author':['Placement Author'],'auditor':['Placement Auditor'],'outsider':[],
                         'invigilator':['Placement Invigilator'],
                         'assessor':['Placement Assessor'],
                         'reviewer':['Placement Reviewer'],
                         'reviewer2':['Placement Reviewer'],
                         'releaser':['Placement Releaser'],
                         'candidate':[],'candidate2':[],'candidate3':[],'candidate4':[],'candidate5':[],
                         'candidate6':[],'candidate7':[],'candidate8':[],
                         'officer':['Admission Officer'],
                         'admissions_reviewer':['Admission Reviewer'],
                         'approver':['Admission Approver'],
                         'admissions_auditor':['Admission Auditor'],
                         'enrollment_officer':['Enrollment Officer'],
                         'enrollment_auditor':['Enrollment Auditor'],
                         'candidate9':[],
                         'branch_candidate_a':[],'branch_candidate_b':[],
                         'teaching_scheduler':['Teaching Scheduler'],
                         'attendance_recorder':['Attendance Recorder'],
                         'teaching_auditor':['Teaching Auditor'],
                         # Dual-role like academic_scheduler: the production
                         # onboarding pattern for desk users who also act -
                         # the Finance Manager desk audience plus the
                         # Finance Officer acting role, so the desk's guided
                         # compensation actions are server-embeddable.
                         'finance_officer':['Finance Officer','Accounts User','Finance Manager'],
                         # Distinct least-privilege negative control: the desk
                         # fixture above legitimately holds payout authority.
                         'refund_officer':['Finance Officer'],
                         'finance_auditor':['Finance Auditor'],
                          'book_seller':['Finance Officer','Accounts User','Finance Manager'],
                          'book_unauthorized':['Accounts User'],
                         # A13 web-seam containment probe: native Accounts
                         # User only; never revoked, so the REST probes below
                         # exercise the guard layer, not a permission denial.
                         'containment_probe':['Accounts User'],
                         # Configuration-plane actor for OD-CP discount rules:
                         # the only role the Course Owner gate accepts.
                         'course_owner':['Course Owner'],
                        # Role-desk audiences for the Phase-2 desk qualification.
                        'receptionist':['Reception'],
                        # Branch isolation proof: two branch-scoped staff plus
                        # the existing 'officer' / 'receptionist' as the
                        # unscoped (HQ) controls.
                        'branch_a_staff':['Reception','Admission Officer'],
                        'branch_b_staff':['Reception','Admission Officer'],
                        'academic_manager':['Academic Manager'],
                        'finance_manager':['Finance Manager'],
                        'general_manager':['General Manager'],
                        'academic_scheduler':['Academic Manager','Teaching Scheduler'],
                        # S6 teacher-daily-use: Instructor-role logins. The
                        # role ships as a fixture (role.json); the employee
                        # link is bound inside the desk checks below.
                        'teacher_one':['Instructor'],
                        'teacher_two':['Instructor'],
                        'teacher_unlinked':['Instructor']}
                for label,roles in mapping.items():
                    frappe.get_doc(dict(doctype='User',email=users[label],first_name='Synthetic '+label,
                        enabled=1,send_welcome_email=0,new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                        roles=[{'role':r} for r in roles])).insert()
                # The Reception desk refuses an unassigned Branch. Seed two
                # explicit synthetic Branch permissions for the cross-branch
                # reception supervisor; this tests the authorized multi-Branch
                # case, NEVER an unscoped receptionist / security bypass.
                # Branch A/B operators below remain individually restricted.
                for branch_name in ('SYN-BR-A', 'SYN-BR-B'):
                    if not frappe.db.exists('Branch',branch_name):
                        frappe.get_doc(dict(doctype='Branch',branch=branch_name)).insert()
                    frappe.get_doc(dict(
                        doctype='User Permission',user=users['receptionist'],
                        allow='Branch',for_value=branch_name)).insert()
                assigned=set(frappe.get_all('User Permission',filters={
                    'user':users['receptionist'],'allow':'Branch'},
                    pluck='for_value'))
                assert assigned=={'SYN-BR-A','SYN-BR-B'},assigned
                return {'site':site,'users':len(users),'apps':frappe.get_installed_apps(),
                        'reception_branches':sorted(assigned)}
            check('native-fixtures-'+site,setup);frappe.destroy()
        connect('placement-test.localhost')
        # Placement-fee invoices are stamped by ERPNext with the posting date of the day they are created
        # (set_posting_time=0), so these fixtures are relative to today, never fixed calendar dates.
        # Tuition fees take an explicit posting date (command argument); relative dates keep the
        # 30-day correction window (policy fixture) open on every run date.
        pf_post=frappe.utils.today();pf_due=frappe.utils.add_days(pf_post,29);pf_due_http=frappe.utils.add_days(pf_post,30)
        tf_post=frappe.utils.today();tf_due=frappe.utils.add_days(tf_post,29)
        before_counts={dt:frappe.db.count(dt) for dt in ['Student','Student Applicant','Program Enrollment','Course Enrollment','Assessment Result','Sales Invoice','GL Entry','Salary Slip','Student Group','Course Schedule','Student Attendance','Employee','Attendance','Timesheet','Additional Salary','Fees']}
        check('administrator-not-an-implicit-business-actor',lambda:denied(lambda:api.create_draft('admin_attempt_001',family(users['author'],'ADMIN'),1,content())))
        def disabled():
            original=frappe.conf.toefl_house_synthetic_only;frappe.conf.toefl_house_synthetic_only=0
            try:return denied(lambda:as_user('author',lambda:api.create_draft('disabled_gate_001',family(users['author'],'OFF'),1,content())))
            finally:frappe.conf.toefl_house_synthetic_only=original
        check('disabled-site-fails-closed',disabled)
        check('unrelated-role-denied',lambda:denied(lambda:as_user('outsider',lambda:api.create_draft('outsider_try_001',family(users['outsider'],'NO'),1,content()))))
        item=check('create-native-draft',lambda:as_user('author',lambda:api.create_draft('native_create_001',family(users['author'],'ONE'),1,content())))
        first_key=frappe.db.get_value(api.ITEM,item['name'],'key_revision')
        def replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('author',lambda:api.create_draft('native_create_001',family(users['author'],'ONE'),1,content()))
            assert value==item and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_audit':True}
        check('idempotent-replay',replay)
        check('database-family-revision-unique',lambda:denied(lambda:as_user('author',lambda:api.create_draft('duplicate_family_001',family(users['author'],'ONE'),1,content()))))
        check('changed-payload-conflict',lambda:denied(lambda:as_user('author',lambda:api.create_draft('native_create_001',family(users['author'],'ONE'),1,content('b')))))
        check('changed-actor-conflict',lambda:denied(lambda:as_user('other',lambda:api.create_draft('native_create_001',family(users['author'],'ONE'),1,content()))))
        check('family-author-namespace-enforced',lambda:denied(lambda:as_user('other',lambda:api.create_draft('other_family_001',family(users['author'],'ONE'),2,content()))))
        check('self-publication-denied-despite-role-union',lambda:denied(lambda:as_user('author',lambda:api.publish('self_publish_001',item['name'],1))))
        item=check('revise-draft-append-key-history',lambda:as_user('author',lambda:api.revise_draft('native_revise_001',item['name'],1,content('b'))))
        def key_history():
            assert frappe.db.get_value(api.KEY,first_key,'answer')=='a'
            assert frappe.db.count(api.KEY,{'item_revision':item['name']})==2
            return {'old_key_preserved':True}
        check('old-key-not-overwritten',key_history)
        check('key-history-direct-update-denied',lambda:denied(lambda:frappe.get_doc(api.KEY,first_key).db_set('answer','b')))
        check('stale-draft-edit-denied',lambda:denied(lambda:as_user('author',lambda:api.revise_draft('native_stale_001',item['name'],1,content()))))
        check('other-author-edit-denied',lambda:denied(lambda:as_user('other',lambda:api.revise_draft('native_other_001',item['name'],2,content()))))
        item=check('independent-native-publication',lambda:as_user('publisher',lambda:api.publish('native_publish_001',item['name'],2)))
        assert item['status']=='Published'
        check('published-edit-denied',lambda:denied(lambda:as_user('author',lambda:api.revise_draft('published_edit_001',item['name'],3,content()))))
        def generic_write():
            frappe.set_user(users['author']);doc=frappe.get_doc(api.ITEM,item['name']);doc.prompt='SYNTHETIC: forged mutation';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('ignore-permissions-does-not-bypass-controller',generic_write)
        check('direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.ITEM,item['name']).db_set('status','Draft')))
        check('direct-db-update-denied',lambda:denied(lambda:frappe.get_doc(api.ITEM,item['name']).db_update()))
        check('delete-denied',lambda:denied(lambda:frappe.delete_doc(api.ITEM,item['name'],ignore_permissions=True)))
        def native_reads():
            frappe.set_user(users['other']);doc=frappe.get_doc(api.ITEM,item['name']);assert doc.has_permission('read')
            key=frappe.get_doc(api.KEY,doc.key_revision);assert not key.has_permission('read')
            assert not frappe.get_list(api.KEY,filters={'item_revision':doc.name})
            frappe.set_user(users['auditor']);assert not key.has_permission('read')
            assert len(frappe.get_list(api.AUDIT,filters={'item_revision':doc.name}))==3
            return {'published_prompt_readable':True,'key_restricted':True,'audit_events':3}
        check('native-role-and-list-parity',native_reads)
        def rollback_proof():
            frappe.set_user(users['author']);frappe.db.savepoint('atomic_failure')
            old=frappe.db.count(api.ITEM);oldkey=frappe.db.count(api.KEY);oldop=frappe.db.count(api.OP)
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:raise RuntimeError('synthetic failure at audit append')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.create_draft('atomic_failure_001',family(users['author'],'ROLLBACK'),1,content())
            except RuntimeError:frappe.db.rollback(save_point='atomic_failure')
            else:raise AssertionError('Failure injection did not execute')
            assert (frappe.db.count(api.ITEM),frappe.db.count(api.KEY),frappe.db.count(api.OP))==(old,oldkey,oldop)
            return {'real_database_rollback':True,'injected_boundary':'audit append'}
        check('atomic-item-key-receipt-audit-rollback',rollback_proof)
        # --- Increment 2: blueprint/policy configuration governance ---
        check('config-conflicting-quotas-create-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_conflict_001','blueprint',bp_code,1,conflict_bp))))
        check('config-invalid-mode-create-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_badmode_0001','blueprint',bp_code,1,bad_mode_bp))))
        check('config-out-of-bounds-policy-create-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_bad_policy_01','policy',pol_code,1,bad_pol))))
        check('config-unknown-type-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_unknown_type_1','bank',bp_code,1,good_bp))))
        check('config-non-synthetic-code-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_realcode_001','blueprint','REAL-BP',1,good_bp))))
        bp=check('config-create-blueprint-draft',lambda:as_user('author',lambda:api.create_draft_config('cfg_create_bp_001','blueprint',bp_code,1,good_bp)))
        assert bp['status']=='Draft' and bp['version']==1
        check('config-duplicate-code-revision-unique',lambda:denied(lambda:as_user('second_author',lambda:api.create_draft_config('cfg_dup_code_001','blueprint',bp_code,1,good_bp))))
        def cfg_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('author',lambda:api.create_draft_config('cfg_create_bp_001','blueprint',bp_code,1,good_bp))
            assert value==bp and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_audit':True}
        check('config-idempotent-replay',cfg_replay)
        check('config-changed-payload-conflict',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('cfg_create_bp_001','blueprint',bp_code,1,conflict_bp))))
        check('config-changed-actor-conflict',lambda:denied(lambda:as_user('second_author',lambda:api.create_draft_config('cfg_create_bp_001','blueprint',bp_code,1,good_bp))))
        pol=check('config-create-policy-draft',lambda:as_user('author',lambda:api.create_draft_config('cfg_create_pol_001','policy',pol_code,1,good_pol)))
        bp=check('config-revise-draft',lambda:as_user('author',lambda:api.revise_draft_config('cfg_revise_bp_001','blueprint',bp['name'],1,revised_bp)))
        assert bp['version']==2 and bp['status']=='Draft'
        check('config-other-author-revise-denied',lambda:denied(lambda:as_user('second_author',lambda:api.revise_draft_config('cfg_other_revise_001','blueprint',bp['name'],2,good_bp))))
        check('config-stale-version-revise-denied',lambda:denied(lambda:as_user('author',lambda:api.revise_draft_config('cfg_stale_revise_001','blueprint',bp['name'],1,good_bp))))
        check('config-self-review-denied-despite-role-union',lambda:denied(lambda:as_user('author',lambda:api.review_config('cfg_self_review_001','blueprint',bp['name'],2))))
        bp=check('config-independent-review',lambda:as_user('publisher',lambda:api.review_config('cfg_review_bp_001','blueprint',bp['name'],2)))
        assert bp['status']=='Reviewed'
        check('config-review-freezes-content',lambda:denied(lambda:as_user('author',lambda:api.revise_draft_config('cfg_frozen_revise_001','blueprint',bp['name'],3,revised_bp))))
        check('config-reviewer-self-publish-denied',lambda:denied(lambda:as_user('publisher',lambda:api.publish_config('cfg_self_publish_001','blueprint',bp['name'],3))))
        check('config-author-publish-denied',lambda:denied(lambda:as_user('author',lambda:api.publish_config('cfg_author_publish_001','blueprint',bp['name'],3))))
        bp=check('config-independent-publication',lambda:as_user('publisher2',lambda:api.publish_config('cfg_publish_bp_001','blueprint',bp['name'],3)))
        assert bp['status']=='Published'
        check('config-published-revise-denied',lambda:denied(lambda:as_user('author',lambda:api.revise_draft_config('cfg_pub_revise_001','blueprint',bp['name'],4,good_bp))))
        check('config-retire-by-author-denied',lambda:denied(lambda:as_user('author',lambda:api.retire_config('cfg_author_retire_001','blueprint',bp['name'],4))))
        bp=check('config-independent-retirement',lambda:as_user('publisher2',lambda:api.retire_config('cfg_retire_bp_001','blueprint',bp['name'],4)))
        assert bp['status']=='Retired'
        check('config-retired-is-terminal',lambda:denied(lambda:as_user('publisher',lambda:api.retire_config('cfg_retired_again_001','blueprint',bp['name'],5))))
        pol=check('config-policy-review',lambda:as_user('publisher',lambda:api.review_config('cfg_review_pol_001','policy',pol['name'],1)))
        pol=check('config-policy-independent-publication',lambda:as_user('publisher2',lambda:api.publish_config('cfg_publish_pol_001','policy',pol['name'],2)))
        assert pol['status']=='Published'
        def cfg_generic_write():
            frappe.set_user(users['publisher2']);doc=frappe.get_doc(api.BLUEPRINT,bp['name']);doc.status='Draft';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('config-ignore-permissions-does-not-bypass-controller',cfg_generic_write)
        check('config-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.POLICY,pol['name']).db_set('status','Retired')))
        check('config-direct-db-update-denied',lambda:denied(lambda:frappe.get_doc(api.BLUEPRINT,bp['name']).db_update()))
        check('config-delete-denied',lambda:denied(lambda:frappe.delete_doc(api.BLUEPRINT,bp['name'],ignore_permissions=True)))
        def cfg_audit_shape():
            frappe.set_user(users['auditor'])
            rows=frappe.get_all(api.AUDIT,filters={'target':bp['name']},fields=['action','item_revision','before_key','after_key'])
            assert len(rows)==5,rows
            assert all(not r.item_revision and not r.before_key and not r.after_key for r in rows)
            actions=sorted(r.action for r in rows)
            assert actions==sorted(['create_blueprint','revise_blueprint','review_blueprint','publish_blueprint','retire_blueprint']),actions
            return {'config_audit_rows':len(rows),'actions':actions,'no_item_key_references':True}
        check('config-audit-ledger-shape',cfg_audit_shape)
        def cfg_native_reads():
            frappe.set_user(users['second_author'])
            assert not frappe.get_doc(api.BLUEPRINT,bp['name']).has_permission('read')
            assert frappe.get_doc(api.POLICY,pol['name']).has_permission('read')
            frappe.set_user(users['author'])
            assert frappe.get_doc(api.BLUEPRINT,bp['name']).has_permission('read')
            frappe.set_user(users['publisher2'])
            assert frappe.get_doc(api.BLUEPRINT,bp['name']).has_permission('read')
            assert frappe.get_doc(api.POLICY,pol['name']).has_permission('read')
            frappe.set_user(users['auditor'])
            assert frappe.get_doc(api.POLICY,pol['name']).has_permission('read')
            assert not frappe.get_doc(api.BLUEPRINT,bp['name']).has_permission('read')
            frappe.set_user(users['second_author'])
            assert not frappe.get_list(api.BLUEPRINT,filters={'code':bp_code})
            frappe.set_user(users['auditor'])
            assert not frappe.get_list(api.BLUEPRINT,filters={'code':bp_code})
            assert len(frappe.get_list(api.POLICY,filters={'code':pol_code}))==1
            return {'own_and_published_visible':True,'retired_hidden_from_auditor':True,'list_parity':True}
        check('config-role-and-list-parity',cfg_native_reads)
        def cfg_rollback_proof():
            frappe.set_user(users['author']);frappe.db.savepoint('cfg_atomic')
            old=frappe.db.count(api.BLUEPRINT);oldop=frappe.db.count(api.OP)
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:raise RuntimeError('synthetic configuration audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.create_draft_config('cfg_atomic_bp_0001','blueprint','SYN-BP-ROLLBACK-1',1,good_bp)
            except RuntimeError:frappe.db.rollback(save_point='cfg_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert (frappe.db.count(api.BLUEPRINT),frappe.db.count(api.OP))==(old,oldop)
            return {'real_database_rollback':True,'injected_boundary':'audit append'}
        check('config-atomic-doc-receipt-audit-rollback',cfg_rollback_proof)
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        check('second-site-no-first-site-record',lambda:{'absent':not frappe.db.exists(api.ITEM,item['name'])} if not frappe.db.exists(api.ITEM,item['name']) else (_ for _ in ()).throw(AssertionError('Cross-site record')))
        def cfg_second_site():
            assert not frappe.db.exists(api.BLUEPRINT,bp['name']) and not frappe.db.exists(api.POLICY,pol['name'])
            return {'config_absent_on_second_site':True}
        check('second-site-no-first-site-config-record',cfg_second_site)

        def transient_recovery(exhaust=False):
            frappe.set_user(users['author']);frappe.db.commit()
            suffix='EXHAUST' if exhaust else 'RETRY'
            f=family(users['author'],suffix);calls=[];original=api._new_key
            previous=frappe.db.sql('SELECT @@SESSION.innodb_lock_wait_timeout')[0][0]
            def flaky(*args):
                calls.append(1)
                assert frappe.db.sql('SELECT @@SESSION.innodb_lock_wait_timeout')[0][0]==5
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('Synthetic transient after item insert')
                return original(*args)
            with patch.object(api,'_new_key',side_effect=flaky):
                if exhaust:
                    try:api.create_draft('native_exhaust_retry_001',f,1,content())
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.create_draft('native_transient_retry_001',f,1,content())
            assert len(calls)==(4 if exhaust else 2)
            assert frappe.db.count(api.ITEM,{'family':f})==(0 if exhaust else 1)
            if not exhaust:assert frappe.db.count(api.AUDIT,{'item_revision':result['name']})==1
            assert frappe.db.sql('SELECT @@SESSION.innodb_lock_wait_timeout')[0][0]==previous
            return {'attempts':len(calls),'rollback_and_wait_restore':True,'exhaustion':exhaust}
        check('native-whole-command-transient-recovery',transient_recovery)
        check('native-retry-exhaustion-bounded',lambda:transient_recovery(True))
        # --- Increment 3: blueprint allocation and candidate form generation ---
        # Isolation + increment-1/2 transient recovery ran on the second site.
        # Allocation must execute on the primary site (users already exist on
        # both); otherwise increment-3 records land on the wrong site and
        # names captured from increment 2 are missing (run 34883984456).
        frappe.db.commit();frappe.destroy();connect('placement-test.localhost')
        from toefl_house import allocation
        from toefl_house.policy import canonical as _canonical
        from toefl_house.security import command as _command
        def unavailable(fn,needle):
            frappe.db.savepoint('denial')
            try:fn()
            except frappe.ValidationError as exc:
                assert needle in str(exc),str(exc)
                return {'denied':'ValidationError','reason':str(exc)[:140]}
            else:raise AssertionError('Expected allocation unavailability was accepted')
            finally:frappe.db.rollback(save_point='denial')
        def bank_content(skill,difficulty,i,qtype):
            if qtype=='True False':
                options=[{'id':'true','text':'True'},{'id':'false','text':'False'}];answer='true'
            else:
                options=[{'id':'o%d'%j,'text':'SYN %s %s %d option %d'%(skill,difficulty,i,j)} for j in range(1,5)]
                answer='o1'
            return dict(skill=skill,difficulty=difficulty,question_type=qtype,
                        prompt='SYNTHETIC: bank %s %s %d fixture question.'%(skill,difficulty,i),
                        options=options,answer=answer)
        def build_bank():
            made=[]
            for skill in ('Vocabulary','Grammar','Reading','Listening'):
                for difficulty in ('Entry','Core','Stretch'):
                    for i in range(3):
                        qtype='True False' if i==2 else 'Single Choice'
                        fam=family(users['author'],'BANK-%s-%s%d'%(skill[:3].upper(),difficulty[0].upper(),i))
                        def make(f=fam,c=bank_content(skill,difficulty,i,qtype),k='bank-create-%s-%s-%d'%(skill,difficulty,i)):
                            as_user('author',lambda:api.create_draft(k,f,1,c))
                        make()
                        made.append(fam)
            frappe.db.commit()
            rows=frappe.get_all(api.ITEM,filters={'status':'Draft','owner':users['author']},
                                fields=['name','version'],order_by='creation asc')
            for idx,row in enumerate(rows):
                def pub(r=row,k='bank-publish-%03d'%idx):
                    as_user('publisher',lambda:api.publish(k,r.name,r.version))
                pub()
            return {'bank_families':len(set(made)),'published_total':frappe.db.count(api.ITEM,{'status':'Published'})}
        check('alloc-bank-fixture-published',build_bank)
        alloc_sections=[dict(id='listening_a',skill='Listening',item_count=2,minutes=10),
                        dict(id='reading_a',skill='Reading',item_count=3,minutes=15),
                        dict(id='vocab_a',skill='Vocabulary',item_count=2,minutes=10),
                        dict(id='grammar_a',skill='Grammar',item_count=2,minutes=10)]
        alloc_bp=dict(mode='Digital',sections=alloc_sections,total_minutes=45)
        alloc_bp2=dict(mode='Digital',
                       sections=[dict(id='vocab_b',skill='Vocabulary',item_count=1,minutes=10),
                                 dict(id='grammar_b',skill='Grammar',item_count=1,minutes=10)],
                       total_minutes=20)
        over_bp=dict(mode='Digital',sections=[dict(id='listening_x',skill='Listening',item_count=12,minutes=60)],total_minutes=60)
        spk_bp=dict(mode='Digital',sections=[dict(id='speaking_x',skill='Speaking',item_count=2,minutes=10)],total_minutes=10)
        def publish_config_flow(code,definition,config='blueprint'):
            tag=code[4:].lower()
            doc=as_user('author',lambda:api.create_draft_config('alloc_cfg_%s_create_1'%tag,config,code,1,definition))
            doc=as_user('publisher',lambda:api.review_config('alloc_cfg_%s_review_1'%tag,config,doc['name'],1))
            doc=as_user('publisher2',lambda:api.publish_config('alloc_cfg_%s_publish_1'%tag,config,doc['name'],2))
            assert doc['status']=='Published' and doc['version']==3
            return doc
        def config_fixtures():
            draft_bp=as_user('author',lambda:api.create_draft_config('alloc_cfg_draftbp_001','blueprint','SYN-BP-DRAFT-1',1,alloc_bp))
            draft_pol=as_user('author',lambda:api.create_draft_config('alloc_cfg_draftpol_001','policy','SYN-POL-DRAFT-1',1,good_pol))
            assert draft_bp['status']=='Draft' and draft_pol['status']=='Draft'
            over=publish_config_flow('SYN-BP-OVER-1',over_bp)
            spk=publish_config_flow('SYN-BP-SPK-1',spk_bp)
            main=publish_config_flow('SYN-BP-ALLOC-1',alloc_bp)
            small=publish_config_flow('SYN-BP-ALLOC-2',alloc_bp2)
            main_pol=publish_config_flow('SYN-POL-ALLOC-1',good_pol,'policy')
            return {'draft_bp':draft_bp['name'],'draft_pol':draft_pol['name'],
                    'over_bp':over['name'],'spk_bp':spk['name'],
                    'main_bp':main['name'],'small_bp':small['name'],'main_version':3,
                    'main_pol':main_pol['name'],'main_pol_version':3}
        cfgx=check('alloc-config-fixtures-published',config_fixtures)
        pol_name=cfgx['main_pol']
        main_skills={s['skill'] for s in alloc_sections}
        main_sections=[dict(id=s['id'],skill=s['skill'],item_count=s['item_count']) for s in alloc_sections]
        def solver_pool(excluded_families,skills):
            rows=frappe.get_all(api.ITEM,filters={'status':'Published'},
                                fields=['name','family','skill','difficulty','question_type','options_json'])
            return [dict(name=r.name,family=r.family,skill=r.skill,difficulty=r.difficulty,
                         question_type=r.question_type,options=[o['id'] for o in json.loads(r.options_json)])
                    for r in rows if r.skill in skills and r.family not in excluded_families]
        case=check('alloc-create-case',lambda:as_user('publisher',lambda:api.create_case('alloc_case_key_0001',users['candidate'])))
        assert case['status']=='Open' and case['subject']==users['candidate']
        check('alloc-case-duplicate-subject-denied',lambda:denied(lambda:as_user('publisher',lambda:api.create_case('alloc_case_dup_key_0001',users['candidate']))))
        check('alloc-case-missing-subject-denied',lambda:denied(lambda:as_user('publisher',lambda:api.create_case('alloc_case_missing_001','nobody@example.test'))))
        check('alloc-case-privileged-subject-denied',lambda:denied(lambda:as_user('publisher',lambda:api.create_case('alloc_case_admin_key_01','Administrator'))))
        check('alloc-case-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.create_case('alloc_case_author_key_1',users['candidate2']))))
        check('alloc-case-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.create_case('alloc_case_outsider_key_1',users['candidate2']))))
        check('alloc-fail-missing-case',lambda:denied(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_case_0001','nonexistent-case-0001',cfgx['main_bp'],3,pol_name,3))))
        check('alloc-fail-draft-blueprint',lambda:unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_draftbp_01',case['name'],cfgx['draft_bp'],1,pol_name,3)),'Only published blueprint'))
        check('alloc-fail-stale-blueprint-version',lambda:unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_stalever_01',case['name'],cfgx['main_bp'],1,pol_name,3)),'Stale configuration revision'))
        check('alloc-fail-draft-policy',lambda:unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_draftpol_01',case['name'],cfgx['main_bp'],3,cfgx['draft_pol'],1)),'Only published policy'))
        check('alloc-fail-infeasible-quota',lambda:unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_over_0001',case['name'],cfgx['over_bp'],3,pol_name,3)),'insufficient eligible families for skill Listening'))
        check('alloc-fail-missing-skill-section',lambda:unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_fail_spk_00001',case['name'],cfgx['spk_bp'],3,pol_name,3)),'insufficient eligible families for skill Speaking'))
        alloc=check('alloc-happy-path',lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_001',case['name'],cfgx['main_bp'],3,pol_name,3)))
        assert alloc['status']=='Allocated' and alloc['ordinal']==1 and alloc['item_count']==9
        def manifest_integrity():
            m=frappe.get_doc(api.MANIFEST,alloc['manifest'])
            assert frappe.db.count(api.MANIFEST,{'attempt':alloc['attempt']})==1
            assert m.status=='Committed' and m.algorithm_version==allocation.ALGORITHM_VERSION
            assert len(m.seed)==64 and set(m.seed)<=set('0123456789abcdef')
            form=json.loads(m.form_json)
            assert m.form_hash==digest(form)
            assert form['algorithm']==allocation.ALGORITHM_VERSION and form['seed']==m.seed
            assert form['attempt']==alloc['attempt'] and form['case']==case['name'] and form['subject']==users['candidate']
            assert form['pool_digest']==m.pool_digest
            assert [(s['id'],s['skill'],s['minutes'],s['item_count']) for s in form['sections']]==[(s['id'],s['skill'],s['minutes'],s['item_count']) for s in alloc_sections]
            a=frappe.get_doc(api.ATTEMPT,alloc['attempt'])
            assert a.ordinal==1 and a.status=='Allocated' and a.mode=='Digital' and a.subject==users['candidate']
            assert a.blueprint==cfgx['main_bp'] and a.blueprint_version==3
            assert a.policy==pol_name and a.policy_version==3
            assert a.blueprint_hash==frappe.db.get_value(api.BLUEPRINT,cfgx['main_bp'],'content_hash')
            assert a.policy_hash==frappe.db.get_value(api.POLICY,pol_name,'content_hash')
            items=form['items']
            assert [e['order'] for e in items]==list(range(1,10))
            by_section={}
            for e in items:
                by_section.setdefault(e['section'],[]).append(e)
                row=frappe.db.get_value(api.ITEM,e['item'],['status','skill','difficulty','question_type','options_json','family'],as_dict=True)
                assert row.status=='Published' and row.family==e['family']
                assert row.skill==e['skill'] and row.skill==next(s['skill'] for s in alloc_sections if s['id']==e['section'])
                assert row.difficulty==e['difficulty'] and row.question_type==e['question_type']
                if row.question_type=='Single Choice':
                    assert sorted(e['option_order'])==sorted(o['id'] for o in json.loads(row.options_json))
                else:
                    assert e['option_order'] is None
            for s in alloc_sections:
                picked=by_section[s['id']]
                assert len(picked)==s['item_count'],s
                assert len({e['family'] for e in picked})==len(picked)
                assert len({e['difficulty'] for e in picked})==len(picked)
            assert len({e['family'] for e in items})==9
            pool=solver_pool(set(),main_skills)
            assert m.pool_digest==allocation.pool_digest(pool)
            plan=allocation.allocate(main_sections,pool,m.seed,{})
            assert [(e['order'],e['item']) for e in plan['items']]==[(e['order'],e['item']) for e in items]
            assert [e['option_order'] for e in plan['items']]==[e['option_order'] for e in items]
            return {'one_manifest_per_attempt':True,'hash_bound':True,'quotas_exact':True,'strata_balanced':True,'rerun_identical':True}
        check('alloc-manifest-integrity-and-determinism',manifest_integrity)
        def audit_and_ledger():
            rows=frappe.get_all(api.AUDIT,filters={'target':alloc['attempt']},fields=['action','item_revision','after_hash'])
            assert len(rows)==1 and rows[0].action=='allocate_attempt' and not rows[0].item_revision
            assert rows[0].after_hash==alloc['form_hash']
            op=frappe.get_doc(api.OP,digest(['allocate_attempt','alloc_attempt_key_001']))
            assert op.status=='Complete' and op.actor==users['publisher']
            assert json.loads(op.result_json)['manifest']==alloc['manifest']
            exp=frappe.get_all(api.EXPOSURE,filters={'attempt':alloc['attempt']},fields=['family','event','subject'])
            assert len(exp)==9 and all(e.event=='Reserved' and e.subject==users['candidate'] for e in exp)
            form=json.loads(frappe.get_doc(api.MANIFEST,alloc['manifest']).form_json)
            assert {e.family for e in exp}=={i['family'] for i in form['items']}
            assert len(frappe.get_all(api.AUDIT,filters={'target':case['name'],'action':'create_case'}))==1
            return {'allocation_audit':1,'exposure_rows':9,'receipt_complete':True}
        check('alloc-audit-and-exposure-ledger',audit_and_ledger)
        def alloc_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_001',case['name'],cfgx['main_bp'],3,pol_name,3))
            assert value==alloc and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count(api.ATTEMPT)==1
            return {'same_result':True,'no_new_attempt':True}
        check('alloc-idempotent-replay',alloc_replay)
        check('alloc-changed-payload-conflict',lambda:denied(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_001',case['name'],cfgx['main_bp'],2,pol_name,3))))
        check('alloc-changed-actor-conflict',lambda:denied(lambda:as_user('publisher2',lambda:api.allocate_attempt('alloc_attempt_key_001',case['name'],cfgx['main_bp'],3,pol_name,3))))
        alloc2=check('alloc-second-attempt-ordinal',lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_002',case['name'],cfgx['main_bp'],3,pol_name,3)))
        assert alloc2['ordinal']==2 and alloc2['attempt']!=alloc['attempt']
        def reuse_controlled():
            f1=json.loads(frappe.get_doc(api.MANIFEST,alloc['manifest']).form_json)['items']
            f2=json.loads(frappe.get_doc(api.MANIFEST,alloc2['manifest']).form_json)['items']
            fam1={e['family'] for e in f1};fam2={e['family'] for e in f2}
            assert not (fam1&fam2)
            assert len(fam2)==9
            counts={r.family:max(0,r.c-(1 if r.family in fam2 else 0)) for r in frappe.db.sql('select family, count(*) as c from `tabTH Placement Exposure` group by family',as_dict=True)}
            pool2=solver_pool(fam1,main_skills)
            m2=frappe.get_doc(api.MANIFEST,alloc2['manifest'])
            plan=allocation.allocate(main_sections,pool2,m2.seed,counts)
            assert [(e['order'],e['item']) for e in plan['items']]==[(e['order'],e['item']) for e in f2]
            return {'no_family_reuse_for_subject':True,'second_rerun_identical':True}
        check('alloc-exposure-reuse-controlled',reuse_controlled)
        case2=check('alloc-create-case-second-subject',lambda:as_user('publisher',lambda:api.create_case('alloc_case_key_0002',users['candidate2'])))
        alloc3=check('alloc-other-subject-independent-pool',lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_010',case2['name'],cfgx['main_bp'],3,pol_name,3)))
        assert alloc3['ordinal']==1
        assert len(frappe.get_all(api.EXPOSURE,filters={'subject':users['candidate2']}))==9
        alloc4=check('alloc-third-attempt',lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_003',case['name'],cfgx['main_bp'],3,pol_name,3)))
        assert alloc4['ordinal']==3
        def fourth_unavailable():
            before={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.MANIFEST,api.EXPOSURE,api.OP,api.AUDIT)}
            obs=unavailable(lambda:as_user('publisher',lambda:api.allocate_attempt('alloc_attempt_key_004',case['name'],cfgx['main_bp'],3,pol_name,3)),'insufficient eligible families for skill Reading')
            assert {dt:frappe.db.count(dt) for dt in before}==before
            return dict(obs,no_partial_state=True)
        check('alloc-fourth-attempt-unavailable-fail-closed',fourth_unavailable)
        def cannot_list(dt):
            # No DocType grant (Author/outsider/guard) fails closed with
            # PermissionError; a grant plus 1=0 query returns []. Both are denials.
            try:return not frappe.get_list(dt)
            except frappe.PermissionError:return True
        def cannot_read_doc(doctype,name):
            try:return not frappe.get_doc(doctype,name).has_permission('read')
            except frappe.PermissionError:return True
        def alloc_reads():
            for label in ('second_author','other','outsider'):
                frappe.set_user(users[label])
                for dt in (api.CASE,api.ATTEMPT,api.MANIFEST,api.EXPOSURE):
                    assert cannot_list(dt),label
            frappe.set_user(users['second_author'])
            assert cannot_read_doc(api.ATTEMPT,alloc['attempt'])
            # Dual-role author includes Publisher: operational staff reads apply;
            # role union does not invent extra SoD on allocation records.
            frappe.set_user(users['author'])
            assert frappe.get_doc(api.ATTEMPT,alloc['attempt']).has_permission('read')
            for dt in (api.CASE,api.ATTEMPT,api.MANIFEST,api.EXPOSURE):
                assert frappe.get_list(dt),dt
            frappe.set_user(users['publisher'])
            for dt in (api.CASE,api.ATTEMPT,api.MANIFEST,api.EXPOSURE):
                assert frappe.get_list(dt),dt
            guard_name='AG-'+digest([api.BLUEPRINT,cfgx['main_bp']])[:32]
            assert frappe.db.exists(api.GUARD,guard_name)
            assert cannot_read_doc(api.GUARD,guard_name)
            assert cannot_list(api.GUARD)
            frappe.set_user(users['auditor'])
            for dt in (api.CASE,api.ATTEMPT,api.MANIFEST,api.EXPOSURE):
                assert frappe.get_list(dt),dt
            assert cannot_read_doc(api.GUARD,guard_name)
            return {'staff_only_records':True,'guard_internal':True,'dual_role_author_reads_as_publisher':True}
        check('alloc-role-and-list-parity',alloc_reads)
        def alloc_generic_write():
            frappe.set_user(users['publisher']);doc=frappe.get_doc(api.ATTEMPT,alloc['attempt']);doc.subject='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('alloc-ignore-permissions-does-not-bypass-controller',alloc_generic_write)
        check('alloc-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.MANIFEST,alloc['manifest']).db_set('form_hash','f'*64)))
        check('alloc-direct-db-update-denied',lambda:denied(lambda:frappe.get_doc(api.ATTEMPT,alloc['attempt']).db_update()))
        check('alloc-delete-denied',lambda:denied(lambda:frappe.delete_doc(api.CASE,case['name'],ignore_permissions=True)))
        def forged_manifest():
            frappe.set_user(users['publisher'])
            with _command('allocate_attempt',users['publisher']):
                frappe.get_doc(dict(doctype=api.MANIFEST,attempt=alloc['attempt'],
                    algorithm_version=allocation.ALGORITHM_VERSION,seed='0'*64,pool_digest='0'*64,
                    form_json=_canonical({'algorithm':allocation.ALGORITHM_VERSION,'items':[]}),
                    form_hash='f'*64,status='Committed',synthetic=1)).insert(ignore_permissions=True)
        check('alloc-forged-manifest-hash-denied',lambda:denied(forged_manifest))
        def alloc_rollback_proof():
            frappe.set_user(users['publisher']);frappe.db.savepoint('alloc_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.MANIFEST,api.EXPOSURE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.EXPOSURE:raise RuntimeError('synthetic allocation exposure failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.allocate_attempt('alloc_atomic_key_0001',case2['name'],cfgx['main_bp'],3,pol_name,3)
            except RuntimeError:frappe.db.rollback(save_point='alloc_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            return {'real_database_rollback':True,'injected_boundary':'exposure reservation'}
        check('alloc-atomic-attempt-manifest-exposure-rollback',alloc_rollback_proof)
        case4=check('alloc-create-case-transient-subject',lambda:as_user('publisher',lambda:api.create_case('alloc_case_key_0004',users['candidate4'])))
        def alloc_transient(exhaust=False):
            frappe.set_user(users['publisher']);frappe.db.commit()
            calls=[];original=allocation.allocate
            prev=frappe.db.count(api.ATTEMPT,{'case_name':case4['name']})
            key='alloc_exhaust_key_0001' if exhaust else 'alloc_retry_key_0001'
            def flaky(*args,**kwargs):
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic allocation deadlock')
                return original(*args,**kwargs)
            with patch.object(allocation,'allocate',side_effect=flaky):
                if exhaust:
                    try:api.allocate_attempt(key,case4['name'],cfgx['main_bp'],3,pol_name,3)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.allocate_attempt(key,case4['name'],cfgx['main_bp'],3,pol_name,3)
            assert len(calls)==(4 if exhaust else 2)
            assert frappe.db.count(api.ATTEMPT,{'case_name':case4['name']})==prev+(0 if exhaust else 1)
            if not exhaust:
                m=frappe.get_doc(api.MANIFEST,result['manifest']);form=json.loads(m.form_json)
                assert m.form_hash==digest(form)
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('alloc-whole-command-transient-recovery',alloc_transient)
        check('alloc-retry-exhaustion-bounded',lambda:alloc_transient(True))
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def alloc_second_site():
            assert frappe.db.count(api.CASE)==0 and frappe.db.count(api.ATTEMPT)==0
            assert frappe.db.count(api.MANIFEST)==0 and frappe.db.count(api.EXPOSURE)==0
            return {'allocation_absent_on_second_site':True}
        check('second-site-no-first-site-allocation-record',alloc_second_site)
        frappe.destroy();connect('placement-test.localhost')
        # --- Increment 4: staff-supervised Digital verify / deliver / save / seal ---
        check('deliver-verify-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.verify_attempt('deliver_pub_verify_0001',alloc3['attempt'],1))))
        check('deliver-verify-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.verify_attempt('deliver_auth_verify_0001',alloc3['attempt'],1))))
        check('deliver-verify-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.verify_attempt('deliver_out_verify_0001',alloc3['attempt'],1))))
        def allocator_sod():
            frappe.set_user('Administrator')
            u=frappe.get_doc('User',users['publisher']);u.append('roles',{'role':'Placement Invigilator'});u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            try:return denied(lambda:as_user('publisher',lambda:api.verify_attempt('deliver_sod_verify_0001',alloc3['attempt'],1)))
            finally:
                frappe.set_user('Administrator');u=frappe.get_doc('User',users['publisher']);u.roles=[];u.append('roles',{'role':'Placement Publisher'});u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
        check('deliver-allocator-operator-denied',allocator_sod)
        check('deliver-before-verify-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.deliver_attempt('deliver_before_verify_001',alloc['attempt'],1))))
        def physical_denied():
            phys=publish_config_flow('SYN-BP-PHYS-1',dict(alloc_bp2,mode='Physical'))
            phys_alloc=as_user('publisher',lambda:api.allocate_attempt('alloc_phys_key_0001',case2['name'],phys['name'],3,pol_name,3))
            obs=denied(lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_phys_verify_0001',phys_alloc['attempt'],1)))
            assert frappe.get_doc(api.ATTEMPT,phys_alloc['attempt']).status=='Allocated'
            return dict(obs,mode='Physical',status='Allocated')
        check('deliver-physical-mode-denied',physical_denied)
        verified=check('deliver-verify-happy',lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_verify_key_0001',alloc3['attempt'],1)))
        assert verified['status']=='Verified' and verified['version']==2 and verified['verified_by']==users['invigilator']
        def verify_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('invigilator',lambda:api.verify_attempt('deliver_verify_key_0001',alloc3['attempt'],1))
            assert value==verified and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_audit':True}
        check('deliver-verify-idempotent',verify_replay)
        check('deliver-verify-stale-version-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_stale_verify_0001',alloc3['attempt'],1))))
        check('deliver-second-verify-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_second_verify_001',alloc3['attempt'],2))))
        delivered=check('deliver-happy-path',lambda:as_user('invigilator',lambda:api.deliver_attempt('deliver_attempt_key_001',alloc3['attempt'],2)))
        assert delivered['status']=='In Progress' and delivered['version']==3 and delivered['item_count']==9
        def deliver_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('invigilator',lambda:api.deliver_attempt('deliver_attempt_key_001',alloc3['attempt'],2))
            assert value==delivered and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_delivery':True}
        check('deliver-idempotent-replay',deliver_replay)
        def exposure_converted():
            rows=frappe.get_all(api.EXPOSURE,filters={'attempt':alloc3['attempt']},fields=['family','event'])
            reserved={r.family for r in rows if r.event=='Reserved'}
            delivered_f={r.family for r in rows if r.event=='Delivered'}
            assert reserved==delivered_f and len(reserved)==9
            return {'reserved':9,'delivered':9,'reserved_retained':True}
        check('deliver-exposure-converted',exposure_converted)
        def projection_strips_secrets():
            projection=delivered['projection'];blob=json.dumps(projection)
            assert 'seed' not in projection and 'algorithm' not in projection and 'pool_digest' not in projection
            seed=frappe.db.get_value(api.MANIFEST,alloc3['manifest'],'seed')
            assert seed and seed not in blob
            for item in projection['items']:
                assert 'family' not in item and 'item' not in item and 'answer' not in item
                assert item['prompt'].startswith('SYNTHETIC: ') and item['options']
            key_names=[row.name for row in frappe.get_all(api.KEY,fields=['name'])]
            assert not any(name in blob for name in key_names)
            return {'items':len(projection['items']),'no_seed_or_key':True}
        check('deliver-projection-strips-secrets',projection_strips_secrets)
        def clock_started():
            a=frappe.get_doc(api.ATTEMPT,alloc3['attempt'])
            assert a.started_at and a.deadline_at and a.status=='In Progress'
            assert delivered['started_at'] and delivered['deadline_at']
            return {'started_at':delivered['started_at'],'deadline_at':delivered['deadline_at']}
        check('deliver-clock-started',clock_started)
        first=delivered['projection']['items'][0]
        oid=first['options'][0]['id'];occ=first['order']
        oid2=first['options'][1]['id'] if len(first['options'])>1 else oid
        check('deliver-save-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.save_response('deliver_pub_save_0001',alloc3['attempt'],3,occ,0,oid,0))))
        check('deliver-save-unknown-occurrence-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.save_response('deliver_bad_occ_0001',alloc3['attempt'],3,99,0,oid,0))))
        check('deliver-save-unknown-option-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.save_response('deliver_bad_opt_0001',alloc3['attempt'],3,occ,0,'not_an_option',0))))
        check('deliver-save-missing-requires-empty-option',lambda:denied(lambda:as_user('invigilator',lambda:api.save_response('deliver_missing_opt_0001',alloc3['attempt'],3,occ,0,oid,1))))
        saved=check('deliver-save-response',lambda:as_user('invigilator',lambda:api.save_response('deliver_save_key_0001',alloc3['attempt'],3,occ,0,oid,0)))
        assert saved['revision']==1 and saved['option_id']==oid and saved['missing']==0
        def save_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('invigilator',lambda:api.save_response('deliver_save_key_0001',alloc3['attempt'],3,occ,0,oid,0))
            assert value==saved and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count(api.RESPONSE,{'attempt':alloc3['attempt'],'occurrence':occ})==1
            return {'same_result':True,'one_revision':True}
        check('deliver-save-idempotent',save_replay)
        check('deliver-save-stale-revision-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.save_response('deliver_stale_save_0001',alloc3['attempt'],3,occ,0,oid2,0))))
        revised=check('deliver-save-revise',lambda:as_user('invigilator',lambda:api.save_response('deliver_revise_key_0001',alloc3['attempt'],3,occ,1,oid2,0)))
        assert revised['revision']==2 and revised['option_id']==oid2
        def timeout_seal():
            started=frappe.utils.get_datetime(frappe.db.get_value(api.ATTEMPT,alloc3['attempt'],'started_at'))
            before=frappe.db.count(api.RESPONSE,{'attempt':alloc3['attempt']})
            with patch.object(api,'_now',return_value=started+timedelta(minutes=46)):
                value=as_user('invigilator',lambda:api.save_response('deliver_timeout_save_0001',alloc3['attempt'],3,2,0,oid,0))
            assert value['status']=='Sealed' and value['seal_reason']=='Timeout' and value['version']==4
            assert value['missing_count']==8
            assert frappe.db.count(api.RESPONSE,{'attempt':alloc3['attempt'],'occurrence':2,'missing':0})==0
            assert frappe.db.count(api.RESPONSE,{'attempt':alloc3['attempt']})==before+8
            return {'seal_reason':'Timeout','missing_count':8,'late_save_rejected':True}
        check('deliver-deadline-timeout-seal',timeout_seal)
        check('deliver-save-after-seal-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.save_response('deliver_after_seal_0001',alloc3['attempt'],4,occ,2,oid,0))))
        check('deliver-seal-after-seal-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.seal_attempt('deliver_reseal_key_0001',alloc3['attempt'],4,'Submitted'))))
        verified2=check('deliver-verify-second-form',lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_verify_alloc2_001',alloc2['attempt'],1)))
        assert verified2['status']=='Verified'
        delivered2=check('deliver-second-form',lambda:as_user('invigilator',lambda:api.deliver_attempt('deliver_attempt_alloc2_1',alloc2['attempt'],2)))
        first2=delivered2['projection']['items'][0]
        saved2=check('deliver-save-second-form',lambda:as_user('invigilator',lambda:api.save_response('deliver_save_alloc2_0001',alloc2['attempt'],3,first2['order'],0,first2['options'][0]['id'],0)))
        assert saved2['revision']==1
        sealed2=check('deliver-submit-seal',lambda:as_user('invigilator',lambda:api.seal_attempt('deliver_seal_alloc2_0001',alloc2['attempt'],3,'Submitted')))
        assert sealed2['status']=='Sealed' and sealed2['seal_reason']=='Submitted' and sealed2['missing_count']==8
        def deliver_reads():
            frappe.set_user(users['invigilator'])
            for dt in (api.CASE,api.ATTEMPT,api.EXPOSURE,api.RESPONSE):
                assert frappe.get_list(dt),dt
            assert cannot_list(api.MANIFEST) and cannot_list(api.GUARD)
            frappe.set_user(users['second_author'])
            for dt in (api.CASE,api.ATTEMPT,api.MANIFEST,api.EXPOSURE,api.RESPONSE):
                assert cannot_list(dt),dt
            frappe.set_user(users['publisher'])
            assert frappe.get_list(api.RESPONSE) and frappe.get_list(api.MANIFEST)
            frappe.set_user(users['auditor'])
            assert frappe.get_list(api.RESPONSE) and frappe.get_list(api.MANIFEST)
            return {'invigilator_no_manifest':True,'author_denied':True,'staff_response_readable':True}
        check('deliver-role-and-list-parity',deliver_reads)
        def deliver_generic_write():
            frappe.set_user(users['invigilator']);doc=frappe.get_doc(api.ATTEMPT,alloc3['attempt']);doc.subject='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('deliver-ignore-permissions-does-not-bypass-controller',deliver_generic_write)
        resp_name=frappe.db.get_value(api.RESPONSE,{'attempt':alloc3['attempt'],'occurrence':occ,'revision':2},'name')
        check('deliver-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.RESPONSE,resp_name).db_set('option_id','forged')))
        check('deliver-delete-denied',lambda:denied(lambda:frappe.delete_doc(api.RESPONSE,resp_name,ignore_permissions=True)))
        check('deliver-verify-fourth',lambda:as_user('invigilator',lambda:api.verify_attempt('deliver_verify_alloc4_001',alloc4['attempt'],1)))
        def deliver_rollback_proof():
            frappe.set_user(users['invigilator']);frappe.db.savepoint('deliver_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.EXPOSURE,api.RESPONSE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.EXPOSURE and args[0].get('event')=='Delivered':
                    raise RuntimeError('synthetic delivery exposure failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.deliver_attempt('deliver_atomic_key_0001',alloc4['attempt'],2)
            except RuntimeError:frappe.db.rollback(save_point='deliver_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            assert frappe.get_doc(api.ATTEMPT,alloc4['attempt']).status=='Verified'
            return {'real_database_rollback':True,'injected_boundary':'delivered exposure'}
        check('deliver-atomic-exposure-rollback',deliver_rollback_proof)
        def deliver_transient(exhaust=False):
            frappe.set_user(users['invigilator']);frappe.db.commit()
            if exhaust:
                as_user('invigilator',lambda:api.verify_attempt('deliver_verify_alloc_0001',alloc['attempt'],1));frappe.db.commit()
                target,version,key=alloc['attempt'],2,'deliver_exhaust_key_0001'
            else:
                target,version,key=alloc4['attempt'],2,'deliver_retry_key_0001'
            calls=[];original=api._now
            def flaky():
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic delivery deadlock')
                return original()
            with patch.object(api,'_now',side_effect=flaky):
                if exhaust:
                    try:api.deliver_attempt(key,target,version)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.deliver_attempt(key,target,version)
            assert len(calls)==(4 if exhaust else 2)
            if exhaust:
                assert frappe.get_doc(api.ATTEMPT,target).status=='Verified'
            else:
                assert result['status']=='In Progress' and frappe.db.count(api.EXPOSURE,{'attempt':target,'event':'Delivered'})==9
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('deliver-whole-command-transient-recovery',lambda:deliver_transient(False))
        check('deliver-retry-exhaustion-bounded',lambda:deliver_transient(True))
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def deliver_second_site():
            assert frappe.db.count(api.CASE)==0 and frappe.db.count(api.ATTEMPT)==0
            assert frappe.db.count(api.RESPONSE)==0 and frappe.db.count(api.EXPOSURE)==0
            return {'delivery_absent_on_second_site':True}
        check('second-site-no-first-site-delivery-record',deliver_second_site)
        frappe.destroy();connect('placement-test.localhost')
        # --- Increment 5: objective scoring of sealed Digital attempts ---
        from toefl_house import scoring as _scoring
        check('score-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.score_attempt('score_pub_key_0000001',alloc2['attempt'],4))))
        check('score-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.score_attempt('score_auth_key_0000001',alloc2['attempt'],4))))
        check('score-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.score_attempt('score_out_key_0000001',alloc2['attempt'],4))))
        check('score-invigilator-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.score_attempt('score_inv_key_0000001',alloc2['attempt'],4))))
        check('score-before-seal-denied',lambda:denied(lambda:as_user('assessor',lambda:api.score_attempt('score_before_seal_0001',alloc4['attempt'],3))))
        scored=check('score-happy-path',lambda:as_user('assessor',lambda:api.score_attempt('score_attempt_key_0001',alloc2['attempt'],4)))
        assert scored['status']=='Marking' and scored['version']==5
        assert scored['presented']==9 and scored['missing']==8
        assert scored['correct']+scored['incorrect']==1
        assert scored['correct']+scored['incorrect']+scored['missing']==scored['presented']
        assert scored['scorer_version']==_scoring.SCORER_VERSION
        def score_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('assessor',lambda:api.score_attempt('score_attempt_key_0001',alloc2['attempt'],4))
            assert value==scored and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count(api.SCORE,{'attempt':alloc2['attempt']})==1
            return {'same_result':True,'one_score':True}
        check('score-idempotent-replay',score_replay)
        check('score-stale-version-denied',lambda:denied(lambda:as_user('assessor',lambda:api.score_attempt('score_stale_key_000001',alloc2['attempt'],4))))
        check('score-second-denied',lambda:denied(lambda:as_user('assessor',lambda:api.score_attempt('score_second_key_00001',alloc2['attempt'],5))))
        def score_missing_not_zero():
            assert sum(1 for item in scored['items'] if item['outcome']=='missing')==8
            assert all(item['outcome'] in ('correct','incorrect','missing') for item in scored['items'])
            # Skills use blueprint labels; missing rows are not filed as incorrect.
            assert scored['missing']==8 and scored['incorrect']>=0
            assert 'percent' not in scored and 'cutoff' not in scored and 'recommendation' not in scored
            return {'missing':8,'not_zero':True,'no_cutoff':True}
        check('score-missing-is-not-zero',score_missing_not_zero)
        def score_hides_keys():
            blob=json.dumps(scored)
            seed=frappe.db.get_value(api.MANIFEST,alloc2['manifest'],'seed')
            assert seed and seed not in blob
            assert 'answer' not in blob
            for item in scored['items']:
                assert 'item' not in item and 'family' not in item and 'option_id' not in item
            key_names=[row[0] for row in frappe.db.sql('select name from `tabTH Placement Key Revision`')]
            assert key_names and not any(name in blob for name in key_names)
            return {'items':len(scored['items']),'no_seed_or_key':True}
        check('score-projection-strips-keys',score_hides_keys)
        def score_determinism():
            form=json.loads(frappe.db.get_value(api.MANIFEST,{'attempt':alloc2['attempt']},'form_json'))
            latest=api._latest_responses(alloc2['attempt'])
            catalog=api._key_catalog(form)
            expected=_scoring.score(form,latest,catalog)
            assert [(i['order'],i['outcome']) for i in expected['items']]==[(i['order'],i['outcome']) for i in scored['items']]
            assert expected['missing']==scored['missing'] and expected['correct']==scored['correct']
            return {'rerun_identical':True,'scorer':_scoring.SCORER_VERSION}
        check('score-determinism',score_determinism)
        def score_reads():
            frappe.set_user(users['assessor'])
            for dt in (api.CASE,api.ATTEMPT,api.RESPONSE,api.SCORE):
                assert frappe.get_list(dt),dt
            assert cannot_list(api.MANIFEST) and cannot_list(api.GUARD) and cannot_list(api.KEY)
            frappe.set_user(users['invigilator'])
            assert cannot_list(api.SCORE)
            frappe.set_user(users['second_author'])
            assert cannot_list(api.SCORE) and cannot_list(api.ATTEMPT)
            frappe.set_user(users['publisher'])
            assert frappe.get_list(api.SCORE)
            frappe.set_user(users['auditor'])
            assert frappe.get_list(api.SCORE)
            return {'assessor_no_manifest_or_key':True,'invigilator_no_score':True}
        check('score-role-and-list-parity',score_reads)
        def score_generic_write():
            frappe.set_user(users['assessor']);doc=frappe.get_doc(api.SCORE,scored['score']);doc.scored_by='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('score-ignore-permissions-does-not-bypass-controller',score_generic_write)
        check('score-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.SCORE,scored['score']).db_set('result_hash','f'*64)))
        check('score-delete-denied',lambda:denied(lambda:frappe.delete_doc(api.SCORE,scored['score'],ignore_permissions=True)))
        def score_rollback_proof():
            frappe.set_user(users['assessor']);frappe.db.savepoint('score_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.SCORE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.SCORE:
                    raise RuntimeError('synthetic scoring insert failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.score_attempt('score_atomic_key_0001',alloc3['attempt'],4)
            except RuntimeError:frappe.db.rollback(save_point='score_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            assert frappe.get_doc(api.ATTEMPT,alloc3['attempt']).status=='Sealed'
            return {'real_database_rollback':True,'injected_boundary':'score insert'}
        check('score-atomic-score-rollback',score_rollback_proof)
        sealed4=check('score-seal-fourth',lambda:as_user('invigilator',lambda:api.seal_attempt('score_seal_alloc4_0001',alloc4['attempt'],3,'Submitted')))
        assert sealed4['status']=='Sealed' and sealed4['version']==4
        def score_transient(exhaust=False):
            frappe.set_user(users['assessor']);frappe.db.commit()
            if exhaust:
                as_user('invigilator',lambda:api.deliver_attempt('score_deliver_alloc_001',alloc['attempt'],2))
                as_user('invigilator',lambda:api.seal_attempt('score_seal_alloc_000001',alloc['attempt'],3,'Submitted'));frappe.db.commit()
                frappe.set_user(users['assessor'])
                target,version,key=alloc['attempt'],4,'score_exhaust_key_0001'
            else:
                target,version,key=alloc4['attempt'],4,'score_retry_key_00001'
            calls=[];original=_scoring.score
            def flaky(*args,**kwargs):
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic scoring deadlock')
                return original(*args,**kwargs)
            with patch.object(_scoring,'score',side_effect=flaky):
                if exhaust:
                    try:api.score_attempt(key,target,version)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.score_attempt(key,target,version)
            assert len(calls)==(4 if exhaust else 2)
            if exhaust:
                assert frappe.get_doc(api.ATTEMPT,target).status=='Sealed'
                assert frappe.db.count(api.SCORE,{'attempt':target})==0
            else:
                assert result['status']=='Marking' and frappe.db.count(api.SCORE,{'attempt':target})==1
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('score-whole-command-transient-recovery',lambda:score_transient(False))
        check('score-retry-exhaustion-bounded',lambda:score_transient(True))

        # --- Increment 6: independent review of marked Digital attempts ---
        check('review-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.review_attempt('review_pub_key_000001',alloc2['attempt'],5))))
        check('review-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.review_attempt('review_auth_key_000001',alloc2['attempt'],5))))
        check('review-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.review_attempt('review_out_key_0000001',alloc2['attempt'],5))))
        check('review-invigilator-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.review_attempt('review_inv_key_000001',alloc2['attempt'],5))))
        check('review-assessor-denied',lambda:denied(lambda:as_user('assessor',lambda:api.review_attempt('review_as_key_00000001',alloc2['attempt'],5))))
        check('review-before-score-denied',lambda:denied(lambda:as_user('reviewer',lambda:api.review_attempt('review_before_score_001',alloc3['attempt'],4))))
        def review_scorer_union_denied():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['assessor']);u.add_roles('Placement Reviewer');frappe.db.commit();frappe.clear_cache(user=u.name)
            try:return denied(lambda:as_user('assessor',lambda:api.review_attempt('review_self_key_0000001',alloc4['attempt'],5)))
            finally:
                frappe.set_user('Administrator');u=frappe.get_doc('User',users['assessor']);u.remove_roles('Placement Reviewer');frappe.db.commit();frappe.clear_cache(user=u.name)
        check('review-scorer-cannot-self-review',review_scorer_union_denied)
        reviewed=check('review-happy-path',lambda:as_user('reviewer',lambda:api.review_attempt('review_attempt_key_0001',alloc2['attempt'],5)))
        assert reviewed['status']=='Review' and reviewed['version']==6
        assert reviewed['reviewed_by']==users['reviewer']
        def review_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('reviewer',lambda:api.review_attempt('review_attempt_key_0001',alloc2['attempt'],5))
            assert value==reviewed and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_audit':True}
        check('review-idempotent-replay',review_replay)
        check('review-stale-version-denied',lambda:denied(lambda:as_user('reviewer',lambda:api.review_attempt('review_stale_key_00001',alloc2['attempt'],5))))
        check('review-second-denied',lambda:denied(lambda:as_user('reviewer',lambda:api.review_attempt('review_second_key_0001',alloc2['attempt'],6))))
        def review_reads():
            frappe.set_user(users['reviewer'])
            for dt in (api.CASE,api.ATTEMPT,api.RESPONSE,api.SCORE):
                assert frappe.get_list(dt),dt
            assert cannot_list(api.MANIFEST) and cannot_list(api.GUARD) and cannot_list(api.KEY)
            frappe.set_user(users['invigilator']);assert cannot_list(api.SCORE)
            frappe.set_user(users['second_author']);assert cannot_list(api.SCORE) and cannot_list(api.ATTEMPT)
            return {'reviewer_no_manifest_or_key':True}
        check('review-role-and-list-parity',review_reads)
        def review_generic_write():
            frappe.set_user(users['reviewer']);doc=frappe.get_doc(api.ATTEMPT,alloc2['attempt']);doc.reviewed_by='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('review-ignore-permissions-does-not-bypass-controller',review_generic_write)
        check('review-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.ATTEMPT,alloc2['attempt']).db_set('reviewed_by','forged@example.test')))
        def review_rollback_proof():
            frappe.set_user(users['reviewer']);frappe.db.savepoint('review_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.SCORE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic review audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.review_attempt('review_atomic_key_0001',alloc4['attempt'],5)
            except RuntimeError:frappe.db.rollback(save_point='review_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            assert frappe.get_doc(api.ATTEMPT,alloc4['attempt']).status=='Marking'
            return {'real_database_rollback':True,'injected_boundary':'review audit'}
        check('review-atomic-review-rollback',review_rollback_proof)
        def review_transient(exhaust=False):
            frappe.set_user(users['reviewer']);frappe.db.commit()
            if exhaust:
                as_user('assessor',lambda:api.score_attempt('review_score_alloc_0001',alloc['attempt'],4));frappe.db.commit()
                frappe.set_user(users['reviewer'])
                target,version,key=alloc['attempt'],5,'review_exhaust_key_0001'
            else:
                target,version,key=alloc4['attempt'],5,'review_retry_key_00001'
            calls=[];original=api._now
            def flaky():
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic review deadlock')
                return original()
            with patch.object(api,'_now',side_effect=flaky):
                if exhaust:
                    try:api.review_attempt(key,target,version)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.review_attempt(key,target,version)
            assert len(calls)==(4 if exhaust else 2)
            if exhaust:
                assert frappe.get_doc(api.ATTEMPT,target).status=='Marking'
                assert not frappe.db.get_value(api.ATTEMPT,target,'reviewed_by')
            else:
                assert result['status']=='Review' and frappe.db.get_value(api.ATTEMPT,target,'reviewed_by')==users['reviewer']
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('review-whole-command-transient-recovery',lambda:review_transient(False))
        check('review-retry-exhaustion-bounded',lambda:review_transient(True))

        # --- Increment 7: independent finalization of reviewed Digital attempts ---
        check('finalize-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.finalize_attempt('finalize_pub_key_00001',alloc2['attempt'],6))))
        check('finalize-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.finalize_attempt('finalize_auth_key_0001',alloc2['attempt'],6))))
        check('finalize-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.finalize_attempt('finalize_out_key_00001',alloc2['attempt'],6))))
        check('finalize-invigilator-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.finalize_attempt('finalize_inv_key_0001',alloc2['attempt'],6))))
        check('finalize-assessor-denied',lambda:denied(lambda:as_user('assessor',lambda:api.finalize_attempt('finalize_as_key_000001',alloc2['attempt'],6))))
        check('finalize-reviewer-denied',lambda:denied(lambda:as_user('reviewer',lambda:api.finalize_attempt('finalize_self_key_0001',alloc2['attempt'],6))))
        check('finalize-before-review-denied',lambda:denied(lambda:as_user('reviewer2',lambda:api.finalize_attempt('finalize_before_rev_001',alloc3['attempt'],4))))
        def finalize_scorer_union_denied():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['assessor']);u.add_roles('Placement Reviewer');frappe.db.commit();frappe.clear_cache(user=u.name)
            try:return denied(lambda:as_user('assessor',lambda:api.finalize_attempt('finalize_scorer_key_001',alloc4['attempt'],6)))
            finally:
                frappe.set_user('Administrator');u=frappe.get_doc('User',users['assessor']);u.remove_roles('Placement Reviewer');frappe.db.commit();frappe.clear_cache(user=u.name)
        check('finalize-scorer-cannot-finalize',finalize_scorer_union_denied)
        finalized=check('finalize-happy-path',lambda:as_user('reviewer2',lambda:api.finalize_attempt('finalize_attempt_key_001',alloc2['attempt'],6)))
        assert finalized['status']=='Finalized' and finalized['version']==7
        assert finalized['finalized_by']==users['reviewer2']
        assert 'recommendation' not in finalized and 'percent' not in finalized and 'cutoff' not in finalized
        def finalize_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('reviewer2',lambda:api.finalize_attempt('finalize_attempt_key_001',alloc2['attempt'],6))
            assert value==finalized and frappe.db.count(api.AUDIT)==count
            return {'same_result':True,'no_duplicate_audit':True}
        check('finalize-idempotent-replay',finalize_replay)
        check('finalize-stale-version-denied',lambda:denied(lambda:as_user('reviewer2',lambda:api.finalize_attempt('finalize_stale_key_0001',alloc2['attempt'],6))))
        check('finalize-second-denied',lambda:denied(lambda:as_user('reviewer2',lambda:api.finalize_attempt('finalize_second_key_001',alloc2['attempt'],7))))
        def finalize_reads():
            frappe.set_user(users['reviewer2'])
            for dt in (api.CASE,api.ATTEMPT,api.RESPONSE,api.SCORE):
                assert frappe.get_list(dt),dt
            assert cannot_list(api.MANIFEST) and cannot_list(api.GUARD) and cannot_list(api.KEY)
            frappe.set_user(users['invigilator']);assert cannot_list(api.SCORE)
            frappe.set_user(users['second_author']);assert cannot_list(api.SCORE) and cannot_list(api.ATTEMPT)
            return {'finalizer_no_manifest_or_key':True}
        check('finalize-role-and-list-parity',finalize_reads)
        def finalize_generic_write():
            frappe.set_user(users['reviewer2']);doc=frappe.get_doc(api.ATTEMPT,alloc2['attempt']);doc.finalized_by='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('finalize-ignore-permissions-does-not-bypass-controller',finalize_generic_write)
        check('finalize-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.ATTEMPT,alloc2['attempt']).db_set('finalized_by','forged@example.test')))
        def finalize_rollback_proof():
            frappe.set_user(users['reviewer2']);frappe.db.savepoint('finalize_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.SCORE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic finalize audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.finalize_attempt('finalize_atomic_key_001',alloc4['attempt'],6)
            except RuntimeError:frappe.db.rollback(save_point='finalize_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            assert frappe.get_doc(api.ATTEMPT,alloc4['attempt']).status=='Review'
            return {'real_database_rollback':True,'injected_boundary':'finalize audit'}
        check('finalize-atomic-finalize-rollback',finalize_rollback_proof)
        def finalize_transient(exhaust=False):
            frappe.set_user(users['reviewer2']);frappe.db.commit()
            if exhaust:
                as_user('reviewer',lambda:api.review_attempt('finalize_review_alloc_01',alloc['attempt'],5));frappe.db.commit()
                frappe.set_user(users['reviewer2'])
                target,version,key=alloc['attempt'],6,'finalize_exhaust_key_001'
            else:
                target,version,key=alloc4['attempt'],6,'finalize_retry_key_0001'
            calls=[];original=api._now
            def flaky():
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic finalize deadlock')
                return original()
            with patch.object(api,'_now',side_effect=flaky):
                if exhaust:
                    try:api.finalize_attempt(key,target,version)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.finalize_attempt(key,target,version)
            assert len(calls)==(4 if exhaust else 2)
            if exhaust:
                assert frappe.get_doc(api.ATTEMPT,target).status=='Review'
                assert not frappe.db.get_value(api.ATTEMPT,target,'finalized_by')
            else:
                assert result['status']=='Finalized' and frappe.db.get_value(api.ATTEMPT,target,'finalized_by')==users['reviewer2']
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('finalize-whole-command-transient-recovery',lambda:finalize_transient(False))
        check('finalize-retry-exhaustion-bounded',lambda:finalize_transient(True))
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def score_second_site():
            assert frappe.db.count(api.SCORE)==0 and frappe.db.count(api.RESPONSE)==0
            return {'score_absent_on_second_site':True}
        check('second-site-no-first-site-score-record',score_second_site)
        def review_second_site():
            assert frappe.db.count(api.ATTEMPT)==0
            return {'review_absent_on_second_site':True}
        check('second-site-no-first-site-review-record',review_second_site)
        def finalize_second_site():
            assert frappe.db.count(api.ATTEMPT)==0
            return {'finalize_absent_on_second_site':True}
        check('second-site-no-first-site-finalize-record',finalize_second_site)
        frappe.destroy();connect('placement-test.localhost')

        # --- Placement closure: course map + internal decision + controlled release ---
        def correct_answer(item_name):
            key=frappe.db.get_value(api.ITEM,item_name,'key_revision')
            return frappe.db.get_value(api.KEY,key,'answer')
        def digital_finalize(case_name,prefix,bp_name=None,bp_ver=3):
            bp_name=bp_name or cfgx['small_bp']
            alloc=as_user('publisher',lambda:api.allocate_attempt(prefix+'_alloc01',case_name,bp_name,bp_ver,pol_name,3))
            as_user('invigilator',lambda:api.verify_attempt(prefix+'_ver0001',alloc['attempt'],1))
            as_user('invigilator',lambda:api.deliver_attempt(prefix+'_del0001',alloc['attempt'],2))
            form=json.loads(frappe.db.get_value(api.MANIFEST,{'attempt':alloc['attempt']},'form_json'))
            for entry in form['items']:
                occ=entry['order'];answer=correct_answer(entry['item'])
                as_user('invigilator',lambda occ=occ,answer=answer:api.save_response(prefix+'_save%03d'%occ,alloc['attempt'],3,occ,0,answer,0))
            as_user('invigilator',lambda:api.seal_attempt(prefix+'_seal001',alloc['attempt'],3,'Submitted'))
            scored=as_user('assessor',lambda:api.score_attempt(prefix+'_score01',alloc['attempt'],4))
            assert scored['correct']>=1 and scored['missing']==0,scored
            as_user('reviewer',lambda:api.review_attempt(prefix+'_rev0001',alloc['attempt'],5))
            fin=as_user('reviewer2',lambda:api.finalize_attempt(prefix+'_fin0001',alloc['attempt'],6))
            assert fin['status']=='Finalized' and fin['version']==7
            return alloc
        check('decision-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:api.release_decision('decision_pub_key_00001',alloc2['attempt'],7))))
        check('decision-author-denied',lambda:denied(lambda:as_user('second_author',lambda:api.release_decision('decision_auth_key_0001',alloc2['attempt'],7))))
        check('decision-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:api.release_decision('decision_out_key_00001',alloc2['attempt'],7))))
        check('decision-invigilator-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.release_decision('decision_inv_key_0001',alloc2['attempt'],7))))
        check('decision-assessor-denied',lambda:denied(lambda:as_user('assessor',lambda:api.release_decision('decision_as_key_000001',alloc2['attempt'],7))))
        check('decision-reviewer-denied',lambda:denied(lambda:as_user('reviewer',lambda:api.release_decision('decision_rev_key_00001',alloc2['attempt'],7))))
        check('decision-finalizer-denied',lambda:denied(lambda:as_user('reviewer2',lambda:api.release_decision('decision_fin_key_00001',alloc2['attempt'],7))))
        check('decision-before-finalize-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_before_fin_001',alloc['attempt'],6))))
        check('decision-missing-course-map-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_nomap_key001',alloc2['attempt'],7))))
        check('decision-invalid-course-map-denied',lambda:denied(lambda:as_user('author',lambda:api.create_draft_config('decision_bad_map_0001','course_map','SYN-CM-BAD-1',1,bad_map))))
        cmap=check('decision-course-map-published',lambda:publish_config_flow('SYN-CM-ALLOC-1',good_map,'course_map'))
        assert cmap['status']=='Published' and cmap['config']=='course_map'
        cmap2=check('decision-second-course-map-published',lambda:publish_config_flow('SYN-CM-ALLOC-2',good_map,'course_map'))
        check('decision-two-published-maps-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_twomap_key001',alloc2['attempt'],7))))
        check('decision-retire-second-course-map',lambda:as_user('publisher2',lambda:api.retire_config('decision_retire_map_001','course_map',cmap2['name'],3)))
        check('decision-all-missing-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_missing_ev001',alloc4['attempt'],7))))
        case5=check('decision-create-case',lambda:as_user('publisher',lambda:api.create_case('decision_case_key_0001',users['candidate5'])))
        alloc_dec=check('decision-digital-pipeline',lambda:digital_finalize(case5['name'],'decision_pipe_a'))
        released=check('decision-happy-path',lambda:as_user('releaser',lambda:api.release_decision('decision_release_key001',alloc_dec['attempt'],7)))
        assert released['status']=='Finalized' and released['version']==7
        assert released['internal_level']=='SYN-LEVEL-GENERAL' and released['course_code']=='SYN-COURSE-GENERAL'
        assert released['released_by']==users['releaser'] and released['validity_days']==90
        assert 'percent' not in released and 'cefr' not in released and 'toefl' not in released and 'composite' not in released
        assert frappe.get_doc(api.ATTEMPT,alloc_dec['attempt']).status=='Finalized'
        assert frappe.get_doc(api.CASE,case5['name']).status=='Open'
        def decision_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('releaser',lambda:api.release_decision('decision_release_key001',alloc_dec['attempt'],7))
            assert value==released and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count(api.DECISION,{'attempt':alloc_dec['attempt']})==1
            return {'same_result':True,'one_decision':True}
        check('decision-idempotent-replay',decision_replay)
        check('decision-stale-version-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_stale_key_0001',alloc_dec['attempt'],6))))
        check('decision-second-denied',lambda:denied(lambda:as_user('releaser',lambda:api.release_decision('decision_second_key_001',alloc_dec['attempt'],7))))
        def decision_reads():
            frappe.set_user(users['releaser'])
            for dt in (api.CASE,api.ATTEMPT,api.RESPONSE,api.SCORE,api.DECISION):
                assert frappe.get_list(dt),dt
            assert cannot_list(api.MANIFEST) and cannot_list(api.GUARD) and cannot_list(api.KEY)
            frappe.set_user(users['reviewer']);assert cannot_list(api.DECISION)
            frappe.set_user(users['assessor']);assert cannot_list(api.DECISION)
            frappe.set_user(users['invigilator']);assert cannot_list(api.DECISION)
            frappe.set_user(users['second_author']);assert cannot_list(api.DECISION) and cannot_list(api.ATTEMPT)
            frappe.set_user(users['publisher']);assert frappe.get_list(api.DECISION)
            frappe.set_user(users['auditor']);assert frappe.get_list(api.DECISION)
            return {'releaser_no_manifest_or_key':True,'staff_decision_readable':True}
        check('decision-role-and-list-parity',decision_reads)
        def decision_generic_write():
            frappe.set_user(users['releaser']);doc=frappe.get_doc(api.DECISION,released['decision']);doc.released_by='forged@example.test';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('decision-ignore-permissions-does-not-bypass-controller',decision_generic_write)
        check('decision-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(api.DECISION,released['decision']).db_set('result_hash','f'*64)))
        check('decision-delete-denied',lambda:denied(lambda:frappe.delete_doc(api.DECISION,released['decision'],ignore_permissions=True)))
        check('decision-post-finalize-attempt-mutation-denied',lambda:denied(lambda:as_user('invigilator',lambda:api.seal_attempt('decision_reseal_key_001',alloc_dec['attempt'],7,'Submitted'))))
        alloc_dec2=check('decision-second-digital-pipeline',lambda:digital_finalize(case5['name'],'decision_pipe_b'))
        def decision_rollback_proof():
            frappe.set_user(users['releaser']);frappe.db.savepoint('decision_atomic')
            old={dt:frappe.db.count(dt) for dt in (api.ATTEMPT,api.DECISION,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.DECISION:
                    raise RuntimeError('synthetic decision insert failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):api.release_decision('decision_atomic_key_001',alloc_dec2['attempt'],7)
            except RuntimeError:frappe.db.rollback(save_point='decision_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            assert frappe.get_doc(api.ATTEMPT,alloc_dec2['attempt']).status=='Finalized'
            assert frappe.db.count(api.DECISION,{'attempt':alloc_dec2['attempt']})==0
            return {'real_database_rollback':True,'injected_boundary':'decision insert'}
        check('decision-atomic-decision-rollback',decision_rollback_proof)
        def decision_transient(exhaust=False):
            frappe.set_user(users['releaser']);frappe.db.commit()
            if exhaust:
                extra=digital_finalize(case5['name'],'decision_pipe_c')
                frappe.set_user(users['releaser']);frappe.db.commit()
                target,version,key=extra['attempt'],7,'decision_exhaust_key001'
            else:
                target,version,key=alloc_dec2['attempt'],7,'decision_retry_key_0001'
            calls=[];original=api._now
            def flaky():
                calls.append(1)
                if exhaust or len(calls)==1:raise frappe.QueryDeadlockError('synthetic decision deadlock')
                return original()
            with patch.object(api,'_now',side_effect=flaky):
                if exhaust:
                    try:api.release_decision(key,target,version)
                    except frappe.QueryDeadlockError:pass
                    else:raise AssertionError('Retry exhaustion must fail closed')
                else:result=api.release_decision(key,target,version)
            assert len(calls)==(4 if exhaust else 2)
            if exhaust:
                assert frappe.get_doc(api.ATTEMPT,target).status=='Finalized'
                assert frappe.db.count(api.DECISION,{'attempt':target})==0
            else:
                assert result['status']=='Finalized' and frappe.db.count(api.DECISION,{'attempt':target})==1
            return {'attempts':len(calls),'whole_command_reentered':True,'exhaustion':exhaust}
        check('decision-whole-command-transient-recovery',lambda:decision_transient(False))
        check('decision-retry-exhaustion-bounded',lambda:decision_transient(True))
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def decision_second_site():
            assert frappe.db.count(api.DECISION)==0
            assert frappe.db.count(api.COURSE_MAP)==0
            return {'decision_absent_on_second_site':True}
        check('second-site-no-first-site-decision-record',decision_second_site)
        frappe.destroy();connect('placement-test.localhost')

        # --- Admission: thin decision over native Applicant/Student ---
        from frappe.utils.nestedset import get_root_of
        def placement_wrote_no_learner():
            assert frappe.db.count('Student')==before_counts['Student']
            assert frappe.db.count('Student Applicant')==before_counts['Student Applicant']
            assert frappe.db.count('Program Enrollment')==before_counts['Program Enrollment']
            return {'placement_no_student_or_applicant':True}
        check('placement-closed-without-student-or-applicant',placement_wrote_no_learner)
        def catalog():
            frappe.set_user('Administrator')
            if not frappe.db.exists('Academic Year','SYN-AY-2026'):
                frappe.get_doc(dict(doctype='Academic Year',academic_year_name='SYN-AY-2026',
                    year_start_date='2026-01-01',year_end_date='2026-12-31')).insert()
            if not frappe.db.exists('Program','SYN-PROGRAM-GENERAL'):
                frappe.get_doc(dict(doctype='Program',program_name='SYN-PROGRAM-GENERAL')).insert()
            if not frappe.db.exists('Customer Group','Student'):
                frappe.get_doc(dict(doctype='Customer Group',customer_group_name='Student',
                    parent_customer_group=get_root_of('Customer Group'),is_group=0)).insert()
            try:frappe.db.set_single_value('Education Settings','user_creation_skip',1)
            except Exception:pass
            return {'program':'SYN-PROGRAM-GENERAL','academic_year':'SYN-AY-2026'}
        cat=check('admission-native-catalog',catalog)
        REASON='Eligible after internal placement.'
        COND='Awaiting document verification only.'
        check('admission-unknown-program-denied',lambda:denied(lambda:as_user('officer',lambda:adm.record_applicant('adm_bad_program_0001',released['decision'],'SYNTHETIC Applicant','NOT-A-PROGRAM',cat['academic_year']))))
        check('admission-missing-placement-denied',lambda:denied(lambda:as_user('officer',lambda:adm.record_applicant('adm_bad_place_000001','missing-placement-decision','SYNTHETIC Applicant',cat['program'],cat['academic_year']))))
        check('admission-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:adm.record_applicant('adm_out_record_00001',released['decision'],'SYNTHETIC Applicant',cat['program'],cat['academic_year']))))
        check('admission-author-denied',lambda:denied(lambda:as_user('second_author',lambda:adm.record_applicant('adm_auth_record_0001',released['decision'],'SYNTHETIC Applicant',cat['program'],cat['academic_year']))))
        check('admission-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:adm.record_applicant('adm_pub_record_00001',released['decision'],'SYNTHETIC Applicant',cat['program'],cat['academic_year']))))
        app=check('admission-record-applicant',lambda:as_user('officer',lambda:adm.record_applicant('adm_record_app_00001',released['decision'],'SYNTHETIC Applicant',cat['program'],cat['academic_year'])))
        assert app['application_status']=='Applied' and app['paid']==0
        assert app['student_email_id']==users['candidate5']
        check('admission-duplicate-applicant-denied',lambda:denied(lambda:as_user('officer',lambda:adm.record_applicant('adm_dup_app_00000001',released['decision'],'SYNTHETIC Applicant',cat['program'],cat['academic_year']))))
        dec=check('admission-create-draft',lambda:as_user('officer',lambda:adm.create_admission('adm_create_key_00001',app['name'],released['decision'])))
        assert dec['status']=='Draft' and dec['version']==1
        check('admission-duplicate-active-denied',lambda:denied(lambda:as_user('officer',lambda:adm.create_admission('adm_dup_dec_00000001',app['name'],released['decision']))))
        check('admission-officer-self-review-denied',lambda:denied(lambda:as_user('officer',lambda:adm.review_admission('adm_self_review_00001',dec['name'],1))))
        check('admission-approver-review-denied',lambda:denied(lambda:as_user('approver',lambda:adm.review_admission('adm_appr_review_00001',dec['name'],1))))
        reviewed=check('admission-review',lambda:as_user('admissions_reviewer',lambda:adm.review_admission('adm_review_key_00001',dec['name'],1)))
        assert reviewed['status']=='Review' and reviewed['version']==2
        check('admission-officer-self-decide-denied',lambda:denied(lambda:as_user('officer',lambda:adm.decide_admission('adm_self_decide_00001',dec['name'],2,'Approved',REASON))))
        check('admission-reviewer-decide-denied',lambda:denied(lambda:as_user('admissions_reviewer',lambda:adm.decide_admission('adm_rev_decide_00001',dec['name'],2,'Approved',REASON))))
        approved=check('admission-approve',lambda:as_user('approver',lambda:adm.decide_admission('adm_decide_key_00001',dec['name'],2,'Approved',REASON)))
        assert approved['status']=='Approved' and approved['version']==3
        assert frappe.db.get_value('Student Applicant',app['name'],'application_status') in (None,'','Applied')
        check('admission-convert-before-accept-denied',lambda:denied(lambda:as_user('approver',lambda:adm.convert_applicant('adm_early_conv_00001',dec['name'],3))))
        check('admission-approver-self-accept-denied',lambda:denied(lambda:as_user('approver',lambda:adm.accept_offer('adm_self_accept_00001',dec['name'],3))))
        accepted=check('admission-accept-offer',lambda:as_user('officer',lambda:adm.accept_offer('adm_accept_key_00001',dec['name'],3)))
        assert accepted['accepted']==1 and accepted['status']=='Approved' and accepted['version']==4
        check('admission-officer-convert-denied',lambda:denied(lambda:as_user('officer',lambda:adm.convert_applicant('adm_off_conv_0000001',dec['name'],4))))
        converted=check('admission-convert-student',lambda:as_user('approver',lambda:adm.convert_applicant('adm_convert_key_00001',dec['name'],4)))
        assert converted['native_student'] and converted['version']==5
        assert converted['native_application_status']=='Admitted'
        assert converted['program_enrollment']==0
        assert frappe.db.count('Program Enrollment')==before_counts['Program Enrollment']
        assert frappe.db.count('Course Enrollment')==before_counts['Course Enrollment']
        assert frappe.db.count('Sales Invoice')==before_counts['Sales Invoice']
        assert frappe.db.count('GL Entry')==before_counts['GL Entry']
        assert frappe.db.count('Salary Slip')==before_counts['Salary Slip']
        def convert_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('approver',lambda:adm.convert_applicant('adm_convert_key_00001',dec['name'],4))
            assert value==converted and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count('Student',{'student_applicant':app['name']})==1
            return {'same_result':True,'one_student':True}
        check('admission-convert-idempotent',convert_replay)
        check('admission-stale-convert-denied',lambda:denied(lambda:as_user('approver',lambda:adm.convert_applicant('adm_stale_conv_00001',dec['name'],4))))
        check('admission-revoke-converted-denied',lambda:denied(lambda:as_user('approver',lambda:adm.revoke_admission('adm_rev_conv_0000001',dec['name'],5,REASON))))
        def enroll_contained():
            return denied(lambda:adm.deny_enroll_student(app['name']))
        check('admission-enroll-student-contained',enroll_contained)
        def pe_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Program Enrollment',student=converted['native_student'],
                program=cat['program'],academic_year=cat['academic_year'],enrollment_date=frappe.utils.today())).insert(ignore_permissions=True))
        check('admission-program-enrollment-denied',pe_denied)
        def adm_generic_write():
            frappe.set_user(users['officer']);doc=frappe.get_doc(adm.DECISION_DT,dec['name']);doc.status='Rejected';doc.flags.ignore_permissions=True
            return denied(lambda:doc.save(ignore_permissions=True))
        check('admission-ignore-permissions-does-not-bypass-controller',adm_generic_write)
        check('admission-direct-db-set-denied',lambda:denied(lambda:frappe.get_doc(adm.DECISION_DT,dec['name']).db_set('status','Rejected')))
        check('admission-delete-denied',lambda:denied(lambda:frappe.delete_doc(adm.DECISION_DT,dec['name'],ignore_permissions=True)))
        def release_for(label,prefix):
            case=as_user('publisher',lambda:api.create_case(prefix+'_case0000001',users[label]))
            alloc=digital_finalize(case['name'],prefix)
            rel=as_user('releaser',lambda:api.release_decision(prefix+'_rel0000001',alloc['attempt'],7))
            return rel
        rel6=check('admission-extra-released-withdraw',lambda:release_for('candidate6','adm_pipe_w'))
        app6=check('admission-record-withdraw-applicant',lambda:as_user('officer',lambda:adm.record_applicant('adm_record_w_0000001',rel6['decision'],'SYNTHETIC Withdraw',cat['program'],cat['academic_year'])))
        dec6=check('admission-create-withdraw-draft',lambda:as_user('officer',lambda:adm.create_admission('adm_create_w_0000001',app6['name'],rel6['decision'])))
        withdrawn=check('admission-withdraw',lambda:as_user('officer',lambda:adm.withdraw_admission('adm_withdraw_key_0001',dec6['name'],1,REASON)))
        assert withdrawn['status']=='Withdrawn'
        check('admission-withdraw-other-denied',lambda:denied(lambda:as_user('admissions_reviewer',lambda:adm.withdraw_admission('adm_withdraw_other01',dec6['name'],2,REASON))))
        rel7=check('admission-extra-released-reject',lambda:release_for('candidate7','adm_pipe_r'))
        app7=check('admission-record-reject-applicant',lambda:as_user('officer',lambda:adm.record_applicant('adm_record_r_0000001',rel7['decision'],'SYNTHETIC Reject',cat['program'],cat['academic_year'])))
        dec7=check('admission-create-reject-draft',lambda:as_user('officer',lambda:adm.create_admission('adm_create_r_0000001',app7['name'],rel7['decision'])))
        as_user('admissions_reviewer',lambda:adm.review_admission('adm_review_r_0000001',dec7['name'],1))
        rejected=check('admission-reject',lambda:as_user('approver',lambda:adm.decide_admission('adm_decide_r_0000001',dec7['name'],2,'Rejected',REASON)))
        assert rejected['status']=='Rejected'
        assert frappe.db.get_value('Student Applicant',app7['name'],'application_status') in (None,'','Applied')
        def reject_no_student():
            count=frappe.db.count('Student',{'student_applicant':app7['name']})
            assert count==0
            return {'students':0}
        check('admission-reject-does-not-convert',reject_no_student)
        rel8=check('admission-extra-released-conditional',lambda:release_for('candidate8','adm_pipe_c'))
        app8=check('admission-record-conditional-applicant',lambda:as_user('officer',lambda:adm.record_applicant('adm_record_c_0000001',rel8['decision'],'SYNTHETIC Conditional',cat['program'],cat['academic_year'])))
        dec8=check('admission-create-conditional-draft',lambda:as_user('officer',lambda:adm.create_admission('adm_create_c_0000001',app8['name'],rel8['decision'])))
        as_user('admissions_reviewer',lambda:adm.review_admission('adm_review_c_0000001',dec8['name'],1))
        conditional=check('admission-conditional',lambda:as_user('approver',lambda:adm.decide_admission('adm_decide_c_0000001',dec8['name'],2,'Conditional',REASON,COND)))
        assert conditional['status']=='Conditional' and conditional['conditions']==COND
        as_user('officer',lambda:adm.accept_offer('adm_accept_c_0000001',dec8['name'],3))
        check('admission-conditional-convert-denied',lambda:denied(lambda:as_user('approver',lambda:adm.convert_applicant('adm_cond_conv_000001',dec8['name'],4))))
        def expire_now():
            started=frappe.utils.get_datetime(rel8['expires_at'])
            with patch.object(adm,'_now',return_value=started+timedelta(days=1)):
                value=as_user('officer',lambda:adm.expire_admission('adm_expire_key_00001',dec8['name'],4))
            assert value['status']=='Expired'
            return {'status':'Expired'}
        check('admission-expire-after-placement-validity',expire_now)
        def adm_reads():
            frappe.set_user(users['officer']);assert frappe.get_list(adm.DECISION_DT)
            frappe.set_user(users['admissions_reviewer']);assert frappe.get_list(adm.DECISION_DT)
            frappe.set_user(users['approver']);assert frappe.get_list(adm.DECISION_DT)
            frappe.set_user(users['admissions_auditor']);assert frappe.get_list(adm.DECISION_DT)
            frappe.set_user(users['second_author'])
            try:listed=frappe.get_list(adm.DECISION_DT)
            except frappe.PermissionError:listed=[]
            assert not listed
            frappe.set_user(users['publisher'])
            try:listed=frappe.get_list(adm.DECISION_DT)
            except frappe.PermissionError:listed=[]
            assert not listed
            return {'admission_staff_only':True}
        check('admission-role-and-list-parity',adm_reads)
        def adm_rollback_proof():
            frappe.set_user(users['officer']);frappe.db.savepoint('adm_atomic')
            old={dt:frappe.db.count(dt) for dt in (adm.DECISION_DT,api.OP,api.AUDIT,'Student Applicant')}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic admission audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):
                    adm.create_admission('adm_atomic_key_00001',app6['name'],rel6['decision'])
            except RuntimeError:frappe.db.rollback(save_point='adm_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            return {'real_database_rollback':True,'injected_boundary':'admission audit'}
        check('admission-atomic-decision-rollback',adm_rollback_proof)
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def adm_second_site():
            assert frappe.db.count(adm.DECISION_DT)==0
            assert frappe.db.count('Student Applicant')==0
            return {'admission_absent_on_second_site':True}
        check('second-site-no-first-site-admission-record',adm_second_site)
        frappe.destroy();connect('placement-test.localhost')

        # --- Enrollment: native Program Enrollment after converted admission ---
        def enrollment_catalog():
            frappe.set_user('Administrator')
            if not frappe.db.exists('Course','SYN-COURSE-CORE'):
                frappe.get_doc(dict(doctype='Course',course_name='SYN-COURSE-CORE')).insert()
            program=frappe.get_doc('Program','SYN-PROGRAM-GENERAL')
            if not any((row.course=='SYN-COURSE-CORE') for row in (program.get('courses') or [])):
                program.append('courses',dict(course='SYN-COURSE-CORE',required=1))
                program.save()
            return {'course':'SYN-COURSE-CORE','program':'SYN-PROGRAM-GENERAL'}
        check('enrollment-native-catalog',enrollment_catalog)
        check('enrollment-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:enr.enroll_in_program('enr_out_key_00000001',dec['name']))))
        check('enrollment-author-denied',lambda:denied(lambda:as_user('second_author',lambda:enr.enroll_in_program('enr_auth_key_0000001',dec['name']))))
        check('enrollment-admission-officer-denied',lambda:denied(lambda:as_user('officer',lambda:enr.enroll_in_program('enr_off_key_00000001',dec['name']))))
        check('enrollment-approver-denied',lambda:denied(lambda:as_user('approver',lambda:enr.enroll_in_program('enr_appr_key_0000001',dec['name']))))
        check('enrollment-publisher-denied',lambda:denied(lambda:as_user('publisher',lambda:enr.enroll_in_program('enr_pub_key_00000001',dec['name']))))
        check('enrollment-withdrawn-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_withdraw_key_0001',dec6['name']))))
        check('enrollment-rejected-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_reject_key_000001',dec7['name']))))
        check('enrollment-expired-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_expire_key_000001',dec8['name']))))
        def policy_authority_matrix():
            """Owner-only configuration for the eight owner-configurable policies.

            The Course Owner creates one policy shell per policy inside a single
            savepoint (positive control). Every other actor, including the senior
            operating roles and the Administrator account, must be refused by the
            business_policy authority gate for create, version and status. That
            gate runs before any argument is validated, so the refusal is
            authorization evidence and not an input error. The savepoint is rolled
            back, so no synthetic policy outlives this check.
            """
            from toefl_house.academic import catalog_linkage as _linkm
            from toefl_house.admission import policies as _admp
            from toefl_house.enrollment import exits as _enrx
            from toefl_house.finance import policies as _billp
            from toefl_house.operations import owner_configuration as _ocfg
            from toefl_house.teaching import adjustment_posting as _adjp
            from toefl_house.teaching import attendance_corrections as _teac
            from toefl_house.teaching import policies as _teap
            today_=str(frappe.utils.today())
            # (label, table, create, set_version, set_status, version_args_after_policy)
            P=[
                ('owner_operations','TH Owner Operations Policy',_ocfg.create_owner_operations_policy,
                 _ocfg.set_owner_operations_policy_version,_ocfg.set_owner_operations_policy_status,
                 (today_,'SYN refusal probe',1,1,0,0,0,0,0,1,'02:00',1,'Keep','','Custody',1)),
                ('catalog_linkage','TH Catalog Linkage Policy',_linkm.create_catalog_linkage_policy,
                 _linkm.set_catalog_linkage_version,_linkm.set_catalog_linkage_status,
                 (today_,'SYN refusal probe','Advisory')),
                ('returning_student','TH Returning Student Policy',_admp.create_returning_student_policy,
                 _admp.set_returning_student_policy_version,_admp.set_returning_student_policy_status,
                 (today_,'SYN refusal probe','Advisory')),
                ('enrollment_exit','TH Enrollment Exit Policy',_enrx.create_enrollment_exit_policy,
                 _enrx.set_enrollment_exit_policy_version,_enrx.set_enrollment_exit_policy_status,
                 (today_,'SYN refusal probe','Academic Manager','D5-SUPERSESSION:SYNTHETIC-REFUSAL')),
                ('billing','TH Billing Policy',_billp.create_billing_policy,
                 _billp.set_billing_policy_version,_billp.set_billing_policy_status,
                 (today_,'SYN refusal probe',7,7,'released')),
                ('roster_change','TH Roster Change Policy',_teap.create_roster_change_policy,
                 _teap.set_roster_change_policy_version,_teap.set_roster_change_policy_status,
                 (today_,'SYN refusal probe',today_)),
                ('attendance_correction','TH Attendance Correction Policy',_teac.create_attendance_correction_policy,
                 _teac.set_attendance_correction_policy_version,_teac.set_attendance_correction_policy_status,
                 (today_,'SYN refusal probe','Academic Manager',1)),
                ('adjustment_posting','TH Adjustment Posting Policy',_adjp.create_adjustment_posting_policy,
                 _adjp.set_adjustment_posting_version,_adjp.set_adjustment_posting_status,
                 (today_,'SYN refusal probe',0)),
            ]
            tables=sorted({row[1] for row in P})
            before={t:frappe.db.count(t) for t in tables}
            ACTORS=['general_manager','academic_manager','finance_manager','enrollment_officer',
                    'finance_officer','teaching_scheduler','attendance_recorder','receptionist',
                    'teacher_one','outsider','Administrator']
            def refused(fn):
                frappe.db.savepoint('pam_deny')
                try:fn()
                except frappe.PermissionError as exc:
                    assert 'Course Owner' in str(exc),str(exc)
                    return 'PermissionError'
                else:raise AssertionError('business_policy gate accepted a non-owner')
                finally:frappe.db.rollback(save_point='pam_deny')
            frappe.db.savepoint('pam_shell')
            try:
                shells={}
                codes={}
                frappe.set_user(users['course_owner'])
                for label,table,create,_setv,_sets,_args in P:
                    code='SYN-PAM-'+label.upper().replace('_','-')[:20]
                    shells[label]=create('pam_%s_create_0001'%label[:10],code,'SYN refusal probe','')['name']
                    codes[label]=code
                    assert frappe.db.exists(table,shells[label]),(table,shells[label])
                counts={}
                for actor in ACTORS:
                    user='Administrator' if actor=='Administrator' else users[actor]
                    if actor!='Administrator':
                        assert 'Course Owner' not in frappe.get_roles(user),(actor,'holds Course Owner')
                    frappe.set_user(user)
                    n=0
                    for label,table,create,setv,sets,args in P:
                        pol=codes[label]
                        assert refused(lambda:create('pam_%s_deny_%s'%(actor[:6],label[:6]),'SYN-PAM-DENY-'+label.upper().replace('_','-')[:16],'SYN refusal probe',''))=='PermissionError'
                        assert refused(lambda:setv('pam_%s_vdeny_%s'%(actor[:5],label[:5]),pol,*args))=='PermissionError'
                        assert refused(lambda:sets('pam_%s_sdeny_%s'%(actor[:5],label[:5]),pol,0))=='PermissionError'
                        n+=3
                    counts[actor]=n
                frappe.set_user(users['course_owner'])
                for t in tables:
                    assert frappe.db.count(t)==before[t]+sum(1 for r in P if r[1]==t),(t,before[t],frappe.db.count(t))
            finally:
                frappe.db.rollback(save_point='pam_shell')
                frappe.set_user('Administrator')
            for t in tables:
                assert frappe.db.count(t)==before[t],('shell leaked',t,before[t],frappe.db.count(t))
            assert all(v==24 for v in counts.values()),counts
            return {'policies':[r[0] for r in P],'actors':ACTORS,'refusals_per_actor':24,'refused_total':24*len(ACTORS)}
        check('policy-owner-only-authority-matrix',policy_authority_matrix)

        def owner_operations_lifecycle():
            """Owner Operations Policy: validated-snapshot gate and fail-closed off-switch.

            Runs in one savepoint as the Course Owner. A saved but unvalidated
            version must not resolve as live policy; validation makes it live; an
            invalid version is refused and leaves the version table unchanged;
            retiring the policy fails closed again. Each command leaves a receipt.
            """
            from toefl_house.operations import owner_configuration as _ocfg
            order=['reporting_review_days','capacity_target','tax_enabled','tax_rate','tax_inclusive',
                   'transfer_allowed','withdrawal_allowed','calendar_notice_days','backup_schedule_time',
                   'backup_retention_versions','backup_retention_behavior','backup_recovery_public_key',
                   'custody_requirement','recovery_quorum']
            key_block='-----BEGIN PGP PUBLIC KEY BLOCK-----\nSYNTHETIC-RUNTIME-PROBE-NOT-A-KEY\n-----END PGP PUBLIC KEY BLOCK-----'
            good=dict(reporting_review_days=30,capacity_target=12,tax_enabled=0,tax_rate=0,tax_inclusive=0,
                      transfer_allowed=0,withdrawal_allowed=0,calendar_notice_days=14,
                      backup_schedule_time='02:30',backup_retention_versions=7,
                      backup_retention_behavior=_ocfg.RETENTION_DELETE_BEYOND_KEEP,
                      backup_recovery_public_key=key_block,custody_requirement='SYN custody probe',recovery_quorum=2)
            code='SYN-OPS-PROBE'
            today_=str(frappe.utils.today())
            VERSIONS='TH Owner Operations Policy Version'
            def set_version(rk,values):
                return _ocfg.set_owner_operations_policy_version(rk,code,today_,'SYN owner ops probe',*[values[k] for k in order])
            def refused_invalid(fn):
                frappe.db.savepoint('ops_bad')
                try:fn()
                except frappe.ValidationError as exc:return str(exc)
                else:raise AssertionError('invalid owner operations version was accepted')
                finally:frappe.db.rollback(save_point='ops_bad')
            frappe.db.savepoint('ops_life')
            try:
                frappe.set_user(users['course_owner'])
                assert _ocfg.governing_owner_operations()=={},'terms resolved with no policy'
                assert _ocfg.current_backup_policy()['configured'] is False
                pol=_ocfg.create_owner_operations_policy('ops_life_create_0001',code,'SYN owner ops probe','')
                assert pol['name'] and pol['version_count']==0,pol
                assert _ocfg.governing_owner_operations()=={},'empty policy resolved terms'
                v1=set_version('ops_life_version_0001',good)
                assert v1['version_count']==1,v1
                assert _ocfg.governing_owner_operations()=={},'saved-but-unvalidated version resolved as live policy'
                assert _ocfg.current_backup_policy()['configured'] is False
                n_versions=frappe.db.count(VERSIONS)
                reason=refused_invalid(lambda:set_version('ops_life_bad_000001',dict(good,backup_retention_behavior='Keep forever')))
                assert 'retention behavior' in reason.lower() or 'backup retention' in reason.lower(),reason
                reason2=refused_invalid(lambda:set_version('ops_life_bad_000002',dict(good,backup_schedule_time='25:99')))
                assert 'HH:MM' in reason2,reason2
                assert frappe.db.count(VERSIONS)==n_versions,'refused version was written'
                val=_ocfg.validate_owner_operations_policy('ops_life_validate_01',code)
                assert val['version_count']==1 and val['status']=='Active',val
                live=_ocfg.governing_owner_operations()
                # governing terms carry the database value (a timedelta); normalize as the consumer does
                assert live and _ocfg._backup_schedule_time(live['backup_schedule_time'])=='02:30',live
                # D18: a validated policy cannot silently turn on backup.
                cur=_ocfg.current_backup_policy()
                assert cur == {'configured':False,'status':'OFF'},cur
                assert _ocfg.current_backup_public_key_b64()=='','Off exposed a recovery key'
                assert _ocfg.backup_switch_state()['enabled'] is False
                enabled=_ocfg.set_backup_enabled('ops_life_switch_on_001',1)
                assert enabled['status']=='ON' and enabled['enabled'] is True,enabled
                cur=_ocfg.current_backup_policy()
                assert cur['configured'] is True and cur['status']=='CONFIGURED',cur
                assert cur['schedule_time']=='02:30' and cur['retention_versions']==7,cur
                assert cur['retention_behavior']==_ocfg.RETENTION_DELETE_BEYOND_KEEP,cur
                prior_hash=cur['policy_hash']
                switched_off=_ocfg.set_backup_enabled('ops_life_switch_off_001',0)
                assert switched_off['status']=='OFF' and switched_off['enabled'] is False,switched_off
                assert _ocfg.current_backup_policy()=={'configured':False,'status':'OFF'}
                assert _ocfg.current_backup_public_key_b64()=='','Off exposed recovery key'
                enabled_again=_ocfg.set_backup_enabled('ops_life_switch_on_002',1)
                assert enabled_again['status']=='ON',enabled_again
                after_reenable=_ocfg.current_backup_policy()
                assert after_reenable['configured'] is True,after_reenable
                assert after_reenable['policy_hash']!=prior_hash,'old backup receipt identity reused'
                off=_ocfg.set_owner_operations_policy_status('ops_life_retire_0001',code,0)
                assert off['status']=='Retired',off
                assert _ocfg.governing_owner_operations()=={},'retired policy still resolves terms'
                assert _ocfg.current_backup_policy()['configured'] is False
                kinds=set(frappe.db.get_all('TH Configuration Operation',filters={'actor':users['course_owner']},pluck='kind'))
                need={'create_owner_operations_policy','set_owner_operations_policy_version',
                      'validate_owner_operations_policy','set_owner_operations_policy_status',
                      'set_backup_enabled'}
                assert need<=kinds,sorted(kinds)
                return {'policy':pol['name'],'versions_written':1,'refused_invalid':2,
                        'receipts':sorted(need)}
            finally:
                frappe.db.rollback(save_point='ops_life')
                frappe.set_user('Administrator')
        check('owner-operations-lifecycle-validated-gate-off-switch',owner_operations_lifecycle)

        def independent_backup_first_run():
            from toefl_house.operations import owner_configuration as backup_config

            def configure(key, count=3):
                return backup_config.configure_local_backup_policy(
                    key, '02:30', count, backup_config.RETENTION_DELETE_BEYOND_KEEP,
                    '-----BEGIN PGP PUBLIC KEY BLOCK-----\nSYNTHETIC-RUNTIME-PROBE-NOT-A-KEY\n'
                    '-----END PGP PUBLIC KEY BLOCK-----',
                    'Synthetic Owner custody evidence', 2, 'Synthetic first-run qualification')

            frappe.db.savepoint('backup_first_run')
            try:
                assert not frappe.db.count(backup_config.POLICY)
                denied(lambda: as_user('enrollment_officer', lambda: configure('syn_backup_deny_001')))
                result = as_user('course_owner', lambda: configure('syn_backup_first_001'))
                assert result['status'] == 'Validated', result
                assert as_user('course_owner', lambda: configure('syn_backup_first_001')) == result
                assert backup_config.current_backup_policy() == {'configured': False, 'status': 'OFF'}
                backup_config.set_backup_enabled('syn_backup_enable_001', 1)
                live = backup_config.current_backup_policy()
                assert live['configured'] and live['schedule_time'] == '02:30' and live['retention_versions'] == 3, live
                assert not frappe.db.count(backup_config.POLICY)
                assert backup_config.governing_owner_operations() == {}
                assert backup_config.current_backup_public_key_b64()
                configure('syn_backup_change_001', 4)
                revised = backup_config.current_backup_policy()
                assert revised['retention_versions'] == 4 and revised['policy_hash'] != live['policy_hash'], revised
                backup_config.set_backup_enabled('syn_backup_disable_01', 0)
                assert backup_config.current_backup_policy() == {'configured': False, 'status': 'OFF'}
                assert backup_config.current_backup_public_key_b64() == ''
                return {'schedule': live['schedule_time'], 'keep_count': live['retention_versions'],
                        'owner_operations_policy_created': False}
            finally:
                frappe.db.rollback(save_point='backup_first_run')
                frappe.set_user('Administrator')

        check('independent-backup-first-run-has-no-unapproved-business-terms', independent_backup_first_run)
        from toefl_house.academic import catalog_linkage as linkm
        check('enrollment-linkage-unconfigured-denied',lambda:unavailable(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('s12_nopolicy_0000001',dec['name'])),'No active catalog linkage policy'))
        def linkage_fixture():
            # S12 (OD-NEW-09): the catalog linkage fixture. No policy
            # exists before this point (proven by the check above); the
            # fixture enforces linkage for every enrollment below. All
            # journey programs below are unmapped native programs, which
            # stay allowed under enforcing. Enforcement is fixture
            # configuration, not approved operational policy.
            frappe.set_user('Administrator')
            pol=as_user('course_owner',lambda:linkm.create_catalog_linkage_policy(
                's12_linkpol_create01','SYN-LINKAGE','SYN linkage rule'))
            assert pol['version_count']==0,pol
            v1=as_user('course_owner',lambda:linkm.set_catalog_linkage_version(
                's12_linkpol_versn001','SYN-LINKAGE','2026-01-01',
                'SYN fixture enforces catalog linkage','enforcing'))
            assert v1['governing_enforcement']=='enforcing',v1
            frappe.db.commit()
            return {'policy':pol['name']}
        check('enrollment-linkage-fixture',linkage_fixture)
        def enroll_rollback_proof():
            frappe.set_user(users['enrollment_officer']);frappe.db.savepoint('enr_atomic')
            old={dt:frappe.db.count(dt) for dt in (enr.PE,enr.CE,api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic enrollment audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):
                    enr.enroll_in_program('enr_atomic_key_00001',dec['name'])
            except RuntimeError:frappe.db.rollback(save_point='enr_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            return {'real_database_rollback':True,'injected_boundary':'enrollment audit'}
        check('enrollment-atomic-enrollment-rollback',enroll_rollback_proof)
        enrolled=check('enrollment-happy-path',lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_enroll_key_00001',dec['name'])))
        assert enrolled['docstatus']==1 and enrolled['student']==converted['native_student']
        assert enrolled['program']==cat['program'] and enrolled['course_enrollments']==1
        assert enrolled['sales_invoice']==0
        assert frappe.db.count('Sales Invoice')==before_counts['Sales Invoice']
        assert frappe.db.count('GL Entry')==before_counts['GL Entry']
        assert frappe.db.count('Salary Slip')==before_counts['Salary Slip']
        assert frappe.db.count('Assessment Result')==before_counts['Assessment Result']
        def enroll_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_enroll_key_00001',dec['name']))
            assert value==enrolled and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count(enr.PE,{'student':converted['native_student']})==1
            return {'same_result':True,'one_enrollment':True}
        check('enrollment-idempotent-replay',enroll_replay)
        check('enrollment-duplicate-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('enr_dup_key_00000001',dec['name']))))
        def enroll_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Program Enrollment',student=converted['native_student'],
                program=cat['program'],academic_year=cat['academic_year'],enrollment_date=frappe.utils.today())).insert(ignore_permissions=True))
        check('enrollment-direct-pe-still-denied',enroll_direct_denied)
        def enroll_contained():
            return denied(lambda:adm.deny_enroll_student(app['name']))
        check('enrollment-enroll-student-still-contained',enroll_contained)
        def enroll_reads():
            frappe.set_user(users['enrollment_officer'])
            try:listed=frappe.get_list('Program Enrollment')
            except frappe.PermissionError:listed=[]
            assert not listed
            try:listed=frappe.get_list('Course Enrollment')
            except frappe.PermissionError:listed=[]
            assert not listed
            frappe.set_user(users['enrollment_auditor'])
            assert frappe.get_list(api.OP) and frappe.get_list(api.AUDIT)
            try:listed=frappe.get_list(adm.DECISION_DT)
            except frappe.PermissionError:listed=[]
            assert not listed
            frappe.set_user(users['officer'])
            try:listed=frappe.get_list('Program Enrollment')
            except frappe.PermissionError:listed=[]
            assert not listed
            return {'enrollment_officer_no_pe_crud':True,'auditor_receipts_only':True}
        check('enrollment-role-and-list-parity',enroll_reads)
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def enr_second_site():
            assert frappe.db.count(enr.PE)==0 and frappe.db.count(enr.CE)==0
            return {'enrollment_absent_on_second_site':True}
        check('second-site-no-first-site-enrollment-record',enr_second_site)
        frappe.destroy();connect('placement-test.localhost')

        # --- Teaching operations: native Student Group / Course Schedule / Student Attendance ---
        # Native authorities only: no TH roster/timetable/grading/fees/payroll DocType.
        def teaching_catalog():
            frappe.set_user('Administrator')
            if not frappe.db.exists('Academic Year','SYN-AY-2027'):
                frappe.get_doc(dict(doctype='Academic Year',academic_year_name='SYN-AY-2027',
                    year_start_date='2027-01-01',year_end_date='2027-12-31')).insert()
            if not frappe.db.exists('Course','SYN-COURSE-ELECTIVE'):
                frappe.get_doc(dict(doctype='Course',course_name='SYN-COURSE-ELECTIVE')).insert()
            rooms={}
            for label in ('SYN-ROOM-A','SYN-ROOM-B'):
                if not frappe.db.get_value('Room',{'room_name':label},'name'):
                    frappe.get_doc(dict(doctype='Room',room_name=label,seating_capacity='24')).insert()
                rooms[label]=frappe.db.get_value('Room',{'room_name':label},'name')
            frappe.db.set_single_value('Education Settings','instructor_created_by','Naming Series')
            instructors={}
            for label,status in (('SYN Instructor One','Active'),('SYN Instructor Two','Active'),('SYN Instructor Left','Left')):
                name=frappe.db.get_value('Instructor',{'instructor_name':label},'name')
                if not name:
                    name=frappe.get_doc(dict(doctype='Instructor',instructor_name=label,
                        naming_series='EDU-INS-.YYYY.-',status=status)).insert().name
                instructors[label]=name
            # Native Student Attendance validation requires a default company with a
            # holiday list; zero-holiday synthetic fixtures, no financial postings.
            # Company default-warehouse creation links Warehouse Type 'Transit',
            # which the ERPNext setup wizard seeds; create the identical fixture
            # record on this wizard-less site (no financial effect).
            if not frappe.db.exists('Warehouse Type','Transit'):
                frappe.get_doc(dict(doctype='Warehouse Type',name='Transit')).insert()
            if not frappe.db.exists('Holiday List','SYN-HOLIDAYS-2026'):
                frappe.get_doc(dict(doctype='Holiday List',holiday_list_name='SYN-HOLIDAYS-2026',
                    from_date='2026-01-01',to_date='2026-12-31')).insert()
            if not frappe.db.exists('Company','SYN Teaching House'):
                frappe.get_doc(dict(doctype='Company',company_name='SYN Teaching House',abbr='SYNTH',
                    country='United States',default_currency='USD',valuation_method='FIFO',
                    enable_perpetual_inventory=0)).insert()
            frappe.db.set_value('Company','SYN Teaching House','default_holiday_list','SYN-HOLIDAYS-2026')
            frappe.db.set_single_value('Global Defaults','default_company','SYN Teaching House')
            return {'rooms':rooms,'instructors':instructors,'company':'SYN Teaching House'}
        def traced(fn):
            # Diagnostics: name the exact statement of a failure in one hosted
            # cycle instead of guessing (job logs are unreachable; only the
            # exception message reaches the report).
            def wrapped():
                try:return fn()
                except Exception as exc:
                    import traceback as _tb
                    frames=[f for f in _tb.extract_tb(exc.__traceback__) if f.filename.split('/')[-1] not in ('database.py','cursors.py','connections.py','base.py')]
                    frames=" <- ".join(f.filename.split('/')[-1]+':'+str(f.lineno)+':'+f.name for f in frames[-6:])
                    raise AssertionError(f'{type(exc).__name__}: {exc} @ {frames}') from exc
            return wrapped
        def class_fields_present():
            # Item 1: the Student Group class-fact Custom Fields must exist on
            # the migrated site with the pinned shape (fields, types, options,
            # read-only presentation).
            meta=frappe.get_meta('Student Group')
            fields={df.fieldname:df for df in meta.fields}
            want=('th_class_start_date','th_class_end_date','th_class_status','th_delivery_mode','th_branch')
            missing=[f for f in want if f not in fields]
            assert not missing,('custom fields missing on migrated site',missing)
            types={f:fields[f].fieldtype for f in want}
            assert types=={'th_class_start_date':'Date','th_class_end_date':'Date','th_class_status':'Select','th_delivery_mode':'Select','th_branch':'Link'},types
            assert 'Online' in (fields['th_delivery_mode'].options or '') and 'Hybrid' in (fields['th_delivery_mode'].options or '')
            for opt in ('Planned','Active','Completed','Cancelled'):
                assert opt in (fields['th_class_status'].options or ''),opt
            assert fields['th_branch'].options=='Branch'
            ro={f:int(fields[f].read_only or 0) for f in want}
            assert all(ro.values()),ro
            return {'student_group_custom_fields':list(want),'fieldtypes':types,'read_only':ro}
        check('teaching-class-fields-present',class_fields_present)
        tea_cat=check('teaching-native-catalog',teaching_catalog)
        def second_intake():
            rel=release_for('candidate9','teaching_pipe_a')
            app9=as_user('officer',lambda:adm.record_applicant('teaching_record_app_0001',rel['decision'],'SYNTHETIC Classmate',cat['program'],cat['academic_year']))
            dec9=as_user('officer',lambda:adm.create_admission('teaching_create_adm_0001',app9['name'],rel['decision']))
            as_user('admissions_reviewer',lambda:adm.review_admission('teaching_review_adm_0001',dec9['name'],1))
            as_user('approver',lambda:adm.decide_admission('teaching_decide_adm_001',dec9['name'],2,'Approved',REASON))
            as_user('officer',lambda:adm.accept_offer('teaching_accept_adm_0001',dec9['name'],3))
            conv=as_user('approver',lambda:adm.convert_applicant('teaching_convert_adm_001',dec9['name'],4))
            enrolled2=as_user('enrollment_officer',lambda:enr.enroll_in_program('teaching_enroll_key_0001',dec9['name']))
            assert enrolled2['docstatus']==1 and enrolled2['student']==conv['native_student']
            assert frappe.db.count('Program Enrollment',{'program':cat['program'],'academic_year':cat['academic_year'],'docstatus':1})==2
            return {'student':conv['native_student'],'program_enrollment':enrolled2['program_enrollment'],'released':rel['decision']}
        second=check('teaching-second-intake-enrolled',second_intake)
        GRP_A='SYN-GRP-MAIN-1';GRP_B='SYN-GRP-MAIN-2'
        INS_ONE=tea_cat['instructors']['SYN Instructor One'];INS_TWO=tea_cat['instructors']['SYN Instructor Two']
        INS_LEFT=tea_cat['instructors']['SYN Instructor Left']
        ROOM_A=tea_cat['rooms']['SYN-ROOM-A'];ROOM_B=tea_cat['rooms']['SYN-ROOM-B']
        check('teaching-outsider-group-denied',lambda:denied(lambda:as_user('outsider',lambda:tea.create_student_group('tea_out_group_0000001',GRP_A,cat['program'],cat['academic_year'],'',2))))
        check('teaching-recorder-group-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.create_student_group('tea_rec_group_0000001',GRP_A,cat['program'],cat['academic_year'],'',2))))
        check('teaching-enrollment-officer-group-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:tea.create_student_group('tea_enr_group_0000001',GRP_A,cat['program'],cat['academic_year'],'',2))))
        check('teaching-group-non-synthetic-name-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_badname_000000001','REAL-CLASS-1',cat['program'],cat['academic_year'],'',2))))
        check('teaching-group-unbounded-capacity-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_badsized_0000001',GRP_A,cat['program'],cat['academic_year'],'',0))))
        check('teaching-group-unknown-year-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_badyear_0000001',GRP_A,cat['program'],'SYN-AY-NOPE','',2))))
        check('teaching-group-empty-roster-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_empty_000000001',GRP_A,cat['program'],'SYN-AY-2027','',2,'2026-09-01','2026-12-31'))))
        check('teaching-group-over-capacity-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_overcap_0000001',GRP_A,cat['program'],cat['academic_year'],'',1,'2026-09-01','2026-12-31'))))
        # TH Level Duration is a planning default only: with no governing
        # duration for the program's level, creation fails closed rather than
        # inventing an end date.
        check('teaching-group-no-duration-policy-denied',lambda:unavailable(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_nodur_0000000001',GRP_A,cat['program'],cat['academic_year'],'',2,'2026-09-01')),'No governing duration policy'))
        groupA=check('teaching-group-happy-path',lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_a_key_00001',GRP_A,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31')))
        assert groupA['name']==GRP_A and groupA['students']==2
        assert groupA['roster']==sorted([converted['native_student'],second['student']])
        def group_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_a_key_00001',GRP_A,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31'))
            assert value==groupA and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count('Student Group',{'student_group_name':GRP_A})==1
            return {'same_result':True,'one_group':True}
        check('teaching-group-idempotent-replay',group_replay)
        check('teaching-group-duplicate-name-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_dup_0000001',GRP_A,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31'))))
        def group_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Student Group',student_group_name='SYN-GRP-DIRECT-1',
                group_based_on='Batch',program=cat['program'],academic_year=cat['academic_year'],max_strength=2)).insert(ignore_permissions=True))
        check('teaching-group-direct-write-denied',group_direct_denied)
        groupB=check('teaching-second-group',lambda:as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_b_key_00001',GRP_B,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31')))
        assert groupB['students']==2 and groupA['class_status']=='Planned' and groupB['class_status']=='Planned'
        # Class state machine: groups create in Planned. Sessions may only be
        # scheduled for Active classes, and only transition_class may advance
        # the status (guard_enforce_class_fact_invariants blocks direct writes).
        check('teaching-transition-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:tea.transition_class('tea_trans_out_0001',GRP_A,'Active'))))
        check('teaching-transition-recorder-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.transition_class('tea_trans_rec_0001',GRP_A,'Active'))))
        check('teaching-transition-invalid-target-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_bad_0001',GRP_A,'Completed'))))
        check('teaching-session-before-activate-denied',lambda:unavailable(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_planned_deny_01',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE')),'can only be scheduled for Active classes (current status: Planned)'))
        actA=check('teaching-transition-groupA-active',lambda:as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_a_key_001',GRP_A,'Active')))
        assert actA['after_status']=='Active' and actA['before_status']=='Planned'
        actB=check('teaching-transition-groupB-active',lambda:as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_b_key_001',GRP_B,'Active')))
        assert actB['after_status']=='Active' and actB['before_status']=='Planned'
        # Class-fact fields (dates/delivery/branch/status) are immutable after
        # insert except th_class_status via transition_class, and that even for
        # Administrator/ignore_permissions. REST/Python/client.set_value denials
        # are exercised in the A13 containment section below; these probes pin
        # the controller guard on in-process save paths.
        def class_fact_save_denied():
            # The Desk/form save path and the generic RPC write path both run
            # the document controller; outside a teaching command the guard
            # denies even for Administrator with ignore_permissions. (Direct
            # DB access bypasses doc_events natively - documented A13 boundary,
            # Production hardening disables the DB console.)
            frappe.set_user('Administrator')
            probed={}
            for field,value in (('th_delivery_mode','Online'),('th_class_start_date','2026-09-01'),
                                ('th_class_end_date','2027-06-30'),('th_class_status','Cancelled')):
                doc=frappe.get_doc('Student Group',GRP_A);doc.set(field,value)
                try:
                    doc.save(ignore_permissions=True)
                    raise AssertionError((field,'protected class fact edit unexpectedly saved'))
                except (frappe.ValidationError,frappe.PermissionError) as exc:
                    assert 'requires an authorized teaching command' in str(exc),(field,str(exc)[:200])
                assert frappe.db.get_value('Student Group',GRP_A,field)!=(value if field!='th_class_status' else 'Cancelled'),(field,'denied edit persisted')
                probed[field]='guard denied (form/RPC save path)'
            setv=frappe.get_attr('frappe.client.set_value')
            try:
                setv(doctype='Student Group',name=GRP_A,fieldname='th_delivery_mode',value='Hybrid')
                raise AssertionError('frappe.client.set_value unexpectedly succeeded')
            except (frappe.ValidationError,frappe.PermissionError) as exc:
                assert 'requires an authorized teaching command' in str(exc),str(exc)[:200]
            assert frappe.db.get_value('Student Group',GRP_A,'th_delivery_mode')=='On-site','denied RPC set_value persisted'
            return {'class_fact_saves_denied':probed,'rpc_set_value_denied':'th_delivery_mode'}
        check('teaching-class-fact-save-denied',traced(class_fact_save_denied))
        check('teaching-session-recorder-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.schedule_session('tea_rec_sched_0000001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE'))))
        check('teaching-session-inverted-window-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_badwindow_0000001',GRP_A,'2026-09-21','10:30:00','09:00:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE'))))
        check('teaching-session-outside-year-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_baddate_000000001',GRP_A,'2027-01-05','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE'))))
        check('teaching-session-left-instructor-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_leftins_000000001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_LEFT,ROOM_A,'SYN-COURSE-CORE'))))
        check('teaching-session-unknown-course-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_badcourse_0000001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-NOPE'))))
        check('teaching-session-course-outside-program-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_offcourse_0000001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-ELECTIVE'))))
        schedA=check('teaching-session-happy-path',lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_a_key_00001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE')))
        assert schedA['title']=='SYN-COURSE-CORE by SYN Instructor One' and schedA['student_group']==GRP_A
        def sched_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_a_key_00001',GRP_A,'2026-09-21','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE'))
            assert value==schedA and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count('Course Schedule',{'student_group':GRP_A,'schedule_date':'2026-09-21'})==1
            return {'same_result':True,'one_session':True}
        check('teaching-session-idempotent-replay',sched_replay)
        check('teaching-session-group-conflict-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_grp_conflict_0001',GRP_A,'2026-09-21','09:30:00','11:00:00',INS_TWO,ROOM_B,'SYN-COURSE-CORE'))))
        check('teaching-session-instructor-conflict-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_ins_conflict_0001',GRP_B,'2026-09-21','09:30:00','11:00:00',INS_ONE,ROOM_B,'SYN-COURSE-CORE'))))
        check('teaching-session-room-conflict-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_room_conflict_001',GRP_B,'2026-09-21','09:30:00','11:00:00',INS_TWO,ROOM_A,'SYN-COURSE-CORE'))))
        def session_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Course Schedule',naming_series='EDU-CSH-.YYYY.-',
                student_group=GRP_A,instructor=INS_TWO,room=ROOM_B,course='SYN-COURSE-CORE',
                schedule_date='2026-09-24',from_time='09:00:00',to_time='10:00:00')).insert(ignore_permissions=True))
        check('teaching-session-direct-write-denied',session_direct_denied)
        schedB=check('teaching-second-session',lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_b_key_00001',GRP_B,'2026-09-22','13:00:00','14:30:00',INS_TWO,ROOM_B,'SYN-COURSE-CORE')))
        # Completed and Cancelled are terminal; sessions must not schedule on
        # them either. Activate -> Complete and Planned -> Cancel transitions
        # are exercised on fresh synthetic groups so the production groups stay
        # Active for the attendance/audit chain.
        GRP_C='SYN-GRP-COMPL-1';GRP_D='SYN-GRP-CANCEL-1'
        as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_c_key_001',GRP_C,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31'))
        as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_c_key_001',GRP_C,'Active'))
        completed=as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_c_to_complete_1',GRP_C,'Completed'))
        assert completed['after_status']=='Completed'
        check('teaching-session-completed-denied',lambda:unavailable(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_compl_deny_01',GRP_C,'2026-09-23','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE')),'can only be scheduled for Active classes (current status: Completed)'))
        check('teaching-transition-completed-terminal-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_compl_back_01',GRP_C,'Active'))))
        as_user('teaching_scheduler',lambda:tea.create_student_group('tea_group_d_key_001',GRP_D,cat['program'],cat['academic_year'],'',2,'2026-09-01','2026-12-31'))
        cancelled=as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_d_key_001',GRP_D,'Cancelled'))
        assert cancelled['after_status']=='Cancelled'
        check('teaching-session-cancelled-denied',lambda:unavailable(lambda:as_user('teaching_scheduler',lambda:tea.schedule_session('tea_sched_canc_deny_01',GRP_D,'2026-09-23','09:00:00','10:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE')),'can only be scheduled for Active classes (current status: Cancelled)'))
        check('teaching-transition-cancelled-terminal-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.transition_class('tea_trans_canc_back_01',GRP_D,'Active'))))
        # TH Skill canonical masters SL/WG/RV are seeded Active by install.py.
        # Code stability, no-rename/no-delete and the one-way retirement gate
        # are enforced by the controller and proven here and in
        # teaching-retired-skill-runtime-policy (after the compensation flow).
        def skill_seed_probes():
            frappe.set_user('Administrator')
            assert frappe.db.exists('DocType','TH Skill'),('TH Skill doctype missing on migrated site')
            for code,title in (('SL','Speaking & Listening'),('WG','Writing & Grammar'),('RV','Reading & Vocabulary')):
                assert frappe.db.exists('TH Skill',code),(code,'canonical seed missing')
                row=frappe.db.get_value('TH Skill',code,['title','status'],as_dict=True)
                assert row.title==title and row.status=='Active',(code,row)
            return {'seeded_codes':['SL','WG','RV'],'seeded_titles':{'SL':'Speaking & Listening','WG':'Writing & Grammar','RV':'Reading & Vocabulary'}}
        check('teaching-skill-seeds-present',skill_seed_probes)
        def outsider_student():
            frappe.set_user('Administrator')
            return frappe.get_doc(dict(doctype='Student',first_name='SYNTHETIC Outsider',
                student_email_id=users['outsider'])).insert().name
        outsider_stu=check('teaching-outsider-student-fixture',outsider_student)
        stu1,stu2=groupA['roster']
        def future_attendance_refused():
            # Synthetic clock only: the native schedule and enrolled roster
            # are real rows, but this probe treats the session as tomorrow.
            before=frappe.db.count('Student Attendance')
            with patch.object(frappe.utils,'today',return_value='2026-09-20'):
                unavailable(lambda:as_user('attendance_recorder',lambda:
                    tea.record_attendance('tea_future_mark_00001',schedA['name'],{stu1:'Present'})),
                    'future session')
            assert frappe.db.count('Student Attendance')==before
            return {'future_date_refused':True,'no_native_mark':True,'clock':'synthetic'}
        check('teaching-future-attendance-refused',traced(future_attendance_refused))
        check('teaching-attendance-scheduler-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:tea.record_attendance('tea_sch_att_000000001',schedA['name'],{stu1:'Present'}))))
        check('teaching-attendance-invalid-status-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.record_attendance('tea_badstatus_0000001',schedA['name'],{stu1:'Late'}))))
        check('teaching-attendance-empty-batch-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.record_attendance('tea_empty_att_0000001',schedA['name'],{}))))
        check('teaching-attendance-off-roster-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.record_attendance('tea_offroster_0000001',schedA['name'],{outsider_stu:'Present'}))))
        attA=check('teaching-attendance-happy-path',lambda:as_user('attendance_recorder',lambda:tea.record_attendance('tea_att_a_key_00000001',schedA['name'],{stu1:'Present',stu2:'Absent'})))
        assert attA['marked']==2 and attA['date']=='2026-09-21' and attA['student_group']==GRP_A
        for student,att_name in attA['records'].items():
            att_row=frappe.db.get_value('Student Attendance',att_name,['docstatus','student_group'],as_dict=True)
            assert att_row.docstatus==1 and att_row.student_group==GRP_A
        assert frappe.db.get_value('Student Attendance',attA['records'][stu1],'status')=='Present'
        assert frappe.db.get_value('Student Attendance',attA['records'][stu2],'status')=='Absent'
        def att_replay():
            count=frappe.db.count(api.AUDIT)
            value=as_user('attendance_recorder',lambda:tea.record_attendance('tea_att_a_key_00000001',schedA['name'],{stu1:'Present',stu2:'Absent'}))
            assert value==attA and frappe.db.count(api.AUDIT)==count
            assert frappe.db.count('Student Attendance',{'course_schedule':schedA['name']})==2
            return {'same_result':True,'two_records':True}
        check('teaching-attendance-idempotent-replay',att_replay)
        check('teaching-attendance-duplicate-denied',lambda:denied(lambda:as_user('attendance_recorder',lambda:tea.record_attendance('tea_att_dup_00000001',schedA['name'],{stu1:'Present'}))))
        def att_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Student Attendance',naming_series='EDU-ATT-.YYYY.-',
                student=stu1,course_schedule=schedB['name'],status='Present')).insert(ignore_permissions=True))
        check('teaching-attendance-direct-write-denied',att_direct_denied)
        def att_rollback_proof():
            frappe.set_user(users['attendance_recorder']);frappe.db.savepoint('tea_atomic')
            old={dt:frappe.db.count(dt) for dt in ('Student Attendance',api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic teaching audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):
                    tea.record_attendance('tea_att_atomic_00001',schedB['name'],{stu1:'Present'})
            except RuntimeError:frappe.db.rollback(save_point='tea_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            return {'real_database_rollback':True,'injected_boundary':'teaching audit'}
        check('teaching-attendance-atomic-rollback',att_rollback_proof)
        def tea_reads():
            frappe.set_user(users['teaching_scheduler'])
            for dt in ('Student Group','Course Schedule','Student Attendance'):
                try:listed=frappe.get_list(dt)
                except frappe.PermissionError:listed=[]
                assert not listed
            frappe.set_user(users['attendance_recorder'])
            for dt in ('Student Group','Course Schedule','Student Attendance'):
                try:listed=frappe.get_list(dt)
                except frappe.PermissionError:listed=[]
                assert not listed
            frappe.set_user(users['teaching_auditor'])
            assert frappe.get_list(api.OP) and frappe.get_list(api.AUDIT)
            try:listed=frappe.get_list(adm.DECISION_DT)
            except frappe.PermissionError:listed=[]
            assert not listed
            return {'teaching_no_native_crud':True,'auditor_receipts_only':True}
        check('teaching-role-and-list-parity',tea_reads)
        # Cross-domain integration proof: the four qualified slices are one
        # connected lifecycle, not isolated domains. Every hop is re-read from
        # the database; fixture variables are only used to locate the start.
        def journey_trace():
            frappe.set_user('Administrator')
            start=second['student']
            att=frappe.db.get_value('Student Attendance',attA['records'][start],
                ['name','docstatus','student','course_schedule','student_group','status'],as_dict=True)
            assert att and att.docstatus==1 and att.student==start and att.student_group==GRP_A
            assert att.course_schedule==schedA['name']
            sess=frappe.db.get_value('Course Schedule',att.course_schedule,
                ['name','student_group','instructor','room','course','schedule_date'],as_dict=True)
            assert sess.student_group==GRP_A and sess.instructor and sess.room and sess.course
            grp=frappe.db.get_value('Student Group',sess.student_group,
                ['name','program','academic_year','group_based_on'],as_dict=True)
            assert grp.program==cat['program'] and grp.academic_year==cat['academic_year']
            roster={r.student for r in frappe.db.sql("select student from `tabStudent Group Student` where parent=%s",(GRP_A,),as_dict=True)}
            assert start in roster
            pe=frappe.db.get_value('Program Enrollment',{'student':start,'program':grp.program,'academic_year':grp.academic_year,'docstatus':1},['name'],as_dict=True)
            assert pe and pe.name==second['program_enrollment']
            dec=frappe.db.get_value(adm.DECISION_DT,{'native_student':start},
                ['name','student_applicant','placement_decision','status','accepted','converted_at'],as_dict=True)
            assert dec and dec.accepted==1 and dec.converted_at and dec.status in ('Approved','Conditional')
            pd=frappe.db.get_value(api.DECISION,dec.placement_decision,
                ['name','attempt','status','internal_level','course_code'],as_dict=True)
            assert pd and pd.status=='Released' and pd.internal_level and pd.course_code
            attempt=frappe.db.get_value(api.ATTEMPT,pd.attempt,['name','case_name','status','subject'],as_dict=True)
            case=frappe.db.get_value(api.CASE,attempt.case_name,['name','subject','purpose','status'],as_dict=True)
            assert case.subject==attempt.subject==users['candidate9']
            appl=frappe.db.get_value('Student Applicant',dec.student_applicant,['name'],as_dict=True)
            assert appl
            return {'attendance':att.name,'course_schedule':sess.name,'student_group':grp.name,
                    'program_enrollment':pe.name,'admission_decision':dec.name,
                    'placement_decision':pd.name,'placement_case':case.name,
                    'student':start,'chain_complete':True}
        check('integration-e2e-student-journey',journey_trace)
        def journey_receipts():
            frappe.set_user('Administrator')
            journey=[('release_decision','teaching_pipe_a_rel0000001',users['releaser']),
                     ('record_applicant','teaching_record_app_0001',users['officer']),
                     ('create_admission','teaching_create_adm_0001',users['officer']),
                     ('review_admission','teaching_review_adm_0001',users['admissions_reviewer']),
                     ('decide_admission','teaching_decide_adm_001',users['approver']),
                     ('accept_offer','teaching_accept_adm_0001',users['officer']),
                     ('convert_applicant','teaching_convert_adm_001',users['approver']),
                     ('enroll_in_program','teaching_enroll_key_0001',users['enrollment_officer']),
                     ('create_student_group','tea_group_a_key_00001',users['teaching_scheduler']),
                     ('schedule_session','tea_sched_a_key_00001',users['teaching_scheduler']),
                     ('record_attendance','tea_att_a_key_00000001',users['attendance_recorder'])]
            kinds=[]
            for kind,key,actor in journey:
                op=frappe.db.get_value(api.OP,digest([kind,key]),['name','kind','actor','status'],as_dict=True)
                assert op and op.kind==kind and op.status=='Complete',(kind,'missing or incomplete receipt')
                assert op.actor==actor,(kind,'actor separation broken')
                assert frappe.db.count(api.AUDIT,{'operation':op.name})>=1,(kind,'no audit event')
                kinds.append(kind)
            assert len(set(kinds))==len(kinds)
            return {'journey_commands_receipted':len(kinds),'actor_separation_verified':True,'kinds':kinds}
        check('integration-journey-receipt-continuity',journey_receipts)
        def cross_domain_invariants():
            frappe.set_user('Administrator')
            groups=frappe.db.get_all('Student Group',['name','program','academic_year'])
            assert groups
            for g in groups:
                assert frappe.db.exists('Program',g.program) and frappe.db.exists('Academic Year',g.academic_year)
                enrolled={r.student for r in frappe.db.get_all('Program Enrollment',{'program':g.program,'academic_year':g.academic_year,'docstatus':1},['student'])}
                roster=[r.student for r in frappe.db.sql("select student from `tabStudent Group Student` where parent=%s",(g.name,),as_dict=True)]
                orphan=[s for s in roster if s not in enrolled]
                assert not orphan,(g.name,orphan)
            schedules=frappe.db.get_all('Course Schedule',['name','student_group'])
            assert schedules
            for s in schedules:
                assert frappe.db.exists('Student Group',s.student_group),s.name
            atts=frappe.db.get_all('Student Attendance',['name','student','course_schedule','student_group','docstatus'])
            assert atts
            for a in atts:
                assert a.docstatus==1,a.name
                assert a.course_schedule and frappe.db.get_value('Course Schedule',a.course_schedule,'student_group')==a.student_group,a.name
                assert frappe.db.sql("select name from `tabStudent Group Student` where parent=%s and student=%s",(a.student_group,a.student)),a.name
            for pe in frappe.db.get_all('Program Enrollment',{'docstatus':1},['name','student']):
                dec=frappe.db.get_value(adm.DECISION_DT,{'native_student':pe.student},['accepted'],as_dict=True)
                assert dec and dec.accepted==1,pe.name
            total=frappe.db.count(api.AUDIT)
            linked=frappe.db.sql("select count(*) from `tabTH Placement Audit Event` e join `tabTH Placement Operation` o on e.operation=o.name")[0][0]
            assert total>0 and total==linked,(total,linked)
            return {'groups_verified':len(groups),'schedules_verified':len(schedules),
                    'attendance_verified':len(atts),'audit_ledger_referential':total}
        check('integration-cross-domain-referential-integrity',cross_domain_invariants)
        frappe.db.commit();frappe.destroy();connect('placement-second.localhost')
        def tea_second_site():
            assert frappe.db.count('Student Group')==0 and frappe.db.count('Course Schedule')==0
            assert frappe.db.count('Student Attendance')==0
            return {'teaching_absent_on_second_site':True}
        check('second-site-no-first-site-teaching-record',tea_second_site)
        frappe.destroy();connect('placement-test.localhost')
        base='http://127.0.0.1:18000'
        for _ in range(60):
            try:
                r=requests.get(base+'/api/method/ping',headers={'Host':'placement-test.localhost'},timeout=3)
                if r.status_code==200:break
            except requests.RequestException:pass
            time.sleep(1)
        else:raise AssertionError('HTTP backend not ready')
        def login(label):
            s=requests.Session();s.headers['Host']='placement-test.localhost'
            r=s.post(base+'/api/method/login',json={'usr':users[label],'pwd':os.environ['PLACEMENT_TEST_PASSWORD']},timeout=30)
            assert r.status_code==200,f'login {label}: HTTP {r.status_code}'
            sid=s.cookies.get('sid');assert sid and sid!='Guest'
            # Native server-side fixture observation only, not a browser-CSRF qualification claim.
            native_session=frappe.cache.hget('session',sid);token=native_session['data']['csrf_token'];assert token
            s.headers['X-Frappe-CSRF-Token']=token
            return s
        sessions={label:login(label) for label in ('author','other','publisher','publisher2','second_author','auditor','outsider','invigilator','assessor','reviewer','reviewer2','releaser','officer','admissions_reviewer','approver','admissions_auditor','enrollment_officer','enrollment_auditor','teaching_scheduler','attendance_recorder','finance_officer','containment_probe','receptionist','academic_manager','finance_manager','general_manager','course_owner','academic_scheduler','teacher_one','teacher_two','teacher_unlinked')}
        def post(label,method,payload):return sessions[label].post(base+'/api/method/toefl_house.api.'+method,json=payload,timeout=40)
        def apost(label,method,payload):return sessions[label].post(base+'/api/method/toefl_house.admission.'+method,json=payload,timeout=40)
        def epost(label,method,payload):return sessions[label].post(base+'/api/method/toefl_house.enrollment.'+method,json=payload,timeout=40)
        def http_denied(response,csrf=False):
            assert response.status_code in (400,403,404,405,409,417),f'Unexpected HTTP {response.status_code}'
            data=response.json()
            if not csrf:assert data.get('exc_type')!='CSRFTokenError','Not an authorization denial'
            return {'http_status':response.status_code,'exception':data.get('exc_type')}
        payload=dict(request_key='http_create_key_001',family=family(users['author'],'HTTP'),revision=1,content=content())
        def http_create():
            r=post('author','create_draft',payload);assert r.status_code==200,f'create HTTP {r.status_code}'
            return r.json()['message']
        httpitem=check('http-positive-create',http_create)
        check('http-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.create_draft',headers={'Host':'placement-test.localhost'},json=payload,timeout=30)))
        check('http-unrelated-role-denied',lambda:http_denied(post('outsider','create_draft',dict(payload,request_key='http_outsider_001'))))
        check('http-get-cannot-mutate',lambda:http_denied(sessions['author'].get(base+'/api/method/toefl_house.api.create_draft',params={'request_key':'get_not_allowed_001'},timeout=30)))
        def csrf_negative():
            s=sessions['author'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.create_draft',json=dict(payload,request_key='http_csrf_fail_001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-csrf-negative-with-positive-control',csrf_negative)
        # 2026-10-18 credential gate over real HTTP (gunicorn, real auth_hooks, real OAuth validator).
        # A disabled user must not continue on any credential type. Each denial follows a positive
        # control with the same credential while the user is enabled, so a credential that never
        # worked cannot pass as a denial. Tokens and keys are generated per run and never printed.
        # No new User rows are created here: Frappe's throttle_user_creation caps creations per hour
        # (throttle_user_limit, default 60), and this suite is already close to it. The disabled
        # account is an existing synthetic fixture user, re-enabled in a finally block.
        cred_email=users['teacher_unlinked']
        cred_key=frappe.generate_hash(length=15);cred_secret=frappe.generate_hash(length=32)
        cred_tok=frappe.generate_hash(length=40)
        cred_state={}
        def cred_make():
            user=frappe.get_doc('User',cred_email);user.api_key=cred_key;user.api_secret=cred_secret;user.save(ignore_permissions=True)
            client=frappe.get_doc(dict(doctype='OAuth Client',app_name='Synthetic disabled-credential gate',scopes='all',
                default_redirect_uri='http://127.0.0.1:18000/synthetic-callback',redirect_uris='http://127.0.0.1:18000/synthetic-callback',
                grant_type='Authorization Code',response_type='Code')).insert(ignore_permissions=True)
            frappe.get_doc(dict(doctype='OAuth Bearer Token',client=client.name,user=cred_email,scopes='all',access_token=cred_tok,
                refresh_token=frappe.generate_hash(length=40),expires_in=3600,status='Active',
                expiration_time=frappe.utils.add_to_date(frappe.utils.now_datetime(),hours=1))).insert(ignore_permissions=True)
            return {'credentials':['session','api_key','bearer']}
        check('disabled-credential-fixtures',cred_make)
        def cred_whoami(**headers):
            return requests.get(base+'/api/method/frappe.auth.get_logged_user',headers=dict({'Host':'placement-test.localhost'},**headers),timeout=30)
        def cred_session():
            s=requests.Session();s.headers['Host']='placement-test.localhost'
            r=s.post(base+'/api/method/login',json={'usr':cred_email,'pwd':os.environ['PLACEMENT_TEST_PASSWORD']},timeout=30)
            assert r.status_code==200,f'session login HTTP {r.status_code}'
            assert s.cookies.get('sid') not in (None,'','Guest')
            return s
        def cred_positive_controls():
            cred_state['session']=cred_session()
            seen={'session':cred_state['session'].get(base+'/api/method/frappe.auth.get_logged_user',timeout=30),
                  'api_key':cred_whoami(Authorization='token '+cred_key+':'+cred_secret),
                  'bearer':cred_whoami(Authorization='Bearer '+cred_tok)}
            resolved={}
            for label,r in seen.items():
                assert r.status_code==200,f'{label} positive control HTTP {r.status_code}'
                resolved[label]=r.json().get('message')
            assert all(v==cred_email for v in resolved.values()),'positive control resolved to another identity'
            return {k:'resolved-to-user' for k in resolved}
        check('disabled-credential-positive-controls',cred_positive_controls)
        def cred_set_enabled(value):
            frappe.db.set_value('User',cred_email,'enabled',value)
            frappe.clear_document_cache('User',cred_email)
            frappe.db.commit()
            return {'enabled':value}
        def cred_not_continued(response):
            if response.status_code==200:
                assert response.json().get('message') in ('Guest',None,''),'Disabled user continued as a user'
                return {'http_status':200,'resolved':'Guest'}
            assert response.status_code in (401,403),f'Unexpected HTTP {response.status_code}'
            return {'http_status':response.status_code}
        def cred_password_login_refused():
            r=requests.post(base+'/api/method/login',headers={'Host':'placement-test.localhost'},
                json={'usr':cred_email,'pwd':os.environ['PLACEMENT_TEST_PASSWORD']},timeout=30)
            assert r.status_code!=200,'Disabled user obtained a password login'
            return {'http_status':r.status_code}
        check('disabled-credential-user-disabled',lambda:cred_set_enabled(0))
        try:
            check('disabled-user-session-cookie-not-continued',lambda:cred_not_continued(cred_state['session'].get(base+'/api/method/frappe.auth.get_logged_user',timeout=30)))
            check('disabled-user-api-key-not-continued',lambda:cred_not_continued(cred_whoami(Authorization='token '+cred_key+':'+cred_secret)))
            check('disabled-user-bearer-not-continued',lambda:cred_not_continued(cred_whoami(Authorization='Bearer '+cred_tok)))
            check('disabled-user-password-login-refused',cred_password_login_refused)
        finally:
            cred_set_enabled(1)
        # Office 365 account linking, real save path, on existing synthetic users. Every write is
        # rolled back at the end. A denial counts only when the refusal text is the link rule's
        # text, so a different ValidationError (for example Throttled) cannot pass as a denial.
        def denied_because(fn,fragment):
            frappe.db.savepoint('link_denial')
            try:fn()
            except (frappe.PermissionError,frappe.ValidationError,frappe.DuplicateEntryError) as exc:
                assert fragment in str(exc),f'Denied for another reason: {type(exc).__name__}'
                return {'denied':type(exc).__name__,'rule':fragment}
            else:raise AssertionError('Expected link denial was accepted')
            finally:frappe.db.rollback(save_point='link_denial')
        def office365_link_guard():
            holder_email=users['other'];second_email=users['publisher']
            subject='SYNTHETIC-SUB-'+frappe.generate_hash(length=16)
            try:
                holder=frappe.get_doc('User',holder_email)
                holder.append('social_logins',dict(provider='office_365',userid=subject,username='synthetic'))
                holder.save(ignore_permissions=True)
                frappe.get_doc('User',holder_email).save(ignore_permissions=True)
                second=frappe.get_doc('User',second_email)
                second.append('social_logins',dict(provider='office_365',userid=subject,username='synthetic'))
                second_result=denied_because(lambda:second.save(ignore_permissions=True),'already linked to another user')
                dup=frappe.get_doc('User',holder_email)
                dup.append('social_logins',dict(provider='office_365',userid=subject.lower(),username='synthetic'))
                dup_result=denied_because(lambda:dup.save(ignore_permissions=True),'more than once')
            finally:
                frappe.db.rollback()
            return {'holder_resave':'allowed','second_user':second_result,'same_user_duplicate':dup_result}
        check('office365-link-save-guard',office365_link_guard)
        # 2026-10-18 HRMS Text Editor, server side, on a real HRMS doctype (Job Opening Template.description).
        # The browser harness (tools/foundation/hrms_editor_security.mjs) proves the built component;
        # this check proves what the server stores, returns and renders for an authenticated user through
        # the real REST path, the real containment hook, Frappe's own sanitizer and the real permissions.
        # Synthetic data only. The HR User role is granted to one fixture user for the run and revoked in finally.
        hr_user=users['teacher_two'];hr_session=sessions['teacher_two'];no_role_session=sessions['outsider']
        hr_doctype='Job Opening Template';hr_base=base+'/api/resource/'+quote(hr_doctype,safe='')
        hr_title='SYN-HRMS-EDITOR-'+frappe.generate_hash(length=10)
        hr_payloads=[
            '<p>SYNTHETIC <strong>formatted</strong> <em>text</em></p><ul><li>item</li></ul><img src=x onerror="alert(1)">',
            '<p><a href="javascript:alert(1)">SYNTHETIC link</a></p>',
            '<svg onload="alert(1)"></svg><p>SYNTHETIC svg</p>',
            '<iframe srcdoc="&lt;script&gt;alert(1)&lt;/script&gt;"></iframe><p>SYNTHETIC frame</p>',
        ]
        hr_markers=('onerror','onload','javascript:','<script','srcdoc','<iframe')
        # An <svg> element is inert only without attributes: any attribute on it is refused.
        hr_svg_with_attr=re.compile(r'<svg\b[^>]*\s[^>]*>',re.I)
        hr_state={}
        def hr_inert(html):
            low=(html or '').lower()
            found=[m for m in hr_markers if m in low]
            assert not found,f'executable markup survived storage or rendering: {found}'
            assert not hr_svg_with_attr.search(html or ''),'svg element kept an attribute'
            assert '<strong>formatted</strong>' in (html or '') or 'SYNTHETIC' in (html or ''),'legitimate content was lost'
            return {'executable_markers':0}
        def hr_grant(value):
            u=frappe.get_doc('User',hr_user)
            if value:u.append('roles',{'role':'HR User'})
            else:u.roles=[r for r in u.roles if r.role!='HR User']
            u.save(ignore_permissions=True)
            frappe.clear_cache(user=hr_user)
            frappe.db.commit()
            return {'hr_user_role':value}
        def hr_create():
            r=hr_session.post(hr_base,json={'template_title':hr_title,'description':hr_payloads[0]},timeout=40)
            assert r.status_code==200,f'create HTTP {r.status_code}'
            name=r.json()['data']['name'];hr_state['name']=name
            stored=frappe.db.get_value(hr_doctype,name,'description')
            assert '<strong>formatted</strong>' in (stored or ''),'legitimate formatting not stored'
            hr_inert(r.json()['data'].get('description'))
            return {'stored':hr_inert(stored),'returned':'inert'}
        def hr_reopen():
            r=hr_session.get(hr_base+'/'+quote(hr_state['name'],safe=''),timeout=40)
            assert r.status_code==200,f'reopen HTTP {r.status_code}'
            html=r.json()['data']['description']
            assert '<strong>formatted</strong>' in html,'formatting lost on reopen'
            return hr_inert(html)
        def hr_update():
            r=hr_session.put(hr_base+'/'+quote(hr_state['name'],safe=''),json={'description':hr_payloads[1]+hr_payloads[2]+hr_payloads[3]},timeout=40)
            assert r.status_code==200,f'update HTTP {r.status_code}'
            stored=frappe.db.get_value(hr_doctype,hr_state['name'],'description')
            hr_inert(r.json()['data'].get('description'))
            return {'stored':hr_inert(stored)}
        def hr_server_insert():
            doc=frappe.get_doc({'doctype':hr_doctype,'template_title':hr_title+'-INSERT','description':hr_payloads[0]+hr_payloads[3]})
            doc.insert(ignore_permissions=True)
            stored=frappe.db.get_value(hr_doctype,doc.name,'description')
            return {'stored':hr_inert(stored)}
        def hr_denied_create():
            return http_denied(no_role_session.post(hr_base,json={'template_title':hr_title+'-DENY','description':hr_payloads[0]},timeout=40))
        def hr_denied_read():
            return http_denied(no_role_session.get(hr_base+'/'+quote(hr_state['name'],safe=''),timeout=40))
        check('hrms-editor-grant-hr-user-role',lambda:hr_grant(True))
        try:
            check('hrms-editor-rest-create-sanitized',hr_create)
            check('hrms-editor-reopen-sanitized',hr_reopen)
            check('hrms-editor-rest-update-sanitized',hr_update)
            check('hrms-editor-server-insert-sanitized',hr_server_insert)
            check('hrms-editor-unrelated-role-create-denied',hr_denied_create)
            check('hrms-editor-unrelated-role-read-denied',hr_denied_read)
        finally:
            check('hrms-editor-revoke-hr-user-role',lambda:hr_grant(False))
        url=base+'/api/resource/'+quote(api.ITEM,safe='')+'/'+httpitem['name']
        check('http-direct-crud-mutation-denied',lambda:http_denied(sessions['author'].put(url,json={'status':'Published','flags':{'ignore_permissions':1}},timeout=30)))
        check('http-other-author-draft-read-denied',lambda:http_denied(sessions['other'].get(url,timeout=30)))
        keyname=frappe.db.get_value(api.ITEM,httpitem['name'],'key_revision')
        check('http-auditor-key-read-denied',lambda:http_denied(sessions['auditor'].get(base+'/api/resource/'+quote(api.KEY,safe='')+'/'+keyname,timeout=30)))
        def concurrent_create():
            p=dict(payload,request_key='http_concurrent_create_001',family=family(users['author'],'RACE'))
            def request(_):
                s=requests.Session();s.headers.update(sessions['author'].headers);s.cookies.update(sessions['author'].cookies)
                return s.post(base+'/api/method/toefl_house.api.create_draft',json=p,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            frappe.db.rollback();assert frappe.db.count(api.ITEM,{'family':p['family']})==1
            assert frappe.db.count(api.AUDIT,{'item_revision':results[0]['name']})==1
            return {'http_statuses':[200,200],'one_item_and_audit':True}
        check('http-concurrent-create-idempotency',concurrent_create)
        def concurrent_publish():
            def request(i):
                s=requests.Session();s.headers.update(sessions['publisher'].headers);s.cookies.update(sessions['publisher'].cookies)
                return s.post(base+'/api/method/toefl_house.api.publish',json={'request_key':f'http_race_publish_00{i}','item_name':httpitem['name'],'expected_version':1},timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            statuses=sorted(r.status_code for r in rs);assert statuses==[200,417],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            frappe.db.rollback();assert frappe.db.count(api.AUDIT,{'item_revision':httpitem['name'],'action':'publish'})==1
            return {'http_statuses':statuses,'one_publication':True}
        check('http-concurrent-publication-cas',concurrent_publish)
        # --- Increment 2 over HTTP: routes, CSRF, CRUD containment, races, revocation ---
        http_bp_def=dict(good_bp)
        http_pol_def=dict(good_pol)
        cfg_payload=dict(request_key='http_cfg_create_001',config='blueprint',code='SYN-BP-HTTP-1',revision=1,definition=http_bp_def)
        def http_cfg_create():
            r=post('author','create_draft_config',cfg_payload);assert r.status_code==200,f'config create HTTP {r.status_code}'
            return r.json()['message']
        httpbp=check('http-config-positive-create',http_cfg_create)
        check('http-config-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.create_draft_config',headers={'Host':'placement-test.localhost'},json=cfg_payload,timeout=30)))
        check('http-config-unrelated-role-denied',lambda:http_denied(post('outsider','create_draft_config',dict(cfg_payload,request_key='http_cfg_outsider_001'))))
        check('http-config-get-cannot-mutate',lambda:http_denied(sessions['author'].get(base+'/api/method/toefl_house.api.create_draft_config',params={'request_key':'http_cfg_get_0001'},timeout=30)))
        def cfg_csrf_negative():
            s=sessions['author'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.create_draft_config',json=dict(cfg_payload,request_key='http_cfg_csrf_0001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-config-csrf-negative-with-positive-control',cfg_csrf_negative)
        cfg_url=base+'/api/resource/'+quote(api.BLUEPRINT,safe='')+'/'+httpbp['name']
        check('http-config-direct-crud-mutation-denied',lambda:http_denied(sessions['author'].put(cfg_url,json={'status':'Published','flags':{'ignore_permissions':1}},timeout=30)))
        check('http-config-other-author-read-denied',lambda:http_denied(sessions['second_author'].get(cfg_url,timeout=30)))
        def concurrent_cfg_create():
            p=dict(cfg_payload,request_key='http_cfg_concurrent_001',code='SYN-BP-RACE-1')
            def request(_):
                s=requests.Session();s.headers.update(sessions['author'].headers);s.cookies.update(sessions['author'].cookies)
                return s.post(base+'/api/method/toefl_house.api.create_draft_config',json=p,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            frappe.db.rollback();assert frappe.db.count(api.BLUEPRINT,{'code':p['code']})==1
            assert frappe.db.count(api.AUDIT,{'target':results[0]['name']})==1
            return {'http_statuses':[200,200],'one_doc_and_audit':True}
        check('http-config-concurrent-create-idempotency',concurrent_cfg_create)
        def concurrent_cfg_publish():
            race_def=dict(good_bp)
            doc=as_user('author',lambda:api.create_draft_config('cfg_race_create_001','blueprint','SYN-BP-RACE2-1',1,race_def))
            as_user('publisher',lambda:api.review_config('cfg_race_review_001','blueprint',doc['name'],1))
            frappe.db.commit()
            def request(i):
                s=requests.Session();s.headers.update(sessions['publisher2'].headers);s.cookies.update(sessions['publisher2'].cookies)
                return s.post(base+'/api/method/toefl_house.api.publish_config',json={'request_key':f'http_cfg_race_pub_00{i}','config':'blueprint','name':doc['name'],'expected_version':2},timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            statuses=sorted(r.status_code for r in rs);assert statuses==[200,417],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            frappe.db.rollback();assert frappe.db.count(api.AUDIT,{'target':doc['name'],'action':'publish_blueprint'})==1
            return {'http_statuses':statuses,'one_publication':True}
        check('http-config-concurrent-publication-cas',concurrent_cfg_publish)
        def http_cfg_policy_flow():
            r=post('author','create_draft_config',dict(request_key='http_cfg_pol_0001',config='policy',code='SYN-POL-HTTP-1',revision=1,definition=http_pol_def))
            assert r.status_code==200,f'policy create HTTP {r.status_code}'
            name=r.json()['message']['name']
            r=post('publisher','review_config',dict(request_key='http_cfg_pol_review_001',config='policy',name=name,expected_version=1))
            assert r.status_code==200,f'policy review HTTP {r.status_code}'
            r=post('publisher2','publish_config',dict(request_key='http_cfg_pol_publish_001',config='policy',name=name,expected_version=2))
            assert r.status_code==200,f'policy publish HTTP {r.status_code}'
            return name
        polhttp=check('http-config-policy-draft-review-publish-flow',http_cfg_policy_flow)
        # --- Increment 3 over HTTP: case + allocation routes, CSRF, containment, races, revocation ---
        def http_case_create():
            r=post('publisher','create_case',dict(request_key='http_case_key_0001',subject=users['candidate3']))
            assert r.status_code==200,f'case create HTTP {r.status_code}'
            return r.json()['message']
        httpcase=check('http-alloc-case-create',http_case_create)
        http_alloc_payload=dict(request_key='http_alloc_key_0001',case=httpcase['name'],
                                blueprint=cfgx['main_bp'],blueprint_version=3,policy=pol_name,policy_version=3)
        def http_alloc():
            r=post('publisher','allocate_attempt',http_alloc_payload);assert r.status_code==200,f'allocate HTTP {r.status_code}'
            return r.json()['message']
        httpalloc=check('http-alloc-positive-create',http_alloc)
        assert httpalloc['status']=='Allocated' and httpalloc['ordinal']==1
        check('http-alloc-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.allocate_attempt',headers={'Host':'placement-test.localhost'},json=http_alloc_payload,timeout=30)))
        check('http-alloc-unrelated-role-denied',lambda:http_denied(post('outsider','allocate_attempt',dict(http_alloc_payload,request_key='http_alloc_out_0001'))))
        check('http-alloc-wrong-role-denied',lambda:http_denied(post('second_author','allocate_attempt',dict(http_alloc_payload,request_key='http_alloc_author_01'))))
        check('http-alloc-case-wrong-role-denied',lambda:http_denied(post('second_author','create_case',dict(request_key='http_case_second_001',subject=users['candidate3']))))
        check('http-alloc-get-cannot-mutate',lambda:http_denied(sessions['publisher'].get(base+'/api/method/toefl_house.api.allocate_attempt',params={'request_key':'http_alloc_get_0001'},timeout=30)))
        def http_alloc_csrf():
            s=sessions['publisher'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.allocate_attempt',json=dict(http_alloc_payload,request_key='http_alloc_csrf_0001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-alloc-csrf-negative-with-positive-control',http_alloc_csrf)
        attempt_url=base+'/api/resource/'+quote(api.ATTEMPT,safe='')+'/'+httpalloc['attempt']
        check('http-alloc-direct-crud-mutation-denied',lambda:http_denied(sessions['publisher'].put(attempt_url,json={'subject':'forged@example.test'},timeout=30)))
        check('http-alloc-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(attempt_url,timeout=30)))
        def http_alloc_idem():
            def request(_):
                s=requests.Session();s.headers.update(sessions['publisher'].headers);s.cookies.update(sessions['publisher'].cookies)
                return s.post(base+'/api/method/toefl_house.api.allocate_attempt',json=dict(http_alloc_payload,blueprint=cfgx['small_bp'],request_key='http_alloc_idem_0001'),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count(api.ATTEMPT,{'case_name':httpcase['name']})==2
            assert frappe.db.count(api.AUDIT,{'target':results[0]['attempt']})==1
            return {'http_statuses':[200,200],'one_attempt_for_key':True}
        check('http-alloc-concurrent-create-idempotency',http_alloc_idem)
        def http_alloc_race():
            def request(i):
                s=requests.Session();s.headers.update(sessions['publisher'].headers);s.cookies.update(sessions['publisher'].cookies)
                return s.post(base+'/api/method/toefl_house.api.allocate_attempt',json=dict(http_alloc_payload,blueprint=cfgx['small_bp'],request_key='http_alloc_race_%04d'%i),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs]
            assert sorted(r['ordinal'] for r in results)==[3,4]
            fams=[{i['family'] for i in json.loads(frappe.get_doc(api.MANIFEST,r['manifest']).form_json)['items']} for r in results]
            assert not (fams[0]&fams[1])
            return {'http_statuses':[200,200],'ordinals':[3,4],'concurrent_forms_disjoint':True}
        check('http-alloc-concurrent-distinct-keys',http_alloc_race)

        # --- Increment 4 over HTTP: verify/deliver/save/seal, CSRF, containment, races, revocation ---
        def http_verify():
            r=post('invigilator','verify_attempt',dict(request_key='http_verify_key_0001',attempt=httpalloc['attempt'],expected_version=1))
            assert r.status_code==200,f'verify HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpverified=check('http-deliver-verify',http_verify)
        assert httpverified['status']=='Verified' and httpverified['version']==2
        http_deliver_payload=dict(request_key='http_deliver_key_0001',attempt=httpalloc['attempt'],expected_version=2)
        def http_deliver():
            r=post('invigilator','deliver_attempt',http_deliver_payload);assert r.status_code==200,f'deliver HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpdelivered=check('http-deliver-positive',http_deliver)
        assert httpdelivered['status']=='In Progress' and httpdelivered['version']==3
        check('http-deliver-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.deliver_attempt',headers={'Host':'placement-test.localhost'},json=http_deliver_payload,timeout=30)))
        check('http-deliver-unrelated-role-denied',lambda:http_denied(post('outsider','deliver_attempt',dict(http_deliver_payload,request_key='http_deliver_out_0001'))))
        check('http-deliver-wrong-role-denied',lambda:http_denied(post('second_author','deliver_attempt',dict(http_deliver_payload,request_key='http_deliver_author_01'))))
        check('http-deliver-publisher-denied',lambda:http_denied(post('publisher','deliver_attempt',dict(http_deliver_payload,request_key='http_deliver_pub_0001'))))
        check('http-deliver-get-cannot-mutate',lambda:http_denied(sessions['invigilator'].get(base+'/api/method/toefl_house.api.deliver_attempt',params={'request_key':'http_deliver_get_0001'},timeout=30)))
        def http_deliver_csrf():
            s=sessions['invigilator'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.deliver_attempt',json=dict(http_deliver_payload,request_key='http_deliver_csrf_0001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-deliver-csrf-negative-with-positive-control',http_deliver_csrf)
        check('http-deliver-direct-crud-mutation-denied',lambda:http_denied(sessions['invigilator'].put(attempt_url,json={'status':'Sealed'},timeout=30)))
        http_first=httpdelivered['projection']['items'][0]
        http_save_payload=dict(request_key='http_save_key_0001',attempt=httpalloc['attempt'],expected_version=3,
                               occurrence=http_first['order'],expected_revision=0,option_id=http_first['options'][0]['id'],missing=0)
        def http_save():
            r=post('invigilator','save_response',http_save_payload);assert r.status_code==200,f'save HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpsaved=check('http-save-positive',http_save)
        assert httpsaved['revision']==1
        resp_url=base+'/api/resource/'+quote(api.RESPONSE,safe='')+'/'+frappe.db.get_value(api.RESPONSE,{'attempt':httpalloc['attempt'],'occurrence':http_first['order'],'revision':1},'name')
        check('http-deliver-other-role-response-read-denied',lambda:http_denied(sessions['second_author'].get(resp_url,timeout=30)))
        def http_save_idem():
            p=dict(http_save_payload,request_key='http_save_idem_0001',occurrence=httpdelivered['projection']['items'][1]['order'],
                   option_id=httpdelivered['projection']['items'][1]['options'][0]['id'])
            def request(_):
                s=requests.Session();s.headers.update(sessions['invigilator'].headers);s.cookies.update(sessions['invigilator'].cookies)
                return s.post(base+'/api/method/toefl_house.api.save_response',json=p,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count(api.RESPONSE,{'attempt':httpalloc['attempt'],'occurrence':p['occurrence']})==1
            return {'http_statuses':[200,200],'one_revision':True}
        check('http-save-concurrent-idempotency',http_save_idem)
        def http_seal():
            r=post('invigilator','seal_attempt',dict(request_key='http_seal_key_0001',attempt=httpalloc['attempt'],expected_version=3,reason='Submitted'))
            assert r.status_code==200,f'seal HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpsealed=check('http-seal-submitted',http_seal)
        assert httpsealed['status']=='Sealed' and httpsealed['seal_reason']=='Submitted'
        # --- Increment 5 over HTTP: score_attempt, CSRF, containment, races, revocation ---
        http_score_payload=dict(request_key='http_score_key_0001',attempt=httpalloc['attempt'],expected_version=4)
        def http_score():
            r=post('assessor','score_attempt',http_score_payload);assert r.status_code==200,f'score HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpscored=check('http-score-positive',http_score)
        assert httpscored['status']=='Marking' and httpscored['version']==5
        assert httpscored['missing']>=0 and httpscored['presented']==httpscored['correct']+httpscored['incorrect']+httpscored['missing']
        check('http-score-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.score_attempt',headers={'Host':'placement-test.localhost'},json=http_score_payload,timeout=30)))
        check('http-score-unrelated-role-denied',lambda:http_denied(post('outsider','score_attempt',dict(http_score_payload,request_key='http_score_out_00001'))))
        check('http-score-wrong-role-denied',lambda:http_denied(post('second_author','score_attempt',dict(http_score_payload,request_key='http_score_author_0001'))))
        check('http-score-invigilator-denied',lambda:http_denied(post('invigilator','score_attempt',dict(http_score_payload,request_key='http_score_inv_000001'))))
        check('http-score-publisher-denied',lambda:http_denied(post('publisher','score_attempt',dict(http_score_payload,request_key='http_score_pub_000001'))))
        check('http-score-get-cannot-mutate',lambda:http_denied(sessions['assessor'].get(base+'/api/method/toefl_house.api.score_attempt',params={'request_key':'http_score_get_00001'},timeout=30)))
        def http_score_csrf():
            s=sessions['assessor'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.score_attempt',json=dict(http_score_payload,request_key='http_score_csrf_00001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-score-csrf-negative-with-positive-control',http_score_csrf)
        score_url=base+'/api/resource/'+quote(api.SCORE,safe='')+'/'+httpscored['score']
        check('http-score-direct-crud-mutation-denied',lambda:http_denied(sessions['assessor'].put(score_url,json={'scored_by':'forged@example.test'},timeout=30)))
        check('http-score-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(score_url,timeout=30)))
        def http_score_idem():
            def request(_):
                s=requests.Session();s.headers.update(sessions['assessor'].headers);s.cookies.update(sessions['assessor'].cookies)
                return s.post(base+'/api/method/toefl_house.api.score_attempt',json=http_score_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count(api.SCORE,{'attempt':httpalloc['attempt']})==1
            return {'http_statuses':[200,200],'one_score':True}
        check('http-score-concurrent-idempotency',http_score_idem)

        # --- Increment 6 over HTTP: review_attempt, CSRF, containment, races, revocation ---
        http_review_payload=dict(request_key='http_review_key_0001',attempt=httpalloc['attempt'],expected_version=5)
        def http_review():
            r=post('reviewer','review_attempt',http_review_payload);assert r.status_code==200,f'review HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpreviewed=check('http-review-positive',http_review)
        assert httpreviewed['status']=='Review' and httpreviewed['version']==6
        check('http-review-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.review_attempt',headers={'Host':'placement-test.localhost'},json=http_review_payload,timeout=30)))
        check('http-review-unrelated-role-denied',lambda:http_denied(post('outsider','review_attempt',dict(http_review_payload,request_key='http_review_out_00001'))))
        check('http-review-wrong-role-denied',lambda:http_denied(post('second_author','review_attempt',dict(http_review_payload,request_key='http_review_author_0001'))))
        check('http-review-invigilator-denied',lambda:http_denied(post('invigilator','review_attempt',dict(http_review_payload,request_key='http_review_inv_000001'))))
        check('http-review-publisher-denied',lambda:http_denied(post('publisher','review_attempt',dict(http_review_payload,request_key='http_review_pub_000001'))))
        check('http-review-assessor-denied',lambda:http_denied(post('assessor','review_attempt',dict(http_review_payload,request_key='http_review_as_0000001'))))
        check('http-review-get-cannot-mutate',lambda:http_denied(sessions['reviewer'].get(base+'/api/method/toefl_house.api.review_attempt',params={'request_key':'http_review_get_00001'},timeout=30)))
        def http_review_csrf():
            s=sessions['reviewer'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.review_attempt',json=dict(http_review_payload,request_key='http_review_csrf_00001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-review-csrf-negative-with-positive-control',http_review_csrf)
        check('http-review-direct-crud-mutation-denied',lambda:http_denied(sessions['reviewer'].put(attempt_url,json={'reviewed_by':'forged@example.test'},timeout=30)))
        check('http-review-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(score_url,timeout=30)))
        def http_review_idem():
            def request(_):
                s=requests.Session();s.headers.update(sessions['reviewer'].headers);s.cookies.update(sessions['reviewer'].cookies)
                return s.post(base+'/api/method/toefl_house.api.review_attempt',json=http_review_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.get_doc(api.ATTEMPT,httpalloc['attempt']).status=='Review'
            return {'http_statuses':[200,200],'one_review':True}
        check('http-review-concurrent-idempotency',http_review_idem)

        # --- Increment 7 over HTTP: finalize_attempt, CSRF, containment, races, revocation ---
        http_finalize_payload=dict(request_key='http_finalize_key_0001',attempt=httpalloc['attempt'],expected_version=6)
        def http_finalize():
            r=post('reviewer2','finalize_attempt',http_finalize_payload);assert r.status_code==200,f'finalize HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpfinalized=check('http-finalize-positive',http_finalize)
        assert httpfinalized['status']=='Finalized' and httpfinalized['version']==7
        assert 'recommendation' not in httpfinalized and 'percent' not in httpfinalized
        check('http-finalize-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.finalize_attempt',headers={'Host':'placement-test.localhost'},json=http_finalize_payload,timeout=30)))
        check('http-finalize-unrelated-role-denied',lambda:http_denied(post('outsider','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_out_0001'))))
        check('http-finalize-wrong-role-denied',lambda:http_denied(post('second_author','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_author_01'))))
        check('http-finalize-invigilator-denied',lambda:http_denied(post('invigilator','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_inv_0001'))))
        check('http-finalize-publisher-denied',lambda:http_denied(post('publisher','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_pub_0001'))))
        check('http-finalize-assessor-denied',lambda:http_denied(post('assessor','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_as_00001'))))
        check('http-finalize-reviewer-denied',lambda:http_denied(post('reviewer','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_self_0001'))))
        check('http-finalize-get-cannot-mutate',lambda:http_denied(sessions['reviewer2'].get(base+'/api/method/toefl_house.api.finalize_attempt',params={'request_key':'http_finalize_get_0001'},timeout=30)))
        def http_finalize_csrf():
            s=sessions['reviewer2'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.finalize_attempt',json=dict(http_finalize_payload,request_key='http_finalize_csrf_0001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-finalize-csrf-negative-with-positive-control',http_finalize_csrf)
        check('http-finalize-direct-crud-mutation-denied',lambda:http_denied(sessions['reviewer2'].put(attempt_url,json={'finalized_by':'forged@example.test'},timeout=30)))
        check('http-finalize-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(score_url,timeout=30)))
        def http_finalize_idem():
            def request(_):
                s=requests.Session();s.headers.update(sessions['reviewer2'].headers);s.cookies.update(sessions['reviewer2'].cookies)
                return s.post(base+'/api/method/toefl_house.api.finalize_attempt',json=http_finalize_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.get_doc(api.ATTEMPT,httpalloc['attempt']).status=='Finalized'
            return {'http_statuses':[200,200],'one_finalize':True}
        check('http-finalize-concurrent-idempotency',http_finalize_idem)

        # --- Closure over HTTP: release_decision, CSRF, containment, races, revocation ---
        def http_decision_setup():
            alloc=digital_finalize(case5['name'],'decision_http_a')
            frappe.db.commit()
            return alloc
        httpdec=check('http-decision-setup-finalized',http_decision_setup)
        http_decision_payload=dict(request_key='http_decision_key_0001',attempt=httpdec['attempt'],expected_version=7)
        def http_decision():
            r=post('releaser','release_decision',http_decision_payload);assert r.status_code==200,f'decision HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpdecision=check('http-decision-positive',http_decision)
        assert httpdecision['status']=='Finalized' and httpdecision['version']==7
        assert httpdecision['internal_level']=='SYN-LEVEL-GENERAL' and httpdecision['course_code']=='SYN-COURSE-GENERAL'
        assert 'percent' not in httpdecision and 'cefr' not in httpdecision
        check('http-decision-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.api.release_decision',headers={'Host':'placement-test.localhost'},json=http_decision_payload,timeout=30)))
        check('http-decision-unrelated-role-denied',lambda:http_denied(post('outsider','release_decision',dict(http_decision_payload,request_key='http_decision_out_0001'))))
        check('http-decision-wrong-role-denied',lambda:http_denied(post('second_author','release_decision',dict(http_decision_payload,request_key='http_decision_author_01'))))
        check('http-decision-invigilator-denied',lambda:http_denied(post('invigilator','release_decision',dict(http_decision_payload,request_key='http_decision_inv_0001'))))
        check('http-decision-publisher-denied',lambda:http_denied(post('publisher','release_decision',dict(http_decision_payload,request_key='http_decision_pub_0001'))))
        check('http-decision-assessor-denied',lambda:http_denied(post('assessor','release_decision',dict(http_decision_payload,request_key='http_decision_as_00001'))))
        check('http-decision-reviewer-denied',lambda:http_denied(post('reviewer','release_decision',dict(http_decision_payload,request_key='http_decision_rev_0001'))))
        check('http-decision-finalizer-denied',lambda:http_denied(post('reviewer2','release_decision',dict(http_decision_payload,request_key='http_decision_fin_0001'))))
        check('http-decision-get-cannot-mutate',lambda:http_denied(sessions['releaser'].get(base+'/api/method/toefl_house.api.release_decision',params={'request_key':'http_decision_get_0001'},timeout=30)))
        def http_decision_csrf():
            s=sessions['releaser'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.api.release_decision',json=dict(http_decision_payload,request_key='http_decision_csrf_0001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-decision-csrf-negative-with-positive-control',http_decision_csrf)
        decision_url=base+'/api/resource/'+quote(api.DECISION,safe='')+'/'+httpdecision['decision']
        check('http-decision-direct-crud-mutation-denied',lambda:http_denied(sessions['releaser'].put(decision_url,json={'released_by':'forged@example.test'},timeout=30)))
        check('http-decision-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(decision_url,timeout=30)))
        def http_decision_idem():
            def request(_):
                s=requests.Session();s.headers.update(sessions['releaser'].headers);s.cookies.update(sessions['releaser'].cookies)
                return s.post(base+'/api/method/toefl_house.api.release_decision',json=http_decision_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([r.json().get('exc_type') for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count(api.DECISION,{'attempt':httpdec['attempt']})==1
            return {'http_statuses':[200,200],'one_decision':True}
        check('http-decision-concurrent-idempotency',http_decision_idem)
        # --- Admission over HTTP ---
        http_adm_payload=dict(request_key='http_adm_create_00001',student_applicant=app6['name'],placement_decision=rel6['decision'])
        def http_adm_create():
            r=apost('officer','create_admission',http_adm_payload);assert r.status_code==200,f'admission create HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpadm=check('http-admission-create',http_adm_create)
        assert httpadm['status']=='Draft' and httpadm['version']==1
        check('http-admission-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.admission.create_admission',headers={'Host':'placement-test.localhost'},json=http_adm_payload,timeout=30)))
        check('http-admission-unrelated-role-denied',lambda:http_denied(apost('outsider','create_admission',dict(http_adm_payload,request_key='http_adm_out_0000001'))))
        check('http-admission-wrong-role-denied',lambda:http_denied(apost('second_author','create_admission',dict(http_adm_payload,request_key='http_adm_author_0001'))))
        check('http-admission-publisher-denied',lambda:http_denied(apost('publisher','create_admission',dict(http_adm_payload,request_key='http_adm_pub_0000001'))))
        check('http-admission-get-cannot-mutate',lambda:http_denied(sessions['officer'].get(base+'/api/method/toefl_house.admission.create_admission',params={'request_key':'http_adm_get_0000001'},timeout=30)))
        def http_adm_csrf():
            s=sessions['officer'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.admission.create_admission',json=dict(http_adm_payload,request_key='http_adm_csrf_0000001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-admission-csrf-negative-with-positive-control',http_adm_csrf)
        adm_url=base+'/api/resource/'+quote(adm.DECISION_DT,safe='')+'/'+httpadm['name']
        check('http-admission-direct-crud-mutation-denied',lambda:http_denied(sessions['officer'].put(adm_url,json={'status':'Approved'},timeout=30)))
        check('http-admission-other-role-read-denied',lambda:http_denied(sessions['second_author'].get(adm_url,timeout=30)))
        def http_adm_review():
            r=apost('admissions_reviewer','review_admission',dict(request_key='http_adm_review_00001',name=httpadm['name'],expected_version=1))
            assert r.status_code==200,f'review HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httprev=check('http-admission-review',http_adm_review)
        assert httprev['status']=='Review'
        def http_adm_decide():
            r=apost('approver','decide_admission',dict(request_key='http_adm_decide_00001',name=httpadm['name'],expected_version=2,outcome='Approved',reason='Eligible after internal placement.'))
            assert r.status_code==200,f'decide HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpdecided=check('http-admission-approve',http_adm_decide)
        assert httpdecided['status']=='Approved'
        def http_adm_accept():
            r=apost('officer','accept_offer',dict(request_key='http_adm_accept_00001',name=httpadm['name'],expected_version=3))
            assert r.status_code==200,f'accept HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpaccepted=check('http-admission-accept',http_adm_accept)
        assert httpaccepted['accepted']==1
        def http_adm_convert():
            r=apost('approver','convert_applicant',dict(request_key='http_adm_convert_0001',name=httpadm['name'],expected_version=4))
            assert r.status_code==200,f'convert HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpconverted=check('http-admission-convert',http_adm_convert)
        assert httpconverted['native_student'] and httpconverted['program_enrollment']==0
        check('http-admission-enroll-student-denied',lambda:http_denied(sessions['officer'].post(base+'/api/method/education.education.api.enroll_student',json={'source_name':app6['name']},timeout=30)))
        def http_adm_idem():
            r0=apost('approver','convert_applicant',dict(request_key='http_adm_convert_0001',name=httpadm['name'],expected_version=4))
            assert r0.status_code==200,f'convert replay HTTP {r0.status_code} {r0.text[:200]}'
            def request(_):
                s=requests.Session();s.headers.update(sessions['approver'].headers);s.cookies.update(sessions['approver'].cookies)
                return s.post(base+'/api/method/toefl_house.admission.convert_applicant',json=dict(request_key='http_adm_convert_0001',name=httpadm['name'],expected_version=4),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([{'status':r.status_code,'exception':r.json().get('exc_type'),'message':(r.json().get('exception') or r.text)[:240]} for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count('Student',{'student_applicant':app6['name']})==1
            return {'http_statuses':[200,200],'one_student':True}
        check('http-admission-concurrent-idempotency',http_adm_idem)
        http_enr_payload=dict(request_key='http_enr_enroll_00001',admission_decision=httpadm['name'])
        def http_enroll():
            r=epost('enrollment_officer','enroll_in_program',http_enr_payload);assert r.status_code==200,f'enroll HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpenrolled=check('http-enrollment-positive',http_enroll)
        assert httpenrolled['docstatus']==1 and httpenrolled['student']==httpconverted['native_student']
        assert httpenrolled['course_enrollments']==1 and httpenrolled['sales_invoice']==0
        check('http-enrollment-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.enrollment.enroll_in_program',headers={'Host':'placement-test.localhost'},json=http_enr_payload,timeout=30)))
        check('http-enrollment-unrelated-role-denied',lambda:http_denied(epost('outsider','enroll_in_program',dict(http_enr_payload,request_key='http_enr_out_0000001'))))
        check('http-enrollment-wrong-role-denied',lambda:http_denied(epost('second_author','enroll_in_program',dict(http_enr_payload,request_key='http_enr_author_0001'))))
        check('http-enrollment-admission-officer-denied',lambda:http_denied(epost('officer','enroll_in_program',dict(http_enr_payload,request_key='http_enr_off_0000001'))))
        check('http-enrollment-approver-denied',lambda:http_denied(epost('approver','enroll_in_program',dict(http_enr_payload,request_key='http_enr_appr_000001'))))
        check('http-enrollment-get-cannot-mutate',lambda:http_denied(sessions['enrollment_officer'].get(base+'/api/method/toefl_house.enrollment.enroll_in_program',params={'request_key':'http_enr_get_0000001'},timeout=30)))
        def http_enr_csrf():
            s=sessions['enrollment_officer'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.enrollment.enroll_in_program',json=dict(http_enr_payload,request_key='http_enr_csrf_0000001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-enrollment-csrf-negative-with-positive-control',http_enr_csrf)
        pe_url=base+'/api/resource/'+quote('Program Enrollment',safe='')+'/'+httpenrolled['program_enrollment']
        check('http-enrollment-direct-crud-mutation-denied',lambda:http_denied(sessions['enrollment_officer'].put(pe_url,json={'program':'forged'},timeout=30)))
        def http_enr_idem():
            r0=epost('enrollment_officer','enroll_in_program',http_enr_payload)
            assert r0.status_code==200,f'enroll replay HTTP {r0.status_code} {r0.text[:200]}'
            def request(_):
                s=requests.Session();s.headers.update(sessions['enrollment_officer'].headers);s.cookies.update(sessions['enrollment_officer'].cookies)
                return s.post(base+'/api/method/toefl_house.enrollment.enroll_in_program',json=http_enr_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([{'status':r.status_code,'exception':r.json().get('exc_type'),'message':(r.json().get('exception') or r.text)[:240]} for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count('Program Enrollment',{'student':httpconverted['native_student']})==1
            return {'http_statuses':[200,200],'one_enrollment':True}
        check('http-enrollment-concurrent-idempotency',http_enr_idem)
        # --- Teaching operations over HTTP: routes, CSRF, CRUD containment, races ---
        def tpost(label,method,payload):return sessions[label].post(base+'/api/method/toefl_house.teaching.'+method,json=payload,timeout=40)
        GRP_HTTP='SYN-GRP-HTTP-1'
        http_grp_payload=dict(request_key='http_tea_group_0000001',group_name=GRP_HTTP,program=cat['program'],academic_year=cat['academic_year'],max_strength=3,class_start_date='2026-09-01',class_end_date='2026-12-31')
        def http_group():
            r=tpost('teaching_scheduler','create_student_group',http_grp_payload);assert r.status_code==200,f'group HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpgroup=check('http-teaching-group-positive',http_group)
        assert httpgroup['students']==3 and httpgroup['class_status']=='Planned'
        def http_activate():
            r=tpost('teaching_scheduler','transition_class',dict(request_key='http_tea_trans_0001',student_group=GRP_HTTP,to_status='Active'))
            assert r.status_code==200,f'transition HTTP {r.status_code} {r.text[:200]}'
            value=r.json()['message']
            assert value['after_status']=='Active',value
            return value
        check('http-teaching-transition-active',http_activate)
        check('http-teaching-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.teaching.create_student_group',headers={'Host':'placement-test.localhost'},json=http_grp_payload,timeout=30)))
        check('http-teaching-unrelated-role-denied',lambda:http_denied(tpost('outsider','create_student_group',dict(http_grp_payload,request_key='http_tea_out_000000001'))))
        check('http-teaching-wrong-role-denied',lambda:http_denied(tpost('attendance_recorder','create_student_group',dict(http_grp_payload,request_key='http_tea_rec_000000001'))))
        check('http-teaching-get-cannot-mutate',lambda:http_denied(sessions['teaching_scheduler'].get(base+'/api/method/toefl_house.teaching.create_student_group',params={'request_key':'http_tea_get_000000001'},timeout=30)))
        def http_tea_csrf():
            s=sessions['teaching_scheduler'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:
                result=http_denied(s.post(base+'/api/method/toefl_house.teaching.create_student_group',json=dict(http_grp_payload,request_key='http_tea_csrf_000000001'),timeout=30),csrf=True)
                assert result['exception']=='CSRFTokenError',result
                return result
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-teaching-csrf-negative-with-positive-control',http_tea_csrf)
        grp_url=base+'/api/resource/'+quote('Student Group',safe='')+'/'+httpgroup['name']
        check('http-teaching-direct-crud-mutation-denied',lambda:http_denied(sessions['teaching_scheduler'].put(grp_url,json={'max_strength':99},timeout=30)))
        # Item 8: a REST write against a protected class fact is refused (the
        # teaching-scheduler role holds no native Student Group CRUD, and the
        # controller guard denies the save path for any role, so the write is
        # rejected regardless of which layer stops it first).
        check('http-teaching-protected-fact-put-denied',lambda:http_denied(sessions['teaching_scheduler'].put(grp_url,json={'th_delivery_mode':'Online'},timeout=30)))
        assert frappe.db.get_value('Student Group',GRP_HTTP,'th_delivery_mode')=='On-site','denied REST class-fact write persisted'
        def http_grp_idem():
            r0=tpost('teaching_scheduler','create_student_group',http_grp_payload)
            assert r0.status_code==200,f'group replay HTTP {r0.status_code} {r0.text[:200]}'
            def request(_):
                s=requests.Session();s.headers.update(sessions['teaching_scheduler'].headers);s.cookies.update(sessions['teaching_scheduler'].cookies)
                return s.post(base+'/api/method/toefl_house.teaching.create_student_group',json=http_grp_payload,timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            assert [r.status_code for r in rs]==[200,200],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            results=[r.json()['message'] for r in rs];assert results[0]==results[1]
            assert frappe.db.count('Student Group',{'student_group_name':GRP_HTTP})==1
            return {'http_statuses':[200,200],'one_group':True}
        check('http-teaching-concurrent-group-idempotency',http_grp_idem)
        http_sched_payload=dict(request_key='http_tea_sched_000000001',student_group=GRP_HTTP,schedule_date='2026-09-22',from_time='11:00:00',to_time='12:30:00',instructor=INS_TWO,room=ROOM_B,course='SYN-COURSE-CORE')
        def http_session():
            r=tpost('teaching_scheduler','schedule_session',http_sched_payload);assert r.status_code==200,f'session HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpsched=check('http-teaching-session-positive',http_session)
        check('http-teaching-session-unrelated-role-denied',lambda:http_denied(tpost('outsider','schedule_session',dict(http_sched_payload,request_key='http_tea_s_out_0000001'))))
        http_att_payload=dict(request_key='http_tea_att_0000000001',course_schedule=httpsched['name'],statuses={s:'Present' for s in httpgroup['roster']})
        def http_attendance():
            r=tpost('attendance_recorder','record_attendance',http_att_payload);assert r.status_code==200,f'attendance HTTP {r.status_code} {r.text[:200]}'
            return r.json()['message']
        httpatt=check('http-teaching-attendance-positive',http_attendance)
        assert httpatt['marked']==3
        check('http-teaching-attendance-scheduler-denied',lambda:http_denied(tpost('teaching_scheduler','record_attendance',dict(http_att_payload,request_key='http_tea_a_sch_0000001'))))
        def http_att_csrf():
            s=sessions['attendance_recorder'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:
                result=http_denied(s.post(base+'/api/method/toefl_house.teaching.record_attendance',json=dict(http_att_payload,request_key='http_tea_a_csrf_000001'),timeout=30),csrf=True)
                assert result['exception']=='CSRFTokenError',result
                return result
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-teaching-attendance-csrf-negative-with-positive-control',http_att_csrf)
        def http_att_race():
            # CAS needs an unmarked session: the positive check already committed
            # httpsched attendance, so race on a fresh race-day session. The loser
            # must fail closed under the session-row lock (no double marking).
            r=tpost('teaching_scheduler','schedule_session',dict(request_key='http_tea_sched_race_0001',student_group=GRP_HTTP,schedule_date='2026-09-23',from_time='11:00:00',to_time='12:30:00',instructor=INS_TWO,room=ROOM_B,course='SYN-COURSE-CORE'))
            assert r.status_code==200,f'race session HTTP {r.status_code} {r.text[:200]}'
            race_sched=r.json()['message']['name']
            def request(i):
                s=requests.Session();s.headers.update(sessions['attendance_recorder'].headers);s.cookies.update(sessions['attendance_recorder'].cookies)
                return s.post(base+'/api/method/toefl_house.teaching.record_attendance',json=dict(request_key=f'http_tea_a_race_000{i}',course_schedule=race_sched,statuses=http_att_payload['statuses']),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,range(2)))
            statuses=sorted(r.status_code for r in rs);assert statuses==[200,417],str([{'status':r.status_code,'exception':r.json().get('exc_type')} for r in rs])
            frappe.db.rollback();assert frappe.db.count('Student Attendance',{'course_schedule':race_sched,'docstatus':('!=',2)})==3
            return {'http_statuses':statuses,'no_double_marking':True,'race_session':race_sched}
        check('http-teaching-concurrent-attendance-duplicate-cas',http_att_race)
        def http_att_replay():
            r0=tpost('attendance_recorder','record_attendance',http_att_payload)
            assert r0.status_code==200,f'attendance replay HTTP {r0.status_code} {r0.text[:200]}'
            assert r0.json()['message']==httpatt
            assert frappe.db.count('Student Attendance',{'course_schedule':httpsched['name']})==3
            return {'same_result':True,'three_records':True}
        check('http-teaching-attendance-idempotent-replay',http_att_replay)
        att_url=base+'/api/resource/'+quote('Student Attendance',safe='')+'/'+httpatt['records'][httpgroup['roster'][0]]
        check('http-teaching-attendance-direct-crud-mutation-denied',lambda:http_denied(sessions['attendance_recorder'].put(att_url,json={'status':'Absent'},timeout=30)))
        def enrollment_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['enrollment_officer']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(epost('enrollment_officer','enroll_in_program',dict(http_enr_payload,request_key='http_enr_revoked_0001')))
        check('http-enrollment-revoked-officer-old-session-denied',enrollment_revoke)
        def admission_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['officer']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(apost('officer','create_admission',dict(http_adm_payload,request_key='http_adm_revoked_0001')))
        check('http-admission-revoked-officer-old-session-denied',admission_revoke)
        def decision_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['releaser']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('releaser','release_decision',dict(http_decision_payload,request_key='http_decision_revoked_01')))
        check('http-decision-revoked-releaser-old-session-denied',decision_revoke)
        def finalize_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['reviewer2']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('reviewer2','finalize_attempt',dict(http_finalize_payload,request_key='http_finalize_revoked_01')))
        check('http-finalize-revoked-reviewer-old-session-denied',finalize_revoke)
        def review_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['reviewer']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('reviewer','review_attempt',dict(http_review_payload,request_key='http_review_revoked_0001')))
        check('http-review-revoked-reviewer-old-session-denied',review_revoke)
        def score_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['assessor']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('assessor','score_attempt',dict(http_score_payload,request_key='http_score_revoked_0001')))
        check('http-score-revoked-assessor-old-session-denied',score_revoke)
        def deliver_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['invigilator']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('invigilator','seal_attempt',dict(request_key='http_deliver_revoked_001',attempt=httpalloc['attempt'],expected_version=4,reason='Submitted')))
        check('http-deliver-revoked-invigilator-old-session-denied',deliver_revoke)
        def alloc_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['publisher']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('publisher','allocate_attempt',dict(http_alloc_payload,blueprint=cfgx['small_bp'],request_key='http_alloc_revoked_001')))
        check('http-alloc-revoked-publisher-old-session-denied',alloc_revoke)
        def revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['other']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('other','create_draft',dict(payload,request_key='revoked_actor_001',family=family(users['other'],'REVOKED'))))
        check('http-role-revocation-old-session-denied',revoke)
        def cfg_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['publisher2']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(post('publisher2','retire_config',dict(request_key='cfg_revoked_retire_001',config='policy',name=polhttp,expected_version=3)))
        check('http-config-revoked-publisher-old-session-denied',cfg_revoke)
        def teaching_scheduler_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['teaching_scheduler']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(tpost('teaching_scheduler','create_student_group',dict(http_grp_payload,request_key='http_tea_revoked_0001')))
        check('http-teaching-revoked-scheduler-old-session-denied',teaching_scheduler_revoke)
        def attendance_recorder_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['attendance_recorder']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(tpost('attendance_recorder','record_attendance',dict(http_att_payload,request_key='http_tea_a_revoked_001')))
        check('http-teaching-revoked-recorder-old-session-denied',attendance_recorder_revoke)
        def no_side_effects():
            after={dt:frappe.db.count(dt) for dt in before_counts}
            for dt in ('Assessment Result','Sales Invoice','GL Entry','Salary Slip','Employee','Attendance','Timesheet','Additional Salary','Fees'):
                assert after[dt]==before_counts[dt],(dt,before_counts[dt],after[dt])
            assert after['Program Enrollment']>=3 and after['Course Enrollment']>=3
            assert after['Student']>=3 and after['Student Applicant']>=3
            assert after['Student Group']>=3 and after['Course Schedule']>=3
            assert after['Student Attendance']>=5
            return {'academic_finance_payroll_unchanged':True,
                    'native_program_enrollments':after['Program Enrollment'],
                    'native_course_enrollments':after['Course Enrollment'],
                    'native_students':after['Student'],'native_applicants':after['Student Applicant'],
                    'native_student_groups':after['Student Group'],
                    'native_course_schedules':after['Course Schedule'],
                    'native_student_attendance':after['Student Attendance']}
        check('no-academic-finance-payroll-writes',no_side_effects)
        # --- Finance slice (R05/B07 resolved at framework level): native Fees /
        # Sales Invoice / Pricing Rule authorities; rates are Finance-configured
        # synthetic values in this suite, never code constants. Payroll (A09)
        # and academic assessment (B04/B05) remain gated and untouched. ---
        def finance_catalog():
            frappe.set_user('Administrator')
            fin_before={dt:frappe.db.count(dt) for dt in before_counts}
            # This suite skips the setup wizard. Its native Party Type fixtures
            # drive Payment Entry's refund debit/credit reversal; without
            # Customer=Receivable a -600 allocation becomes a second credit.
            seed_native_party_types(frappe)
            if not frappe.db.get_value('Currency','AFN','enabled'):
                frappe.db.set_value('Currency','AFN','enabled',1)
            if not frappe.db.exists('Fiscal Year','2026'):
                frappe.get_doc(dict(doctype='Fiscal Year',year='2026',
                    year_start_date='2026-01-01',year_end_date='2026-12-31')).insert()
            if not frappe.db.exists('Company','TOEFL House'):
                frappe.get_doc(dict(doctype='Company',company_name='TOEFL House',abbr='TH',
                    country='Afghanistan',default_currency='AFN',valuation_method='FIFO',
                    enable_perpetual_inventory=0)).insert()
            comp=frappe.get_doc('Company','TOEFL House')
            assert comp.default_receivable_account and comp.default_income_account and comp.cost_center,(comp.default_receivable_account,comp.default_income_account,comp.cost_center)
            # UOM / Item Group / Customer Group / Territory masters are seeded
            # by the ERPNext setup wizard; recreate the identical records on
            # this wizard-less site (no business meaning, catalog scaffolding).
            if not frappe.db.exists('UOM','Nos'):
                frappe.get_doc(dict(doctype='UOM',uom_name='Nos')).insert()
            if not frappe.db.exists('Item Group','All Item Groups'):
                frappe.get_doc(dict(doctype='Item Group',item_group_name='All Item Groups',
                    is_group=1)).insert()
            if not frappe.db.exists('Item Group','Services'):
                frappe.get_doc(dict(doctype='Item Group',item_group_name='Services',
                    parent_item_group='All Item Groups')).insert()
            if not frappe.db.exists('Customer Group','All Customer Groups'):
                frappe.get_doc(dict(doctype='Customer Group',customer_group_name='All Customer Groups',
                    is_group=1)).insert()
            if not frappe.db.exists('Customer Group','Commercial'):
                frappe.get_doc(dict(doctype='Customer Group',customer_group_name='Commercial',
                    parent_customer_group='All Customer Groups')).insert()
            if not frappe.db.count('Territory'):
                frappe.get_doc(dict(doctype='Territory',territory_name='All Territories',
                    is_group=1)).insert()
            if not frappe.db.exists('Item','SYN-PLACEMENT-FEE'):
                frappe.get_doc(dict(doctype='Item',item_code='SYN-PLACEMENT-FEE',
                    item_name='Synthetic Placement Fee',item_group='Services',
                    stock_uom='Nos',uom='Nos',is_stock_item=0,is_sales_item=1,
                    is_service_item=1)).insert()
            if not frappe.db.exists('Price List','TOEFL House Standard'):
                frappe.get_doc(dict(doctype='Price List',price_list_name='TOEFL House Standard',
                    currency='AFN',selling=1,buying=0,enabled=1)).insert()
            if not frappe.db.exists('Item Price',{'item_code':'SYN-PLACEMENT-FEE','price_list':'TOEFL House Standard'}):
                # Synthetic configured rate; the owner supplies real values.
                frappe.get_doc(dict(doctype='Item Price',item_code='SYN-PLACEMENT-FEE',
                    price_list='TOEFL House Standard',selling=1,currency='AFN',
                    price_list_rate=4000)).insert()
            # Fee Category after_insert auto-creates a sales Item in group
            # 'Fee Component' (education integration); reuse an explicitly
            # created item so no default depends on the setup wizard.
            if not frappe.db.exists('Item Group','Fee Component'):
                frappe.get_doc(dict(doctype='Item Group',item_group_name='Fee Component',
                    parent_item_group='All Item Groups')).insert()
            if not frappe.db.exists('Item','SYN-Tuition'):
                frappe.get_doc(dict(doctype='Item',item_code='SYN-Tuition',
                    item_name='SYN-Tuition',item_group='Fee Component',
                    stock_uom='Nos',uom='Nos',is_stock_item=0,is_sales_item=1,
                    is_service_item=1)).insert()
            if not frappe.db.exists('Fee Category','SYN-Tuition'):
                frappe.get_doc(dict(doctype='Fee Category',category_name='SYN-Tuition')).insert()
            if not frappe.db.exists('Fee Structure',{'program':cat['program'],'academic_year':cat['academic_year']}):
                fs=frappe.get_doc(dict(doctype='Fee Structure',naming_series='EDU-FST-.YYYY.-',
                    program=cat['program'],academic_year=cat['academic_year'],
                    receivable_account=comp.default_receivable_account,
                    income_account=comp.default_income_account,
                    cost_center=comp.cost_center,company='TOEFL House'))
                fs.append('components',{'fees_category':'SYN-Tuition','amount':25000})
                fs.insert()
            fs_name=frappe.db.get_value('Fee Structure',{'program':cat['program'],'academic_year':cat['academic_year']})
            payers={}
            for label in ('one','two'):
                key='SYN Placement Payer '+label.capitalize()
                if not frappe.db.exists('Customer',{'customer_name':key}):
                    frappe.get_doc(dict(doctype='Customer',naming_series='CUST-.YYYY.-',
                        customer_name=key,customer_group='Commercial',
                        territory=frappe.get_all('Territory',limit=1)[0].name)).insert()
                payers[label]=frappe.db.get_value('Customer',{'customer_name':key})
            return {'company':'TOEFL House','price_list':'TOEFL House Standard',
                    'placement_item':'SYN-PLACEMENT-FEE','fee_structure':fs_name,
                    'receivable':comp.default_receivable_account,'payer':payers['one'],
                    'payer_waiver':payers['two'],'before':fin_before}
        fin=check('finance-native-catalog',traced(finance_catalog))
        def owner_fee_type_native():
            from toefl_house import academic as owner_catalog
            label='SYN-Owner-Fee-Type'
            result=as_user('course_owner',lambda:owner_catalog.create_fee_type(
                'owner_fee_type_native_0001',label,'Synthetic Owner native fee item'))
            assert result['item']==label,result
            item=frappe.get_doc('Item',label)
            assert item.item_group=='Fee Component' and not item.is_stock_item and item.is_sales_item,item.name
            assert item.owner==users['course_owner'],item.owner
            replay=as_user('course_owner',lambda:owner_catalog.create_fee_type(
                'owner_fee_type_native_0001',label,'Synthetic Owner native fee item'))
            assert replay==result,(result,replay)
            def raw_item_denied():
                assert not frappe.has_permission('Item',ptype='create')
                assert not frappe.get_doc('Item',label).has_permission('write')
                assert not frappe.get_doc('Item',label).has_permission('read')
            as_user('course_owner',raw_item_denied)
            denied(lambda:as_user('receptionist',lambda:owner_catalog.create_fee_type(
                'owner_fee_type_foreign_001','SYN-Unauthorized-Fee','')))
            denied(lambda:as_user('course_owner',lambda:owner_catalog.create_fee_type(
                'owner_fee_type_collision_1','SYN-PLACEMENT-FEE','')))
            # This qualification runs on a wizard-less native site. Earlier
            # admission/teaching fixtures create an unanchored native Program,
            # not a TH Program Level. Create the Owner's own active level via
            # the real guarded commands rather than indexing an empty table.
            owner_program=as_user('course_owner',lambda:owner_catalog.create_program(
                'owner_fee_program_native_0001','SYN-FEE-OWNED',
                'Synthetic Owner Fee Program','Native accounting acceptance'))
            assert owner_program['code']=='SYN-FEE-OWNED',owner_program
            level=as_user('course_owner',lambda:owner_catalog.create_level(
                'owner_fee_level_native_0001','SYN-FEE-OWNED','SYN-FEE-LVL',
                'Synthetic Fee Level',1,2,'Solar Hijri Month','2026-09-01'))
            assert level['native_program'] and frappe.db.exists('Program',level['native_program']),level
            assert not frappe.db.exists('Fee Structure',{'program':level['native_program'],
                'academic_year':cat['academic_year'],'docstatus':0})
            plan=as_user('course_owner',lambda:owner_catalog.set_level_fee_component(
                'owner_fee_plan_native_0001',level['code'],cat['academic_year'],label,5000,fin['company']))
            saved=frappe.get_doc('Fee Structure',plan['fee_structure'])
            assert len(saved.components)==1 and float(saved.total_amount)==5000,plan
            # Live native commands must refuse invalid Owner money BEFORE
            # updating a saved fee plan. This also exercises the real Frappe
            # guarded command, not only the pure unit validator.
            for index, invalid in enumerate(('nan','inf','-inf')):
                denial=denied(lambda:as_user('course_owner',lambda:owner_catalog.set_level_fee_component(
                    f'owner_fee_bad_amount_{index:04d}',level['code'],
                    cat['academic_year'],label,invalid,fin['company'])))
                assert denial['denied']=='ValidationError',denial
            saved.reload()
            assert len(saved.components)==1 and float(saved.total_amount)==5000,saved.name
            return {'fee_category':result['name'],'native_item':result['item'],
                    'raw_item_permissions':False,'idempotent_replay':True,
                    'first_fee_structure':saved.name,'total':saved.total_amount}
        check('owner-native-fee-type-without-item-roles',traced(owner_fee_type_native))
        def isolation_evidence():
            # S3: record the effective transaction isolation the first-writer
            # races run under. Every money path uses anchor locks + locking
            # re-reads, which are correct on every level; this check exists so
            # the assumption is evidence, not folklore. (Runner connection;
            # workers share the server default and the same Frappe stack.)
            frappe.set_user('Administrator')
            session_level=frappe.db.sql('SELECT @@SESSION.transaction_isolation')[0][0]
            global_level=frappe.db.sql('SELECT @@GLOBAL.transaction_isolation')[0][0]
            version=frappe.db.sql('SELECT VERSION()')[0][0]
            assert session_level in ('REPEATABLE-READ','READ-COMMITTED',
                                     'READ-UNCOMMITTED','SERIALIZABLE'),session_level
            frappe.db.commit()
            return {'session_isolation':session_level,'global_isolation':global_level,
                    'server_version':version}
        check('finance-isolation-evidence',traced(isolation_evidence))
        def case_of(label):
            # Cases are autonamed; the request key is only the receipt identity.
            return frappe.db.get_value(api.CASE,{'subject':users[label]},'name')
        CASE9=case_of('candidate9')
        check('finance-billing-unconfigured-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_tuition_fees('fin_nopolicy_0000001',second['program_enrollment'],fin['fee_structure'],'2026-09-01','2026-09-30'))))
        def billing_fixture():
            # S11 (OD-NEW-03/OD-NEW-04): the billing policy fixture. No
            # policy exists before this point (proven by the check
            # above); the fixture opens bounded billing for every
            # journey below. Bounds and timing are fixture
            # configuration, not approved operational policy.
            frappe.set_user('Administrator')
            pol=as_user('course_owner',lambda:billp.create_billing_policy(
                'fin_billpol_create01','SYN-BILLING','SYN billing rule'))
            assert pol['version_count']==0,pol
            v1=as_user('course_owner',lambda:billp.set_billing_policy_version(
                'fin_billpol_versn001','SYN-BILLING','2026-01-01',
                'SYN fixture opens bounded billing',90,30,'any'))
            assert v1['governing_max_backdate_days']==90 and v1['governing_max_future_days']==30,v1
            assert v1['governing_placement_fee_timing']=='any',v1
            frappe.db.commit()
            return {'policy':pol['name']}
        check('finance-billing-fixture',traced(billing_fixture))

        # Installment schedules split one configured Fee Structure price into
        # owner-authorized native Fees rows. A policy version that never
        # mentioned installments leaves them OFF, and this runs while the
        # second enrollment is still unbilled, so the refusal below is the
        # installment rule itself and not a duplicate-billing guard.
        # Exercise the intended authorization guard, not an unrelated rolling
        # posting-date limit. Use the same current synthetic posting date as
        # the positive tuition journey; fixed historical dates age out.
        def installments_off_by_default():
            from toefl_house.finance import installments as fin_inst
            return denied_because(
                lambda:as_user('finance_officer',
                    lambda:fin_inst.issue_tuition_installment_plan(
                        'fin_inst_off_0000001',second['program_enrollment'],
                        fin['fee_structure'],tf_post,frappe.utils.add_days(tf_post,30),3)),
                'Installments are not authorized')
        check('finance-installments-off-by-default-denied',installments_off_by_default)
        def installments_wrong_role():
            from toefl_house.finance import installments as fin_inst
            return denied(lambda:as_user('enrollment_officer',
                lambda:fin_inst.issue_tuition_installment_plan(
                    'fin_inst_role_000001',second['program_enrollment'],
                    fin['fee_structure'],tf_post,frappe.utils.add_days(tf_post,30),3)))
        check('finance-installments-wrong-role-denied',installments_wrong_role)
        def installments_settle_nothing():
            # The refused split wrote nothing: one submitted Fees per
            # enrollment is still the whole native billing record.
            assert frappe.db.count('Fees',{'program_enrollment':second['program_enrollment'],
                                           'docstatus':('!=',2)})==0
            return {'fees_for_unbilled_enrollment':0}
        check('finance-installments-refusal-writes-nothing',installments_settle_nothing)
        check('finance-tuition-unknown-enrollment-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_tuition_fees('fin_bad_pe_0000000001','NO-SUCH-PE',fin['fee_structure'],'2026-09-01','2026-09-30'))))
        check('finance-tuition-bad-window-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_tuition_fees('fin_bad_window_00001',second['program_enrollment'],fin['fee_structure'],'2026-09-30','2026-09-01'))))
        def wrong_year_structure():
            frappe.set_user('Administrator')
            if not frappe.db.exists('Academic Year','SYN-AY-2027'):
                frappe.get_doc(dict(doctype='Academic Year',academic_year_name='SYN-AY-2027',
                    year_start_date='2027-01-01',year_end_date='2027-12-31')).insert()
            fs2=frappe.get_doc(dict(doctype='Fee Structure',naming_series='EDU-FST-.YYYY.-',
                program=cat['program'],academic_year='SYN-AY-2027',
                receivable_account=fin['receivable'],
                income_account=frappe.db.get_value('Company','TOEFL House','default_income_account'),
                cost_center=frappe.db.get_value('Company','TOEFL House','cost_center'),
                company='TOEFL House'))
            fs2.append('components',{'fees_category':'SYN-Tuition','amount':25000})
            fs2.insert()
            return denied_because(lambda:as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'fin_wrongyear_00001',second['program_enrollment'],fs2.name,tf_post,tf_due)),
                'Fee structure does not match the enrollment program/year')
        check('finance-tuition-outside-year-structure-denied',wrong_year_structure)
        check('finance-tuition-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:fin_m.issue_tuition_fees('fin_out_tuition_00001',second['program_enrollment'],fin['fee_structure'],'2026-09-01','2026-09-30'))))
        check('finance-tuition-enrollment-officer-denied',lambda:denied(lambda:as_user('enrollment_officer',lambda:fin_m.issue_tuition_fees('fin_enr_tuition_00001',second['program_enrollment'],fin['fee_structure'],'2026-09-01','2026-09-30'))))
        check('finance-tuition-scheduler-denied',lambda:denied(lambda:as_user('teaching_scheduler',lambda:fin_m.issue_tuition_fees('fin_sch_tuition_00001',second['program_enrollment'],fin['fee_structure'],'2026-09-01','2026-09-30'))))
        def tuition_positive():
            value=as_user('finance_officer',lambda:fin_m.issue_tuition_fees('fin_tuition_a_000001',second['program_enrollment'],fin['fee_structure'],tf_post,tf_due))
            assert value['grand_total']==25000.0 and value['outstanding_amount']==25000.0 and value['currency']=='AFN',value
            row=frappe.db.get_value('Fees',value['fees'],['docstatus','program_enrollment','fee_structure'],as_dict=True)
            assert row.docstatus==1 and row.program_enrollment==second['program_enrollment'] and row.fee_structure==fin['fee_structure'],(row,value)
            assert frappe.db.count('GL Entry',{'voucher_no':value['fees'],'voucher_type':'Fees'})>0,value
            return value
        fees1=check('finance-tuition-happy-path',traced(tuition_positive))
        def tuition_replay():
            count=frappe.db.count(api.AUDIT);fees_count=frappe.db.count('Fees')
            value=as_user('finance_officer',lambda:fin_m.issue_tuition_fees('fin_tuition_a_000001',second['program_enrollment'],fin['fee_structure'],tf_post,tf_due))
            assert value==fees1 and frappe.db.count(api.AUDIT)==count and frappe.db.count('Fees')==fees_count
            return {'same_result':True,'no_new_fees':True}
        check('finance-tuition-idempotent-replay',tuition_replay)
        check('finance-tuition-duplicate-denied',lambda:denied_because(lambda:as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
            'fin_tuition_dup_00001',second['program_enrollment'],fin['fee_structure'],tf_post,tf_due)),
            'Tuition is already billed for this enrollment'))
        def tuition_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Fees',naming_series='EDU-FEE-.YYYY.-',
                student=second['student'],program_enrollment=second['program_enrollment'],
                company='TOEFL House',posting_date='2026-09-01',due_date='2026-09-30',
                fee_structure=fin['fee_structure'],receivable_account=fin['receivable'],
                components=[dict(fees_category='SYN-Tuition',amount=1)])).insert(ignore_permissions=True))
        check('finance-tuition-direct-write-denied',tuition_direct_denied)
        def tuition_rollback_proof():
            frappe.set_user(users['finance_officer']);frappe.db.savepoint('fin_atomic')
            old={dt:frappe.db.count(dt) for dt in ('Fees','GL Entry',api.OP,api.AUDIT)}
            original=frappe.get_doc
            def injected(*args,**kwargs):
                if args and isinstance(args[0],dict) and args[0].get('doctype')==api.AUDIT:
                    raise RuntimeError('synthetic finance audit failure')
                return original(*args,**kwargs)
            try:
                with patch.object(frappe,'get_doc',side_effect=injected):
                    fin_m.issue_tuition_fees('fin_tuition_atomic_01',enrolled['program_enrollment'],fin['fee_structure'],tf_post,tf_due)
            except RuntimeError:frappe.db.rollback(save_point='fin_atomic')
            else:raise AssertionError('Failure injection did not execute')
            assert {dt:frappe.db.count(dt) for dt in old}==old
            return {'real_database_rollback':True,'injected_boundary':'finance audit'}
        check('finance-tuition-atomic-rollback',tuition_rollback_proof)
        check('finance-placement-unknown-case-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_bad_case_00000001','NO-SUCH-CASE',fin['payer'],pf_post,pf_due))))
        check('finance-placement-unknown-customer-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_bad_cust_0000001',CASE9,'NO-SUCH-CUSTOMER',pf_post,pf_due))))
        check('finance-placement-outsider-denied',lambda:denied(lambda:as_user('outsider',lambda:fin_m.issue_placement_fee('fin_out_place_0000001',CASE9,fin['payer'],pf_post,pf_due))))
        def zero_rate_not_billable():
            # Owner policy: free-vs-charged is configuration, never code.
            frappe.set_user('Administrator')
            frappe.db.set_value('Item Price',{'item_code':'SYN-PLACEMENT-FEE','price_list':'TOEFL House Standard'},'price_list_rate',0)
            return denied(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_place_zero_000001',CASE9,fin['payer'],pf_post,pf_due)))
        check('finance-placement-zero-rate-not-billable',zero_rate_not_billable)
        def placement_positive():
            frappe.set_user('Administrator')
            frappe.db.set_value('Item Price',{'item_code':'SYN-PLACEMENT-FEE','price_list':'TOEFL House Standard'},'price_list_rate',4000)
            value=as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_place_a_00000001',CASE9,fin['payer'],pf_post,pf_due))
            assert value['configured_rate']==4000.0 and value['grand_total']==4000.0 and value['currency']=='AFN',value
            row=frappe.db.get_value('Sales Invoice',value['sales_invoice'],['docstatus','customer','th_placement_case','company'],as_dict=True)
            assert row.docstatus==1 and row.customer==fin['payer'] and row.th_placement_case==CASE9 and row.company=='TOEFL House',(row,value)
            assert frappe.db.count('GL Entry',{'voucher_no':value['sales_invoice'],'voucher_type':'Sales Invoice'})>0
            return value
        inv1=check('finance-placement-happy-path',traced(placement_positive))
        def placement_replay():
            count=frappe.db.count(api.AUDIT);si_count=frappe.db.count('Sales Invoice')
            value=as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_place_a_00000001',CASE9,fin['payer'],pf_post,pf_due))
            assert value==inv1 and frappe.db.count(api.AUDIT)==count and frappe.db.count('Sales Invoice')==si_count
            return {'same_result':True,'no_new_invoice':True}
        check('finance-placement-idempotent-replay',placement_replay)
        check('finance-placement-duplicate-denied',lambda:denied(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_place_dup_000001',CASE9,fin['payer'],pf_post,pf_due))))
        def placement_direct_denied():
            frappe.set_user('Administrator')
            return denied(lambda:frappe.get_doc(dict(doctype='Sales Invoice',customer=fin['payer'],
                company='TOEFL House',posting_date=pf_post,due_date=pf_due,
                th_placement_case=CASE9,
                items=[dict(item_code='SYN-PLACEMENT-FEE',qty=1)])).insert(ignore_permissions=True))
        check('finance-placement-direct-write-denied',placement_direct_denied)
        def waiver_flow():
            # Waivers are native Pricing Rules configured by Finance, applied
            # natively by the invoice; no waiver logic exists in owned code.
            frappe.set_user('Administrator')
            rule=frappe.get_doc(dict(doctype='Pricing Rule',title='SYN Placement Waiver',
                apply_on='Item Code',items=[dict(item_code='SYN-PLACEMENT-FEE')],
                rate_or_discount='Discount Percentage',discount_percentage=100,
                apply_discount_on='Grand Total',
                price_or_product_discount='Price',selling=1,
                applicable_for='Customer',customer=fin['payer_waiver'],
                company='TOEFL House')).insert()
            value=as_user('finance_officer',lambda:fin_m.issue_placement_fee('fin_place_waiver_01',case_of('candidate6'),fin['payer_waiver'],pf_post,pf_due))
            line_disc=frappe.db.get_value('Sales Invoice Item',{'parent':value['sales_invoice']},'discount_amount')
            assert value['configured_rate']==4000.0 and float(line_disc)==4000.0,(value,line_disc)
            assert value['net_total']==0.0 and value['grand_total']==0.0,value
            return {'pricing_rule':rule.name,'waived_grand_total':value['grand_total'],
                    'line_discount':float(line_disc),'sales_invoice':value['sales_invoice']}
        waiver=check('finance-placement-native-pricing-rule-waiver',traced(waiver_flow))
        def fin_reads():
            # Containment lives in the absolute guards (direct writes denied
            # even for Administrator), not in read-role scarcity: the Finance
            # Officer carries the native Accounts User role (the native
            # finance-staff role) and the receipt/audit ledger stays
            # auditor-only. Native ERPNext grants Sales Invoice read to every
            # staff account ('All' row) - native behavior, unchanged here.
            frappe.set_user(users['finance_officer'])
            for dt in (api.OP,api.AUDIT):
                try:listed=frappe.get_list(dt)
                except frappe.PermissionError:listed=[]
                assert not listed,(dt,'receipt ledger is auditor-only')
            frappe.set_user(users['finance_auditor'])
            assert frappe.get_list(api.OP) and frappe.get_list(api.AUDIT)
            try:listed=frappe.get_list('Fees')
            except frappe.PermissionError:listed=[]
            assert not listed,'auditor reads receipts only'
            return {'receipt_ledger_auditor_only':True,'auditor_no_fees':True}
        check('finance-role-and-list-parity',fin_reads)
        def fpost(label,method,payload):return sessions[label].post(base+'/api/method/toefl_house.finance.'+method,json=payload,timeout=40)
        http_fin_payload=dict(request_key='http_fin_tuition_00001',program_enrollment=enrolled['program_enrollment'],fee_structure=fin['fee_structure'],posting_date=tf_post,due_date=tf_due)
        http_tuition_winner={'key':None}
        def http_tuition():
            # First-writer-wins: two distinct keys against the same unbilled
            # enrollment. Without the enrollment row lock both can pass the
            # exists() check and post two Fees documents.
            keys=('http_fin_race_a_00001','http_fin_race_b_00001')
            def request(key):
                s=requests.Session();s.headers.update(sessions['finance_officer'].headers);s.cookies.update(sessions['finance_officer'].cookies)
                return key,s.post(base+'/api/method/toefl_house.finance.issue_tuition_fees',json=dict(http_fin_payload,request_key=key),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,keys))
            winners=[(k,r) for k,r in rs if r.status_code==200]
            losers=[(k,r) for k,r in rs if r.status_code!=200]
            assert len(winners)==1 and len(losers)==1,({'winners':[(k,r.status_code) for k,r in winners],'losers':[(k,r.status_code,r.json().get('exc_type')) for k,r in losers]})
            http_tuition_winner['key']=winners[0][0]
            value=winners[0][1].json()['message']
            assert value['grand_total']==25000.0 and value['currency']=='AFN',value
            assert frappe.db.count('Fees',{'program_enrollment':enrolled['program_enrollment'],'docstatus':('!=',2)})==1
            return value
        httpfees=check('http-finance-concurrent-tuition-first-writer',http_tuition)
        check('http-finance-guest-denied',lambda:http_denied(requests.post(base+'/api/method/toefl_house.finance.issue_tuition_fees',headers={'Host':'placement-test.localhost'},json=http_fin_payload,timeout=30)))
        def http_fin_csrf():
            s=sessions['finance_officer'];token=s.headers.pop('X-Frappe-CSRF-Token')
            try:return http_denied(s.post(base+'/api/method/toefl_house.finance.issue_tuition_fees',json=dict(http_fin_payload,request_key='http_fin_csrf_0000001'),timeout=30),csrf=True)
            finally:s.headers['X-Frappe-CSRF-Token']=token
        check('http-finance-csrf-negative-with-positive-control',http_fin_csrf)
        check('http-finance-wrong-role-denied',lambda:http_denied(fpost('enrollment_officer','issue_tuition_fees',dict(http_fin_payload,request_key='http_fin_role_0000001'))))
        check('http-finance-get-cannot-mutate',lambda:http_denied(sessions['finance_officer'].get(base+'/api/method/toefl_house.finance.issue_tuition_fees',params={'request_key':'http_fin_get_0000001'},timeout=30)))
        def http_tuition_replay():
            r=fpost('finance_officer','issue_tuition_fees',dict(http_fin_payload,request_key=http_tuition_winner['key']))
            assert r.status_code==200 and r.json()['message']==httpfees
            assert frappe.db.count('Fees',{'program_enrollment':enrolled['program_enrollment'],'docstatus':('!=',2)})==1
            return {'same_result':True,'no_new_fees':True,'replayed_key':http_tuition_winner['key']}
        check('http-finance-tuition-idempotent-replay',http_tuition_replay)
        http_place_winner={'key':None}
        def http_placement():
            case=case_of('candidate7')
            # case_of is a SELECT: under REPEATABLE READ it opens a snapshot.
            # Commit before the HTTP race so the count below sees the worker's
            # invoice (run 35436385496 failed here with a bare AssertionError
            # after tuition first-writer-wins had already passed).
            frappe.db.commit()
            keys=('http_fin_prace_a_00001','http_fin_prace_b_00001')
            def request(key):
                s=requests.Session();s.headers.update(sessions['finance_officer'].headers);s.cookies.update(sessions['finance_officer'].cookies)
                return key,s.post(base+'/api/method/toefl_house.finance.issue_placement_fee',json=dict(request_key=key,case=case,customer=fin['payer'],posting_date=pf_post,due_date=pf_due_http),timeout=40)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rs=list(pool.map(request,keys))
            def _exc(r):
                try:return r.json().get('exc_type')
                except Exception:return r.text[:80]
            winners=[(k,r) for k,r in rs if r.status_code==200]
            losers=[(k,r) for k,r in rs if r.status_code!=200]
            assert len(winners)==1 and len(losers)==1,({'winners':[(k,r.status_code) for k,r in winners],'losers':[(k,r.status_code,_exc(r)) for k,r in losers]})
            http_place_winner['key']=winners[0][0]
            value=winners[0][1].json()['message']
            assert value['grand_total']==4000.0 and value['currency']=='AFN',value
            billed=frappe.db.count('Sales Invoice',{'th_placement_case':case,'docstatus':('!=',2)})
            assert billed==1,('expected one placement invoice after first-writer-wins',billed,case)
            return value
        httpinv=check('http-finance-concurrent-placement-first-writer',http_placement)
        def finance_officer_revoke():
            frappe.set_user('Administrator');u=frappe.get_doc('User',users['finance_officer']);u.roles=[];u.save();frappe.db.commit();frappe.clear_cache(user=u.name)
            return http_denied(fpost('finance_officer','issue_tuition_fees',dict(http_fin_payload,request_key='http_fin_revoked_00001')))
        check('http-finance-revoked-officer-old-session-denied',finance_officer_revoke)
        def finance_containment():
            after={dt:frappe.db.count(dt) for dt in before_counts}
            fb=fin['before']
            for dt in ('Assessment Result','Salary Slip','Employee','Attendance','Timesheet','Additional Salary',
                       'Student','Student Applicant','Program Enrollment','Course Enrollment',
                       'Student Group','Course Schedule','Student Attendance'):
                assert after[dt]==fb[dt],(dt,fb[dt],after[dt])
            assert after['Fees']==fb['Fees']+2,(fb['Fees'],after['Fees'])
            assert after['Sales Invoice']==fb['Sales Invoice']+3,(fb['Sales Invoice'],after['Sales Invoice'])
            assert after['GL Entry']>fb['GL Entry']
            vouchers={r.voucher_type for r in frappe.db.sql("select distinct voucher_type from `tabGL Entry`",as_dict=True)}
            assert vouchers<={'Fees','Sales Invoice'},vouchers
            return {'fees_billed':after['Fees'],'placement_invoices':after['Sales Invoice'],
                    'gl_voucher_types':sorted(vouchers),'academic_and_payroll_untouched':True}
        check('finance-write-containment',finance_containment)
        # Book shop: real native stock, Sales Invoice, GL and customer records.
        # This separate synthetic section runs only AFTER the earlier billing
        # fixture containment counts. It does not touch Owner customer data.
        def book_catalog():
            frappe.set_user('Administrator')
            if not frappe.db.exists('Item Group','Books'):
                frappe.get_doc(dict(doctype='Item Group',item_group_name='Books',
                    parent_item_group='All Item Groups')).insert()
            code='SYN-BOOK-STOCK'
            if not frappe.db.exists('Item',code):
                frappe.get_doc(dict(doctype='Item',item_code=code,
                    item_name='SYN Textbook',item_group='Books',
                    stock_uom='Nos',is_stock_item=1,is_sales_item=1,
                    is_purchase_item=1)).insert()
            # The cashier never types a book price: the configured native
            # selling Item Price is the only rate a book sale may bill.
            if not frappe.db.exists('Item Price',{'item_code':code,
                    'price_list':fin['price_list']}):
                frappe.get_doc(dict(doctype='Item Price',item_code=code,
                    price_list=fin['price_list'],selling=1,
                    currency=frappe.db.get_value('Price List',
                        fin['price_list'],'currency'),
                    price_list_rate=300)).insert()
            wh=frappe.db.get_value('Warehouse',{'warehouse_name':'SYN Book Shop',
                'company':fin['company']},'name')
            if not wh:
                wh=frappe.get_doc(dict(doctype='Warehouse',
                    warehouse_name='SYN Book Shop',company=fin['company'])).insert().name
            # The hosted synthetic site intentionally skips ERPNext's Setup
            # Wizard, which normally seeds standard Stock Entry Type masters.
            # Seed the native type, not a bypass of stock validation.
            if not frappe.db.exists('Stock Entry Type','Material Receipt'):
                frappe.get_doc(dict(doctype='Stock Entry Type',
                    name='Material Receipt',purpose='Material Receipt',
                    is_standard=1)).insert()
            entry=frappe.get_doc(dict(doctype='Stock Entry',
                stock_entry_type='Material Receipt',purpose='Material Receipt',
                company=fin['company'],
                items=[dict(item_code=code,qty=12,t_warehouse=wh,basic_rate=175)]))
            entry.insert()
            entry.submit()
            qty=frappe.db.get_value('Bin',{'item_code':code,'warehouse':wh},'actual_qty')
            assert float(qty)>=12,(qty,wh)
            return dict(item=code,warehouse=wh,before_qty=float(qty),
                        stock_receipt=entry.name)
        books=check('book-native-stock-catalog-and-receipt',traced(book_catalog))
        cash_account = frappe.db.get_value('Account',
            {'company': fin['company'], 'account_type': 'Cash', 'is_group': 0}, 'name')
        assert cash_account, 'Synthetic company must have a native cash account'
        book_context = {'user': users['book_seller'], 'company': fin['company'], 'customer': fin['payer'],
                        'currency': frappe.db.get_value('Company', fin['company'], 'default_currency'),
                        'item': books['item'], 'warehouse': books['warehouse'],
                        'amount': 600.0, 'quantity': 2.0, 'unit_price': 300.0, 'unit_cost': 175.0,
                        'accounts': {'cash': cash_account, 'receivable': fin['receivable'],
                                     'income': frappe.db.get_value('Company', fin['company'], 'default_income_account')}}
        book_documents, book_stages = {}, {}
        def book_doc(item_code='SYN-BOOK-STOCK',customer=None,qty=2):
            # The isolated site skips ERPNext Setup Wizard, so the global
            # defaults may still specify INR. Select the *configured* selling
            # Price List currency rather than inheriting that unrelated
            # global default; the company's receivable account is in AFN.
            currency=frappe.db.get_value('Price List',fin['price_list'],'currency')
            company_currency=frappe.db.get_value('Company',fin['company'],'default_currency')
            assert currency and currency==company_currency,(currency,company_currency)
            return frappe.get_doc(dict(doctype='Sales Invoice',
                customer=customer or fin['payer'],company=fin['company'],
                posting_date=pf_post,due_date=pf_due,
                currency=currency,conversion_rate=1,
                update_stock=1,is_pos=0,selling_price_list=fin['price_list'],
                items=[dict(item_code=item_code,qty=qty,
                    rate=300,warehouse=books['warehouse'])]))
        def unauthorized_book():
            doc=book_doc()
            return denied(lambda:as_user('book_unauthorized',
                lambda:doc.insert(ignore_permissions=True)))
        check('book-native-unauthorized-role-denied',unauthorized_book)
        def mixed_book():
            doc=book_doc()
            doc.append('items',dict(item_code=fin['placement_item'],qty=1,
                rate=4000,warehouse=books['warehouse']))
            return denied(lambda:as_user('book_seller',
                lambda:doc.insert(ignore_permissions=True)))
        check('book-native-mixed-service-invoice-denied',mixed_book)
        def book_without_stock():
            doc=book_doc()
            doc.update_stock=0
            return denied(lambda:as_user('book_seller',
                lambda:doc.insert(ignore_permissions=True)))
        check('book-native-no-stock-update-denied',book_without_stock)
        def book_price_abuse():
            # A hand-typed document discount on a priced book, and a
            # hand-typed rate on a book with no configured selling price:
            # both reprice away from native Item Price authority.
            frappe.set_user('Administrator')
            unpriced='SYN-BOOK-NOPRICE'
            if not frappe.db.exists('Item',unpriced):
                frappe.get_doc(dict(doctype='Item',item_code=unpriced,
                    item_name='SYN Unpriced Textbook',item_group='Books',
                    stock_uom='Nos',is_stock_item=1,is_sales_item=1,
                    is_purchase_item=1)).insert()
            if not frappe.db.exists('Bin',{'item_code':unpriced,
                    'warehouse':books['warehouse']}):
                entry=frappe.get_doc(dict(doctype='Stock Entry',
                    stock_entry_type='Material Receipt',
                    purpose='Material Receipt',company=fin['company'],
                    items=[dict(item_code=unpriced,qty=3,
                        t_warehouse=books['warehouse'],basic_rate=175)]))
                entry.insert();entry.submit()
            discount_doc=book_doc()
            discount_doc.apply_discount_on='Grand Total'
            discount_doc.discount_amount=60
            unpriced_doc=book_doc(item_code=unpriced,qty=1)
            return {
                'manual_discount':denied(lambda:as_user('book_seller',
                    lambda:discount_doc.insert(ignore_permissions=True))),
                'unconfigured_price':denied(lambda:as_user('book_seller',
                    lambda:unpriced_doc.insert(ignore_permissions=True))),
            }
        check('book-native-unconfigured-price-denied',book_price_abuse)
        def book_oversell():
            doc=book_doc(qty=999)
            return denied(lambda:as_user('book_seller',
                lambda:doc.insert(ignore_permissions=True)))
        check('book-native-oversell-beyond-bin-denied',book_oversell)
        def book_sale_positive():
            book_stages['baseline'] = native_book_state(frappe, book_context)
            doc=book_doc()
            as_user('book_seller',lambda:doc.insert())
            as_user('book_seller',lambda:doc.submit())
            assert int(doc.docstatus)==1 and float(doc.grand_total)>0
            qty=frappe.db.get_value('Bin',{'item_code':books['item'],
                'warehouse':books['warehouse']},'actual_qty')
            assert abs(float(qty)-(books['before_qty']-2))<0.001,(qty,books)
            assert frappe.db.count('Stock Ledger Entry',
                {'voucher_type':'Sales Invoice','voucher_no':doc.name})>0
            assert frappe.db.count('GL Entry',
                {'voucher_type':'Sales Invoice','voucher_no':doc.name})>0
            book_documents['sale'] = doc.name
            book_stages['sale'] = native_book_state(frappe, book_context)
            return dict(invoice=doc.name,before_qty=books['before_qty'],
                after_qty=float(qty),amount=float(doc.grand_total))
        book_sale=check('book-native-sale-posts-invoice-stock-and-ledger',traced(book_sale_positive))
        def book_payment():
            # Native Payment Entry is the receivable settlement authority. No
            # parallel cash ledger or test-only bypass of native permissions.
            from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
            frappe.set_user('Administrator')
            cash=frappe.db.get_value('Account',
                {'company':fin['company'],'account_type':'Cash','is_group':0},'name')
            assert cash,'Synthetic company must have a real native cash account'
            def post():
                doc=get_payment_entry('Sales Invoice',book_sale['invoice'],
                    bank_account=cash)
                assert doc.payment_type=='Receive',doc.payment_type
                doc.insert()
                doc.submit()
                return doc.name
            name=as_user('book_seller',post)
            book_documents['payment'] = name
            book_stages['payment'] = native_book_state(frappe, book_context)
            outstanding=frappe.db.get_value('Sales Invoice',book_sale['invoice'],
                'outstanding_amount')
            assert abs(float(outstanding or 0))<0.01,outstanding
            assert frappe.db.count('GL Entry',
                {'voucher_type':'Payment Entry','voucher_no':name})>0
            return {'payment_entry':name,'invoice_paid':True,
                    'native_cash_account':cash}
        check('book-native-payment-settles-invoice',traced(book_payment))
        def book_return():
            # ERPNext generates the return with negative quantities and the
            # original source reference; stock and accounting must reverse.
            from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
            frappe.set_user('Administrator')
            before=frappe.db.get_value('Bin',{'item_code':books['item'],
                'warehouse':books['warehouse']},'actual_qty')
            def post():
                doc=make_sales_return(book_sale['invoice'])
                assert int(doc.is_return)==1 and doc.return_against==book_sale['invoice']
                assert int(doc.update_stock)==1
                assert all(float(row.qty)<0 for row in doc.items)
                # Keep the paid sale settled and expose the credit note's own
                # credit balance for a native cash refund against that note.
                doc.update_outstanding_for_self = 1
                doc.insert()
                doc.submit()
                return doc.name
            name=as_user('book_seller',post)
            after=frappe.db.get_value('Bin',{'item_code':books['item'],
                'warehouse':books['warehouse']},'actual_qty')
            assert abs(float(after)-(float(before)+2))<0.001,(before,after)
            assert frappe.db.count('Stock Ledger Entry',
                {'voucher_type':'Sales Invoice','voucher_no':name})>0
            assert frappe.db.count('GL Entry',
                {'voucher_type':'Sales Invoice','voucher_no':name})>0
            book_documents['return'] = name
            book_stages['return'] = native_book_state(frappe, book_context)
            return {'credit_note':name,'restocked_qty':2,
                    'stock_restored':True,'gl_entries_present':True}
        check('book-native-return-restocks-and-credits',traced(book_return))
        def book_refund_reconciliation():
            from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
            credit = frappe.get_doc('Sales Invoice', book_documents['return'])
            assert abs(float(credit.outstanding_amount) + book_context['amount']) < 0.005, credit.outstanding_amount
            def post():
                refund = get_payment_entry('Sales Invoice', credit.name, bank_account=cash_account)
                # Keep safe builder diagnostics in the synthetic CI trace. A bad
                # native reference can otherwise surface only as an opaque GL
                # imbalance at submit time.
                assert refund.payment_type == 'Pay' and refund.paid_from == cash_account, {
                    'payment_type': refund.payment_type, 'paid_from': refund.paid_from,
                    'paid_to': refund.paid_to, 'paid_amount': refund.paid_amount,
                    'received_amount': refund.received_amount,
                    'references': [dict(reference_doctype=row.reference_doctype,
                        reference_name=row.reference_name, total_amount=row.total_amount,
                        outstanding_amount=row.outstanding_amount,
                        allocated_amount=row.allocated_amount) for row in refund.references],
                    'return': {'grand_total': credit.grand_total,
                        'outstanding_amount': credit.outstanding_amount,
                        'update_outstanding_for_self': credit.get('update_outstanding_for_self')},
                }
                refund.insert()
                try:
                    refund.submit()
                except Exception as exc:
                    raise AssertionError({
                        'submit_error': type(exc).__name__,
                        'payment_type': refund.payment_type,
                        'paid_from': refund.paid_from, 'paid_to': refund.paid_to,
                        'paid_amount': refund.paid_amount,
                        'received_amount': refund.received_amount,
                        'base_paid_amount': refund.base_paid_amount,
                        'base_received_amount': refund.base_received_amount,
                        'difference_amount': refund.difference_amount,
                        'references': [dict(reference_doctype=row.reference_doctype,
                            reference_name=row.reference_name, total_amount=row.total_amount,
                            outstanding_amount=row.outstanding_amount,
                            allocated_amount=row.allocated_amount) for row in refund.references],
                        'return': {'grand_total': credit.grand_total,
                            'outstanding_amount': credit.outstanding_amount,
                            'update_outstanding_for_self': credit.get('update_outstanding_for_self')},
                    }) from exc
                return refund.name
            book_documents['refund'] = as_user('book_seller', post)
            book_stages['refund'] = native_book_state(frappe, book_context)
            return collect_book_reconciliation(frappe, book_context, book_documents, book_stages)
        check('book-native-return-cash-refund-reconciliation', traced(book_refund_reconciliation))
        def book_for_converted_student():
            customer=frappe.db.get_value('Student',second['student'],'customer')
            assert customer,'Converted student has no linked native customer'
            doc=book_doc(customer=customer,qty=1)
            as_user('book_seller',lambda:doc.insert())
            as_user('book_seller',lambda:doc.submit())
            assert int(doc.docstatus)==1
            return dict(invoice=doc.name,buyer='converted-student',
                stock_book_purchase=True)
        check('book-native-converted-student-can-buy-only-books',traced(book_for_converted_student))
        def placement_item_denied():
            doc=book_doc(item_code=fin['placement_item'])
            return denied(lambda:as_user('book_seller',
                lambda:doc.insert(ignore_permissions=True)))
        check('book-native-placement-item-still-denied',placement_item_denied)
        def book_http_commerce():
            with login('book_seller') as cashier, login('outsider') as unrelated:
                role_page_identity(cashier, base, users['book_seller'])
                role_page_identity(unrelated, base, users['outsider'])
                return native_book_http_cycle(frappe, cashier, unrelated, base, book_context, book_doc().as_dict())
        check('book-http-cashier-sale-payment-return-refund', traced(book_http_commerce))
        def book_return_abuse():
            # Restocking into a warehouse that never sold the book diverts
            # branch stock; crediting one returned book at the two-book
            # rate extracts the whole sale value for half the books.
            from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
            frappe.set_user('Administrator')
            annex=frappe.db.get_value('Warehouse',
                {'warehouse_name':'SYN Book Annex','company':fin['company']},'name')
            if not annex:
                annex=frappe.get_doc(dict(doctype='Warehouse',
                    warehouse_name='SYN Book Annex',
                    company=fin['company'])).insert().name
            sale=book_doc()
            as_user('book_seller',lambda:sale.insert())
            as_user('book_seller',lambda:sale.submit())
            frappe.set_user('Administrator')
            diverted=make_sales_return(sale.name)
            diverted.items[0].warehouse=annex
            inflated=make_sales_return(sale.name)
            inflated.items[0].qty=-1
            inflated.items[0].rate=600
            return {
                'sale':sale.name,
                'diverted_warehouse':denied(lambda:as_user('book_seller',
                    lambda:diverted.insert(ignore_permissions=True))),
                'inflated_rate':denied(lambda:as_user('book_seller',
                    lambda:inflated.insert(ignore_permissions=True))),
            }
        check('book-native-return-warehouse-and-rate-abuse-denied',traced(book_return_abuse))
        def book_return_cancel():
            # The authorized reversal of a submitted full return must not
            # be read as a second return stacked on top of itself.
            from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
            frappe.set_user('Administrator')
            seller=frappe.get_doc('User',users['book_seller'])
            seller.add_roles('Accounts Manager')
            frappe.db.commit();frappe.clear_cache(user=seller.name)
            sale=book_doc()
            as_user('book_seller',lambda:sale.insert())
            as_user('book_seller',lambda:sale.submit())
            after_sale=frappe.db.get_value('Bin',
                {'item_code':books['item'],'warehouse':books['warehouse']},
                'actual_qty')
            def post():
                doc=make_sales_return(sale.name)
                doc.insert();doc.submit()
                return doc
            credit=as_user('book_seller',post)
            as_user('book_seller',lambda:credit.cancel())
            frappe.set_user('Administrator')
            assert int(frappe.db.get_value(
                'Sales Invoice',credit.name,'docstatus'))==2
            after_cancel=frappe.db.get_value('Bin',
                {'item_code':books['item'],'warehouse':books['warehouse']},
                'actual_qty')
            assert abs(float(after_cancel)-float(after_sale))<0.001,\
                (after_sale,after_cancel)
            return {'credit_note_cancelled':credit.name,
                    'stock_restored_to_sale_qty':True}
        check('book-native-return-cancel-reverses-stock',traced(book_return_cancel))
        def book_program_subgroup():
            # GE/EAP-style program shelves are Item Groups below Books;
            # their books sell through the same guarded native path.
            frappe.set_user('Administrator')
            frappe.db.set_value('Item Group','Books','is_group',1)
            if not frappe.db.exists('Item Group','SYN GE Books'):
                frappe.get_doc(dict(doctype='Item Group',
                    item_group_name='SYN GE Books',
                    parent_item_group='Books')).insert()
            code='SYN-BOOK-GE'
            if not frappe.db.exists('Item',code):
                frappe.get_doc(dict(doctype='Item',item_code=code,
                    item_name='SYN GE Textbook',item_group='SYN GE Books',
                    stock_uom='Nos',is_stock_item=1,is_sales_item=1,
                    is_purchase_item=1)).insert()
            if not frappe.db.exists('Item Price',{'item_code':code,
                    'price_list':fin['price_list']}):
                frappe.get_doc(dict(doctype='Item Price',item_code=code,
                    price_list=fin['price_list'],selling=1,
                    currency=frappe.db.get_value('Price List',
                        fin['price_list'],'currency'),
                    price_list_rate=300)).insert()
            entry=frappe.get_doc(dict(doctype='Stock Entry',
                stock_entry_type='Material Receipt',
                purpose='Material Receipt',company=fin['company'],
                items=[dict(item_code=code,qty=3,
                    t_warehouse=books['warehouse'],basic_rate=175)]))
            entry.insert();entry.submit()
            doc=book_doc(item_code=code,qty=1)
            as_user('book_seller',lambda:doc.insert())
            as_user('book_seller',lambda:doc.submit())
            assert int(doc.docstatus)==1
            return {'invoice':doc.name,'item_group':'SYN GE Books'}
        check('book-native-program-subgroup-sale',traced(book_program_subgroup))
        def book_ledger_reconciliation():
            # Bin is a projection; the Stock Ledger is truth. After the
            # whole sale/return/refund/cancel cycle they must still agree
            # in quantity and in value for every book item. A cancelled
            # return leaves a queued Repost Item Valuation whose whole
            # job is to re-settle Bin from the ledger; drain it first so
            # the comparison judges the settled state, not the queue.
            from toefl_house.finance import books as book_rules
            from erpnext.stock.doctype.repost_item_valuation.repost_item_valuation import execute_reposting_entry
            frappe.set_user('Administrator')
            for row in frappe.db.get_all('Repost Item Valuation',
                    filters={'docstatus':1,
                             'status':['in',('Queued','In Progress')]},
                    fields=['name'],limit_page_length=100):
                execute_reposting_entry(row.name)
            codes=[books['item'],'SYN-BOOK-GE','SYN-BOOK-NOPRICE']
            bins=frappe.db.get_all('Bin',
                filters={'item_code':['in',codes]},
                fields=['item_code','warehouse','actual_qty','stock_value',
                        'valuation_rate'])
            ledger=frappe.db.get_all('Stock Ledger Entry',
                filters={'item_code':['in',codes],'is_cancelled':0},
                fields=['item_code','warehouse','actual_qty',
                        'stock_value_difference'],limit_page_length=1000)
            report=book_rules.reconcile_book_stock(
                [dict(r) for r in bins],[dict(r) for r in ledger])
            assert report['checked_bins']>=1,report
            assert report['ok'],report
            return report
        check('book-native-stock-ledger-reconciliation',traced(book_ledger_reconciliation))

        def tax_configuration_state():
            # The owner has supplied no tax policy, so the only truthful
            # readiness fact is "no native tax configured" and no invented
            # line can be posted. Nothing here asserts a rate, exemption or
            # jurisdiction.
            from toefl_house.finance import taxes as fin_tax
            company=fin['company']
            state=fin_tax.describe_tax_configuration(company)
            allowed=fin_tax.allowed_tax_rows(company,['SYN-BOOK-STOCK','SYN-PLACEMENT-FEE'])
            assert state['company']==company,state
            assert state['configured_tax_lines']==len(allowed),(state,len(allowed))
            expected_state=('Configured' if state['default_selling_templates']
                            else 'No native tax configured')
            assert state['state']==expected_state,(state,expected_state)
            invented=[dict(charge_type='Actual',account_head=fin['receivable'],rate=10,
                           description='SYN invented tax line')]
            permitted=fin_tax.supplied_taxes_permitted(company,['SYN-BOOK-STOCK'],invented)
            if not allowed:
                assert permitted is False,state
            assert fin_tax.supplied_taxes_permitted(company,['SYN-BOOK-STOCK'],[]) is True
            return {'company':company,'state':state['state'],
                    'default_selling_templates':state['default_selling_templates'],
                    'configured_tax_lines':state['configured_tax_lines'],
                    'invented_line_permitted':permitted}
        check('finance-tax-configuration-native-state',traced(tax_configuration_state))
        # Cashier day close: the expected figure is the native ledger's closing
        # balance and is computed server-side; the person supplies only what
        # they counted. This runs after the book-commerce postings, so the
        # synthetic drawer carries real GL movement to reconcile.
        def cashier_close_fixture():
            from toefl_house.finance import cashier as fin_cash
            company=fin['company']; day=frappe.utils.today()
            # Force an actual two-drawer fixture, not merely an algorithm
            # that would handle multiple accounts if they happened to exist.
            # This code only runs on the disposable synthetic native site.
            frappe.set_user('Administrator')
            primary=frappe.db.get_value(
                'Account',{'company':company,'account_type':'Cash',
                           'is_group':0,'disabled':0},'name')
            assert primary,('synthetic company has no native Cash account',company)
            base_drawer=frappe.get_doc('Account',primary)
            assert base_drawer.parent_account,primary
            secondary_name='SYN Cash Close Drawer B'
            secondary=frappe.db.get_value(
                'Account',{'company':company,'account_name':secondary_name},'name')
            if not secondary:
                extra=frappe.get_doc(dict(
                    doctype='Account',account_name=secondary_name,
                    company=company,parent_account=base_drawer.parent_account,
                    account_type='Cash',is_group=0,
                    root_type='Asset',report_type='Balance Sheet',
                    account_currency=frappe.db.get_value(
                        'Company',company,'default_currency')))
                extra.insert()
                secondary=extra.name
            assert secondary!=primary,(primary,secondary)
            # Qualify *nonzero* Cash closing arithmetic through a genuine
            # submitted native Journal Entry. The positive debit in each
            # physical drawer is offset by the synthetic company's configured
            # Income account, not another Cash drawer (which would go negative).
            # This fixture is never run on an Owner or production site.
            source='SYN Cash Day Two Drawer Ledger Qualification'
            existing=frappe.db.get_value('Journal Entry',
                {'company':company,'user_remark':source},'name')
            if not existing:
                income=frappe.db.get_value(
                    'Company',company,'default_income_account')
                cost_center=frappe.db.get_value(
                    'Company',company,'cost_center')
                assert income and cost_center,(income,cost_center)
                journal=frappe.get_doc(dict(
                    doctype='Journal Entry',voucher_type='Journal Entry',
                    company=company,posting_date=day,user_remark=source,
                    accounts=[
                        dict(account=primary,debit_in_account_currency=245,
                             cost_center=cost_center),
                        dict(account=secondary,debit_in_account_currency=85,
                             cost_center=cost_center),
                        dict(account=income,credit_in_account_currency=330,
                             cost_center=cost_center),
                    ]))
                journal.insert()
                journal.submit()
                existing=journal.name
            assert frappe.db.get_value(
                'Journal Entry',existing,'docstatus')==1,existing
            native_gl=frappe.db.get_all('GL Entry',
                filters={'voucher_type':'Journal Entry',
                         'voucher_no':existing,'is_cancelled':0},
                fields=['account','debit','credit'],limit_page_length=10)
            assert len(native_gl)>=3,native_gl
            for cash_name,minimum in ((primary,245),(secondary,85)):
                movement=sum(float(row['debit'])-float(row['credit'])
                             for row in native_gl if row['account']==cash_name)
                assert abs(movement-minimum)<0.01,(cash_name,movement,native_gl)
            drawers=fin_cash.cash_drawers(company)
            assert len(drawers)>=2,('native cash fixture must count at least two physical drawers',drawers)
            assert drawers,('synthetic company has no native physical Cash account',company)
            assert all(row['account_type']=='Cash' for row in drawers),drawers
            names=tuple(sorted(row['name'] for row in drawers))
            assert not fin_cash.cash_currency_issue(company,drawers),(
                'synthetic cash accounts need matching company-base currency',drawers)
            balances={row['account']:row for row in fin_cash.drawer_balances(company,names,day)}
            assert set(balances)==set(names),(balances,names)
            assert primary in names and secondary in names,(names,primary,secondary)
            account=names[0]
            expected=balances[account]['closing']
            expected_total=round(sum(balances[name]['closing'] for name in names),2)
            assert balances[primary]['closing']>=245,(primary,balances[primary])
            assert balances[secondary]['closing']>=85,(secondary,balances[secondary])
            assert expected_total>0,(names,balances)
            # A close covers every cash drawer, even if a synthetic chart
            # carries more than one account. The caller never supplies GL expected.
            counts=[dict(account=name,counted_amount=balances[name]['closing'],note='')
                    for name in names]
            assert all(row['counted_amount']>=0 for row in counts),counts
            partial=denied_because(
                lambda:as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                    'fin_cashier_partial_0001',company,day,counts[:1])),
                'count every enabled Cash drawer')
            assert partial['denied'],partial
            for index,invalid in enumerate(('NaN','Infinity','-Infinity','1e9999')):
                invalid_counts=[dict(row) for row in counts]
                invalid_counts[0]['counted_amount']=invalid
                assert unavailable(
                    lambda value=invalid_counts, idx=index:as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                        f'fin_cashier_nonfinite_{idx:04d}',company,day,value)),
                    'finite amount')
            # Independent ledger read, per physical Cash account, excludes
            # canceled entries and never includes Bank accounts.
            for name in names:
                gl=frappe.db.sql("""select coalesce(sum(debit-credit),0) from `tabGL Entry`
                                    where account=%s and company=%s and is_cancelled=0
                                      and posting_date<=%s""",(name,company,day))[0][0]
                assert abs(float(gl)-balances[name]['closing'])<0.01,(name,gl,balances[name])
            unexplained_counts=[dict(row) for row in counts]
            unexplained_counts[0]['counted_amount']=expected+5
            unexplained=denied_because(
                lambda:as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                    'fin_cashier_var_000001',company,day,unexplained_counts)),
                'Explain the')
            gl_count_before=frappe.db.count('GL Entry',{'company':company})
            result=as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                'fin_cashier_close_0001',company,day,counts))
            gl_count_after=frappe.db.count('GL Entry',{'company':company})
            assert gl_count_before==gl_count_after,(
                'Cash close is a control snapshot and must never post GL',
                gl_count_before,gl_count_after)
            assert abs(result['total_expected']-expected_total)<0.01,result
            assert abs(result['total_variance'])<0.01,result
            stored=frappe.db.get_value('TH Cashier Day',result['cashier_day'],
                ['docstatus','company','date','total_counted','total_variance','cashier'],
                as_dict=True)
            assert int(stored.docstatus)==1,stored
            assert stored.company==company and str(stored.date)==day,stored
            assert abs(float(stored.total_counted)-expected_total)<0.01,stored
            assert abs(float(stored.total_variance))<0.01,stored
            duplicate=denied_because(
                lambda:as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                    'fin_cashier_dup_000001',company,day,counts)),
                'already closed')
            position=[row for row in fin_cash.cashier_position(day=day,companies=[company])
                      if row['company']==company][0]
            assert position['close'] and position['close']['name']==result['cashier_day'],position
            assert position['drift'] is False,position
            assert position['drawer_variance'] is False,position
            # Exercise historical read on real Frappe/MariaDB after submission.
            # A legitimate base-currency Cash-only snapshot must be Balanced,
            # with parent totals equal to the saved per-drawer figures.
            historic=[row for row in fin_cash.cashier_history(companies=[company])
                      if row['name']==result['cashier_day']]
            assert len(historic)==1,historic
            assert historic[0]['integrity_review'] is False,historic[0]
            assert historic[0]['drawer_variance'] is False,historic[0]
            # Verify the new historical per-account GL reconciliation using
            # native MariaDB records, not the isolated Python finance double.
            # All entries existed before this saved close: no late GL drift.
            assert historic[0]['drift'] is False,(
                'A freshly saved, untouched native cash close must not drift',
                historic[0])
            assert abs(float(historic[0]['total_expected'])-expected_total)<0.01,historic[0]
            return {'cashier_day':result['cashier_day'],'drawer':account,
                    'drawers_counted':len(counts),
                    'native_cash_gl_journal':existing,
                    'nonzero_ledger_expected':expected_total,
                    'partial_close_refused':partial['denied'],
                    'ledger_closing':round(expected,2),
                    'counted':result['total_counted'],
                    'total_expected':expected_total,
                    'variance':result['total_variance'],'cashier':stored.cashier,
                    'unexplained_variance_refused':unexplained['denied'],
                    'duplicate_refused':duplicate['denied'],'drift':position['drift']}
        fin_close=check('finance-cashier-day-close-native-ledger',traced(cashier_close_fixture))
        def finance_integrated_report_acceptance():
            # Use real submitted native records from the preceding fixture.
            # The existing book_seller holds both the Finance Manager role
            # and native Accounts Manager authority; do not grant new roles.
            from frappe.desk.query_report import run as native_report
            from toefl_house.finance.shamsi import month_key, month_bounds
            from toefl_house.finance.report.th_annual_financial_performance import (
                th_annual_financial_performance as annual_report)
            from toefl_house.finance.report.th_monthly_cash_control import (
                th_monthly_cash_control as cash_report)
            frappe.set_user('Administrator')
            company=fin['company']
            day=frappe.utils.today()
            currency=frappe.db.get_value('Company',company,'default_currency')
            protected=('GL Entry','Journal Entry','Payment Entry','TH Cashier Day','Fees')
            before={dt:frappe.db.count(dt) for dt in protected}
            cash_filters={'company':company,'month_date':day}
            annual_filters={'company':company,'year_date':day}
            try:
                _,rows,message=as_user('book_seller',lambda:cash_report.execute(cash_filters))
                assert rows and rows[-1]['date']==day,rows
                start,_end=month_bounds(month_key(day))
                assert len(rows)==(frappe.utils.getdate(day)-start).days+1,rows
                actual=rows[-1]
                assert actual['state']=='Balanced',actual
                assert actual['close']==fin_close['cashier_day'],actual
                assert abs(actual['counted']-fin_close['total_expected'])<0.01,actual
                assert actual['currency']==currency,actual
                assert 'not a cash-flow or profit statement' in message,message
                cash_ui=as_user('book_seller',lambda:native_report(
                    'TH Monthly Cash Control',filters=cash_filters,
                    ignore_prepared_report=True,are_default_filters=False))
                assert len(cash_ui.get('result') or [])==len(rows),cash_ui
                _,annual,message,chart,summary=as_user(
                    'book_seller',lambda:annual_report.execute(annual_filters))
                assert annual and annual[-1]['period']==month_key(day),annual
                assert annual[-1]['to_date']==day,annual[-1]
                assert len(chart['data']['labels'])==len(annual),chart
                assert len(summary)==3,summary
                # Independent native GL proof for the current solar month:
                # only base/default-finance-book P&L accounts, excluding
                # cancelled entries and period closing vouchers.
                frappe.set_user('Administrator')
                book=frappe.db.get_value('Company',company,'default_finance_book') or ''
                gl=frappe.db.sql("""select a.root_type, sum(g.debit) as debits,
                            sum(g.credit) as credits
                       from `tabGL Entry` g join `tabAccount` a on a.name=g.account
                       where g.company=%s and a.company=%s and g.is_cancelled=0
                         and g.posting_date between %s and %s
                         and g.voucher_type!='Period Closing Voucher'
                         and ifnull(g.finance_book,'') in ('',%s)
                         and a.root_type in ('Income','Expense')
                       group by a.root_type""",
                    (company,company,str(start),day,book),as_dict=True)
                amounts={r['root_type']:float(r['credits'] or 0)-float(r['debits'] or 0)
                         for r in gl}
                income=amounts.get('Income',0.0)
                expense=-amounts.get('Expense',0.0)
                assert abs(annual[-1]['income']-income)<=0.01,(annual[-1],amounts)
                assert abs(annual[-1]['expense']-expense)<=0.01,(annual[-1],amounts)
                assert abs(annual[-1]['profit']-(income-expense))<=0.01,(annual[-1],amounts)
                annual_ui=as_user('book_seller',lambda:native_report(
                    'TH Annual Financial Performance',filters=annual_filters,
                    ignore_prepared_report=True,are_default_filters=False))
                assert len(annual_ui.get('result') or [])==len(annual),annual_ui
                assert denied(lambda:as_user('outsider',lambda:cash_report.execute(cash_filters)))
                assert denied(lambda:as_user('outsider',lambda:annual_report.execute(annual_filters)))
            finally:
                frappe.set_user('Administrator')
            after={dt:frappe.db.count(dt) for dt in protected}
            assert before==after,('Read-only reports mutated native transactions',before,after)
            return {'cash_calendar_days':len(rows),'native_count_matches':True,
                    'solar_month_slices':len(annual),'native_gl_matches':True,
                    'native_report_entry_points':True,'unauthorized_denied':True,
                    'no_financial_writes':True}
        check('finance-integrated-native-report-acceptance',traced(finance_integrated_report_acceptance))
        def cashier_close_wrong_role():
            from toefl_house.finance import cashier as fin_cash
            return denied(lambda:as_user('book_unauthorized',
                lambda:fin_cash.reconcile_cashier_day(
                    'fin_cashier_role_000001',fin['company'],frappe.utils.today(),
                    [dict(account=fin_close['drawer'],counted_amount=0,note='')])))
        check('finance-cashier-close-wrong-role-denied',cashier_close_wrong_role)
        def cashier_close_future_day():
            from toefl_house.finance import cashier as fin_cash
            ahead=str(frappe.utils.add_days(frappe.utils.today(),1))
            return denied_because(lambda:as_user('book_seller',
                lambda:fin_cash.reconcile_cashier_day(
                    'fin_cashier_future_0001',fin['company'],ahead,
                    [dict(account=fin_close['drawer'],counted_amount=0,note='')])),
                'future business day')
        check('finance-cashier-close-future-day-denied',cashier_close_future_day)
        def cashier_receipt_company_scope():
            from toefl_house.finance import cashier as fin_cash
            frappe.set_user('Administrator')
            other='SYN Receipt Scope Company'
            if not frappe.db.exists('Company',other):
                frappe.get_doc(dict(doctype='Company',company_name=other,abbr='SRC',
                    country='Afghanistan',default_currency='AFN',
                    create_chart_of_accounts_based_on='Standard Template')).insert()
            permission=frappe.get_doc(dict(doctype='User Permission',
                user=users['book_seller'],allow='Company',for_value=other)).insert()
            frappe.db.commit()
            count=frappe.db.count('GL Entry')
            try:
                try:
                    as_user('book_seller',lambda:fin_cash.reconcile_cashier_day(
                        'fin_cashier_close_0001',fin['company'],frappe.utils.today(),
                        [dict(account=fin_close['drawer'],
                              counted_amount=fin_close['ledger_closing'],note='')]))
                except frappe.PermissionError:
                    pass
                else:
                    raise AssertionError('cached cash-close receipt bypassed changed Company scope')
                frappe.set_user('Administrator')
                assert frappe.db.count('GL Entry')==count
                return {'changed_company_receipt_denied':True,'gl_unchanged':True}
            finally:
                frappe.set_user('Administrator')
                frappe.delete_doc('User Permission',permission.name)
                frappe.db.commit()
        check('finance-cashier-receipt-company-scope',traced(cashier_receipt_company_scope))
        # ---- A13 containment: native bypass-route negative proofs. Pinned
        # frappe (988e54f3c4c2, document.py run_before_save_methods):
        # "validate" fires only for save/submit; cancel runs "before_cancel"
        # and post-submit edits run "before_update_after_submit" WITHOUT
        # validate, so hooks.py pins the command-only guards on all three
        # seams. Delete of submitted documents is natively denied even for
        # Administrator (delete_doc check_permission_and_not_submitted);
        # drafts cannot exist outside commands because insert is denied.
        # db_set/direct SQL and the queue-worker seam remain documented
        # governance boundaries (A13), not code claims.
        probe_base=dict(gl=frappe.db.count('GL Entry'),fees=frappe.db.count('Fees'),si=frappe.db.count('Sales Invoice'),op=frappe.db.count(api.OP),audit=frappe.db.count(api.AUDIT))
        def first_doc(dt):
            name=frappe.db.get_value(dt,{},'name',order_by='creation asc')
            assert name,(dt,'expected a command-created document to probe')
            return name
        cancel_targets=[('Fees',fees1['fees']),('Sales Invoice',httpinv['sales_invoice']),('Program Enrollment',enrolled['program_enrollment']),('Course Enrollment',first_doc('Course Enrollment')),('Student Group',first_doc('Student Group')),('Course Schedule',first_doc('Course Schedule')),('Student Attendance',attA['records'][stu1])]
        def cancel_probes():
            # Submitted documents (docstatus 1) reach the before_cancel guard;
            # drafts of non-submittable doctypes are denied earlier by frappe's
            # native docstatus transition validator (draft cannot go to 2) -
            # both layers are containment; the observation records which fired.
            frappe.set_user('Administrator')
            probed={}
            for dt,name in cancel_targets:
                before=int(frappe.db.get_value(dt,name,'docstatus') or 0)
                try:
                    frappe.get_doc(dt,name).cancel()
                    raise AssertionError((dt,name,'cancel unexpectedly succeeded'))
                except (frappe.ValidationError,frappe.PermissionError) as exc:
                    msg=str(exc)
                    if before==1:
                        assert 'requires an authorized' in msg,(dt,name,msg[:200])
                        probed[dt]='command-only guard (before_cancel)'
                    else:
                        assert 'Cannot change docstatus' in msg,(dt,name,msg[:200])
                        probed[dt]='native docstatus transition (draft, non-submittable)'
                assert frappe.db.get_value(dt,name,'docstatus')==before,(dt,name,'docstatus changed by denied cancel')
            return {'cancel_denied_docstatus_intact':probed}
        check('containment-admin-cancel-denied',traced(cancel_probes))
        def probe_field(dt):
            for df in frappe.get_meta(dt).fields:
                if df.fieldtype in ('Data','Small Text','Text') and df.fieldname not in ('naming_series','amended_from'):
                    return df.fieldname
            raise AssertionError((dt,'no text probe field found'))
        edit_targets=[('Fees',fees1['fees']),('Sales Invoice',httpinv['sales_invoice']),('Course Enrollment',first_doc('Course Enrollment')),('Student Group',first_doc('Student Group')),('Course Schedule',first_doc('Course Schedule'))]
        def edit_probes():
            # Submitted Fees/SI exercise the before_update_after_submit seam;
            # draft CE/SG/CS exercise the validate seam on save. Program
            # Enrollment and Student Attendance carry no plain-text field, so
            # their edit seam stays covered by the pinned hooks and the
            # identical guard code path, reported not probed here.
            frappe.set_user('Administrator')
            probed={}
            for dt,name in edit_targets:
                field=probe_field(dt)
                doc=frappe.get_doc(dt,name);doc.update({field:'SYN-PROBE'})
                try:
                    doc.save()
                    raise AssertionError((dt,name,field,'edit unexpectedly succeeded'))
                except (frappe.ValidationError,frappe.PermissionError) as exc:
                    assert 'requires an authorized' in str(exc),(dt,name,field,str(exc)[:200])
                assert frappe.db.get_value(dt,name,field)!='SYN-PROBE',(dt,name,field,'denied edit persisted')
                probed[dt]=field
            return {'edit_seam_denied':probed,'no_text_probe_field':['Program Enrollment','Student Attendance']}
        check('containment-edit-seam-denied',traced(edit_probes))
        def rpc_probes():
            frappe.set_user('Administrator')
            client_insert=frappe.get_attr('frappe.client.insert');client_set_value=frappe.get_attr('frappe.client.set_value');client_delete=frappe.get_attr('frappe.client.delete')
            try:
                client_insert(doc=dict(doctype='Fees',naming_series='EDU-FEE-.YYYY.-',student=second['student'],program_enrollment=second['program_enrollment'],company='TOEFL House',posting_date='2026-09-01',due_date='2026-09-30',fee_structure=fin['fee_structure'],receivable_account=fin['receivable'],components=[dict(fees_category='SYN-Tuition',amount=1)]))
                raise AssertionError('frappe.client.insert unexpectedly succeeded')
            except (frappe.ValidationError,frappe.PermissionError) as exc:
                assert 'requires an authorized' in str(exc),str(exc)[:200]
            field=probe_field('Fees')
            try:
                client_set_value(doctype='Fees',name=fees1['fees'],fieldname=field,value='SYN-PROBE')
                raise AssertionError('frappe.client.set_value unexpectedly succeeded')
            except (frappe.ValidationError,frappe.PermissionError) as exc:
                assert 'requires an authorized' in str(exc),str(exc)[:200]
            assert frappe.db.get_value('Fees',fees1['fees'],field)!='SYN-PROBE','denied RPC set_value persisted'
            try:
                client_delete(doctype='Fees',name=fees1['fees'])
                raise AssertionError('frappe.client.delete unexpectedly succeeded')
            except Exception:
                assert frappe.db.exists('Fees',fees1['fees']),'submitted Fees deleted through RPC'
            return {'rpc_insert_denied':True,'rpc_set_value_denied':field,'rpc_delete_denied_natively':True}
        check('containment-rpc-routes-denied',traced(rpc_probes))
        def rest_probes():
            # containment_probe natively carries Accounts User (Fees
            # read/write/create/delete in education's Fees permissions) and
            # is never revoked, so a 417 ValidationError below is the
            # command-only guard at the web seam, not a role denial. The
            # Desk cancel route is expected to stop at the permission layer
            # (no cancel permission on Fees for Accounts User); the guard
            # layer on the cancel seam is proven server-side above where
            # permission checks are bypassed.
            s=sessions['containment_probe'];field=probe_field('Fees')
            obs={'rest_insert':http_denied(s.post(base+'/api/resource/Fees',json=dict(naming_series='EDU-FEE-.YYYY.-',student=second['student'],program_enrollment=second['program_enrollment'],company='TOEFL House',posting_date='2026-09-01',due_date='2026-09-30',fee_structure=fin['fee_structure'],receivable_account=fin['receivable'],components=[dict(fees_category='SYN-Tuition',amount=1)]),timeout=40))}
            obs['rest_update']=http_denied(s.put(base+'/api/resource/Fees/'+quote(fees1['fees'],safe=''),json={field:'SYN-PROBE'},timeout=40))
            assert frappe.db.get_value('Fees',fees1['fees'],field)!='SYN-PROBE','denied REST update persisted'
            obs['desk_cancel_route_permission_layer']=http_denied(s.post(base+'/api/method/runserverobj',json={'method':'cancel','dt':'Fees','dn':fees1['fees'],'args':'[]'},timeout=40))
            obs['rest_delete']=http_denied(s.delete(base+'/api/resource/Fees/'+quote(fees1['fees'],safe=''),timeout=40))
            obs['probe_user']='containment_probe (native Accounts User, never revoked)'
            return obs
        check('containment-rest-routes-denied',rest_probes)
        def amend_copy_probes():
            frappe.set_user('Administrator')
            for dt,name in (('Fees',fees1['fees']),('Sales Invoice',httpinv['sales_invoice'])):
                copy=frappe.copy_doc(frappe.get_doc(dt,name))
                try:
                    copy.insert(ignore_permissions=True)
                    raise AssertionError((dt,'copy/amend insert unexpectedly succeeded'))
                except (frappe.ValidationError,frappe.PermissionError) as exc:
                    assert 'requires an authorized' in str(exc),(dt,str(exc)[:200])
            return {'copy_insert_denied':['Fees','Sales Invoice'],'amend_route':'unreachable while cancel is denied'}
        check('containment-amend-copy-denied',traced(amend_copy_probes))
        def probe_side_effects():
            now=dict(gl=frappe.db.count('GL Entry'),fees=frappe.db.count('Fees'),si=frappe.db.count('Sales Invoice'),op=frappe.db.count(api.OP),audit=frappe.db.count(api.AUDIT))
            assert now==probe_base,(probe_base,now)
            for dt,name in cancel_targets:
                assert frappe.db.exists(dt,name),(dt,name,'command-created document missing after probes')
            return {'no_writes_from_probes':True,'targets_intact':[dt for dt,_ in cancel_targets]}
        check('containment-no-side-effects-from-probes',probe_side_effects)
        # ---- R1 release surface: role-scoped staff workspaces (native
        # configuration). Workspaces are navigation only - pinned frappe
        # (988e54f3c4c2, desk/desktop.py get_workspaces -> is_permitted):
        # visible iff the user holds one of the workspace Has Role rows;
        # they grant no document read. Probes use never-revoked sessions.
        # Pinned visibility model (frappe 988e54f3c4c2 desktop.py Workspace.__init__
        # + utils/user.py allow_modules): a workspace is reachable only when its
        # module holds at least one doctype the user can natively read/write/
        # create, then the Has-Role table scopes it. Under A13 containment the
        # API-first operational roles have existing, narrowly scoped TH-DocType
        # reads, further contained by policy.can_read; they receive no native
        # Education/ERPNext CRUD authority. The Workspace module-gate composition
        # does not supply a compliant staff workspace, hence D10(ii)'s separate
        # Page surface. Shipped workspaces remain: auditors (read the TH operations ledger,
        # module Placement) and the finance officer (native Accounts User reads,
        # module Accounts).
        ws_spec={'TH Receipts':('Placement',{'Placement Auditor','Admission Auditor','Enrollment Auditor','Teaching Auditor','Finance Auditor'}),
                 'TH Finance':('Accounts',{'Finance Officer'})}
        def restore_probe_users():
            # The containment blocks strip roles from shared users as a
            # fail-closed proof and never re-grant them; the release probes
            # are only meaningful with the designed role sets restored.
            # (The finance officer's Accounts User role also feeds the pinned
            # module-visibility gate: allow_modules via native Accounts reads.)
            frappe.set_user('Administrator')
            grants={
                # Full designed Page audience is restored after the role-revocation
                # negatives. This makes the Page proof test real role memberships,
                # not a cached or Administrator-only presentation.
                'second_author':['Placement Author'],
                'publisher':['Placement Publisher'],
                'invigilator':['Placement Invigilator'],
                'assessor':['Placement Assessor'],
                'reviewer':['Placement Reviewer'],
                'releaser':['Placement Releaser'],
                'officer':['Admission Officer'],
                'admissions_reviewer':['Admission Reviewer'],
                'approver':['Admission Approver'],
                'enrollment_officer':['Enrollment Officer'],
                'teaching_scheduler':['Teaching Scheduler'],
                'attendance_recorder':['Attendance Recorder'],
                # The Finance workspace keeps its existing upstream module
                # anchor. Mirrors the fixture mapping (dual-role desk user,
                # see setup above).
                'finance_officer':['Finance Officer','Accounts User','Finance Manager'],
            }
            for label,roles in grants.items():
                u=frappe.get_doc('User',users[label])
                u.roles=[]
                for r in roles:u.append('roles',{'role':r})
                u.save()
            frappe.db.commit()
            for label in grants:frappe.clear_cache(user=users[label])
            return {'restored':sorted(grants)}
        check('release-probe-users-restored',restore_probe_users)
        def ws_configured():
            frappe.set_user('Administrator')
            for ws_name,(module,roles) in ws_spec.items():
                ws=frappe.get_doc('Workspace',ws_name)
                assert int(ws.public)==1 and not ws.for_user,(ws_name,'must be a public workspace')
                assert ws.module==module,(ws_name,ws.module,module)
                assert {r.role for r in ws.roles}==roles,(ws_name,sorted(r.role for r in ws.roles),sorted(roles))
                cards={l.label for l in ws.links if l.type=='Card Break'}
                for l in ws.links:
                    if l.type=='Link':
                        if l.link_type=='DocType':
                            assert frappe.db.exists('DocType',l.link_to),(ws_name,l.label,l.link_to)
                        else:
                            assert l.link_type=='Report' and frappe.db.exists('Report',l.link_to) and int(l.is_query_report or 0)==1,(ws_name,l.label,'report links must reference query reports')
                content=json.loads(ws.content)
                referenced={b['data']['card_name'] for b in content if b.get('type')=='card'}
                assert referenced and referenced<=cards,(ws_name,sorted(referenced),sorted(cards))
            return {'workspaces_configured':sorted(ws_spec)}
        check('release-workspaces-configured',ws_configured)
        def ws_visibility():
            get_ws=frappe.get_attr('frappe.desk.desktop.get_workspaces')
            def visible(label):
                frappe.set_user(users[label])
                return {p['name'] for p in get_ws()['pages']}
            probe={'finance_auditor':({'TH Receipts'},{'TH Finance'}),
                   'admissions_auditor':({'TH Receipts'},{'TH Finance'}),
                   'finance_officer':({'TH Finance'},{'TH Receipts'}),
                   'invigilator':(set(),{'TH Receipts','TH Finance'}),
                   'teaching_scheduler':(set(),{'TH Receipts','TH Finance'})}
            observed={}
            for label,(must,must_not) in probe.items():
                seen=visible(label)
                for m in sorted(must):
                    if m in seen:continue
                    # self-diagnosing failure: dump the decisive gate facts so
                    # the hosted report names the exact failing link
                    diag={'label':label,'missing':m,'roles':sorted(frappe.get_roles()),
                          'seen':sorted(seen)[:6],'seen_n':len(seen),
                          'si_perm':frappe.db.get_value('DocPerm',{'parent':'Sales Invoice','role':'Accounts User'},'read'),
                          'si_custom':frappe.db.count('Custom DocPerm',{'parent':'Sales Invoice'}),
                          'pe_perm':frappe.db.get_value('DocPerm',{'parent':'Payment Entry','role':'Accounts User'},'read'),
                          'pe_custom':frappe.db.count('Custom DocPerm',{'parent':'Payment Entry'})}
                    try:
                        up=frappe.get_user()
                        if not up.allow_modules:up.build_permissions()
                        diag['allow_modules']=sorted(set(up.allow_modules or []))
                        diag['si_readable']='Sales Invoice' in (up.can_read+up.can_write+up.can_create)
                    except Exception as exc:diag['perm_err']=repr(exc)[:90]
                    try:
                        wsx=frappe.get_attr('frappe.desk.desktop.Workspace')({'name':m},True)
                        diag['is_permitted']=bool(wsx.is_permitted())
                        diag['doc_module']=wsx.doc.module
                    except Exception as exc:diag['ws_init_err']=repr(exc)[:90]
                    raise AssertionError(json.dumps(diag,default=str)[:590])
                for m in sorted(must_not):
                    assert m not in seen,(label,m,'workspace leaked to a non-member role')
                observed[label]=sorted(must)
            frappe.set_user('Administrator')
            return {'role_scoped_visibility':observed}
        check('release-workspace-role-visibility',ws_visibility)
        def ws_no_privilege_escalation():
            # Navigation grants no read: the document permission model stays
            # authoritative after the workspace module files are synced at install.
            frappe.set_user(users['finance_auditor'])
            try:listed=frappe.get_list('Fees')
            except frappe.PermissionError:listed=[]
            assert not listed,'workspace visibility must not grant Fees read'
            frappe.set_user(users['invigilator'])
            try:listed=frappe.get_list(api.OP)
            except frappe.PermissionError:listed=[]
            assert not listed,'workspace visibility must not grant receipt read'
            frappe.set_user('Administrator')
            return {'no_read_granted_by_workspaces':True}
        check('release-workspace-no-privilege-escalation',ws_no_privilege_escalation)
        # ---- T3 / D10(ii): native role-scoped command Pages. Pinned Frappe
        # Page.get checks the Page Has Role rows directly; unlike Workspace it
        # has no module-visibility prerequisite. The Page client is a thin
        # command launcher only. It makes no document-list/read request, and
        # each server command still authorizes KIND_ROLES and its own state/SoD.
        PAGE_SPEC={
            'th-command-centre':('Placement',{'Placement Author','Placement Publisher','Placement Invigilator','Placement Assessor','Placement Reviewer','Placement Releaser','Admission Officer','Admission Reviewer','Admission Approver','Enrollment Officer','Teaching Scheduler','Attendance Recorder'}),
            'th-placement-author':('Placement',{'Placement Author'}),
            'th-placement-publisher':('Placement',{'Placement Publisher'}),
            'th-placement-invigilation':('Placement',{'Placement Invigilator'}),
            'th-placement-assessment':('Placement',{'Placement Assessor'}),
            'th-placement-review':('Placement',{'Placement Reviewer'}),
            'th-placement-release':('Placement',{'Placement Releaser'}),
            'th-admission-officer':('Admission',{'Admission Officer'}),
            'th-admission-review':('Admission',{'Admission Reviewer'}),
            'th-admission-approval':('Admission',{'Admission Approver'}),
            'th-enrollment':('Enrollment',{'Enrollment Officer'}),
            'th-teaching-scheduling':('Teaching',{'Teaching Scheduler'}),
            'th-attendance-recording':('Teaching',{'Attendance Recorder'}),
        }
        PAGE_PROBES={
            'second_author':'th-placement-author',
            'publisher':'th-placement-publisher',
            'invigilator':'th-placement-invigilation',
            'assessor':'th-placement-assessment',
            'reviewer':'th-placement-review',
            'releaser':'th-placement-release',
            'officer':'th-admission-officer',
            'admissions_reviewer':'th-admission-review',
            'approver':'th-admission-approval',
            'enrollment_officer':'th-enrollment',
            'teaching_scheduler':'th-teaching-scheduling',
            'attendance_recorder':'th-attendance-recording',
        }
        def pages_configured():
            frappe.set_user('Administrator')
            configured={}
            for page_name,(module,roles) in PAGE_SPEC.items():
                page=frappe.get_doc('Page',page_name)
                assert page.standard=='Yes' and page.page_name==page_name,(page_name,page.standard,page.page_name)
                assert page.module==module,(page_name,page.module,module)
                assert {r.role for r in page.roles}==roles,(page_name,sorted(r.role for r in page.roles),sorted(roles))
                page.load_assets()
                assert 'toefl_house.command_pages' in page.script,(page_name,'shared command page script missing')
                configured[page_name]=sorted(roles)
            assert frappe.get_hooks('app_home',app_name='toefl_house')==['/app/th-command-centre']
            return {'pages_configured':configured,'app_home':'/app/th-command-centre'}
        check('release-command-pages-configured',pages_configured)
        def page_role_visibility():
            from frappe.desk.desk_page import get as get_page
            from frappe.desk.desk_views import DeskViews
            observed={}
            for label,page_name in PAGE_PROBES.items():
                frappe.clear_cache(user=users[label])
                frappe.set_user(users[label])
                allowed=DeskViews.get_allowed_pages(cache=False)
                actual={name for name in PAGE_SPEC if name in allowed}
                assert actual=={'th-command-centre',page_name},(label,sorted(actual),page_name)
                loaded=get_page(page_name)
                assert loaded.name==page_name and 'toefl_house.command_pages' in loaded.script,(label,page_name)
                observed[label]=sorted(actual)
            # Existing audit/finance Workspace audiences and an unrelated user
            # do not receive a D10 command page simply because pages exist.
            for label in ('auditor','admissions_auditor','enrollment_auditor','teaching_auditor','finance_auditor','finance_officer','outsider'):
                frappe.clear_cache(user=users[label])
                frappe.set_user(users[label])
                allowed=DeskViews.get_allowed_pages(cache=False)
                assert not ({name for name in PAGE_SPEC if name in allowed}),(label,sorted(set(allowed)&set(PAGE_SPEC)))
                assert denied(lambda:get_page('th-placement-invigilation')),(label,'non-member Page must deny')
            frappe.set_user('Administrator')
            return {'role_scoped_pages':observed,'non_members_denied':7}
        check('release-command-page-role-visibility',page_role_visibility)
        def page_no_privilege_escalation():
            from frappe.desk.desk_page import get as get_page
            frappe.set_user(users['invigilator'])
            native_doctypes=('Program Enrollment','Student Group','Course Schedule','Student Attendance','Fees','Sales Invoice')
            before={dt:frappe.has_permission(dt,'read') for dt in native_doctypes}
            assert not any(before.values()),before
            loaded=get_page('th-placement-invigilation')
            after={dt:frappe.has_permission(dt,'read') for dt in native_doctypes}
            assert before==after,(before,after)
            for dt in native_doctypes:
                # Frappe's list path may deny by an empty result instead of an
                # exception; either is containment, but any returned row fails.
                try:
                    listed=frappe.get_list(dt)
                except frappe.PermissionError:
                    listed=[]
                assert not listed,(dt,'Page access must not unlock native reads')
            frappe.set_user('Administrator')
            return {'page_loaded':loaded.name,'native_read_permissions_unchanged':True,
                    'native_direct_lists_empty_or_denied':list(native_doctypes)}
        check('release-command-pages-no-privilege-escalation',page_no_privilege_escalation)
        # --- R2: factual operations registers (native Query Reports, raw facts
        # only). Access is native: the Report Has-Role table gates execution
        # (pinned Report.is_permitted) and the ref-doctype `report` permission
        # gates the query surface (pinned query_report._run). The registers
        # state billing facts; denominators/thresholds stay an A12 owner
        # deliverable and never ship inside SQL.
        REGISTERS={
            'TH Tuition Billing Register':{'ref':'Fees','module':'Finance',
                'roles':['Finance Officer'],
                'columns':['fees','student','program_enrollment','academic_year','posting_date','due_date','grand_total','outstanding_amount','docstatus'],
                'permitted':['finance_officer'],
                'denied':['finance_auditor','invigilator','teaching_scheduler']},
            'TH Placement Billing Register':{'ref':api.OP,'module':'Finance',
                'roles':['Finance Officer','Finance Auditor'],
                'columns':['sales_invoice','customer','placement_case','posting_date','due_date','grand_total','outstanding_amount','docstatus'],
                'permitted':['finance_officer','finance_auditor'],
                'denied':['invigilator','teaching_scheduler']},
        }
        run_report=frappe.get_attr('frappe.desk.query_report.run')
        def register_rows(name):
            out=run_report(name)
            cols=[c['fieldname'] if isinstance(c,dict) else str(c) for c in out['columns']]
            return cols,[dict(zip(cols,r)) if isinstance(r,(list,tuple)) else r for r in out['result']]
        def registers_configured():
            observed={}
            for name,spec in REGISTERS.items():
                doc=frappe.get_doc('Report',name)
                assert doc.report_type=='Query Report' and doc.is_standard=='Yes' and not doc.disabled,(name,'must be a standard Query Report')
                assert doc.ref_doctype==spec['ref'] and doc.module==spec['module'],(name,doc.ref_doctype,doc.module)
                assert sorted(r.role for r in doc.roles)==sorted(spec['roles']),(name,'role table must match the designed audience exactly')
                cols,_=register_rows(name)
                assert cols==spec['columns'],(name,cols)
                observed[name]=cols
            _,tuition=register_rows('TH Tuition Billing Register')
            row=next((r for r in tuition if r['fees']==fees1['fees']),None)
            assert row and float(row['grand_total'])==25000.0,(fees1['fees'],row)
            assert all(int(r['docstatus']) in (0,1,2) for r in tuition),'docstatus must be a fact column'
            _,placement=register_rows('TH Placement Billing Register')
            inv=next((r for r in placement if r['sales_invoice']==inv1['sales_invoice']),None)
            wai=next((r for r in placement if r['sales_invoice']==waiver['sales_invoice']),None)
            assert inv and inv['placement_case']==CASE9 and float(inv['grand_total'])==4000.0,(inv1['sales_invoice'],inv)
            assert wai and wai['placement_case']==case_of('candidate6') and float(wai['grand_total'])==0.0,(waiver['sales_invoice'],wai)
            assert all(r['placement_case'] for r in placement),'register only holds placement-linked invoices'
            frappe.set_user('Administrator')
            return observed
        check('release-registers-configured',registers_configured)
        def registers_role_access():
            observed={}
            for name,spec in REGISTERS.items():
                for key in spec['permitted']:
                    as_user(key,lambda:run_report(name))
                    frappe.set_user('Administrator')
                for key in spec['denied']:
                    assert denied(lambda:as_user(key,lambda:run_report(name))),(key,name,'register leaked to a non-audience role')
                    frappe.set_user('Administrator')
                observed[name]={'permitted':spec['permitted'],'denied':spec['denied']}
            return observed
        check('release-registers-role-access',registers_role_access)
        def registers_facts_only():
            observed={}
            for name,spec in REGISTERS.items():
                q=frappe.db.get_value('Report',name,'query')
                assert q.strip().lower().startswith('select') and ';' not in q,(name,'single select statement only')
                low=' '+q.lower()+' '
                for agg in ('count(','sum(','avg(','min(','max(','group by'):
                    assert agg not in low,(name,agg,'aggregates are metrics, not facts')
                cols,_=register_rows(name)
                assert cols==spec['columns'],(name,'column contract drift')
                observed[name]=cols
            frappe.set_user('Administrator')
            return observed
        check('release-registers-facts-only',registers_facts_only)
        # --- R3: read-side path containment for the guarded ledgers
        # (attachments, list/export reads, print) + native observability
        # probes. A13 covered the write seams; these prove the passive
        # surfaces grant nothing to non-member roles: pinned core
        # File.has_permission falls back to parent-document access, get_list
        # runs through the db_query permission layer, and download_pdf
        # validates print permission (pinned 988e54f3c4c2).
        op_name=digest(['allocate_attempt','alloc_attempt_key_001'])
        def attachment_paths():
            frappe.set_user('Administrator')
            assert frappe.db.exists(api.OP,op_name),('operation fixture missing',op_name)
            f=frappe.get_doc(dict(doctype='File',file_name='syn-attach-probe.txt',
                attached_to_doctype=api.OP,attached_to_name=op_name,
                is_private=1,content='synthetic attachment probe')).insert()
            frappe.db.commit()
            try:
                # the auditor reads the parent ledger -> private attachment reachable
                content=as_user('finance_auditor',lambda:frappe.get_doc('File',f.name).get_content())
                assert 'synthetic attachment probe' in str(content),str(content)[:120]
                frappe.set_user('Administrator')
                # non-member roles get no attachment authority through the parent
                for label in ('invigilator','outsider'):
                    assert not as_user(label,lambda:frappe.has_permission('File','read',frappe.get_doc('File',f.name))),(label,'attachment readable without parent access')
                    assert not as_user(label,lambda:frappe.get_doc('File',f.name).is_downloadable()),(label,'attachment downloadable without parent access')
                    frappe.set_user('Administrator')
                return {'attachment_parent_gated':['invigilator','outsider'],'auditor_read_verified':True}
            finally:
                frappe.set_user('Administrator')
                frappe.delete_doc('File',f.name);frappe.db.commit()
        check('release-attachment-paths-guarded',attachment_paths)
        def read_export_print_paths():
            observed={}
            for label in ('invigilator','outsider'):
                for dt in (api.OP,api.AUDIT):
                    try:rows=as_user(label,lambda:frappe.get_list(dt,fields=['name']))
                    except frappe.PermissionError:rows=[]
                    frappe.set_user('Administrator')
                    assert not rows,(label,dt,'guarded ledger leaked rows on the list/export read path')
                assert denied(lambda:as_user(label,lambda:frappe.get_attr('frappe.utils.print_format.download_pdf')(api.OP,op_name))),(label,'guarded ledger printable without print authority')
                frappe.set_user('Administrator')
                observed[label]={'list_denied':[api.OP,api.AUDIT],'print_denied':api.OP}
            return observed
        check('release-read-export-print-paths-denied',read_export_print_paths)
        def observability_probes():
            frappe.set_user('Administrator')
            observed={}
            # native error-log pipeline persists and returns failures
            marker='SYN-observability-probe'
            entry=frappe.log_error(marker)
            frappe.db.commit()
            row=frappe.get_doc('Error Log',entry.name)
            assert marker in ((row.method or '')+(row.error or '')),(row.method,str(row.error)[:120])
            frappe.delete_doc('Error Log',entry.name,ignore_permissions=True)
            frappe.db.commit()
            observed['error_log_roundtrip']=entry.name
            # scheduler job registry active
            assert frappe.get_all('Scheduled Job Type',filters={'stopped':0},limit_page_length=1),'no active scheduled job types'
            observed['scheduler_jobs_active']=True
            # health ping
            assert frappe.ping()=='pong'
            observed['ping']='pong'
            return observed
        check('release-observability-probes',observability_probes)
        # --- D2 contract-driven teaching compensation (owner requirement
        # 2026-09-16). Contract authority + skill-area assignment facts +
        # the single native Additional Salary input path. Rates/terms are
        # fixture data; no policy value is invented.
        from toefl_house.teaching import compensation as tcomp
        CON='TH Instructor Contract';ASSIGN='TH Teaching Assignment';ADS='Additional Salary'
        SK1,SK2,SK3='SL','WG','RV'
        def comp_fixtures():
            frappe.set_user('Administrator')
            comp='SYN Teaching House'
            for cname,ctype in (('SYN Teaching Pay','Earning'),('SYN Contract Deduction','Deduction')):
                # pinned HRMS a4768b44: Salary Component autoname is
                # field:salary_component (the field labelled "Name")
                if not frappe.db.exists('Salary Component',cname):
                    frappe.get_doc(dict(doctype='Salary Component',salary_component=cname,
                        type=ctype)).insert()
            emps={}
            ins={}
            for label in ('SYN Instructor One','SYN Instructor Two','SYN Instructor Left'):
                ins[label.split()[-1]]=frappe.db.get_value('Instructor',{'instructor_name':label},'name')
                assert ins[label.split()[-1]],('teaching catalog instructor missing',label)
            cur=frappe.db.get_value('Company',comp,'default_currency') or 'USD'
            if not frappe.db.exists('Gender','Other'):
                frappe.get_doc(dict(doctype='Gender',gender='Other')).insert()
            for label in ('One','Two','Temp'):
                ename=frappe.db.get_value('Employee',{'employee_name':'SYN Employee '+label},'name')
                if not ename:
                    # pinned erpnext 4048fb70: Employee autoname naming_series,
                    # no default series value - pass the offered prefix
                    emp=frappe.get_doc(dict(doctype='Employee',naming_series='HR-EMP-',
                        first_name='SYN Employee '+label,
                        employee_name='SYN Employee '+label,company=comp,status='Active',
                        gender='Other',date_of_birth='1990-01-01',
                        date_of_joining='2026-01-01')).insert()
                    ename=emp.name
                emps[label]=ename
                if not frappe.db.exists('Salary Structure','SYN Teaching Structure'):
                    structure=frappe.get_doc(dict(
                        doctype='Salary Structure',name='SYN Teaching Structure',
                        company=comp,currency=cur,is_active='Yes',
                        payroll_frequency='Monthly',
                        earnings=[dict(salary_component='SYN Teaching Pay',
                                       amount_based_on_formula=0,amount=1)]))
                    structure.insert()
                    # HRMS check_sal_struct() joins a SUBMITTED Salary
                    # Structure: merely inserting a draft and submitting
                    # its Assignment is insufficient for a native slip.
                    structure.submit()
                assert frappe.db.get_value(
                    'Salary Structure','SYN Teaching Structure','docstatus')==1,(
                    'synthetic Salary Structure not submitted')
                if not frappe.db.get_value('Salary Structure Assignment',{'employee':ename,'docstatus':1},'name'):
                    ssa=frappe.get_doc(dict(doctype='Salary Structure Assignment',employee=ename,
                        salary_structure='SYN Teaching Structure',from_date='2026-01-01',
                        company=comp,currency=cur,base=0))
                    ssa.insert();ssa.submit()
            # Instructor->Employee linkage (item 10): native Education
            # Instructor carries an employee Link; bind each contract-holding
            # instructor to their employee so the payroll-integrity cross-check
            # in create_teaching_contract resolves. 'SYN Instructor Left' shares
            # employee One (its fixed contract is issued against One); the
            # Temp pair exercises the inactive-employee refusal.
            for ilabel,elabel in (('One','One'),('Two','Two'),('Left','One')):
                frappe.db.set_value('Instructor',ins[ilabel],'employee',emps[elabel])
            tname=frappe.db.get_value('Instructor',{'instructor_name':'SYN Instructor Temp'},'name')
            if not tname:
                tname=frappe.get_doc(dict(doctype='Instructor',instructor_name='SYN Instructor Temp',
                    naming_series='EDU-INS-.YYYY.-',status='Active',employee=emps['Temp'])).insert().name
            else:
                frappe.db.set_value('Instructor',tname,'employee',emps['Temp'])
            ins['Temp']=tname
            frappe.db.commit()
            return dict(company=comp,earning='SYN Teaching Pay',deduction='SYN Contract Deduction',
                        emps=emps,ins=ins)
        cfx=comp_fixtures()
        def contract_authority():
            frappe.set_user('Administrator')
            slips_before=frappe.db.count('Salary Slip')
            terms_one=[dict(skill=SK1,unit_of_payment='SYN Session',rate=12.5,payable_quantity=40),
                       dict(skill=SK2,unit_of_payment='SYN Session',rate=10,payable_quantity=40)]
            adj_one=[dict(adjustment_type='Bonus',amount=50,effective_date='2026-09-10',
                          approver=users['finance_officer'],reason='SYN approved bonus')]
            r1=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_contract_one_0000001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN class skill coverage','Monthly','2026-01-01','',
                'SYN fixture conditions',terms_one,adj_one))
            r2=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_contract_two_0000001',cfx['ins']['Two'],cfx['emps']['Two'],'Skill-Based',
                'SYN class skill coverage','Monthly','2026-01-01','',
                '',[dict(skill=SK3,unit_of_payment='SYN Session',rate=15,payable_quantity=20)],
                [dict(adjustment_type='Deduction',amount=25,effective_date='2026-09-05',
                      approver=users['finance_officer'],reason='SYN approved deduction')]))
            fixed=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_contract_left_00001',cfx['ins']['Left'],cfx['emps']['One'],'Fixed Salary',
                'SYN native salary structure','Monthly','2026-01-01'))
            # Instructor->Employee integrity (item 10, runtime): the employee
            # must be the one linked on the native Instructor record, otherwise
            # payroll would pay the wrong person.
            assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_bad_employee_0000001',cfx['ins']['One'],cfx['emps']['Two'],'Skill-Based',
                    'SYN basis','Monthly','2026-01-01')),"does not match the instructor's HRMS employee record")
            # An inactive employee cannot hold a contract: flip the Temp
            # employee to Left (direct DB write mirrors the HRMS exit flow at
            # the data layer) and require refusal, then restore.
            frappe.set_user('Administrator')
            frappe.db.set_value('Employee',cfx['emps']['Temp'],'status','Left')
            try:
                assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                    'tc_inactive_emp_000001',cfx['ins']['Temp'],cfx['emps']['Temp'],'Skill-Based',
                    'SYN basis','Monthly','2026-01-01')),'Only active employees can hold teaching contracts')
            finally:
                frappe.db.set_value('Employee',cfx['emps']['Temp'],'status','Active')
                frappe.db.commit()
                frappe.set_user('Administrator')
            # only the finance side may create contracts
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.create_teaching_contract(
                'tc_denied_sched_00001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN basis','Monthly','2026-01-01'))),('scheduler created a contract')
            assert denied(lambda:as_user('outsider',lambda:tcomp.create_teaching_contract(
                'tc_denied_outs_000001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN basis','Monthly','2026-01-01'))),('outsider created a contract')
            # model invariants and window uniqueness
            assert denied(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_fixed_terms_00001',cfx['ins']['Left'],cfx['emps']['One'],'Fixed Salary',
                'SYN basis','Monthly','2026-01-01','',
                '',terms_one))),( 'fixed-salary contract accepted skill terms')
            assert denied(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_overlap_000000001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN basis','Monthly','2026-06-01'))),('overlapping active contract accepted')
            # supersession is exercised in the calculation phase, AFTER facts
            # are recorded against the Active contracts (run 35060611969:
            # assigning against a superseded contract is correctly refused)
            frappe.set_user('Administrator')
            # in-place tampering is denied even for Administrator
            assert denied(lambda:(lambda d:(d.__setattr__('conditions','tamper'),d.save()))(
                frappe.get_doc(CON,r1['name']))),('contract edited outside a command')
            # read containment: compensation terms are finance-sensitive
            frappe.set_user('Administrator')
            cdoc=frappe.get_doc(CON,r1['name'])
            assert not as_user('teaching_scheduler',lambda:frappe.has_permission(CON,'read',cdoc)),('scheduler reads contracts')
            assert not as_user('outsider',lambda:frappe.has_permission(CON,'read',cdoc)),('outsider reads contracts')
            assert as_user('finance_auditor',lambda:frappe.has_permission(CON,'read',cdoc)),('finance auditor denied contract read')
            frappe.set_user('Administrator')
            assert frappe.db.count('Salary Slip')==slips_before
            frappe.db.commit()
            return {'contracts':{'one':r1['name'],'two':r2['name'],'fixed':fixed['name']},
                    'scheduler_contract_denied':True,
                    'employee_mismatch_denied':True,'inactive_employee_denied':True,
                    'outsider_contract_denied':True,'tamper_denied':True,
                    'scheduler_contract_read_denied':True}
        cauth=check('teaching-compensation-contract-authority',contract_authority)
        def assignment_facts():
            frappe.set_user('Administrator')
            c1,c2,fixed=cauth['contracts']['one'],cauth['contracts']['two'],cauth['contracts']['fixed']
            a1=as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_one_sk1_001','SYN-GRP-MAIN-1',SK1,cfx['ins']['One'],c1,'2026-09-01'))
            a2=as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_one_sk2_001','SYN-GRP-MAIN-1',SK2,cfx['ins']['One'],c1,'2026-09-01'))
            a3=as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_two_sk3_001','SYN-GRP-MAIN-2',SK3,cfx['ins']['Two'],c2,'2026-09-01'))
            # one instructor holds a skill area per class window
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_dup_0000001','SYN-GRP-MAIN-1',SK1,cfx['ins']['Two'],c2,'2026-09-01'))),('duplicate skill-area assignment accepted')
            # contract must belong to the assigned instructor and be assignable
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_mix_0000001','SYN-GRP-MAIN-2',SK1,cfx['ins']['Two'],c1,'2026-09-01'))),('cross-instructor contract accepted')
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_fixed_00001','SYN-GRP-MAIN-1',SK1,cfx['ins']['Left'],fixed,'2026-09-01'))),('fixed-salary contract assigned per skill')
            # separation of responsibilities: finance may not write teaching facts
            assert denied(lambda:as_user('finance_officer',lambda:tcomp.assign_teaching_skill(
                'tc_assign_off_0000001','SYN-GRP-MAIN-1',SK1,cfx['ins']['One'],c1,'2026-09-01'))),('officer assigned a skill')
            assert denied(lambda:as_user('outsider',lambda:tcomp.assign_teaching_skill(
                'tc_assign_outs_000001','SYN-GRP-MAIN-1',SK1,cfx['ins']['One'],c1,'2026-09-01'))),('outsider assigned a skill')
            # ending records the end date once; facts are immutable
            ended=as_user('teaching_scheduler',lambda:tcomp.end_teaching_assignment(
                'tc_end_two_000000001',a2['name'],'2026-09-15'))
            assert ended['effective_end']=='2026-09-15'
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.end_teaching_assignment(
                'tc_end_two_again_0001',a2['name'],'2026-09-20'))),('end date rewritten')
            assert denied(lambda:(lambda d:(d.__setattr__('skill',SK3),d.save()))(
                frappe.get_doc(ASSIGN,a1['name']))),('assignment facts edited outside a command')
            # read containment on teaching facts
            frappe.set_user('Administrator')
            adoc=frappe.get_doc(ASSIGN,a1['name'])
            assert as_user('teaching_scheduler',lambda:frappe.has_permission(ASSIGN,'read',adoc))
            assert as_user('teaching_auditor',lambda:frappe.has_permission(ASSIGN,'read',adoc))
            assert not as_user('outsider',lambda:frappe.has_permission(ASSIGN,'read',adoc)),('outsider reads assignments')
            frappe.set_user('Administrator')
            try:rows=as_user('outsider',lambda:frappe.get_list(ASSIGN,fields=['name']))
            except frappe.PermissionError:rows=[]
            frappe.set_user('Administrator')
            assert not rows,('assignment list leaked',len(rows))
            frappe.db.commit()
            return {'assignments':{'a1':a1['name'],'a2':a2['name'],'a3':a3['name']},
                    'one_instructor_two_skills':True,'two_classes_covered':True,
                    'duplicate_skill_denied':True,'fixed_assign_denied':True,
                    'officer_assign_denied':True,'outsider_assignment_read_denied':True}
        afacts=check('teaching-assignment-facts',assignment_facts)
        from toefl_house.teaching import adjustment_posting as adjp
        check('teaching-orphan-unconfigured-denied',lambda:unavailable(lambda:as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation('s13_nopolicy_0000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],cfx['deduction'])),'No active adjustment posting policy'))
        def orphan_fixture():
            # S13 (OD-NEW-08): the adjustment posting fixture. No policy
            # exists before this point (proven by the check above); the
            # fixture keeps the historical skip behavior for every
            # calculation below. Skip is fixture configuration, not
            # approved operational policy.
            frappe.set_user('Administrator')
            pol=as_user('course_owner',lambda:adjp.create_adjustment_posting_policy(
                's13_postpol_create01','SYN-ADJ-POST','SYN posting rule'))
            assert pol['version_count']==0,pol
            v1=as_user('course_owner',lambda:adjp.set_adjustment_posting_version(
                's13_postpol_versn001','SYN-ADJ-POST','2026-01-01',
                'SYN fixture keeps the historical skip','skip'))
            assert v1['governing_orphan_posting']=='skip',v1
            frappe.db.commit()
            return {'policy':pol['name']}
        check('teaching-orphan-fixture',traced(orphan_fixture))
        def compensation_calculation():
            frappe.set_user('Administrator')
            slips_before=frappe.db.count('Salary Slip')
            ads_before=frappe.db.count(ADS)
            a=afacts['assignments']
            # supersession AFTER the facts were recorded against the then-Active
            # contracts; September payability must still resolve from them
            rev1=as_user('finance_officer',lambda:tcomp.revise_teaching_contract(
                'tc_revise_one_000001',cauth['contracts']['one'],'Skill-Based',
                'SYN class skill coverage','Monthly','2026-10-01','',
                'SYN fixture conditions',[dict(skill=SK1,unit_of_payment='SYN Session',rate=13,
                                               payable_quantity=40)],[]))
            rev2=as_user('finance_officer',lambda:tcomp.revise_teaching_contract(
                'tc_revise_two_000001',cauth['contracts']['two'],'Skill-Based',
                'SYN class skill coverage','Monthly','2027-01-01','',
                '',[dict(skill=SK3,unit_of_payment='SYN Session',rate=16,payable_quantity=20)],[]))
            frappe.set_user('Administrator')
            old=frappe.get_doc(CON,cauth['contracts']['one'])
            assert old.status=='Superseded',(old.status,)
            assert float(old.skill_terms[0].rate)==12.5,(float(old.skill_terms[0].rate),)
            assert frappe.get_doc(CON,rev1['name']).supersedes==cauth['contracts']['one']
            # regressions (run 35060611969): a superseded (inactive) contract
            # and a future-effective contract must not anchor assignments
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_supsd_00001','SYN-GRP-MAIN-2',SK1,cfx['ins']['One'],
                cauth['contracts']['one'],'2026-11-01'))),('superseded contract accepted an assignment')
            assert denied(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_assign_future_00001','SYN-GRP-MAIN-1',SK3,cfx['ins']['Two'],
                rev2['name'],'2026-09-01','2026-09-30'))),('future-effective contract accepted an assignment')
            # deductions require the explicit owner-provided deduction component
            assert denied(lambda:as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_nodeduct_0001','2026-09-01','2026-09-30',cfx['company'],cfx['earning']))),('deduction posted without a deduction component')
            assert frappe.db.count(ADS)==ads_before,('partial posting survived the denial')
            res=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_full_00000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],
                cfx['deduction']))
            frappe.set_user('Administrator')
            assert res['assignments']==3,(res['assignments'],)
            assert res['adjustments_posted']==2,(res['adjustments_posted'],)
            assert frappe.db.count(ADS)==ads_before+5,(frappe.db.count(ADS),ads_before)
            # amounts come from the contract that was effective for the period
            # (12.5 pre-revision rate, not the 13.0 successor) and the audit
            # chain links every payable row back to its teaching fact
            for aname,expected,econtract in ((a['a1'],500.0,cauth['contracts']['one']),
                                             (a['a2'],400.0,cauth['contracts']['one']),
                                             (a['a3'],300.0,cauth['contracts']['two'])):
                row=frappe.db.get_value(ADS,{'ref_doctype':ASSIGN,'ref_docname':aname,
                    'payroll_date':'2026-09-30','disabled':0},['name','amount','salary_component'],as_dict=True)
                assert row and float(row.amount)==expected,(aname,row and float(row.amount))
                assert row.salary_component==cfx['earning']
                linked=frappe.get_doc(ASSIGN,aname)
                assert linked.contract==econtract,(aname,linked.contract,econtract)
            # S2 (BUG-PAY-02): each adjustment links its own TH Contract
            # Adjustment row, so distinct adjustments post independently.
            adj_one=frappe.get_doc(CON,cauth['contracts']['one']).adjustments[0].name
            adj_two=frappe.get_doc(CON,cauth['contracts']['two']).adjustments[0].name
            bonus=frappe.db.get_value(ADS,{'ref_doctype':'TH Contract Adjustment','ref_docname':adj_one,
                'payroll_date':'2026-09-30','disabled':0},['name','amount','type'],as_dict=True)
            assert bonus and float(bonus.amount)==50.0,(bonus,)
            deduct=frappe.db.get_value(ADS,{'ref_doctype':'TH Contract Adjustment','ref_docname':adj_two,
                'payroll_date':'2026-09-30','disabled':0},['name','amount','type','salary_component'],as_dict=True)
            assert deduct and float(deduct.amount)==25.0 and deduct.type=='Deduction',(deduct,)
            assert deduct.salary_component==cfx['deduction']
            # the request-key receipt replays without re-posting
            replay=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_full_00000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],
                cfx['deduction']))
            frappe.set_user('Administrator')
            assert replay==res,('receipt replay diverged')
            assert frappe.db.count(ADS)==ads_before+5
            # a fresh run over the same period never double-pays
            rerun=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_rerun_0000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],
                cfx['deduction']))
            frappe.set_user('Administrator')
            assert rerun['skipped_existing']==5 and not rerun['posted'],(rerun['skipped_existing'],rerun['posted'])
            assert frappe.db.count(ADS)==ads_before+5
            # A DIFFERENT period that still overlaps the same open-ended
            # assignments must not pay them again. compute_skill_payable returns
            # a flat contract amount, not a per-period figure, and assignments
            # are created open-ended, so every later period selects them. The
            # payroll posting basis (one-off vs recurring vs pro-rated) is an
            # unrecorded owner decision, so the command fails closed: it holds
            # and names the payable instead of doubling it or dropping it.
            # Owner decision D12 (2026-09-19), both halves proven by this one
            # post-revision period.
            #
            # (a) A revision closes the predecessor's window the day before the
            # successor starts, so October resolves to exactly one contract per
            # instructor instead of failing the exactly-one rule. rev1 starts
            # 2026-10-01, so contract one must now end 2026-09-30.
            assert str(frappe.db.get_value(CON,cauth['contracts']['one'],'effective_end'))=='2026-09-30',(
                'superseded contract did not close at the successor start',
                frappe.db.get_value(CON,cauth['contracts']['one'],'effective_end'))
            # (b) The flat amount is a one-off payable: these assignments were
            # already compensated at 2026-09-30, so a later period that still
            # overlaps them posts nothing and names them instead.
            cross=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_cross_0000001','2026-10-01','2026-10-31',cfx['company'],cfx['earning'],
                cfx['deduction']))
            frappe.set_user('Administrator')
            assert not cross['posted'],('a second overlapping period re-paid a teaching fact',cross['posted'])
            # Exactly a1 and a3 are in scope for October. a2 is not: its
            # effective_end was recorded as 2026-09-15 by the ending probe
            # above, so the period query correctly excludes it. Asserting all
            # three here was wrong and failed on run 35421340401 - the command
            # was right. Naming the in-scope pair exactly, and requiring the
            # ended assignment to be absent, pins both halves of the rule.
            held=set(cross['already_compensated_prior_period'])
            assert set([a['a1'],a['a3']]).issubset(held),(
                'one-off basis did not name every already-compensated in-scope assignment',
                cross['already_compensated_prior_period'])
            assert a['a2'] not in held,('an assignment that ended before the period was treated as payable',
                cross['already_compensated_prior_period'])
            assert cross['assignments']==2,('period selected an assignment that had already ended',
                cross['assignments'])
            assert frappe.db.count(ADS)==ads_before+5,('cross-period run posted new payables')
            # no second engine: slips/statutory math stay untouched and native
            assert frappe.db.count('Salary Slip')==slips_before
            assert frappe.db.count('TH Placement Audit Event')>0
            frappe.db.commit()
            return {'payroll_inputs':5,'amounts':{'a1':500.0,'a2':400.0,'a3':300.0,
                    'bonus':50.0,'deduction':25.0},
                    'pre_revision_rate_used':True,'supersession_reproducible':True,
                    'superseded_contract_assign_denied':True,
                    'future_contract_assign_denied':True,'same_period_duplicate_pay_prevented':True,
                    'one_off_payable_basis_no_cross_period_repay':True,
                    'superseded_contract_window_closed_at_successor_start':True,
                    'receipt_idempotent':True,'salary_slips_untouched':True,
                    'audit_chain_ref_fields':True}
        check('teaching-compensation-calculation',compensation_calculation)
        def teaching_payroll_company_isolation():
            # Real native Frappe / HRMS company-isolation regression. Give the
            # second company its own due orphan adjustment as a positive
            # control: Company B must see its own skip report, while Company A
            # must not learn that the foreign contract/adjustment exists.
            frappe.set_user('Administrator')
            other_company='TOEFL House'
            assert other_company != cfx['company']
            assert frappe.db.exists('Company',other_company),other_company
            other_employee_label='SYN Payroll Isolation Employee'
            other_employee=frappe.db.get_value(
                'Employee',{'employee_name':other_employee_label},'name')
            if not other_employee:
                other_employee=frappe.get_doc(dict(
                    doctype='Employee',naming_series='HR-EMP-',
                    first_name=other_employee_label,employee_name=other_employee_label,
                    company=other_company,status='Active',gender='Other',
                    date_of_birth='1990-01-01',date_of_joining='2026-01-01')).insert().name
            other_instructor_label='SYN Payroll Isolation Instructor'
            other_instructor=frappe.db.get_value(
                'Instructor',{'instructor_name':other_instructor_label},'name')
            if not other_instructor:
                other_instructor=frappe.get_doc(dict(
                    doctype='Instructor',instructor_name=other_instructor_label,
                    naming_series='EDU-INS-.YYYY.-',status='Active',
                    employee=other_employee)).insert().name
            else:
                frappe.db.set_value('Instructor',other_instructor,'employee',other_employee)
            frappe.db.commit()
            company_b_contract=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_company_b_contract_0001',other_instructor,other_employee,'Skill-Based',
                'SYN company isolation orphan adjustment','Monthly','2026-01-01','',
                'SYN Company B positive-control contract',
                [dict(skill=SK1,unit_of_payment='SYN Session',rate=7,payable_quantity=1)],
                [dict(adjustment_type='Bonus',amount=17,effective_date='2026-09-10',
                      approver=users['finance_officer'],
                      reason='SYN Company B isolated adjustment')]))
            company_b_adjustment=frappe.get_doc(CON,company_b_contract['name']).adjustments[0].name
            before_inputs=frappe.db.count(ADS)
            before_slips=frappe.db.count('Salary Slip')
            company_b=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_company_b_positive_001','2026-09-01','2026-09-30',
                other_company,cfx['earning'],cfx['deduction']))
            frappe.set_user('Administrator')
            assert company_b['assignments']==0,company_b
            assert not company_b['posted'],company_b
            assert company_b['adjustments_posted']==0,company_b
            assert company_b['skipped_orphan_adjustments']=={
                company_b_contract['name']:[company_b_adjustment]},company_b
            # Positive control proves the orphan is real and visible to its
            # own company. Re-run Company A: it must not receive the foreign
            # contract or adjustment names in its skip report.
            company_a=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_calc_company_a_foreign_orphan_001','2026-09-01','2026-09-30',
                cfx['company'],cfx['earning'],cfx['deduction']))
            frappe.set_user('Administrator')
            assert company_a['assignments']==3,company_a
            assert company_a['skipped_existing']==5,company_a
            assert not company_a['posted'],company_a
            assert company_a['adjustments_posted']==0,company_a
            assert company_a['skipped_orphan_adjustments']=={},company_a
            assert frappe.db.count(ADS)==before_inputs,('cross-company payroll inserted Additional Salary')
            assert frappe.db.count('Salary Slip')==before_slips,('cross-company payroll created Salary Slip')
            # The payroll recipient guard performs locking native reads
            # rather than trusting the selected Company's request payload.
            original=frappe.get_doc(CON,cauth['contracts']['one'])
            assert denied(lambda:tcomp._assert_payroll_company(
                original,cfx['ins']['One'],other_company)),(
                    'foreign company accepted the original contract Employee')
            # The real Additional Salary input of this same-company assignment
            # exists from the earlier payroll run. A mismatched historical
            # Company or Employee must fail closed, not report a false paid
            # state or create an automatic second salary.
            payable=afacts['assignments']['a1']
            assert denied(lambda:tcomp._paid_dates(
                ASSIGN,payable,other_company,cfx['emps']['One'])),(
                    'foreign-company historic payroll reference was accepted')
            assert denied(lambda:tcomp._paid_dates(
                ASSIGN,payable,cfx['company'],cfx['emps']['Two'])),(
                    'wrong-employee historic payroll reference was accepted')
            frappe.db.commit()
            return {'foreign_company_assignments':0,
                    'company_b_orphan_visible_to_company_b':True,
                    'company_a_orphan_report_excludes_company_b':True,
                    'foreign_company_additional_salary_writes':0,
                    'foreign_company_salary_slip_writes':0,
                    'native_recipient_company_lock_denied':True}
        check('teaching-payroll-company-isolation',teaching_payroll_company_isolation)
        def compensation_concurrent_calc():
            # S2 (BUG-PAY-01): two different-key calculations over the same
            # period must not double-post. A fourth assignment (Temp on
            # MAIN-2/SK1, a group+skill no other payable uses, on a Temp-only
            # contract so the teacher-desk persons() asserts are untouched) is
            # the single raced payable: September-compensated a1/a3 are held
            # by both runners, a4 is posted exactly once.
            frappe.set_user('Administrator')
            # The finance revoke check wiped this user's roles and killed
            # their HTTP session (later direct calls pass on the runner's
            # warm role cache). HTTP needs the real thing: restore the
            # fixture roles and take a fresh login before racing.
            # Restore the FULL fixture role set (dual-role desk user: the
            # Finance Manager desk audience plus the Finance Officer acting
            # role), so the later role-desk qualification sees the designed
            # memberships, not a partial restore.
            restored=frappe.get_doc('User',users['finance_officer'])
            restored.set('roles',[{'role':r} for r in ('Finance Officer','Accounts User','Finance Manager')])
            restored.save();frappe.db.commit()
            sessions['finance_officer']=login('finance_officer')
            ctemp=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                's2_temp_contract_00001',cfx['ins']['Temp'],cfx['emps']['Temp'],'Skill-Based',
                'SYN race-fixture coverage','Monthly','2026-10-01','',
                '',[dict(skill=SK1,unit_of_payment='SYN Session',rate=11,payable_quantity=10)],[]))
            a4=as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                's2_assign_a4_00000001','SYN-GRP-MAIN-2',SK1,cfx['ins']['Temp'],
                ctemp['name'],'2026-10-15'))
            frappe.db.commit()
            ads_before=frappe.db.count(ADS)
            payload=dict(period_start='2026-10-01',period_end='2026-10-31',
                         company=cfx['company'],salary_component=cfx['earning'],
                         deduction_component=cfx['deduction'])
            def request(key):
                s=requests.Session();s.headers.update(sessions['finance_officer'].headers);s.cookies.update(sessions['finance_officer'].cookies)
                return key,s.post(base+'/api/method/toefl_house.teaching.compensation.calculate_teaching_compensation',
                                  json=dict(payload,request_key=key),timeout=60)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                rs=list(pool.map(request,('s2_race_calc_a_000001','s2_race_calc_b_000001')))
            for key,resp in rs:
                assert resp.status_code==200,(key,resp.status_code,resp.text[:300])
            messages=[resp.json()['message'] for _,resp in rs]
            assert {m['assignments'] for m in messages}=={3},([m['assignments'] for m in messages],)
            def posted_a4(message):
                return any(entry.get('assignment')==a4['name']
                           for entries in message['posted'].values() for entry in entries)
            assert sum(1 for m in messages if posted_a4(m))==1,([m['posted'] for m in messages],)
            frappe.db.commit()
            rows=frappe.db.get_all(ADS,{'ref_doctype':ASSIGN,'ref_docname':a4['name'],
                                        'disabled':0},['name','payroll_date','amount'])
            assert len(rows)==1,(len(rows),rows)
            assert str(rows[0].payroll_date)=='2026-10-31' and float(rows[0].amount)==110.0,(rows[0],)
            assert frappe.db.count(ADS)==ads_before+1,(frappe.db.count(ADS),ads_before)
            return {'raced_assignment':a4['name'],'single_posting':rows[0].name,
                    'one_winner_one_skipper':True}
        check('teaching-compensation-concurrent-calc-first-writer',traced(compensation_concurrent_calc))
        def retired_skill_runtime():
            # Item 9 (runtime): retiring a configured skill preserves every
            # historical reference and keeps the record operable, while new
            # contracts/assignments referencing it are refused and the
            # retirement is one-way (no reactivation).
            frappe.set_user('Administrator')
            sk=frappe.get_doc('TH Skill','RV')
            sk.status='Retired'
            sk.flags.ignore_permissions=True
            sk.save(ignore_permissions=True)
            assert frappe.db.get_value('TH Skill','RV','status')=='Retired'
            # Historical facts remain readable and operable
            hist=frappe.db.get_value(ASSIGN,afacts['assignments']['a3'],['skill','student_group','effective_end'],as_dict=True)
            assert hist.skill=='RV' and hist.student_group=='SYN-GRP-MAIN-2',(afacts['assignments']['a3'],hist)
            term=frappe.db.get_all('TH Contract Skill Term',filters={'parent':cauth['contracts']['two'],'parenttype':CON,'skill':'RV'},fields=['name','rate'])
            assert term and float(term[0].rate)==15,(cauth['contracts']['two'],term)
            # Keep this coverage effective through the qualification day:
            # the teacher desk/command now correctly revoke ended assignments.
            # The end remains an audited, immutable command fact; it is not a
            # claim that former assignments allow historical access forever.
            assignment_end=max('2026-09-30',frappe.utils.today())
            ended3=as_user('teaching_scheduler',lambda:tcomp.end_teaching_assignment(
                'tc_end_three_hist_01',afacts['assignments']['a3'],assignment_end))
            assert ended3['effective_end']==assignment_end
            # Retirement is one-way
            assert denied(lambda:(lambda x:(x.__setattr__('status','Active'),x.save(ignore_permissions=True)))(
                frappe.get_doc('TH Skill','RV'))),('retired skill was reactivated')
            frappe.set_user('Administrator')
            # New contract work is refused
            assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_retire_contract_0001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN retired skill probe','Monthly','2027-06-01','2027-06-30',
                '',[dict(skill='RV',unit_of_payment='SYN Session',rate=5,payable_quantity=5)],[])),
                'is retired; only Active skills')
            # New assignment work is refused
            assert unavailable(lambda:as_user('teaching_scheduler',lambda:tcomp.assign_teaching_skill(
                'tc_retire_assign_0001','SYN-GRP-COMPL-1','RV',cfx['ins']['Two'],
                cauth['contracts']['two'],'2026-09-01')),'is retired; only Active skills')
            # Unknown skill codes are refused too (the master is the vocabulary)
            assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                'tc_unknown_skill_00001',cfx['ins']['One'],cfx['emps']['One'],'Skill-Based',
                'SYN unknown skill probe','Monthly','2027-07-01','2027-07-31',
                '',[dict(skill='SYN-NOPE',unit_of_payment='SYN Session',rate=5,payable_quantity=5)],[])),
                'Unknown skill')
            frappe.db.commit()
            return {'historical_assignment_valid':True,'historical_contract_term_valid':True,
                    'retirement_one_way':True,'new_contract_denied':True,
                    'new_assignment_denied':True,'unknown_skill_denied':True}
        check('teaching-retired-skill-runtime-policy',traced(retired_skill_runtime))
        def native_academic_progression_schema():
            # The academic mission must survive a genuine Frappe migrate,
            # including its branch-linked authorization metadata. Stub
            # tests cannot prove MariaDB schema and installed hook parity.
            from toefl_house.academic import progression as progression_mod
            required = {
                "TH Assessment Book": ("student_group", "status"),
                "TH Academic Result": ("student", "student_group", "status"),
                "TH Progression Decision": ("student", "student_group",
                                            "academic_result", "decision", "status"),
            }
            for doctype, fields in required.items():
                assert frappe.db.exists("DocType", doctype), (
                    "native migrated academic DocType missing", doctype)
                meta = frappe.get_meta(doctype)
                for field in fields:
                    assert meta.has_field(field), (doctype, "missing native field", field)
            field = frappe.get_meta("TH Progression Decision").get_field("student_group")
            assert field.fieldtype == "Link" and field.options == "Student Group"
            assert int(field.reqd) == 1, "a progression decision cannot lose class linkage"
            assert hasattr(progression_mod, "next_level_eligibility")
            return {"doctypes": sorted(required), "class_scope": "required"}

        check("native-academic-progression-schema", native_academic_progression_schema)
        # --- D3 correction framework (owner: "framework approved; exact
        # terms later"). Fail-closed until a policy exists; approval terms
        # are fixture configuration, not invented policy. The money
        # artifact is only the native credit note.
        from toefl_house.finance import corrections as corr
        POLICY='TH Correction Policy';CREQ='TH Correction Request'
        if 'correction_probe' not in users:
            users['correction_probe']='synthetic-correction-probe@example.test'
        def corr_fixtures():
            frappe.set_user('Administrator')
            si=frappe.db.get_value('Sales Invoice',{'th_placement_case':['is','set'],
                'is_return':0,'docstatus':1,'grand_total':['>',0]},
                'name',order_by='creation asc')
            assert si,('no chargeable TH placement invoice available for correction checks')
            si2=frappe.db.get_value('Sales Invoice',{'th_placement_case':['is','set'],
                'is_return':0,'docstatus':1,'name':['!=',si],'grand_total':['>',0]},
                'name',order_by='creation asc')
            assert si2,('no second chargeable TH placement invoice for correction checks')
            if not frappe.db.exists('User',users['correction_probe']):
                frappe.get_doc(dict(doctype='User',email=users['correction_probe'],
                    first_name='Synthetic correction_probe',enabled=1,send_welcome_email=0,
                    new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                    roles=[{'role':'Finance Officer'}])).insert()
            frappe.db.commit()
            return {'si':si,'si2':si2}
        cfx2=corr_fixtures()
        def correction_fail_closed():
            frappe.set_user('Administrator')
            assert not frappe.db.exists(POLICY,{'status':'Active'}),('a policy exists before configuration')
            gt=float(frappe.db.get_value('Sales Invoice',cfx2['si'],'grand_total'))
            assert denied(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_nopolicy_00001',cfx2['si'],'SYN fixture correction',gt))),('request accepted with no policy')
            return {'no_policy_fail_closed':True}
        check('finance-correction-fail-closed',correction_fail_closed)
        def correction_sod_and_window():
            frappe.set_user('Administrator')
            pol=as_user('finance_officer',lambda:corr.configure_correction_policy(
                'fc_policy_0000000001','Accounts User',30,
                str(frappe.utils.today()),'SYN initial correction policy'))
            assert pol['approver_role']=='Accounts User' and pol['correction_window_days']==30
            assert pol['effective_from']==str(frappe.utils.today()),pol
            gt=float(frappe.db.get_value('Sales Invoice',cfx2['si'],'grand_total'))
            # role containment around the framework commands
            assert denied(lambda:as_user('outsider',lambda:corr.request_invoice_correction(
                'fc_req_outsider_0001',cfx2['si'],'SYN fixture correction',gt))),('outsider requested a correction')
            assert denied(lambda:as_user('teaching_scheduler',lambda:corr.request_invoice_correction(
                'fc_req_sched_0000001',cfx2['si'],'SYN fixture correction',gt))),('scheduler requested a correction')
            # partial amounts are refused until owner terms exist
            assert denied(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_partial_000001',cfx2['si'],'SYN partial attempt',round(gt-1,2)))),('partial correction accepted')
            # window enforcement from the owner-configured policy
            original=frappe.db.get_value('Sales Invoice',cfx2['si'],'posting_date')
            frappe.db.set_value('Sales Invoice',cfx2['si'],'posting_date','2020-01-01')
            try:
                assert denied(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                    'fc_req_window_000001',cfx2['si'],'SYN late correction',gt))),('expired-window correction accepted')
            finally:
                frappe.db.set_value('Sales Invoice',cfx2['si'],'posting_date',original)
                frappe.db.commit()
            # dual key: command access alone (Finance Officer without the
            # configured approver role) cannot approve; the approver role
            # alone (Finance Auditor without command access) cannot either
            # Separate synthetic requester and approver: a Finance Officer
            # with no approval role raises the request; the configured
            # Finance Officer+approver later posts it. Never bypass 4-eyes.
            req=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_ok_00000000001',cfx2['si'],'SYN fixture correction',gt))
            assert req['correction_policy']==pol['name'],req
            assert denied(lambda:as_user('correction_probe',lambda:corr.approve_invoice_correction(
                'fc_appr_probe_0000001',req['name']))),('non-approver Finance Officer approved')
            assert denied(lambda:as_user('finance_auditor',lambda:corr.approve_invoice_correction(
                'fc_appr_auditor_00001',req['name']))),('Finance Auditor approved without command access')
            frappe.db.commit()
            return {'policy':pol['name'],'request':req['name'],
                    'outsider_denied':True,'scheduler_denied':True,'partial_denied':True,
                    'expired_window_denied':True,'dual_key_enforced':True}
        csod=check('finance-correction-sod-and-window',correction_sod_and_window)
        def correction_posting():
            frappe.set_user('Administrator')
            si=cfx2['si']
            gt=float(frappe.db.get_value('Sales Invoice',si,'grand_total'))
            cn_before=frappe.db.count('Sales Invoice',{'is_return':1})
            posted=as_user('finance_officer',lambda:corr.approve_invoice_correction(
                'fc_appr_post_00000001',csod['request']))
            frappe.set_user('Administrator')
            assert posted['status']=='Posted'
            note=frappe.db.get_value('Sales Invoice',posted['credit_note'],
                ['name','is_return','return_against','grand_total','docstatus'],as_dict=True)
            assert int(note.is_return)==1 and note.return_against==si and int(note.docstatus)==1
            assert round(float(note.grand_total),2)==-round(gt,2),(float(note.grand_total),gt)
            assert frappe.db.exists('GL Entry',{'voucher_no':note.name}),('credit note posted no GL rows')
            req=frappe.db.get_value(CREQ,csod['request'],['status','approved_by','credit_note'],as_dict=True)
            assert req.status=='Posted' and req.credit_note==note.name and req.approved_by==users['finance_officer']
            # one-shot decisions; no second correction on a corrected invoice
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_invoice_correction(
                'fc_appr_again_0000001',csod['request']))),('request approved twice')
            assert denied(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_second_0000001',si,'SYN second attempt',gt))),('second correction on corrected invoice')
            # denial path posts nothing
            gt2=float(frappe.db.get_value('Sales Invoice',cfx2['si2'],'grand_total'))
            req2=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_deny_000000001',cfx2['si2'],'SYN fixture denial path',gt2))
            denied_req=as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_deny_post_000000001',req2['name']))
            frappe.set_user('Administrator')
            assert denied_req['status']=='Denied'
            assert not frappe.db.exists('Sales Invoice',{'return_against':cfx2['si2'],'docstatus':('!=',2)})
            assert frappe.db.count('Sales Invoice',{'is_return':1})==cn_before+1
            # request facts are immutable even for Administrator
            assert denied(lambda:(lambda d:(d.__setattr__('reason','tamper'),d.save()))(
                frappe.get_doc(CREQ,csod['request']))),('request edited outside a command')
            frappe.db.commit()
            return {'credit_note':note.name,'credit_total':round(float(note.grand_total),2),
                    'gl_posted':True,'one_shot_decision':True,'denial_posts_nothing':True,
                    'facts_immutable':True}
        check('finance-correction-posting',correction_posting)
        def correction_invoice_approval_revalidation():
            # Same TOCTOU the fees path already closed: request and approve are
            # separate commands, so the invoice can change in between. Mutate
            # out-of-band and prove approval REFUSES rather than posting a
            # credit note against a stale amount or a draft invoice.
            frappe.set_user('Administrator')
            si=cfx2['si2']
            gt=float(frappe.db.get_value('Sales Invoice',si,'grand_total'))
            cn_before=frappe.db.count('Sales Invoice',{'is_return':1,'docstatus':('!=',2)})
            req=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_inv_race_req_00001',si,'SYN invoice approval race',gt))
            frappe.set_user('Administrator')
            frappe.db.set_value('Sales Invoice',si,'grand_total',gt+1,update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_invoice_correction(
                'fc_inv_race_appr_0001',req['name']))),(
                'approval posted a credit note against an invoice whose total had changed')
            frappe.db.set_value('Sales Invoice',si,'grand_total',gt,update_modified=False)
            frappe.db.commit()
            assert int(frappe.db.get_value('Sales Invoice',si,'docstatus'))==1
            assert frappe.db.get_value(CREQ,req['name'],'status')=='Requested'
            as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_inv_race_deny_0001',req['name']))
            orig_posting=frappe.db.get_value('Sales Invoice',si,'posting_date')
            reqw=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_inv_win_req_000001',si,'SYN invoice window race',gt))
            frappe.set_user('Administrator')
            frappe.db.set_value('Sales Invoice',si,'posting_date','2000-01-01',update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_invoice_correction(
                'fc_inv_win_appr_00001',reqw['name']))),(
                'approval posted a credit note after the correction window had closed')
            frappe.db.set_value('Sales Invoice',si,'posting_date',orig_posting,update_modified=False)
            frappe.db.commit()
            as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_inv_win_deny_00001',reqw['name']))
            reqs=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_inv_unsub_req_00001',si,'SYN invoice unsubmitted race',gt))
            frappe.set_user('Administrator')
            frappe.db.set_value('Sales Invoice',si,'docstatus',0,update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_invoice_correction(
                'fc_inv_unsub_appr_0001',reqs['name']))),(
                'approval posted a credit note against an invoice that is no longer submitted')
            frappe.db.set_value('Sales Invoice',si,'docstatus',1,update_modified=False)
            frappe.db.commit()
            assert int(frappe.db.get_value('Sales Invoice',si,'docstatus'))==1
            assert frappe.db.get_value(CREQ,reqs['name'],'status')=='Requested'
            as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_inv_unsub_deny_0001',reqs['name']))
            assert frappe.db.count('Sales Invoice',{'is_return':1,'docstatus':('!=',2)})==cn_before
            return {'invoice_total_race_refused':True,'invoice_window_race_refused':True,
                    'invoice_unsubmitted_race_refused':True,'no_credit_note_from_refused_approvals':True}
        check('finance-correction-invoice-approval-revalidation',correction_invoice_approval_revalidation)
        def correction_policy_versioning():
            # Policy terms are append-only effective-dated versions: a new
            # version supersedes (never rewrites) its predecessor, requests
            # pin the version governing their creation date, and retirement
            # fails new requests closed while raised requests keep
            # resolving their pin.
            frappe.set_user('Administrator')
            today=str(frappe.utils.today())
            future=str(frappe.utils.add_days(today,30))
            v1=csod['policy']
            v1_row=frappe.db.get_value(POLICY,v1,['status','effective_from'],as_dict=True)
            assert v1_row.status=='Active' and str(v1_row.effective_from)==today,v1_row
            v2=as_user('finance_officer',lambda:corr.configure_correction_policy(
                'fc_pol_v2_00000000001','Accounts User',30,future,'SYN scheduled second version'))
            assert v2['effective_from']==future,v2
            v1_after=frappe.db.get_value(POLICY,v1,['status','superseded_on',
                'correction_window_days'],as_dict=True)
            assert v1_after.status=='Retired' and str(v1_after.superseded_on)==future,v1_after
            assert int(v1_after.correction_window_days)==30,v1_after
            # same-date and backdated appends are refused in business language
            assert denied(lambda:as_user('finance_officer',lambda:corr.configure_correction_policy(
                'fc_pol_dup_0000000001','Accounts User',30,future,'SYN duplicate date')))
            assert denied(lambda:as_user('finance_officer',lambda:corr.configure_correction_policy(
                'fc_pol_back_0000000001','Accounts User',30,today,'SYN backdated version')))
            # the scheduled version does not govern yet: new requests pin v1
            gt=float(frappe.db.get_value('Sales Invoice',cfx2['si2'],'grand_total'))
            req=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_pin_0000000001',cfx2['si2'],'SYN pin probe',gt))
            assert req['correction_policy']==v1,req
            # validation commits to the exact snapshot; the future latest
            # reads validated, never effective
            rep=as_user('finance_officer',lambda:corr.validate_correction_policy('fc_val_0000000000001'))
            assert rep=={'versions':2,'readiness':'validated','latest_effective_from':future},rep
            # retirement fails new requests closed; the raised request still
            # resolves its pin (denied here, so no money moves)
            as_user('finance_officer',lambda:corr.set_correction_policy_status('fc_ret_0000000000001','Retired'))
            assert denied(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_ret_0000000001',cfx2['si2'],'SYN retired probe',gt)))
            denied_req=as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_deny_pin_0000000001',req['name']))
            assert denied_req['status']=='Denied'
            as_user('finance_officer',lambda:corr.set_correction_policy_status('fc_react_000000000001','Active'))
            req2=as_user('correction_probe',lambda:corr.request_invoice_correction(
                'fc_req_react_000000001',cfx2['si2'],'SYN reactivated probe',gt))
            assert req2['correction_policy']==v1,req2
            as_user('finance_officer',lambda:corr.deny_invoice_correction(
                'fc_deny_react_00000001',req2['name']))
            # the singleton stream links every policy event in one chain
            events=frappe.db.get_all('TH Placement Audit Event',filters={'target':POLICY},
                fields=['action','before_hash','after_hash'],order_by='creation asc')
            kinds={row.action for row in events}
            assert {'configure_correction_policy','validate_correction_policy',
                'set_correction_policy_status'}<=kinds,kinds
            for first,second in zip(events,events[1:]):
                assert second.before_hash==first.after_hash
            frappe.db.commit()
            return {'versions':2,'pin_stable':True,'retire_reactivate':True,'stream_chained':True}
        check('finance-correction-policy-versioning',correction_policy_versioning)
        # ---- S1 converted-student billing + enrollment history diff ----
        # BUG-INV-01: the premature-billing guard refused every Sales Invoice
        # for a converted student, including governed in-command invoices, so
        # late placement-fee billing and all invoice corrections on the
        # mainline path failed. BUG-ENR-02: enrollment refused any linked
        # customer with invoice history instead of only invoices it created.
        def s1_out_of_band_denied():
            # Containment control first: a fully valid native invoice for a
            # converted student's customer is still refused, and the refusal
            # comes from the premature-billing guard itself.
            frappe.set_user('Administrator')
            customer = converted['customer']
            assert customer, 'converted student has no customer'
            frappe.db.savepoint('s1_probe')
            try:
                # Fully valid native shape (mirrors issue_placement_fee):
                # without the company currency + price list the native
                # currency check fires before the guard under test.
                frappe.get_doc(dict(doctype='Sales Invoice', customer=customer,
                    company='TOEFL House',
                    currency=frappe.get_cached_value('Company', 'TOEFL House',
                                                     'default_currency'),
                    posting_date=pf_post, due_date=pf_due,
                    set_posting_time=0, is_pos=0,
                    th_placement_case=case_of('candidate5'),
                    selling_price_list='TOEFL House Standard',
                    items=[dict(item_code='SYN-PLACEMENT-FEE', qty=1,
                                rate=4000)])).insert(ignore_permissions=True)
            except frappe.ValidationError as exc:
                assert 'Premature billing' in str(exc), str(exc)[:200]
            else:
                raise AssertionError('out-of-band converted-student invoice accepted')
            finally:
                frappe.db.rollback(save_point='s1_probe')
            return {'premature_guard_fires': True}
        check('finance-s1-converted-student-out-of-band-denied', traced(s1_out_of_band_denied))
        def s1_converted_billing():
            # The governed placement-fee command bills the converted mainline
            # student (candidate5, converted and enrolled long before this
            # billing). Pre-fix this raised the premature-billing refusal.
            frappe.set_user('Administrator')
            customer = converted['customer']
            case = case_of('candidate5')
            assert not frappe.db.exists('Sales Invoice',
                {'th_placement_case': case, 'docstatus': ('!=', 2)}), \
                'candidate5 case already billed; S1 probe inventory changed'
            inv = as_user('finance_officer', lambda: fin_m.issue_placement_fee(
                's1_conv_bill_0000001', case, customer, pf_post, pf_due))
            assert inv['customer'] == customer and inv['case'] == case, inv
            assert float(inv['grand_total']) == 4000.0 and inv['currency'] == 'AFN', inv
            frappe.db.commit()
            return {'sales_invoice': inv['sales_invoice'], 'customer': customer}
        s1inv = check('finance-s1-converted-student-placement-billing', traced(s1_converted_billing))
        def s1_converted_correction():
            # The D3 correction path resolves on a converted student's
            # invoice: request pins the reactivated policy, approval posts
            # the credit note through the in-command exemption.
            frappe.set_user('Administrator')
            si = s1inv['sales_invoice']
            gt = float(frappe.db.get_value('Sales Invoice', si, 'grand_total'))
            req = as_user('correction_probe', lambda: corr.request_invoice_correction(
                's1_conv_req_00000001', si, 'SYN converted-student correction', gt))
            posted = as_user('finance_officer', lambda: corr.approve_invoice_correction(
                's1_conv_appr_0000001', req['name']))
            frappe.set_user('Administrator')
            assert posted['status'] == 'Posted', posted
            note = frappe.db.get_value('Sales Invoice', posted['credit_note'],
                ['name', 'is_return', 'return_against', 'grand_total', 'docstatus'],
                as_dict=True)
            assert int(note.is_return) == 1 and note.return_against == si, note
            assert int(note.docstatus) == 1 and round(float(note.grand_total), 2) == -round(gt, 2), note
            frappe.db.commit()
            return {'credit_note': note.name, 'request': req['name']}
        check('finance-s1-converted-student-correction-posting', traced(s1_converted_correction))
        def s1_history_enrollment():
            # Full fourth intake on candidate4's case (new attempt ordinal):
            # convert, bill the placement fee to the student customer BEFORE
            # enrollment, correct that invoice BEFORE enrollment, then enroll
            # with invoice history present. Pre-fix the enrollment refused
            # with 'must not create a Sales Invoice'.
            frappe.set_user('Administrator')
            assert not frappe.db.exists('Student Applicant',
                {'student_email_id': users['candidate4']}), 'candidate4 already an applicant'
            # release-probe-users-restored re-grants every pipeline actor
            # EXCEPT reviewer2 (the probes never finalize); the fourth
            # intake finalizes, so restore the fixture role first.
            rev2 = frappe.get_doc('User', users['reviewer2'])
            rev2.set('roles', [{'role': 'Placement Reviewer'}])
            rev2.save(); frappe.db.commit()
            alloc = digital_finalize(case4['name'], 's1_pipe4')
            rel = as_user('releaser', lambda: api.release_decision(
                's1_rel000000000001', alloc['attempt'], 7))
            app = as_user('officer', lambda: adm.record_applicant(
                's1_record_app_000001', rel['decision'], 'SYNTHETIC S1 Fourth',
                cat['program'], cat['academic_year']))
            dec = as_user('officer', lambda: adm.create_admission(
                's1_create_adm_000001', app['name'], rel['decision']))
            as_user('admissions_reviewer', lambda: adm.review_admission(
                's1_review_adm_000001', dec['name'], 1))
            as_user('approver', lambda: adm.decide_admission(
                's1_decide_adm_000001', dec['name'], 2, 'Approved', REASON))
            as_user('officer', lambda: adm.accept_offer(
                's1_accept_adm_000001', dec['name'], 3))
            conv = as_user('approver', lambda: adm.convert_applicant(
                's1_convert_adm_000001', dec['name'], 4))
            customer = conv['customer']
            assert customer, 'fourth intake conversion produced no customer'
            inv = as_user('finance_officer', lambda: fin_m.issue_placement_fee(
                's1_hist_bill_0000001', case4['name'], customer,
                pf_post, pf_due))
            gt = float(frappe.db.get_value('Sales Invoice', inv['sales_invoice'], 'grand_total'))
            creq = as_user('correction_probe', lambda: corr.request_invoice_correction(
                's1_hist_req_00000001', inv['sales_invoice'],
                'SYN pre-enrollment correction', gt))
            cposted = as_user('finance_officer', lambda: corr.approve_invoice_correction(
                's1_hist_appr_0000001', creq['name']))
            assert cposted['status'] == 'Posted', cposted
            result = as_user('enrollment_officer', lambda: enr.enroll_in_program(
                's1_hist_enroll_000001', dec['name']))
            assert result['docstatus'] == 1 and result['sales_invoice'] == 0, result
            assert result['student'] == conv['native_student'], result
            frappe.db.commit()
            return {'student': conv['native_student'],
                    'program_enrollment': result['program_enrollment'],
                    'corrected_before_enroll': cposted['credit_note']}
        check('enrollment-s1-customer-history-enrollment', traced(s1_history_enrollment))
        # ---- OD-CP money semantics at the fees seam (fee-handoff audit,
        # 2026-09-18): G1 discount resolution must reach the receivable
        # (single winner per line, never stacked); G3 money configuration is
        # branch-free at runtime; G2 the refund surface is the native invoice
        # correction only — submitted Fees are not correctable through it;
        # G5 legacy vocabulary is absent; G4 the fee receipt chains onto the
        # operation/audit ledger. Fixed alongside this block: issue_tuition_
        # fees now bills the NET amount, because native Fees.calculate_total()
        # (pinned education 93bc70757533) sums component amounts and ignores
        # the child discount field — the earlier code recorded the discount
        # but the receivable stayed at gross.
        from toefl_house import academic as acm
        def odcp_fixtures():
            # Reuse the one draft Fee Structure (two lines) so per-line resolution is
            # observable in one issuance. The family-scoped rule is exercised
            # only after the native Program used by Admission/Enrollment is
            # explicitly anchored to that TH Academic Program through a real
            # TH Program Level. This mirrors the production authority chain
            # used by Finance; no implicit name matching is accepted.
            frappe.set_user('Administrator')
            if not frappe.db.exists('Item','SYN-Books'):
                frappe.get_doc(dict(doctype='Item',item_code='SYN-Books',
                    item_name='SYN-Books',item_group='Fee Component',
                    stock_uom='Nos',uom='Nos',is_stock_item=0,is_sales_item=1,
                    is_service_item=1)).insert()
            if not frappe.db.exists('Fee Category','SYN-Books'):
                frappe.get_doc(dict(doctype='Fee Category',category_name='SYN-Books')).insert()
            if not frappe.db.exists('TH Academic Program','SYN-PROGRAM-GENERAL'):
                as_user('course_owner',lambda:acm.create_program(
                    'odcp-family-general-00001','SYN-PROGRAM-GENERAL','SYN General (ODCP fixture)'))
            if not frappe.db.exists('TH Academic Program','SYN-PROG-EVENING'):
                as_user('course_owner',lambda:acm.create_program(
                    'odcp-family-evening-0001','SYN-PROG-EVENING','SYN Evening (non-matching)'))
            if not frappe.db.exists('TH Program Level','SYN-ODCP-LEVEL'):
                # Test-fixture setup only: link the pre-existing native Program
                # under Administrator so the acceptance test exercises Finance's
                # family resolver without widening Course Owner form permissions.
                # Controller validation still runs on insert.
                frappe.set_user('Administrator')
                frappe.get_doc(dict(
                    doctype='TH Program Level',
                    family='SYN-PROGRAM-GENERAL',
                    code='SYN-ODCP-LEVEL',
                    title='SYN ODCP linked level',
                    sequence=1,
                    status='Active',
                    native_program=cat['program'],
                    durations=[dict(
                        duration_value=1,
                        duration_unit='Month',
                        effective_from='2026-01-01',
                        reason='Synthetic discount-family scope fixture',
                        set_by=users['course_owner'],
                        set_on=frappe.utils.now_datetime(),
                    )],
                )).insert(ignore_permissions=True)
            frappe.set_user('Administrator')
            fs2=frappe.get_doc('Fee Structure',fin['fee_structure'])
            assert fs2.docstatus==0 and len(fs2.components)==1
            assert fs2.components[0].fees_category=='SYN-Tuition' and float(fs2.components[0].amount)==25000
            original_component=fs2.components[0].name
            fs2.append('components',{'fees_category':'SYN-Books','amount':5000})
            fs2.save()
            frappe.db.commit()
            return {'fs2':fs2.name,'tuition':25000,'books':5000,'original_component':original_component}
        def odcp_seed_rules():
            # Six named draft rules, five explicitly activated + one left retired:
            # BIG broad 20% p5; TUI tuition 10% p9 (wins tuition);
            # TIE-A/TIE-B books 30% p7 (deterministic code tie-break -> TIE-B);
            # RET 50% p99 retired before any issuance (must be ignored);
            # EVE 9% p60 scoped to a family that never matches (must be ignored).
            frappe.set_user('Administrator')
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-big-00000001','SYN-DISC-BIG','SYN broad twenty',20,5,'','',
                'Approved named synthetic case: tuition and books',odcp_learners['discount']['student']))
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-tui-00000001','SYN-DISC-TUI','SYN tuition ten',10,9,'SYN-Tuition','',
                'Approved named synthetic tuition scholarship',odcp_learners['discount']['student']))
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-tie-a-00001','SYN-DISC-TIE-A','SYN books tie A',30,7,'SYN-Books','',
                'Approved named synthetic book award A',odcp_learners['discount']['student']))
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-tie-b-00001','SYN-DISC-TIE-B','SYN books tie B',30,7,'SYN-Books','',
                'Approved named synthetic book award B',odcp_learners['discount']['student']))
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-ret-0000001','SYN-DISC-RET','SYN retired fifty',50,99,'','',
                'An unapproved dormant refund-reduction example',odcp_learners['discount']['student']))
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-eve-0000001','SYN-DISC-EVE','SYN evening nine',9,60,'','SYN-PROG-EVENING',
                'Approved named synthetic wrong-family scope',odcp_learners['discount']['student']))
            # Newly defined discounts are inactive. Activate only the
            # reviewed awards for the named student, with audit receipts.
            for key,code in (
                ('odcp-activate-big-000001','SYN-DISC-BIG'),
                ('odcp-activate-tui-000001','SYN-DISC-TUI'),
                ('odcp-activate-tie-a-001','SYN-DISC-TIE-A'),
                ('odcp-activate-tie-b-001','SYN-DISC-TIE-B'),
                ('odcp-activate-eve-000001','SYN-DISC-EVE')):
                as_user('course_owner',lambda key=key,code=code:
                    acm.set_discount_rule_status(key,code,1))
            as_user('course_owner',lambda:acm.set_discount_rule_status(
                'odcp-rule-retire-ret-01','SYN-DISC-RET',0))
            frappe.db.commit()
            return {'active':['SYN-DISC-BIG','SYN-DISC-TUI','SYN-DISC-TIE-A','SYN-DISC-TIE-B',
                              'SYN-DISC-EVE'],'retired_at_seed':['SYN-DISC-RET']}
        def odcp_command_guard():
            frappe.set_user('Administrator')
            assert denied(lambda:as_user('finance_officer',lambda:acm.create_discount_rule(
                'odcp-guard-officer-0001','SYN-DISC-NOPE','SYN wrong actor',10))),('finance officer created a rule')
            assert denied(lambda:as_user('outsider',lambda:acm.create_discount_rule(
                'odcp-guard-outsider-001','SYN-DISC-NOPE','SYN wrong actor',10))),('outsider created a rule')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-pct-150-00001','SYN-DISC-HIGH','SYN over cap',150)),'cannot exceed 100%')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-pct-zero-0001','SYN-DISC-ZERO','SYN zero',0)),'greater than zero')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-prec-bad-0001','SYN-DISC-PR','SYN bad precedence',10,'x','','')),'whole number')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-cat-unknown-01','SYN-DISC-CAT','SYN unknown category',1,5,
                'SYN-NOPE-CATEGORY','')),'does not exist yet')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-dup-code-0001','SYN-DISC-BIG','SYN duplicate code',1)),'already exists')
            assert unavailable(lambda:as_user('course_owner',lambda:acm.set_discount_rule_status(
                'odcp-guard-unknown-rule-1','SYN-DISC-NONE',1)),'Unknown discount rule')
            # the 100% boundary is the owner's cap, inclusive; retire it again
            # immediately so it never participates in an issuance
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-guard-pct-max-00001','SYN-DISC-P100','SYN full waiver boundary',100,
                1,'','','Owner-verified synthetic waiver',second['student']))
            as_user('course_owner',lambda:acm.set_discount_rule_status(
                'odcp-retire-p100-000001','SYN-DISC-P100',0))
            return {'non_owner_write_denied':True,'percentage_bounds_denied':True,
                    'precedence_denied':True,'duplicate_code_denied':True,
                    'unknown_category_denied':True,'unknown_rule_status_denied':True,
                    'boundary_100_accepted_then_retired':True}
        def discount_single_winner():
            frappe.set_user('Administrator')
            fees=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'odcp-fee-discounted-0001',odcp_learners['discount']['program_enrollment'],fsx['fs2'],
                pf_post,pf_due))
            applied={d['fee_category']:d for d in fees['discounts_applied']}
            assert set(applied)=={'SYN-Tuition','SYN-Books'},applied
            # one winner per line by precedence; tie broken by documented order;
            # retired RET (p99) and non-matching EVE (p60) never won anywhere
            assert applied['SYN-Tuition']['rule_code']=='SYN-DISC-TUI',applied['SYN-Tuition']
            assert applied['SYN-Books']['rule_code']=='SYN-DISC-TIE-B',applied['SYN-Books']
            assert fees['gross_total']==30000.0 and fees['discount_amount']==4000.0,fees
            assert fees['grand_total']==26000.0 and float(fees['outstanding_amount'])==26000.0,fees
            rows={r.fees_category:(float(r.amount),float(r.discount or 0)) for r in
                frappe.db.get_all('Fee Component',filters={'parent':fees['fees']},
                    fields=['fees_category','amount','discount'],order_by='idx')}
            assert rows=={'SYN-Tuition':(22500.0,10.0),'SYN-Books':(3500.0,30.0)},rows
            persisted=frappe.db.get_value('Fees',fees['fees'],
                ['docstatus','grand_total','outstanding_amount'],as_dict=True)
            assert int(persisted.docstatus)==1 and float(persisted.grand_total)==26000.0,persisted
            gl=frappe.db.get_value('GL Entry',
                {'against_voucher':fees['fees'],'debit':['>',0]},'debit_in_account_currency')
            assert float(gl)==26000.0,(gl,)
            count=frappe.db.count(api.AUDIT);fees_count=frappe.db.count('Fees')
            again=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'odcp-fee-discounted-0001',odcp_learners['discount']['program_enrollment'],fsx['fs2'],
                pf_post,pf_due))
            assert again==fees and frappe.db.count(api.AUDIT)==count and frappe.db.count('Fees')==fees_count
            return {'fees':fees['fees'],'grand_total':26000.0,
                    'one_discount_per_line':True,'no_stacking':True,
                    'retired_rule_ignored':True,'nonmatching_scope_ignored':True,
                    'deterministic_tie':'SYN-DISC-TIE-B','gl_equals_receivable':True,
                    'replay_identical':True}
        def discount_scope_live():
            frappe.set_user('Administrator')
            # a newly winning scope rule takes effect for NEW issuances with
            # higher precedence on both lines; earlier money facts stay frozen
            as_user('course_owner',lambda:acm.create_discount_rule(
                'odcp-rule-gen-00000001','SYN-DISC-GEN','SYN general fifty',50,50,
                '','SYN-PROGRAM-GENERAL',
                'Approved named synthetic second intake scholarship',
                odcp_learners['scope']['student']))
            as_user('course_owner',lambda:acm.set_discount_rule_status(
                'odcp-activate-gen-000001','SYN-DISC-GEN',1))
            scoped_post=frappe.utils.today();scoped_due=frappe.utils.add_days(scoped_post,29)
            fees=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'odcp-fee-scoped-live-01',odcp_learners['scope']['program_enrollment'],fsx['fs2'],
                scoped_post,scoped_due))
            assert fees['grand_total']==15000.0,fees
            applied={d['fee_category']:d['rule_code'] for d in fees['discounts_applied']}
            assert applied=={'SYN-Tuition':'SYN-DISC-GEN','SYN-Books':'SYN-DISC-GEN'},applied
            assert fees['gross_total']==30000.0 and fees['discount_amount']==15000.0,fees
            row=frappe.db.get_value('Fees',fdisc['fees'],
                ['grand_total','outstanding_amount'],as_dict=True)
            assert float(row.grand_total)==26000.0 and float(row.outstanding_amount)==26000.0,row
            return {'scoped_rule_applies':True,'both_lines_reduced':True,
                    'historical_fees_unchanged':True}
        def discount_retirement_control():
            frappe.set_user('Administrator')
            for k,code in (('odcp-retire-tui-000001','SYN-DISC-TUI'),
                           ('odcp-retire-big-000001','SYN-DISC-BIG'),
                           ('odcp-retire-tiea-00001','SYN-DISC-TIE-A'),
                           ('odcp-retire-tieb-00001','SYN-DISC-TIE-B'),
                           ('odcp-retire-gen-000001','SYN-DISC-GEN')):
                as_user('course_owner',lambda k=k,code=code:acm.set_discount_rule_status(k,code,0))
            # Only EVE (non-matching) and the retired set remain. Revise the
            # single draft catalog to tuition-only; never introduce a second
            # competing active plan just to test a new issuance.
            frappe.set_user('Administrator')
            fs3=frappe.get_doc('Fee Structure',fsx['fs2'])
            original=[row for row in fs3.components if row.name==fsx['original_component']]
            assert len(original)==1 and float(original[0].amount)==25000
            fs3.set('components',original)
            fs3.save()
            assert len(frappe.get_doc('Fees',fdisc['fees']).components)==2
            assert float(frappe.db.get_value('Fees',fdisc['fees'],'grand_total'))==26000
            retire_post=frappe.utils.today();retire_due=frappe.utils.add_days(retire_post,29)
            fees=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'odcp-fee-post-retire-01',odcp_learners['retirement']['program_enrollment'],fs3.name,
                retire_post,retire_due))
            assert 'discounts_applied' not in fees,fees
            assert fees['grand_total']==25000.0,fees
            assert denied(lambda:as_user('finance_officer',lambda:acm.set_discount_rule_status(
                'odcp-unretire-officer-01','SYN-DISC-TUI',1))),('non-owner reactivated a rule')
            return {'retired_rules_excluded_from_new_issuance':True,
                    'billed_gross_after_retirements':True,
                    'non_owner_status_write_denied':True}
        def refund_surface_absent():
            frappe.set_user('Administrator')
            # OD-CP-2: the only correction surface is the native placement
            # Sales Invoice; submitted Fees (tuition receivables) are not a
            # correction target at all — no second refund authority exists.
            assert unavailable(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'odcp-refund-fees-name-01',fdisc['fees'],'SYN refund attempt via Fees',1.0)),
                'Unknown sales invoice')
            assert unavailable(lambda:as_user('correction_probe',lambda:corr.request_invoice_correction(
                'odcp-refund-ghost-invoice',
                'ACC-SINV-2026-99999','SYN refund attempt missing invoice',1.0)),
                'Unknown sales invoice')
            still=frappe.db.get_value('Fees',fdisc['fees'],['docstatus','outstanding_amount'],as_dict=True)
            assert int(still.docstatus)==1 and float(still.outstanding_amount)==26000.0,still
            return {'fees_not_correctable':True,'missing_invoice_denied':True,
                    'fee_fact_untouched':True}
        def branch_free_money_config():
            frappe.set_user('Administrator')
            checked={}
            for dt in ('Fee Structure','Fee Component','Fees','TH Discount Rule','TH Correction Policy'):
                meta=frappe.get_meta(dt)
                for f in ('branch','th_branch','branch_override','branch_specific'):
                    assert not meta.has_field(f),(dt,f)
                checked[dt]='no branch dimension'
            # branch is an operational attribute only: the class layer keeps it
            assert frappe.get_meta('Student Group').has_field('th_branch')
            return {'config_doctypes':checked,'operational_branch_present_only_on_classes':True}
        def legacy_vocabulary_absent():
            frappe.set_user('Administrator')
            names=frappe.db.get_all('DocType',filters={'name':['like','TH %']},pluck='name')
            banned=('Refund','Override','Partial','Branch','Fee Schedule','Payment Term')
            # Issue #115 introduces one protected, non-submittable REQUEST
            # record. It is not a financial refund authority: payment remains
            # blocked by the native Student Pay gate. Preserve every other
            # historical forbidden vocabulary boundary.
            allowed_control='TH Tuition Refund Request'
            hits=[n for n in names if n!=allowed_control
                  and any(b in n for b in banned)]
            assert not hits,hits
            meta=frappe.get_meta(allowed_control)
            assert not int(meta.get('is_submittable') or 0),'Refund request became postable'
            for field in ('fees','requested_amount','approved_amount','status',
                          'approved_by','approval_evidence'):
                assert meta.has_field(field),(allowed_control,field)
            for dt in ('TH Fee Override','TH Partial Refund','TH Branch Fee','TH Refund'):
                assert not frappe.db.exists('DocType',dt),dt
            return {'th_doctypes_scanned':len(names),'legacy_names_absent':True,
                    'nonposting_refund_request_only':True}
        def fee_receipt_chain():
            frappe.set_user('Administrator')
            opname=digest(['issue_tuition_fees','odcp-fee-discounted-0001'])
            op=frappe.db.get_value('TH Placement Operation',opname,
                ['kind','actor','status','result_json'],as_dict=True)
            assert op and op['kind']=='issue_tuition_fees' and op['status']=='Complete',op
            assert op['actor']==users['finance_officer'],op['actor']
            auds=frappe.db.get_all('TH Placement Audit Event',filters={'operation':opname},
                fields=['action','target'])
            assert len(auds)==1 and auds[0].action=='issue_tuition_fees',auds
            assert auds[0].target==fdisc['fees'],auds
            assert fdisc['fees'] in (op['result_json'] or ''),op['result_json']
            n_before=frappe.db.count('TH Placement Audit Event',{'operation':opname})
            as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                'odcp-fee-discounted-0001',odcp_learners['discount']['program_enrollment'],fsx['fs2'],
                pf_post,pf_due))
            assert frappe.db.count('TH Placement Audit Event',{'operation':opname})==n_before
            # the discounted fee belongs to the admission->enrollment journey:
            pe_student=frappe.db.get_value('Program Enrollment',odcp_learners['discount']['program_enrollment'],'student')
            assert pe_student==odcp_learners['discount']['student'],(pe_student,odcp_learners['discount']['student'])
            return {'operation_receipt_complete':True,'single_audit_event':True,
                    'audit_target_is_the_fee':True,'replay_adds_no_event':True,
                    'pe_matches_journey_student':True}
        fsx=check('odcp-fee-catalog-fixture',traced(odcp_fixtures))
        def odcp_unbilled_intake(tag):
            """Create a distinct, approved, fully enrolled synthetic student.

            Native tuition is UNIQUE per Program Enrollment, not per chosen
            Fee Structure. The older discount fixture mistakenly rebilled
            two previously invoiced students. Never weaken the production
            uniqueness guard just to make a discount test pass.
            """
            frappe.set_user('Administrator')
            subject=f'synthetic-odcp-{tag}@example.test'
            assert not frappe.db.exists('User',subject),subject
            frappe.get_doc(dict(
                doctype='User',email=subject,first_name=f'Synthetic ODCP {tag}',
                enabled=1,send_welcome_email=0,
                new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                roles=[])).insert()
            prefix=f'odcp_{tag}_'
            case=as_user('publisher',lambda:api.create_case(
                prefix+'create_case_0001',subject))
            alloc=digital_finalize(case['name'],prefix+'pipe')
            rel=as_user('releaser',lambda:api.release_decision(
                prefix+'release_000001',alloc['attempt'],7))
            app=as_user('officer',lambda:adm.record_applicant(
                prefix+'record_000001',rel['decision'],
                f'SYNTHETIC ODCP learner {tag}',cat['program'],cat['academic_year']))
            dec=as_user('officer',lambda:adm.create_admission(
                prefix+'admit_0000001',app['name'],rel['decision']))
            as_user('admissions_reviewer',lambda:adm.review_admission(
                prefix+'review_000001',dec['name'],1))
            as_user('approver',lambda:adm.decide_admission(
                prefix+'approve_00001',dec['name'],2,'Approved',REASON))
            as_user('officer',lambda:adm.accept_offer(
                prefix+'accept_000001',dec['name'],3))
            conv=as_user('approver',lambda:adm.convert_applicant(
                prefix+'convert_00001',dec['name'],4))
            enrolled_new=as_user('enrollment_officer',
                lambda:enr.enroll_in_program(prefix+'enroll_000001',dec['name']))
            name=enrolled_new['program_enrollment']
            assert enrolled_new['docstatus']==1
            assert enrolled_new['student']==conv['native_student']
            assert not frappe.db.exists('Fees',
                {'program_enrollment':name,'docstatus':('!=',2)})
            return {'student':conv['native_student'],'program_enrollment':name}
        odcp_learners=check('odcp-three-independent-approved-intakes',
            traced(lambda:{tag:odcp_unbilled_intake(tag)
                for tag in ('discount','scope','retirement','installment')}))
        check('odcp-discount-rules-seeded',traced(odcp_seed_rules))
        check('odcp-discount-rule-command-guard',traced(odcp_command_guard))
        fdisc=check('odcp-discount-single-winner-tuition',traced(discount_single_winner))
        check('odcp-discount-scope-live-and-immutable',traced(discount_scope_live))
        check('odcp-discount-retirement-control',traced(discount_retirement_control))
        check('odcp-refund-surface-absent',traced(refund_surface_absent))
        check('odcp-global-config-no-branch',traced(branch_free_money_config))
        check('odcp-legacy-vocabulary-absent',traced(legacy_vocabulary_absent))
        check('integration-journey-through-fees',traced(fee_receipt_chain))
        def restore_odcp_draft_catalog():
            # Keep later installments on the original 25,000-AFN contract.
            # Issued Fees keep their copied discount/components and original ID.
            frappe.set_user('Administrator')
            structure=frappe.get_doc('Fee Structure',fsx['fs2'])
            original=[row for row in structure.components if row.name==fsx['original_component']]
            assert len(original)==1 and float(original[0].amount)==25000
            structure.set('components',original)
            structure.save()
            frappe.db.commit()
            assert len(frappe.get_doc('Fees',fdisc['fees']).components)==2
            assert float(frappe.db.get_value('Fees',fdisc['fees'],'grand_total'))==26000
            return {'same_native_structure':True,'original_component_id_preserved':True,
                    'issued_discounted_fee_unchanged':True}
        check('odcp-draft-catalog-restored-without-duplicate-plan',traced(restore_odcp_draft_catalog))
        # ---- Role-desk hosted qualification (Phase 2: D1-D6, U1, U9). ----
        # Every desk must LOAD over the real HTTP pipeline as its audience,
        # refuse non-audiences and guests, carry the governed class lifecycle
        # (th_class_status — never a phantom Student Group.active), stay in
        # plain language, expose the real fee-correction target, and hand
        # OD-RD-1's fees-correction chain through the queue end to end.
        # This is qualification evidence; it is not OD-RD-1 ratification.
        health_privacy_controls = {}
        def desk_qualification():
            frappe.set_user('Administrator')
            health_privacy_controls.update(seed_health_privacy_controls(frappe))
            # Use the approved family codes on this disposable site. Give GE
            # a policy shell and leave EAP available for separate setup.
            as_user('course_owner',lambda:acm.create_program(
                'desk-grading-ge-family-0001','GEN-ENG','Synthetic GE grading'))
            as_user('course_owner',lambda:acm.create_program(
                'desk-grading-eap-family-0001','EAP','Synthetic EAP grading'))
            as_user('course_owner',lambda:acm.create_assessment_policy(
                'desk-grading-ge-policy-0001','GEN-ENG','GEN-ENG-ASSESS-01',
                'Synthetic GE assessment policy'))
            frappe.db.commit()
            # The original desk qualification only tested JSON endpoints.
            # A real Owner reported /api/method/frappe.desk.desk_page.getpage
            # failing with FileNotFoundError, because Frappe scrubs page names
            # to underscores but the eight desk source folders used dashes.
            # Qualify the ACTUAL Page.get -> load_assets path for each of the
            # eight authorized audiences before accepting a desk endpoint.
            from frappe.desk.desk_page import get as load_role_desk_page
            for label, page_name in (
                ('receptionist', 'th-reception-desk'),
                ('academic_manager', 'th-academic-desk'),
                ('finance_manager', 'th-finance-desk'),
                ('general_manager', 'th-operations-desk'),
                ('course_owner', 'th-owner-cockpit'),
                ('course_owner', 'th-academic-setup'),
                ('teacher_one', 'th-teacher-desk'),
                ('course_owner', 'th-configuration'),
            ):
                frappe.clear_cache(user=users[label])
                frappe.set_user(users[label])
                page = load_role_desk_page(page_name)
                assert page.name == page_name, (label, page_name, page.name)
                assert 'toefl_house.role_desks' in page.script, (label, page_name, 'role desk client absent')
            frappe.set_user('Administrator')
            # Hermetic fresh logins: the revocation/restore probes above deny
            # stale sessions by design, so the desk pass must not inherit a
            # poisoned session — this is what a staff browser would do today.
            sess={label:login(label) for label in ('receptionist','academic_manager',
                  'finance_manager','general_manager','course_owner','academic_scheduler',
                  'finance_officer','correction_probe','outsider','teaching_scheduler',
                  'teacher_one','teacher_two','teacher_unlinked')}
            # S6 teacher-daily-use: bind the Instructor-role logins through
            # the native identity chain (Employee.user_id at erpnext
            # 4048fb70; Instructor.employee at education 93bc707). One and
            # Two resolve to the compensation fixtures' instructors; the
            # third login stays deliberately unlinked for the empty state.
            frappe.db.set_value('Employee',cfx['emps']['One'],'user_id',users['teacher_one'])
            frappe.db.set_value('Employee',cfx['emps']['Two'],'user_id',users['teacher_two'])
            frappe.db.commit()
            def desk_get(label,method):
                r=sess[label].get(base+'/api/method/toefl_house.desk.'+method,timeout=30)
                assert r.status_code==200,(method,label,r.status_code,r.text[:300])
                return r.json()['message']
            def desk_sections(payload):
                return {sect['id'] for sect in payload['sections']}
            BANNED_PLUMBING=('Student Group','Program Enrollment','Sales Invoice',
                             'Payment Entry','Has Role','docstatus')
            observed={}
            # D1 over HTTP: audience loads, negatives, guest registry.
            rec=desk_get('receptionist','reception.work')
            assert rec['desk']=='th-reception-desk' and {'funnel','people','handover'}<=desk_sections(rec)
            aca=desk_get('academic_manager','academic.work')
            assert aca['desk']=='th-academic-desk' and {'classes','sessions','admissions'}<=desk_sections(aca)
            fin=desk_get('finance_manager','finance.work')
            assert fin['desk']=='th-finance-desk' and {'billing','corrections','outstanding','compensation'}<=desk_sections(fin)
            # P1-6 compensation operational readiness, over the real HTTP
            # pipeline: the Finance Officer (dual-role: desk audience +
            # acting role) sees the readiness queue WITH its guided actions;
            # the audience-only Finance Manager sees the SAME queue with no
            # actions. The queue reads native contract/instructor authorities
            # and projects identity+window only - no rate, term or amount.
            finoff=desk_get('finance_officer','finance.work')
            comp_off=next(s for s in finoff['sections'] if s['id']=='compensation')
            comp_man=next(s for s in fin['sections'] if s['id']=='compensation')
            assert len(comp_off['items'])==len(comp_man['items']),('officer and manager must see the same readiness queue',len(comp_off['items']),len(comp_man['items']))
            byid={item['id']:item for item in comp_off['items']}
            period=byid.get('payroll-period')
            assert period and period.get('action'),('the payroll-period row must offer the calculation to the acting viewer',sorted(byid))
            assert period['action']['endpoint']=='toefl_house.teaching.compensation.calculate_teaching_compensation',period
            for item in comp_off['items']:
                if item['status']=='No payroll record':
                    assert 'action' not in item,('unlinked instructor must fail closed',item)
                else:
                    assert item.get('action'),('every other readiness row must carry its guided action for the acting viewer',item['id'],item['status'])
                    assert item['action']['role']=='Finance Officer',item
            for item in comp_man['items']:
                assert 'action' not in item,('audience-only viewer must see no actions',item['id'])
                assert item.get('next_role'),('the queue must still name who acts next',item['id'])
            # the officer's revise prefill points at a real ACTIVE contract
            revise=[item for item in comp_off['items']
                    if item.get('action') and item['action']['endpoint']=='toefl_house.teaching.compensation.revise_teaching_contract']
            assert revise,'no active contract offers the revise action'
            for item in revise:
                cname=item['action']['args']['contract']
                assert frappe.db.get_value('TH Instructor Contract',cname,'status')=='Active',(cname,frappe.db.get_value('TH Instructor Contract',cname,'status'))
            # read containment rides the desk: no pay figure in either payload
            for name,payload in (('compensation-officer',comp_off),('compensation-manager',comp_man)):
                text=json.dumps(payload)
                for word in ('rate','amount','currency','skill_terms','adjustments'):
                    assert word not in text.lower(),(name,word)
            ops=desk_get('general_manager','operations.work')
            assert ops['desk']=='th-operations-desk' and {'funnel','exceptions','staffing','desks'}<=desk_sections(ops)
            own=desk_get('course_owner','owner.cockpit')
            assert own['desk']=='th-owner-cockpit' and 'posture' in desk_sections(own)
            setu=desk_get('course_owner','setup.work')
            assert setu['desk']=='th-academic-setup' and {'health','fees'}<=desk_sections(setu)
            # the release posture states the bench's own resolved mode,
            # never a stored claim: the qualification sites resolve
            # SYNTHETIC, so PRODUCTION can never be stated here.
            posture={f['label']:f['value'] for f in
                     next(s for s in own['sections'] if s['id']=='posture')['facts']}
            assert posture['Site operational mode']=='SYNTHETIC',('the qualification bench must state its own resolved site mode',posture)
            assert posture['Production authorization']=='REJECT',('the cockpit must keep release authorization separate and rejected',posture)
            # S6 obs-engineering-layer: native health facts ride the GM desk
            # and the owner cockpit as counts-and-identities, never traces.
            assert {'health','health-facts'}<=desk_sections(ops)
            ohf={f['label']:f for f in next(s for s in ops['sections'] if s['id']=='health-facts')['facts']}
            assert {'Application answers','Unseen error rows','Failed background jobs',
                    'Workers observed','Stopped scheduled job types','Failed scheduled runs'}<=set(ohf),sorted(ohf)
            assert ohf['Application answers']['value']=='Yes'
            validate_health_projection(
                next(s for s in ops['sections'] if s['id']=='health')['items'],
                health_privacy_controls['private_values'], health_privacy_controls['identities'])
            assert 'health' in desk_sections(own)
            observed['native_health_privacy'] = {
                'native_error_source':health_privacy_controls['identities'][0],
                'native_failed_job_source':health_privacy_controls['identities'][1],
                'private_fields_absent':True,'private_values_absent':True,
                'static_explanatory_help_allowed':True}
            owf={f['label'] for f in next(s for s in own['sections'] if s['id']=='health')['facts']}
            assert {'Failed background jobs','Stopped scheduled job types','Failed scheduled runs'}<=owf,sorted(owf)
            # The Owner can finish an incomplete policy or start setup for a
            # different approved program without inventing grading values.
            assert {'years','grading','discounts'}<=desk_sections(setu)
            grading={item['id']:item for item in next(
                section for section in setu['sections'] if section['id']=='grading')['items']}
            assert set(grading)=={'GEN-ENG-ASSESS-01','grading-setup-EAP'},sorted(grading)
            ge,eap=grading['GEN-ENG-ASSESS-01'],grading['grading-setup-EAP']
            assert ge['status']=='Incomplete' and eap['status']=='Not configured',(ge,eap)
            assert ge['action']['endpoint']=='toefl_house.setup_presets.owner_policy_forms.configure_initial_assessment',ge
            assert ge['action']['args']=={'policy':'GEN-ENG-ASSESS-01'},ge
            assert eap['action']['endpoint']=='toefl_house.academic.create_assessment_policy',eap
            assert eap['action']['args']['family']=='EAP',eap
            assert eap['action']['args']['code']=='EAP-ASSESS-01',eap
            assert ge['action']['role']==eap['action']['role']=='Course Owner',(ge,eap)
            yy={item['id']:item for item in next(s for s in setu['sections'] if s['id']=='years')['items']}
            assert 'SYN-AY-2027' in yy,('the synthetic academic year must be owner-visible',sorted(yy))
            # S6 teacher-daily-use: the seventh desk loads for its audience
            # and shows assigned classes only, over the same HTTP path.
            tea=desk_get('teacher_one','teacher.work')
            assert tea['desk']=='th-teacher-desk' and {'classes','today','sessions','students','work','compensation'}<=desk_sections(tea)
            tcls={item['person']:item for item in next(s for s in tea['sections'] if s['id']=='classes')['items']}
            assert GRP_A in tcls and GRP_B not in tcls,('teacher desk must show assigned classes only',sorted(tcls))
            assert tcls[GRP_A]['status']=='Active',tcls[GRP_A]
            unl=desk_get('teacher_unlinked','teacher.work')
            assert unl['desk']=='th-teacher-desk' and desk_sections(unl)=={'classes','today'}
            assert 'No instructor link on this login' in json.dumps(unl)
            # Native ERPNext book-shop routes are explicit navigation,
            # not leaked backend jargon in the staff's operational facts.
            # They must be checked separately instead of weakening U5's
            # no-raw-DocType rule for the rest of every desk response.
            assert 'book-shop' not in desk_sections(fin),(
                'audience-only Finance Manager must not receive acting shortcuts')
            shop=next((s for s in finoff['sections'] if s['id']=='book-shop'),None)
            assert shop and shop['kind']=='links',(
                'acting finance staff must see their native book-shop links',shop)
            routes={entry['slug'] for entry in shop['items']}
            assert {'List/Sales Invoice','List/Payment Entry'}<=routes,routes
            assert routes<={
                'List/Item','List/Item Price','List/Bin','List/Stock Entry',
                'List/Sales Invoice','List/Payment Entry',
                'List/Purchase Receipt','List/Stock Ledger Entry',
                'List/Stock Reconciliation',
            },routes
            assert not routes.intersection({
                'List/Bin','List/Stock Entry','List/Item Price',
            }),('cashier obtained stock/master shortcuts without native rights',routes)
            # Plain-language U5 remains strict for every non-navigation
            # section; don't make an arbitrary exception for raw doctypes
            # in student, money, compensation or correction fact projections.
            for name,payload in (('reception',rec),('academic',aca),('finance',fin),
                                 ('finance-officer',finoff),
                                 ('operations',ops),('owner',own),('setup',setu),('teacher',tea)):
                operational_sections=[
                    sec for sec in payload['sections'] if sec['id']!='book-shop'
                ]
                # Machine-navigation values like drill.slug are deliberately
                # native List routes. They are NOT staff-facing descriptions.
                # Keep U5 strict for every rendered label, definition, fact
                # and next step while allowing proven navigation identifiers.
                def user_visible(node):
                    if isinstance(node, dict):
                        return {key: user_visible(value) for key, value in node.items()
                                if key not in ("slug", "drill", "drill_path", "endpoint",
                                               "args", "action")}
                    if isinstance(node, list):
                        return [user_visible(value) for value in node]
                    return node
                text=json.dumps(user_visible(operational_sections))
                for word in BANNED_PLUMBING:
                    assert word not in text,(name,word)
            # registry: server-decided, per audience
            assert {d['slug'] for d in desk_get('receptionist','available')['desks']}=={'th-reception-desk'}
            assert {d['slug'] for d in desk_get('course_owner','available')['desks']}=={'th-owner-cockpit','th-academic-setup','th-configuration'}
            assert {d['slug'] for d in desk_get('teacher_one','available')['desks']}=={'th-teacher-desk'}
            assert desk_get('outsider','available')['desks']==[]
            # guest: registry answers empty; desk loads are denied
            g=requests.get(base+'/api/method/toefl_house.desk.available',
                headers={'Host':'placement-test.localhost'},timeout=30)
            assert g.status_code==200 and g.json()['message']['desks']==[], \
                ('guest registry answer',g.status_code,g.text[:200])
            http_denied(requests.get(base+'/api/method/toefl_house.desk.reception.work',
                headers={'Host':'placement-test.localhost'},timeout=30))
            http_denied(sess['outsider'].get(
                base+'/api/method/toefl_house.desk.reception.work',timeout=30))
            http_denied(sess['finance_manager'].get(
                base+'/api/method/toefl_house.desk.academic.work',timeout=30))
            http_denied(sess['teaching_scheduler'].get(
                base+'/api/method/toefl_house.desk.academic.work',timeout=30))
            http_denied(sess['outsider'].get(
                base+'/api/method/toefl_house.desk.teacher.work',timeout=30))
            http_denied(sess['receptionist'].get(
                base+'/api/method/toefl_house.desk.teacher.work',timeout=30))
            http_denied(sess['general_manager'].get(
                base+'/api/method/toefl_house.desk.setup.work',timeout=30))
            # a read endpoint answers its own desk and nothing else, on POST too
            rp=sess['receptionist'].post(base+'/api/method/toefl_house.desk.reception.work',
                json={'desk':'th-academic-desk','slug':'th-academic-desk'},timeout=30)
            assert rp.status_code==200 and rp.json()['message']['desk']=='th-reception-desk', \
                'a desk endpoint must not be retargetable by request payload'
            observed['audiences']=('all seven desk loads HTTP 200; guest/outsider/'
                                   'cross-audience denied; POST to a read endpoint '
                                   'refused by its GET/POST marks')
            # D2/D3/D4: the payload reflects the governed lifecycle only
            classes={item['id']:item for item in next(
                sect for sect in aca['sections'] if sect['id']=='classes')['items']}
            assert classes[GRP_A]['stage']=='Class \u2014 Active',classes[GRP_A]['stage']
            assert classes[GRP_B]['stage']=='Class \u2014 Active'
            assert classes[GRP_A]['action'] is None, 'role gate: Academic Manager gets narration, not the button'
            running=next(f for f in next(sect for sect in aca['sections']
                if sect['id']=='funnel')['facts'] if f['label']=='Classes running')
            assert running['value']>=2
            people={item['id']:item for item in next(
                sect for sect in rec['sections'] if sect['id']=='people')['items']}
            # §5.4 Reception truth lives in lookup: the learner's stage must
            # read from the governed class fact, not from any flag of ours.
            sname=frappe.db.get_value('Student',second['student'],'student_name')
            assert sname,('the synthetic student has no name to look up',second)
            lut=sess['receptionist'].get(base+'/api/method/toefl_house.desk.reception.lookup',
                params={'query':sname},timeout=30)
            assert lut.status_code==200,('reception lookup',lut.status_code,lut.text[:200])
            lmsg=lut.json()['message']
            assert lmsg['desk']=='th-reception-desk'
            for word in BANNED_PLUMBING:
                assert word not in json.dumps(lmsg),('lookup payload',word)
            st=next((i for i in lmsg['students'] if i['id']==second['student']),None)
            # The original classes deliberately have no Branch. Once the
            # receptionist is correctly Branch-scoped, they MUST NOT expose
            # those unassigned students. A separate branch-isolation journey
            # below verifies the positive Enrolled lifecycle on real branched
            # students; expecting the legacy branchless student here was a
            # privacy bug in the old acceptance fixture.
            assert st is None,(
                'Reception leaked a branchless legacy student into scoped lookup',st)
            assert second['student'] not in people,(
                'Reception leaked a branchless legacy student into dashboard',people)
            assert all(i.get('stage')!='Enrolled, no class' for i in people.values())
            # U1: affordances for the acting role, same payloads, gated
            aca_sch=desk_get('academic_scheduler','academic.work')
            cls_sch={item['id']:item for item in next(
                sect for sect in aca_sch['sections'] if sect['id']=='classes')['items']}
            act=cls_sch[GRP_A]['action']
            assert act and act['endpoint']=='toefl_house.teaching.schedule_session' \
                and act['args']=={'student_group':GRP_A},act
            assert not [i for i in cls_sch if str(i).startswith('new-class:')], \
                'every intake in this fixture is classed; no creation row is offered'
            observed['guided_actions']='schedule prefills reach the acting role over HTTP; non-holders see none'
            # D6 + OD-RD-1: the fees-correction seam, end to end over HTTP
            fee2=frappe.db.get_value('Fees',{'docstatus':1,'outstanding_amount':['>',0],
                'name':['!=',fdisc['fees']]},'name',order_by='creation asc')
            assert fee2,('a submitted outstanding fee must exist for the correction probe')
            f2=frappe.db.get_value('Fees',fee2,['grand_total','outstanding_amount'],as_dict=True)
            gt2=round(float(f2.grand_total),2)
            assert denied(lambda:as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-partial-0001',fee2,'SYN partial attempt',round(gt2-1,2)))), \
                'partial corrections stay refused until owner terms exist'
            assert denied(lambda:as_user('outsider',lambda:corr.request_fees_correction(
                'desk-fees-outsider-001',fee2,'SYN outsider attempt',gt2))), \
                'an outsider opened a fees correction'
            # InnoDB: ROLLBACK TO SAVEPOINT does NOT release row locks. The
            # partial-amount probe above locked this fee (the command locks
            # before judging the amount) and denied() only rolled back to its
            # savepoint — a full transaction rollback here is what frees the
            # row for the worker's transaction, instead of waiting into a
            # lock-wait timeout.
            frappe.db.rollback()
            # Different logins must request and approve. HTTP validates the
            # same immutable maker/checker rule as direct native commands.
            r=sess['correction_probe'].post(base+'/api/method/toefl_house.finance.'
                'corrections.request_fees_correction',json=dict(
                request_key='desk-fees-http-req-0001',fees=fee2,
                reason='SYN hosted desk probe',requested_amount=gt2),timeout=40)
            assert r.status_code==200,('fees correction request over HTTP',r.status_code,r.text[:300])
            creq=r.json()['message']
            rd=sess['correction_probe'].post(base+'/api/method/toefl_house.finance.'
                'corrections.request_fees_correction',json=dict(
                request_key='desk-fees-http-req-0002',fees=fee2,
                reason='SYN duplicate attempt',requested_amount=gt2),timeout=40)
            http_denied(rd)
            fin_mid=desk_get('finance_manager','finance.work')
            csect=next(sect for sect in fin_mid['sections'] if sect['id']=='corrections')
            crow=next(i for i in csect['items'] if i['id']==creq['name'])
            assert crow['person']==fee2, ('D6: the desk row must name the fee it targets',crow)
            assert crow['stage_definition']=='Fees correction request.',crow
            assert crow.get('action') is None, 'approver buttons belong to the policy role only'
            pending=next(f for f in next(sect for sect in fin_mid['sections']
                if sect['id']=='facts')['facts'] if f['label']=='Corrections pending')
            assert pending['value']==1
            probe_denial=denied(lambda:as_user('correction_probe',lambda:corr.approve_fees_correction(
                'desk-fees-probe-0001',creq['name'])))
            assert probe_denial=={'denied':'PermissionError'}, \
                'command access without the approver role must not approve'
            ra=sess['finance_officer'].post(base+'/api/method/toefl_house.finance.'
                'corrections.approve_fees_correction',json=dict(
                request_key='desk-fees-http-appr-01',request=creq['name']),timeout=40)
            assert ra.status_code==200,('approve over HTTP',ra.status_code,ra.text[:300])
            approved=ra.json()['message']
            assert approved['status']=='Posted' and approved['refunded_total']==gt2,approved
            rb=sess['finance_officer'].post(base+'/api/method/toefl_house.finance.'
                'corrections.approve_fees_correction',json=dict(
                request_key='desk-fees-http-appr-01',request=creq['name']),timeout=40)
            assert rb.status_code==200 and rb.json()['message']==approved, \
                'same key must replay the same receipt, not a second reversal'
            frappe.db.commit()  # end this transaction so the next reads take a
            # fresh snapshot: the approval was committed by the HTTP worker,
            # and a REPEATABLE-READ snapshot older than it would not see it.
            frappe.set_user('Administrator')
            assert int(frappe.db.get_value('Fees',fee2,'docstatus'))==2, \
                'approval must reverse via native cancellation'
            assert frappe.db.count('GL Entry',{'against_voucher':fee2,'is_cancelled':0})==0, \
                'an open receivable line may survive the cancellation'
            req_row=frappe.db.get_value(CREQ,creq['name'],['status','approved_by'],as_dict=True)
            assert req_row.status=='Posted' and req_row.approved_by==users['finance_officer'],req_row
            fin_post=desk_get('finance_manager','finance.work')
            csect=next(sect for sect in fin_post['sections'] if sect['id']=='corrections')
            crow2=next(i for i in csect['items'] if i['id']==creq['name'])
            assert crow2['status']=='Posted' and crow2.get('action') is None, \
                ('a posted correction must read as decided, buttonless',crow2)
            pending=next(f for f in next(sect for sect in fin_post['sections']
                if sect['id']=='facts')['facts'] if f['label']=='Corrections pending')
            assert pending['value']==0
            ops_post=desk_get('general_manager','operations.work')
            exc=next(sect for sect in ops_post['sections'] if sect['id']=='exceptions')
            assert creq['name'] not in {i['id'] for i in exc['items']}
            # denial path leaves the fee untouched, and a denial reopens the door
            req3=as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-deny-req-001',fdisc['fees'],'SYN denial path probe',26000.0))
            d3=as_user('finance_officer',lambda:corr.deny_fees_correction(
                'desk-fees-deny-run-01',req3['name']))
            assert d3['status']=='Denied'
            still=frappe.db.get_value('Fees',fdisc['fees'],['docstatus','outstanding_amount'],as_dict=True)
            assert int(still.docstatus)==1 and float(still.outstanding_amount)==26000.0,still
            req4=as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-redo-req-001',fdisc['fees'],'SYN re-request after denial',26000.0))
            as_user('finance_officer',lambda:corr.deny_fees_correction(
                'desk-fees-redo-deny-01',req4['name']))
            # HOSTILE PROBE for approval-time re-validation.
            #
            # Requesting and approving a correction are separate commands, so the
            # fee can change in between. Mutate the total out-of-band - db.set_
            # value bypasses the controller, which is exactly what an out-of-band
            # change looks like - and prove approval REFUSES rather than
            # cancelling the fee and reporting a stale refund. Without the
            # re-validation this posted a reversal whose reported amount no
            # longer matched the fee it reversed.
            race=as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-race-req-01',fdisc['fees'],'SYN approval race probe',26000.0))
            frappe.set_user('Administrator')
            frappe.db.set_value('Fees',fdisc['fees'],'grand_total',27500.0,update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_fees_correction(
                'desk-fees-race-appr-01',race['name']))),(
                'approval posted a refund against a fee whose total had changed')
            frappe.db.set_value('Fees',fdisc['fees'],'grand_total',26000.0,update_modified=False)
            frappe.db.commit()
            after=frappe.db.get_value('Fees',fdisc['fees'],['docstatus','grand_total'],as_dict=True)
            assert int(after.docstatus)==1 and float(after.grand_total)==26000.0,(
                'a refused approval left the fee in a changed state',after)
            assert frappe.db.get_value(CREQ,race['name'],'status')=='Requested',(
                'a refused approval must leave the request pending, not posted')
            assert frappe.db.count('GL Entry',{'against_voucher':fdisc['fees'],
                'is_cancelled':0})>0,('a refused approval reversed the receivable')
            as_user('finance_officer',lambda:corr.deny_fees_correction(
                'desk-fees-race-deny-01',race['name']))
            # HOSTILE PROBE 2: the correction window closing between the two
            # commands. Same shape as the total race, different invariant. The
            # request must be raised first - the window is checked at request
            # time too - then the posting date is moved out-of-band so the
            # window is shut by the time approval runs.
            win_fee=fdisc['fees']
            orig_posting=frappe.db.get_value('Fees',win_fee,'posting_date')
            win=as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-win-req-001',win_fee,'SYN window race probe',26000.0))
            frappe.set_user('Administrator')
            frappe.db.set_value('Fees',win_fee,'posting_date','2000-01-01',update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_fees_correction(
                'desk-fees-win-appr-01',win['name']))),(
                'approval posted a refund after the correction window had closed')
            frappe.db.set_value('Fees',win_fee,'posting_date',orig_posting,update_modified=False)
            frappe.db.commit()
            afterw=frappe.db.get_value('Fees',win_fee,['docstatus','posting_date'],as_dict=True)
            assert int(afterw.docstatus)==1 and str(afterw.posting_date)==str(orig_posting),(
                'a refused approval left the fee in a changed state',afterw)
            assert frappe.db.get_value(CREQ,win['name'],'status')=='Requested',(
                'a refused window-closure approval must leave the request pending, not posted')
            assert frappe.db.count('GL Entry',{'against_voucher':win_fee,
                'is_cancelled':0})>0,('a refused approval reversed the receivable')
            as_user('finance_officer',lambda:corr.deny_fees_correction(
                'desk-fees-win-deny-01',win['name']))
            # HOSTILE PROBE 3: the fee is no longer submitted between the two
            # commands. A cancelled or draft fee must not be cancelled again
            # by a stale approval. Restore the original docstatus so later
            # assertions about this fixture stay true.
            unsub=as_user('correction_probe',lambda:corr.request_fees_correction(
                'desk-fees-unsub-req-01',fdisc['fees'],'SYN unsubmitted race',26000.0))
            frappe.set_user('Administrator')
            orig_ds=int(frappe.db.get_value('Fees',fdisc['fees'],'docstatus'))
            frappe.db.set_value('Fees',fdisc['fees'],'docstatus',0,update_modified=False)
            frappe.db.commit()
            assert denied(lambda:as_user('finance_officer',lambda:corr.approve_fees_correction(
                'desk-fees-unsub-appr-01',unsub['name']))),(
                'approval posted a refund against a fee that is no longer submitted')
            frappe.db.set_value('Fees',fdisc['fees'],'docstatus',orig_ds,update_modified=False)
            frappe.db.commit()
            afteru=frappe.db.get_value('Fees',fdisc['fees'],['docstatus','outstanding_amount'],as_dict=True)
            assert int(afteru.docstatus)==1 and float(afteru.outstanding_amount)==26000.0,(
                'a refused unsubmitted-fee approval left the fee in a changed state',afteru)
            assert frappe.db.get_value(CREQ,unsub['name'],'status')=='Requested',(
                'a refused unsubmitted-fee approval must leave the request pending, not posted')
            assert frappe.db.count('GL Entry',{'against_voucher':fdisc['fees'],
                'is_cancelled':0})>0,('a refused approval reversed the receivable')
            as_user('finance_officer',lambda:corr.deny_fees_correction(
                'desk-fees-unsub-deny-01',unsub['name']))
            observed['fees_correction']={
                'target_fee':fee2,'amount':gt2,'request':creq['name'],
                'http_request_and_approve':True,'replay_identical_receipt':True,
                'partial_denied':True,'outsider_denied':True,'duplicate_open_denied':True,
                'dual_key_denied':probe_denial,'posted_and_reversed':True,
                'gl_open_rows_after':0,'desk_shows_named_fee_target':True,
                'desk_clears_after_posting':True,'denial_keeps_fee':True,
                'approval_revalidates_fee_total_and_refuses_stale':True,
                'approval_refuses_after_correction_window_closes':True,
                'approval_refuses_when_fee_is_no_longer_submitted':True,
                'redeny_allowed_after_denial':True,
                'note':'OD-RD-1 evidence only: ratification waits for the owner'}
            frappe.db.commit()
            return observed
        # Negative control for the Reception audience: merely holding the
        # Reception role must never bypass mandatory Branch assignment.
        # This synthetic operator receives its Branch only in the later
        # branch-isolation fixture and is intentionally unassigned here.
        def reception_missing_branch_denied():
            from toefl_house.desk import reception as reception_desk
            frappe.set_user('Administrator')
            assert not frappe.db.exists('User Permission',{
                'user':users['branch_a_staff'],'allow':'Branch'})
            return denied_because(
                lambda:as_user('branch_a_staff',lambda:reception_desk.work()),
                'needs an assigned Branch')
        check('reception-unassigned-branch-fails-closed',
              traced(reception_missing_branch_denied))
        check('role-desk-hosted-qualification',traced(desk_qualification))
        # Separate receipts preserve the projection checks above while proving
        # the browser-facing getpage HTTP wrapper for every native role Page.
        def qualify_role_page(page_name):
            label = ROLE_PAGE_CASES[page_name][0]
            with login(label) as session:
                role_page_identity(session, base, users[label])
                return role_page_api_observation(session, base, page_name, users[label])
        check('role-page-api-th-reception-desk', lambda: qualify_role_page('th-reception-desk'))
        check('role-page-api-th-academic-desk', lambda: qualify_role_page('th-academic-desk'))
        check('role-page-api-th-finance-desk', lambda: qualify_role_page('th-finance-desk'))
        check('role-page-api-th-operations-desk', lambda: qualify_role_page('th-operations-desk'))
        check('role-page-api-th-owner-cockpit', lambda: qualify_role_page('th-owner-cockpit'))
        check('role-page-api-th-academic-setup', lambda: qualify_role_page('th-academic-setup'))
        check('role-page-api-th-teacher-desk', lambda: qualify_role_page('th-teacher-desk'))
        check('role-page-api-th-configuration', lambda: qualify_role_page('th-configuration'))

        def configuration_http_positive():
            with login('course_owner') as session:
                role_page_identity(session, base, users['course_owner'])
                return configuration_http_observation(session, base, users['course_owner'])
        check('role-desk-configuration-http', traced(configuration_http_positive))

        def configuration_http_denials():
            denials = []
            labels = {user: label for label, user in users.items()}
            for user in CONFIGURATION_DENIED_USERS:
                session = requests.Session() if user == 'Guest' else login(labels[user])
                with session:
                    session.headers['Host'] = 'placement-test.localhost'
                    if user != 'Guest':
                        role_page_identity(session, base, user)
                    response = session.get(base + CONFIGURATION_API, headers={'Accept': 'application/json'},
                                           timeout=30, allow_redirects=False)
                    payload = response.json()
                    assert response.status_code == 403 and payload.get('exc_type') == 'PermissionError', (
                        'Configuration audience denial', user, response.status_code, payload.get('exc_type'))
                    assert not payload.get('docs') and not payload.get('script'), 'Configuration assets leaked on denial'
                    denials.append({'user': user, 'http_status': response.status_code, 'exc_type': payload.get('exc_type'),
                                    'docs': payload.get('docs') or [], 'message': payload.get('message')})
            observed = {'method': 'GET', 'endpoint': CONFIGURATION_API, 'denials': denials}
            validate_configuration_http(observed, denied=True)
            return observed
        check('role-desk-configuration-http-denials', traced(configuration_http_denials))

        def role_page_authorization():
            controls, denials = [], []
            labels = tuple(dict.fromkeys(case[0] for case in ROLE_PAGE_CASES.values())) + ('outsider', 'Guest')
            for label in labels:
                user = 'Guest' if label == 'Guest' else users[label]
                session = requests.Session() if label == 'Guest' else login(label)
                with session:
                    session.headers['Host'] = 'placement-test.localhost'
                    if label != 'Guest':
                        role_page_identity(session, base, user)
                    for page_name, (audience, _) in ROLE_PAGE_CASES.items():
                        if audience == label:
                            observed = role_page_api_observation(session, base, page_name, user)
                            controls.append({'page': page_name, 'user': user, 'http_status': 200,
                                             'returned_page': observed['docs'][0]['name']})
                            continue
                        response = session.get(base + ROLE_PAGE_API, params={'name': page_name},
                                               headers={'Accept': 'application/json'}, timeout=30, allow_redirects=False)
                        payload = response.json()
                        # A missing route, CSRF error or asset exception is not
                        # evidence that the Page audience gate worked.
                        assert response.status_code == 403 and payload.get('exc_type') == 'PermissionError', (
                            page_name, user, response.status_code, payload.get('exc_type'))
                        assert not payload.get('docs') and not payload.get('script'), (page_name, user, 'denied assets leaked')
                        denials.append({'page': page_name, 'user': user, 'http_status': response.status_code,
                                        'exc_type': payload['exc_type'], 'docs': payload.get('docs') or []})
            # Acting roles and an unlinked Instructor must still load their
            # authorized Page shell; projection identity is a separate check.
            for label, page_name in (('academic_scheduler', 'th-academic-desk'),
                                     ('finance_officer', 'th-finance-desk'),
                                     ('teacher_two', 'th-teacher-desk'),
                                     ('teacher_unlinked', 'th-teacher-desk')):
                with login(label) as session:
                    role_page_identity(session, base, users[label])
                    observed = role_page_api_observation(session, base, page_name, users[label])
                    controls.append({'page': page_name, 'user': users[label], 'http_status': 200,
                                     'returned_page': observed['docs'][0]['name']})
            return {'method': 'GET', 'endpoint': ROLE_PAGE_API, 'controls': controls, 'denials': denials}
        check('role-page-api-authorization', traced(role_page_authorization))

        def role_page_css_delivery():
            # Gunicorn alone does not serve /assets. An assembled-image static
            # frontend may be supplied explicitly; there is no local-file fallback.
            asset_base = os.environ.get('PLACEMENT_ASSET_BASE_URL', base)
            expected_css = Path(frappe.get_app_path('toefl_house', 'public', 'css', 'th_design_system.css')).read_bytes()
            with login('course_owner') as session:
                role_page_identity(session, base, users['course_owner'])
                return role_page_css_observation(session, asset_base, users['course_owner'], expected_css)
        check('role-page-css-delivery', traced(role_page_css_delivery))
        # ---- Branch isolation: the multi-branch operating rule (P1). ----
        # A staff user who carries a native User Permission on Branch is
        # scoped to that branch on every surface: the desk projection, the
        # document gate (controller hook), the list condition, and the
        # guarded-kind query. A user WITHOUT a Branch User Permission (HQ)
        # is unrestricted — the native User Permission semantics. Records
        # whose branch cannot be resolved are invisible to a scoped user
        # (fail closed). Administrator is never scoped.
        def branch_isolation():
            frappe.set_user('Administrator')
            import toefl_house.permissions as perm
            BR_A,BR_B='SYN-BR-A','SYN-BR-B'
            for b in (BR_A,BR_B):
                if not frappe.db.exists('Branch',b):
                    frappe.get_doc(dict(doctype='Branch',branch=b)).insert()
            grp,stu,app,dec,d0,enroll={}, {}, {}, {}, {}, {}
            # One full native journey per branch — every write through its
            # sanctioned command: released result -> branch-recorded
            # applicant -> approved, accepted, converted admission ->
            # submitted enrollment in a dedicated intake year -> the
            # branch's class through the teaching command (Student Group
            # writes are command-only; a direct insert is refused).
            # The journey runs in two phases: the native Student insert
            # that conversion performs sets the applicant 'Admitted',
            # moving it OUT of the reception funnel (which filters on
            # 'Applied'), so the funnel's branch-scoped desk surface is
            # proved while the applicant is still in the funnel — after
            # offer acceptance, before conversion. Each iteration re-sets
            # Administrator first: the previous iteration's last journey
            # step runs as its acting role, and the Academic Year insert
            # below is a direct write. The two intake years are dedicated:
            # no other fixture enrolls in them, so each branch's class
            # roster is exactly its one student.
            sd=frappe.utils.today(); ed=frappe.utils.add_days(sd,14)
            plan=(('A',BR_A,'SYN-AY-2031','branch_candidate_a'),
                  ('B',BR_B,'SYN-AY-2032','branch_candidate_b'))
            for tail,b,year,cand in plan:
                t=tail.lower()
                frappe.set_user('Administrator')
                if not frappe.db.exists('Academic Year',year):
                    y=year.split('-')[-1]
                    frappe.get_doc(dict(doctype='Academic Year',academic_year_name=year,
                        year_start_date=y+'-01-01',
                        year_end_date=y+'-12-31')).insert()
                rel=release_for(cand,'br_pipe_'+t)
                app[tail]=as_user('officer',lambda:adm.record_applicant(
                    'br_app_'+t+'_000000001',rel['decision'],
                    'SYNTHETIC Branch '+tail,cat['program'],year,b))['name']
                d0[tail]=as_user('officer',lambda:adm.create_admission(
                    'br_adm_'+t+'_0000000001',app[tail],rel['decision']))
                as_user('admissions_reviewer',lambda:adm.review_admission(
                    'br_rev_'+t+'_0000000001',d0[tail]['name'],1))
                as_user('approver',lambda:adm.decide_admission(
                    'br_dec_'+t+'_0000000001',d0[tail]['name'],2,'Approved',REASON))
                as_user('officer',lambda:adm.accept_offer(
                    'br_acc_'+t+'_0000000001',d0[tail]['name'],3))
            frappe.db.commit()
            # Direct User Permission write: run it as Administrator (the
            # phase-1 loop above ended with the officer role of branch B's
            # offer acceptance).
            frappe.set_user('Administrator')
            for label,b in (('branch_a_staff',BR_A),('branch_b_staff',BR_B)):
                if not frappe.db.exists('User Permission',
                        {'user':users[label],'allow':'Branch','for_value':b}):
                    frappe.get_doc(dict(doctype='User Permission',
                        user=users[label], allow='Branch', for_value=b)).insert()
            frappe.db.commit(); frappe.clear_cache()
            # 0) Funnel surface over HTTP — while the applicants are still
            #    'Applied' (conversion sets 'Admitted' and leaves the
            #    funnel, which filters on 'Applied'): each one-Branch
            #    receptionist sees only their branch's people; the
            #    explicitly *two*-Branch receptionist sees both.
            sessA=login('branch_a_staff');sessB=login('branch_b_staff');sessHQ=login('receptionist')
            # BRISO DIAG: capture the exact state so a failure is self-
            # explaining (rows, in-process reads as the scoped user, and the
            # raw HTTP payloads) instead of another empty-set mystery.
            diag=[]
            diag.append(('site',getattr(frappe.local,'site',None)))
            diag.append(('base',base))
            diag.append(('applied_rows',frappe.db.sql(
                "select name,application_status,th_branch from `tabStudent Applicant` "
                "where application_status='Applied' order by creation limit 12",as_dict=True)))
            diag.append(('appA_row',frappe.db.get_value(
                'Student Applicant',app['A'],['application_status','th_branch'],as_dict=True)))
            diag.append(('appB_row',frappe.db.get_value(
                'Student Applicant',app['B'],['application_status','th_branch'],as_dict=True)))
            frappe.set_user(users['branch_a_staff'])
            try:
                diag.append(('inproc_scoped',frappe.get_all(
                    'Student Applicant',
                    filters={'application_status':'Applied','th_branch':('in',[BR_A])},
                    fields=['name','application_status','th_branch'])))
            except Exception as e:
                diag.append(('inproc_scoped_error',repr(e)))
            try:
                diag.append(('inproc_unscoped',frappe.get_all(
                    'Student Applicant',filters={'application_status':'Applied'},
                    fields=['name','th_branch'])))
            except Exception as e:
                diag.append(('inproc_unscoped_error',repr(e)))
            frappe.set_user('Administrator')
            def people(sess,cap=None):
                r=sess.get(base+'/api/method/toefl_house.desk.reception.work',timeout=30)
                if cap is not None:
                    cap.append(('status',r.status_code))
                    cap.append(('keys',sorted(r.json().keys())))
                p=r.json()['message']
                if isinstance(p,str):
                    if cap is not None:
                        cap.append(('message_text',p[:500]))
                    return set()
                items=next(s for s in p['sections'] if s['id']=='people')['items']
                if cap is not None:
                    cap.append(('items',items[:6]))
                return {i['id'] for i in items}
            capA=[];capB=[];capHQ=[]
            pa=people(sessA,capA);pb=people(sessB,capB);phq=people(sessHQ,capHQ)
            diag.append(('httpA',capA));diag.append(('httpB',capB));diag.append(('httpHQ',capHQ))
            assert app['A'] in pa and app['B'] not in pa,(pa,pb,phq,diag)
            assert app['B'] in pb and app['A'] not in pb,(pa,pb)
            assert app['A'] in phq and app['B'] in phq,phq
            # Phase 2: complete the journeys — conversion (the native
            # Student insert sets the applicant 'Admitted'), enrollment,
            # and the branch's class through the teaching command.
            for tail,b,year,cand in plan:
                t=tail.lower()
                conv=as_user('approver',lambda:adm.convert_applicant(
                    'br_conv_'+t+'_0000000001',d0[tail]['name'],4))
                assert conv['native_student'],conv
                enroll[tail]=as_user('enrollment_officer',lambda:enr.enroll_in_program(
                    'br_enr_'+t+'_0000000001',d0[tail]['name']))['program_enrollment']
                g=as_user('teaching_scheduler',lambda:tea.create_student_group(
                    'br_grp_'+t+'_0000000001','SYN-BR-CLASS-'+tail,
                    cat['program'],year,'',1,sd,ed,'On-site',b))
                assert g['name']=='SYN-BR-CLASS-'+tail and g['students']==1,g
                grp[tail]=g['name']; stu[tail]=conv['native_student']; dec[tail]=d0[tail]['name']
            frappe.db.commit()
            # The positive Reception contract must use a genuinely branched
            # Student, not the legacy branchless intake excluded above.
            # Verify actual HTTP lookup with the one-Branch staff identities
            # and the explicitly two-Branch receptionist, without bypasses.
            lookup_sessions={'A':sessA,'B':sessB,'AB':sessHQ}
            for viewer,owns in (('A',('A',)),('B',('B',)),('AB',('A','B'))):
                for student_branch in ('A','B'):
                    student_name=frappe.db.get_value(
                        'Student',stu[student_branch],'student_name')
                    reply=lookup_sessions[viewer].get(
                        base+'/api/method/toefl_house.desk.reception.lookup',
                        params={'query':student_name},timeout=30)
                    assert reply.status_code==200,(viewer,reply.status_code,reply.text[:300])
                    message=reply.json()['message']
                    matched={item['id']:item for item in message['students']}
                    student_id=stu[student_branch]
                    if student_branch in owns:
                        assert student_id in matched,(viewer,student_branch,matched)
                        assert matched[student_id]['stage'] in (
                            'Class planned',
                            'Class assigned, schedule pending',
                            'Class assigned, sessions scheduled',
                            'Class assigned, timetable needs review'),matched[student_id]
                    else:
                        assert student_id not in matched,(
                            'Cross-Branch Reception lookup leaked student',
                            viewer,student_branch,matched)
            # 1) Document gate on the real rows (controller hook semantics,
            #    including the roster join). Scoped staff see their own
            #    branch only; the unscoped control sees both.
            for label,own,other in (('branch_a_staff','A','B'),('branch_b_staff','B','A')):
                u=users[label]
                assert perm.branch_has_permission(frappe.get_doc('Student',stu[own]),'read',user=u)
                assert not perm.branch_has_permission(frappe.get_doc('Student',stu[other]),'read',user=u)
                assert perm.branch_has_permission(frappe.get_doc('Student Group',grp[own]),'read',user=u)
                assert not perm.branch_has_permission(frappe.get_doc('Student Group',grp[other]),'read',user=u)
                assert perm.branch_has_permission(frappe.get_doc('Student Applicant',app[own]),'read',user=u)
                assert not perm.branch_has_permission(frappe.get_doc('Student Applicant',app[other]),'read',user=u)
                # The guarded kind composes the role rule AND the branch rule.
                assert perm.has_permission(frappe.get_doc(adm.DECISION_DT,dec[own]),'read',user=u)
                assert not perm.has_permission(frappe.get_doc(adm.DECISION_DT,dec[other]),'read',user=u)
            u=users['officer']
            assert perm.branch_has_permission(frappe.get_doc('Student',stu['A']),'read',user=u)
            assert perm.branch_has_permission(frappe.get_doc('Student',stu['B']),'read',user=u)
            assert perm.branch_query_student(user=u)=='1=1'
            # 2) List conditions against the real tables.
            q=perm.branch_query_student(user=users['branch_a_staff'])
            assert "'SYN-BR-A'" in q and "'SYN-BR-B'" not in q
            rows=[r[0] for r in frappe.db.sql("select name from `tabStudent` where "+q,as_list=True)]
            assert stu['A'] in rows and stu['B'] not in rows,(rows)
            qd=perm.query('admission_decision',user=users['branch_a_staff'])
            assert "'SYN-BR-A'" in qd and "'SYN-BR-B'" not in qd
            names=[r[0] for r in frappe.db.sql("select name from `tabTH Admission Decision` where "+qd,as_list=True)]
            assert dec['A'] in names and dec['B'] not in names,(names)
            return {'branches':2,'scoped_staff':2,'hq_controls':2,'surfaces_proved':3,
                    'fixture_students':stu,'fixture_enrollments':enroll,
                    'fixture_years':{'A':'SYN-AY-2031','B':'SYN-AY-2032'}}
        branch_fixture=check('branch-isolation-multi-branch-operating-rule',traced(branch_isolation))
        # --- S6 obs-engineering-layer: the health surface, in process ---
        # The GM desk and owner cockpit project native scheduler facts. This
        # pins the audience gate (including the Administrator refusal), the
        # count-and-identity-only shape, and the receiver boundary: alert
        # conditions are generated facts with no delivery target anywhere.
        def desk_observability():
            ops_work=frappe.get_attr('toefl_house.desk.operations.work')
            own_work=frappe.get_attr('toefl_house.desk.owner.cockpit')
            frappe.set_user('Administrator')
            assert denied(lambda:ops_work()),'Administrator opened the operations desk'
            assert denied(lambda:as_user('academic_manager',ops_work)),'Academic Manager opened the operations desk'
            assert denied(lambda:as_user('general_manager',own_work)),'General Manager opened the owner cockpit'
            assert denied(lambda:as_user('outsider',ops_work)),'outsider opened the operations desk'
            ops=as_user('general_manager',ops_work);frappe.set_user('Administrator')
            items=next(s for s in ops['sections'] if s['id']=='health')['items']
            facts={f['label']:f['value'] for f in next(s for s in ops['sections'] if s['id']=='health-facts')['facts']}
            assert facts['Application answers']=='Yes',facts
            assert all(isinstance(facts[label],int) for label in (
                'Unseen error rows','Failed background jobs','Workers observed',
                'Stopped scheduled job types','Failed scheduled runs')),facts
            for item in items:
                assert set(item)=={'id','person','detail','status','stage','stage_definition',
                                   'next','next_role','waiting_since'},(item['id'],sorted(item))
            privacy = validate_health_projection(items, health_privacy_controls['private_values'])
            conds=[i for i in items if i['id'].startswith('condition:')]
            own=as_user('course_owner',own_work);frappe.set_user('Administrator')
            ofacts={f['label']:f['value'] for f in next(s for s in own['sections'] if s['id']=='health')['facts']}
            assert ofacts=={k:facts[k] for k in ofacts},('owner counts must equal the GM counts',ofacts,facts)
            return {'gm_health_items':len(items),'conditions':len(conds),'privacy':privacy,
                    'receiver_keys_present':False,'private_trace_body_present':False,
                    'administrator_refused':True,'owner_counts_match_gm':True}
        check('role-desk-observability-hosted',traced(desk_observability))
        # --- S6 teacher-daily-use: assigned-only projection, in process ---
        # Identity resolves through the native chain only; the desk shows the
        # linked instructor's assignments and rosters, names the missing link
        # otherwise, and carries no money — contract rows are identity facts.
        def desk_teacher():
            work=frappe.get_attr('toefl_house.desk.teacher.work')
            frappe.set_user('Administrator')
            frappe.db.set_value('Employee',cfx['emps']['One'],'user_id',users['teacher_one'])
            frappe.db.set_value('Employee',cfx['emps']['Two'],'user_id',users['teacher_two'])
            frappe.db.commit()
            assert denied(lambda:as_user('outsider',work)),'outsider opened the teacher desk'
            assert denied(lambda:as_user('receptionist',work)),'receptionist opened the teacher desk'
            assert denied(lambda:as_user('teaching_scheduler',work)),'scheduler opened the teacher desk'
            one=as_user('teacher_one',work);frappe.set_user('Administrator')
            two=as_user('teacher_two',work);frappe.set_user('Administrator')
            persons=lambda p:{i['person'] for i in next(s for s in p['sections'] if s['id']=='classes')['items']}
            assert persons(one)=={GRP_A},sorted(persons(one))
            assert persons(two)=={GRP_B},sorted(persons(two))
            students=lambda p:{i['id'] for i in next(s for s in p['sections'] if s['id']=='students')['items']}
            assert students(one)==set(groupA['roster']),sorted(students(one))
            assert students(two)==set(groupB['roster']),sorted(students(two))
            assert outsider_stu not in students(one) and outsider_stu not in students(two), \
                'an off-roster learner leaked onto a teacher desk'
            pay=next(s for s in one['sections'] if s['id']=='compensation')['items']
            assert pay,('the linked instructor holds a contract; the desk must say so')
            for item in pay:
                assert set(item)=={'id','person','detail','status','stage','stage_definition',
                                   'next','next_role','waiting_since'},(item['id'],sorted(item))
            assert 'does not calculate' in json.dumps(pay,default=str),'compensation must state its no-calculation boundary'
            unl=as_user('teacher_unlinked',work);frappe.set_user('Administrator')
            assert {s['id'] for s in unl['sections']}=={'classes','today'}
            assert 'not linked to an instructor record' in json.dumps(unl)
            return {'teacher_one_classes':sorted(persons(one)),'teacher_two_classes':sorted(persons(two)),
                    'rosters_assigned_only':True,'off_roster_excluded':outsider_stu,
                    'compensation_rows':len(pay),'unlinked_empty_state':True}
        check('role-desk-teacher-hosted',traced(desk_teacher))
        def ended_assignment_revokes_desk_and_command():
            # Real native rows, synthetic read clock: the assignment ended on
            # its recorded inclusive date and must no longer authorize tomorrow.
            import toefl_house.desk.teacher as teacher_desk
            frappe.set_user('Administrator')
            end=str(frappe.db.get_value('TH Teaching Assignment',afacts['assignments']['a3'],'effective_end'))
            later=frappe.utils.add_days(end,1)
            with patch.object(teacher_desk,'today',return_value=later):
                payload=as_user('teacher_two',teacher_desk.work)
            visible={i['person'] for s in payload['sections'] if s['id']=='classes' for i in s['items']}
            assert GRP_B not in visible,('expired class remained visible',visible)
            frappe.set_user('Administrator')
            session=frappe.db.get_value('Course Schedule',schedB['name'],
                ['student_group','instructor','schedule_date'],as_dict=True)
            with patch.object(frappe.utils,'today',return_value=later):
                denied(lambda:tea._require_own_instructor_session(users['teacher_two'],session,schedB['name']))
            return {'expired_class_hidden':True,'expired_command_denied':True,'clock':'synthetic'}
        check('teacher-ended-assignment-revokes-access',traced(ended_assignment_revokes_desk_and_command))
        def instructor_attendance_own_vs_cross():
            # Two native Employee->Instructor links, two real Course Schedule
            # rows, two separate class assignments, one Instructor-only role.
            # The existing Attendance Recorder command must still refuse
            # teachers who have not separately been granted that broad role.
            frappe.set_user('Administrator')
            stu_b=groupB['roster'][0]
            before=frappe.db.count('Student Attendance')
            assert denied(lambda:as_user('teacher_two',lambda:
                tea.record_attendance('own_att_broad_role_01',
                    schedB['name'],{stu_b:'Present'}))),(
                        'Instructor gained generic Attendance Recorder authority')
            assert denied(lambda:as_user('teacher_one',lambda:
                tea.record_instructor_attendance('own_att_cross_a_01',
                    schedB['name'],{stu_b:'Present'}))),(
                        'Teacher One recorded Teacher Two class')
            assert denied(lambda:as_user('teacher_unlinked',lambda:
                tea.record_instructor_attendance('own_att_unlinked_01',
                    schedB['name'],{stu_b:'Present'}))),(
                        'Unlinked instructor recorded attendance')
            assert frappe.db.count('Student Attendance')==before,(
                'Denied cross-class attendance mutated native records')
            result=as_user('teacher_two',lambda:
                tea.record_instructor_attendance('own_att_positive_b_01',
                    schedB['name'],{stu_b:'Present'}))
            assert result['marked']==1 and result['course_schedule']==schedB['name'],result
            mark=frappe.db.get_value('Student Attendance',result['records'][stu_b],
                ['student','status','docstatus','course_schedule'],as_dict=True)
            assert mark.student==stu_b and mark.status=='Present' and int(mark.docstatus)==1
            from toefl_house.desk.teacher import work as teacher_work
            partial=as_user('teacher_two',teacher_work)
            session_item=next(i for section in partial['sections']
                if section['id']=='sessions' for i in section['items']
                if i['id']==schedB['name'])
            pending={i['student'] for i in session_item['action']['args']['roster']}
            assert pending==set(groupB['roster'])-{stu_b},sorted(pending)
            assert session_item['next_role']=='Instructor'
            old=frappe.db.count('Student Attendance')
            repeated=as_user('teacher_two',lambda:
                tea.record_instructor_attendance('own_att_positive_b_01',
                    schedB['name'],{stu_b:'Present'}))
            assert repeated==result and frappe.db.count('Student Attendance')==old
            assert denied(lambda:as_user('teacher_two',lambda:
                tea.record_instructor_attendance('own_att_duplicate_01',
                    schedB['name'],{stu_b:'Absent'}))),(
                        'Duplicate teacher attendance accepted')
            frappe.set_user('Administrator')
            op=frappe.db.get_value(api.OP,digest(['record_instructor_attendance',
                'own_att_positive_b_01']),['actor','kind','status'],as_dict=True)
            assert op and op.actor==users['teacher_two'] and op.status=='Complete'
            assert op.kind=='record_instructor_attendance'
            return {'own_session_native_mark':True,'another_teacher_denied':True,
                    'unlinked_denied':True,'generic_role_not_granted':True,
                    'idempotent_receipt':True,'native_audit':True,
                    'partial_roster_remains_actionable':True}
        check('teacher-instructor-own-attendance-and-cross-class-denials',
              traced(instructor_attendance_own_vs_cross))
        def five_role_business_walkthrough():
            """Five independent real HTTP sessions with populated native data.

            Every user opens their own installed Frappe Page AND calls their
            own role Desk endpoint over HTTP. We check actual underlying
            populated Fees/student/teacher fixtures, then try accessing
            another role's endpoint. This is NOT a claim of physical Windows
            or completed client-side Chromium interaction.
            """
            cases=(
                ('receptionist','th-reception-desk','people',
                 'toefl_house.desk.finance.work'),
                ('finance_manager','th-finance-desk','outstanding',
                 'toefl_house.desk.owner.cockpit'),
                ('general_manager','th-operations-desk','staffing',
                 'toefl_house.desk.finance.work'),
                ('teacher_one','th-teacher-desk','students',
                 'toefl_house.desk.finance.work'),
                ('course_owner','th-owner-cockpit','tuition',
                 'toefl_house.desk.teacher.work'),
            )
            report={}
            for label,page,section_id,foreign_api in cases:
                with login(label) as session:
                    role_page_identity(session,base,users[label])
                    role_page_api_observation(session,base,page,users[label])
                    own_api=ROLE_PAGE_CASES[page][1]
                    response=session.get(base+'/api/method/'+own_api,
                        headers={'Accept':'application/json'},
                        timeout=40,allow_redirects=False)
                    assert response.status_code==200,(label,'own role desk',response.status_code)
                    payload=response.json().get('message')
                    assert isinstance(payload,dict) and payload.get('desk')==page,(label,'desk identity')
                    sections=payload.get('sections') or []
                    target=next((x for x in sections if x.get('id')==section_id),None)
                    assert target,(label,'business section not rendered',section_id)
                    # A branch-scoped Reception funnel is legitimately
                    # EMPTY after its own applicants have been admitted:
                    # do not demand visibility of older branchless intake.
                    # Prove real business data through the live scoped Student
                    # lookup instead. Finance and Teacher queues still require
                    # populated items for their own separate qualifications.
                    reception_verified=[]
                    if label=='receptionist':
                        for tail,student_id in branch_fixture['fixture_students'].items():
                            student_name=frappe.db.get_value(
                                'Student',student_id,'student_name')
                            lookup=session.get(
                                base+'/api/method/toefl_house.desk.reception.lookup',
                                params={'query':student_name},timeout=40)
                            assert lookup.status_code==200,(
                                'reception populated student lookup',tail,
                                lookup.status_code,lookup.text[:250])
                            data=lookup.json().get('message')
                            students=(data or {}).get('students') or []
                            selected=next((row for row in students
                                           if row.get('id')==student_id),None)
                            assert selected,(
                                'authorized Branch student missing from Reception',
                                tail,student_id,students)
                            reception_verified.append(student_id)
                        assert len(reception_verified)==2,reception_verified
                    elif label in ('finance_manager','teacher_one'):
                        assert target.get('items'),(
                            label,section_id,'empty despite native fixture data')
                    stranger=session.get(base+'/api/method/'+foreign_api,
                        headers={'Accept':'application/json'},timeout=40,
                        allow_redirects=False)
                    assert stranger.status_code==403,(label,'cross-desk data leak',stranger.status_code)
                    assert stranger.json().get('exc_type')=='PermissionError',(
                        label,'cross-desk must fail by native permission')
                    report[label]={'own_page':page,'role_http':200,
                        'business_section':section_id,
                        'native_rows':len(target.get('items') or []),
                        'authorized_branch_students_verified':len(reception_verified),
                        'cross_role_denied':True}
            frappe.set_user('Administrator')
            assert frappe.db.count('Fees',{'docstatus':1})>=1,'populated native Finance ledger missing'
            assert frappe.db.count('Student Group')>=2,'native cohorts missing'
            return {'isolation':'synthetic real-site HTTP', 'roles':report,
                    'native_records_used':True,
                    'browser_chromium_physical_windows_not_claimed':True}
        check('five-role-populated-native-http-journey',
              traced(five_role_business_walkthrough))
        # --- S6/S9 broad-isolation matrix: two branches, two students, all
        # surfaces. Each cell names its enforcement layer, proven at runtime:
        # desk RPCs gate on audience; native list/REST gate on role read plus
        # user permissions; export gates on the native export bit (pinned
        # frappe 988e54f reportview._export_query: same DatabaseQuery layer
        # as list, then can_export); print gates on print permission; reports
        # gate on the report role table. Three honest boundaries fall out and
        # are asserted, not hidden: the native list and the desk projection
        # arrive at the same own-branch rows by different paths — the list
        # through the native conditions (role + non-strict user-permissions
        # + this app's strict branch hook, ANDed), the desk through its own
        # elevated scope filters (the viewer's Branch User Permission field
        # filter plus the branch-chain name filters, on top of a raw read
        # that ignores the native conditions); the Student master has no
        # branch field, so the branch rule resolves through the active roster
        # chain — a branch-scoped teacher sees exactly the own-branch
        # rostered learners while a branch-unscoped teacher stays role-wide;
        # and the native non-strict user-permission shape is pinned at the
        # document level, where the app's strict list hook cannot reach, so
        # the exact-scoping cell runs between two populated branches.
        def desk_isolation_matrix():
            frappe.set_user('Administrator')
            # Reuse the two separately admitted/enrolled branch journeys.
            # Never put the same learners into both branches just to populate
            # the matrix: the roster command now refuses that unsafe fixture.
            IA,IB='SYN-GRP-ISOL-A','SYN-GRP-ISOL-B'
            branch_students=branch_fixture['fixture_students']
            branch_years=branch_fixture['fixture_years']
            start=frappe.utils.today();end=frappe.utils.add_days(start,14)
            for tail,group in (('A',IA),('B',IB)):
                as_user('teaching_scheduler',lambda:tea.create_student_group(
                    'isol_group_'+tail.lower()+'_0000001',group,cat['program'],branch_years[tail],'',
                    1,start,end,branch='SYN-BR-'+tail,students=[branch_students[tail]]))
            frappe.set_user('Administrator')
            assert frappe.db.get_value('Student Group',IA,'th_branch')=='SYN-BR-A'
            assert frappe.db.get_value('Student Group',IB,'th_branch')=='SYN-BR-B'
            # Writes and cached command receipts must obey the same native
            # Branch User Permission after it is added or changed.
            scheduler_scope=frappe.get_doc(dict(doctype='User Permission',
                user=users['teaching_scheduler'],allow='Branch',
                for_value='SYN-BR-A')).insert()
            frappe.db.commit()
            try:
                own_replay=as_user('teaching_scheduler',lambda:tea.create_student_group(
                    'isol_group_a_0000001',IA,cat['program'],branch_years['A'],'',
                    1,start,end,branch='SYN-BR-A',students=[branch_students['A']]))
                assert own_replay['name']==IA
                for key,group in (('isol_group_b_0000001',IB),
                                  ('isol_foreign_write_0001','SYN-ISOL-DENIED')):
                    try:
                        as_user('teaching_scheduler',lambda:tea.create_student_group(
                            key,group,cat['program'],branch_years['B'],'',
                            1,start,end,branch='SYN-BR-B',students=[branch_students['B']]))
                    except frappe.PermissionError:
                        pass
                    else:
                        raise AssertionError('foreign branch write or receipt escaped scope')
                frappe.set_user('Administrator')
                assert not frappe.db.exists('Student Group','SYN-ISOL-DENIED')
            finally:
                frappe.set_user('Administrator')
                frappe.delete_doc('User Permission',scheduler_scope.name)
                frappe.db.commit()
            up=frappe.get_doc(dict(doctype='User Permission',user=users['teacher_two'],
                allow='Branch',for_value='SYN-BR-A')).insert()
            frappe.db.commit()
            try:
                # LIST shape for a branch-scoped viewer: the native list
                # conditions are ANDed — the native non-strict
                # user-permission condition (ifnull(th_branch,'')='' or
                # th_branch in own) and this app's own
                # permission_query_conditions hook (strict th_branch in
                # own). The hook dominates the intersection, so the class
                # list is exactly the own-branch classes: branchless
                # classes are management/HQ content, hidden here.
                pre={r['name'] for r in as_user('teacher_two',lambda:frappe.get_list(
                    'Student Group',fields=['name'],limit_page_length=100))}
                frappe.set_user('Administrator')
                own_group={r['name'] for r in frappe.get_all('Student Group',
                    filters={'th_branch':'SYN-BR-A'},fields=['name'],
                    limit_page_length=100)}
                assert pre==own_group and IA in pre and IB not in pre, \
                    ('branch-scoped class list is not exactly the own-branch classes',
                     sorted(pre),sorted(own_group))
                # The native non-strict user-permission shape, pinned at the
                # native layer where the app hook cannot reach — the
                # document-level native check (pinned frappe 988e54f
                # permissions.has_user_permission: an empty link value skips
                # the user-permission check unless
                # apply_strict_user_permissions).
                assert not frappe.db.get_single_value(
                    'System Settings','apply_strict_user_permissions'), \
                    'the production-default non-strict mode changed'
                assert frappe.permissions.has_user_permission(
                    frappe.get_doc('Student Group',GRP_A),user=users['teacher_two']), \
                    'native non-strict shape changed: a branchless class is hidden at the document level'
                assert not frappe.permissions.has_user_permission(
                    frappe.get_doc('Student Group',IB),user=users['teacher_two']), \
                    'a far-branch class is visible at the document level'
                # The branchless fixtures then take the far branch, so the
                # scoping cell below proves exact isolation between two
                # populated branches on the production-default mode.
                for g in (GRP_A,GRP_B,GRP_C,GRP_D,GRP_HTTP):
                    frappe.db.set_value('Student Group',g,'th_branch','SYN-BR-B')
                frappe.db.commit()
                # LIST: role read + branch user-permission scope the native list.
                listed={r['name'] for r in as_user('teacher_two',lambda:frappe.get_list(
                    'Student Group',fields=['name'],limit_page_length=100))}
                frappe.set_user('Administrator')
                assert listed==own_group and IA in listed and IB not in listed, \
                    ('branch user-permission did not scope the native class list',sorted(listed))
                # ELEVATED PROJECTION: the desk seam (project_rows) is an
                # elevated raw read — frappe.get_all ignores the role,
                # user-permission and hook conditions that scope the native
                # list — and re-applies branch scope itself through the
                # viewer's Branch User Permission field filter (scope
                # filters) and the branch-chain name filters. Probed here
                # through the seam itself, not through a bare get_all.
                proj=frappe.get_attr('toefl_house.desk.project_rows')
                unscoped={r['name'] for r in as_user('teacher_two',lambda:proj(
                    'teacher','Student Group',['name'],limit=100))}
                frappe.set_user('Administrator')
                assert unscoped==own_group and IA in unscoped and IB not in unscoped, \
                    ('the desk projection seam escaped the branch rule',sorted(unscoped))
                # DESK: after the branch reassignment, the teacher's only
                # standing assignment is the far-branch class — and it must
                # not reach the desk. The assignment join is branch-scoped
                # through its own chain filter, and the projection scope
                # filters the class rows the same way (own-branch desk
                # visibility is already proved end to end by the
                # branch-isolation reception cell above).
                twork=frappe.get_attr('toefl_house.desk.teacher.work')
                two=as_user('teacher_two',twork);frappe.set_user('Administrator')
                tclasses={i['person'] for i in next(s for s in two['sections'] if s['id']=='classes')['items']}
                assert not tclasses and GRP_B not in tclasses, \
                    ('a far-branch assigned class reached the teacher desk',sorted(tclasses))
                # STUDENT MASTER: the Student doctype has no branch field —
                # the branch rule resolves through the active roster chain.
                # A branch-scoped teacher sees exactly the own-branch
                # rostered learners; a teacher without a Branch User
                # Permission stays role-wide.
                own_roster={r['student'] for r in frappe.get_all(
                    'Student Group Student',filters={'parent':IA,'active':1},fields=['student'])}
                stlisted={r['name'] for r in as_user('teacher_two',lambda:frappe.get_list(
                    'Student',fields=['name'],limit_page_length=200))}
                frappe.set_user('Administrator')
                assert own_roster and own_roster<=stlisted and outsider_stu not in stlisted, \
                    ('roster-chain student scope wrong',sorted(own_roster),sorted(stlisted))
                stwide={r['name'] for r in as_user('teacher_one',lambda:frappe.get_list(
                    'Student',fields=['name'],limit_page_length=200))}
                frappe.set_user('Administrator')
                assert {stu1,stu2,outsider_stu}<=stwide, \
                    ('native student list narrowed for a branch-unscoped user',sorted(stwide))
                tstudents={i['id'] for i in next(s for s in two['sections'] if s['id']=='students')['items']}
                assert not tstudents and outsider_stu not in tstudents, \
                    ('the desk roster leaked rows without a branch-visible assignment',sorted(tstudents))
                # REST: own-branch reads, cross-branch refused, outsider and
                # guest refused outright.
                s2=login('teacher_two');so=login('outsider')
                r=s2.get(base+'/api/resource/Student Group/'+IA,timeout=30)
                assert r.status_code==200 and r.json()['data']['name']==IA,('own-branch class unread over REST',r.status_code,r.text[:200])
                http_denied(s2.get(base+'/api/resource/Student Group/'+IB,timeout=30))
                http_denied(so.get(base+'/api/resource/Student Group/'+IA,timeout=30))
                http_denied(requests.get(base+'/api/resource/Student Group/'+IA,
                    headers={'Host':'placement-test.localhost'},timeout=30))
                # EXPORT: the export bit gates beyond read. Finance holds it
                # on Fees; Instructor reads classes but may not export them.
                # Fresh logins only: the module-level sessions predate the
                # revocation/restore probes and are denied as stale by design
                # (same rule as desk_qualification's hermetic sess above).
                sfin=login('finance_officer')
                fields_fee=json.dumps(['`tabFees`.`name`'])
                ex=sfin.post(base+'/api/method/frappe.desk.reportview.export_query',
                    json={'doctype':'Fees','fields':fields_fee,'file_format_type':'CSV'},timeout=60)
                # The CSV header carries field LABELS ("ID" for `name`), not
                # fieldnames — proven at runtime. The cell proves the
                # export bit (200 here, denied below), not column exactness.
                assert ex.status_code==200 and len(ex.content)>0 and b'"ID"' in ex.content[:60] \
                    and ex.content.count(b'\r\n')>=2, \
                    ('finance export of the fee register failed',ex.status_code,ex.text[:200])
                http_denied(so.post(base+'/api/method/frappe.desk.reportview.export_query',
                    json={'doctype':'Fees','fields':fields_fee,'file_format_type':'CSV'},timeout=60))
                http_denied(s2.post(base+'/api/method/frappe.desk.reportview.export_query',
                    json={'doctype':'Student Group','fields':json.dumps(['`tabStudent Group`.`name`']),
                          'file_format_type':'CSV'},timeout=60))
                # PRINT: no print authority, no printable.
                assert denied(lambda:as_user('outsider',lambda:frappe.get_attr(
                    'frappe.utils.print_format.download_pdf')('Student Group',IA))), \
                    'outsider printed a class roster'
                frappe.set_user('Administrator')
                # REPORT: the register role table gates execution.
                run_report=frappe.get_attr('frappe.desk.query_report.run')
                as_user('finance_officer',lambda:run_report('TH Tuition Billing Register'))
                frappe.set_user('Administrator')
                assert denied(lambda:as_user('invigilator',lambda:run_report('TH Tuition Billing Register'))), \
                    'a non-audience role executed the tuition register'
                frappe.set_user('Administrator')
                # DESK RPC: every desk answers its audience and refuses the rest.
                msess={label:login(label) for label in ('receptionist','academic_manager','finance_manager',
                    'general_manager','course_owner','teacher_one','teacher_unlinked','outsider')}
                AUD={'reception.work':{'receptionist'},'academic.work':{'academic_manager'},
                     'finance.work':{'finance_manager'},'operations.work':{'general_manager'},
                     'owner.cockpit':{'course_owner'},'setup.work':{'course_owner'},
                     'teacher.work':{'teacher_one','teacher_unlinked'}}
                cells=0
                for method,aud in AUD.items():
                    for label,s in msess.items():
                        r=s.get(base+'/api/method/toefl_house.desk.'+method,timeout=30)
                        if label in aud:
                            assert r.status_code==200,(method,label,r.status_code,r.text[:200]);cells+=1
                        else:http_denied(r)
                return {'branch_groups':[IA,IB],'native_list_scoped_to_branch':sorted(listed),
                        'desk_path_branch_scoped':sorted(tclasses),
                        'student_master_roster_chained':sorted(stlisted),
                        'student_master_role_wide_unscoped':sorted(stwide),
                        'off_roster_excluded_from_desk':outsider_stu,
                        'rest_allow_deny':True,'export_allow_read_and_deny':True,
                        'print_denied':True,'report_allow_deny':True,
                        'desk_rpc_allow_cells':cells,'desk_rpc_matrix':'7 desks x 8 logins'}
            finally:
                frappe.set_user('Administrator')
                frappe.delete_doc('User Permission',up.name,ignore_permissions=True)
                frappe.db.commit()
        check('desk-broad-isolation-matrix',traced(desk_isolation_matrix))
        def s5_catalog_receipts():
            # S5: catalog commands keep configuration receipts. Same-key
            # replay returns the recorded result without double-applying; a
            # conflicting payload under the same key is refused; the
            # business uniqueness rule still fires under a fresh key.
            frappe.set_user('Administrator')
            first=as_user('course_owner',lambda:acm.create_program(
                's5_prog_replay_00001','SYN-S5-PROBE','S5 Receipt Probe',''))
            replay=as_user('course_owner',lambda:acm.create_program(
                's5_prog_replay_00001','SYN-S5-PROBE','S5 Receipt Probe',''))
            assert replay==first,(replay,first)
            assert denied(lambda:as_user('course_owner',lambda:acm.create_program(
                's5_prog_replay_00001','SYN-S5-PROBE','A different title','')))
            assert denied(lambda:as_user('course_owner',lambda:acm.create_program(
                's5_prog_dup_00000001','SYN-S5-PROBE','S5 Receipt Probe','')))
            ops=frappe.db.get_all('TH Configuration Operation',
                filters={'kind':'create_program'},fields=['name','status'])
            assert any(op['status']=='Complete' for op in ops),'no receipt recorded'
            frappe.db.commit()
            return {'replayed':True,'conflict_denied':True,'duplicate_denied':True}
        check('academic-s5-catalog-command-receipts',traced(s5_catalog_receipts))
        def s6_conditional_journey():
            # S6 (GAP-CONDITIONAL): Conditional -> accept -> satisfy by an
            # independent approver -> convert -> enroll. Self-satisfy and
            # wrong-status satisfy are denied; the satisfied decision
            # converts and enrolls through the unchanged normal path.
            frappe.set_user('Administrator')
            approver2='synthetic-approver2@example.test'
            if not frappe.db.exists('User',approver2):
                frappe.get_doc(dict(doctype='User',email=approver2,
                    first_name='Synthetic approver2',enabled=1,
                    send_welcome_email=0,
                    new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                    roles=[{'role':'Admission Approver'}])).insert()
                frappe.db.commit()
            alloc=digital_finalize(case_of('candidate2'),'s6_pipe2')
            rel=as_user('releaser',lambda:api.release_decision(
                's6_rel000000000001',alloc['attempt'],7))
            app=as_user('officer',lambda:adm.record_applicant(
                's6_rec000000000001',rel['decision'],'SYNTHETIC S6 Conditional',
                cat['program'],cat['academic_year']))
            dec=as_user('officer',lambda:adm.create_admission(
                's6_cre000000000001',app['name'],rel['decision']))
            as_user('admissions_reviewer',lambda:adm.review_admission(
                's6_rev000000000001',dec['name'],1))
            cond=as_user('approver',lambda:adm.decide_admission(
                's6_dec000000000001',dec['name'],2,'Conditional',REASON,COND))
            assert cond['status']=='Conditional' and cond['conditions']==COND,cond
            as_user('officer',lambda:adm.accept_offer(
                's6_acc000000000001',dec['name'],3))
            assert denied(lambda:as_user('approver',lambda:adm.satisfy_conditions(
                's6_self00000000001',dec['name'],4,'SYN self verify')))
            frappe.set_user(approver2)
            sat=adm.satisfy_conditions(
                's6_sat000000000001',dec['name'],4,'SYN transcripts verified')
            frappe.set_user('Administrator')
            assert sat['status']=='Approved' and sat['conditions']=='',sat
            assert sat['satisfied_by']==approver2,sat
            assert sat['version']==5,sat
            assert denied(lambda:as_user('approver',lambda:adm.satisfy_conditions(
                's6_again0000000001',dec['name'],5,'SYN already approved')))
            conv=as_user('approver',lambda:adm.convert_applicant(
                's6_conv00000000001',dec['name'],5))
            assert conv['native_student'],conv
            result=as_user('enrollment_officer',lambda:enr.enroll_in_program(
                's6_enr000000000001',dec['name']))
            assert result['docstatus']==1 and result['student']==conv['native_student'],result
            frappe.db.commit()
            return {'satisfied_by':approver2,'student':conv['native_student'],
                    'program_enrollment':result['program_enrollment']}
        check('admission-s6-conditional-satisfy-convert-enroll',traced(s6_conditional_journey))
        def s7_returning_journey():
            # S7 (GAP-REENROLL / OD-NEW-01-B): placement-per-term return.
            # Unconfigured intake refuses; after the Course Owner opts in,
            # the returner re-sits placement, reuses the ONE native
            # applicant row, and the journey links the SAME Student and
            # Customer — no duplicate applicant, student, or customer —
            # then enrolls into the NEXT term and bills tuition there.
            frappe.set_user('Administrator')
            prior=frappe.db.get_value('Student',{'student_email_id':users['candidate4']},
                                      ['name','customer','student_applicant'],as_dict=True)
            assert prior and prior.customer and prior.student_applicant,prior
            term2=cat['academic_year']+' (SYN-TERM-S7-2)'
            if not frappe.db.exists('Academic Term',term2):
                frappe.get_doc(dict(doctype='Academic Term',academic_year=cat['academic_year'],
                    term_name='SYN-TERM-S7-2',term_start_date='2026-09-01',term_end_date='2026-12-31')).insert()
                frappe.db.commit()
            alloc=digital_finalize(case4['name'],'s7_pipe4')
            rel=as_user('releaser',lambda:api.release_decision(
                's7_rel000000000001',alloc['attempt'],7))
            assert denied(lambda:as_user('officer',lambda:adm.record_applicant(
                's7_rec_denied_00001',rel['decision'],'SYNTHETIC S7 Returner',
                cat['program'],cat['academic_year'])))
            customers_before=frappe.db.count('Customer')
            pol=as_user('course_owner',lambda:admp.create_returning_student_policy(
                's7_pol_create_00001','SYN-RETURNING','SYN returning rule'))
            assert pol['version_count']==0 and pol['governing_mode']=='',pol
            ver=as_user('course_owner',lambda:admp.set_returning_student_policy_version(
                's7_pol_versn_000001','SYN-RETURNING',str(frappe.utils.today()),
                'SYN owner enables placement-per-term returns','placement_per_term'))
            assert ver['governing_mode']=='placement_per_term',ver
            app=as_user('officer',lambda:adm.record_applicant(
                's7_rec000000000001',rel['decision'],'SYNTHETIC S7 Returner',
                cat['program'],cat['academic_year']))
            assert app['reused'] and app['name']==prior.student_applicant,app
            assert frappe.db.count('Student Applicant',
                                   {'student_email_id':users['candidate4']})==1
            dec=as_user('officer',lambda:adm.create_admission(
                's7_cre000000000001',app['name'],rel['decision'],prior.name,
                cat['program'],cat['academic_year'],term2))
            assert dec['program']==cat['program'],dec
            assert frappe.db.get_value(adm.DECISION_DT,dec['name'],'academic_term')==term2
            as_user('admissions_reviewer',lambda:adm.review_admission(
                's7_rev000000000001',dec['name'],1))
            out=as_user('approver',lambda:adm.decide_admission(
                's7_dec000000000001',dec['name'],2,'Approved',REASON))
            assert out['status']=='Approved',out
            as_user('officer',lambda:adm.accept_offer(
                's7_acc000000000001',dec['name'],3))
            conv=as_user('approver',lambda:adm.convert_applicant(
                's7_conv00000000001',dec['name'],4))
            assert conv['native_student']==prior.name,conv
            assert conv['customer']==prior.customer and conv['returning'],conv
            assert frappe.db.count('Customer')==customers_before
            second=as_user('enrollment_officer',lambda:enr.enroll_in_program(
                's7_enr000000000001',dec['name']))
            assert second['docstatus']==1 and second['student']==prior.name,second
            assert frappe.db.get_value('Program Enrollment',second['program_enrollment'],'academic_term')==term2
            assert frappe.db.count('Program Enrollment',{'student':prior.name,'docstatus':1})==2
            s7_post=frappe.utils.today();s7_due=frappe.utils.add_days(s7_post,29)
            fees=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                's7_tuit00000000001',second['program_enrollment'],fin['fee_structure'],
                s7_post,s7_due))
            assert fees['student']==prior.name and float(fees['grand_total'])>0,fees
            frappe.db.commit()
            return {'student':prior.name,'customer':prior.customer,
                    'program_enrollment':second['program_enrollment'],'fees':fees['fees']}
        check('admission-s7-returning-link-reuse-enroll-bill',traced(s7_returning_journey))
        def s8_roster_journey():
            # S8 (GAP-ROSTER / OD-NEW-05): policy-gated mid-term roster ops.
            # Unconfigured and shell policies refuse; after the Course
            # Owner sets a live cutoff, the scheduler adds a freshly
            # enrolled student (enrolled after group creation, so on no
            # roster), moves them between classes, and the retire
            # off-switch closes the window again. Moves deactivate the
            # source row; re-adding reactivates instead of duplicating.
            frappe.set_user('Administrator')
            enrolled=frappe.db.count('Program Enrollment',
                {'program':cat['program'],'academic_year':cat['academic_year'],'docstatus':1})
            assert enrolled>=1,enrolled
            room=enrolled+2
            as_user('teaching_scheduler',lambda:tea.create_student_group(
                's8_grp_c_key_000001','SYN-GRP-S8-C',cat['program'],cat['academic_year'],'',room,
                '2026-09-01','2026-12-31'))
            as_user('teaching_scheduler',lambda:tea.create_student_group(
                's8_grp_d_key_000001','SYN-GRP-S8-D',cat['program'],cat['academic_year'],'',room,
                '2026-09-01','2026-12-31'))
            alloc=digital_finalize(case_of('candidate3'),'s8_pipe3')
            rel=as_user('releaser',lambda:api.release_decision(
                's8_rel000000000001',alloc['attempt'],7))
            app=as_user('officer',lambda:adm.record_applicant(
                's8_rec000000000001',rel['decision'],'SYNTHETIC S8 Roster',cat['program'],cat['academic_year']))
            assert not app['reused'],app
            dec=as_user('officer',lambda:adm.create_admission(
                's8_cre000000000001',app['name'],rel['decision']))
            as_user('admissions_reviewer',lambda:adm.review_admission(
                's8_rev000000000001',dec['name'],1))
            out=as_user('approver',lambda:adm.decide_admission(
                's8_dec000000000001',dec['name'],2,'Approved',REASON))
            assert out['status']=='Approved',out
            as_user('officer',lambda:adm.accept_offer(
                's8_acc000000000001',dec['name'],3))
            conv=as_user('approver',lambda:adm.convert_applicant(
                's8_conv00000000001',dec['name'],4))
            new_student=conv['native_student']
            enr_new=as_user('enrollment_officer',lambda:enr.enroll_in_program(
                's8_enr000000000001',dec['name']))
            assert enr_new['docstatus']==1 and enr_new['student']==new_student,enr_new
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.add_class_member(
                's8_add_denied_00001','SYN-GRP-S8-C',new_student)))
            pol=as_user('course_owner',lambda:teap.create_roster_change_policy(
                's8_pol_create_00001','SYN-ROSTER','SYN roster rule'))
            assert pol['version_count']==0 and pol['governing_changes_allowed_until']=='',pol
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.add_class_member(
                's8_add_shelldeny001','SYN-GRP-S8-C',new_student)))
            cutoff=str(frappe.utils.add_days(frappe.utils.today(),30))
            ver=as_user('course_owner',lambda:teap.set_roster_change_policy_version(
                's8_pol_versn_000001','SYN-ROSTER',str(frappe.utils.today()),
                'SYN owner opens mid-term roster fixes',cutoff))
            assert ver['governing_changes_allowed_until']==cutoff,ver
            added=as_user('teaching_scheduler',lambda:tea.add_class_member(
                's8_add000000000001','SYN-GRP-S8-C',new_student))
            assert added['cutoff']==cutoff and not added['reactivated'],added
            assert frappe.db.get_value('Student Group Student',
                {'parent':'SYN-GRP-S8-C','student':new_student},'active')==1
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.add_class_member(
                's8_add_dup_0000001','SYN-GRP-S8-C',new_student)))
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.add_class_member(
                's8_add_unk_0000001','SYN-GRP-S8-C','STU-NOPE')))
            moved=as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move00000000001','SYN-GRP-S8-C',new_student,'SYN-GRP-S8-D'))
            assert moved['from_group']=='SYN-GRP-S8-C' and moved['to_group']=='SYN-GRP-S8-D',moved
            assert frappe.db.get_value('Student Group Student',
                {'parent':'SYN-GRP-S8-C','student':new_student},'active')==0
            assert frappe.db.get_value('Student Group Student',
                {'parent':'SYN-GRP-S8-D','student':new_student},'active')==1
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move_again_0001','SYN-GRP-S8-C',new_student,'SYN-GRP-S8-D')))
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move_full_00001','SYN-GRP-S8-D',new_student,GRP_A)))
            back=as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move_back_00001','SYN-GRP-S8-D',new_student,'SYN-GRP-S8-C'))
            assert back['reactivated'],back
            off=as_user('course_owner',lambda:teap.set_roster_change_policy_status(
                's8_pol_retire_0001','SYN-ROSTER',0))
            assert off['status']=='Retired',off
            assert denied(lambda:as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move_off_000001','SYN-GRP-S8-C',new_student,'SYN-GRP-S8-D')))
            on=as_user('course_owner',lambda:teap.set_roster_change_policy_status(
                's8_pol_react_00001','SYN-ROSTER',1))
            assert on['status']=='Active',on
            final=as_user('teaching_scheduler',lambda:tea.move_class_member(
                's8_move_final_0001','SYN-GRP-S8-C',new_student,'SYN-GRP-S8-D'))
            assert final['reactivated'],final
            frappe.db.commit()
            return {'student':new_student,'program_enrollment':enr_new['program_enrollment'],
                    'cutoff':cutoff,'policy':pol['name']}
        check('teaching-s8-roster-policy-add-move-offswitch',traced(s8_roster_journey))
        def s9_correction_journey():
            # S9 (GAP-ATT-CORRECT / OD-NEW-06): D3-shaped attendance
            # corrections. Unconfigured requests refuse; after the owner
            # sets terms, the recorder requests, and a dual-key approver
            # voids the erroneous mark and submits a replacement — both
            # marks stay visible. Requests pin their version's terms:
            # narrowing the window later cannot strand an in-flight
            # request, and new requests judge the narrowed terms.
            frappe.set_user('Administrator')
            approver='synthetic-attendance-approver@example.test'
            if not frappe.db.exists('User',approver):
                frappe.get_doc(dict(doctype='User',email=approver,
                    first_name='Synthetic attendance approver',enabled=1,
                    send_welcome_email=0,
                    new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                    roles=[{'role':'Attendance Recorder'},{'role':'Teaching Auditor'}])).insert()
                frappe.db.commit()
            member=frappe.db.get_value('Student Group Student',{'parent':GRP_A},'student')
            assert member
            attendance_day=previous_fixture_teaching_day(frappe.utils.today())
            sched=as_user('teaching_scheduler',lambda:tea.schedule_session(
                's9_sched_0000000001',GRP_A,attendance_day,'16:00:00','17:30:00',INS_ONE,ROOM_A,'SYN-COURSE-CORE'))
            marked=as_user('attendance_recorder',lambda:tea.record_attendance(
                's9_rec_000000000001',sched['name'],{member:'Absent'}))
            att=marked['records'][member]
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req_unconf_00001',att,'Present','SYN no policy yet')))
            pol=as_user('course_owner',lambda:teac.create_attendance_correction_policy(
                's9_pol_create_00001','SYN-ATT-CORRECT','SYN correction rule'))
            assert pol['version_count']==0 and pol['governing_approver_role']=='',pol
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req_shell_000001',att,'Present','SYN shell governs nothing')))
            v1=as_user('course_owner',lambda:teac.set_attendance_correction_policy_version(
                's9_pol_versn_0000001','SYN-ATT-CORRECT',attendance_day,
                'SYN owner opens attendance corrections','Teaching Auditor',7))
            assert v1['governing_approver_role']=='Teaching Auditor',v1
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req_badmark_0001',att,'Late','SYN unknown mark')))
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req_samemark_001',att,'Absent','SYN same mark')))
            r1=as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req0000000000001',att,'Present','SYN misread the sheet'))
            assert r1['from_status']=='Absent' and r1['requested_status']=='Present',r1
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req_dup_00000001',att,'Leave','SYN duplicate pending')))
            v2=as_user('course_owner',lambda:teac.set_attendance_correction_policy_version(
                's9_pol_versn_0000002','SYN-ATT-CORRECT',str(frappe.utils.today()),
                'SYN owner narrows the window','Teaching Auditor',0))
            assert v2['governing_window_days']==0,v2
            frappe.set_user(approver)
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.approve_attendance_correction(
                's9_app_role_0000001',r1['name'])))
            frappe.set_user(approver)
            posted=teac.approve_attendance_correction('s9_app0000000000001',r1['name'])
            frappe.set_user('Administrator')
            assert posted['status']=='Posted',posted
            assert frappe.db.get_value('Student Attendance',att,'docstatus')==2
            fixed=frappe.db.get_value('Student Attendance',posted['replacement_attendance'],
                                      ['docstatus','status','student','course_schedule'],as_dict=True)
            assert fixed and int(fixed.docstatus)==1 and fixed.status=='Present',fixed
            assert fixed.student==member and fixed.course_schedule==sched['name'],fixed
            r2=as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req0000000000002',posted['replacement_attendance'],'Absent','SYN second look'))
            frappe.set_user(approver)
            assert denied(lambda:teac.approve_attendance_correction(
                's9_app_closed_000001',r2['name']))
            r2denied=teac.deny_attendance_correction('s9_deny000000000002',r2['name'])
            frappe.set_user('Administrator')
            assert r2denied['status']=='Denied',r2denied
            r3=as_user('attendance_recorder',lambda:teac.request_attendance_correction(
                's9_req0000000000003',posted['replacement_attendance'],'Leave','SYN on reflection'))
            assert denied(lambda:as_user('attendance_recorder',lambda:teac.deny_attendance_correction(
                's9_deny_role_000001',r3['name'])))
            frappe.set_user(approver)
            denied_outcome=teac.deny_attendance_correction('s9_deny000000000001',r3['name'])
            frappe.set_user('Administrator')
            assert denied_outcome['status']=='Denied',denied_outcome
            assert frappe.db.get_value('Student Attendance',posted['replacement_attendance'],'docstatus')==1
            frappe.db.commit()
            return {'request':r1['name'],'voided':att,'replacement':posted['replacement_attendance'],
                    'policy':pol['name']}
        check('teaching-s9-attendance-correction-pin-window',traced(s9_correction_journey))
        def _s10_exit_journey_with_test_decision():
            # S10 (GAP-EXIT / OD-NEW-07): enrollment exits. Unconfigured
            # exits refuse; after the owner sets terms, a withdrawal ends
            # one registration single-shot, a dismissal posts through the
            # dual-key approval, and a denied dismissal leaves the
            # enrollment submitted. Submitted Fees block every exit path;
            # roster rows and attendance marks are untouched by exits.
            frappe.set_user('Administrator')
            approver='synthetic-exit-approver@example.test'
            if not frappe.db.exists('User',approver):
                frappe.get_doc(dict(doctype='User',email=approver,
                    first_name='Synthetic exit approver',enabled=1,
                    send_welcome_email=0,
                    new_password=os.environ['PLACEMENT_TEST_PASSWORD'],
                    roles=[{'role':'Enrollment Officer'},{'role':'Academic Manager'}])).insert()
                frappe.db.commit()
            today=str(frappe.utils.today())
            tomorrow=str(frappe.utils.add_days(today,1))
            s8student=frappe.db.get_value('Student',{'student_email_id':users['candidate3']},'name')
            s6student=frappe.db.get_value('Student',{'student_email_id':users['candidate2']},'name')
            wd_pes=frappe.db.get_all('Program Enrollment',filters={'student':s8student,'docstatus':1},pluck='name')
            deny_pes=frappe.db.get_all('Program Enrollment',filters={'student':s6student,'docstatus':1},pluck='name')
            assert len(wd_pes)==1 and len(deny_pes)==1,(wd_pes,deny_pes)
            pe_wd,pe_deny=wd_pes[0],deny_pes[0]
            pe_da=httpenrolled['program_enrollment']
            assert len({pe_wd,pe_deny,pe_da})==3,(pe_wd,pe_deny,pe_da)
            billed=frappe.db.get_value('Fees',{'docstatus':1},'program_enrollment')
            assert billed and billed not in (pe_wd,pe_deny,pe_da),billed
            roster_before=frappe.db.get_all('Student Group Student',
                filters={'student':['in',[s8student,s6student,httpenrolled['student']]]},
                fields=['parent','student','active'])
            att_before=frappe.db.count('Student Attendance',
                {'student':['in',[s8student,s6student,httpenrolled['student']]]})
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_unconf_00001',pe_wd,today,'SYN no policy yet')))
            pol=as_user('course_owner',lambda:enrx.create_enrollment_exit_policy(
                's10_pol_create_0001','SYN-ENROLL-EXIT','SYN exit rule'))
            assert pol['version_count']==0 and pol['governing_approver_role']=='',pol
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_shell_000001',pe_wd,today,'SYN shell governs nothing')))
            v1=as_user('course_owner',lambda:enrx.set_enrollment_exit_policy_version(
                's10_pol_versn_000001','SYN-ENROLL-EXIT',today,
                'SYN owner opens enrollment exits','Academic Manager',
                'D5-SUPERSESSION:SYNTHETIC-NATIVE-TEST-D5'))
            assert v1['governing_approver_role']=='Academic Manager',v1
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_billed_00001',billed,today,'SYN billed blocks exit')))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.request_enrollment_dismissal(
                's10_req_billed_0001',billed,'SYN billed blocks request')))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_future_00001',pe_wd,tomorrow,'SYN future exit')))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_early_000001',pe_wd,'2020-01-01','SYN before enrollment')))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_unknown_00001','PE-NOPE',today,'SYN unknown enrollment')))
            ce_before=frappe.db.count('Course Enrollment',{'program_enrollment':pe_wd})
            assert ce_before>=1,ce_before
            wd=as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd0000000000001',pe_wd,today,'SYN student relocates'))
            assert wd['status']=='Posted' and wd['exit_kind']=='Withdrawal',wd
            assert wd['cancelled_course_enrollments']==ce_before,wd
            assert frappe.db.get_value('Program Enrollment',pe_wd,'docstatus')==2
            assert frappe.db.count('Course Enrollment',{'program_enrollment':pe_wd})==0
            wdrow=frappe.db.get_value('TH Enrollment Exit',wd['name'],
                ['exit_kind','status','exit_date','fees_snapshot','cancelled_courses',
                 'pinned_approver_role','requested_by','synthetic'],as_dict=True)
            assert wdrow.exit_kind=='Withdrawal' and wdrow.status=='Posted',wdrow
            assert str(wdrow.exit_date)==today and wdrow.pinned_approver_role=='Academic Manager',wdrow
            assert wdrow.requested_by==users['enrollment_officer'] and wdrow.synthetic==1,wdrow
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_twice_000001',pe_wd,today,'SYN exits are single-shot')))
            d1=as_user('enrollment_officer',lambda:enrx.request_enrollment_dismissal(
                's10_req000000000001',pe_da,'SYN broke the covenant'))
            assert d1['status']=='Requested' and d1['exit_kind']=='Dismissal',d1
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_pending_0001',pe_da,today,'SYN pending decides first')))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.approve_enrollment_dismissal(
                's10_app_role_000001',d1['name'])))
            frappe.set_user(approver)
            posted=enrx.approve_enrollment_dismissal('s10_app0000000000001',d1['name'])
            frappe.set_user('Administrator')
            assert posted['status']=='Posted' and posted['exit_date']==today,posted
            assert frappe.db.get_value('Program Enrollment',pe_da,'docstatus')==2
            assert frappe.db.count('Course Enrollment',{'program_enrollment':pe_da})==0
            d2=as_user('enrollment_officer',lambda:enrx.request_enrollment_dismissal(
                's10_req000000000002',pe_deny,'SYN on reflection still no'))
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.deny_enrollment_dismissal(
                's10_deny_role_000001',d2['name'])))
            frappe.set_user(approver)
            denied_outcome=enrx.deny_enrollment_dismissal('s10_deny000000000001',d2['name'])
            frappe.set_user('Administrator')
            assert denied_outcome['status']=='Denied',denied_outcome
            assert frappe.db.get_value('Program Enrollment',pe_deny,'docstatus')==1
            v2=as_user('course_owner',lambda:enrx.set_enrollment_exit_policy_version(
                's10_pol_versn_000002','SYN-ENROLL-EXIT',tomorrow,
                'SYN owner names the next approver','General Manager',
                'D5-SUPERSESSION:SYNTHETIC-NATIVE-TEST-D5'))
            assert v2['version_count']==2,v2
            assert v2['governing_approver_role']=='Academic Manager',v2
            assert str(frappe.db.get_value('TH Enrollment Exit Policy Version',
                {'parent':pol['name'],'effective_from':today},'superseded_on'))==tomorrow
            off=as_user('course_owner',lambda:enrx.set_enrollment_exit_policy_status(
                's10_pol_retire_00001','SYN-ENROLL-EXIT',0))
            assert off['status']=='Retired',off
            assert denied(lambda:as_user('enrollment_officer',lambda:enrx.withdraw_enrollment(
                's10_wd_off_00000001',pe_deny,today,'SYN off-switch closes exits')))
            on=as_user('course_owner',lambda:enrx.set_enrollment_exit_policy_status(
                's10_pol_react_000001','SYN-ENROLL-EXIT',1))
            assert on['status']=='Active',on
            roster_after=frappe.db.get_all('Student Group Student',
                filters={'student':['in',[s8student,s6student,httpenrolled['student']]]},
                fields=['parent','student','active'])
            assert {(r.parent,r.student,int(r.active)) for r in roster_after}=={(r.parent,r.student,int(r.active)) for r in roster_before}
            assert frappe.db.count('Student Attendance',
                {'student':['in',[s8student,s6student,httpenrolled['student']]]})==att_before
            assert frappe.db.get_value('Student Group Student',
                {'parent':'SYN-GRP-S8-D','student':s8student},'active')==1
            frappe.db.commit()
            return {'withdrawal':wd['name'],'dismissal':posted['name'],'denied':d2['name'],
                    'policy':pol['name']}
        def s10_exit_journey():
            """Run the journey under an explicitly synthetic decision fixture.

            The canonical D5 decision still defers enrollment exits, so the
            production ledger must remain unchanged and unconfigured. This
            temporary runtime-only fixture lets CI exercise the positive
            command journey without pretending it is an Owner decision.
            """
            original_ledger = enrx.OWNER_DECISIONS_PATH
            try:
                enrx.validate_superseding_owner_decision_reference(
                    'D5-SUPERSESSION:SYNTHETIC-NATIVE-TEST-D5')
            except ValueError:
                pass
            else:
                raise AssertionError('canonical Owner ledger accepted a synthetic D5 reference')
            with tempfile.TemporaryDirectory(prefix='toefl-house-s10-ledger-') as temp_dir:
                source = json.loads(Path(original_ledger).read_text(encoding='utf-8'))
                decision_id = 'SYNTHETIC-NATIVE-TEST-D5'
                source.setdefault('resolved_business_decisions', {})[decision_id] = {
                    'id': decision_id,
                    'date': str(frappe.utils.today()),
                    'title': 'Synthetic native-check fixture only',
                    'status': 'DECIDED',
                    'authority': 'Course Owner',
                    'owner_answers': ['Synthetic test authorization only; not an Owner decision.'],
                    'exact_scope': 'toefl_house.enrollment.exits',
                    'supersedes': ['D5'],
                    'authorizes_runtime_policy': [
                        'enrollment_exit.withdrawal', 'enrollment_exit.dismissal'],
                }
                test_ledger = Path(temp_dir) / 'owner-decisions.json'
                test_ledger.write_text(json.dumps(source), encoding='utf-8')
                enrx.OWNER_DECISIONS_PATH = test_ledger
                try:
                    result = _s10_exit_journey_with_test_decision()
                    result['canonical_d5_gate'] = 'synthetic reference refused; canonical ledger unchanged'
                    result['owner_decision_fixture'] = 'synthetic-only; canonical ledger unchanged'
                    return result
                finally:
                    enrx.OWNER_DECISIONS_PATH = original_ledger
        check('enrollment-s10-exit-withdraw-dismiss',traced(s10_exit_journey))
        def s11_billing_journey():
            # S11 (GAP-BILL-POLICY / OD-NEW-03/OD-NEW-04): billing policy
            # bounds + placement-fee timing. Posting dates judge the
            # governing backdate/future bounds while due dates stay
            # native terms; the placement fee judges the governing
            # timing threshold; narrowed terms bind new bills live; and
            # retiring the policy is the billing off-switch.
            frappe.set_user('Administrator')
            frappe.db.set_value('Item Price',{'item_code':'SYN-PLACEMENT-FEE','price_list':'TOEFL House Standard'},'price_list_rate',4000)
            today=str(frappe.utils.today())
            back90=str(frappe.utils.add_days(today,-90));back91=str(frappe.utils.add_days(today,-91))
            fwd30=str(frappe.utils.add_days(today,30));fwd31=str(frappe.utils.add_days(today,31))
            back7=str(frappe.utils.add_days(today,-7));back8=str(frappe.utils.add_days(today,-8))
            longdue=str(frappe.utils.add_days(today,400))
            subs={}
            for label in ('s11a','s11b','s11c','s11d','s11e','s11f'):
                email='synthetic-'+label+'@example.test'
                if not frappe.db.exists('User',email):
                    frappe.get_doc(dict(doctype='User',email=email,first_name='Synthetic '+label,
                        enabled=1,send_welcome_email=0,new_password=os.environ['PLACEMENT_TEST_PASSWORD'],roles=[])).insert()
                subs[label]=email
            if not frappe.db.exists('Customer',{'customer_name':'SYN S11 Payer'}):
                frappe.get_doc(dict(doctype='Customer',naming_series='CUST-.YYYY.-',
                    customer_name='SYN S11 Payer',customer_group='Commercial',
                    territory=frappe.get_all('Territory',limit=1)[0].name)).insert()
            payer=frappe.db.get_value('Customer',{'customer_name':'SYN S11 Payer'})
            frappe.db.commit()
            cases={}
            for label in ('s11a','s11b','s11c','s11d','s11e','s11f'):
                cases[label]=as_user('publisher',lambda:api.create_case('s11_case_'+label+'_0001',subs[label]))['name']
            bill=lambda key,case,post,due:as_user('finance_officer',lambda:fin_m.issue_placement_fee(
                key,case,payer,post,due,backdate_reason=(
                    'SYN billing-policy date boundary fixture' if post<today else '')))
            assert unavailable(lambda:bill('s11_back_out_000001',cases['s11a'],back91,today),'more than 90 days back')
            assert unavailable(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee(
                's11_reason_missing_01',cases['s11a'],payer,back90,today)),
                'Backdated billing reason')
            assert unavailable(lambda:as_user('finance_officer',lambda:fin_m.issue_placement_fee(
                's11_reason_blank_001',cases['s11a'],payer,back90,today,backdate_reason='  ')),
                'Backdated billing reason')
            b1=bill('s11_back_edge_00001',cases['s11a'],back90,today)
            assert b1['case']==cases['s11a'],b1
            assert b1['backdate_reason']=='SYN billing-policy date boundary fixture',b1
            reason_op=frappe.db.get_value(api.OP,api.digest(['issue_placement_fee','s11_back_edge_00001']),
                'result_json')
            assert json.loads(reason_op)['backdate_reason']==b1['backdate_reason'],reason_op
            if frappe.get_meta('Sales Invoice').has_field('remarks'):
                assert b1['backdate_reason'] in frappe.db.get_value('Sales Invoice',b1['sales_invoice'],'remarks')
            assert unavailable(lambda:bill('s11_fwd_out_0000001',cases['s11b'],fwd31,fwd31),'more than 30 days forward')
            b2=bill('s11_fwd_edge_0000001',cases['s11b'],fwd30,fwd30)
            assert b2['case']==cases['s11b'],b2
            b3=bill('s11_longdue_00000001',cases['s11c'],today,longdue)
            assert b3['case']==cases['s11c'],b3
            v2=as_user('course_owner',lambda:billp.set_billing_policy_version('s11_pol_versn_000001','SYN-BILLING',today,'SYN owner narrows billing to release',7,7,'released'))
            assert v2['governing_max_backdate_days']==7 and v2['governing_placement_fee_timing']=='released',v2
            polname=frappe.db.get_value('TH Billing Policy',{'code':'SYN-BILLING'},'name')
            assert str(frappe.db.get_value('TH Billing Policy Version',{'parent':polname,'effective_from':'2026-01-01'},'superseded_on'))==today
            assert unavailable(lambda:bill('s11_back8_000000001',cases['s11e'],back8,today),'more than 7 days back')
            assert unavailable(lambda:bill('s11_time_unrel_00001',cases['s11d'],today,today),'after the decision is released')
            rel=frappe.db.sql("select a.case_name as cn from `tabTH Placement Decision` d join `tabTH Placement Attempt` a on a.name=d.attempt left join `tabSales Invoice` si on si.th_placement_case=a.case_name and si.docstatus!=2 where si.name is null order by d.creation asc limit 2",as_dict=True)
            assert len(rel)==2,rel
            b4=bill('s11_back7_000000001',rel[0].cn,back7,today)
            assert b4['case']==rel[0].cn,b4
            off=as_user('course_owner',lambda:billp.set_billing_policy_status('s11_pol_retire_00001','SYN-BILLING',0))
            assert off['status']=='Retired',off
            assert unavailable(lambda:bill('s11_off_00000000001',cases['s11f'],today,today),'No active billing policy')
            on=as_user('course_owner',lambda:billp.set_billing_policy_status('s11_pol_react_000001','SYN-BILLING',1))
            assert on['status']=='Active',on
            b5=bill('s11_rel0000000000001',rel[1].cn,today,today)
            assert b5['case']==rel[1].cn,b5
            frappe.db.commit()
            return {'back_edge':b1['sales_invoice'],'fwd_edge':b2['sales_invoice'],'long_due':b3['sales_invoice'],'narrowed':b4['sales_invoice'],'reactivated':b5['sales_invoice']}
        check('finance-s11-billing-policy-bounds-timing',traced(s11_billing_journey))
        def s12_linkage_journey():
            # S12 (GAP-CATALOG-LINKAGE / OD-NEW-09): the catalog governs
            # intake when enforcing. Enrollment into a mapped active
            # level's program proceeds; into a retired level's program
            # refuses; retiring the policy is the off-switch; advisory
            # admits the retired program again. Unmapped native programs
            # stay allowed throughout (every earlier enrollment in this
            # suite is the standing proof).
            frappe.set_user('Administrator')
            today=str(frappe.utils.today())
            for label in ('s12a','s12b'):
                email='synthetic-'+label+'@example.test'
                users[label]=email
                if not frappe.db.exists('User',email):
                    frappe.get_doc(dict(doctype='User',email=email,first_name='Synthetic '+label,
                        enabled=1,send_welcome_email=0,new_password=os.environ['PLACEMENT_TEST_PASSWORD'],roles=[])).insert()
            frappe.db.commit()
            as_user('course_owner',lambda:acm.create_program('s12_fam_0000000001','SYN-S12','SYN S12 family'))
            prog_a=as_user('course_owner',lambda:acm.create_level('s12_lvla_0000000001','SYN-S12','SYN-S12-A','SYN S12 Active',1,12,'Month','2026-01-01'))['native_program']
            prog_b=as_user('course_owner',lambda:acm.create_level('s12_lvlb_0000000001','SYN-S12','SYN-S12-B','SYN S12 Gone',2,12,'Month','2026-01-01'))['native_program']
            assert prog_a and prog_b and prog_a!=prog_b,(prog_a,prog_b)
            ret=as_user('course_owner',lambda:acm.set_level_status('s12_retb_0000000001','SYN-S12-B',0))
            assert ret['status']=='Retired',ret
            rel_a=release_for('s12a','s12_pipe_a')
            rel_b=release_for('s12b','s12_pipe_b')
            def pipeline(tag,rel,prog):
                app=as_user('officer',lambda:adm.record_applicant('s12_rec_'+tag+'_000001',rel['decision'],'SYNTHETIC S12 '+tag.upper(),prog,cat['academic_year']))
                dec=as_user('officer',lambda:adm.create_admission('s12_cre_'+tag+'_000001',app['name'],rel['decision']))
                as_user('admissions_reviewer',lambda:adm.review_admission('s12_rev_'+tag+'_000001',dec['name'],1))
                as_user('approver',lambda:adm.decide_admission('s12_dec_'+tag+'_000001',dec['name'],2,'Approved','SYN S12 '+tag+' eligible'))
                as_user('officer',lambda:adm.accept_offer('s12_acc_'+tag+'_000001',dec['name'],3))
                as_user('approver',lambda:adm.convert_applicant('s12_conv_'+tag+'_000001',dec['name'],4))
                return dec['name']
            dec_a=pipeline('a',rel_a,prog_a)
            dec_b=pipeline('b',rel_b,prog_b)
            enr_a=as_user('enrollment_officer',lambda:enr.enroll_in_program('s12_enr_a_00000001',dec_a))
            assert enr_a['program']==prog_a,enr_a
            assert unavailable(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('s12_enr_b_retired01',dec_b)),'no longer admits')
            off=as_user('course_owner',lambda:linkm.set_catalog_linkage_status('s12_pol_retire_00001','SYN-LINKAGE',0))
            assert off['status']=='Retired',off
            assert unavailable(lambda:as_user('enrollment_officer',lambda:enr.enroll_in_program('s12_enr_b_off_00001',dec_b)),'No active catalog linkage policy')
            on=as_user('course_owner',lambda:linkm.set_catalog_linkage_status('s12_pol_react_000001','SYN-LINKAGE',1))
            assert on['status']=='Active',on
            v2=as_user('course_owner',lambda:linkm.set_catalog_linkage_version('s12_pol_versn_000001','SYN-LINKAGE',today,'SYN owner stands down to advisory','advisory'))
            assert v2['governing_enforcement']=='advisory',v2
            polname=frappe.db.get_value('TH Catalog Linkage Policy',{'code':'SYN-LINKAGE'},'name')
            assert str(frappe.db.get_value('TH Catalog Linkage Policy Version',{'parent':polname,'effective_from':'2026-01-01'},'superseded_on'))==today
            enr_b=as_user('enrollment_officer',lambda:enr.enroll_in_program('s12_enr_b_000000001',dec_b))
            assert enr_b['program']==prog_b,enr_b
            frappe.db.commit()
            return {'active':enr_a['program_enrollment'],'advisory':enr_b['program_enrollment']}
        check('enrollment-s12-catalog-linkage-intake-gate',traced(s12_linkage_journey))
        def s13_orphan_journey():
            # S13 (GAP-ADJUST-ORPHAN / OD-NEW-08): contract adjustments
            # due in a period with no assignments. Under skip they are
            # reported and never posted; under post they post through
            # the covering contract exactly once; retiring the policy is
            # the off-switch.
            frappe.set_user('Administrator')
            today=str(frappe.utils.today())
            emp=frappe.get_doc(dict(doctype='Employee',naming_series='HR-EMP-',
                first_name='SYN Employee S13',employee_name='SYN Employee S13',
                company=cfx['company'],status='Active',gender='Other',
                date_of_birth='1990-01-01',date_of_joining='2026-01-01')).insert().name
            ssa=frappe.get_doc(dict(doctype='Salary Structure Assignment',employee=emp,
                salary_structure='SYN Teaching Structure',from_date='2026-01-01',
                company=cfx['company'],currency=frappe.db.get_value('Company',cfx['company'],'default_currency'),base=0))
            ssa.insert();ssa.submit()
            ins=frappe.get_doc(dict(doctype='Instructor',instructor_name='SYN Instructor S13',
                naming_series='EDU-INS-.YYYY.-',status='Active',employee=emp)).insert().name
            frappe.db.commit()
            con=as_user('finance_officer',lambda:tcomp.create_teaching_contract(
                's13_contract_0000001',ins,emp,'Skill-Based','SYN orphan coverage','Monthly','2026-01-01','',
                'SYN S13 conditions',[dict(skill=SK1,unit_of_payment='SYN Session',rate=12.5,payable_quantity=40)],
                [dict(adjustment_type='Bonus',amount=500,effective_date='2026-09-15',
                      approver=users['finance_officer'],reason='SYN orphan bonus')]))['name']
            adj=frappe.db.get_value('TH Contract Adjustment',{'parent':con},'name')
            assert adj,adj
            ads_before=frappe.db.count(ADS)
            calc1=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                's13_calc_skip_0000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],cfx['deduction']))
            assert calc1['skipped_orphan_adjustments']=={con:[adj]},calc1
            assert calc1['orphans_posted']==0,calc1
            assert frappe.db.count(ADS)==ads_before,calc1
            off=as_user('course_owner',lambda:adjp.set_adjustment_posting_status('s13_pol_retire_00001','SYN-ADJ-POST',0))
            assert off['status']=='Retired',off
            assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                's13_calc_off_00000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],cfx['deduction'])),'No active adjustment posting policy')
            on=as_user('course_owner',lambda:adjp.set_adjustment_posting_status('s13_pol_react_000001','SYN-ADJ-POST',1))
            assert on['status']=='Active',on
            v2=as_user('course_owner',lambda:adjp.set_adjustment_posting_version('s13_pol_versn_000001','SYN-ADJ-POST',today,'SYN owner posts orphans','post'))
            assert v2['governing_orphan_posting']=='post',v2
            polname=frappe.db.get_value('TH Adjustment Posting Policy',{'code':'SYN-ADJ-POST'},'name')
            assert str(frappe.db.get_value('TH Adjustment Posting Policy Version',{'parent':polname,'effective_from':'2026-01-01'},'superseded_on'))==today
            calc2=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                's13_calc_post_0000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],cfx['deduction']))
            assert calc2['orphans_posted']==1,calc2
            assert calc2['skipped_orphan_adjustments']=={},calc2
            row=frappe.db.get_value(ADS,{'ref_doctype':'TH Contract Adjustment','ref_docname':adj,
                'payroll_date':'2026-09-30','disabled':0},['name','amount','type'],as_dict=True)
            assert row and float(row.amount)==500.0 and row.type=='Earning',(row,)
            calc3=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                's13_calc_rerun_0000001','2026-09-01','2026-09-30',cfx['company'],cfx['earning'],cfx['deduction']))
            assert calc3['orphans_posted']==0 and not calc3['posted'],calc3
            assert frappe.db.count(ADS)==ads_before+1
            frappe.db.commit()
            return {'contract':con,'adjustment':adj,'additional_salary':row.name}
        check('teaching-s13-orphan-adjustment-post-skip',traced(s13_orphan_journey))
        def s14_academic_wiring():
            # S14 (B04/B05): the deployed site carries the assessment and
            # progression surface, and that surface fails closed. This is the
            # deployment-level half of the academic journeys; the end-to-end
            # configuration -> marks -> approval -> publication -> progression
            # journey runs in the owned suite (tests/academic) against the same
            # modules with a scripted store.
            from toefl_house.academic import assessment as asm
            from toefl_house.academic import grading as grd
            from toefl_house.academic import progression as prg
            frappe.set_user('Administrator')
            observed={}
            for doctype,required in (
                    ('TH Assessment Book',
                     {'student_group','policy','policy_effective_from','policy_digest',
                      'grading_scale','assessment_plan','attempt','status','marks',
                      'corrections'}),
                    ('TH Academic Result',
                     {'student','student_group','level','book','attempt','revision',
                      'status','policy','policy_effective_from','policy_digest',
                      'overall_percent','grade_code','outcome','passed',
                      'snapshot_json','snapshot_digest','components','supersedes',
                      'superseded_by','native_assessment_result'}),
                    ('TH Progression Decision',
                     {'student','academic_result','decision','status','from_level',
                      'to_level','policy','policy_effective_from','eligible',
                      'override_used','eligibility_json','eligibility_digest',
                      'override_reason','decided_by'})):
                meta=frappe.get_meta(doctype)
                missing=required-{field.fieldname for field in meta.fields}
                assert not missing,(doctype,sorted(missing))
                assert not meta.is_submittable,doctype
                observed[doctype]={'fields':len(meta.fields),'submittable':bool(meta.is_submittable)}
            hooks_has=frappe.get_hooks('has_permission') or []
            hooks_query=frappe.get_hooks('permission_query_conditions') or []
            for doctype in ('TH Assessment Book','TH Academic Result','TH Progression Decision'):
                assert doctype in hooks_has,(doctype,'has_permission hook missing')
                assert doctype in hooks_query,(doctype,'query hook missing')
            commands=('open_assessment_book','record_assessment_marks',
                      'submit_assessment_book','review_assessment_book',
                      'correct_assessment_mark','approve_assessment_book',
                      'publish_assessment_results','correct_published_result',
                      'assessment_state')
            for name in commands:
                assert callable(getattr(asm,name,None)),name
            for name in ('decide_progression','override_progression',
                         'next_level_eligibility','enrollment_gate',
                         'progression_state'):
                assert callable(getattr(prg,name,None)),name
            # Fail closed on the deployed code: no configured facets means no
            # grading and no progression, never a default threshold.
            empty=grd.policy_state({},[])
            assert empty['configured'] is False,empty
            assert set(empty['missing'])=={'components','weights','pass_rules','grading scale intervals'},empty
            try:
                grd.compute_result({}, {}, [])
            except ValueError as exc:
                assert 'no components' in str(exc) or 'configured' in str(exc),str(exc)
            else:
                raise AssertionError('Unconfigured policy produced a grade')
            # The role vocabulary the commands depend on must ship as fixtures.
            for role in ('Academic Manager','Instructor','General Manager',
                         'Teaching Auditor','Enrollment Officer'):
                assert frappe.db.exists('Role',role),role
            assert frappe.db.exists('Role','Course Owner'),'Course Owner'
            frappe.db.commit()
            return {'doctypes':observed,'commands':len(commands)+5,
                    'unconfigured_missing':sorted(empty['missing'])}
        check('academic-s14-deployment-and-fail-closed',traced(s14_academic_wiring))
        def native_payroll_bridge():
            # D2: HRMS remains the payroll authority. This synthetic check
            # verifies that the teaching inputs enter a real native slip;
            # statutory rates, payable accounts and actual payment stay with
            # the institution's configured HRMS process.
            frappe.set_user('Administrator')
            employee=cfx['emps']['One']
            # Compensation calculates DRAFT native inputs. Finance approval
            # is a separate HRMS submit action; a synthetic acceptance must
            # exercise that approval, not assume calculation auto-submitted pay.
            # Select only the fixture's verified instructor One references,
            # never unrelated additional salaries for the same employee.
            references={
                (ASSIGN,afacts['assignments']['a1']),
                (ASSIGN,afacts['assignments']['a2']),
                ('TH Contract Adjustment',
                 frappe.get_doc(CON,cauth['contracts']['one']).adjustments[0].name),
            }
            rows=frappe.get_all(ADS,
                filters={'employee':employee,'payroll_date':'2026-09-30',
                         'disabled':0},
                fields=['name','ref_doctype','ref_docname','type','docstatus',
                        'salary_component','overwrite_salary_structure_amount',
                        'is_recurring'])
            selected={}
            for row in rows:
                reference=(row.ref_doctype,row.ref_docname)
                if reference not in references:
                    continue
                assert reference not in selected,('duplicate teaching input',reference)
                # HRMS queries submitted Additional Salary by its *own*
                # type when populating a Salary Slip. Salary Component.type
                # alone cannot rescue an input that has a blank/wrong type.
                assert row.salary_component==cfx['earning'],row
                assert frappe.db.get_value('Salary Component',
                    row.salary_component,'type')=='Earning',row
                assert row.type=='Earning',(
                    'teaching input would be excluded by native HRMS',row.name)
                # Native HRMS rejects a second same-component same-date
                # salary with overwrite enabled. Teaching inputs must add,
                # never replace the underlying Salary Structure amount.
                assert not row.overwrite_salary_structure_amount,(
                    'teaching compensation incorrectly overwrites structure',row.name)
                assert not row.is_recurring,(
                    'one-off teaching input unexpectedly recurs',row.name)
                assert row.docstatus in (0,1),('invalid teaching input state',row)
                selected[reference]=row
            assert set(selected)==references,(
                'missing genuine teaching payroll inputs',sorted(references-set(selected)))
            expected=set()
            for reference in sorted(selected):
                row=selected[reference]
                if row.docstatus==0:
                    # Administrator performs the Finance-approved native
                    # submission on this isolated synthetic site only.
                    frappe.get_doc(ADS,row.name).submit()
                assert frappe.db.get_value(ADS,row.name,'docstatus')==1,(
                    'teaching input not submitted',row.name)
                expected.add(row.name)
            frappe.db.commit()
            # HRMS v16 reads a submitted Holiday List Assignment (employee or
            # company), not merely Company.default_holiday_list. The isolated
            # teaching fixture must supply its own explicit synthetic calendar
            # before submitting the native Salary Slip; otherwise HRMS properly
            # refuses due to a missing payroll holiday policy on today's date.
            # Never bypass holiday validation, or configure a real Owner site.
            calendar_name='SYN Teaching Payroll Calendar'
            assert not frappe.db.exists('Holiday List',calendar_name),(
                'synthetic payroll calendar unexpectedly exists',calendar_name)
            assert not frappe.db.exists('Holiday List Assignment',
                {'assigned_to':cfx['company'],'docstatus':1}),(
                'unexpected submitted payroll holiday policy',cfx['company'])
            calendar_to=f"{max(2026,frappe.utils.getdate().year)}-12-31"
            calendar=frappe.get_doc(dict(
                doctype='Holiday List',holiday_list_name=calendar_name,
                from_date='2026-01-01',to_date=calendar_to,weekly_off='Friday'))
            calendar.get_weekly_off_dates()
            calendar.insert()
            holiday_assignment=frappe.get_doc(dict(
                doctype='Holiday List Assignment',
                naming_series='HR-HLA-.YYYY.-',applicable_for='Company',
                assigned_to=cfx['company'],holiday_list=calendar.name,
                from_date='2026-01-01'))
            holiday_assignment.insert()
            holiday_assignment.submit()
            assert holiday_assignment.docstatus==1
            assert frappe.get_attr('hrms.utils.holiday_list.get_holiday_list_for_employee')(
                employee,as_on='2026-09-30')==calendar.name
            frappe.db.commit()
            # Direct HRMS Salary Slip creation must explicitly identify the
            # employee's submitted Salary Structure Assignment; payroll-entry
            # generation normally supplies this link on the employee's behalf.
            structure_assignment=frappe.db.get_value('Salary Structure Assignment',
                {'employee':employee,'docstatus':1,
                 'from_date':['<=','2026-09-01']},
                ['name','salary_structure'],as_dict=True,
                order_by='from_date desc')
            assert structure_assignment and structure_assignment.salary_structure==(
                'SYN Teaching Structure'),('missing active synthetic payroll assignment',employee)
            slip=frappe.get_doc(dict(doctype='Salary Slip',employee=employee,
                company=cfx['company'],salary_structure=structure_assignment.salary_structure,
                payroll_frequency='Monthly',start_date='2026-09-01',
                end_date='2026-09-30',posting_date='2026-09-30'))
            slip.insert()
            linked=[row.additional_salary for row in slip.earnings
                    if row.get('additional_salary')]
            assert expected.issubset(set(linked)),('native slip omitted teaching inputs',
                sorted(expected-set(linked)))
            assert len(linked)==len(set(linked)),('native slip duplicated an input',linked)
            assert slip.employee==employee and slip.company==cfx['company']
            assert float(slip.net_pay)>=0,slip.net_pay
            slip.submit()
            assert slip.docstatus==1 and frappe.db.get_value('Salary Slip',slip.name,'docstatus')==1
            frappe.db.commit()
            return {'salary_slip':slip.name,'linked_teaching_inputs':len(expected),
                    'native_submitted':True,'statutory_policy_asserted':False}
        check('teaching-native-payroll-slip-bridge',traced(native_payroll_bridge))
        def native_monthly_contract():
            # Owner 2026-10-26: recurrence belongs to each contract. Exercise
            # genuine revision, native draft inputs, two Afghan months and
            # different-request-key replay. This does not disburse wages.
            frappe.set_user('Administrator')
            current=frappe.db.get_value(CON,{'instructor':cfx['ins']['One'],'status':'Active'},'name')
            assert current,('no active synthetic contract',cfx['ins']['One'])
            revision=as_user('finance_officer',lambda:tcomp.revise_teaching_contract(
                'tc_monthly_revision_0001',current,'Skill-Based','SYN full-month assignment',
                'Following Solar Hijri month','2027-03-21',skill_terms=[
                    dict(skill=SK1,unit_of_payment='SYN worked month',rate=500,payable_quantity=1)],
                earning_basis='Solar Hijri Monthly'))
            assert revision['earning_basis']=='Solar Hijri Monthly',revision
            assert frappe.db.get_value(CON,revision['name'],'earning_basis')=='Solar Hijri Monthly'
            assert (frappe.db.get_value(CON,current,'earning_basis') or 'One-off')=='One-off'
            reference=afacts['assignments']['a1']
            observed=[]
            for index,(start,end) in enumerate((('2027-03-21','2027-04-20'),('2027-04-21','2027-05-21'))):
                result=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                    f'tc_monthly_calculate_{index:04d}',start,end,cfx['company'],cfx['earning'],cfx['deduction']))
                own=[row for row in result['posted'].get(cfx['ins']['One'],[]) if row.get('assignment')==reference]
                assert len(own)==1 and own[0]['amount']==500,('monthly earning missing',result)
                row=frappe.db.get_value(ADS,own[0]['name'],
                    ['docstatus','payroll_date','ref_docname','amount','is_recurring'],as_dict=True)
                assert row.docstatus==0 and str(row.payroll_date)==end and row.ref_docname==reference,row
                assert float(row.amount)==500 and not row.is_recurring,row
                count=frappe.db.count(ADS)
                replay=as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                    f'tc_monthly_replay_{index:04d}',start,end,cfx['company'],cfx['earning'],cfx['deduction']))
                assert not replay['posted'] and frappe.db.count(ADS)==count,replay
                observed.append(own[0]['name'])
            assert len(set(observed))==2,observed
            assert unavailable(lambda:as_user('finance_officer',lambda:tcomp.calculate_teaching_compensation(
                'tc_monthly_gregorian_01','2027-04-01','2027-04-30',cfx['company'],cfx['earning'],cfx['deduction'])),
                'full Solar Hijri month')
            frappe.db.commit()
            return {'contract':revision['name'],'monthly_draft_inputs':observed,
                    'different_key_deduplicated':True,'legacy_contract_preserved':True,
                    'wages_disbursed':False}
        check('teaching-native-per-contract-monthly-earning',traced(native_monthly_contract))
        def reception_cash_cycle():
            # Run after the existing native financial fixtures, preserving
            # their independently qualified cash-close/outstanding baselines.
            frappe.set_user('Administrator')
            # A scoped Reception collector may only receipt a tuition Fee
            # whose Student has a resolved roster/intake Branch in that
            # collector's own explicit permissions. The old fixture selected
            # the alphabetically first Fee, often for a branchless legacy
            # Student; its 403 was correct and cannot be bypassed.
            from toefl_house.command_scope import (
                actor_branches, _effective_student_branches)
            allowed=actor_branches(users['receptionist'])
            assert allowed=={'SYN-BR-A','SYN-BR-B'},allowed
            candidates=frappe.get_all('Fees',filters={
                'company':fin['company'],'docstatus':1,
                'outstanding_amount':('>',100)},
                fields=['name','student','company'],order_by='name asc',
                limit_page_length=500)
            valid=[]
            for row in candidates:
                if not row.get('student'):
                    continue
                branches=_effective_student_branches(row['student'])
                if branches and None not in branches and branches<=allowed:
                    valid.append(row)
                    break
            if not valid:
                # Older tuition qualification intentionally bills a legacy,
                # branchless enrollee. Do not give that Student a made-up
                # branch or disable receipt scope. Issue a real native Fees
                # document for the *branch-A* student from the already
                # qualified Branch admission -> enrollment -> class journey.
                # This runs only on the disposable synthetic qualification
                # site, and requires actual Finance Officer authority.
                branch_student=branch_fixture['fixture_students']['A']
                enrollment=branch_fixture['fixture_enrollments']['A']
                year=branch_fixture['fixture_years']['A']
                assert _effective_student_branches(branch_student)=={'SYN-BR-A'}
                source=frappe.get_doc('Fee Structure',fin['fee_structure'])
                plan=frappe.get_doc(dict(
                    doctype='Fee Structure',
                    naming_series='EDU-FST-.YYYY.-',
                    program=cat['program'],academic_year=year,
                    company=fin['company'],
                    receivable_account=source.receivable_account,
                    income_account=source.income_account,
                    cost_center=source.cost_center))
                for component in source.components:
                    plan.append('components',{
                        'fees_category':component.fees_category,
                        'amount':component.amount})
                plan.insert()
                assert float(plan.total_amount)>100,plan.name
                billed=as_user('finance_officer',lambda:fin_m.issue_tuition_fees(
                    'native_branch_reception_tuition_a_0001',
                    enrollment,plan.name,tf_post,tf_due))
                assert billed['student']==branch_student,billed
                assert billed['outstanding_amount']>100,billed
                frappe.db.commit()
                valid=[{'name':billed['fees'],'student':branch_student,
                        'company':fin['company']}]
            assert valid,(
                'No submitted tuition Fee belongs to a verified '
                'Branch-scoped Reception student')
            fee=valid[0]['name']
            company=valid[0]['company']
            # The opposite Branch's Reception login must not be able to
            # receipt this Branch-A tuition, even before counter setup.
            # Verify native command-scope denial, not only an HTTP 403
            # caused by absent counter configuration.
            from toefl_house.command_scope import authorize_command_scope
            student=valid[0]['student']
            assert _effective_student_branches(student)=={'SYN-BR-A'},student
            assert actor_branches(users['branch_b_staff'])=={'SYN-BR-B'}
            assert denied_because(
                lambda:as_user('branch_b_staff',lambda:authorize_command_scope(
                    'record_reception_collection',{'fees':fee,'amount':'100.00'},
                    users['branch_b_staff'])),
                "outside this login's permitted branches")['denied']=='PermissionError'
            frappe.set_user('Administrator')
            prefix='toefl_house.finance.collections.'
            actors={key:login(key) for key in ('course_owner','receptionist','book_seller','outsider')}

            def rpc(role,method,payload,expected=200,get=False):
                url=base+'/api/method/'+prefix+method
                response=(actors[role].get(url,params=payload,timeout=60) if get else
                          actors[role].post(url,json=payload,timeout=60))
                assert response.status_code==expected,(
                    method,response.status_code,response.json().get('exc_type'),
                    response.json().get('exception','')[:350])
                assert not response.json().get('_server_messages'),(method,'unexpected blocking message')
                return response.json().get('message')

            rpc('course_owner','configure_reception_counter',dict(
                request_key='native_counter_assignment_0001',user=users['receptionist'],company=company,
                counter_label='SYN Reception Cash Counter',reason='SYN native acceptance counter assignment'))
            frappe.db.rollback()
            before=float(frappe.db.get_value('Fees',fee,'outstanding_amount'))
            shares=frappe.db.count('DocShare',{'user':users['receptionist']})
            payload=dict(request_key='native_counter_receipt_000001',fees=fee,amount='100.00')
            receipt=rpc('receptionist','record_reception_collection',payload)
            frappe.db.rollback()
            assert float(frappe.db.get_value('Fees',fee,'outstanding_amount'))==before-100
            assert frappe.db.count('DocShare',{'user':users['receptionist']})==shares
            assert rpc('receptionist','record_reception_collection',payload)==receipt
            number=receipt['payment_entry']
            assert rpc('receptionist','get_collection_receipt',dict(payment_entry=number),get=True)['number']==number
            # Rejections may legitimately carry their explanatory message.
            rejected=actors['outsider'].get(base+'/api/method/'+prefix+'get_collection_receipt',
                params=dict(payment_entry=number),timeout=40)
            assert rejected.status_code==403
            correction=rpc('course_owner','correct_reception_collection',dict(
                request_key='native_counter_correction_0001',payment_entry=number,fees=fee,
                reason='SYN native amended receipt qualification'))
            frappe.db.rollback()
            assert frappe.db.get_value('Payment Entry',number,'docstatus')==2
            amended=correction['payment_entry']
            assert frappe.db.get_value('Payment Entry',amended,'amended_from')==number
            assert float(frappe.db.get_value('Fees',fee,'outstanding_amount'))==before-100
            handover_payload=dict(request_key='native_counter_handover_0001',
                payment_entries=[amended],counted_amount='100.00')
            transfer=rpc('book_seller','accept_reception_handover',handover_payload)
            assert rpc('book_seller','accept_reception_handover',handover_payload)==transfer
            frappe.db.rollback()
            assert float(frappe.db.get_value('Fees',fee,'outstanding_amount'))==before-100
            assert frappe.db.get_value('Payment Entry',amended,'th_collection_handover')==transfer['payment_entry']
            for source,target,amount in ((receipt['counter_account'],None,0),
                                         (None,transfer['main_cash_account'],100)):
                account=source or target
                gl=frappe.db.sql('''select coalesce(sum(debit-credit),0) from `tabGL Entry`
                    where account=%s and voucher_type='Payment Entry' and voucher_no in %s
                    and is_cancelled=0''',(account,(amended,transfer['payment_entry'])))[0][0]
                assert abs(float(gl)-amount)<0.005,(account,gl,amount)
            duplicate=actors['book_seller'].post(base+'/api/method/'+prefix+'accept_reception_handover',
                json=dict(handover_payload,request_key='native_counter_second_handover'),timeout=40)
            assert duplicate.status_code==417
            native_read=actors['receptionist'].get(base+'/api/method/frappe.client.get',
                params=dict(doctype='Fees',name=fee),timeout=40)
            assert native_read.status_code==403
            for actor in actors.values():
                actor.close()
            return dict(receipt=number,amended_receipt=amended,transfer=transfer['payment_entry'],
                immediate_student_reduction=100,handover_student_change=0,counter_net=0,
                main_cash_increase=100,idempotent=True,temporary_shares_removed=True,
                unauthorized_read_denied=True,second_handover_denied=True)
        reception_proof=check('reception-native-http-cash-receipt-correction-handover',traced(reception_cash_cycle))
        def operating_expense_cycle():
            # Operating expenses (finance.expenses): one submitted native
            # Journal Entry per payment, through authenticated HTTP. Today's
            # cash day was closed by the cash-close fixture above, so a cash
            # expense today must be refused; a bank expense posts, a
            # different Finance Manager voids it, self-void is refused and
            # native routes cannot cancel the journal.
            frappe.set_user('Administrator')
            company=fin['company']
            day=frappe.utils.today()
            currency=frappe.db.get_value('Company',company,'default_currency')
            category=frappe.db.get_value('Account',{'company':company,'root_type':'Expense','is_group':0,
                'disabled':0,'account_currency':currency},'name',order_by='name asc')
            assert category,('synthetic company has no postable Expense account',company)
            main_cash=frappe.db.get_value('Account',{'company':company,'account_type':'Cash','is_group':0,
                'disabled':0,'account_name':('not like','SYN%')},'name',order_by='name asc')
            assert main_cash,('synthetic company has no main Cash account',company)
            bank_name='SYN Operating Bank'
            bank=frappe.db.get_value('Account',{'company':company,'account_name':bank_name},'name')
            if not bank:
                parent=frappe.db.get_value('Account',{'company':company,'account_type':'Bank','is_group':1},'name') \
                    or frappe.get_doc('Account',main_cash).parent_account
                extra=frappe.get_doc(dict(doctype='Account',account_name=bank_name,company=company,
                    parent_account=parent,account_type='Bank',is_group=0,root_type='Asset',
                    report_type='Balance Sheet',account_currency=currency))
                extra.insert()
                bank=extra.name
                frappe.db.commit()
            counters=[name for name in frappe.get_all('User Permission',filters={'user':users['receptionist'],
                'allow':'Account'},pluck='for_value')]
            assert counters,'the reception cash cycle must have assigned a counter drawer'
            prefix='toefl_house.finance.expenses.'
            actors={key:login(key) for key in ('refund_officer','finance_officer','finance_manager','receptionist',
                                               'containment_probe')}

            def rpc(role,method,payload,expected=200,get=False):
                url=base+'/api/method/'+prefix+method
                response=(actors[role].get(url,params=payload,timeout=60) if get else
                          actors[role].post(url,json=payload,timeout=60))
                body=response.json()
                assert response.status_code==expected,(method,role,response.status_code,body.get('exc_type'),
                    body.get('exception','')[:350])
                return body if expected!=200 else body.get('message')

            options=rpc('refund_officer','expense_options',{},get=True)
            own=[row for row in options['companies'] if row['company']==company]
            assert own and category in own[0]['categories'],options
            paying={row['name'] for row in own[0]['paying_accounts']}
            assert bank in paying and not paying&set(counters),(paying,counters)
            rpc('receptionist','expense_options',{},expected=403,get=True)
            base_args=dict(company=company,posting_date=day,expense_account=category,amount='40.00',
                           payee='SYN Utilities Provider',description='SYN native expense qualification')
            closed=rpc('refund_officer','record_expense',dict(base_args,request_key='native_expense_cash_closed_01',
                paid_from=main_cash),expected=417)
            assert 'already closed' in closed.get('exception',''),closed.get('exception')
            counter=rpc('refund_officer','record_expense',dict(base_args,request_key='native_expense_counter_0001',
                paid_from=counters[0]),expected=417)
            assert 'Reception counter' in counter.get('exception',''),counter.get('exception')
            rpc('receptionist','record_expense',dict(base_args,request_key='native_expense_reception_001',
                paid_from=bank,reference='SYN-TRX-0'),expected=403)
            payload=dict(base_args,request_key='native_expense_bank_000001',paid_from=bank,reference='SYN-TRX-1')
            posted=rpc('refund_officer','record_expense',payload)
            assert rpc('refund_officer','record_expense',payload)==posted,'expense replay must be idempotent'
            frappe.db.rollback()
            name=posted['journal_entry']
            row=frappe.db.get_value('Journal Entry',name,['docstatus','voucher_type','cheque_no','th_expense_recorder',
                'th_expense_synthetic','total_debit','company'],as_dict=True)
            assert int(row.docstatus)==1 and row.voucher_type=='Bank Entry' and row.cheque_no=='SYN-TRX-1',row
            assert row.th_expense_recorder==users['refund_officer'] and int(row.th_expense_synthetic)==1,row
            assert abs(float(row.total_debit)-40)<0.005 and row.company==company,row
            gl={r.account:float(r.net) for r in frappe.db.sql("""select account, sum(debit-credit) as net
                from `tabGL Entry` where voucher_type='Journal Entry' and voucher_no=%s and is_cancelled=0
                group by account""",(name,),as_dict=True)}
            assert gl=={category:40.0,bank:-40.0},gl
            native_cancel=actors['containment_probe'].post(base+'/api/method/frappe.client.cancel',
                json=dict(doctype='Journal Entry',name=name),timeout=40)
            assert native_cancel.status_code in (403,417),native_cancel.status_code
            frappe.db.rollback()
            assert int(frappe.db.get_value('Journal Entry',name,'docstatus'))==1
            mine=rpc('finance_officer','record_expense',dict(base_args,request_key='native_expense_self_000001',
                paid_from=bank,reference='SYN-TRX-2'))
            self_void=rpc('finance_officer','void_expense',dict(request_key='native_expense_self_void_01',
                journal_entry=mine['journal_entry'],reason='SYN self void must be refused'),expected=403)
            assert 'Another Finance Manager' in self_void.get('exception',''),self_void.get('exception')
            voided=rpc('finance_manager','void_expense',dict(request_key='native_expense_void_000001',
                journal_entry=name,reason='SYN native void qualification'))
            frappe.db.rollback()
            assert voided['status']=='Void' and voided['voided_by']==users['finance_manager'],voided
            assert int(frappe.db.get_value('Journal Entry',name,'docstatus'))==2
            net=frappe.db.sql("""select coalesce(sum(debit-credit),0) from `tabGL Entry`
                where voucher_type='Journal Entry' and voucher_no=%s and account=%s and is_cancelled=0""",
                (name,category))[0][0]
            assert abs(float(net))<0.005,('a voided expense must leave no live expense balance',net)
            from toefl_house.desk.expenses import position_facts
            facts=as_user('finance_manager',lambda:position_facts(day))
            assert facts and all(fact['value']!='—' for fact in facts),facts
            frappe.set_user('Administrator')
            for actor in actors.values():
                actor.close()
            return dict(expense=name,self_void_refused=True,voided_by_second_manager=True,
                        closed_cash_day_refused=True,counter_drawer_refused=True,reception_denied=True,
                        native_cancel_refused=True,gl=gl,idempotent=True)
        check('finance-native-http-operating-expense-record-void',traced(operating_expense_cycle))
        def native_report_shortcuts():
            # The desk Reports sections name pinned native reports. Prove they
            # exist on the real site with the expected reference DocType and
            # that the shortcut gate mirrors native query_report permission.
            from toefl_house import desk as desk_package
            pinned={name:ref for _title,name,ref in desk_package.FINANCE_REPORTS+desk_package.ACADEMIC_REPORTS}
            found={name:frappe.db.get_value('Report',name,'ref_doctype') for name in pinned}
            assert found==pinned,('pinned native reports drifted',found)
            try:
                receptionist=as_user('receptionist',lambda:desk_package.native_report_links(desk_package.FINANCE_REPORTS))
                assert receptionist==[],('Reception must not get finance report shortcuts',receptionist)
                officer=as_user('finance_officer',lambda:desk_package.native_report_links(desk_package.FINANCE_REPORTS))
                slugs={link['slug'] for link in officer}
                for name in ('Accounts Receivable','General Ledger','Profit and Loss Statement'):
                    assert 'query-report/'+name in slugs,(name,slugs)
            finally:
                frappe.set_user('Administrator')
            return dict(reports=len(found),receptionist_links=0,accounts_user_links=sorted(slugs))
        check('desk-native-report-shortcuts-permission-mirror',traced(native_report_shortcuts))
        def tuition_refund_read_list_parity():
            # A real submitted/amended collection funds this synthetic case.
            from toefl_house.finance import tuition_refund_commands as tuition_refund_cmd
            from toefl_house.desk.tuition_refunds import refund_sections
            frappe.set_user('Administrator')
            fee=frappe.db.get_value('Payment Entry Reference',
                {'parent':reception_proof['amended_receipt'],
                 'reference_doctype':'Fees'},'reference_name')
            assert fee,'Synthetic tuition receipt is missing its native Fees allocation'
            original=frappe.db.get_value('Fees',fee,['student','company'],as_dict=True)
            assert original and original.student and original.company
            created=as_user('finance_officer',lambda:tuition_refund_cmd.request_tuition_refund(
                'native_refund_visibility_0001',original.student,original.company,
                fee,'50.00','SYN native refund visibility case',
                'Synthetic paid Fees allocation and documented review reason'))
            name=created['name']
            assert created['status']=='Requested'
            dt='TH Tuition Refund Request'
            def desk_case(role,desk):
                sections=as_user(role,lambda:refund_sections(desk))
                return next(item for group in sections for item in group['items'] if item['id']==name)
            manager_case=desk_case('general_manager','management')
            assert manager_case['action']['endpoint'].endswith('.approve_tuition_refund')
            assert manager_case['actions'][0]['endpoint'].endswith('.deny_tuition_refund')
            frozen_stages=[]
            def source_receipt_frozen(stage):
                for action in ('cancel','cost_center','allocation'):
                    frappe.db.savepoint('refund_source_mutation')
                    frappe.set_user('Administrator')
                    source=frappe.get_doc('Payment Entry',reception_proof['amended_receipt'])
                    source.flags.ignore_permissions=True
                    try:
                        try:
                            if action=='cancel':
                                source.cancel()
                            else:
                                if action=='cost_center':
                                    center=frappe.db.get_value('Company',original.company,'cost_center')
                                    source.cost_center=center if source.cost_center!=center else None
                                else:
                                    source.references[0].allocated_amount-=1
                                source.save(ignore_permissions=True)
                        except frappe.PermissionError as exc:
                            assert 'Resolve the approved/refunded tuition case' in str(exc),str(exc)
                        else:
                            raise AssertionError('Refund source receipt changed in '+stage+' via '+action)
                    finally:
                        frappe.db.rollback(save_point='refund_source_mutation')
                frozen_stages.append(stage)
            source_receipt_frozen('Requested')
            # Native adversarial replay and financial-ceiling checks.
            # These are true Frappe DB commands, not a text-only policy stub.
            refund_events_before=frappe.db.count('TH Placement Audit Event')
            replay=as_user('finance_officer',lambda:tuition_refund_cmd.request_tuition_refund(
                'native_refund_visibility_0001',original.student,original.company,
                fee,'50.00','SYN native refund visibility case',
                'Synthetic paid Fees allocation and documented review reason'))
            assert replay==created,('Same request key did not replay exactly',replay,created)
            assert frappe.db.count('TH Placement Audit Event')==refund_events_before
            assert denied(lambda:as_user('finance_officer',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_visibility_0001',original.student,original.company,
                    fee,'60.00','SYN native refund visibility case',
                    'Synthetic paid Fees allocation and documented review reason')))
            assert denied(lambda:as_user('publisher',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_wrong_role_0001',original.student,original.company,
                    fee,'1.00','Unauthorized creation attempt',
                    'Synthetic evidence only')))
            assert denied(lambda:as_user('general_manager',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_wrong_actor_0001',original.student,original.company,
                    fee,'1.00','Wrong command authority',
                    'Synthetic evidence only')))
            assert denied(lambda:as_user('finance_officer',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_wrong_company_001',original.student,
                    'SYN-UNRELATED-COMPANY',fee,'1.00',
                    'Company mismatch refused','Synthetic evidence only')))
            assert denied(lambda:as_user('finance_officer',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_wrong_student_001','SYN-UNRELATED-STUDENT',
                    original.company,fee,'1.00',
                    'Student mismatch refused','Synthetic evidence only')))
            assert denied(lambda:as_user('finance_officer',
                lambda:tuition_refund_cmd.request_tuition_refund(
                    'native_refund_over_ceiling_0001',original.student,
                    original.company,fee,'999999.00',
                    'Ceiling excess refused','Synthetic evidence only')))
            assert denied(lambda:as_user('finance_manager',
                lambda:tuition_refund_cmd.approve_tuition_refund(
                    'native_refund_wrong_approver_1',name,
                    'Not a General Manager decision')))
            assert denied(lambda:as_user('finance_officer',
                lambda:tuition_refund_cmd.approve_tuition_refund(
                    'native_refund_self_approve_001',name,
                    'Requester is not General Manager')))
            assert frappe.db.count('TH Tuition Refund Request',
                                   {'name':name,'status':'Requested'})==1
            allowed=('finance_officer','finance_auditor','general_manager','finance_manager')
            for label in allowed:
                def allowed_read():
                    doc=frappe.get_doc(dt,name)
                    assert doc.has_permission('read'),(label,'direct document read denied')
                    rows=frappe.get_list(dt,filters={'name':name},fields=['name'])
                    assert [row.name for row in rows]==[name],(label,'list/read mismatch',rows)
                as_user(label,allowed_read)
            for label in ('publisher','outsider'):
                def refused_read():
                    doc=frappe.get_doc(dt,name)
                    assert not doc.has_permission('read'),(label,'unexpected document access')
                    try:
                        rows=frappe.get_list(dt,filters={'name':name},fields=['name'])
                    except frappe.PermissionError:
                        rows=[]
                    assert not rows,(label,'unauthorized refund list disclosure')
                as_user(label,refused_read)
            frappe.set_user('Administrator')
            assert frappe.db.get_value(dt,name,'status')=='Requested'
            # Branch-scoped Finance Auditor must see neither list nor detail
            # for a student without a roster in this unrelated test Branch.
            # Use and remove real Frappe User Permission, never edit a role.
            unrelated='SYN-UNRELATED-REFUND-BRANCH'
            if not frappe.db.exists('Branch',unrelated):
                frappe.get_doc(dict(doctype='Branch',branch=unrelated)).insert()
            scoped_user=users['finance_auditor']
            permit=frappe.get_doc(dict(doctype='User Permission',user=scoped_user,
                allow='Branch',for_value=unrelated)).insert()
            frappe.db.commit()
            frappe.clear_cache()
            try:
                def branch_refused():
                    assert not frappe.get_doc(dt,name).has_permission('read')
                    assert not frappe.get_list(dt,filters={'name':name},
                                               fields=['name'])
                as_user('finance_auditor',branch_refused)
            finally:
                frappe.set_user('Administrator')
                frappe.delete_doc('User Permission',permit.name)
                frappe.db.commit()
                frappe.clear_cache()
            original_payments=frappe.db.count('Payment Entry')
            original_gl=frappe.db.count('GL Entry')
            approval=as_user('general_manager',lambda:
                tuition_refund_cmd.approve_tuition_refund(
                    'native_refund_gm_approval_0001',name,
                    'Independent synthetic General Manager approval'))
            assert approval['status']=='Approved',approval
            finance_case=desk_case('finance_manager','finance')
            assert finance_case['action']['endpoint'].endswith('.pay_tuition_refund')
            assert finance_case['action']['args']['recipient']==original.student
            assert float(finance_case['action']['args']['refund_amount'])==50
            assert finance_case['action']['args']['approved_by']==users['general_manager']
            assert not desk_case('general_manager','management').get('action')
            source_receipt_frozen('Approved')
            events=frappe.db.get_all('TH Placement Audit Event',
                filters={'target':name},fields=['action','before_hash','after_hash'])
            assert len(events)==2,('Request and approval must both be audited',events)
            assert {row.action for row in events}=={
                'request_tuition_refund','approve_tuition_refund'},events
            assert all(row.after_hash and len(row.after_hash)==64 for row in events)
            assert any(row.action=='approve_tuition_refund' and row.before_hash
                       for row in events),events
            assert 'Finance Officer' not in frappe.get_roles(users['finance_manager'])
            assert 'Finance Manager' not in frappe.get_roles(users['refund_officer'])
            for label in ('refund_officer','general_manager','publisher'):
                assert denied(lambda label=label:as_user(label,lambda:tuition_refund_cmd.pay_tuition_refund(
                    'native_refund_wrong_payer_'+label,name)))['denied']=='PermissionError'
            # Give the original approving actor the payer role temporarily:
            # separation must still refuse, for its exact reason, not merely
            # because one of the two roles happened to be absent.
            frappe.set_user('Administrator')
            manager=frappe.get_doc('User',users['general_manager'])
            original_roles=[row.role for row in manager.roles]
            manager.append('roles',{'role':'Finance Manager'})
            manager.save(ignore_permissions=True)
            frappe.db.commit();frappe.clear_cache()
            try:
                try:
                    as_user('general_manager',lambda:tuition_refund_cmd.pay_tuition_refund(
                        'native_refund_same_actor_denied_01',name))
                except frappe.ValidationError as exc:
                    assert 'approving manager must not execute' in str(exc),str(exc)
                else:
                    raise AssertionError('Approving General Manager paid their own refund')
            finally:
                frappe.set_user('Administrator')
                manager=frappe.get_doc('User',users['general_manager'])
                manager.set('roles',[{'role':role} for role in original_roles])
                manager.save(ignore_permissions=True)
                frappe.db.commit();frappe.clear_cache()
            # Current branch and treasury permissions apply at payout, not
            # only when a request or General Manager decision was created.
            scoped_denials=0
            for allow,value in (('Branch',unrelated),('Account',frappe.get_doc(
                    'Payment Entry',reception_proof['amended_receipt']).paid_to)):
                frappe.set_user('Administrator')
                permit=frappe.get_doc(dict(doctype='User Permission',user=users['finance_manager'],
                    allow=allow,for_value=value)).insert()
                frappe.db.commit();frappe.clear_cache()
                try:
                    if allow=='Branch':
                        sections=as_user('finance_manager',lambda:refund_sections('finance'))
                        assert not any(item['id']==name for group in sections for item in group['items'])
                    refused=denied(lambda:as_user('finance_manager',lambda:tuition_refund_cmd.pay_tuition_refund(
                        'native_refund_scoped_pay_denied_'+allow,name)))
                    assert refused['denied']=='PermissionError',refused
                    scoped_denials+=1
                finally:
                    frappe.set_user('Administrator');frappe.delete_doc('User Permission',permit.name)
                    frappe.db.commit();frappe.clear_cache()
            # A permitted Company restriction must keep the minimal FM payer
            # functional, including the native reference lease's scope proof.
            frappe.set_user('Administrator')
            allowed_company=frappe.get_doc(dict(doctype='User Permission',user=users['finance_manager'],
                allow='Company',for_value=original.company)).insert()
            frappe.db.commit();frappe.clear_cache()
            outstanding_before=float(frappe.db.get_value('Fees',fee,'outstanding_amount'))
            # Execute native posting, then inject an error after its real
            # submit. Catch WITHOUT an outside rollback: command-local atomic
            # rollback must remove real native journals/payments/GL and its
            # operation receipt, leaving the same approval reusable.
            from frappe.model.base_document import get_controller
            from toefl_house.security import active_command_kind
            fault_stages=[]
            for phase in ('Journal Entry','Payment Entry'):
                # Journal Entry overrides Document.submit. Patch the actual
                # controller entry point and call it first, preserving native
                # accounting and checking its GL before the injected failure.
                controller=get_controller(phase)
                actual_submit=controller.submit
                key='native_refund_actual_failure_'+phase.replace(' ','_')
                before_counts={item:frappe.db.count(item) for item in (
                    'Journal Entry','Payment Entry','GL Entry','TH Placement Operation','TH Placement Audit Event','DocShare')}
                entered=[]
                def fail_after_real_submit(document,*args,**kwargs):
                    result=actual_submit(document,*args,**kwargs)
                    if document.doctype==phase and active_command_kind()=='pay_tuition_refund':
                        assert int(document.docstatus)==1
                        assert frappe.db.count('GL Entry',{'voucher_type':phase,'voucher_no':document.name,'is_cancelled':0})==2
                        entered.append(document.name)
                        raise frappe.ValidationError('SYN controlled failure after actual '+phase)
                    return result
                with patch.object(controller,'submit',fail_after_real_submit):
                    try:
                        as_user('finance_manager',lambda:tuition_refund_cmd.pay_tuition_refund(key,name))
                    except frappe.ValidationError as exc:
                        assert str(exc)=='SYN controlled failure after actual '+phase,str(exc)
                    else:
                        raise AssertionError('Post-submit fault unexpectedly succeeded')
                assert entered,('Actual native stage was not reached',phase)
                assert before_counts=={item:frappe.db.count(item) for item in before_counts}
                assert not frappe.db.exists('TH Placement Operation',digest(['pay_tuition_refund',key]))
                assert frappe.db.get_value(dt,name,'status',for_update=True)=='Approved'
                assert not frappe.db.get_value(dt,name,'payment_entry',for_update=True)
                assert not frappe.db.get_value(dt,name,'credit_journal',for_update=True)
                assert float(frappe.db.get_value('Fees',fee,'outstanding_amount',for_update=True))==outstanding_before
                fault_stages.append(phase)
            shares_before=frappe.db.count('DocShare',{'user':users['finance_manager']})
            payout=as_user('finance_manager',lambda:tuition_refund_cmd.pay_tuition_refund(
                'native_refund_independent_pay_0001',name))
            assert frappe.db.count('DocShare',{'user':users['finance_manager']})==shares_before
            assert payout['status']=='Paid' and float(payout['approved_amount'])==50.0,payout
            assert payout['credit_journal'] and payout['payment_entry']
            paid_case=desk_case('finance_manager','finance')
            assert payout['credit_journal'] in paid_case['detail'] and payout['payment_entry'] in paid_case['detail']
            assert not paid_case.get('action') and not paid_case.get('actions')
            assert frappe.db.get_value(dt,name,'status')=='Paid'
            source_receipt_frozen('Paid')
            assert float(frappe.db.get_value('Fees',fee,'outstanding_amount'))==outstanding_before
            payout_replay=as_user('finance_manager',lambda:tuition_refund_cmd.pay_tuition_refund(
                'native_refund_independent_pay_0001',name))
            assert payout_replay==payout
            assert denied(lambda:as_user('finance_manager',lambda:tuition_refund_cmd.pay_tuition_refund(
                'native_refund_second_key_denied_01',name)))
            frappe.set_user('Administrator');frappe.delete_doc('User Permission',allowed_company.name)
            frappe.clear_cache()
            for native_type,native_name in (('Journal Entry',payout['credit_journal']),('Payment Entry',payout['payment_entry'])):
                frappe.db.savepoint('refund_single_artifact_cancel')
                try:
                    document=frappe.get_doc(native_type,native_name)
                    document.flags.ignore_permissions=True
                    try:
                        document.cancel()
                    except frappe.PermissionError as exc:
                        assert 'paired reversal' in str(exc),str(exc)
                    else:
                        raise AssertionError('Independent refund artifact cancellation bypassed the pair')
                finally:
                    frappe.db.rollback(save_point='refund_single_artifact_cancel')
            assert denied(lambda:as_user('finance_officer',lambda:tuition_refund_cmd.request_tuition_refund(
                'native_refund_after_pay_ceiling_01',original.student,original.company,fee,'51.00',
                'SYN over remaining collected tuition','Synthetic ceiling check after actual payout')))
            alternate=as_user('finance_officer',lambda:
                tuition_refund_cmd.request_tuition_refund(
                    'native_refund_denial_case_0001',original.student,
                    original.company,fee,'20.00',
                    'Second synthetic independent review case',
                    'Synthetic collection and rejection evidence'))
            rejected=as_user('general_manager',lambda:
                tuition_refund_cmd.deny_tuition_refund(
                    'native_refund_gm_deny_000001',alternate['name']))
            assert rejected['status']=='Denied'
            denied_events=frappe.db.get_all('TH Placement Audit Event',
                filters={'target':alternate['name']},
                fields=['action','after_hash','before_hash'])
            assert len(denied_events)==2,denied_events
            assert all(row.after_hash and len(row.after_hash)==64
                       for row in denied_events),denied_events
            assert frappe.db.count('Payment Entry')==original_payments+1
            assert frappe.db.count('GL Entry')==original_gl+4
            return {'request':name,'allowed_role_count':len(allowed),
                    'unauthorized_roles_denied':2,
                    'adversarial_command_denials':8,
                    'idempotent_same_key_replay':True,
                    'branch_scoped_document_and_list_denied':True,
                    'gm_approved':approval['status']=='Approved',
                    'separate_case_denied':rejected['status']=='Denied',
                    'audit_events_verified':5,'independent_native_pair_posted':True,
                    'payer_needs_no_finance_officer_role':True,'payout_scope_denials':scoped_denials,
                    'idempotent_payout_replay':True,'individual_artifact_cancellation_denied':2,
                    'original_outstanding_preserved':True,'payment_entry':payout['payment_entry'],
                    'credit_journal':payout['credit_journal'],'real_post_submit_failures_rolled_back':fault_stages,
                    'staff_refund_desk_actions_context_links_and_branch_denial':True,
                    'source_receipt_cancel_cost_center_allocation_frozen':frozen_stages}
        refund_visibility_proof=check('native-tuition-refund-list-document-role-parity',traced(tuition_refund_read_list_parity))
        def refund_unpaid_approval_withdrawal():
            from toefl_house.finance import tuition_refund_commands as cmd
            original=frappe.get_doc('TH Tuition Refund Request',refund_visibility_proof['request'])
            counts={dt:frappe.db.count(dt) for dt in ('Journal Entry','Payment Entry','GL Entry','Payment Ledger Entry','DocShare')}
            created=as_user('refund_officer',lambda:cmd.request_tuition_refund(
                'native_void_request_0001',original.student,original.company,original.fees,'40.00',
                'SYN approval withdrawal qualification','SYN documentary evidence'))
            name=created['name']
            as_user('general_manager',lambda:cmd.approve_tuition_refund('native_void_approve_0001',name,'SYN original approval evidence'))
            assert denied(lambda:as_user('refund_officer',lambda:cmd.request_tuition_refund(
                'native_void_reserved_ceiling',original.student,original.company,original.fees,'11.00',
                'SYN reserved ceiling check','SYN evidence')))
            assert denied(lambda:as_user('finance_manager',lambda:cmd.void_tuition_refund(
                'native_void_wrong_role_0001',name,'SYN wrong-role withdrawal')))['denied']=='PermissionError'
            assert denied(lambda:as_user('general_manager',lambda:cmd.void_tuition_refund(
                'native_void_empty_reason_0001',name,' ')))
            withdrawn=as_user('general_manager',lambda:cmd.void_tuition_refund(
                'native_void_success_0001',name,'SYN case withdrawn before any cash payout'))
            assert withdrawn['status']=='Voided'
            assert as_user('general_manager',lambda:cmd.void_tuition_refund(
                'native_void_success_0001',name,'SYN case withdrawn before any cash payout'))==withdrawn
            row=frappe.get_doc('TH Tuition Refund Request',name)
            assert row.approved_by==users['general_manager'] and float(row.approved_amount)==40
            assert row.approval_evidence=='SYN original approval evidence'
            assert row.voided_by==users['general_manager'] and row.void_reason and row.voided_on
            assert denied(lambda:as_user('finance_manager',lambda:cmd.pay_tuition_refund('native_void_pay_denied_0001',name)))
            assert denied(lambda:as_user('general_manager',lambda:cmd.void_tuition_refund(
                'native_void_paid_denied_0001',original.name,'A Paid case cannot be voided')))
            replacement=as_user('refund_officer',lambda:cmd.request_tuition_refund(
                'native_void_released_ceiling',original.student,original.company,original.fees,'50.00',
                'SYN released reservation check','SYN new independently documented case'))
            as_user('general_manager',lambda:cmd.deny_tuition_refund('native_void_replacement_deny',replacement['name']))
            events=frappe.get_all('TH Placement Audit Event',filters={'target':name},fields=['action','before_hash','after_hash'])
            assert {row.action for row in events}=={'request_tuition_refund','approve_tuition_refund','void_tuition_refund'}
            assert len(events)==3 and all(row.after_hash for row in events)
            assert counts=={dt:frappe.db.count(dt) for dt in counts}
            return dict(request=name,status='Voided',approval_history_preserved=True,reservation_released=True,
                paid_case_refused=True,wrong_role_refused=True,exact_replay=True,audit_events=3,native_financial_counts_unchanged=True)
        check('native-tuition-refund-unpaid-approval-withdrawal',traced(refund_unpaid_approval_withdrawal))
        def refund_atomic_failure_preserves_caller():
            from toefl_house.atomic_commands import execute_atomic
            frappe.set_user('Administrator')
            prior=frappe.get_doc(dict(doctype='Note',title='SYN atomic refund prior caller write',public=0)).insert()
            point_before={dt:frappe.db.count(dt) for dt in ('TH Placement Operation','TH Placement Audit Event','GL Entry','Payment Entry')}
            key='native_refund_atomic_failure_0001'
            attempted=[]
            def failing_work(actor):
                note=frappe.get_doc(dict(doctype='Note',title='SYN atomic refund failed command write',public=0)).insert(ignore_permissions=True)
                attempted.append(note.name)
                raise frappe.ValidationError('SYN controlled post-write failure')
            try:
                as_user('finance_manager',lambda:execute_atomic('pay_tuition_refund',key,
                    {'request':refund_visibility_proof['request']},failing_work))
            except frappe.ValidationError as exc:
                assert str(exc)=='SYN controlled post-write failure',str(exc)
            else:
                raise AssertionError('Atomic failure probe unexpectedly succeeded')
            # No outside rollback here: prove the helper itself restored its
            # attempt while retaining a caller write from before its savepoint.
            assert attempted and frappe.db.exists('Note',prior.name)
            assert not frappe.db.exists('Note',attempted[0])
            assert not frappe.db.exists('TH Placement Operation',digest(['pay_tuition_refund',key]))
            assert point_before=={dt:frappe.db.count(dt) for dt in point_before}
            frappe.set_user('Administrator')
            frappe.delete_doc('Note',prior.name)
            return {'real_database_failure_injected':True,'caller_write_preserved':True,
                    'failed_write_operation_and_audit_rolled_back':True,'financial_counts_unchanged':True}
        check('native-refund-atomic-failure-preserves-caller',traced(refund_atomic_failure_preserves_caller))
        def student_journal_refund_bypass_denied():
            frappe.set_user('Administrator')
            fee=frappe.db.get_value('Payment Entry Reference',
                {'parent':reception_proof['amended_receipt'],
                 'reference_doctype':'Fees'},'reference_name')
            original=frappe.get_doc('Fees',fee)
            cash=frappe.get_doc('Payment Entry',reception_proof['amended_receipt']).paid_to
            before={dt:frappe.db.count(dt) for dt in ('Journal Entry','GL Entry')}
            attempts=0
            for party_type, reference in (('Student',None),('Student','Fees'),(None,'Fees')):
                frappe.db.savepoint('student_journal_containment')
                try:
                    journal=frappe.get_doc(dict(doctype='Journal Entry',
                        voucher_type='Journal Entry',company=original.company,
                        posting_date=original.posting_date,
                        accounts=[dict(account=original.receivable_account,
                            party_type=party_type,party=original.student if party_type else None,
                            reference_type=reference,reference_name=fee if reference else None,
                            debit_in_account_currency=1,cost_center=original.cost_center),
                            dict(account=cash,credit_in_account_currency=1,
                                 cost_center=original.cost_center)]))
                    try:
                        journal.insert(ignore_permissions=True)
                    except frappe.ValidationError as exc:
                        assert 'Student/Fees Journal Entries require' in str(exc),str(exc)
                        attempts+=1
                    else:
                        raise AssertionError('Direct Student/Fees journal bypass accepted')
                finally:
                    frappe.db.rollback(save_point='student_journal_containment')
            assert before=={dt:frappe.db.count(dt) for dt in before}
            return {'real_native_insert_denials':attempts,'journal_and_gl_counts_unchanged':True}
        check('native-student-journal-refund-bypass-denied',traced(student_journal_refund_bypass_denied))
        def native_unequal_solar_installments():
            # Keep this positive native posting test at the END: it appends a
            # new synthetic Owner billing-policy version, and must not change
            # the earlier legacy billing/cashier/correction fixtures.
            from datetime import date
            from toefl_house.finance import installments as fin_inst
            from toefl_house.finance import shamsi as solar
            frappe.set_user('Administrator')
            enrollment=odcp_learners['installment']['program_enrollment']
            assert not frappe.db.exists('Fees',
                {'program_enrollment':enrollment,'docstatus':('!=',2)})
            posting=frappe.utils.add_days(frappe.utils.today(),1)
            # Governing versions are strictly monotone: the existing
            # synthetic Finance journey already adds a version effective
            # today. Exercise tomorrow's effective version under a test-only
            # simulated tomorrow clock, never backdate/overwrite the policy.
            # Both Owner command and issuance read this same mock site date.
            with patch('frappe.utils.today',return_value=posting):
                version=as_user('course_owner',lambda:billp.set_billing_policy_version(
                    'native_solar_inst_policy_0001','SYN-BILLING',posting,
                    'SYN independently authorized 60/40 Solar-month finance fixture',
                    90,30,'any',1,2,0,'Solar Hijri Month',0,25,1))
                assert int(version['governing_allow_unequal_installments'])==1,version
                # Find the next contractual 25th; an already-past 25th in
                # this Solar month is not a future first due date.
                solar_month=solar.month_key(date.fromisoformat(posting))
                candidate_dates=solar.monthly_due_dates(solar_month,3,0,25)
                first_due=next(d for d in candidate_dates
                               if d>=date.fromisoformat(posting))
                expected_dates=solar.monthly_due_dates(
                    solar.month_key(first_due),2,0,25)
                count_before=frappe.db.count('GL Entry')
                result=as_user('finance_officer',lambda:fin_inst.issue_tuition_installment_plan(
                    'native_solar_6040_plan_00001',enrollment,fin['fee_structure'],
                    posting,str(first_due),2,shares=[60,40]))
                rows=frappe.db.get_all('Fees',
                    filters={'program_enrollment':enrollment,'docstatus':1},
                    fields=['name','docstatus','grand_total','outstanding_amount',
                            'due_date','th_installment_sequence','th_installment_count'],
                    order_by='th_installment_sequence asc')
                assert len(rows)==2,('Expected exactly two submitted native Fees',rows)
                amounts=[round(float(r.grand_total),2) for r in rows]
                assert amounts==[15000.0,10000.0],(amounts,result)
                assert round(sum(amounts),2)==25000.0,amounts
                assert [str(r.due_date) for r in rows]==[str(d) for d in expected_dates],(rows,expected_dates)
                assert [int(r.th_installment_sequence) for r in rows]==[1,2],rows
                assert all(int(r.th_installment_count)==2 for r in rows),rows
                assert all(round(float(r.outstanding_amount),2)==amount
                           for r,amount in zip(rows,amounts)),rows
                for row in rows:
                    gl=frappe.db.get_all('GL Entry',
                        filters={'voucher_type':'Fees','voucher_no':row.name,
                                 'is_cancelled':0},
                        fields=['debit','credit'])
                    assert len(gl)>0,(row.name,'No native GL posting')
                    debit=round(sum(float(x.debit) for x in gl),2)
                    credit=round(sum(float(x.credit) for x in gl),2)
                    assert debit==credit,(row.name,debit,credit)
                assert frappe.db.count('GL Entry')>count_before
                replay=as_user('finance_officer',lambda:fin_inst.issue_tuition_installment_plan(
                    'native_solar_6040_plan_00001',enrollment,fin['fee_structure'],
                    posting,str(first_due),2,shares=[60,40]))
                assert replay==result,('Installment replay is not idempotent',replay,result)
                assert frappe.db.count('Fees',{'program_enrollment':enrollment,
                                               'docstatus':('!=',2)})==2
                assert denied(lambda:as_user('finance_officer',
                    lambda:fin_inst.issue_tuition_installment_plan(
                        'native_solar_6040_repeat_001',enrollment,fin['fee_structure'],
                        posting,str(first_due),2,shares=[60,40])))
                assert frappe.db.count('Fees',{'program_enrollment':enrollment,
                                               'docstatus':('!=',2)})==2
                return {'native_fees':[r.name for r in rows],'amounts_afn':amounts,
                        'due_dates':expected_dates,'submitted':True,
                        'gl_balanced':True,'same_key_replay':True,
                        'different_key_duplicate_denied':True}
        check('native-finance-unequal-solar-installment-posting-and-gl',
              traced(native_unequal_solar_installments))
        from initial_assessment import run as qualify_initial_assessment
        check('native-owner-complete-initial-assessment-snapshot', traced(
            lambda: qualify_initial_assessment(users['course_owner'], users['finance_manager'])))
        # Run last: preserve earlier acceptance baselines and retain the new
        # synthetic Company as reproducible concurrent accounting evidence.
        from tuition_refund_races import run as qualify_refund_races
        check('native-tuition-refund-real-concurrent-transactions', traced(
            lambda: qualify_refund_races(connection_guard=context.guard_connection)))
        def deferred_refund_recovery_server_gate():
            before={dt:frappe.db.count(dt) for dt in ('Journal Entry','Payment Entry','GL Entry','TH Placement Operation','TH Placement Audit Event')}
            methods=('request_tuition_refund_reversal','approve_tuition_refund_reversal',
                     'deny_tuition_refund_reversal','reverse_tuition_refund')
            refused=0
            for label in ('receptionist','finance_manager','general_manager','teacher_one','course_owner'):
                session=login(label)
                try:
                    for method in methods:
                        response=session.post(base+'/api/method/toefl_house.finance.tuition_refund_reversal_commands.'+method,
                            json={'enable':True,'ignore_permissions':True},timeout=40)
                        assert response.status_code==403,(label,method,response.status_code)
                        assert response.json().get('exc_type')=='PermissionError'
                        assert 'Paid refund recovery is not available in this release' in response.text
                        refused+=1
                finally:session.close()
            frappe.db.rollback()
            assert before=={dt:frappe.db.count(dt) for dt in before}
            return dict(five_role_http_refusals=refused,business_records_unchanged=True,client_flags_cannot_enable=True)
        check('native-deferred-refund-recovery-server-gate',traced(deferred_refund_recovery_server_gate))
        from payroll_settlement_probe import run as qualify_payroll_settlement
        check('native-payroll-multi-period-settlement-and-cancellation', traced(
            lambda: qualify_payroll_settlement(cfx['company'])))
        report['status']='pass'

    except Exception as exc:
        report['status']='fail';report['failure']={'type':type(exc).__name__,'message':str(exc)[:600]}
        print('Native qualification failed:',type(exc).__name__,str(exc)[:600],flush=True)
        print(traceback.format_exc(),flush=True)
    finally:
        output.write_text(json.dumps(report,indent=2,default=str)+'\n')
        frappe.destroy()
    return 0 if report['status']=='pass' else 1


if __name__=='__main__':raise SystemExit(main())
