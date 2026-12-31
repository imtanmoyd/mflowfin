from io import BytesIO
from pathlib import Path
import re
from xml.sax.saxutils import escape

import pandas as pd
import xlwt
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .parser import StatementResult, statement_checks


OUTPUT_BASENAMES = (
    "moneytrail_categorized_transactions.csv",
    "moneytrail_categorized_transactions.xls",
    "moneytrail_categorized_report.pdf",
)
UNCLASSIFIED_OUTPUT_BASENAMES = (
    "moneytrail_unclassified_transactions.csv",
    "moneytrail_unclassified_transactions.xls",
    "moneytrail_unclassified_report.pdf",
)
SORTED_TRANSACTIONS_BASENAME = "moneytrail_transactions_sorted_by_date.csv"


def sort_transactions_chronologically(transactions: pd.DataFrame) -> pd.DataFrame:
    """Sort by date/time, using running balances to resolve same-day order."""
    if "date" not in transactions:
        raise ValueError("Transactions are missing the required date column.")

    ordered = transactions.copy()
    ordered["date"] = pd.to_datetime(ordered["date"], errors="raise").dt.normalize()
    ordered["_source_order"] = (
        ordered["source_row"]
        if "source_row" in ordered
        else range(len(ordered))
    )
    ordered["_time_sort"] = (
        pd.to_timedelta(ordered["time"], errors="coerce")
        if "time" in ordered
        else pd.Series(pd.NaT, index=ordered.index)
    )

    def by_balance(sequence: pd.DataFrame) -> pd.DataFrame:
        by_source = sequence.sort_values("_source_order", kind="stable")
        if len(by_source) < 2 or not {"balance", "debit", "credit"} <= set(
            by_source.columns
        ):
            return by_source

        def follows_balance(candidate: pd.DataFrame) -> bool | None:
            checks = []
            rows = list(candidate.itertuples(index=False))
            for previous, current in zip(rows, rows[1:]):
                if pd.isna(previous.balance) or pd.isna(current.balance):
                    continue
                expected = previous.balance + current.credit - current.debit
                checks.append(abs(expected - current.balance) <= 0.01)
            return None if not checks else all(checks)

        forward = follows_balance(by_source)
        reverse = follows_balance(by_source.iloc[::-1])
        return (
            by_source.iloc[::-1]
            if forward is False and reverse is True
            else by_source
        )

    parts = []
    for _, day in ordered.groupby("date", sort=True):
        if day["_time_sort"].notna().all() and len(day) > 1:
            tie_groups = [
                by_balance(group)
                for _, group in day.sort_values("_time_sort").groupby(
                    "_time_sort", sort=True
                )
            ]
            day = pd.concat(tie_groups)
        elif len(day) > 1:
            day = by_balance(day)
        parts.append(day)
    if not parts:
        return ordered.drop(columns=["_source_order", "_time_sort"]).reset_index(
            drop=True
        )
    return (
        pd.concat(parts)
        .drop(columns=["_source_order", "_time_sort"])
        .reset_index(drop=True)
    )


def _format_amount(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return f"{float(value):,.2f}"


def _statement_check_status(name: str, value: bool | None) -> str:
    if value is True:
        return "Matches"
    if value is False:
        return "Does not match"
    if name in {"debit_total", "credit_total"}:
        return "Not shown in statement"
    return "Not enough statement data to verify"


def _csv_bytes(transactions: pd.DataFrame) -> bytes:
    export = transactions.copy()
    export["date"] = pd.to_datetime(export["date"]).dt.strftime("%Y-%m-%d")
    for column in ("description", "direction", "category"):
        export[column] = export[column].map(
            lambda value: (
                f"'{value}"
                if isinstance(value, str)
                and value.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}
                else value
            )
        )
    return export.to_csv(index=False).encode("utf-8-sig")


