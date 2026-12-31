from calendar import monthrange
from datetime import date, datetime, timedelta
from io import BytesIO
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .report import sort_transactions_chronologically


def _as_date(value: date | datetime) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise ValueError("A calendar date is required.")


def period_bounds(
    period: str,
    anchor_date: date | datetime | None = None,
    custom_start: date | datetime | None = None,
    custom_end: date | datetime | None = None,
) -> tuple[date, date]:
    """Return inclusive date bounds for a day, Monday-based week, month, year, or range."""
    if period == "Custom":
        if custom_start is None or custom_end is None:
            raise ValueError("Custom periods need both a start and end date.")
        start = _as_date(custom_start)
        end = _as_date(custom_end)
        if start > end:
            raise ValueError("The custom start date must not be after the end date.")
        return start, end

    if anchor_date is None:
        raise ValueError(f"The {period.lower()} period needs a selected date.")
    selected = _as_date(anchor_date)

    if period == "Day":
        return selected, selected
    if period == "Week":
        start = selected - timedelta(days=selected.weekday())
        return start, start + timedelta(days=6)
    if period == "Month":
        return selected.replace(day=1), selected.replace(
            day=monthrange(selected.year, selected.month)[1]
        )
    if period == "Year":
        return date(selected.year, 1, 1), date(selected.year, 12, 31)
    raise ValueError(f"Unsupported period: {period}")


def _boolean_column(values: pd.Series, column_name: str) -> pd.Series:
    if pd.api.types.is_bool_dtype(values.dtype):
        return values.fillna(False).astype(bool)

    flags = values.astype("string").str.strip().str.casefold()
    normalized = flags.map(
        {
            "true": True,
            "1": True,
            "yes": True,
            "false": False,
            "0": False,
            "no": False,
        }
    )
    invalid = flags.notna() & normalized.isna()
    if invalid.any():
        raise ValueError(f"The {column_name} column contains invalid boolean values.")
    return normalized.fillna(False).astype(bool)


