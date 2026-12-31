import csv
from bisect import bisect_right
import getpass
import io
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import BinaryIO

import pandas as pd
import pdfplumber
import xlrd
from openpyxl import load_workbook
from pdfminer.pdfdocument import PDFPasswordIncorrect


_HEADER_ALIASES = {
    "date": {
        "date",
        "transaction date",
        "txn date",
        "tran date",
        "value date",
        "posting date",
        "trandate",
        "transactiondate",
        "txndate",
    },
    "time": {
        "time",
        "transaction time",
        "txn time",
        "tran time",
        "transactiontime",
        "txntime",
    },
    "description": {
        "description",
        "details",
        "narration",
        "particulars",
        "remarks",
        "transaction details",
        "transaction description",
    },
    "amount": {"amount", "transaction amount"},
    "debit": {
        "debit",
        "debit amount",
        "dr",
        "dr amount",
        "withdrawal",
        "withdrawals",
        "withdrawal amount",
        "amount withdrawn",
    },
    "credit": {
        "credit",
        "credit amount",
        "cr",
        "cr amount",
        "deposit",
        "deposits",
        "deposit amount",
        "amount deposited",
    },
    "balance": {"bal", "balance", "closing balance", "available balance"},
    "direction": {"dr cr", "dr/cr", "transaction type", "type"},
}
_SUMMARY_PATTERNS = {
    "opening_balance": re.compile(r"\bopening\s+balance\b", re.IGNORECASE),
    "closing_balance": re.compile(r"\bclosing\s+balance\b", re.IGNORECASE),
    "total_debit": re.compile(
        r"\b(?:total\s+(?:debit|debits|dr|withdrawals)|debit\s+total)\b",
        re.IGNORECASE,
    ),
    "total_credit": re.compile(
        r"\b(?:total\s+(?:credit|credits|cr|deposits)|credit\s+total)\b",
        re.IGNORECASE,
    ),
}
_DATE_FORMATS = (
    "%d-%m-%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%d-%m-%y",
    "%d/%m/%y",
    "%d-%b-%Y",
    "%d %b %Y",
)
_AMOUNT_TOKEN = re.compile(r"\(?[-+]?\d[\d,]*(?:\.\d+)?\)?")
_OWN_TRANSFER = re.compile(
    r"\b(?:"
    r"own\s+(?:account|a\s*/?\s*c)"
    r"|self\s+(?:transfer|account|a\s*/?\s*c)"
    r"|(?:transfer|trf)\s+(?:to|from)\s+(?:own|self)"
    r"|internal\s+transfer"
    r"|between\s+own\s+accounts"
    r")\b",
    re.IGNORECASE,
)
_AMOUNT_VALUE = re.compile(
    r"\s*(?:INR|Rs\.?|₹)?\s*\(?\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*\)?"
    r"\s*(?:DR|CR)?\s*",
    re.IGNORECASE,
)


@dataclass
class StatementResult:
    transactions: pd.DataFrame
    skipped_rows: dict[str, int]
    ignored_rows: int
    statement_totals: dict[str, float | None]
    source_format: str
    opening_balance_inferred: bool = False
    skipped_details: list[dict[str, object]] | None = None


def _normalize_header(value: object) -> str:
    text = str(value or "").strip().lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def _header_mapping(row: list[object]) -> dict[str, int]:
    mapping = {}
    aliases = {
        _normalize_header(alias): field
        for field, values in _HEADER_ALIASES.items()
        for alias in values
    }
    for index, value in enumerate(row):
        field = aliases.get(_normalize_header(value))
        if field is not None and field not in mapping:
            mapping[field] = index
    has_amount = any(field in mapping for field in ("amount", "debit", "credit"))
    if {"date", "description"} <= mapping.keys() and has_amount:
        return mapping
    return {}


def _cell(row: list[object], mapping: dict[str, int], field: str) -> object:
    index = mapping.get(field)
    return row[index] if index is not None and index < len(row) else None


def _is_blank(value: object) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return not str(value).strip()


