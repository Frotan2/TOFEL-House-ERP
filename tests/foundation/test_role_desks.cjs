/*
 * Contract for the role-desk product layer (docs/ROLE-DESKS.md).
 *
 * Pinned here, offline:
 *
 * 1. The tie-out: the client SURFACES, the shipped Page JSON files, the
 *    Python DESKS registry in desk/__init__.py and the hooks wiring must
 *    agree — the lesson of the command-centre audience incident is that a
 *    surface defined in three places drifts unless one test reads all three.
 * 2. The guided actions: every dialog maps a real, whitelisted owned command
 *    endpoint with exactly its reviewed signature, and a fresh idempotency
 *    key is generated per submit.
 * 3. The behavior: sections render real payload data escaped (a hostile
 *    record name must never become markup), every section has an explicit
 *    empty state, a failed desk load renders an actionable error with a
 *    retry instead of a hanging spinner, and a successful guided action
 *    refreshes the desk.
 * 4. No forbidden read/CRUD primitive: the desks read through their one
 *    whitelisted projection endpoint per desk, nothing else.
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.resolve(__dirname, "../..");
const APP = path.join(ROOT, "apps/toefl_house/toefl_house");
const SCRIPT = path.join(APP, "public/js/th_role_desks.js");
const HOOKS = path.join(APP, "hooks.py");
const DESK_INIT = path.join(APP, "desk/__init__.py");

const EXPECTED = {
	"th-reception-desk": {
		title: "TOEFL House Reception Desk",
		roles: ["Reception"],
		endpoint: "toefl_house.desk.reception.work",
		python: "toefl_house.desk.reception",
	},
	"th-academic-desk": {
		title: "TOEFL House Academic Desk",
		roles: ["Academic Manager"],
		endpoint: "toefl_house.desk.academic.work",
		python: "toefl_house.desk.academic",
	},
	"th-finance-desk": {
		title: "TOEFL House Finance Desk",
		roles: ["Finance Manager"],
		endpoint: "toefl_house.desk.finance.work",
		python: "toefl_house.desk.finance",
	},
	"th-operations-desk": {
		title: "TOEFL House Operations Desk",
		roles: ["General Manager"],
		endpoint: "toefl_house.desk.operations.work",
		python: "toefl_house.desk.operations",
	},
	"th-owner-cockpit": {
		title: "TOEFL House Owner Cockpit",
		roles: ["Course Owner"],
		endpoint: "toefl_house.desk.owner.cockpit",
		python: "toefl_house.desk.owner",
	},
	"th-academic-setup": {
		title: "TOEFL House Academic Setup",
		roles: ["Course Owner"],
		endpoint: "toefl_house.desk.setup.work",
		python: "toefl_house.desk.setup",
	},
	"th-teacher-desk": {
		title: "TOEFL House Teacher Desk",
		roles: ["Instructor"],
		endpoint: "toefl_house.desk.teacher.work",
		python: "toefl_house.desk.teacher",
	},
	"th-configuration": {
		title: "TOEFL House Configuration",
		roles: ["Course Owner"],
		endpoint: "toefl_house.desk.configuration.work",
		python: "toefl_house.desk.configuration",
	},
};

/* ------------------------------------------------------------------ loading */

function loadClient(frappeOverrides = {}) {
	const client = {};
	client.__ = (label) => label;
	client.window = { crypto: { getRandomValues(bytes) { for (let i = 0; i < bytes.length; i++) bytes[i] = i + 1; return bytes; } } };
	client.frappe = {
		pages: {},
		provide(dotted) { let target = client; for (const part of dotted.split(".")) target = target[part] ||= {}; },
		require() {},
		msgprint() {},
		set_route() {},
		call() {},
		ui: { make_app_page: () => ({ body: {}, main: { addClass() {} } }), Dialog: class { show() {} hide() {} set_value() {} } },
		...frappeOverrides,
	};
	vm.runInNewContext(fs.readFileSync(SCRIPT, "utf8"), client, { filename: SCRIPT });
	return client;
}

/* ------------------------------------------------------- static tie-out */

const client = loadClient();
const surfaces = client.toefl_house.role_desks.surfaces;
assert.deepStrictEqual(Object.keys(client.frappe.pages), [], "shared script must not pre-create unopened native pages");
{
	const first = { tagName: "DIV" };
	const navigation = loadClient({ pages: { "th-owner-cockpit": first } });
	assert.strictEqual(Object.keys(navigation.frappe.pages).length, 1);
	assert.strictEqual(navigation.frappe.pages["th-academic-setup"], undefined);
	// Mirror pageview: after fetching the next Page, native add_page creates
	// its wrapper, then the page_js file is evaluated in the same browser.
	navigation.frappe.pages["th-academic-setup"] = { tagName: "DIV" };
	vm.runInNewContext(fs.readFileSync(SCRIPT, "utf8"), navigation, { filename: SCRIPT });
	assert.strictEqual(navigation.frappe.pages["th-owner-cockpit"], first);
	assert.strictEqual(typeof navigation.frappe.pages["th-academic-setup"].on_page_load, "function");
}
// A guided action must either have a real, signature-reviewed dialog or
// explicitly tell the user that the workflow is unavailable. Never ship a
// button whose click handler silently returns without explanation.
const uiSource = fs.readFileSync(SCRIPT, "utf8");
assert(uiSource.includes("This command has no supported form yet. Nothing was submitted."),
	"unsupported commands must show actionable, fail-closed feedback");
const receptionFields = client.toefl_house.role_desks.actionFields;
const registrationFields = receptionFields["toefl_house.reception_intake.create_walkin_inquiry"];
const followupFields = receptionFields["toefl_house.reception_intake.update_walkin_inquiry"];
for (const name of ["study_mode", "contact_country", "time_zone"]) {
	assert(registrationFields.some(field => field.fieldname === name),
		"Reception registration must capture international learner " + name);
	assert(followupFields.some(field => field.fieldname === name),
		"Reception must amend international learner " + name + " with audit");
}
assert(!registrationFields.some(field => field.fieldname === "email"),
	"Overseas online students still do not need email or a fabricated login");
assert(registrationFields.some(field => field.fieldname === "phone" && !field.reqd),
	"International contact phone remains optional");

const teacherFormFields = client.toefl_house.role_desks.actionFields["toefl_house.teaching.record_instructor_attendance"];
assert(teacherFormFields && teacherFormFields.some(field => field.fieldname === "course_schedule"),
    "Instructor form must target a native scheduled session");
assert(uiSource.includes("new Set(ids).size !== ids.length"),
    "Instructor must refuse duplicate roster identities");
const teacherSource = fs.readFileSync(path.join(APP, "desk/teacher.py"), "utf8");
assert(teacherSource.includes("toefl_house.teaching.record_instructor_attendance"),
    "Instructor desk must use own-session command");
const teacherSecurity = fs.readFileSync(path.join(APP, "security.py"), "utf8");
assert(teacherSecurity.includes('"record_instructor_attendance": "Instructor"'),
    "Instructor command must have a distinct role gate");
// The Attendance Recorder records on its command page from the guarded
// class-list read (per-student choices); no desk offers a raw-JSON form.
assert(!client.toefl_house.role_desks.actionFields["toefl_house.teaching.record_attendance"],
	"no desk may offer a typed-JSON attendance form");
const commandPages = fs.readFileSync(path.join(APP, "public/js/th_command_pages.js"), "utf8");
assert(commandPages.includes('roster: "toefl_house.teaching.attendance_roster"'),
	"the Attendance Recorder must mark students from the class list");