def normalize_analysis_transactions(transactions: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize the columns needed by MasterAnalysis."""
    required = {"date", "category", "debit", "credit", "is_spending"}
    missing = required - set(transactions.columns)
    if missing:
        raise ValueError(
            f"Categorized transactions are missing columns: {', '.join(sorted(missing))}"
        )

    result = transactions.copy()
    dates = pd.to_datetime(result["date"], errors="coerce")
    if dates.isna().any():
        invalid_count = int(dates.isna().sum())
        raise ValueError(f"{invalid_count} transaction date(s) could not be parsed.")
    result["date"] = dates.dt.normalize()

    result["debit"] = pd.to_numeric(result["debit"], errors="raise").fillna(0.0)
    result["credit"] = pd.to_numeric(result["credit"], errors="raise").fillna(0.0)
    result["is_spending"] = _boolean_column(
        result["is_spending"], "is_spending"
    )
    for column in ("own_account_transfer", "needs_review", "category_alert"):
        if column in result:
            result[column] = _boolean_column(result[column], column)
    result["category"] = (
        result["category"].fillna("Miscellaneous").astype(str).str.strip()
    )
    result.loc[result["category"].eq(""), "category"] = "Miscellaneous"
    return sort_transactions_chronologically(result)


def filter_transactions_by_period(
    transactions: pd.DataFrame,
    start_date: date | datetime,
    end_date: date | datetime,
) -> pd.DataFrame:
    """Filter inclusive date bounds and return chronological transaction rows."""
    start = _as_date(start_date)
    end = _as_date(end_date)
    if start > end:
        raise ValueError("The period start date must not be after the end date.")

    normalized = normalize_analysis_transactions(transactions)
    dates = normalized["date"]
    mask = dates.ge(pd.Timestamp(start)) & dates.le(pd.Timestamp(end))
    return normalized.loc[mask].reset_index(drop=True)


def category_spending_summary(transactions: pd.DataFrame) -> pd.DataFrame:
    """Summarize eligible debit spending by user-facing category."""
    normalized = normalize_analysis_transactions(transactions)
    spending = normalized.loc[normalized["is_spending"]].copy()
    columns = [
        "category",
        "spending_inr",
        "transaction_count",
        "average_transaction_inr",
        "share_percent",
    ]
    if spending.empty:
        return pd.DataFrame(columns=columns)

    summary = (
        spending.groupby("category", dropna=False)["debit"]
        .agg(
            spending_inr="sum",
            transaction_count="size",
            average_transaction_inr="mean",
        )
        .reset_index()
    )
    total = float(summary["spending_inr"].sum())
    summary["share_percent"] = (
        summary["spending_inr"].div(total).mul(100) if total else 0.0
    )
    return (
        summary[columns]
        .sort_values("spending_inr", ascending=False, kind="stable")
        .reset_index(drop=True)
    )


def cash_flow_breakdown(transactions: pd.DataFrame) -> pd.DataFrame:
    """Compare credits, non-investment spending, and investment outflows."""
    normalized = normalize_analysis_transactions(transactions)
    not_transfer = normalized["category"].ne("Self Transfer")
    if "own_account_transfer" in normalized:
        own_transfer = _boolean_column(
            normalized["own_account_transfer"], "own_account_transfer"
        )
        not_transfer &= ~own_transfer
    if "needs_review" in normalized:
        not_transfer &= ~_boolean_column(
            normalized["needs_review"], "needs_review"
        )

    credits = float(normalized.loc[not_transfer, "credit"].sum())
    spending = normalized.loc[normalized["is_spending"]]
    investment_mask = spending["category"].eq("Investments")
    investment = float(spending.loc[investment_mask, "debit"].sum())
    eligible_debits = float(spending["debit"].sum())
    return pd.DataFrame(
        [
            {"flow": "Credits", "amount_inr": credits},
            {
                "flow": "Debit spending (excluding investments)",
                "amount_inr": eligible_debits - investment,
            },
            {"flow": "Investments & savings", "amount_inr": investment},
        ]
    )


def rising_categories_for_period(
    transactions: pd.DataFrame,
    start_date: date | datetime,
    end_date: date | datetime,
) -> list[dict[str, object]] | None:
    """Compare eligible spend with the three prior windows of equal length."""
    start = _as_date(start_date)
    end = _as_date(end_date)
    if start > end:
        raise ValueError("The period start date must not be after the end date.")

    normalized = normalize_analysis_transactions(transactions)
    period_days = (end - start).days + 1
    first_prior_start = start - timedelta(days=period_days * 3)
    if (
        normalized.empty
        or normalized["date"].min().date() > first_prior_start
    ):
        return None

    spending = normalized.loc[normalized["is_spending"]]

    def totals(period_start: date, period_end: date) -> pd.Series:
        mask = spending["date"].between(
            pd.Timestamp(period_start),
            pd.Timestamp(period_end),
            inclusive="both",
        )
        return spending.loc[mask].groupby("category")["debit"].sum()

    current = totals(start, end)
    previous = [
        totals(
            start - timedelta(days=period_days * offset),
            end - timedelta(days=period_days * offset),
        )
        for offset in (1, 2, 3)
    ]
    categories = set(current.index)
    for period_totals in previous:
        categories.update(period_totals.index)

    alerts = []
    for category in categories:
        current_total = float(current.get(category, 0.0))
        average = sum(float(period.get(category, 0.0)) for period in previous) / 3
        increase = current_total - average
        if increase > 500 and current_total > average * 1.2:
            alerts.append(
                {
                    "category": category,
                    "current_spending_inr": round(current_total, 2),
                    "previous_three_period_average_inr": round(average, 2),
                    "increase_inr": round(increase, 2),
                    "increase_percent": (
                        None if average == 0 else round(increase / average * 100, 1)
                    ),
                }
            )
    return sorted(alerts, key=lambda alert: float(alert["increase_inr"]), reverse=True)


def _excel_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, str):
        first_character = value.lstrip(" \t\r\n")[:1]
        if first_character in {"=", "+", "-", "@"}:
            return f"'{value}"
    return value


def _style_header(sheet, row_number: int, column_count: int) -> None:
    fill = PatternFill("solid", fgColor="17365D")
    for cell in sheet[row_number][:column_count]:
        cell.fill = fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center")


def build_master_analysis_workbook(
    transactions: pd.DataFrame,
    category_summary: pd.DataFrame,
    flow_summary: pd.DataFrame,
    start_date: date,
    end_date: date,
) -> bytes:
    """Build an in-memory Excel report with colorful charts and detail sheets."""
    workbook = Workbook()
    analysis = workbook.active
    analysis.title = "MasterAnalysis"
    analysis["A1"] = "MoneyTrail MasterAnalysis"
    analysis["A1"].font = Font(size=18, bold=True, color="17365D")
    analysis["A2"] = "Selected duration"
    analysis["B2"] = f"{start_date.isoformat()} to {end_date.isoformat()}"
    analysis["A3"] = "Eligible debit spending (investments included)"
    analysis["B3"] = float(category_summary["spending_inr"].sum())
    analysis["B3"].number_format = '"₹"#,##0.00'
    received = float(flow_summary.loc[flow_summary["flow"].eq("Credits"), "amount_inr"].sum())
    analysis["A4"] = "Total received (own transfers excluded)"
    analysis["B4"] = received
    analysis["B4"].number_format = '"₹"#,##0.00'
    analysis["A5"] = "Net flow"
    analysis["B5"] = received - float(category_summary["spending_inr"].sum())
    analysis["B5"].number_format = '"₹"#,##0.00'
    analysis["A6"] = "Top spending category"
    analysis["B6"] = (
        str(category_summary.iloc[0]["category"])
        if not category_summary.empty
        else "No spending"
    )
    analysis["A7"] = "Transactions needing review"
    analysis["B7"] = (
        int(transactions["needs_review"].sum())
        if "needs_review" in transactions
        else 0
    )

    summary_headers = [
        "Category",
        "Spending (INR)",
        "Transactions",
        "Average (INR)",
        "Share (%)",
    ]
    header_row = 9
    analysis.freeze_panes = "A10"
    for column_number, value in enumerate(summary_headers, start=1):
        analysis.cell(row=header_row, column=column_number, value=value)
    _style_header(analysis, header_row, len(summary_headers))
    for row_number, row in enumerate(
        category_summary.itertuples(index=False, name=None), start=header_row + 1
    ):
        for column_number, value in enumerate(row, start=1):
            analysis.cell(
                row=row_number, column=column_number, value=_excel_value(value)
            )

    if not category_summary.empty:
        last_summary_row = header_row + len(category_summary)
        data = Reference(
            analysis, min_col=2, min_row=header_row, max_row=last_summary_row
        )
        categories = Reference(
            analysis, min_col=1, min_row=header_row + 1, max_row=last_summary_row
        )
        bar_chart = BarChart()
        bar_chart.type = "bar"
        bar_chart.style = 10
        bar_chart.title = "Spending by category"
        bar_chart.x_axis.title = "INR"
        bar_chart.y_axis.title = "Category"
        bar_chart.add_data(data, titles_from_data=True)
        bar_chart.set_categories(categories)
        bar_chart.height = 8
        bar_chart.width = 16
        analysis.add_chart(bar_chart, "G9")

        pie_chart = PieChart()
        pie_chart.style = 10
        pie_chart.title = "Spending mix"
        pie_chart.add_data(data, titles_from_data=True)
        pie_chart.set_categories(categories)
        pie_chart.height = 8
        pie_chart.width = 12
        analysis.add_chart(pie_chart, "G25")

    flow_sheet = workbook.create_sheet("Credit vs Debit")
    flow_sheet.freeze_panes = "A2"
    flow_sheet.append(["Flow", "Amount (INR)"])
    _style_header(flow_sheet, 1, 2)
    for row in flow_summary.itertuples(index=False, name=None):
        flow_sheet.append([_excel_value(value) for value in row])
    if not flow_summary.empty:
        flow_chart = BarChart()
        flow_chart.type = "col"
        flow_chart.style = 11
        flow_chart.title = "Credits, debit spending, and investments"
        flow_chart.y_axis.title = "INR"
        flow_chart.x_axis.title = "Flow"
        flow_chart.add_data(
            Reference(flow_sheet, min_col=2, min_row=1, max_row=len(flow_summary) + 1),
            titles_from_data=True,
        )
        flow_chart.set_categories(
            Reference(flow_sheet, min_col=1, min_row=2, max_row=len(flow_summary) + 1)
        )
        flow_chart.height = 9
        flow_chart.width = 18
        flow_sheet.add_chart(flow_chart, "D2")

    detail = workbook.create_sheet("Transactions")
    detail.append(list(transactions.columns))
    _style_header(detail, 1, len(transactions.columns))
    for row in transactions.itertuples(index=False, name=None):
        detail.append([_excel_value(value) for value in row])
    detail.freeze_panes = "A2"
    if transactions.shape[1]:
        detail.auto_filter.ref = detail.dimensions

    for sheet in workbook.worksheets:
        for column in sheet.columns:
            width = min(
                42,
                max(
                    12,
                    max(
                        (
                            len(str(cell.value))
                            for cell in column
                            if cell.value is not None
                        ),
                        default=0,
                    )
                    + 2,
                ),
            )
            sheet.column_dimensions[get_column_letter(column[0].column)].width = width

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()