def _parse_amount(value: object) -> float | None:
    if _is_blank(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        return number if pd.notna(number) else None

    text = str(value).strip()
    if text in {"-", "--", "—"}:
        return None
    match = _AMOUNT_VALUE.fullmatch(text)
    if match is not None:
        number_text = match.group(1).replace(",", "")
    else:
        token = _AMOUNT_TOKEN.search(
            text.replace("INR", "").replace("Rs.", "").replace("Rs", "").replace("₹", "")
        )
        if token is None:
            return None
        number_text = token.group().strip("()").replace(",", "")
    try:
        number = abs(float(number_text))
    except ValueError:
        return None
    negative = number_text.startswith("-") or (
        text.strip().startswith("(") and text.strip().endswith(")")
    )
    return -number if negative else number


def _parse_date(
    value: object,
    date_format: str | None,
) -> pd.Timestamp | None:
    if _is_blank(value):
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(value).normalize()
    if date_format is None:
        return None
    text = str(value).strip()
    try:
        return pd.Timestamp(datetime.strptime(text, date_format)).normalize()
    except ValueError:
        return None


def _parse_time(value: object) -> str | None:
    if _is_blank(value):
        return None
    if isinstance(value, (datetime, time, pd.Timestamp)):
        return pd.Timestamp(value).strftime("%H:%M:%S")
    text = str(value).strip()
    for time_format in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
        try:
            return datetime.strptime(text, time_format).strftime("%H:%M:%S")
        except ValueError:
            continue
    for date_format in _DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, date_format)
        except ValueError:
            continue
        if parsed.time() != time.min:
            return parsed.strftime("%H:%M:%S")
    return None


def _detect_date_format(
    rows: list[tuple[list[object], dict[str, int]]],
) -> str | None:
    counts = {date_format: 0 for date_format in _DATE_FORMATS}
    for row, mapping in rows:
        value = _cell(row, mapping, "date")
        if _is_blank(value) or isinstance(value, (datetime, date, pd.Timestamp)):
            continue
        text = str(value).strip()
        for date_format in _DATE_FORMATS:
            try:
                datetime.strptime(text, date_format)
            except ValueError:
                continue
            counts[date_format] += 1
            break
    best_format = max(_DATE_FORMATS, key=lambda candidate: counts[candidate])
    return best_format if counts[best_format] else None


def _summary_key(row: list[object]) -> str | None:
    text = " ".join(str(value or "") for value in row)
    for key, pattern in _SUMMARY_PATTERNS.items():
        if pattern.search(text):
            return key
    return None


def _extract_summary_amount(
    row: list[object],
    mapping: dict[str, int],
    summary_key: str,
) -> float | None:
    pattern = _SUMMARY_PATTERNS[summary_key]
    for value in row:
        match = pattern.search(str(value or ""))
        if match is not None:
            trailing_amount = _parse_amount(str(value)[match.end() :])
            if trailing_amount is not None:
                return abs(trailing_amount)

    preferred_field = (
        "balance"
        if summary_key in {"opening_balance", "closing_balance"}
        else "debit"
        if summary_key == "total_debit"
        else "credit"
    )
    preferred = _parse_amount(_cell(row, mapping, preferred_field))
    if preferred is not None:
        return abs(preferred)

    amounts = [
        _parse_amount(value)
        for value in row
        if not _SUMMARY_PATTERNS[summary_key].search(str(value or ""))
    ]
    numeric_amounts = [abs(amount) for amount in amounts if amount is not None]
    return numeric_amounts[-1] if numeric_amounts else None


def _record_summary(
    row: list[object],
    mapping: dict[str, int],
    summary_totals: dict[str, float | None],
) -> bool:
    key = _summary_key(row)
    if key is None:
        return False
    amount = _extract_summary_amount(row, mapping, key)
    if amount is not None:
        if key in {"opening_balance", "total_debit", "total_credit"}:
            if summary_totals[key] is None:
                summary_totals[key] = amount
        else:
            summary_totals[key] = amount
    return True


def _record_aggregate_totals(
    row: list[object],
    mapping: dict[str, int],
    summary_totals: dict[str, float | None],
    date_format: str | None,
) -> bool:
    if _parse_date(_cell(row, mapping, "date"), date_format) is not None:
        return False
    if not _is_blank(_cell(row, mapping, "balance")):
        return False
    debit = _parse_amount(_cell(row, mapping, "debit"))
    credit = _parse_amount(_cell(row, mapping, "credit"))
    if debit is None or credit is None:
        return False
    if summary_totals["total_debit"] is None:
        summary_totals["total_debit"] = abs(debit)
    if summary_totals["total_credit"] is None:
        summary_totals["total_credit"] = abs(credit)
    return True