def write_sorted_transactions_csv(
    transactions: pd.DataFrame,
    output_directory: Path,
    overwrite: bool = False,
) -> Path:
    """Write a simple chronological CSV without requiring model categories."""
    path = output_directory / SORTED_TRANSACTIONS_BASENAME
    if path.exists() and not overwrite:
        raise FileExistsError(
            f"Sorted transaction CSV already exists: {path}. "
            "Use --overwrite to replace it."
        )

    output_columns = ["date", "description", "debit", "credit", "balance"]
    missing = set(output_columns + ["source_row"]) - set(transactions.columns)
    if missing:
        raise ValueError(
            f"Transactions are missing required columns: {', '.join(sorted(missing))}"
        )

    export = (
        sort_transactions_chronologically(transactions)[output_columns]
        .rename(
            columns={
                "date": "Date",
                "description": "Description",
                "debit": "Debit",
                "credit": "Credit",
                "balance": "Balance",
            }
        )
        .reset_index(drop=True)
    )
    export["Date"] = pd.to_datetime(export["Date"]).dt.strftime("%Y-%m-%d")
    export["Description"] = export["Description"].map(
        lambda value: (
            f"'{value}"
            if isinstance(value, str)
            and value.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}
            else value
        )
    )
    output_directory.mkdir(parents=True, exist_ok=True)
    path.write_bytes(export.to_csv(index=False).encode("utf-8-sig"))
    return path


