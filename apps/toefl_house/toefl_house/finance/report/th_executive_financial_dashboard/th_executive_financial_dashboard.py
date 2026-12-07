"""Executive Financial Dashboard: reconciled Owner KPIs for a Shamsi month."""
import frappe

from toefl_house.finance import financial_reports as core
from toefl_house.finance import shamsi
from toefl_house.finance.report_reads import (
    STATEMENT_ROLES, authorize, date_range, fetch_fees, fetch_gl, fetch_payroll_periods, require_company,
)


def execute(filters=None):
    filters = filters or {}
    company = filters.get("company")
    authorize(company, STATEMENT_ROLES)
    currency = require_company(company)
    start, end, period = date_range(filters)
    rows = fetch_gl(company, start, end)
    fees = fetch_fees(company, start, end)
    periods = fetch_payroll_periods(company)
    try:
        dash = core.executive_dashboard(rows, fees, periods, start, end)
    except (ValueError, ArithmeticError) as exc:
        raise frappe.ValidationError(str(exc)) from exc
    label = shamsi.solar_month_label(period) if period else f"{start.isoformat()} to {end.isoformat()}"
    rows_spec = [
        ("Cash and bank (closing)", dash["cash_and_bank"], "Native Cash/Bank GL balances at period end, including opening balances."),
        ("Student tuition receivables (closing)", dash["student_receivables"], "Opening arrears plus billed Fees minus all collections, per student."),
        ("Tuition billed in period", dash["tuition_billed"], "Submitted native Fees posted in the period (accrual, not cash)."),
        ("Tuition collected in period", dash["tuition_collected"], "Receivable credits in the period: Fees allocations plus opening-arrears collections."),
        ("Salary arrears (closing)", dash["salary_arrears"], "Opening salary lines plus Payroll Entries minus settlements, oldest month first."),
        ("Payables (closing)", dash["payables_closing"] if "payables_closing" in dash else dash["payables"], "Supplier and other native payables including migrated opening payables."),
        ("Period income (posted)", dash["period_income"], "Income accounts for the period; opening arrears are never income."),
        ("Period expense (posted)", dash["period_expense"], "Expense accounts for the period; opening arrears are never expense."),
        ("Period profit / loss", dash["period_profit"], "Income minus expense for the period."),
        ("Operating cash flow", dash["operating_cash_flow"], "Direct-method operating cash movement in the period."),
        ("Net cash flow", dash["net_cash_flow"], "Operating + investing + financing; opening + net = closing cash."),
        ("Total assets", dash["assets"], "Balance-sheet assets at period end."),
        ("Total liabilities", dash["liabilities"], "Balance-sheet liabilities at period end."),
        ("Total equity", dash["equity"], "Equity accounts plus current profit; includes Opening Balance Equity."),
    ]
    columns = [
        {"label": "Metric", "fieldname": "metric", "width": 300},
        {"label": "Amount", "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 180},
        {"label": "Currency", "fieldname": "currency", "width": 85},
        {"label": "Definition (native GL source)", "fieldname": "definition", "width": 520},
    ]
    data = [{"metric": name, "amount": float(value), "currency": currency, "definition": definition}
            for name, value, definition in rows_spec]
    summary = [{"label": "Balance sheet difference (must be zero)",
                "value": float(dash["balance_sheet_difference"]), "datatype": "Currency", "currency": currency}]
    message = (
        f"TOEFL House Executive Financial Dashboard — Solar Hijri {label} ({start.isoformat()} to {end.isoformat()}), {currency}. "
        "Every figure is derived from the submitted native GL with opening balances reconciled; "
        "historical arrears appear in closing receivables/payables, never in period income or expense.")
    return columns, data, message, None, summary