def _csv_rows(data: bytes) -> list[list[object]]:
    text = None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("CSV encoding is not supported; expected UTF-8 or Windows-1252.")

    candidates = []
    for delimiter in (",", ";", "\t", "|"):
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        widths = [len(row) for row in rows if any(not _is_blank(cell) for cell in row)]
        if not widths:
            continue
        width_counts = Counter(widths)
        common_width, common_count = width_counts.most_common(1)[0]
        candidates.append(
            ((common_width, common_count / len(widths), common_count), rows)
        )
    if not candidates:
        raise ValueError("CSV contains no readable rows.")
    return max(candidates, key=lambda candidate: candidate[0])[1]


def _excel_sheets(data: bytes, suffix: str) -> list[list[list[object]]]:
    if suffix == ".xls":
        workbook = xlrd.open_workbook(file_contents=data, on_demand=True)
        sheets = []
        for sheet in workbook.sheets():
            rows = []
            for row_index in range(sheet.nrows):
                row = []
                for column_index in range(sheet.ncols):
                    cell = sheet.cell(row_index, column_index)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        value = xlrd.xldate_as_datetime(
                            cell.value, workbook.datemode
                        )
                    elif cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                        value = None
                    else:
                        value = cell.value
                    row.append(value)
                rows.append(row)
            sheets.append(rows)
        workbook.release_resources()
        return sheets

    workbook = load_workbook(
        io.BytesIO(data), read_only=True, data_only=True
    )
    sheets = [
        [list(row) for row in sheet.iter_rows(values_only=True)]
        for sheet in workbook.worksheets
    ]
    workbook.close()
    return sheets


def _read_pdf_tables(
    data: bytes,
    password: str | None,
    prompt_for_password: bool = True,
) -> tuple[list[tuple[list[object], dict[str, int]]], int]:
    while True:
        try:
            with pdfplumber.open(io.BytesIO(data), password=password or "") as pdf:
                rows = []
                ignored = 0
                mapping: dict[str, int] = {}
                pages_without_tables = []
                for page in pdf.pages:
                    tables = page.extract_tables()
                    if not tables:
                        pages_without_tables.append(page)
                    if not tables and not page.extract_text():
                        ignored += 1
                        continue
                    for table in tables:
                        for row in table:
                            values = list(row or [])
                            header = _header_mapping(values)
                            if header:
                                mapping = header
                                ignored += 1
                                continue
                            if mapping:
                                rows.append((values, mapping.copy()))
                            else:
                                ignored += 1
                if not mapping:
                    for page in pages_without_tables:
                        page_lines = []
                        for word in sorted(
                            page.extract_words(), key=lambda item: (item["top"], item["x0"])
                        ):
                            if not page_lines or abs(
                                page_lines[-1][0]["top"] - word["top"]
                            ) > 3:
                                page_lines.append([word])
                            else:
                                page_lines[-1].append(word)

                        column_starts = []
                        for line_words in page_lines:
                            groups = []
                            for word in line_words:
                                if (
                                    not groups
                                    or word["x0"] - groups[-1][-1]["x1"] > 7
                                ):
                                    groups.append([word])
                                else:
                                    groups[-1].append(word)
                            values = [
                                " ".join(word["text"] for word in group)
                                for group in groups
                            ]
                            header = _header_mapping(values)
                            if header:
                                mapping = header
                                column_starts = [
                                    group[0]["x0"] for group in groups
                                ]
                                ignored += 1
                                continue
                            if not mapping or not column_starts:
                                ignored += 1
                                continue
                            row_values = [None] * len(column_starts)
                            boundaries = [
                                (left + right) / 2
                                for left, right in zip(
                                    column_starts, column_starts[1:]
                                )
                            ]
                            for word in line_words:
                                column = bisect_right(boundaries, word["x0"])
                                row_values[column] = (
                                    f"{row_values[column]} {word['text']}".strip()
                                    if row_values[column] is not None
                                    else word["text"]
                                )
                            rows.append((row_values, mapping.copy()))
                if not rows:
                    raise ValueError(
                        "PDF has no extractable statement table with date, "
                        "description, and amount columns."
                    )
                return rows, ignored
        except PDFPasswordIncorrect:
            if not prompt_for_password or not sys.stdin.isatty():
                raise ValueError(
                    "This PDF is password-protected or the supplied password "
                    "is incorrect."
                ) from None
            password = getpass.getpass("PDF password: ")


