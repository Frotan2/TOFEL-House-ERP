/*
 * TOEFL House Opening Balance and Migration Center (graphical wizard).
 *
 * Every number and decision stays server-side: this page only collects
 * cutover settings and historical lines, asks the server to preview them,
 * and fires the guarded commands (prepare / approve / post / settle).
 * All server text is rendered with .text() — never raw HTML.
 */
frappe.provide("toefl_house.opening_center");

(() => {
	"use strict";
	const text = (label) => __(label);
	const API = "toefl_house.finance.opening";
	const CATEGORIES = {
		STUDENT_TUITION_OUTSTANDING: { label: "Student tuition outstanding", party: ["Student"], group: "Receivable" },
		STUDENT_ADVANCE: { label: "Student advance (paid ahead)", party: ["Student"], group: "Liability" },
		SALARY_PAYABLE: { label: "Salary earned but unpaid", party: ["Employee"], group: "Payable" },
		EMPLOYEE_ADVANCE: { label: "Employee advance", party: ["Employee"], group: "Asset" },
		CASH_BALANCE: { label: "Opening cash balance", party: [], group: "Cash" },
		BANK_BALANCE: { label: "Opening bank balance", party: [], group: "Bank" },
		SUPPLIER_PAYABLE: { label: "Supplier payable", party: ["Supplier"], group: "Payable" },
		OTHER_RECEIVABLE: { label: "Other receivable", party: ["Customer", "Supplier"], group: "Receivable" },
		PREPAID_EXPENSE: { label: "Prepaid expense", party: ["", "Supplier"], group: "Asset" },
		UNPAID_EXPENSE: { label: "Unpaid expense", party: ["", "Supplier"], group: "Payable" },
		INVENTORY: { label: "Opening book inventory", party: [], group: "Stock" },
		FIXED_ASSET: { label: "Fixed asset", party: [], group: "Asset" },
		OTHER_ASSET: { label: "Other asset", party: ["", "Supplier", "Customer"], group: "Asset" },
		OTHER_LIABILITY: { label: "Other liability / existing debt", party: ["", "Supplier", "Customer"], group: "Liability" },
	};
	const REPORTS = [
		"TH Daily Financial Report", "TH Monthly Financial Report", "TH Annual Financial Report",
		"TH Cash and Bank Balance", "TH Student Outstanding Tuition", "TH Employee Salary Balance",
		"TH Accounts Receivable and Payable", "TH Income and Expense Report",
		"TH Profit and Loss Statement", "TH Balance Sheet", "TH Cash Flow Statement",
		"TH Executive Financial Dashboard", "TH Opening Settlement Voucher",
	];

	function el(tag, cls, parent, txt) {
		const node = $(document.createElement(tag));
		if (cls) node.addClass(cls);
		if (txt !== undefined) node.text(txt);
		if (parent) node.appendTo(parent);
		return node;
	}
	function field(parent, label, control) {
		const group = el("div", "form-group", parent);
		el("label", null, group, label);
		group.append(control);
		return control;
	}
	function input(type, cls) {
		return el("input", "form-control input-sm " + (cls || ""), null).attr("type", type);
	}
	function select(cls) {
		return el("select", "form-control input-sm " + (cls || ""));
	}
	function fillSelect(control, values, emptyLabel) {
		control.empty();
		if (emptyLabel !== undefined) control.append(el("option", null, null, emptyLabel).val(""));
		(values || []).forEach((value) => control.append(el("option", null, null, value).val(value)));
		return control;
	}
	function requestKey(prefix) {
		return prefix + "-" + Date.now() + "-" + Math.floor(Math.random() * 1e9);
	}
	function call(method, args, callback) {
		return frappe.call({
			method: method, args: args, freeze: true, freeze_message: text("Working…"),
			callback: (r) => callback(r && r.message),
			error: (r) => {
				const msg = (r && r.responseJSON && r.responseJSON._server_messages) || "";
				let detail = text("The server refused this action. Read the message and retry.");
				try { detail = JSON.parse(msg)[0] || detail; } catch (e) { /* keep default */ }
				frappe.msgprint({ title: text("Opening Balance Center"), message: detail, indicator: "red" });
			},
		});
	}
	function money(value) {
		const number = Number(value || 0);
		return number.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
	}

	frappe.pages["th-opening-centre"].on_page_load = (wrapper) => {
		const page = frappe.ui.make_app_page({
			parent: wrapper, title: text("Opening Balance and Migration Center"), single_column: true,
		});
		const body = page.body;
		const state = { options: null, company: null, rows: [], batch: null, keys: {} };

		const intro = el("div", "alert alert-info", body);
		intro.text(text("The TOEFL House already operates: migrate its real opening balances at your cutover date. " +
			"Student arrears, unpaid salaries, cash and bank, supplier debts, advances, book stock and assets post once as a balanced Opening Entry against Opening Balance Equity — never as new income, expense or cash receipts. " +
			"Afterwards, collect old tuition and pay old salaries from this page; every report then reconciles opening + movement = closing."));

		// ---- Step 1: cutover and accounts ---------------------------------
		const step1 = el("div", "panel panel-default", body);
		const s1head = el("div", "panel-heading", step1);
		el("strong", null, s1head, text("1 · Cutover date and accounts"));
		const s1 = el("div", "panel-body", step1);
		const row1 = el("div", "row", s1);
		const companySel = fillSelect(select(), [], text("Select company…"));
		const cutoverIn = input("date");
		const equitySel = fillSelect(select(), [], text("Select Opening Balance Equity account…"));
		const centerSel = fillSelect(select(), [], text("Company default cost center"));
		const stockAdjSel = fillSelect(select(), [], text("Stock Adjustment (inventory only)…"));
		field(el("div", "col-md-3", row1), text("Company (AFN)"), companySel);
		field(el("div", "col-md-3", row1), text("Cutover date — first live day"), cutoverIn);
		field(el("div", "col-md-3", row1), text("Opening Balance Equity account"), equitySel);
		field(el("div", "col-md-3", row1), text("Cost center"), centerSel);
		field(el("div", "col-md-3", row1), text("Stock Adjustment account"), stockAdjSel);
		el("p", "help-block", s1, text("Historical payments and earned salary dates must be before cutover. Existing tuition end and due dates may be later. The Opening Entry posts the day before cutover. Opening Balance Equity is normally retained earnings — never an Income account."));

		function companyData() {
			return (state.options && state.options.companies || []).find((c) => c.company === state.company) || null;
		}
		function accountOptionsFor(category) {
			const data = companyData();
			if (!data) return [];
			const meta = CATEGORIES[category] || {};
			return (data.accounts && data.accounts[meta.group]) || [];
		}
		function refreshCompanyControls() {
			const data = companyData();
			fillSelect(equitySel, data ? data.accounts.Equity : []);
			fillSelect(centerSel, data ? data.cost_centers : [], text("Company default cost center"));
			if (data && data.default_cost_center) centerSel.val(data.default_cost_center);
			const stockAccounts = (data && data.accounts.Asset || []).concat(data ? data.accounts.Stock : []);
			fillSelect(stockAdjSel, Array.from(new Set(stockAccounts)), text("Stock Adjustment (inventory only)…"));
			if (data && data.stock_adjustment_account) stockAdjSel.val(data.stock_adjustment_account);
			if (data && !data.afn_ready) {
				frappe.msgprint({ title: text("Currency"), indicator: "orange",
					message: text("Company") + " " + data.company + " " + text("is not configured in AFN. Opening balances post only in AFN; ask the Course Owner to correct the company currency.") });
			}
			renderRows();
		}
		companySel.on("change", () => { state.company = companySel.val() || null; refreshCompanyControls(); });

		// ---- Step 2: lines editor ------------------------------------------
		const step2 = el("div", "panel panel-default", body);
		el("div", "panel-heading", step2).append(el("strong", null, null, text("2 · Historical opening lines")));
		const s2 = el("div", "panel-body", step2);
		const toolbar = el("div", "btn-toolbar", s2);
		const addBtn = el("button", "btn btn-sm btn-default", toolbar, text("+ Add line"));
		const templateBtn = el("a", "btn btn-sm btn-default", toolbar, text("Download Excel template"));
		templateBtn.attr("href", "/api/method/" + API + ".download_opening_template").attr("target", "_blank");
		const fileIn = input("file").attr("accept", ".xlsx,.csv");
		field(toolbar, text("Import Excel / CSV (preview only)"), fileIn);
		const tableWrap = el("div", null, s2).css("overflow-x", "auto");
		const table = el("table", "table table-bordered table-condensed", tableWrap);
		const thead = el("thead", null, table);
		const headRow = el("tr", null, thead);
		["Category", "Party Type", "Party (native ID)", "Account", "Period From", "Period To", "Due Date",
		 "Gross Amount", "Already Paid", "Historical Payment Date", "Reference", "Item", "Warehouse", "Qty", "Rate", "Notes", ""]
			.forEach((h) => el("th", null, headRow, h));
		const tbody = el("tbody", null, table);

		function blankRow() {
			return { category: "STUDENT_TUITION_OUTSTANDING", party_type: "Student", party: "", account: "",
				period_from: "", period_to: "", due_date: "", gross_amount: "", already_paid: "",
				historical_payment_date: "", reference_text: "", item_code: "", warehouse: "", qty: "", rate: "", notes: "" };
		}
		function renderRows() {
			tbody.empty();
			state.rows.forEach((row, index) => {
				const tr = el("tr", null, tbody);
				const catSel = fillSelect(select("row-category"), Object.keys(CATEGORIES), text("Category…"));
				catSel.val(row.category);
				catSel.find("option").each(function () {
					const code = $(this).val();
					if (CATEGORIES[code]) $(this).text(CATEGORIES[code].label + " (" + code + ")");
				});
				el("td", null, tr).append(catSel);
				const partyTypeSel = fillSelect(select("row-party-type"), [], "");
				function refreshPartyTypes() {
					const allowed = (CATEGORIES[row.category] || {}).party || [""];
					fillSelect(partyTypeSel, allowed.length > 1 ? allowed : allowed, "");
					if (allowed.includes(row.party_type)) partyTypeSel.val(row.party_type);
					else if (allowed.length === 1) partyTypeSel.val(allowed[0]);
				}
				refreshPartyTypes();
				el("td", null, tr).append(partyTypeSel);
				const partyIn = input("text").val(row.party || "");
				el("td", null, tr).append(partyIn);
				const accSel = fillSelect(select("row-account"), accountOptionsFor(row.category), text("Account…"));
				if (row.account) accSel.val(row.account);
				el("td", null, tr).append(accSel);
				const dateFields = [["period_from", row.period_from], ["period_to", row.period_to],
					["due_date", row.due_date], ["gross_amount", row.gross_amount], ["already_paid", row.already_paid],
					["historical_payment_date", row.historical_payment_date], ["reference_text", row.reference_text],
					["item_code", row.item_code], ["warehouse", row.warehouse], ["qty", row.qty], ["rate", row.rate], ["notes", row.notes]];
				const controls = {};
				dateFields.forEach(([name, value]) => {
					const isDate = name.includes("date") || name.startsWith("period") || name === "due_date";
					const ctl = input(isDate ? "date" : (name === "gross_amount" || name === "already_paid" || name === "rate" || name === "qty" ? "number" : "text"));
					ctl.val(value || "");
					if (name === "gross_amount" || name === "already_paid" || name === "rate") ctl.attr("step", "0.01");
					controls[name] = ctl;
					el("td", null, tr).append(ctl);
				});
				const removeBtn = el("button", "btn btn-xs btn-danger", tr, "×");
				el("td", null, tr).append(removeBtn);
				function sync() {
					row.category = catSel.val();
					row.party_type = partyTypeSel.val();
					row.party = partyIn.val().trim();
					row.account = accSel.val();
					Object.keys(controls).forEach((name) => { row[name] = controls[name].val(); });
				}
				catSel.on("change", () => { sync(); row.party_type = (CATEGORIES[row.category].party[0] || ""); row.account = ""; renderRows(); });
				[catSel, partyTypeSel, partyIn, accSel, ...Object.values(controls)].forEach((c) => c.on("change input", sync));
				removeBtn.on("click", () => { state.rows.splice(index, 1); renderRows(); });
				sync();
			});
			if (!state.rows.length) {
				el("p", "help-block", tbody, text("No lines yet. Add a line, or import the Excel template — the server previews every row before anything is saved."));
			}
		}
		addBtn.on("click", () => { state.rows.push(blankRow()); renderRows(); });
		fileIn.on("change", () => {
			const file = fileIn[0].files && fileIn[0].files[0];
			if (!file) return;
			if (!state.company || !cutoverIn.val() || !equitySel.val()) {
				frappe.msgprint({ title: text("Import"), indicator: "orange",
					message: text("Choose company, cutover date and Opening Balance Equity account first (step 1).") });
				fileIn.val("");
				return;
			}
			const form = new FormData();
			form.append("file", file);
			form.append("company", state.company);
			form.append("cutover_date", cutoverIn.val());
			form.append("equity_account", equitySel.val());
			$.ajax({
				url: "/api/method/" + API + ".import_opening_excel", type: "POST", data: form,
				processData: false, contentType: false, freeze: true,
				headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
				success: (r) => {
					const data = (r && r.message) || {};
					state.rows = (data.rows || []).map((row) => Object.assign(blankRow(), row));
					renderRows();
					renderPreview(data);
					frappe.show_alert({ message: text("Import preview ready — check errors, then Preview again before preparing the batch."), indicator: "blue" });
				},
				error: () => frappe.msgprint({ title: text("Import"), indicator: "red",
					message: text("The file could not be imported. Download the template and fill it in.") }),
			});
		});

		function collectRows() {
			return state.rows.map((row) => ({
				category: row.category, party_type: row.party_type || "", party: row.party || "",
				account: row.account || "", period_from: row.period_from || "", period_to: row.period_to || "",
				due_date: row.due_date || "", gross_amount: row.gross_amount, already_paid: row.already_paid || 0,
				historical_payment_date: row.historical_payment_date || "", reference_text: row.reference_text || "",
				item_code: row.item_code || "", warehouse: row.warehouse || "", qty: row.qty || 0, rate: row.rate || 0,
				notes: row.notes || "",
			}));
		}

		// ---- Step 3: preview ------------------------------------------------
		const step3 = el("div", "panel panel-default", body);
		el("div", "panel-heading", step3).append(el("strong", null, null, text("3 · Validation preview")));
		const s3 = el("div", "panel-body", step3);
		const previewBtn = el("button", "btn btn-sm btn-primary", s3, text("Preview lines"));
		const previewOut = el("div", null, s3);
		function renderPreview(data) {
			previewOut.empty();
			if (!data) return;
			(data.errors || []).forEach((e) => {
				el("div", "alert alert-danger", previewOut, text("Row") + " " + e.row + ": " + e.message);
			});
			(data.warnings || []).forEach((w) => {
				el("div", "alert alert-warning", previewOut, text("Row") + " " + w.row + ": " + w.message);
			});
			const totals = data.totals;
			if (totals) {
				const t = el("table", "table table-condensed", previewOut);
				el("tr", null, el("thead", null, t)).append(
					el("th", null, null, text("Category")), el("th", null, null, text("Lines")),
					el("th", null, null, text("Gross")), el("th", null, null, text("Already Paid")), el("th", null, null, text("Outstanding")));
				Object.entries(totals.by_category || {}).forEach(([code, v]) => {
					const tr = el("tr", null, el("tbody", null, t));
					el("td", null, tr, (CATEGORIES[code] || {}).label || code);
					el("td", null, tr, String(v.lines));
					el("td", null, tr, money(v.gross));
					el("td", null, tr, money(v.already_paid));
					el("td", null, tr, money(v.outstanding));
				});
				el("p", null, previewOut, text("Journal debits ") + money(totals.journal_debit) +
					" · Journal credits " + money(totals.journal_credit) +
					" · Opening Balance Equity plug " + money(totals.equity_plug) + " " + (totals.equity_side || "") +
					" · Inventory via stock entry " + money(totals.inventory_via_stock_entry));
				el("p", "help-block", previewOut, text("Only outstanding amounts post. Already-paid history stays on the lines for audit and never becomes a new receipt or payment."));
			} else if (!(data.errors || []).length) {
				el("p", "help-block", previewOut, text("No lines to preview yet."));
			}
		}
		previewBtn.on("click", () => {
			if (!state.company || !cutoverIn.val() || !equitySel.val()) {
				frappe.msgprint({ title: text("Preview"), indicator: "orange", message: text("Complete step 1 first.") });
				return;
			}
			call(API + ".preview_opening_batch", {
				company: state.company, cutover_date: cutoverIn.val(),
				equity_account: equitySel.val(), rows: JSON.stringify(collectRows()),
			}, renderPreview);
		});

		// ---- Step 4: prepare / approve / post -------------------------------
		const step4 = el("div", "panel panel-default", body);
		el("div", "panel-heading", step4).append(el("strong", null, null, text("4 · Prepare, approve and post")));
		const s4 = el("div", "panel-body", step4);
		el("p", "help-block", s4, text("A Finance Officer prepares. A different Finance Manager approves and posts. Posting submits one native Opening Entry journal (plus the opening stock entry when inventory is counted). Posted batches can be voided only before any settlement references them."));
		const btnRow = el("div", "btn-toolbar", s4);
		const prepareBtn = el("button", "btn btn-sm btn-primary", btnRow, text("Prepare draft batch"));
		const approveBtn = el("button", "btn btn-sm btn-default", btnRow, text("Approve batch"));
		const postBtn = el("button", "btn btn-sm btn-success", btnRow, text("Post opening journal"));
		const voidBtn = el("button", "btn btn-sm btn-danger", btnRow, text("Void posted batch"));
		const batchOut = el("div", null, s4);
		function showBatch(data) {
			batchOut.empty();
			if (!data) return;
			state.batch = data.batch || state.batch;
			el("div", "alert alert-success", batchOut,
				text("Batch") + " " + data.batch + " · " + text("Status") + ": " + data.status +
				(data.journal_entry ? " · " + text("Journal") + ": " + data.journal_entry : "") +
				(data.stock_entry ? " · " + text("Stock entry") + ": " + data.stock_entry : ""));
			loadBatchFacts();
		}
		prepareBtn.on("click", () => {
			state.keys.prepare = state.keys.prepare || requestKey("OPEN-PREP");
			call(API + ".prepare_opening_batch", {
				request_key: state.keys.prepare, company: state.company, cutover_date: cutoverIn.val(),
				equity_account: equitySel.val(), cost_center: centerSel.val() || "",
				stock_adjustment_account: stockAdjSel.val() || "",
				source: fileIn.val() ? "Excel Import" : "Manual",
				rows: JSON.stringify(collectRows()), notes: "",
			}, (data) => { state.keys.prepare = null; showBatch(data); });
		});
		approveBtn.on("click", () => {
			if (!state.batch) { frappe.msgprint(text("Prepare a batch first.")); return; }
			state.keys.approve = state.keys.approve || requestKey("OPEN-APPR");
			call(API + ".approve_opening_batch", { request_key: state.keys.approve, batch: state.batch },
				(data) => { state.keys.approve = null; showBatch(data); });
		});
		postBtn.on("click", () => {
			if (!state.batch) { frappe.msgprint(text("Prepare a batch first.")); return; }
			state.keys.post = state.keys.post || requestKey("OPEN-POST");
			call(API + ".post_opening_batch", { request_key: state.keys.post, batch: state.batch },
				(data) => { state.keys.post = null; showBatch(data); });
		});
		voidBtn.on("click", () => {
			if (!state.batch) { frappe.msgprint(text("Prepare a batch first.")); return; }
			frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: text("Void reason"), reqd: 1 }],
				(values) => {
					state.keys.void = state.keys.void || requestKey("OPEN-VOID");
					call(API + ".void_opening_batch", { request_key: state.keys.void, batch: state.batch, reason: values.reason },
						(data) => { state.keys.void = null; showBatch(data); });
				}, text("Void posted opening batch"), text("Void"));
		});

		const factsOut = el("div", null, s4);
		function loadBatchFacts() {
			if (!state.batch) return;
			call(API + ".opening_batch_facts", { batch: state.batch }, (data) => {
				factsOut.empty();
				if (!data || !data.lines) return;
				const t = el("table", "table table-condensed", factsOut);
				const head = el("tr", null, el("thead", null, t));
				[text("Category"), text("Party"), text("Account"), text("Gross"), text("Already Paid"),
				 text("Opening Outstanding"), text("Settled Since"), text("Remaining"), text("Continuing enrollment")].forEach((h) => el("th", null, head, h));
				const tb = el("tbody", null, t);
				data.lines.forEach((line) => {
					const tr = el("tr", null, tb);
					el("td", null, tr, (CATEGORIES[line.category] || {}).label || line.category);
					el("td", null, tr, line.party || "—");
					el("td", null, tr, line.account);
					el("td", null, tr, money(line.gross_amount));
					el("td", null, tr, money(line.already_paid));
					el("td", null, tr, money(line.opening_outstanding));
					el("td", null, tr, money(line.settled));
					el("td", null, tr, money(line.remaining_outstanding));
					const action = el("td", null, tr);
					if (data.status === "Posted" && line.category === "STUDENT_TUITION_OUTSTANDING" &&
						line.period_from && line.period_to && frappe.user_roles.includes("Course Owner")) {
						const button = el("button", "btn btn-xs btn-default", action, text("Continue semester"));
						button.on("click", () => {
							frappe.prompt([
								{fieldname: "program", fieldtype: "Link", options: "Program", label: text("Original program"), reqd: 1},
								{fieldname: "academic_year", fieldtype: "Link", options: "Academic Year", label: text("Academic year"), reqd: 1},
								{fieldname: "academic_term", fieldtype: "Link", options: "Academic Term", label: text("Original term"), reqd: 1},
								{fieldname: "confirmed", fieldtype: "Check", label: text("I verified this student's original register, program and semester. No new bill."), reqd: 1}
							], (values) => {
								const args = Object.assign({}, values, {company: data.company, batch: data.batch,
									opening_line: line.name, student: line.party});
								const key = JSON.stringify(args);
								state.keys[key] = state.keys[key] || requestKey("OPEN-ENR");
								args.request_key = state.keys[key];
								call("toefl_house.enrollment.migration.migrate_continuing_enrollment", args, (result) => {
									if (!result) return;
									button.prop("disabled", true).text(text("Imported"));
									el("span", "text-muted", action, " " + result.program_enrollment);
								});
							}, text("Continue existing semester"), text("Import enrollment"));
						});
					}
				});
			});
		}

		// Existing batches quick list
		const batchesOut = el("div", null, s4);
		function renderBatches() {
			batchesOut.empty();
			const data = companyData();
			((data && data.batches) || []).forEach((b) => {
				const btn = el("button", "btn btn-xs btn-default", batchesOut,
					b.name + " · " + b.cutover_date + " · " + b.status);
				btn.on("click", () => { state.batch = b.name; showBatch({ batch: b.name, status: b.status, journal_entry: b.journal_entry || "" }); });
			});
		}

		// ---- Step 5: settlements --------------------------------------------
		const step5 = el("div", "panel panel-default", body);
		el("div", "panel-heading", step5).append(el("strong", null, null, text("5 · Settle historical balances (oldest first)")));
		const s5 = el("div", "panel-body", step5);
		el("p", "help-block", s5, text("Partial payments are normal: the remainder carries forward automatically and stays visible in the reports. Salary settlement covers both opening arrears and native Payroll Entries, oldest worked month first. Print the voucher from the result — it is the submitted journal itself."));
		const settleOut = el("div", null, s5);

		function settlementForm(title, fieldsSpec, method, keyPrefix, buildArgs) {
			const panel = el("div", "panel panel-default", s5);
			el("div", "panel-heading", panel).append(el("strong", null, null, title));
			const bodyEl = el("div", "panel-body", panel);
			const row = el("div", "row", bodyEl);
			const controls = {};
			fieldsSpec.forEach((spec) => {
				const ctl = spec.kind === "select" ? select() : input(spec.kind === "date" ? "date" : spec.kind === "number" ? "number" : "text");
				if (spec.kind === "number") ctl.attr("step", "0.01");
				controls[spec.name] = ctl;
				field(el("div", "col-md-3", row), spec.label, ctl);
			});
			const btn = el("button", "btn btn-sm btn-primary", bodyEl, text("Post settlement"));
			const out = el("div", null, bodyEl);
			function refreshSelects() {
				const data = companyData();
				if (!data) return;
				fieldsSpec.filter((s) => s.kind === "select").forEach((spec) => {
					const values = spec.values(data);
					fillSelect(controls[spec.name], values, spec.empty || "");
				});
			}
			btn.on("click", () => {
				const values = {};
				fieldsSpec.forEach((spec) => { values[spec.name] = controls[spec.name].val(); });
				const key = requestKey(keyPrefix);
				call(method, Object.assign({ request_key: key }, buildArgs(values)), (data) => {
					out.empty();
					if (!data) return;
					el("div", "alert alert-success", out,
						text("Posted journal") + " " + data.journal + " · " + text("Total") + " " + money(data.total));
					(data.allocations || []).forEach((a) => {
						el("div", null, out, (a.reference_type ? a.reference_type + " " : "") +
							(a.reference_name || "") + " — " + money(a.amount) +
							(a.remaining_after !== undefined ? " · " + text("Remaining") + " " + money(a.remaining_after) : ""));
					});
					const printBtn = el("button", "btn btn-sm btn-default", out, text("Print settlement voucher"));
					printBtn.on("click", () => frappe.set_route("query-report/TH Opening Settlement Voucher",
						{ company: state.company, journal: data.journal }));
					loadBatchFacts();
				});
			});
			return { refreshSelects };
		}
		const salaryForm = settlementForm(text("Pay salary arrears (teacher / employee)"), [
			{ name: "employee", label: text("Employee (native ID)"), kind: "text" },
			{ name: "payable_account", label: text("Salary payable account"), kind: "select", values: (d) => d.accounts.Payable },
			{ name: "source_account", label: text("Pay from (Cash/Bank)"), kind: "select", values: (d) => d.paying_accounts },
			{ name: "cost_center", label: text("Cost center"), kind: "select", values: (d) => d.cost_centers, empty: text("Select…") },
			{ name: "posting_date", label: text("Payment date"), kind: "date" },
			{ name: "amount", label: text("Amount (AFN)"), kind: "number" },
			{ name: "reference", label: text("Bank reference (if bank)"), kind: "text" },
		], API + ".pay_opening_salary", "OPEN-SAL", (v) => ({
			employee: v.employee, company: state.company, payable_account: v.payable_account,
			source_account: v.source_account, cost_center: v.cost_center,
			posting_date: v.posting_date, amount: v.amount, reference: v.reference || "",
		}));
		const tuitionForm = settlementForm(text("Collect opening tuition arrears"), [
			{ name: "student", label: text("Student (native ID)"), kind: "text" },
			{ name: "receivable_account", label: text("Student receivable account"), kind: "select", values: (d) => d.accounts.Receivable },
			{ name: "cash_account", label: text("Receive into (Cash/Bank)"), kind: "select", values: (d) => d.paying_accounts },
			{ name: "posting_date", label: text("Receipt date"), kind: "date" },
			{ name: "amount", label: text("Amount (AFN)"), kind: "number" },
			{ name: "reference", label: text("Bank reference (if bank)"), kind: "text" },
		], API + ".collect_opening_tuition", "OPEN-TUI", (v) => ({
			student: v.student, company: state.company, receivable_account: v.receivable_account,
			cash_account: v.cash_account, posting_date: v.posting_date, amount: v.amount, reference: v.reference || "",
		}));
		const payableForm = settlementForm(text("Pay supplier / other opening payable"), [
			{ name: "supplier", label: text("Supplier (native ID)"), kind: "text" },
			{ name: "payable_account", label: text("Payable account"), kind: "select", values: (d) => d.accounts.Payable },
			{ name: "source_account", label: text("Pay from (Cash/Bank)"), kind: "select", values: (d) => d.paying_accounts },
			{ name: "posting_date", label: text("Payment date"), kind: "date" },
			{ name: "amount", label: text("Amount (AFN)"), kind: "number" },
			{ name: "reference", label: text("Bank reference (if bank)"), kind: "text" },
		], API + ".pay_opening_payable", "OPEN-PAY", (v) => ({
			supplier: v.supplier, company: state.company, payable_account: v.payable_account,
			source_account: v.source_account, posting_date: v.posting_date, amount: v.amount, reference: v.reference || "",
		}));

		// ---- Step 6: reports --------------------------------------------------
		const step6 = el("div", "panel panel-default", body);
		el("div", "panel-heading", step6).append(el("strong", null, null, text("6 · Financial reports (PDF / Excel / Print)")));
		const s6 = el("div", "panel-body", step6);
		el("p", "help-block", s6, text("Every report reconciles opening balances, current-period transactions, historical collections/settlements and closing balances with the native ledger. Use the report toolbar for PDF, Excel and Print."));
		const reportRow = el("div", "btn-toolbar", s6);
		REPORTS.forEach((name) => {
			const btn = el("button", "btn btn-sm btn-default", reportRow, name.replace(/^TH /, ""));
			btn.on("click", () => frappe.set_route("query-report/" + name, state.company ? { company: state.company } : {}));
		});

		// ---- Load options ------------------------------------------------------
		state.rows.push(blankRow());
		renderRows();
		call(API + ".opening_options", {}, (data) => {
			state.options = data;
			const companies = (data && data.companies || []).map((c) => c.company);
			fillSelect(companySel, companies, text("Select company…"));
			if (companies.length === 1) {
				companySel.val(companies[0]);
				state.company = companies[0];
				refreshCompanyControls();
			}
			cutoverIn.val(data.today || "");
			salaryForm.refreshSelects();
			tuitionForm.refreshSelects();
			payableForm.refreshSelects();
			renderBatches();
		});
		companySel.on("change", () => {
			salaryForm.refreshSelects(); tuitionForm.refreshSelects(); payableForm.refreshSelects(); renderBatches();
		});
	};
})();