assert(!/json\("statuses"/.test(commandPages), "attendance marks must never be typed as JSON");
// Native report shortcuts route only to query-report/<name>; the server
// offers them only when the native report would open for this login.
assert(/route\[0\] === "query-report" && route\[1\]/.test(fs.readFileSync(path.join(APP, "public/js/th_role_desks.js"), "utf8")),
	"report links must route to the native query report");
// Assessment facets are configured through the Owner's numeric forms
// (configure_initial_assessment / revise_grading_weights); raw JSON facet
// editors stay server-only and are never offered on a desk.
for (const facet of ["components", "weights", "pass_rules", "rubrics", "progression", "retakes", "mapping"]) {
	assert(!client.toefl_house.role_desks.actionFields[`toefl_house.academic.set_assessment_${facet}`],
		`no desk may offer a raw-JSON ${facet} editor`);
}
for (const [endpoint, fields] of Object.entries(client.toefl_house.role_desks.actionFields)) {
	for (const field of fields) {
		assert(!/\bJSON\b/.test(field.label || ""), `${endpoint}.${field.fieldname} asks staff to type JSON`);
	}
}

assert.deepStrictEqual(Object.keys(surfaces).sort(), Object.keys(EXPECTED).sort(),
	"the desk surface set changed");

const deskInit = fs.readFileSync(DESK_INIT, "utf8");
const registryBlock = deskInit.split("DESKS = {")[1].split("\n}\n")[0];
for (const [slug, shape] of Object.entries(EXPECTED)) {
	assert(registryBlock.includes(`"${slug}"`), `${slug} missing from the Python DESKS registry`);
	assert(registryBlock.includes(`"${shape.roles[0]}"`), `${slug} audience missing from DESKS`);
	// Frappe Page.load_assets() uses scrub(Page.name), not the URL slug.
	const pageSourceName = slug.replace(/-/g, "_");
	const pagePath = path.join(APP, "operations/page", pageSourceName, `${pageSourceName}.json`);
	const page = JSON.parse(fs.readFileSync(pagePath, "utf8"));
	assert.strictEqual(page.doctype, "Page", slug);
	assert.strictEqual(page.module, "Operations", slug);
	assert.strictEqual(page.title, shape.title, slug);
	assert.deepStrictEqual(page.roles.map((row) => row.role), shape.roles, slug);
	assert.strictEqual(surfaces[slug].endpoint, shape.endpoint, slug);
	assert(surfaces[slug].title === shape.title, `${slug} client title drift`);
}

/* D1 recurrence guard: every read endpoint the client calls by name must
 * exist in its desk module AND carry the real @frappe.whitelist decorator —
 * an unexposed function passes every stubbed in-process test and still
 * fails at the API layer on a real bench (the Academic Setup incident). */
for (const [slug, shape] of Object.entries(EXPECTED)) {
	const parts = shape.endpoint.split(".");
	const func = parts.pop();
	const deskModule = parts.pop();
	assert.strictEqual(parts.join("."), "toefl_house.desk", `${slug}: unexpected endpoint path`);
	const py = fs.readFileSync(path.join(APP, "desk", `${deskModule}.py`), "utf8");
	const found = new RegExp(`^def\\s+${func}\\(`, "m").exec(py);
	assert(found, `${shape.endpoint}: function is missing from desk/${deskModule}.py`);
	assert(py.slice(Math.max(0, found.index - 200), found.index).includes("@frappe.whitelist"),
		`${shape.endpoint} must stay whitelisted for the browser to call it`);
}
assert(/@frappe\.whitelist\([^\n]*\)\ndef available\(/.test(deskInit),
	"the desk registry read (toefl_house.desk.available) must stay whitelisted");
// the guest contract the endpoint documents: guests get {'desks': []}, so
// the decorator must actually admit them; desk loads must never do so.
const availableDecorator = /@frappe\.whitelist\(([^\n]*)\)\ndef available\(/.exec(deskInit);
assert(/allow_guest=(True|1|true)/.test(availableDecorator[1]),
	"toefl_house.desk.available must stay allow_guest: its documented guest answer is an empty registry, not an HTTP refusal");
for (const mod of ["reception", "academic", "finance", "operations", "owner", "setup", "teacher", "configuration"]) {
	const src = fs.readFileSync(path.join(APP, "desk", `${mod}.py`), "utf8");
	assert(!/allow_guest/.test(src), `the ${mod} desk projection must never be guest-exposed`);
}
for (const [, method] of fs.readFileSync(SCRIPT, "utf8").matchAll(/"(toefl_house\.desk\.[\w.]+)"/g)) {
	const tail = method.split(".")[2];
	assert(["reception", "academic", "finance", "operations", "owner", "setup", "teacher", "configuration", "available"]
		.includes(tail), `desk client names an unresolvable module path: ${method}`);
}

const hooks = fs.readFileSync(HOOKS, "utf8");
for (const slug of Object.keys(EXPECTED)) {
	assert(hooks.includes(`"${slug}"`), `${slug} is not wired in hooks.py`);
}
assert(hooks.includes(`_DESK_PAGES = (`), "hooks must declare _DESK_PAGES for the desk pages");
assert(hooks.includes(`page_js.update({name: "public/js/th_role_desks.js" for name in _DESK_PAGES})`),
	"desk pages must use the reviewed desk client");

/* ------------------------------------------------- guided action tie-out */

const actionFields = client.toefl_house.role_desks.actionFields;
const refundStudent = actionFields["toefl_house.finance.tuition_refund_commands.request_tuition_refund"]
	.find(field => field.fieldname === "student");
assert.strictEqual(refundStudent.fieldtype, "Data",
	"refund intake must accept the bill's Student ID without requiring Student read access");
assert(Object.keys(actionFields).length >= 8, "guided actions went missing");

const endpointFiles = {
	"toefl_house.setup_presets.owner_policy_forms": ["setup_presets/owner_policy_forms.py"],
	"toefl_house.setup_presets.api": ["setup_presets/api.py"],
	"toefl_house.operations.owner_configuration": ["operations/owner_configuration.py"],
	"toefl_house.setup_presets.native_grading_scale": ["setup_presets/native_grading_scale.py"],
	"toefl_house.admission": ["admission/__init__.py"],
	"toefl_house.reception_intake": ["reception_intake.py"],
	"toefl_house.enrollment": ["enrollment/__init__.py"],
	"toefl_house.api": ["api.py"],
	"toefl_house.finance.corrections": ["finance/corrections.py"],
	"toefl_house.finance.tuition_refund_commands": ["finance/tuition_refund_commands.py"],
	"toefl_house.academic": ["academic/__init__.py"],
	"toefl_house.academic.catalog_linkage": ["academic/catalog_linkage.py"],
	"toefl_house.academic.progression": ["academic/progression.py"],
	"toefl_house.admission.policies": ["admission/policies.py"],
	"toefl_house.enrollment.exits": ["enrollment/exits.py"],
	"toefl_house.finance": ["finance/__init__.py"],
	"toefl_house.finance.policies": ["finance/policies.py"],
	"toefl_house.finance.installments": ["finance/installments.py"],
	"toefl_house.finance.cashier": ["finance/cashier.py"],
	"toefl_house.finance.collections": ["finance/collections.py"],
	"toefl_house.finance.expenses": ["finance/expenses.py"],
	"toefl_house.teaching": ["teaching/__init__.py"],
	"toefl_house.teaching.policies": ["teaching/policies.py"],
	"toefl_house.teaching.timetables": ["teaching/timetables.py"],
	"toefl_house.teaching.attendance_corrections": ["teaching/attendance_corrections.py"],
	"toefl_house.teaching.adjustment_posting": ["teaching/adjustment_posting.py"],
	"toefl_house.teaching.compensation": ["teaching/compensation.py"],
	"toefl_house.teaching.class_operations": ["teaching/class_operations.py"],
	"toefl_house.teaching.calendars": ["teaching/calendars.py"],
	"toefl_house.teaching.transfers": ["teaching/transfers.py"],
	"toefl_house.teaching.capacity": ["teaching/capacity.py"],
};
function signatureOf(method) {
	const parts = method.split(".");
	const func = parts.pop();
	const moduleKey = parts.join(".");
	const file = (endpointFiles[moduleKey] || [])[0];
	assert(file, `${method} does not resolve to a reviewed owned endpoint module`);
	const source = fs.readFileSync(path.join(APP, file), "utf8");
	const found = new RegExp(`^def\\s+${func}\\(([^)]*)\\):`, "m").exec(source);
	assert(found, `could not resolve ${func} in ${file}`);
	const position = found.index;
	assert(source.slice(Math.max(0, position - 500), position).includes("@frappe.whitelist"),
		`${method} must remain whitelisted`);
	return found[1].split(",").map((arg) => arg.trim().split("=")[0]).filter(Boolean);
}

for (const [method, fields] of Object.entries(actionFields)) {
	const signature = signatureOf(method);
	assert.strictEqual(signature[0], "request_key", `${method} must be idempotent`);
	// Array.from: `fields` comes from the vm realm and map() would keep its realm prototype.
	if (method === "toefl_house.finance.cashier.reconcile_cashier_day") {
		assert.deepStrictEqual(Array.from(fields, (field) => field.fieldname), ["company", "date"]);
		assert.deepStrictEqual(signature.slice(1), ["company", "date", "counts"]);
		continue;
	}
	if (method === "toefl_house.academic.set_assessment_policy_version") {
		assert.deepStrictEqual(Array.from(fields, (field) => field.fieldname),
			["policy", "passing_score", "retake_wait_days", "effective_from", "reason", "grading_scale"]);
		assert.deepStrictEqual(signature.slice(1),
			["policy", "effective_from", "reason", "grading_scale", "initial_facets", "passing_score", "retake_wait_days", "skill_weights"]);
		continue;
	}
	if (method === "toefl_house.setup_presets.native_grading_scale.create_owner_grading_scale") {
		assert.deepStrictEqual(Array.from(fields, (field) => field.fieldname),
			["grading_scale_name", "grade_a", "grade_b", "grade_c", "grade_d", "reason"]);
		// The desk dialog builds A-F formal intervals and sends no scope,
		// so UI-created scales keep the server default ("formal", 60% enforced).
		// Specialist scales are created only by a direct Owner call with scope.
		assert.deepStrictEqual(signature.slice(1), ["grading_scale_name", "intervals", "reason", "scope"]);
		continue;
	}
	if (method === "toefl_house.teaching.class_operations.set_class_operations_policy_version") {
		// Term inputs are ordinary fields assembled into the one terms object.
		const names = Array.from(fields, (field) => field.fieldname);
		assert.deepStrictEqual(names.slice(0, 3), ["policy", "effective_from", "reason"]);
		assert.deepStrictEqual(signature.slice(1), ["policy", "effective_from", "reason", "terms"]);
		const serverSource = fs.readFileSync(path.join(APP, "teaching/class_operations.py"), "utf8");
		const serverTerms = /^TERM_KEYS = \(([^)]*)\)/m.exec(serverSource)[1]
			.match(/"([a-z_]+)"/g).map((name) => name.slice(1, -1));
		const formTerms = names.slice(3).map((name) => {
			assert(name.startsWith("term_"), `unexpected class-operations field ${name}`);
			return name.slice(5);
		});
		const dayTerms = formTerms.filter((name) => name.startsWith("day_"));
		assert.strictEqual(dayTerms.length, 7, "every weekday must be selectable");
		assert.deepStrictEqual(["teaching_days", ...formTerms.filter((name) => !name.startsWith("day_"))].sort(),
			serverTerms.slice().sort(), "class-operations form must carry exactly the server term set");
		continue;
	}
	// Calls use named arguments; related UI fields may have a different display order.
	assert.deepStrictEqual(Array.from(fields, (field) => field.fieldname).sort(), signature.slice(1).sort(),
		`${method} dialog fields drift from the reviewed signature`);
}

/* Courtesy guards may only exist for real actions, and the one shipped must
 * mirror the server rule that conditions belong to Conditional outcomes. */
const actionGuards = client.toefl_house.role_desks.actionGuards;
for (const method of Object.keys(actionGuards)) {
	assert(actionFields[method], `a guard exists for an unknown action: ${method}`);
}
const decideGuard = actionGuards["toefl_house.admission.decide_admission"];
assert(decideGuard, "the decide_admission conditions guard went missing");
assert.strictEqual(decideGuard({ outcome: "Approved", conditions: "x" }),
	"Conditions are only recorded for Conditional outcomes.",
	"the guard must refuse conditions for a non-Conditional outcome");
assert.strictEqual(decideGuard({ outcome: "Conditional", conditions: "x" }), null);
assert.strictEqual(decideGuard({ outcome: "Approved", conditions: "" }), null);

/* The client may only call the desk projection endpoints and the registry. */
const source = fs.readFileSync(SCRIPT, "utf8");
const declaredActionKeys = Array.from(source.matchAll(/^\s*"(toefl_house\.[^"]+)": \[/gm), (match) => match[1]);
assert.strictEqual(new Set(declaredActionKeys).size, declaredActionKeys.length,
	"duplicate action definitions must not silently replace reviewed business forms");
const amountGuardLines = source.split("\n").filter((line) => line.includes(".test(String(raw))"));
assert.strictEqual(amountGuardLines.length, 1, "cash-count number validation must be identifiable");
const amountPattern = vm.runInNewContext(amountGuardLines[0].trim().split(".test(String(raw))")[0].replace(/^!/, ""));
for (const value of ["0", "1", "1.23", "5150.00"]) assert(amountPattern.test(value), `valid AFN count refused: ${value}`);
for (const value of ["", "-1", "1.234", "1e3", "NaN", "Infinity", "\\d"]) assert(!amountPattern.test(value), `invalid AFN count accepted: ${value}`);
for (const forbidden of [/frappe\.db\b/, /frappe\.client\b/, /frappe\.get_doc\b/, /frappe\.get_list\b/, /\bfetch\s*\(/, /XMLHttpRequest/, /frappe\.set_route\(\s*["']List/]) {
	assert(!forbidden.test(source), `desk client contains a forbidden primitive: ${forbidden}`);
}
assert(source.includes("frappe.call({"), "desk client must talk to the server over guarded RPC");
const allowedCalls = new Set([...Object.values(EXPECTED).map((shape) => shape.endpoint),
	"toefl_house.desk.academic.attendance_records",
	"toefl_house.desk.academic.enrollment_records",
	"toefl_house.finance.collections.get_collection_receipt",
	"toefl_house.finance.expenses.expense_options",
	"toefl_house.teaching.compensation.get_contract_revision_form",
	"toefl_house.setup_presets.api.preview_owner_initial_setup",
	"toefl_house.setup_presets.institutional_init.preview_institutional_initialization",
	"toefl_house.setup_presets.institutional_init.initialize_toefl_house",
	"toefl_house.setup_presets.owner_policy_forms.owner_form_options",
	"toefl_house.setup_presets.installer.initialize_owner_catalog",
	"toefl_house.configuration.policy_hub.list_policies",
	"toefl_house.configuration.policy_hub.policy_history",
	"toefl_house.configuration.policy_hub.compare_policy_versions",
	"toefl_house.configuration.policy_hub.update_policy_metadata",
	"toefl_house.configuration.policy_hub.duplicate_policy",
	"toefl_house.configuration.policy_hub.archive_policy",
	"toefl_house.operations.recovery_kit.create_recovery_kit",
	"toefl_house.operations.owner_configuration.set_backup_enabled",
	client.toefl_house.role_desks.registry,
	...Object.keys(actionFields)]);
for (const method of Object.keys(actionFields)) {
	// The projection endpoint must resolve to a real owned module file.
	const parts = method.split(".");
	if (parts[1] === "desk") {
		const file = (endpointFiles[`toefl_house.desk.${parts[3]}`] || [])[0];
		assert(file || ["reception", "academic", "finance", "operations", "owner", "setup"]
			.includes(parts[3]), `unknown desk module ${method}`);
	}
}
for (const [, method] of source.matchAll(/method:\s*"([\w.]+)"/g)) {
	assert(allowedCalls.has(method), `desk client calls an unreviewed endpoint: ${method}`);
}

const recoveryKitSource = fs.readFileSync(path.join(APP, "operations/recovery_kit.py"), "utf8");
assert(recoveryKitSource.includes('@frappe.whitelist(methods=["POST"])') &&
	recoveryKitSource.includes('require_authority("business_policy")') &&
	recoveryKitSource.includes("_verified_factory_release()"),
	"recovery kit creation must remain a guarded Owner POST on an approved factory release");

/* A reviewed, GET-only Course Owner setup preflight may be called.
 * The bridge must expose no mutation or write privilege. */
const ownerPreviewSource = fs.readFileSync(path.join(APP, "setup_presets/api.py"), "utf8");
assert(ownerPreviewSource.includes('def _owner():'), "setup preview has no user gate");
assert(ownerPreviewSource.includes('"Course Owner" not in frappe.get_roles(actor)'),
	"setup preview must require Course Owner");
assert(ownerPreviewSource.includes('@frappe.whitelist(methods=["GET"])'),
	"setup preview must remain GET-only");
assert(ownerPreviewSource.includes('def preview_owner_initial_setup():'),
	"setup preview has no reviewed entry point");
for (const forbidden of [/frappe\.db\.set_value\(/, /frappe\.db\.commit\(/, /\.insert\(/,
	/\.save\(/, /\.delete\(/, /@frappe\.whitelist\(methods=\["POST"\]\)/]) {
	assert(!forbidden.test(ownerPreviewSource), "setup preview must not mutate data");
}

/* ------------------------------------------------------- behavior smoke */

const HOSTILE = "<img src=x onerror=alert(1)>";

/* A deliberately small DOM: each node is its own jQuery-like chain and keeps
 * its text plus raw appended HTML, so tests can assert content AND escaping. */
function makeNode(tag = "#fragment") {
	const node = {
		tag,
		children: [],
		texts: [],
		htmls: [],
		handlers: {},
		attrs: {},
		classes: [],
		__isNode: true,
		length: 1,
	};
	node.parentNodeData = null;
	node.parent = () => node.parentNodeData || makeNode("#orphan");
	node.appendTo = (parent) => { parent.children.push(node); node.parentNodeData = parent; return node; };
	node.append = (child) => {
		if (typeof child === "string") node.htmls.push(child);
		else if (child && child.children) { node.children.push(child); child.parentNodeData = node; }
		return node;
	};
	node.text = (value) => { if (value !== undefined) { node.texts.push(String(value)); return node; } return node.texts.join(""); };
	node.addClass = (name) => { node.classes.push(name); return node; };
	node.attr = (name, value) => { if (value !== undefined) { node.attrs[name] = value; return node; } return node.attrs[name]; };
	node.on = (event, callback) => { (node.handlers[event] = node.handlers[event] || []).push(callback); return node; };
	node.find = (selector) => {
		const byTag = !selector.startsWith(".");
		const needle = byTag ? selector : selector.slice(1);
		const found = [];
		(function walk(from) {
			for (const child of from.children) {
				if (byTag ? child.tag === needle : child.classes.includes(needle)) found.push(child);
				walk(child);
			}
		})(node);
		if (found[0]) return found[0];
		const missing = makeNode("#missing");
		missing.length = 0; // behave like an empty jQuery set
		return missing;
	};
	node.empty = () => { node.children = []; node.texts = []; node.htmls = []; return node; };
	node.remove = () => {
		if (node.parentNodeData) {
			const index = node.parentNodeData.children.indexOf(node);
			if (index >= 0) node.parentNodeData.children.splice(index, 1);
		}
		return node;
	};
	node.val = (value) => { if (value !== undefined) { node.attrs.value = value; return node; } return node.attrs.value || ""; };
	node.click = () => { (node.handlers.click || []).forEach((handler) => handler({ preventDefault() {} })); return node; };
	node.trigger = (type, data) => { (node.handlers[type] || []).forEach((handler) => handler(data || { preventDefault() {} })); return node; };
	return node;
}

/* Only the raw interpolated markup matters for XSS: .text() content is
 * escaped by the DOM by construction, so it is excluded here. */
function serializeRaw(start) {
	let out = "";
	(function walk(node) {
		for (const chunk of node.htmls) out += chunk;
		for (const child of node.children) walk(child);
	})(start);
	return out;
}

function findAll(start, classname) {
	const found = [];
	(function walk(node) { for (const child of node.children) { if (child.classes.includes(classname)) found.push(child); walk(child); } })(start);
	return found;
}

function serialize(start) {
	let out = "";
	(function walk(node) {
		out += node.texts.join("");
		for (const chunk of node.htmls) out += chunk;
		for (const child of node.children) walk(child);
	})(start);
	return out;
}

/* Minimal HTML parser so static markup like "<table><thead></thead>…" gets
 * a real tree: the client builds tables as static HTML and then .find()s into
 * them, exactly like it would against jQuery. */
function parseHtml(html) {
	const root = makeNode("#fragment");
	const stack = [root];
	const pattern = /<(\/)?([\w-]+)((?:[^>"]|"[^"]*")*)>/g;
	let last = 0;
	let match;
	while ((match = pattern.exec(html))) {
		const before = html.slice(last, match.index);
		if (before) stack[stack.length - 1].htmls.push(before);
		const [, closing, tag, attrs] = match;
		if (closing) {
			for (let i = stack.length - 1; i > 0; i--) {
				if (stack[i].tag === tag) { stack.length = i; break; }
			}
		} else {
			const node = makeNode(tag);
			const classes = /class=['"]([^'"]+)['"]/.exec(attrs);
			if (classes) node.classes.push(...classes[1].split(" "));
			const parent = stack[stack.length - 1];
			parent.children.push(node);
			node.parentNodeData = parent;
			stack.push(node);
		}
		last = pattern.lastIndex;
	}
	if (last < html.length) stack[stack.length - 1].htmls.push(html.slice(last));
	return root.children[0] || root;
}

function $(arg) {
	if (typeof arg === "string" && arg.startsWith("<")) return parseHtml(arg);
	if (arg && arg.__isNode) return arg;
	return makeNode();
}

function payloadWith(queueItems, factValue) {
	return {
		desk: "th-reception-desk",
		title: "TOEFL House Reception Desk",
		sections: [
			{
				id: "funnel", title: "Applicant funnel", kind: "facts",
				facts: [
					{ label: "Results awaiting intake", definition: `Released results for ${HOSTILE}`, value: factValue, owner: "Admission Officer" },
				],
				empty: { title: "empty-title", body: "empty-body" },
			},
			{
				id: "people", title: "People in the funnel", kind: "queue",
				items: queueItems,
				empty: { title: "No open applicants", body: "No applicant is in Applied status right now." },
			},
			{
				id: "handover", title: "Ready for admission intake", kind: "queue",
				items: [],
				empty: { title: "No released result is waiting", body: "Every released placement result is attached." },
			},
		],
	};
}

function runScenario({ workPayload, deskSlug = "th-reception-desk", failFirstWork = false, failLookup = false, deferLookup = false, deferRegister = false, deferWorkAfterFirst = false, lookupReply = null, cashReply = null, cashError = null, cashCurrentReceipt = null, cashReadFails = false, attendanceReply = null, readableSources = [] }) {
	const calls = [];
	const dialogs = [];
	const pendingLookups = [];
	const pendingWorks = [];
	const pendingRegistrations = [];
	const routed = [];
	const printed = [];
	const confirmations = [];
	const body = $("body").appendTo({ children: [] });
	let workCalls = 0;
	let logoutCalls = 0;
	const frappe = {
		pages: { [deskSlug]: { tagName: "DIV" } },
		app: { logout() { logoutCalls += 1; } },
		provide() {},
		require() {},
		set_route(route) { routed.push(route); },
		model: { can_read(doctype) { return readableSources.includes(doctype); } },
		msgprint(opts) { printed.push(opts); },
		confirm(message, callback) { confirmations.push({ message, callback }); },
		ui: {
			make_app_page() { return { body, main: { addClass() {} } }; },
			Dialog: class {
				constructor(opts) { this.opts = opts; this.values = {}; dialogs.push(this); }
				set_value(field, value) { this.values[field] = value; }
				show() {}
				hide() { this.hidden = true; }
				submit(values) { this.opts.primary_action(values); }
			},
		},
		call(opts) {
			calls.push(opts);
			if (opts.method === "toefl_house.desk.academic.attendance_records") {
				opts.callback({ message: attendanceReply });
				return;
			}
			if (opts.method === "toefl_house.finance.collections.get_collection_receipt" && cashReply) {
				if (cashReadFails) { opts.error(); return; }
				opts.callback({ message: cashCurrentReceipt || cashReply.receipt || cashReply });
				return;
			}
			if (opts.method.startsWith("toefl_house.finance.collections.") && cashError) {
				// Native request.js's 417 handler passes parsed JSON directly.
				opts.error(cashError);
				return;
			}
			if (opts.method.startsWith("toefl_house.finance.collections.") && cashReply) {
				opts.callback({ message: cashReply });
				return;
			}
			if (opts.method === "toefl_house.desk.available") {
				opts.callback({ message: { desks: [{ slug: "th-finance-desk", title: "TOEFL House Finance Desk" }] } });
				return;
			}
			if (opts.method === EXPECTED[deskSlug].endpoint) {
				workCalls += 1;
				if (failFirstWork && workCalls === 1) { opts.error(); return; }
				if (deferWorkAfterFirst && workCalls > 1) {
					pendingWorks.push(opts);
					return;
				}
				opts.callback({ message: workPayload });
				return;
			}
			if (opts.method === "toefl_house.desk.reception.lookup") {
				if (deferLookup) { pendingLookups.push(opts); return; }
				if (failLookup) { opts.error(); return; }
				opts.callback({ message: lookupReply || { items: [hostileItem], students: [] } });
				return;
			}
			if (opts.method === "toefl_house.reception_intake.create_walkin_inquiry") {
				if (deferRegister) { pendingRegistrations.push(opts); return; }
				opts.callback({ message: { name: "INQ-TEST", status: "New" } });
				return;
			}
			if (opts.method === "toefl_house.reception_intake.update_walkin_inquiry") {
				opts.callback({ message: { name: "INQ-TEST", status: opts.args.status } });
				return;
			}
			if (opts.method.startsWith("toefl_house.teaching.timetables.")) {
				opts.callback({ message: { name: opts.args.template || opts.args.code, status: "Active" } });
				return;
			}
			if (opts.method === "toefl_house.admission.review_admission") {
				opts.callback({ message: { name: HOSTILE, status: HOSTILE } });
				return;
			}
			throw new Error(`unexpected call ${opts.method}`);
		},
	};
	const sandbox = {
		$: (arg) => $(arg),
		__: (label) => label,
		window: { crypto: { getRandomValues(bytes) { for (let i = 0; i < bytes.length; i++) bytes[i] = i + 1; return bytes; } } },
		frappe,
	};
	frappe.provide = (dotted) => { let target = sandbox; for (const part of dotted.split(".")) target = target[part] ||= {}; };
	vm.runInNewContext(fs.readFileSync(SCRIPT, "utf8"), sandbox, { filename: SCRIPT });
	frappe.pages[deskSlug].on_page_load(body);
	return { calls, dialogs, pendingLookups, pendingWorks, pendingRegistrations, confirmations, routed, printed, body, frappe,
		get workCalls() { return workCalls; }, get logoutCalls() { return logoutCalls; } };
}

{
	const scope = "toefl_house.teaching.timetables.";
	const fullSlot = { weekday: "Sat", from_time: "08:00:00", to_time: "09:10:00",
		course: "Native course", room: "", instructor: "" };
	const setPattern = { endpoint: scope + "set_timetable_slots", label: "Edit weekly slots",
		args: { template: "WEEKLY", slots: [fullSlot] } };
	const changeStatus = { endpoint: scope + "set_timetable_template_status", label: "Retire template",
		args: { template: "WEEKLY", active: "false" } };
	const queue = [{ id: "WEEKLY", person: "Weekly pattern", status: "Active",
		actions: [setPattern, changeStatus] }];
	const payload = payloadWith(queue, "1");
	const createEndpoint = scope + "create_timetable_template";
	payload.sections.find((row) => row.id === "people").actions = [
		{ endpoint: createEndpoint, label: "Create timetable template", args: {} },
	];
	const scenario = runScenario({ deskSlug: "th-academic-setup",
		workPayload: payload, readableSources: ["Course"] });
	for (const action of findAll(scenario.body, "th-queue-action")) action.click();
	const edit = scenario.dialogs[0];
	const retire = scenario.dialogs[1];
	const grid = edit.opts.fields.find((field) => field.fieldname === "slots");
	assert.strictEqual(grid.fieldtype, "Table", "the Owner edits a grid, not a JSON field");
	assert.deepStrictEqual(JSON.parse(JSON.stringify(grid.data)), [fullSlot]);
	assert.strictEqual(grid.fields.find((field) => field.fieldname === "course").fieldtype, "Link");
	assert.strictEqual(grid.fields.find((field) => field.fieldname === "room").fieldtype, "Data",
		"do not fetch records the Owner cannot read natively");
	assert.strictEqual(grid.fields.find((field) => field.fieldname === "course").formatter(HOSTILE),
		client.toefl_house.role_desks.escapeText(HOSTILE));
	edit.submit({ template: "WEEKLY", slots: [], reason: "Approved" });
	assert.strictEqual(scenario.confirmations.length, 0, "never replace the whole pattern with an empty grid");
	edit.submit({ template: "WEEKLY", slots: [{ ...fullSlot, name: "skip metadata", idx: 1 }],
		reason: "Approved" });
	assert.strictEqual(scenario.calls.some((call) => call.method === setPattern.endpoint), false,
		"replacing a pattern requires explicit confirmation");
	assert(scenario.confirmations[0].message.includes("complete weekly pattern"));
	scenario.confirmations[0].callback();
	const request = scenario.calls.find((call) => call.method === setPattern.endpoint);
	assert.deepStrictEqual(JSON.parse(request.args.slots), [fullSlot]);
	assert.strictEqual(request.args.template, "WEEKLY");
	assert.strictEqual(request.args.reason, "Approved");
	assert(edit.hidden && scenario.workCalls === 2, "a successful write refreshes the scoped desk");
	retire.submit({ template: "WEEKLY" });
	assert(scenario.confirmations[1].message.includes("future generation"));
	scenario.confirmations[1].callback();
	assert.strictEqual(scenario.calls.find((call) => call.method === changeStatus.endpoint).args.active, "false");
	findAll(scenario.body, "th-section-actions")[0].children[0].click();
	const create = scenario.dialogs[2];
	const mode = create.opts.fields.find((field) => field.fieldname === "delivery_mode");
	assert(mode.reqd && mode.options.startsWith("\n") && !mode.default,
		"the Owner makes an explicit delivery-mode choice");
	assert(!create.opts.fields.some((field) => ["code", "slots"].includes(field.fieldname)),
		"setup generates the stable reference and leaves the pattern empty");
	create.submit({ title: "Next pattern", delivery_mode: "Hybrid",
		program: "", branch: "", description: "" });
	const creation = scenario.calls.find((call) => call.method === createEndpoint);
	assert.strictEqual(creation.args.delivery_mode, "Hybrid");
	assert.strictEqual(creation.args.code, "NEXT-PATTERN");
	assert(!Object.hasOwn(creation.args, "slots"));
}

// Every staff desk, including a failed/denied projection, must offer native
// session termination without relying on an eligible Workspace sidebar.
for (const deskSlug of Object.keys(EXPECTED)) {
	for (const failFirstWork of [false, true]) {
		const scenario = runScenario({ deskSlug, failFirstWork, workPayload: payloadWith([], "0") });
		const signOut = findAll(scenario.body, "th-sign-out");
		assert.strictEqual(signOut.length, 1, `${deskSlug}: one independent sign-out control`);
		assert.strictEqual(signOut[0].tag, "button", `${deskSlug}: keyboard-accessible sign-out button`);
		assert.strictEqual(serialize(signOut[0]), "Sign out", `${deskSlug}: clear sign-out label`);
		if (failFirstWork) assert(findAll(scenario.body, "th-alert--danger").length, `${deskSlug}: failed view exercised`);
		assert.strictEqual(scenario.logoutCalls, 0, `${deskSlug}: rendering must not log out`);
		const callsBefore = scenario.calls.length;
		signOut[0].click();
		assert.strictEqual(scenario.logoutCalls, 1, `${deskSlug}: one click invokes native logout exactly once`);
		assert.strictEqual(scenario.calls.length, callsBefore, `${deskSlug}: sign-out issues no business command`);
	}
}

const hostileItem = {
	id: "ADM-0001",
	person: HOSTILE,
	detail: "Program X",
	status: HOSTILE,
	stage: "Admission review",
	stage_definition: "Waiting for the approver",
	next: `Record the outcome for ${HOSTILE}`,
	next_role: "Admission Approver",
	waiting_since: "2026-09-17",
	action: {
		role: "Admission Reviewer",
		endpoint: "toefl_house.admission.review_admission",
		label: "Send for review",
		args: { name: "ADM-0001", expected_version: 2 },
	},
	actions: [
		{
			role: "Admission Reviewer",
			endpoint: "toefl_house.academic.set_next_level",
			label: `Set progression for ${HOSTILE}`,
			args: { level: "ADM-0001", next_level: "" },
		},
	],
};

{
	const scenario = runScenario({ workPayload: payloadWith([hostileItem], HOSTILE) });

	// The registry strip rendered the other desk and routes on click.
	assert.deepStrictEqual(scenario.routed, [], "no navigation before a click");
	const stripLinks = findAll(scenario.body, "th-desk-link");
	assert.strictEqual(stripLinks.length, 1, "the desk strip must render the registry answer");
	stripLinks[0].click();
	assert.deepStrictEqual(scenario.routed, ["th-finance-desk"], "the desk strip must route to the other desk");

	// Escaping: no hostile markup may survive as markup anywhere in the desk.
	const rendered = serialize(scenario.body);
	const renderedMarkup = serializeRaw(scenario.body);
	assert(!/<img\s/i.test(renderedMarkup), "hostile markup must never become an element");
	assert(rendered.includes("<img src=x onerror=alert(1)>"), "hostile text must still be shown (escaped, via .text)");
	assert(rendered.includes("Results awaiting intake"), "fact labels render");
	assert(rendered.includes("No released result is waiting"), "empty state renders for the empty section");
	assert(rendered.includes("Your desks:"), "the desk strip renders the registry answer");

	// Queue actions: the primary plus the contextual secondary the server
	// authorized; both are real mapped commands.
	const actionButtons = findAll(scenario.body, "th-queue-action");
	assert.strictEqual(actionButtons.length, 2,
		"exactly the server-authorized actions render (primary + secondary)");
	const before = scenario.calls.filter((call) => call.method === "toefl_house.admission.review_admission").length;
	actionButtons[0].click();
	assert.strictEqual(scenario.dialogs.length, 1, "the guided action opens one dialog");
	const dialog = scenario.dialogs[0];
	const fieldNames = Array.from(dialog.opts.fields, (field) => field.fieldname);
	assert.deepStrictEqual(fieldNames, ["request_key", "name", "expected_version"],
		"dialog must mirror the reviewed endpoint signature plus the request key");
	const requestKeyField = dialog.opts.fields[0];
	assert(requestKeyField.default && requestKeyField.default.length >= 16,
		"a fresh idempotency key must be pre-generated");
	assert.strictEqual(requestKeyField.read_only, 1,
		"the key is transport, not a decision input: shown for retry, locked from editing");
	assert(String(requestKeyField.label).includes("Request reference"),
		"the key's label must speak staff language, not plumbing");
	assert.strictEqual(dialog.values.name, "ADM-0001", "the server prefill must reach the dialog");
	assert.strictEqual(dialog.values.expected_version, 2, "the version prefill must reach the dialog");
	dialog.submit({ request_key: requestKeyField.default, name: "ADM-0001", expected_version: 2 });
	const commandCalls = scenario.calls.filter((call) => call.method === "toefl_house.admission.review_admission");
	assert.strictEqual(commandCalls.length, before + 1, "the guarded command is submitted once");
	assert.strictEqual(commandCalls[0].args.request_key, requestKeyField.default,
		"the same idempotency key must be submitted");
	// The result dialog must escape a hostile server response too.
	assert.strictEqual(scenario.printed.length, 1, "the result projection prints once");
	const resultMessage = scenario.printed[0].message;
	assert(!/<img\s/i.test(resultMessage), "a hostile result must not become markup");
	assert(resultMessage.includes("&lt;img"), "a hostile result must be escaped");
	// A successful guided action refreshes the desk.
	assert(scenario.workCalls >= 2, "a successful guided action refreshes the desk");

	// The contextual secondary action opens its own mapped dialog with the
	// server's prefill (proving multi-action rows don't dead-end the Owner).
	actionButtons[1].click();
	assert.strictEqual(scenario.dialogs.length, 2, "the secondary action opens one dialog");
	const secondary = scenario.dialogs[1];
	assert.deepStrictEqual(
		Array.from(secondary.opts.fields, (field) => field.fieldname),
		["request_key", "level", "next_level"],
		"the secondary dialog mirrors its reviewed signature");
	assert.strictEqual(secondary.values.level, "ADM-0001",
		"the secondary prefill reaches the dialog");
}

{
	// A contact is not an Applicant/Student. Keep their phone visible
	// only in the authorized reception search, under a separate heading.
	const scenario = runScenario({
		workPayload: payloadWith([], "0"),
		lookupReply: {
			items: [], students: [],
			inquiries: [{
				id: "INQ-001", person: "Walk-in", detail: "+93700000001 · General English",
				status: "New", stage: "Pre-registration", next: "Contact the visitor",
			}],
		},
	});
	const input = findAll(scenario.body, "th-search-input")[0];
	input.attrs.value = "0794";
	const search = [];
	(function walk(node) {
		for (const child of node.children) {
			if (child.tag === "button" && serialize(child).includes("Search")) search.push(child);
			walk(child);
		}
	})(scenario.body);
	search[0].click();
	const words = serialize(findAll(scenario.body, "th-search-results")[0]);
	assert(words.includes("Reception visits (check current stage)"),
		"reception history must not imply that linked learners are still unenrolled");
	assert(words.includes("+93700000001"));
	assert(!words.includes("In the admission funnel"),
		"reception inquiries must never be represented as academic applicants");
}

{
	// The initial route display reuses its first read; returning to a cached
	// page and explicit refresh always obtain a new authorized snapshot.
	const scenario = runScenario({ workPayload: payloadWith([hostileItem], "1"), deferWorkAfterFirst: true });
	const initialActionCount = findAll(scenario.body, "th-queue-action").length;
	assert(initialActionCount > 0, "fixture supplies available actions");
	const show = scenario.frappe.pages["th-reception-desk"].on_page_show;
	show();
	assert.strictEqual(scenario.workCalls, 1, "initial show must not duplicate the load");
	show();
	assert.strictEqual(scenario.workCalls, 2, "cached desk is refreshed on return");
	assert.strictEqual(findAll(scenario.body, "th-queue-action").length, 0, "stale queue actions are unavailable while refreshing");
	assert(serialize(scenario.body).includes("Refreshing"));
	const button = findAll(scenario.body, "th-desk-refresh")[0];
	button.click();
	assert.strictEqual(scenario.workCalls, 3, "refresh button requests latest snapshot");
	scenario.pendingWorks[0].callback({ message: payloadWith([hostileItem], "old") });
	assert.strictEqual(findAll(scenario.body, "th-queue-action").length, 0, "stale response cannot restore old actions");
	scenario.pendingWorks[1].error();
	assert(serialize(scenario.body).includes("Not loaded"), "failed refresh reports that data is unavailable");
	assert.strictEqual(findAll(scenario.body, "th-queue-action").length, 0, "failed refresh cannot expose stale actions");
	button.click();
	scenario.pendingWorks[2].callback({ message: payloadWith([hostileItem], "new") });
	assert(serialize(scenario.body).includes("Up to date"), "successful refresh confirms current snapshot");
	assert.strictEqual(findAll(scenario.body, "th-queue-action").length, initialActionCount, "current actions restored");
	assert.strictEqual(findAll(scenario.body, "th-desk-toolbar").length, 1, "no duplicate toolbar");
	const shortcuts = findAll(scenario.body, "th-work-jump");
	assert.deepStrictEqual(shortcuts.map(item => item.text()), ["Applicant funnel", "People in the funnel", "Ready for admission intake"], "only current authorized section labels appear");
	assert.strictEqual(findAll(scenario.body, "th-work-index").length, 1, "no duplicate section index on refresh");
	button.click();
	assert.strictEqual(findAll(scenario.body, "th-work-jump").length, 0, "old shortcuts cannot survive a new request");
	scenario.pendingWorks[3].callback({ message: { sections: [payloadWith([], "1").sections[0]] } });
	assert.strictEqual(findAll(scenario.body, "th-work-index").length, 0, "short desks do not get unnecessary navigation");
}

{
	// Error path: a failed desk load renders an explicit error with retry,
	// and the retry recovers into the normal sections.
	const scenario = runScenario({ workPayload: payloadWith([], "3"), failFirstWork: true });
	const alerts = findAll(scenario.body, "th-alert--danger");
	assert(alerts.length >= 1, "a failed load must show an error alert");
	const rendered = serialize(scenario.body);
	assert(rendered.includes("could not be loaded"), "the error must say what happened");
	assert(rendered.includes("Retry"), "the error must offer a retry");
	const retryButtons = [];
	(function walk(node) {
		for (const child of node.children) {
			if (child.tag === "button" && serialize(child).includes("Retry")) retryButtons.push(child);
			walk(child);
		}
	})(scenario.body);
	assert.strictEqual(retryButtons.length, 1, "exactly one retry button");
	retryButtons[0].click();
	assert.strictEqual(scenario.workCalls, 2, "retry re-requests the desk");
	const renderedAfter = serialize(scenario.body);
	assert(renderedAfter.includes("Applicant funnel"), "the retry renders the desk");
}

{
	// Two successful Reception commands may refresh concurrently. The
	// earliest GET can finish after the latest GET, but must never replace
	// the newest queue or leave an orphaned loading placeholder behind.
	const scenario = runScenario({
		workPayload: payloadWith([hostileItem], "1"), deferWorkAfterFirst: true,
	});
	const firstAction = findAll(scenario.body, "th-queue-action")[0];
	for (let i = 0; i < 2; i += 1) {
		firstAction.click();
		const dialog = scenario.dialogs[scenario.dialogs.length - 1];
		dialog.submit({ request_key: dialog.opts.fields[0].default,
			name: "ADM-0001", expected_version: 2 });
	}
	assert.strictEqual(scenario.pendingWorks.length, 2,
		"two completed writes may race to refresh the Reception desk");
	assert.strictEqual(findAll(scenario.body, "th-desk-pending-load").length, 1,
		"only the latest refresh may own a loading placeholder");
	const newer = payloadWith([{ ...hostileItem, person: "Latest queue snapshot" }], "1");
	const older = payloadWith([{ ...hostileItem, person: "Stale queue snapshot" }], "1");
	scenario.pendingWorks[1].callback({ message: newer });
	scenario.pendingWorks[0].callback({ message: older });
	let html = serialize(scenario.body);
	assert(html.includes("Latest queue snapshot"), "latest completed desk GET renders");
	assert(!html.includes("Stale queue snapshot"), "older GET cannot roll back current desk");
	assert.strictEqual(findAll(scenario.body, "th-desk-pending-load").length, 0);
	// Equally, an old network failure must not clear the Register button or
	// append a stale error panel after the current GET has succeeded.
	scenario.pendingWorks[0].error();
	html = serialize(scenario.body);
	assert(html.includes("Latest queue snapshot"));
	assert(!html.includes("could not be loaded"));
}

{
	// Empty desk: every section explains itself instead of showing nothing.
	const scenario = runScenario({ workPayload: payloadWith([], "0") });
	const rendered = serialize(scenario.body);
	assert(rendered.includes("No open applicants"), "queue empty states render");
	assert(rendered.includes("No released result is waiting"), "handover empty state renders");
}

{
	// Staff must be able to begin work even on the first day when the
	// reception queue is empty. The action is supplied by the server,
	// not exposed via a guessed browser permission.
	const payload = payloadWith([], "0");
	const register = {
		role: "Reception",
		endpoint: "toefl_house.reception_intake.create_walkin_inquiry",
		label: "Register a new visitor",
		args: { person_name: "", phone: "", program_interest: "", branch: "", notes: "" },
	};
	payload.primary_action = register;
	payload.sections.unshift({
		id: "walkins", title: "New visitors and follow-ups", kind: "queue",
		items: [],
		actions: [register],
		empty: { title: "No open reception inquiries", body: "Register the first visitor" },
	});
	const scenario = runScenario({ workPayload: payload });
	const top = findAll(scenario.body, "th-register-visitor");
	assert.strictEqual(top.length, 1, "a fresh reception desk must show its primary Register button");
	assert.strictEqual(findAll(scenario.body, "th-reception-intake").length, 1, "dedicated first-contact workspace renders");
	const empty = findAll(scenario.body, "th-section-actions");
	assert(empty.length >= 1, "empty queue must keep its server-authorized action");
	assert(serialize(scenario.body).includes("Register the first visitor"));
	top[0].click();
	assert.strictEqual(scenario.dialogs.length, 1, "register opens a single guided dialog");
	const fields = Array.from(scenario.dialogs[0].opts.fields, (row) => row.fieldname);
	assert.deepStrictEqual(fields,
		["request_key", "person_name", "phone", "program_interest",
         "study_mode", "contact_country", "time_zone", "branch", "notes"],
		"front counter should ask for real basic contact, not email or technical placement IDs");
	assert(!scenario.calls.some((call) => call.method === register.endpoint),
		"opening the form never creates a record");
}

{
	// A Reception follow-up can be submitted from the queue while a search
	// result is open. Successful POST must refresh that search's version too;
	// otherwise staff see stale information and may retry a saved change.
	const payload = payloadWith([], "0");
	payload.primary_action = {
		role: "Reception",
		endpoint: "toefl_house.reception_intake.create_walkin_inquiry",
		label: "Register a new visitor",
		args: { person_name: "", phone: "", program_interest: "", branch: "", notes: "" },
	};
	const scenario = runScenario({ workPayload: payload });
	const search = findAll(scenario.body, "th-search-bar")[0];
	const input = findAll(scenario.body, "th-search-input")[0];
	input.attrs.value = "0794357509";
	search.children.find((node) => node.tag === "button").click();
	assert.strictEqual(scenario.calls.filter((call) =>
		call.method === "toefl_house.desk.reception.lookup").length, 1);
	findAll(scenario.body, "th-register-visitor")[0].click();
	const dialog = scenario.dialogs[0];
	dialog.submit({ person_name: "Real Visitor", phone: "0794357509",
		program_interest: "GE", branch: "", notes: "" });
	const lookups = scenario.calls.filter((call) =>
		call.method === "toefl_house.desk.reception.lookup");
	assert.strictEqual(lookups.length, 2,
		"successful Reception write must re-query the searched contact");
	assert.strictEqual(lookups[1].args.query, "0794357509");
	assert.strictEqual(scenario.workCalls, 2, "the Reception overview also refreshes");
}

{
	// Frappe Dialog may return null for a cleared optional Data field.
	// Registration must still work without a phone or country, while
	// clearing the time zone during follow-up must really clear it.
	const registration = {
		role: "Reception", endpoint: "toefl_house.reception_intake.create_walkin_inquiry",
		label: "Register a new visitor",
		args: { person_name: "", phone: "", program_interest: "", branch: "", notes: "",
			study_mode: "Undecided", contact_country: "", time_zone: "" },
	};
	const payload = payloadWith([], "0");
	payload.primary_action = registration;
	const scenario = runScenario({ workPayload: payload });
	findAll(scenario.body, "th-register-visitor")[0].click();
	const form = scenario.dialogs[0];
	form.submit({ person_name: "Online Visitor", phone: null, program_interest: null,
		study_mode: "Online", contact_country: null, time_zone: null,
		branch: null, notes: null });
	const registrationCall = scenario.calls.find((call) =>
		call.method === "toefl_house.reception_intake.create_walkin_inquiry");
	for (const field of ["phone", "program_interest", "contact_country",
		"time_zone", "branch", "notes"]) {
		assert.strictEqual(registrationCall.args[field], "",
			"cleared optional " + field + " must be a truly blank value");
	}
	const followup = {
		role: "Reception", endpoint: "toefl_house.reception_intake.update_walkin_inquiry",
		label: "Update follow-up",
		args: { inquiry: "INQ-TEST", expected_version: 1, status: "New",
			study_mode: "Online", contact_country: "United Kingdom",
			time_zone: "Europe/London", notes: "Earlier note" },
	};
	// Directly expose a guarded action in a fresh queue snapshot.
	const visitor = payloadWith([{
		id: "INQ-TEST", person: "Online Visitor", status: "New",
		stage: "Pre-registration", next: "Contact visitor", action: followup,
	}], "1");
	const scenario2 = runScenario({ workPayload: visitor });
	findAll(scenario2.body, "th-queue-action")[0].click();
	scenario2.dialogs[0].submit({ inquiry: "INQ-TEST", expected_version: 1,
		status: "New", notes: null, study_mode: "Online",
		contact_country: null, time_zone: null });
	const followupCall = scenario2.calls.find((call) =>
		call.method === "toefl_house.reception_intake.update_walkin_inquiry");
	assert.strictEqual(followupCall.args.time_zone, "");
	assert.strictEqual(followupCall.args.contact_country, "");
	assert.strictEqual(followupCall.args.notes, "");
}

{
	// The newest query must own the results, even if the first HTTP response
	// comes back after the second one or after an invalid short query.
	const scenario = runScenario({ workPayload: payloadWith([], "0"), deferLookup: true });
	const input = findAll(scenario.body, "th-search-input")[0];
	const search = findAll(scenario.body, "th-search-bar")[0];
	const button = search.children.find((node) => node.tag === "button");
	input.attrs.value = "First";
	button.click();
	input.attrs.value = "Second";
	button.click();
	assert.strictEqual(scenario.pendingLookups.length, 2);
	scenario.pendingLookups[1].callback({ message: { inquiries: [
		{ id: "NEW", person: "Second visitor", stage: "Pre-registration", status: "New", next: "Call" },
	] } });
	scenario.pendingLookups[0].callback({ message: { inquiries: [
		{ id: "OLD", person: "First visitor", stage: "Pre-registration", status: "New", next: "Call" },
	] } });
	assert(serialize(scenario.body).includes("Second visitor"), "current query result remains visible");
	assert(!serialize(scenario.body).includes("First visitor"), "stale response cannot overwrite a newer result");
	input.attrs.value = "Third";
	button.click();
	input.attrs.value = "X";
	button.click();
	scenario.pendingLookups[2].callback({ message: { inquiries: [
		{ id: "LATE", person: "Late visitor", stage: "Pre-registration", status: "New", next: "Call" },
	] } });
	assert(!serialize(scenario.body).includes("Late visitor"),
		"short-query guidance invalidates previous in-flight search requests");
}

{
	// Fast double-click is common at a busy reception desk. Only one write
	// request is issued while pending; a network error allows a same-key retry.
	const register = {
		role: "Reception", endpoint: "toefl_house.reception_intake.create_walkin_inquiry",
		label: "Register a new visitor", args: { person_name: "", phone: "", program_interest: "", branch: "", notes: "" },
	};
	const payload = payloadWith([], "0");
	payload.primary_action = register;
	const scenario = runScenario({ workPayload: payload, deferRegister: true });
	findAll(scenario.body, "th-register-visitor")[0].click();
	const form = scenario.dialogs[0];
	const values = { person_name: "Real Visitor", phone: "", program_interest: "", branch: "", notes: "" };
	form.submit(values);
	form.submit(values);
	assert.strictEqual(scenario.pendingRegistrations.length, 1, "only one registration request while pending");
	const firstKey = scenario.pendingRegistrations[0].args.request_key;
	scenario.pendingRegistrations[0].error({ exc_type: "ValidationError", exception: "ValidationError: Retry" });
	form.submit(values);
	assert.strictEqual(scenario.pendingRegistrations.length, 2, "retry is possible after failure");
	assert.strictEqual(scenario.pendingRegistrations[1].args.request_key, firstKey,
		"the retry preserves the original idempotency key");
}

{
	// Closing an inquiry is irreversible. The form must not send a
	// close command without a deliberate confirmation from Reception.
	const payload = payloadWith([{
		id: "INQ-CLOSE", person: "Real Visitor", stage: "Pre-registration", status: "Contacted",
		next: "Follow up", action: {
			role: "Reception", endpoint: "toefl_house.reception_intake.update_walkin_inquiry",
			label: "Update follow-up", args: { inquiry: "INQ-CLOSE", expected_version: 1, status: "Contacted", notes: "" },
		},
	}], "0");
	const scenario = runScenario({ workPayload: payload });
	findAll(scenario.body, "th-queue-action")[0].click();
	const form = scenario.dialogs[0];
	form.submit({ inquiry: "INQ-CLOSE", expected_version: 1, status: "Closed", notes: "No longer interested" });
	const endpoint = "toefl_house.reception_intake.update_walkin_inquiry";
	assert.strictEqual(scenario.calls.filter((call) => call.method === endpoint).length, 0,
		"no irreversible closure occurs before confirmation");
	assert.strictEqual(scenario.confirmations.length, 1, "explicit closure confirmation appears");
	assert(scenario.confirmations[0].message.includes("Close this visitor inquiry?"));
	scenario.confirmations[0].callback();
	assert.strictEqual(scenario.calls.filter((call) => call.method === endpoint).length, 1,
		"confirmed closure uses the existing guarded endpoint");
}

{
	// Reception search: the lookup renders into its own results container,
	// refuses short queries with guidance, and escapes hostile matches.
	const scenario = runScenario({ workPayload: payloadWith([], "0") });
	const searchInputs = findAll(scenario.body, "th-search-input");
	assert.strictEqual(searchInputs.length, 1, "the reception desk has one search box");
	const resultsBoxes = findAll(scenario.body, "th-search-results");
	assert.strictEqual(resultsBoxes.length, 1, "the search must own a persistent results container");
	const searchButtons = [];
	(function walk(node) {
		for (const child of node.children) {
			if (child.tag === "button" && serialize(child).includes("Search")) searchButtons.push(child);
			walk(child);
		}
	})(scenario.body);
	assert.strictEqual(searchButtons.length, 1, "one search button");

	// Too short: explicit guidance, no server call.
	searchInputs[0].attrs.value = "M";
	searchButtons[0].click();
	assert(serialize(scenario.body).includes("Type more of the name"),
		"a too-short query explains itself");
	assert(!scenario.calls.some((call) => call.method === "toefl_house.desk.reception.lookup"),
		"a too-short query must not reach the server");

	// Real query: server called with the trimmed value, results rendered.
	searchInputs[0].attrs.value = "  Mercedes  ";
	searchButtons[0].click();
	const lookups = scenario.calls.filter((call) => call.method === "toefl_house.desk.reception.lookup");
	assert.strictEqual(lookups.length, 1, "the lookup runs once");
	assert.strictEqual(lookups[0].args.query, "Mercedes", "the query must be trimmed before it is sent");
	const after = serialize(scenario.body);
	assert(after.includes("In the admission funnel"), "the funnel grouping renders");
	assert(after.includes("Send for review"), "a matching applicant offers its next action");

	// Failed lookup: honest note, nothing changed.
	const failed = runScenario({ workPayload: payloadWith([], "0"), failLookup: true });
	const failedInputs = findAll(failed.body, "th-search-input");
	const failedButtons = [];
	(function walk(node) {
		for (const child of node.children) {
			if (child.tag === "button" && serialize(child).includes("Search")) failedButtons.push(child);
			walk(child);
		}
	})(failed.body);
	failedInputs[0].attrs.value = "Mercedes";
	failedButtons[0].click();
	assert(serialize(failed.body).includes("Search failed"), "a failed lookup says so");
}

{
	const receipt = { number: "PAY-001", status: "Issued", student_name: HOSTILE, amount: 100, currency: "AFN", synthetic: true };
	const item = { ...hostileItem, action: { endpoint: "toefl_house.finance.collections.record_reception_collection",
		label: "Issue cash receipt", args: { fees: "FEE-001", outstanding: 500, currency: "AFN" } } };
	delete item.action.secondary;
	const scenario = runScenario({ workPayload: payloadWith([item], "0"), cashReply: { receipt } });
	findAll(scenario.body, "th-queue-action")[0].click();
	const form = scenario.dialogs[0];
	assert.strictEqual(form.values.fees, "FEE-001");
	assert(form.opts.fields.some((field) => field.fieldname === "cash_context" && field.options.includes("500")));
	form.submit({ request_key: "native-receipt-request", fees: "FEE-001", amount: 100 });
	const request = scenario.calls.find((call) => call.method === item.action.endpoint);
	assert.deepStrictEqual(Object.keys(request.args).sort(), ["amount", "fees", "request_key"]);
	const numbered = scenario.dialogs[1];
	assert.strictEqual(numbered.opts.primary_action_label, "Print receipt");
	const markup = numbered.opts.fields[0].options;
	assert(markup.includes("SYNTHETIC TEST RECEIPT") && markup.includes("PAY-001"));
	assert(markup.includes("&lt;img") && !/<img\s/i.test(markup), "receipt facts must be escaped");
}

{
	const item = { ...hostileItem, action: { endpoint: "toefl_house.finance.collections.record_reception_collection",
		label: "Issue cash receipt", args: { fees: "FEE-001" } } };
	delete item.action.secondary;
	for (const kind of ["ValidationError", "PermissionError", "InternalServerError"]) {
		const scenario = runScenario({ workPayload: payloadWith([item], "0"),
			cashError: { exc_type: kind, exception: "frappe.exceptions." + kind + ": " + HOSTILE } });
		findAll(scenario.body, "th-queue-action")[0].click();
		const form = scenario.dialogs[0];
		form.submit({ request_key: "keep-this-retry-reference", fees: "FEE-001", amount: 100 });
		assert.strictEqual(form.hidden, undefined, "rejected commands must retain their form");
		assert.strictEqual(scenario.printed.length, 1, "every rejection needs visible feedback");
		assert(!/<img\s/i.test(scenario.printed[0].message), "error text must be escaped");
		if (kind === "ValidationError") assert(scenario.printed[0].message.includes("&lt;img"));
		else assert(!scenario.printed[0].message.includes("onerror"), "non-validation internals must stay private");
		assert.strictEqual(scenario.workCalls, 1, "a rejected command must not pretend to refresh a successful result");
	}
}

{
	// An idempotent command keeps its original receipt, even after an Owner
	// amendment. Printing must fetch current native status, not revive a void.
	const item = { ...hostileItem, action: { endpoint: "toefl_house.finance.collections.record_reception_collection",
		label: "Issue cash receipt", args: { fees: "FEE-001" } } };
	delete item.action.secondary;
	const original = { number: "PAY-OLD", status: "Issued", amount: 100, currency: "AFN", synthetic: true };
	const scenario = runScenario({ workPayload: payloadWith([item], "0"), cashReply: { receipt: original },
		cashCurrentReceipt: { ...original, status: "Void" } });
	findAll(scenario.body, "th-queue-action")[0].click();
	scenario.dialogs[0].submit({ request_key: "same-old-request", fees: "FEE-001", amount: 100 });
	assert(scenario.calls.some((call) => call.method === "toefl_house.finance.collections.get_collection_receipt"),
		"printing a saved command must re-read current native receipt status");
	assert(scenario.dialogs[1].opts.fields[0].options.includes("VOID RECEIPT"), "a void receipt must never print as active");
	const failedRead = runScenario({ workPayload: payloadWith([item], "0"), cashReply: { receipt: original }, cashReadFails: true });
	findAll(failedRead.body, "th-queue-action")[0].click();
	failedRead.dialogs[0].submit({ request_key: "same-old-request", fees: "FEE-001", amount: 100 });
	assert.strictEqual(failedRead.dialogs[0].hidden, true, "the successful posting remains successful");
	assert.strictEqual(failedRead.dialogs.length, 1, "never print a stale saved receipt when current status is unavailable");
	assert(failedRead.printed[0].message.includes("posting was saved"), "do not invite a duplicate posting after a receipt read failure");
}

/* --------------------------------------------------------------- design */

const stylesheet = fs.readFileSync(path.join(APP, "public/css/th_design_system.css"), "utf8");
for (const rule of (".th-fact-grid", ".th-fact-definition", ".th-queue", ".th-queue-action-cell",
	".th-desk-strip", ".th-search-bar")) {
	assert(stylesheet.includes(rule), `design system is missing ${rule}`);
}
const narrow = /@media \(max-width: 767\.98px\)[\s\S]*$/.exec(stylesheet);
assert(narrow && narrow[0].includes(".th-queue"), "queue tables must reflow on narrow screens");
assert(narrow && /display: block/.test(narrow[0]), "the narrow layout must stack, not squish");
assert(stylesheet.includes(":focus-visible"), "keyboard focus must stay visible");

{
	const payload = payloadWith([], "2");
	payload.sections[0].comparison = { title: "Attendance", rows: [{ label: "CLASS-A", value: 2, bar: false, drill: { attendance_group: "CLASS-A" } }] };
	const scenario = runScenario({ workPayload: payload, attendanceReply: { rows: [{ name: "ATT-A", student: HOSTILE, student_group: "CLASS-A", status: "Present" }], truncated: false } });
	const link = findAll(scenario.body, "th-drill-link")[0];
	assert(link, "class attendance must offer its scoped source read");
	link.click();
	const read = scenario.calls.find((call) => call.method === "toefl_house.desk.academic.attendance_records");
	assert.strictEqual(read.args.student_group, "CLASS-A");
	assert.deepStrictEqual(scenario.routed, [], "attendance must not route to an unavailable native list");
	const markup = scenario.dialogs[0].opts.fields[0].options;
	assert(markup.includes("ATT-A") && markup.includes("&lt;img"));
	assert(!markup.includes("<img"), "source record values must be escaped");
}

{
	const payload = payloadWith([], "2");
	payload.sections[0].facts[0].drill_path = "enrollment records list";
	const denied = runScenario({ workPayload: payload });
	findAll(denied.body, "btn-secondary").find((node) => node.texts.includes("View source records")).click();
	assert.deepStrictEqual(denied.routed, [], "a descriptive source label must never become a Page route");
	assert(denied.printed.some((message) => message.title === "Source access required"));
	const allowed = runScenario({ workPayload: payload, readableSources: ["Program Enrollment"] });
	findAll(allowed.body, "btn-secondary").find((node) => node.texts.includes("View source records")).click();
	assert.deepStrictEqual(JSON.parse(JSON.stringify(allowed.routed)), [["List", "Program Enrollment"]]);
	for (const source of ["List/Salary Slip", "List/" + HOSTILE, "__proto__"]) {
		payload.sections[0].facts[0].drill_path = source;
		const restricted = runScenario({ workPayload: payload });
		findAll(restricted.body, "btn-secondary").find((node) => node.texts.includes("View source records")).click();
		assert.deepStrictEqual(restricted.routed, []);
		assert(!restricted.printed.some((message) => /<img/i.test(message.message)), "source messages must escape native labels");
	}
}

console.log(`Role desk contract OK (${Object.keys(EXPECTED).length} desks, ` +
	`${Object.keys(actionFields).length} guided actions)`);