def _transaction_from_row(
    row: list[object],
    mapping: dict[str, int],
    source_row: int,
    date_format: str | None,
) -> tuple[dict[str, object] | None, str | None, str | None]:
    raw_date = _cell(row, mapping, "date")
    transaction_date = _parse_date(raw_date, date_format)
    transaction_time = _parse_time(_cell(row, mapping, "time"))
    if transaction_time is None:
        transaction_time = _parse_time(raw_date)
    description_value = _cell(row, mapping, "description")
    description = "" if _is_blank(description_value) else str(description_value).strip()
    debit_value = _parse_amount(_cell(row, mapping, "debit"))
    credit_value = _parse_amount(_cell(row, mapping, "credit"))
    amount_value = _parse_amount(_cell(row, mapping, "amount"))
    direction_value = str(_cell(row, mapping, "direction") or "").strip().lower()

    if transaction_date is None:
        if description and debit_value is None and credit_value is None and amount_value is None:
            return None, None, description
        if debit_value is not None or credit_value is not None or amount_value is not None:
            return None, "missing_or_invalid_date", None
        return None, None, None
    if not description:
        return None, "missing_description", None

    if debit_value is not None and credit_value is not None:
        if abs(debit_value) > 0 and abs(credit_value) > 0:
            return None, "both_debit_and_credit_set", None
        debit_value = debit_value if abs(debit_value) > 0 else None
        credit_value = credit_value if abs(credit_value) > 0 else None

    if debit_value is not None and abs(debit_value) > 0:
        direction, amount = "debit", abs(debit_value)
    elif credit_value is not None and abs(credit_value) > 0:
        direction, amount = "credit", abs(credit_value)
    elif amount_value is not None and amount_value != 0:
        direction_hint = direction_value.upper()
        if direction_hint in {"DR", "DEBIT", "WITHDRAWAL", "OUT"}:
            direction = "debit"
        elif direction_hint in {"CR", "CREDIT", "DEPOSIT", "IN"}:
            direction = "credit"
        elif amount_value < 0:
            direction = "debit"
        else:
            return None, "ambiguous_amount_direction", None
        amount = abs(amount_value)
    else:
        return None, "missing_or_invalid_amount", None

    own_transfer = bool(_OWN_TRANSFER.search(description))
    transaction = {
        "source_row": source_row,
        "date": transaction_date,
        "time": transaction_time,
        "description": description,
        "amount": amount,
        "direction": direction,
        "debit": amount if direction == "debit" else 0.0,
        "credit": amount if direction == "credit" else 0.0,
        "balance": _parse_amount(_cell(row, mapping, "balance")),
        "own_account_transfer": own_transfer,
        "is_spending": direction == "debit" and not own_transfer,
    }
    return transaction, None, None


def _build_result(
    rows: list[tuple[list[object], dict[str, int]]],
    ignored_rows: int,
    source_format: str,
) -> StatementResult:
    skipped = Counter()
    skipped_details = []
    transactions = []
    summary_totals = {
        "opening_balance": None,
        "closing_balance": None,
        "total_debit": None,
        "total_credit": None,
    }
    last_transaction = None
    date_format = _detect_date_format(rows)

    for source_row, (row, mapping) in enumerate(rows, start=1):
        if _record_summary(row, mapping, summary_totals):
            ignored_rows += 1
            continue
        if _record_aggregate_totals(row, mapping, summary_totals, date_format):
            ignored_rows += 1
            continue
        if all(_is_blank(value) for value in row):
            ignored_rows += 1
            continue
        transaction, reason, continuation = _transaction_from_row(
            row, mapping, source_row, date_format
        )
        if transaction is not None:
            transactions.append(transaction)
            last_transaction = transaction
        elif reason is not None:
            skipped[reason] += 1
            skipped_details.append(
                {
                    "source_row": source_row,
                    "reason": reason,
                    "values": [None if _is_blank(value) else str(value) for value in row],
                }
            )
        elif continuation and last_transaction is not None:
            last_transaction["description"] = (
                f"{last_transaction['description']} {continuation}"
            ).strip()
            ignored_rows += 1
        else:
            ignored_rows += 1

    if not transactions:
        raise ValueError("No valid dated debit/credit transaction rows were found.")
    frame = pd.DataFrame(transactions)
    frame["date"] = pd.to_datetime(frame["date"])
    opening_balance_inferred = False
    if summary_totals["opening_balance"] is None:
        first_transaction = frame.sort_values(["date", "source_row"]).iloc[0]
        first_balance = first_transaction["balance"]
        if pd.notna(first_balance):
            summary_totals["opening_balance"] = float(
                first_balance
                + first_transaction["debit"]
                - first_transaction["credit"]
            )
            opening_balance_inferred = True
    return StatementResult(
        transactions=frame,
        skipped_rows=dict(skipped),
        ignored_rows=ignored_rows,
        statement_totals=summary_totals,
        source_format=source_format,
        opening_balance_inferred=opening_balance_inferred,
        skipped_details=skipped_details,
    )