def _xls_bytes(transactions: pd.DataFrame) -> bytes:
    workbook = xlwt.Workbook(encoding="utf-8")
    sheet = workbook.add_sheet("Transactions")
    header_style = xlwt.easyxf(
        "font: bold on; pattern: pattern solid, fore_colour gray25;"
    )
    date_style = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    amount_style = xlwt.easyxf(num_format_str="#,##0.00")

    for column_index, column in enumerate(transactions.columns):
        sheet.write(0, column_index, column, header_style)
        sheet.col(column_index).width = min(max(len(column) * 300, 3200), 12000)

    for row_index, row in enumerate(transactions.itertuples(index=False, name=None), 1):
        for column_index, value in enumerate(row):
            column = transactions.columns[column_index]
            if pd.isna(value):
                cell_value = ""
            elif column == "date":
                cell_value = pd.Timestamp(value).to_pydatetime()
                sheet.write(row_index, column_index, cell_value, date_style)
                continue
            elif isinstance(value, bool):
                cell_value = "Yes" if value else "No"
            elif isinstance(value, (int, float)):
                cell_value = value
                style = (
                    amount_style
                    if column in {"amount", "debit", "credit", "balance"}
                    else xlwt.Style.default_style
                )
                sheet.write(row_index, column_index, cell_value, style)
                continue
            else:
                cell_value = str(value)
            sheet.write(row_index, column_index, cell_value)

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _pdf_bytes(
    transactions: pd.DataFrame,
    alerts: list[dict[str, object]],
    parse_result: StatementResult,
    comparisons: list[tuple[str, float, float, str | None]],
    categorized: bool,
) -> bytes:
    from xml.sax.saxutils import escape

    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=(
            "MoneyTrail categorized statement"
            if categorized
            else "MoneyTrail parsed statement - not categorized"
        ),
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "MoneyTrailBody", parent=styles["BodyText"], fontName="Helvetica", fontSize=7
    )
    heading_style = ParagraphStyle(
        "MoneyTrailHeading", parent=styles["Heading2"], fontSize=9, spaceBefore=5
    )
    story = [
        Paragraph(
            "MoneyTrail categorized statement"
            if categorized
            else "MoneyTrail parsed statement - not categorized",
            styles["Title"],
        ),
        Paragraph(f"Input format: {parse_result.source_format.upper()}", body_style),
        Paragraph(
            f"Transactions parsed: {len(transactions)}; malformed rows skipped: "
            f"{sum(parse_result.skipped_rows.values())}; non-transaction rows ignored: "
            f"{parse_result.ignored_rows}",
            body_style,
        ),
    ]
    checks = statement_checks(parse_result)
    check_labels = {
        "debit_total": "printed debit total",
        "credit_total": "printed credit total",
        "balance_math": "opening/closing balance math",
        "running_balance": "running balance",
    }
    if parse_result.opening_balance_inferred:
        check_labels["balance_math"] = "opening/closing balance math (opening inferred)"
    check_text = "; ".join(
        f"{check_labels[name]}: "
        f"{_statement_check_status(name, value)}"
        for name, value in checks.items()
    )
    story.append(Paragraph(f"Statement checks: {escape(check_text)}", body_style))
    if not categorized:
        story.append(
            Paragraph(
                "Model prediction was not run. Categories and category alerts are "
                "unavailable; transaction data below is parsed, not classified.",
                body_style,
            )
        )
    debit_total = float(parse_result.transactions["debit"].sum())
    credit_total = float(parse_result.transactions["credit"].sum())
    spending_total = float(
        transactions.loc[transactions["is_spending"], "debit"].sum()
    )
    story.append(
        Paragraph(
            f"Parsed debits: INR {_format_amount(debit_total)}; parsed credits: "
            f"INR {_format_amount(credit_total)}; eligible spending: "
            f"INR {_format_amount(spending_total)}",
            body_style,
        )
    )
    if "needs_review" in transactions:
        review_count = int(transactions["needs_review"].sum())
        story.append(
            Paragraph(
                f"Classifier review: {review_count} transaction(s) have model "
                "confidence below 60%.",
                body_style,
            )
        )

    if comparisons:
        story.append(Paragraph("Neighboring upload comparison", heading_style))
        for extension, similarity, narration_ratio, balance_status in comparisons:
            if similarity == 1 and narration_ratio == 1:
                status = "same normalized transaction and narration data"
            elif similarity == 1:
                status = (
                    f"same dates, debits, credits, and balances; narrations match "
                    f"{narration_ratio:.1%} exactly"
                )
            elif similarity >= 0.95:
                status = f"near-match ({similarity:.1%})"
            else:
                status = f"different data ({similarity:.1%})"
            story.append(Paragraph(f"{extension.upper()}: {status}", body_style))
            if balance_status is not None:
                story.append(
                    Paragraph(
                        f"Matching PDF statement balance check: {balance_status}",
                        body_style,
                    )
                )

    if categorized and alerts:
        story.append(Paragraph("Spending alerts", heading_style))
        for alert in alerts:
            percent = (
                "new spend"
                if alert["increase_percent"] is None
                else f"{alert['increase_percent']}% above average"
            )
            story.append(
                Paragraph(
                    f"{escape(str(alert['category']))}: INR "
                    f"{_format_amount(alert['current_month_to_date'])} through day "
                    f"{alert['through_day']} vs INR "
                    f"{_format_amount(alert['previous_three_month_average'])} average "
                    f"({percent})",
                    body_style,
                )
            )
    elif (
        categorized
        and not transactions.empty
        and not _has_three_month_history(transactions)
    ):
        story.append(
            Paragraph(
                "At least three prior calendar months are needed for spending alerts.",
                body_style,
            )
        )
    elif categorized:
        story.append(Paragraph("No categories crossed both alert thresholds.", body_style))

    story.append(Paragraph("Transactions", heading_style))
    columns = [
        "date",
        "description",
        "debit",
        "credit",
        "balance",
        "category",
    ]
    headings = [
        "Date",
        "Description",
        "Debit (INR)",
        "Credit (INR)",
        "Balance (INR)",
        "Category",
    ]
    col_widths = [55, 240, 58, 58, 62, 62]
    if "model_category" in transactions:
        columns.append("model_category")
        headings.append("Model label")
        col_widths.append(98)
    if "prediction_confidence" in transactions:
        columns.append("prediction_confidence")
        headings.append("Confidence")
        col_widths.append(48)
    if "needs_review" in transactions:
        columns.append("needs_review")
        headings.append("Review")
        col_widths.append(42)
    columns.append("is_spending")
    headings.append("Spending")
    col_widths.append(50)

    table_data = [headings]
    for row in transactions[columns].itertuples(index=False, name=None):
        cells = []
        for column, value in zip(columns, row):
            if column == "date":
                cells.append(pd.Timestamp(value).strftime("%Y-%m-%d"))
            elif column in {"description", "category", "model_category"}:
                cells.append(
                    Paragraph(escape(str(value)).replace("\n", "<br/>"), body_style)
                )
            elif column in {"debit", "credit", "balance"}:
                cells.append(_format_amount(value))
            elif column == "prediction_confidence":
                cells.append(f"{float(value):.0%}")
            elif column in {"needs_review", "is_spending"}:
                cells.append("Yes" if value else "No")
            else:
                raise ValueError(f"Unexpected PDF transaction column: {column}")
        table_data.append(cells)
    table = Table(
        table_data,
        colWidths=col_widths,
        repeatRows=1,
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef7")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(table)
    document.build(story)
    return output.getvalue()


def _has_three_month_history(transactions: pd.DataFrame) -> bool:
    if transactions.empty:
        return False
    dates = pd.to_datetime(transactions["date"])
    return dates.min().to_period("M") <= dates.max().to_period("M") - 3


def write_result_files(
    transactions: pd.DataFrame,
    output_directory: Path,
    alerts: list[dict[str, object]],
    parse_result: StatementResult,
    comparisons: list[tuple[str, float, float, str | None]],
    overwrite: bool = False,
    categorized: bool = True,
) -> list[Path]:
    """Write explicitly categorized or unclassified CSV, XLS, and PDF exports."""
    transactions = sort_transactions_chronologically(transactions)
    basenames = (
        OUTPUT_BASENAMES if categorized else UNCLASSIFIED_OUTPUT_BASENAMES
    )
    paths = [output_directory / name for name in basenames]
    existing = [path.name for path in paths if path.exists()]
    if existing and not overwrite:
        raise FileExistsError(
            f"Results already exist in {output_directory}. Use --overwrite to replace them."
        )

    csv_data = _csv_bytes(transactions)
    xls_data = _xls_bytes(transactions)
    pdf_data = _pdf_bytes(
        transactions, alerts, parse_result, comparisons, categorized
    )
    output_directory.mkdir(parents=True, exist_ok=True)
    for path, contents in zip(paths, (csv_data, xls_data, pdf_data)):
        path.write_bytes(contents)
    return paths


def build_master_analysis_pdf(
    transactions: pd.DataFrame,
    category_summary: pd.DataFrame,
    trend: pd.DataFrame,
    period_flows: pd.DataFrame,
    cards: dict[str, object],
    start_date,
    end_date,
    statement_checks: dict[str, bool | None],
    rising_categories: list[dict[str, object]] | None,
) -> bytes:
    """Create a branded in-memory PDF with summary, insights, and details."""
    import matplotlib
    from matplotlib.patches import Circle, FancyBboxPatch, PathPatch
    from matplotlib.path import Path as MatplotlibPath
    from reportlab.platypus import Image
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font_directory = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    regular_font = font_directory / "DejaVuSans.ttf"
    bold_font = font_directory / "DejaVuSans-Bold.ttf"
    if "MoneyTrailSans" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("MoneyTrailSans", str(regular_font)))
    if "MoneyTrailSans-Bold" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("MoneyTrailSans-Bold", str(bold_font)))

    colors_by_category = {
        "Food & Dining": "#ef476f",
        "Groceries": "#2a9d8f",
        "Shopping": "#f77f00",
        "Transport & Travel": "#0077b6",
        "Bills & Utilities": "#e6b422",
        "Rent & EMI": "#8338ec",
        "Health": "#00b4d8",
        "Education": "#4361ee",
        "Entertainment": "#f72585",
        "Personal Care": "#9c6644",
        "Investments": "#3a0ca3",
        "Insurance": "#577590",
        "Cash Withdrawal": "#495057",
        "Miscellaneous": "#adb5bd",
        "Income": "#00a896",
        "Self Transfer": "#bc6c25",
        "Needs review": "#ff006e",
    }
    purple = "#6350df"
    pale_purple = "#f3f0ff"
    ink = "#211b38"
    muted = "#716b80"
    line = "#e7e2f0"
    canvas_background = "#ffffff"

    def chart_png(draw_chart) -> bytes:
        figure = Figure(figsize=(5.45, 2.18), dpi=170, facecolor=canvas_background)
        canvas = FigureCanvasAgg(figure)
        draw_chart(figure.subplots())
        output = BytesIO()
        canvas.print_png(output)
        figure.clear()
        return output.getvalue()

    def amount(value: object) -> str:
        return f"₹{float(value or 0):,.2f}"

    def category_color(category: object) -> str:
        return colors_by_category.get(str(category), colors_by_category["Miscellaneous"])

    def draw_donut(axis) -> None:
        axis.set_title("Spending mix", loc="left", fontsize=10, fontweight="bold", color=ink)
        if category_summary.empty:
            axis.text(0.5, 0.5, "No eligible spending", ha="center", va="center", color=muted)
            axis.axis("off")
            return
        categories = category_summary["category"].astype(str).tolist()
        values = pd.to_numeric(category_summary["spending_inr"], errors="coerce").fillna(0)
        total = float(values.sum())
        visible = [
            (category, float(value))
            for category, value in zip(categories, values)
            if total and float(value) / total >= 0.04
        ]
        small_total = sum(
            float(value)
            for value in values
            if total and float(value) / total < 0.04
        )
        if small_total:
            visible.append(("Other small categories", small_total))
        labels = [item[0] for item in visible]
        amounts = [item[1] for item in visible]
        wedge_colors = [
            "#c9c1dc" if label == "Other small categories" else category_color(label)
            for label in labels
        ]
        axis.set_position((0.02, 0.03, 0.53, 0.86))
        wedges, _ = axis.pie(
            amounts,
            colors=wedge_colors,
            startangle=90,
            wedgeprops={"width": 0.34, "edgecolor": "white", "linewidth": 1.5},
        )
        axis.text(0, 0.09, amount(total), ha="center", va="center", fontsize=9, fontweight="bold", color=ink)
        axis.text(0, -0.15, "eligible spend", ha="center", va="center", fontsize=6.5, color=muted)
        axis.legend(
            wedges,
            [
                f"{label}  ·  {value / total:.0%}"
                for label, value in zip(labels, amounts)
            ],
            loc="center left",
            bbox_to_anchor=(1.05, 0.48),
            frameon=False,
            fontsize=6.8,
            labelspacing=0.55,
            handlelength=0.9,
        )

    def draw_categories(axis) -> None:
        axis.set_title("Spending by category", loc="left", fontsize=10, fontweight="bold", color=ink)
        if category_summary.empty:
            axis.text(0.5, 0.5, "No eligible spending", ha="center", va="center", color=muted)
            axis.axis("off")
            return
        ordered = category_summary.sort_values("spending_inr")
        bars = axis.barh(
            ordered["category"],
            ordered["spending_inr"],
            color=[category_color(category) for category in ordered["category"]],
            height=0.68,
        )
        axis.set_xlabel("Amount (₹)", fontsize=7, color=muted)
        axis.tick_params(axis="both", labelsize=6.5, colors=muted, length=0)
        axis.grid(axis="x", alpha=0.16, color=line)
        axis.set_axisbelow(True)
        for bar, value in zip(bars, ordered["spending_inr"]):
            axis.text(
                float(value),
                bar.get_y() + bar.get_height() / 2,
                f"  ₹{float(value):,.0f}",
                va="center",
                fontsize=6,
                color=ink,
            )
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.spines["bottom"].set_color(line)

    def draw_trend(axis) -> None:
        axis.set_title("Spending trend", loc="left", fontsize=10, fontweight="bold", color=ink)
        if trend.empty:
            axis.text(0.5, 0.5, "No spending in this duration", ha="center", va="center", color=muted)
            axis.axis("off")
            return
        axis.plot(
            trend["period"],
            trend["spending_inr"],
            color=purple,
            marker="o",
            markersize=3.5,
            linewidth=2,
        )
        axis.tick_params(axis="x", labelrotation=30, labelsize=6.5, colors=muted, length=0)
        axis.tick_params(axis="y", labelsize=6.5, colors=muted, length=0)
        axis.set_ylabel("₹", fontsize=7, color=muted)
        axis.grid(axis="y", alpha=0.16, color=line)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.spines["bottom"].set_color(line)

    def draw_cashflow(axis) -> None:
        axis.set_title("Cash flow by period", loc="left", fontsize=10, fontweight="bold", color=ink)
        if period_flows.empty:
            axis.text(0.5, 0.5, "No cash flow in this duration", ha="center", va="center", color=muted)
            axis.axis("off")
            return
        positions = range(len(period_flows))
        width = min(0.26, 0.7 / max(1, len(period_flows)))
        axis.bar(
            [position - width for position in positions],
            period_flows["credit"],
            width,
            label="External credit",
            color="#00a896",
        )
        axis.bar(
            positions,
            period_flows["debit"],
            width,
            label="Eligible debit",
            color="#ef476f",
        )
        axis.bar(
            [position + width for position in positions],
            period_flows["investments"],
            width,
            label="Investments",
            color="#3a0ca3",
        )
        axis.set_xticks(list(positions), period_flows["period"], rotation=30, fontsize=6.5)
        axis.tick_params(axis="y", labelsize=6.5, colors=muted, length=0)
        axis.set_ylabel("₹", fontsize=7, color=muted)
        axis.legend(fontsize=6.3, frameon=False, loc="upper left", ncol=3)
        axis.grid(axis="y", alpha=0.16, color=line)
        axis.set_axisbelow(True)
        axis.spines[["top", "right", "left"]].set_visible(False)
        axis.spines["bottom"].set_color(line)

    def logo_png() -> bytes:
        figure = Figure(figsize=(0.42, 0.42), dpi=360, facecolor="none")
        axis = figure.add_axes([0, 0, 1, 1])
        axis.set_xlim(0, 1)
        axis.set_ylim(0, 1)
        axis.axis("off")
        axis.add_patch(
            FancyBboxPatch(
                (0.08, 0.08),
                0.84,
                0.84,
                boxstyle="round,pad=0,rounding_size=0.25",
                facecolor=purple,
                edgecolor="none",
            )
        )
        path = MatplotlibPath(
            [(0.25, 0.30), (0.25, 0.60), (0.43, 0.43), (0.70, 0.70)],
            [
                MatplotlibPath.MOVETO,
                MatplotlibPath.LINETO,
                MatplotlibPath.LINETO,
                MatplotlibPath.LINETO,
            ],
        )
        axis.add_patch(
            PathPatch(
                path,
                fill=False,
                edgecolor="white",
                linewidth=5,
                capstyle="round",
                joinstyle="round",
            )
        )
        axis.add_patch(Circle((0.73, 0.73), 0.065, facecolor="white", edgecolor="none"))
        output = BytesIO()
        figure.savefig(output, format="png", transparent=True, dpi=360)
        figure.clear()
        return output.getvalue()

    def safe_payee(description: object) -> str:
        from .categorize import payee_key

        key = payee_key(description)
        return " ".join(part.capitalize() for part in key.split())[:32] or "—"

    def short_description(description: object) -> str:
        text = re.sub(r"\s+", " ", str(description)).strip()
        text = re.sub(r"\b\d{6,}\b", "", text)
        text = re.sub(r"^\s*upi\s*/\s*(?:p2a|p2m)\s*/\s*[^/]+\s*/\s*[^/]+\s*/", "", text, flags=re.I)
        text = re.sub(r"^\s*(?:upi|imps|neft|rtgs)\s*/\s*(?:dr|cr|debit|credit)\s*/", "", text, flags=re.I)
        text = re.sub(r"\s*/\s*", " · ", text).strip(" ·")
        if len(text) > 84:
            text = text[:81].rstrip() + "..."
        return text or "—"

    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=11 * mm,
        rightMargin=11 * mm,
        topMargin=9 * mm,
        bottomMargin=13 * mm,
        title="MoneyTrail MasterAnalysis",
        author="MoneyTrail",
    )
    body_style = ParagraphStyle(
        "MoneyTrailAnalysisBody",
        fontName="MoneyTrailSans",
        fontSize=7.4,
        leading=9.2,
        textColor=colors.HexColor(ink),
    )
    small_style = ParagraphStyle(
        "MoneyTrailAnalysisSmall",
        parent=body_style,
        fontSize=6.6,
        leading=8.2,
        textColor=colors.HexColor(muted),
    )
    title_style = ParagraphStyle(
        "MoneyTrailAnalysisTitle",
        fontName="MoneyTrailSans-Bold",
        fontSize=17,
        leading=19,
        textColor=colors.HexColor(ink),
    )
    section_style = ParagraphStyle(
        "MoneyTrailAnalysisSection",
        fontName="MoneyTrailSans-Bold",
        fontSize=11,
        leading=14,
        textColor=colors.HexColor(ink),
        spaceAfter=5,
    )
    def draw_footer(canvas, doc) -> None:
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor(line))
        canvas.setLineWidth(0.5)
        canvas.line(11 * mm, 9 * mm, landscape(A4)[0] - 11 * mm, 9 * mm)
        canvas.setFont("MoneyTrailSans", 6.5)
        canvas.setFillColor(colors.HexColor(muted))
        canvas.drawString(11 * mm, 5 * mm, "MoneyTrail · Private statement analysis")
        canvas.drawRightString(landscape(A4)[0] - 11 * mm, 5 * mm, f"Page {doc.page}")
        canvas.restoreState()

    logo = Image(BytesIO(logo_png()), width=13 * mm, height=13 * mm)
    title_block = [
        Paragraph("MoneyTrail MasterAnalysis", title_style),
        Paragraph(
            f"{start_date.isoformat()} — {end_date.isoformat()}",
            small_style,
        ),
    ]
    header = Table([[logo, title_block]], colWidths=[17 * mm, 258 * mm])
    header.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )

    metrics = [
        ("Eligible spending", amount(cards.get("total_spent", 0))),
        ("External received", amount(cards.get("total_received", 0))),
        ("Net flow", amount(cards.get("net_flow", 0))),
        ("Transactions", f"{int(cards.get('transaction_count', len(transactions))):,}"),
        ("Needs review", f"{int(cards.get('needs_review', 0)):,}"),
    ]
    metric_cells = [
        Paragraph(
            f'<font size="6.4" color="{muted}"><b>{escape(label.upper())}</b></font>'
            f'<br/><font size="11.5" color="{purple}"><b>{escape(value)}</b></font>',
            body_style,
        )
        for label, value in metrics
    ]
    metric_table = Table([metric_cells], colWidths=[54.6 * mm] * 5)
    metric_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(pale_purple)),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#e4def5")),
                ("INNERGRID", (0, 0), (-1, -1), 1.2, colors.white),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )

    debit_values = pd.to_numeric(
        transactions.get("debit", pd.Series(0.0, index=transactions.index)),
        errors="coerce",
    ).fillna(0.0)
    credit_values = pd.to_numeric(
        transactions.get("credit", pd.Series(0.0, index=transactions.index)),
        errors="coerce",
    ).fillna(0.0)
    categories = transactions.get(
        "category", pd.Series("", index=transactions.index)
    ).fillna("").astype(str)
    transfer_mask = categories.eq("Self Transfer")
    if "own_account_transfer" in transactions:
        transfer_mask |= transactions["own_account_transfer"].fillna(False).astype(bool)
    review_mask = (
        transactions["needs_review"].fillna(False).astype(bool)
        if "needs_review" in transactions
        else pd.Series(False, index=transactions.index)
    )
    directions = (
        transactions["direction"].astype("string").str.casefold()
        if "direction" in transactions
        else pd.Series("", index=transactions.index, dtype="string")
    )
    excluded_transfer_debits = float(
        debit_values.loc[directions.eq("debit") & transfer_mask].sum()
    )
    held_credit_total = float(
        credit_values.loc[
            directions.eq("credit") & (transfer_mask | review_mask)
        ].sum()
    )
    parsed_totals = Paragraph(
        f"<b>Raw parsed totals</b>  &nbsp; Debit {amount(debit_values.sum())}"
        f"  ·  Credit {amount(credit_values.sum())}"
        f"  ·  Self-transfer debits excluded: {amount(excluded_transfer_debits)}"
        f"  ·  Transfer/review credits held out of external receipts: {amount(held_credit_total)}"
        "  &nbsp; Review-marked debit rows remain included as outflow until confirmed.",
        small_style,
    )

    chart_cells = [
        Image(BytesIO(chart_png(draw_donut)), width=132 * mm, height=52 * mm),
        Image(BytesIO(chart_png(draw_categories)), width=132 * mm, height=52 * mm),
        Image(BytesIO(chart_png(draw_trend)), width=132 * mm, height=52 * mm),
        Image(BytesIO(chart_png(draw_cashflow)), width=132 * mm, height=52 * mm),
    ]
    chart_grid = Table(
        [[chart_cells[0], chart_cells[1]], [chart_cells[2], chart_cells[3]]],
        colWidths=[135 * mm, 135 * mm],
    )
    chart_grid.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
            ]
        )
    )
    story = [
        header,
        metric_table,
        parsed_totals,
        chart_grid,
        PageBreak(),
        Paragraph("Period highlights", section_style),
    ]

    checks_labels = {
        "debit_total": "Printed debit total",
        "credit_total": "Printed credit total",
        "balance_math": "Opening-to-closing balance",
        "running_balance": "Running balance sequence",
    }
    check_rows = [[
        Paragraph("<b>Statement checks</b>", body_style),
        Paragraph("<b>Result</b>", body_style),
    ]]
    for key, label in checks_labels.items():
        result = statement_checks.get(key)
        message = _statement_check_status(key, result)
        check_rows.append([Paragraph(label, body_style), Paragraph(message, body_style)])
    checks_table = Table(check_rows, colWidths=[60 * mm, 48 * mm])
    checks_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pale_purple)),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor(line)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )

    spending_rows = transactions.loc[
        transactions.get("is_spending", pd.Series(False, index=transactions.index))
    ].copy()
    if not spending_rows.empty:
        spending_rows["_report_payee"] = spending_rows["description"].map(safe_payee)
        merchants = (
            spending_rows.groupby("_report_payee", as_index=False)["debit"]
            .sum()
            .sort_values("debit", ascending=False, kind="stable")
            .head(5)
        )
        biggest = spending_rows.sort_values("debit", ascending=False, kind="stable").head(5)
    else:
        merchants = pd.DataFrame(columns=["_report_payee", "debit"])
        biggest = spending_rows

    def insight_table(title: str, rows: list[list[str]]) -> Table:
        content = [[Paragraph(f"<b>{escape(title)}</b>", body_style), ""]]
        content.extend(
            [[Paragraph(escape(first), small_style), Paragraph(escape(second), small_style)]]
            for first, second in rows
        )
        if len(content) == 1:
            content.append([Paragraph("No matching transactions", small_style)])
        table = Table(content, colWidths=[39 * mm, 38 * mm])
        table.setStyle(
            TableStyle(
                [
                    ("SPAN", (0, 0), (-1, 0)),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(pale_purple)),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.7, colors.HexColor(purple)),
                    ("GRID", (0, 1), (-1, -1), 0.25, colors.HexColor(line)),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    merchant_rows = [
        [str(row["_report_payee"]), amount(row["debit"])]
        for _, row in merchants.iterrows()
    ]
    biggest_rows = [
        [
            f"{pd.Timestamp(row['date']).strftime('%d %b')} · {safe_payee(row['description'])}",
            amount(row["debit"]),
        ]
        for _, row in biggest.iterrows()
    ]
    if rising_categories is None:
        rising_rows = [["History", "Need 3 prior periods"]]
    else:
        rising_rows = [
            [
                str(alert["category"]),
                (
                    "New · " + amount(alert["increase_inr"])
                    if alert["increase_percent"] is None
                    else f"+{float(alert['increase_percent']):.1f}% · "
                    f"{amount(alert['increase_inr'])}"
                ),
            ]
            for alert in rising_categories[:5]
        ]
        if not rising_rows:
            rising_rows = [["No category", "Above rise threshold"]]

    insights = Table(
        [[
            insight_table("Top merchants & payees", merchant_rows),
            insight_table("Biggest expenses", biggest_rows),
            insight_table("Rising categories", rising_rows),
        ]],
        colWidths=[84 * mm, 84 * mm, 84 * mm],
    )
    insights.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 1),
                ("RIGHTPADDING", (0, 0), (-1, -1), 1),
            ]
        )
    )
    story.extend(
        [
            checks_table,
            Spacer(1, 4 * mm),
            insights,
            Spacer(1, 5 * mm),
            Paragraph("Transactions in date order", section_style),
        ]
    )

    ordered_transactions = sort_transactions_chronologically(transactions)
    table_data = [[
        "Date",
        "Payee",
        "Description",
        "Amount (₹)",
        "Flow",
        "Balance (₹)",
        "Category",
        "Review",
    ]]
    for row in ordered_transactions.to_dict(orient="records"):
        date_value = row.get("date")
        balance_value = row.get("balance")
        amount_value = row.get("amount")
        review_value = row.get("needs_review", False)
        table_data.append(
            [
                pd.Timestamp(date_value).strftime("%Y-%m-%d")
                if pd.notna(date_value)
                else "",
                Paragraph(escape(safe_payee(row.get("description", ""))), small_style),
                Paragraph(escape(short_description(row.get("description", ""))), small_style),
                amount(amount_value) if pd.notna(amount_value) else "",
                escape(str(row.get("direction", "")).capitalize()),
                amount(balance_value) if pd.notna(balance_value) else "",
                Paragraph(escape(str(row.get("category", ""))), small_style),
                "Yes" if bool(review_value) else "No",
            ]
        )
    if len(table_data) == 1:
        table_data.append(["", "", "No transactions in this duration.", "", "", "", "", ""])
    widths = [21, 33, 89, 25, 17, 26, 42, 17]
    table = Table(
        table_data,
        colWidths=[width * mm for width in widths],
        repeatRows=1,
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(purple)),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "MoneyTrailSans-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor(line)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2.7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.7),
            ]
        )
    )
    story.append(table)
    document.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
    return output.getvalue()
