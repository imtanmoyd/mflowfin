import math
import secrets
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from time import monotonic
from typing import TypedDict
from urllib.parse import unquote
from zipfile import BadZipFile

import numpy as np
import pandas as pd
import xlrd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.utils.exceptions import InvalidFileException
from pdfminer.pdfparser import PDFSyntaxError
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .analysis import (
    build_master_analysis_workbook,
    cash_flow_breakdown,
    category_spending_summary,
    filter_transactions_by_period,
    period_bounds,
    rising_categories_for_period,
)
from .categorize import categorize_transactions, matches_payee_source, payee_key
from .parser import StatementResult, parse_statement, statement_checks
from .report import (
    _csv_bytes,
    _xls_bytes,
    build_master_analysis_pdf,
    sort_transactions_chronologically,
)
from .train import CATEGORIES


PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"
MODEL_DIR = PROJECT_ROOT / "models" / "indian-transaction-categorizer"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_SESSIONS = 8
SESSION_IDLE_TTL_SECONDS = 30 * 60
SUPPORTED_EXTENSIONS = {".csv", ".xls", ".xlsx", ".pdf"}
_SESSIONS = {}
_MODEL = None
_MODEL_LOCK = threading.Lock()


@dataclass
class ReviewSession:
    filename: str
    parsed_transactions: pd.DataFrame
    transactions: pd.DataFrame
    parse_result: StatementResult
    corrections: dict[str, str] = field(default_factory=dict)
    last_accessed: float = field(default_factory=monotonic)


class LabelEdit(BaseModel):
    source_row: int
    category: str


@dataclass(frozen=True)
class AnalysisSelection:
    start: date
    end: date
    period: str


class AnalysisPayload(TypedDict):
    selection: dict[str, str]
    cards: dict[str, object]
    categories: list[dict[str, object]]
    trend: list[dict[str, object]]
    period_flows: list[dict[str, object]]


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _MODEL
    yield
    _SESSIONS.clear()
    _MODEL = None


app = FastAPI(
    title="MoneyTrail",
    description="Private, local-first bank statement review and analysis.",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def prevent_storage_and_tracking(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )
    return response


@app.get("/", response_class=HTMLResponse)
async def home():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/robots.txt", include_in_schema=False)
async def robots():
    return StreamingResponse(
        iter([b"User-agent: *\nDisallow: /\n"]),
        media_type="text/plain",
    )


def _load_model():
    global _MODEL
    with _MODEL_LOCK:
        if _MODEL is None:
            if not MODEL_DIR.is_dir():
                raise HTTPException(
                    status_code=503,
                    detail=(
                        "The local MoneyTrail model is missing. Place the downloaded "
                        "SetFit model in models/indian-transaction-categorizer."
                    ),
                )
            from setfit import SetFitModel

            _MODEL = SetFitModel.from_pretrained(
                str(MODEL_DIR),
                local_files_only=True,
            )
    return _MODEL


def _json_value(value):
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _records(transactions: pd.DataFrame) -> list[dict[str, object]]:
    return [
        {key: _json_value(value) for key, value in row.items()}
        for row in transactions.to_dict(orient="records")
    ]


def _session(session_id: str) -> ReviewSession:
    _expire_idle_sessions()
    session = _SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="This review session has expired.")
    session.last_accessed = monotonic()
    return session


def _expire_idle_sessions() -> None:
    now = monotonic()
    expired = [
        session_id
        for session_id, session in _SESSIONS.items()
        if now - session.last_accessed > SESSION_IDLE_TTL_SECONDS
    ]
    for session_id in expired:
        del _SESSIONS[session_id]


def _session_payload(session_id: str, session: ReviewSession) -> dict[str, object]:
    transactions = sort_transactions_chronologically(session.transactions)
    dates = pd.to_datetime(transactions["date"])
    times = transactions.get("time", pd.Series(index=transactions.index, dtype=object))
    return {
        "session_id": session_id,
        "filename": session.filename,
        "transactions": _records(transactions),
        "meta": {
            "transaction_count": len(transactions),
            "skipped_count": sum(session.parse_result.skipped_rows.values()),
            "skipped_rows": session.parse_result.skipped_details or [],
            "ignored_count": session.parse_result.ignored_rows,
            "statement_checks": statement_checks(session.parse_result),
            "statement_totals": session.parse_result.statement_totals,
            "source_format": session.parse_result.source_format,
            "start_date": dates.min().date().isoformat(),
            "end_date": dates.max().date().isoformat(),
            "has_time": bool(times.notna().any()),
        },
    }


async def _read_upload(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="File exceeds the 20 MB limit.")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid upload content length.") from None

    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds the 20 MB limit.")
        chunks.append(chunk)
    if not chunks:
        raise HTTPException(status_code=400, detail="Choose a statement file first.")
    return b"".join(chunks)