def _parse_tabular_rows(
    sheets: list[list[list[object]]],
    source_format: str,
) -> StatementResult:
    for sheet_rows in sheets:
        header_index = None
        mapping = {}
        for index, row in enumerate(sheet_rows):
            candidate = _header_mapping(row)
            if candidate:
                header_index = index
                mapping = candidate
                break
        if header_index is None:
            continue
        rows = [(row, mapping) for row in sheet_rows[header_index + 1 :]]
        return _build_result(rows, header_index + 1, source_format)
    raise ValueError(
        f"{source_format.upper()} has no statement header matching date, "
        "description, and debit/credit amount columns."
    )


def parse_statement(
    source: str | Path | bytes | BinaryIO,
    filename: str | None = None,
    password: str | None = None,
    prompt_for_password: bool = True,
) -> StatementResult:
    """Parse CSV, XLS/XLSX, or a text PDF entirely from in-memory bytes."""
    if isinstance(source, bytes):
        data = source
        source_name = filename or ""
    elif hasattr(source, "read"):
        data = source.read()
        source_name = filename or str(getattr(source, "name", ""))
    else:
        path = Path(source)
        data = path.read_bytes()
        source_name = filename or path.name

    suffix = Path(source_name).suffix.lower()
    if suffix == ".csv":
        return _parse_tabular_rows([_csv_rows(data)], "csv")
    if suffix in {".xls", ".xlsx"}:
        return _parse_tabular_rows(_excel_sheets(data, suffix), suffix[1:])
    if suffix == ".pdf":
        rows, ignored = _read_pdf_tables(data, password, prompt_for_password)
        return _build_result(rows, ignored, "pdf")
    raise ValueError("Supported statement formats are CSV, XLS, XLSX, and text PDF.")


def statement_checks(result: StatementResult) -> dict[str, bool | None]:
    """Compare sums and running balances with values in the statement."""
    transactions = result.transactions
    debit_sum = float(transactions["debit"].sum())
    credit_sum = float(transactions["credit"].sum())
    printed_debit = result.statement_totals["total_debit"]
    printed_credit = result.statement_totals["total_credit"]
    opening = result.statement_totals["opening_balance"]
    closing = result.statement_totals["closing_balance"]
    balanced_rows = transactions.loc[transactions["balance"].notna()].sort_values(
        ["date", "source_row"]
    )
    interval_checks = []
    balance_rows = list(balanced_rows.itertuples(index=False))
    for previous, current in zip(balance_rows, balance_rows[1:]):
        expected = previous.balance + current.credit - current.debit
        interval_checks.append(abs(expected - current.balance) <= 0.01)

    return {
        "debit_total": (
            None
            if printed_debit is None
            else abs(debit_sum - printed_debit) <= 0.01
        ),
        "credit_total": (
            None
            if printed_credit is None
            else abs(credit_sum - printed_credit) <= 0.01
        ),
        "balance_math": (
            None
            if opening is None or closing is None
            else abs(opening + credit_sum - debit_sum - closing) <= 0.01
        ),
        "running_balance": (
            None if not interval_checks else all(interval_checks)
        ),
    }
