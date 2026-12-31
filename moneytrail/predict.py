import argparse
import hashlib
from collections import Counter
from calendar import monthrange
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import unicodedata

import joblib
import pandas as pd

from .categorize import CONFIDENCE_REVIEW_THRESHOLD, categorize_transactions
from .parser import StatementResult, parse_statement, statement_checks
from .report import (
    sort_transactions_chronologically,
    write_result_files,
    write_sorted_transactions_csv,
)
from .train import CATEGORIES


SUPPORTED_EXTENSIONS = {".csv", ".xls", ".xlsx", ".pdf"}
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _cents(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(
        Decimal(str(float(value))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    )


def _signature_counts(transactions: pd.DataFrame) -> Counter[tuple[str, ...]]:
    signatures = []
    for row in transactions.itertuples(index=False):
        signatures.append(
            (
                pd.Timestamp(row.date).strftime("%Y-%m-%d"),
                _cents(row.debit),
                _cents(row.credit),
                _cents(row.balance),
            )
        )
    return Counter(signatures)


def narration_match_ratio(left: pd.DataFrame, right: pd.DataFrame) -> float:
    def counts(frame: pd.DataFrame) -> Counter[tuple[str, ...]]:
        signatures = []
        for row in frame.itertuples(index=False):
            core = (
                pd.Timestamp(row.date).strftime("%Y-%m-%d"),
                _cents(row.debit),
                _cents(row.credit),
                _cents(row.balance),
            )
            description = unicodedata.normalize(
                "NFKC", " ".join(str(row.description).split())
            ).casefold()
            signatures.append((*core, description))
        return Counter(signatures)

    left_counts = counts(left)
    right_counts = counts(right)
    matched = sum((left_counts & right_counts).values())
    denominator = min(len(left), len(right))
    return 1.0 if denominator == 0 else matched / denominator


def dataset_fingerprint(transactions: pd.DataFrame) -> str:
    """Hash dates, debit/credit amounts, and running balances across file types."""
    signatures = _signature_counts(transactions)
    canonical = json.dumps(
        sorted(signatures.items()),
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def dataset_similarity(left: pd.DataFrame, right: pd.DataFrame) -> float:
    """Compare transaction multisets without relying on source filenames."""
    left_counts = _signature_counts(left)
    right_counts = _signature_counts(right)
    intersection = sum((left_counts & right_counts).values())
    union = sum((left_counts | right_counts).values())
    return 1.0 if union == 0 else intersection / union


def sibling_statements(source: Path) -> list[Path]:
    """Find neighboring statement files so repeated datasets can be compared."""
    siblings = [
        path
        for path in source.parent.iterdir()
        if path.is_file()
        and path.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    return sorted(
        siblings,
        key=lambda path: (
            path != source,
            path.stem.casefold() != source.stem.casefold(),
            path.suffix.lower(),
        ),
    )


def add_model_categories(
    transactions: pd.DataFrame,
    model,
) -> pd.DataFrame:
    return categorize_transactions(transactions, model)


def _month_to_date_total(
    spending: pd.DataFrame,
    category: str,
    year: int,
    month: int,
    through_day: int,
) -> float:
    last_day = min(through_day, monthrange(year, month)[1])
    dates = pd.to_datetime(spending["date"])
    month_rows = spending.loc[
        (dates.dt.year == year)
        & (dates.dt.month == month)
        & (dates.dt.day <= last_day)
        & (spending["category"] == category)
    ]
    return float(month_rows["debit"].sum())


def has_three_month_history(transactions: pd.DataFrame) -> bool:
    if transactions.empty:
        return False
    dates = pd.to_datetime(transactions["date"])
    current_period = dates.max().to_period("M")
    earliest_period = dates.min().to_period("M")
    return earliest_period <= current_period - 3


def category_spending_alerts(transactions: pd.DataFrame) -> list[dict[str, object]]:
    """Compare the latest month-to-date spend to three matched prior periods."""
    spending = transactions.loc[transactions["is_spending"]].copy()
    if spending.empty or not has_three_month_history(transactions):
        return []

    latest_date = pd.to_datetime(transactions["date"]).max()
    current_period = latest_date.to_period("M")
    through_day = int(latest_date.day)
    alerts = []
    categories = sorted(set(CATEGORIES) | set(spending["category"]))

    for category in categories:
        current_total = _month_to_date_total(
            spending, category, current_period.year, current_period.month, through_day
        )
        previous_totals = []
        for offset in (1, 2, 3):
            previous_period = current_period - offset
            previous_totals.append(
                _month_to_date_total(
                    spending,
                    category,
                    previous_period.year,
                    previous_period.month,
                    through_day,
                )
            )
        average = sum(previous_totals) / 3
        increase = current_total - average
        if increase > 500 and current_total > average * 1.2:
            alerts.append(
                {
                    "category": category,
                    "current_month_to_date": round(current_total, 2),
                    "previous_three_month_average": round(average, 2),
                    "increase": round(increase, 2),
                    "increase_percent": (
                        None if average == 0 else round(increase / average * 100, 1)
                    ),
                    "through_day": through_day,
                    "period": str(current_period),
                }
            )
    return alerts


def _print_parse_summary(extension: str, result: StatementResult) -> None:
    print(
        f"{extension.upper()}: {len(result.transactions)} transaction rows; "
        f"{sum(result.skipped_rows.values())} malformed rows skipped; "
        f"{result.ignored_rows} non-transaction rows ignored."
    )
    if result.skipped_rows:
        for reason, count in sorted(result.skipped_rows.items()):
            print(f"  Skipped {count}: {reason.replace('_', ' ')}")
    checks = statement_checks(result)
    labels = {
        "debit_total": "printed debit total",
        "credit_total": "printed credit total",
        "balance_math": "opening/closing balance math",
        "running_balance": "running balance",
    }
    if result.opening_balance_inferred:
        labels["balance_math"] = "opening/closing balance math (opening inferred)"
    for key, value in checks.items():
        if value is True:
            status = "Matches"
        elif value is False:
            status = "Does not match"
        elif key in {"debit_total", "credit_total"}:
            status = "Not shown in statement"
        else:
            status = "Not enough statement data to verify"
        print(f"  Statement check - {labels[key]}: {status}")


def _output_directory(
    transactions: pd.DataFrame,
    output_root: Path | None,
) -> Path:
    date_values = pd.to_datetime(transactions["date"])
    start_date = date_values.min().strftime("%Y%m%d")
    end_date = date_values.max().strftime("%Y%m%d")
    fingerprint = dataset_fingerprint(transactions)[:12]
    root = output_root or PROJECT_ROOT / "results"
    return root / f"dataset_{start_date}_{end_date}_{fingerprint}"


def main() -> None:
    argument_parser = argparse.ArgumentParser(
        description="Parse a statement, or categorize it with the trained MoneyTrail model."
    )
    argument_parser.add_argument(
        "--file",
        type=Path,
        required=True,
        help="Statement file (.csv, .xls, .xlsx, or text-based .pdf).",
    )
    argument_parser.add_argument(
        "--model",
        type=Path,
        default=PROJECT_ROOT / "models" / "indian-transaction-categorizer",
        help=(
            "Local SetFit model directory or joblib pipeline "
            "(default: models/indian-transaction-categorizer)."
        ),
    )
    argument_parser.add_argument(
        "--parse-only",
        action="store_true",
        help="Export parsed transactions without requiring or using a trained model.",
    )
    argument_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Base folder for per-dataset output folders.",
    )
    argument_parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing result files for this dataset.",
    )
    args = argument_parser.parse_args()

    source = args.file
    if not source.is_file():
        argument_parser.error(f"Statement file not found: {source}")
    if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
        argument_parser.error(
            "Supported statement formats are CSV, XLS, XLSX, and text PDF."
        )
    if not args.parse_only and not args.model.exists():
        argument_parser.error(
            f"Model not found: {args.model}. Train a local model or download the "
            "configured SetFit model first."
        )
    source = source.resolve()

    if args.parse_only:
        model = None
    elif args.model.is_dir():
        try:
            from setfit import SetFitModel
        except ImportError as error:
            raise RuntimeError(
                "SetFit is required to load this model. Install "
                "requirements-setfit.txt first."
            ) from error
        model = SetFitModel.from_pretrained(
            str(args.model),
            local_files_only=True,
        )
    else:
        model = joblib.load(args.model)
    primary = parse_statement(source)
    _print_parse_summary(source.suffix[1:], primary)

    comparisons = []
    for candidate in sibling_statements(source):
        if candidate == source:
            continue
        try:
            result = parse_statement(candidate)
        except ValueError as error:
            print(
                f"Neighboring {candidate.suffix[1:].upper()} file was not compared: "
                f"{error}"
            )
            continue
        similarity = dataset_similarity(primary.transactions, result.transactions)
        narration_ratio = narration_match_ratio(
            primary.transactions, result.transactions
        )
        pdf_balance_status = None
        if candidate.suffix.lower() == ".pdf" and similarity == 1:
            checks = statement_checks(result)
            balance_check = checks["balance_math"]
            if balance_check is None:
                balance_check = checks["running_balance"]
            pdf_balance_status = (
                "MATCH"
                if balance_check
                else "MISMATCH"
                if balance_check is False
                else "not available"
            )
        comparisons.append(
            (candidate.suffix[1:], similarity, narration_ratio, pdf_balance_status)
        )
        if similarity == 1 and narration_ratio == 1:
            status = "same normalized transactions and narrations"
        elif similarity == 1:
            status = (
                "same dates, debits, credits, and balances; narrations match "
                f"{narration_ratio:.1%} exactly"
            )
        elif similarity >= 0.95:
            status = f"near-match ({similarity:.1%})"
        else:
            status = f"different transaction data ({similarity:.1%})"
        print(f"Neighboring {candidate.suffix[1:].upper()} data check: {status}.")
        if pdf_balance_status is not None:
            print(f"  Matching PDF statement balance check: {pdf_balance_status}.")

    if args.parse_only:
        categorized = primary.transactions.copy()
        categorized["category"] = "Not categorized (prediction not run)"
        categorized["category_alert"] = False
        categorized = sort_transactions_chronologically(categorized)
        alerts = []
        print("Parse-only mode: categories and category alerts were not generated.")
    else:
        categorized = add_model_categories(primary.transactions, model)
        alerts = category_spending_alerts(categorized)
        alerted_categories = {alert["category"] for alert in alerts}
        categorized["category_alert"] = (
            categorized["is_spending"]
            & categorized["category"].isin(alerted_categories)
        )
        categorized = sort_transactions_chronologically(categorized)

        spending = categorized.loc[categorized["is_spending"]]
        print(
            f"Debit transactions counted as spending: {len(spending)}; "
            f"own-account transfers excluded: "
            f"{int(categorized['own_account_transfer'].sum())}."
        )
        print(f"Total eligible spending: Rs {spending['debit'].sum():,.2f}")
        if "needs_review" in categorized:
            review_count = int(categorized["needs_review"].sum())
            print(
                f"Transactions needing review (below "
                f"{CONFIDENCE_REVIEW_THRESHOLD:.0%} confidence or ambiguous payee): "
                f"{review_count} flagged for review."
            )
        if alerts:
            print("Categories above both alert thresholds:")
            for alert in alerts:
                print(
                    f"  {alert['category']}: Rs "
                    f"{alert['current_month_to_date']:,.2f} vs Rs "
                    f"{alert['previous_three_month_average']:,.2f} average "
                    f"through day {alert['through_day']}."
                )
        elif not has_three_month_history(categorized):
            print(
                "Not enough transaction history for a three-month spending comparison."
            )
        else:
            print("No categories exceeded both spending alert thresholds.")

    destination = _output_directory(categorized, args.output_dir)
    output_files = write_result_files(
        categorized,
        destination,
        alerts,
        primary,
        comparisons,
        overwrite=args.overwrite,
        categorized=not args.parse_only,
    )
    sorted_csv = write_sorted_transactions_csv(
        primary.transactions,
        destination,
        overwrite=args.overwrite,
    )
    print(f"Dataset results folder: {destination}")
    for path in output_files:
        print(f"Created {path.suffix[1:].upper()} result.")
    print(f"Created date-sorted CSV: {sorted_csv}")


if __name__ == "__main__":
    main()