@app.post("/api/scan")
async def scan_statement(request: Request):
    _expire_idle_sessions()
    if len(_SESSIONS) >= MAX_SESSIONS:
        raise HTTPException(
            status_code=429,
            detail="The in-memory session limit is full. Clear a session and try again.",
        )
    filename = Path(unquote(request.headers.get("x-filename", "statement.csv"))).name
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail="Supported formats are CSV, XLS, XLSX, and text PDF.",
        )
    upload_bytes = await _read_upload(request)
    password = unquote(request.headers.get("x-pdf-password", "")) or None
    try:
        parse_result = await run_in_threadpool(
            parse_statement,
            upload_bytes,
            filename,
            password,
            False,
        )
    except (ValueError, OSError, UnicodeError, BadZipFile, InvalidFileException, xlrd.XLRDError, PDFSyntaxError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    model = await run_in_threadpool(_load_model)
    classified = await run_in_threadpool(
        categorize_transactions,
        parse_result.transactions,
        model,
    )
    session_id = secrets.token_urlsafe(24)
    session = ReviewSession(
        filename=filename,
        parsed_transactions=parse_result.transactions.copy(deep=True),
        transactions=classified,
        parse_result=parse_result,
    )
    _SESSIONS[session_id] = session
    return _session_payload(session_id, session)


@app.get("/api/session/{session_id}")
async def get_session(session_id: str):
    return _session_payload(session_id, _session(session_id))


@app.post("/api/session/{session_id}/label")
async def edit_label(session_id: str, edit: LabelEdit):
    if edit.category not in CATEGORIES:
        raise HTTPException(status_code=422, detail="Choose one of the MoneyTrail categories.")
    session = _session(session_id)
    matching = session.transactions.index[
        session.transactions["source_row"].eq(edit.source_row)
    ]
    if len(matching) == 0:
        raise HTTPException(status_code=404, detail="That transaction is no longer available.")
    position = matching[0]
    key = payee_key(session.transactions.at[position, "description"])
    if not key:
        key = f"source-row:{edit.source_row}"
    session.corrections[key] = edit.category

    same_payee = session.transactions["description"].map(
        lambda description: matches_payee_source(description, key)
    )
    if key.startswith("source-row:"):
        same_payee = session.transactions["source_row"].eq(edit.source_row)
    matching_count = int(same_payee.sum())
    for row_index in session.transactions.index[same_payee]:
        transaction_row = session.transactions.loc[row_index]
        is_transfer = edit.category == "Self Transfer"
        direction = str(transaction_row["direction"]).casefold()
        session.transactions.at[row_index, "category"] = edit.category
        session.transactions.at[row_index, "suggested_category"] = edit.category
        session.transactions.at[row_index, "category_origin"] = "session correction"
        session.transactions.at[row_index, "needs_review_reason"] = None
        session.transactions.at[row_index, "prediction_confidence"] = 1.0
        session.transactions.at[row_index, "needs_review"] = False
        session.transactions.at[row_index, "own_account_transfer"] = is_transfer
        session.transactions.at[row_index, "is_spending"] = (
            direction == "debit"
            and edit.category not in {"Income", "Self Transfer"}
            and not is_transfer
        )
    payload = _session_payload(session_id, session)
    payload["correction"] = {
        "category": edit.category,
        "matching_count": matching_count,
    }
    return payload


def _select_analysis(
    session: ReviewSession,
    period: str,
    anchor: date | None,
    custom_start: date | None,
    custom_end: date | None,
) -> AnalysisSelection:
    if period == "Custom":
        if custom_start is None or custom_end is None:
            raise HTTPException(
                status_code=422,
                detail="Choose both dates for a custom analysis duration.",
            )
        try:
            start, end = period_bounds(
                period,
                custom_start=custom_start,
                custom_end=custom_end,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return AnalysisSelection(start, end, period)

    if period not in {"Day", "Week", "Month", "Year"}:
        raise HTTPException(status_code=422, detail="Choose a supported duration.")
    maximum_date = pd.to_datetime(session.transactions["date"]).max().date()
    try:
        start, end = period_bounds(period, anchor or maximum_date)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return AnalysisSelection(start, end, period)


def _period_key(transactions: pd.DataFrame, selection: AnalysisSelection) -> tuple[pd.Series, str]:
    dates = pd.to_datetime(transactions["date"])
    has_time = (
        "time" in transactions
        and transactions["time"].notna().any()
        and selection.period == "Day"
    )
    if has_time:
        times = pd.to_timedelta(transactions["time"], errors="coerce")
        hours = (times.dt.total_seconds() // 3600).astype("Int64")
        return hours.map(lambda value: "Unknown" if pd.isna(value) else f"{int(value):02d}:00"), "hour"
    if selection.period == "Year" or (selection.end - selection.start).days > 90:
        return dates.dt.to_period("M").astype(str), "month"
    return dates.dt.strftime("%Y-%m-%d"), "day"


def _analysis_data(
    session: ReviewSession,
    selection: AnalysisSelection,
) -> tuple[AnalysisPayload, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    current = filter_transactions_by_period(
        session.transactions,
        selection.start,
        selection.end,
    )
    summary = category_spending_summary(current)
    flows = cash_flow_breakdown(current)
    spending_total = float(current.loc[current["is_spending"], "debit"].sum())
    received_rows = current.loc[
        current["direction"].eq("credit")
        & current["category"].ne("Self Transfer")
        & ~current["own_account_transfer"].astype(bool)
        & ~current["needs_review"].astype(bool)
    ]
    received_total = float(received_rows["credit"].sum())
    top_category = (
        str(summary.iloc[0]["category"]) if not summary.empty else "No spending"
    )
    cards = {
        "total_spent": round(spending_total, 2),
        "total_received": round(received_total, 2),
        "net_flow": round(received_total - spending_total, 2),
        "top_category": top_category,
        "needs_review": int(current["needs_review"].sum()),
        "transaction_count": len(current),
    }

    period_labels, _ = _period_key(current, selection)
    trend_source = current.loc[current["is_spending"]].copy()
    trend_source["period"] = period_labels.loc[trend_source.index]
    trend = (
        trend_source.groupby("period", as_index=False)["debit"]
        .sum()
        .rename(columns={"debit": "spending_inr"})
        .sort_values("period", kind="stable")
        if not trend_source.empty
        else pd.DataFrame(columns=["period", "spending_inr"])
    )

    flow_source = current.copy()
    flow_source["period"] = period_labels
    flow_source["eligible_credit"] = np.where(
        flow_source["direction"].eq("credit")
        & flow_source["category"].ne("Self Transfer")
        & ~flow_source["own_account_transfer"].astype(bool)
        & ~flow_source["needs_review"].astype(bool),
        flow_source["credit"],
        0.0,
    )
    flow_source["eligible_debit"] = np.where(
        flow_source["is_spending"]
        & flow_source["category"].ne("Investments"),
        flow_source["debit"],
        0.0,
    )
    flow_source["investments"] = np.where(
        flow_source["is_spending"]
        & flow_source["category"].eq("Investments"),
        flow_source["debit"],
        0.0,
    )
    period_flows = (
        flow_source.groupby("period", as_index=False)[
            ["eligible_credit", "eligible_debit", "investments"]
        ]
        .sum()
        .rename(
            columns={
                "eligible_credit": "credit",
                "eligible_debit": "debit",
            }
        )
        .sort_values("period", kind="stable")
    )

    return (
        {
            "selection": {
                "period": selection.period,
                "start_date": selection.start.isoformat(),
                "end_date": selection.end.isoformat(),
            },
            "cards": cards,
            "categories": _records(summary),
            "trend": _records(trend),
            "period_flows": _records(period_flows),
        },
        current,
        summary,
        flows,
    )


@app.get("/api/session/{session_id}/analysis")
async def get_analysis(
    session_id: str,
    period: str = "Month",
    anchor: date | None = None,
    start: date | None = None,
    end: date | None = None,
):
    session = _session(session_id)
    selection = _select_analysis(session, period, anchor, start, end)
    data, _, _, _ = _analysis_data(session, selection)
    return data


@app.delete("/api/session/{session_id}")
async def clear_session(session_id: str):
    if session_id not in _SESSIONS:
        raise HTTPException(status_code=404, detail="This review session has expired.")
    del _SESSIONS[session_id]
    return {"cleared": True}


@app.post("/api/session/{session_id}/clear")
async def clear_session_on_navigation(session_id: str):
    _SESSIONS.pop(session_id, None)
    return {"cleared": True}


@app.get("/api/session/{session_id}/download.{file_format}")
async def download_report(
    session_id: str,
    file_format: str,
    period: str = "Month",
    anchor: date | None = None,
    start: date | None = None,
    end: date | None = None,
):
    session = _session(session_id)
    selection = _select_analysis(session, period, anchor, start, end)
    data, transactions, summary, flows = _analysis_data(session, selection)
    start_text = selection.start.strftime("%Y%m%d")
    end_text = selection.end.strftime("%Y%m%d")
    base_name = f"MoneyTrail_{start_text}_{end_text}"

    if file_format == "csv":
        contents = _csv_bytes(sort_transactions_chronologically(transactions))
        filename = f"{base_name}.csv"
        media_type = "text/csv; charset=utf-8"
    elif file_format == "xls":
        contents = _xls_bytes(sort_transactions_chronologically(transactions))
        filename = f"{base_name}.xls"
        media_type = "application/vnd.ms-excel"
    elif file_format == "xlsx":
        contents = build_master_analysis_workbook(
            transactions,
            summary,
            flows,
            selection.start,
            selection.end,
        )
        filename = f"{base_name}.xlsx"
        media_type = (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    elif file_format == "pdf":
        contents = build_master_analysis_pdf(
            transactions=transactions,
            category_summary=summary,
            trend=pd.DataFrame(data["trend"]),
            period_flows=pd.DataFrame(data["period_flows"]),
            cards=data["cards"],
            start_date=selection.start,
            end_date=selection.end,
            statement_checks=statement_checks(session.parse_result),
            rising_categories=rising_categories_for_period(
                session.transactions,
                selection.start,
                selection.end,
            ),
        )
        filename = f"{base_name}.pdf"
        media_type = "application/pdf"
    else:
        raise HTTPException(status_code=404, detail="Choose CSV, XLS, XLSX, or PDF.")

    return StreamingResponse(
        iter([contents]),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
