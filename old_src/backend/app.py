from typing import Any, Dict, Optional, List
from fastapi import FastAPI, UploadFile, File, Form, Request, HTTPException
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
import asyncio
import contextlib
import csv
import hmac
import io
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
import uuid
import logging
import re
import threading
import copy
import smtplib
from email.message import EmailMessage

import pandas as pd

try:
    from pyActigraphy.io import BaseRaw as PyActigraphyBaseRaw
except Exception:  # pragma: no cover - dependency is present in deployment
    PyActigraphyBaseRaw = None

from pydantic import BaseModel, Field

from .activity_mapping import (
    attach_mapping_metadata,
    mapping_metadata,
    normalize_activity_mapping,
    normalize_activity_signal_settings,
    raw_mapping_metadata,
)
from .analysis import (
    run_basic_pyactigraphy_analysis,
    build_native_preview,
    build_light_preview,
    run_basic_pylight_analysis,
    get_basic_light_channels,
    build_light_rgb_preview,
    manipulate_light_data,
)
from .qc import quick_qc
from .data_quality import apply_data_quality_control, inspect_initial_data_coverage
from .io_helpers import (
    build_baseraw_from_dataframe,
    detect_csv_mapping,
    detect_text_encoding,
    infer_reader_type,
    load_auto_tabular,
    load_custom_tabular,
    load_native_file,
    read_tabular_file,
    tabular_guidance,
)

from .accelerometer_loader import (
    convert_bin_lightweight_summary,
    summarize_uploaded_accelerometer_csv,
    MAX_SERVER_SIDE_BIN_MB,
    DEFAULT_JAVA_HEAP_MB,
)
from .gt3x_loader import summarize_gt3x_file, DEFAULT_GT3X_ACTIVITY_MODE
from .geneactiv_bin import SimpleLightRecording

from .progress import get_progress
from .job_manager import (
    create_job_record,
    get_job,
    get_job_result,
    get_job_artifact_path,
    job_runtime_info,
    submit_job,
    update_job,
)

from .diagnostics import (
    DiagnosticSession,
    mark_current_stage,
    make_json_safe,
    raw_recording_summary,
    record_suppressed_exception,
    update_current_stage,
    uploaded_file_summary,
)



class FeedbackPayload(BaseModel):
    category: str = Field(default="issue", max_length=80)
    message: str = Field(..., min_length=1, max_length=8000)
    email: str = Field(..., min_length=3, max_length=320)
    user_id: Optional[str] = Field(default=None, max_length=128)
    user_email: Optional[str] = Field(default=None, max_length=320)
    current_step: Optional[str] = Field(default=None, max_length=32)
    file_name: Optional[str] = Field(default=None, max_length=512)
    file_type: Optional[str] = Field(default=None, max_length=32)
    file_size_mb: Optional[float] = None
    endpoint: Optional[str] = Field(default=None, max_length=256)
    error_message: Optional[str] = Field(default=None, max_length=4000)
    app_version: Optional[str] = Field(default=None, max_length=128)
    backend_url: Optional[str] = Field(default=None, max_length=512)
    browser_info: Optional[str] = Field(default=None, max_length=1000)
    client_url: Optional[str] = Field(default=None, max_length=1000)
    client_timestamp: Optional[str] = Field(default=None, max_length=128)
    request_id: Optional[str] = Field(default=None, max_length=128)
    configuration: Optional[Dict[str, Any]] = None
    selected_files: Optional[List[Dict[str, Any]]] = None
    progress: Optional[Dict[str, Any]] = None
    recent_errors: Optional[List[Dict[str, Any]]] = None


def _get_data_dir() -> Path:
    data_dir = Path(os.getenv("APP_DATA_DIR", "/tmp/actigraphy-ui-data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def _append_jsonl(filename: str, payload: dict) -> Path:
    path = _get_data_dir() / filename
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(make_json_safe(payload), ensure_ascii=False, default=str) + "\n")
    return path


FEEDBACK_RETENTION_DAYS = 30
FEEDBACK_CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
_FEEDBACK_FILE_LOCK = threading.RLock()
_feedback_cleanup_task: Optional[asyncio.Task] = None


def _feedback_path() -> Path:
    return _get_data_dir() / "feedback.jsonl"


def _parse_feedback_timestamp(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    normalized = str(value).strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_feedback_records_unlocked(path: Path) -> tuple[List[dict], int]:
    if not path.exists():
        return [], 0
    records: List[dict] = []
    invalid_lines = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                invalid_lines += 1
                continue
            if isinstance(value, dict):
                records.append(value)
            else:
                invalid_lines += 1
    return records, invalid_lines


def _write_feedback_records_unlocked(path: Path, records: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(make_json_safe(record), ensure_ascii=False, default=str) + "\n")
        os.replace(temporary_path, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            temporary_path.unlink()


def _purge_expired_feedback_unlocked(path: Path, now: Optional[datetime] = None) -> Dict[str, int]:
    records, invalid_lines = _load_feedback_records_unlocked(path)
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    cutoff = current_time.astimezone(timezone.utc) - timedelta(days=FEEDBACK_RETENTION_DAYS)

    retained: List[dict] = []
    expired_records = 0
    for record in records:
        created_at = _parse_feedback_timestamp(record.get("created_at"))
        if created_at is None or created_at <= cutoff:
            expired_records += 1
        else:
            retained.append(record)

    removed = expired_records + invalid_lines
    if removed:
        _write_feedback_records_unlocked(path, retained)
    return {
        "removed": removed,
        "expired_records": expired_records,
        "invalid_lines": invalid_lines,
        "retained": len(retained),
    }


def _purge_expired_feedback(now: Optional[datetime] = None) -> Dict[str, int]:
    with _FEEDBACK_FILE_LOCK:
        return _purge_expired_feedback_unlocked(_feedback_path(), now=now)


def _append_feedback_record(record: dict) -> Path:
    path = _feedback_path()
    with _FEEDBACK_FILE_LOCK:
        _purge_expired_feedback_unlocked(path)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(make_json_safe(record), ensure_ascii=False, default=str) + "\n")
    return path


FEEDBACK_NOTIFICATION_TO = os.getenv("FEEDBACK_NOTIFICATION_TO", "mramchandani@stjoes.ca").strip()


def _send_feedback_notification(record: dict) -> Dict[str, Any]:
    """Send a deliberately minimal feedback notification.

    The user's free-text feedback and diagnostic/configuration payload are not
    included in the email. Full feedback remains available only in the
    protected feedback store.
    """
    recipient = FEEDBACK_NOTIFICATION_TO
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not recipient or not host or not sender:
        return {"sent": False, "reason": "smtp_not_configured"}

    port = int(os.getenv("SMTP_PORT", "587") or 587)
    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "")
    use_tls = os.getenv("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"}

    message = EmailMessage()
    message["Subject"] = f"ActiLab feedback submitted — {record.get('current_step') or 'step unknown'}"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "A new ActiLab feedback submission was received.\n\n"
        f"Feedback ID: {record.get('id') or 'Not available'}\n"
        f"User email: {record.get('email') or 'Not available'}\n"
        f"File: {record.get('file_name') or 'Not available'}\n"
        f"Step: {record.get('current_step') or 'Not available'}\n"
        f"Category: {record.get('category') or 'Not available'}\n\n"
        "The feedback text and detailed diagnostic context are intentionally not included in this email. "
        "Review the protected feedback administration page if more detail is needed.\n"
    )

    try:
        with smtplib.SMTP(host, port, timeout=15) as client:
            if use_tls:
                client.starttls()
            if username:
                client.login(username, password)
            client.send_message(message)
        return {"sent": True}
    except Exception as exc:
        logging.getLogger("actigraphy.feedback").exception("Feedback notification email failed.")
        return {"sent": False, "reason": type(exc).__name__}


def _validate_feedback_email(value: Any) -> str:
    email = str(value or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(
            status_code=422,
            detail="A valid email address is required so the Centre for Analytics team can contact you about your feedback.",
        )
    return email


def _require_feedback_admin(request: Request) -> None:
    expected = os.getenv("FEEDBACK_ADMIN_TOKEN", "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Feedback administration is disabled until FEEDBACK_ADMIN_TOKEN is configured.",
        )
    supplied = request.headers.get("x-feedback-admin-token", "").strip()
    authorization = request.headers.get("authorization", "").strip()
    if not supplied and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid feedback administrator token.")


def _read_feedback_records() -> List[dict]:
    path = _feedback_path()
    with _FEEDBACK_FILE_LOCK:
        _purge_expired_feedback_unlocked(path)
        records, _ = _load_feedback_records_unlocked(path)
    return records


async def _feedback_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(FEEDBACK_CLEANUP_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(_purge_expired_feedback)
        except Exception:
            logging.getLogger("actigraphy.feedback").exception(
                "Automatic feedback-retention cleanup failed."
            )


from .consumer_wearable_import import router as consumer_wearable_router

app = FastAPI()
app.include_router(consumer_wearable_router)


@app.on_event("startup")
async def start_feedback_retention_cleanup() -> None:
    global _feedback_cleanup_task
    await asyncio.to_thread(_purge_expired_feedback)
    if _feedback_cleanup_task is None or _feedback_cleanup_task.done():
        _feedback_cleanup_task = asyncio.create_task(_feedback_cleanup_loop())


@app.on_event("shutdown")
async def stop_feedback_retention_cleanup() -> None:
    global _feedback_cleanup_task
    if _feedback_cleanup_task is not None:
        _feedback_cleanup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _feedback_cleanup_task
        _feedback_cleanup_task = None


@app.exception_handler(Exception)
async def unhandled_server_exception(request: Request, exc: Exception):
    """Keep unexpected backend failures machine-readable during debugging.

    Process termination, ingress timeouts, and container OOM kills cannot be
    caught here, but ordinary Python and response-serialization exceptions can.
    """
    logging.getLogger("actigraphy.unhandled").exception(
        "Unhandled backend exception for %s", request.url.path
    )
    expose_details = os.getenv("EXPOSE_SERVER_ERROR_DETAILS", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    return JSONResponse(
        status_code=500,
        content=make_json_safe({
            "ok": False,
            "detail": (
                f"Unhandled server error: {exc}"
                if expose_details
                else "An unexpected server error occurred. Check the backend logs."
            ),
            "error_type": type(exc).__name__,
            "endpoint": request.url.path,
        }),
    )


_default_cors_origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://actigraphy-ui.vercel.app",
    "https://da-cc-ca-pyactigraphy-web-prod.ambitiousdune-1d61e5e0.canadacentral.azurecontainerapps.io"
]
_extra_cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOW_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_default_cors_origins + _extra_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/version")
def version():
    return {
        "ok": True,
        "app_version": os.getenv("APP_VERSION", "local-dev"),
        "git_commit": os.getenv("GIT_COMMIT", "unknown"),
        "features": {
            "feedback": True,
            "gt3x_pygt3x": True,
            "gt3x_streaming_epoch_loader": True,
            "background_preview_analysis_jobs": True,
            "strict_preview_json": True,
            "resilient_background_job_polling": True,
            "bin_cwa_accelerometer": False,
            "actipy_native_disk_backed": True,
            "saved_runs_frontend_supabase": True,
            "structured_diagnostics": True,
            "json_safe_metric_results": True,
            "live_analysis_progress": True,
            "geneactiv_ra_average_daily_profile": True,
            "geneactiv_pyactigraphy_aot": True,
            "accelerometer_acc_default": True,
            "activity_pim": True,
            "activity_zcm": True,
            "activity_tat": True,
            "metric_specific_signal_processing": True,
            "activity_processing_provenance": True,
            "family_cosinor": True,
            "feedback_admin_export": True,
            "feedback_email_required": True,
            "feedback_retention_30_days": True,
            "feedback_notification_email": True,
            "participant_file_concatenation": True,
            "preview_analysis_mapping_decoupled": True,
            "documentation_center": True,
            "generic_csv_mapping": True,
            "localized_rpx_csv": True,
            "tabular_column_inspection": True,
            "missingness_nonwear_valid_day_qc": True,
            "background_light_preview_jobs": True,
            "gt3x_light_content_detection": True,
            "gt3x_streaming_lux_extraction": True,
            "background_light_analysis_jobs": True,
            "consumer_wearable_import": True,
            "consumer_wearable_import_preflight": True,
            "consumer_sensor_analysis": True,
        },
        "runtime": job_runtime_info(),
    }




@app.get("/api/progress/{request_id}")
def analysis_progress(request_id: str):
    payload = get_progress(request_id)
    if payload is None:
        return JSONResponse(status_code=404, content={"ok": False, "detail": "Progress is not available yet."})
    return {"ok": True, **payload}

@app.post("/api/feedback")
async def submit_feedback(payload: FeedbackPayload):
    try:
        record = payload.model_dump()
    except AttributeError:
        # Pydantic v1 fallback.
        record = payload.dict()

    record["email"] = _validate_feedback_email(record.get("email"))
    record.update({
        "id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
    })

    path = _append_feedback_record(record)
    notification = await asyncio.to_thread(_send_feedback_notification, record)
    return {
        "ok": True,
        "id": record["id"],
        "storage_file": path.name,
        "retention_days": FEEDBACK_RETENTION_DAYS,
        "notification_sent": bool(notification.get("sent")),
    }


@app.get("/api/admin/feedback")
async def list_feedback(request: Request, limit: int = 100, category: Optional[str] = None, search: Optional[str] = None):
    _require_feedback_admin(request)
    records = _read_feedback_records()
    if category:
        records = [item for item in records if str(item.get("category") or "").lower() == category.lower()]
    if search:
        needle = search.lower()
        records = [item for item in records if needle in json.dumps(item, ensure_ascii=False, default=str).lower()]
    records.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    bounded_limit = min(1000, max(1, int(limit)))
    path = _feedback_path()
    category_counts: Dict[str, int] = {}
    for item in records:
        key = str(item.get("category") or "uncategorized")
        category_counts[key] = category_counts.get(key, 0) + 1
    try:
        storage_persistent = not path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    except (AttributeError, ValueError):
        storage_persistent = not str(path.resolve()).startswith(str(Path(tempfile.gettempdir()).resolve()))
    return {
        "ok": True,
        "storage_path": str(path),
        "storage_persistent": storage_persistent,
        "retention_days": FEEDBACK_RETENTION_DAYS,
        "file_size_bytes": path.stat().st_size if path.exists() else 0,
        "matching_count": len(records),
        "category_counts": category_counts,
        "records": records[:bounded_limit],
    }


@app.get("/api/admin/feedback/export")
async def export_feedback(request: Request, format: str = "csv"):
    _require_feedback_admin(request)
    records = _read_feedback_records()
    export_format = str(format or "csv").strip().lower()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if export_format == "jsonl":
        content = "".join(json.dumps(make_json_safe(item), ensure_ascii=False, default=str) + "\n" for item in records)
        return Response(
            content=content,
            media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="feedback-{timestamp}.jsonl"'},
        )
    if export_format != "csv":
        raise HTTPException(status_code=400, detail="format must be csv or jsonl.")

    preferred_fields = [
        "id", "created_at", "category", "message", "email", "user_email",
        "current_step", "file_name", "file_type", "file_size_mb", "endpoint",
        "error_message", "request_id", "app_version", "backend_url", "client_url",
        "client_timestamp", "browser_info", "configuration", "selected_files",
        "progress", "recent_errors",
    ]
    extras = sorted({key for item in records for key in item if key not in preferred_fields})
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=preferred_fields + extras, extrasaction="ignore")
    writer.writeheader()
    for item in records:
        row = dict(item)
        for key, value in list(row.items()):
            if isinstance(value, (dict, list)):
                row[key] = json.dumps(make_json_safe(value), ensure_ascii=False, default=str)
        writer.writerow(row)
    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="feedback-{timestamp}.csv"'},
    )


def _write_upload_to_temp(upload: UploadFile):
    name = (upload.filename or "upload").lower()
    suffix = next((ext for ext in (".cwa.gz", ".bin.gz", ".csv.gz", ".txt.gz") if name.endswith(ext)), Path(name).suffix)
    bytes_written = 0
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            tmp.write(chunk)
            bytes_written += len(chunk)
        update_current_stage(
            uploaded_file_name=upload.filename,
            uploaded_content_type=upload.content_type,
            bytes_written=bytes_written,
            size_mb=round(bytes_written / (1024 * 1024), 3),
        )
        return tmp.name


def _safe_job_input_name(filename: Optional[str], prefix: str) -> str:
    basename = Path(filename or "upload").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", basename).strip("._") or "upload"
    return f"{prefix}-{cleaned}"[:240]


def _write_upload_to_job(upload: UploadFile, job_dir: Path, prefix: str) -> dict:
    """Persist an upload before its request-scoped UploadFile is closed."""
    target = job_dir / "inputs" / _safe_job_input_name(upload.filename, prefix)
    bytes_written = 0
    upload.file.seek(0)
    with target.open("wb") as handle:
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            handle.write(chunk)
            bytes_written += len(chunk)
    return {
        "path": str(target),
        "filename": upload.filename or target.name,
        "content_type": upload.content_type,
        "size_bytes": bytes_written,
    }


def _uploads_from_job_specs(specs):
    """Open stored job inputs as UploadFile objects for existing route logic."""
    opened = []
    uploads = []
    for spec in specs or []:
        handle = open(spec["path"], "rb")
        opened.append(handle)
        uploads.append(
            UploadFile(
                file=handle,
                filename=spec.get("filename"),
                headers=Headers({"content-type": spec.get("content_type") or "application/octet-stream"}),
            )
        )
    return uploads, opened


def _response_outcome(response) -> dict:
    status_code = int(getattr(response, "status_code", 200))
    body = getattr(response, "body", b"")
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    try:
        content = json.loads(body) if body else {}
    except Exception:
        content = {"detail": str(body)[:4000]}
    return {"http_status": status_code, "content": content}


def _cleanup_temp_paths(paths):
    removed = 0
    errors = []
    for path in paths or []:
        if not path:
            continue
        try:
            os.remove(path)
            removed += 1
        except FileNotFoundError:
            continue
        except Exception as exc:
            errors.append(str(exc))
    return {"removed": removed, "errors": errors[:10]}


def _persist_diagnostics(payload):
    try:
        max_mb = float(os.getenv("DIAGNOSTIC_LOG_MAX_MB", "50"))
        path = _get_data_dir() / "diagnostics.jsonl"
        if path.exists() and path.stat().st_size > max_mb * 1024 * 1024:
            rotated = path.with_suffix(".jsonl.1")
            try:
                rotated.unlink(missing_ok=True)
            except TypeError:
                if rotated.exists():
                    rotated.unlink()
            path.replace(rotated)
        _append_jsonl("diagnostics.jsonl", payload)
    except Exception:
        logging.getLogger("actigraphy.diagnostics").exception("Could not persist diagnostic payload")


def _json_or_empty(value):
    try:
        return json.loads(value or "{}")
    except Exception:
        return {}


def _safe_json_response(status_code: int, content):
    """Return JSON even when a metric produced a NumPy/Pandas object.

    JSONResponse serializes content in its constructor, which occurs after the
    endpoint's main try/except block. Sanitizing here prevents an otherwise
    successful analysis from becoming an opaque plain-text HTTP 500.
    """
    request_id = None
    try:
        if isinstance(content, dict):
            request_id = (content.get("diagnostics") or {}).get("request_id")
        safe_content = make_json_safe(content)
        return JSONResponse(status_code=status_code, content=safe_content)
    except Exception as exc:
        logging.getLogger("actigraphy.response").exception("Could not serialize API response")
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "detail": "The analysis completed, but the server could not serialize the response.",
                "error_type": type(exc).__name__,
                "error_message": str(exc),
                "request_id": request_id,
            },
        )


NO_LIGHT_MEASUREMENTS_DETAIL = (
    "This file was inspected, but no embedded light measurements were found. "
    "Light preview and light metrics were skipped; activity preview and analysis remain available."
)


def _upload_file_list(value):
    """Normalize optional FastAPI multi-upload params for HTTP and direct test calls."""
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, UploadFile):
        return [value]
    return []


def _validate_light_upload_format(upload: UploadFile) -> None:
    """Retained for compatibility; light capability is determined from content."""
    if upload is None:
        raise ValueError("Select a file to inspect for embedded light measurements.")


def _clean_csv_mapping(value) -> dict:
    # FastAPI Form defaults remain Param objects when route functions are called
    # directly in unit tests/background helpers rather than through dependency
    # injection. Resolve their declared default before parsing.
    if not isinstance(value, (str, dict)) and hasattr(value, "default"):
        value = value.default
    mapping = _json_or_empty(value) if isinstance(value, str) else (value or {})
    if not isinstance(mapping, dict):
        raise ValueError("csvMapping must be a JSON object.")
    allowed = {
        "timestamp_col", "time_col", "activity_col", "light_col",
        "temperature_col", "nonwear_col",
    }
    return {
        key: str(mapping.get(key) or "").strip()
        for key in allowed
        if str(mapping.get(key) or "").strip()
    }


def _clean_activity_signal_settings(value, activity_mapping: str) -> dict:
    if not isinstance(value, (str, dict)) and hasattr(value, "default"):
        value = value.default
    parsed = _json_or_empty(value) if isinstance(value, str) else (value or {})
    if not isinstance(parsed, dict):
        raise ValueError("activitySignalSettings must be a JSON object.")
    return normalize_activity_signal_settings(parsed, activity_mapping)


def _validate_joined_threshold_settings(file_count: int, activity_mapping: str, settings: dict) -> None:
    if file_count > 1 and activity_mapping in {"zcm", "tat"} and settings.get("threshold_method") == "adaptive":
        raise ValueError(
            f"Joined-participant {activity_mapping.upper()} requires a fixed threshold so every source file uses the same definition. "
            "Choose Fixed threshold and enter one mg value, or analyze the files separately."
        )


def _build_processing_provenance(
    mapping_details: dict,
    signal_settings: dict,
    participant_join: dict,
    data_quality: dict,
) -> dict:
    """Create a compact machine-readable and copyable Methods description."""
    def first_defined(*values):
        return next((value for value in values if value is not None), None)

    mapping = str(mapping_details.get("resolved") or mapping_details.get("requested") or "original")
    signal_meta = mapping_details.get("signal_processing") if isinstance(mapping_details.get("signal_processing"), dict) else {}
    epoch_seconds = first_defined(
        mapping_details.get("epoch_seconds"),
        (participant_join or {}).get("epoch_seconds"),
        signal_meta.get("_epoch_period_seconds"),
    )
    threshold_mg = first_defined(
        mapping_details.get("zcm_threshold_mg"),
        mapping_details.get("tat_threshold_mg"),
        signal_meta.get("_zcm_threshold_mg"),
        signal_meta.get("_tat_threshold_mg"),
        signal_settings.get("threshold_mg"),
    )
    threshold_method = first_defined(
        mapping_details.get("threshold_method"),
        signal_meta.get("_threshold_method"),
        signal_settings.get("threshold_method"),
    )

    definitions = {
        "enmo": "calibrated unfiltered triaxial acceleration was converted to vector magnitude; 1 g was subtracted, negative values were truncated at zero, and values were averaged within each epoch",
        "mad": "calibrated unfiltered triaxial acceleration was converted to vector magnitude and mean amplitude deviation was calculated within each epoch",
        "pim": "calibrated unfiltered triaxial acceleration was converted to |vector magnitude - 1 g| and integrated within each epoch using the native sampling interval",
        "zcm": "calibrated unfiltered triaxial acceleration was converted to |vector magnitude - 1 g| and level crossings of the selected positive threshold were counted within each epoch",
        "tat": "calibrated unfiltered triaxial acceleration was converted to |vector magnitude - 1 g| and time above the selected positive threshold was accumulated within each epoch",
        "accelerometer": "the processed acceleration representation was generated at the native sampling rate and averaged within each epoch",
        "original": "the source/device epoch-level activity series was used as supplied",
    }
    source = str(mapping_details.get("source") or "")
    raw_generated = source in {"pygt3x_streaming_raw_axes", "direct_geneactiv_streaming_acc", "actipy_raw_axes"}
    definition = (
        definitions.get(mapping, definitions["original"])
        if raw_generated or mapping in {"accelerometer", "original"}
        else f"the supplied epoch-level {mapping.upper()} column was used directly; upstream raw-signal processing was not reconstructed by ActiLab"
    )
    custom = signal_settings.get("raw_signal") or {}
    if custom.get("enabled") and raw_generated:
        order = "filter each X/Y/Z axis before magnitude" if custom.get("filter_stage") == "axes" else "calculate magnitude before filtering"
        kind = custom.get("filter_type", "none")
        if kind == "none":
            filter_details = "without a digital filter"
        else:
            cutoffs = (
                f"{custom.get('low_cutoff_hz'):g}–{custom.get('high_cutoff_hz'):g} Hz" if kind == "bandpass"
                else f"{custom.get('low_cutoff_hz'):g} Hz" if kind == "highpass"
                else f"{custom.get('high_cutoff_hz'):g} Hz"
            )
            filter_details = f"using a causal, forward-only Butterworth {kind} filter (order {custom.get('filter_order')}, cutoff {cutoffs})"
        definition = (
            "calibrated raw X/Y/Z samples were processed with the user-selected custom pipeline: "
            f"{order}, {filter_details}, then {custom.get('normalization')} normalization "
            f"(reference gravity {custom.get('gravity_g')} g where applicable); "
            f"values were aggregated as {mapping.upper()} and exported in {mapping_details.get('units') or custom.get('output_unit')}. "
            "This custom signal may not match published validated metric input definitions"
        )
    method_parts = [f"Activity representation: {mapping_details.get('label') or mapping.upper()}; {definition}."]
    if raw_generated and mapping in {"zcm", "tat"} and threshold_mg is not None:
        method_label = "recording-level SD" if threshold_method == "adaptive" else "fixed"
        method_parts.append(f"The {mapping.upper()} threshold was {float(threshold_mg):.6g} mg ({method_label}).")
    if epoch_seconds is not None:
        method_parts.append(f"The analytical epoch was {float(epoch_seconds):g} s.")
    if (participant_join or {}).get("joined"):
        method_parts.append(
            "Source recordings were processed independently at their native sampling rates, reduced to the common analytical epoch, and then joined by timestamp; true gaps remained missing."
        )
    quality_settings = (data_quality or {}).get("settings") or {}
    min_hours = quality_settings.get("minimum_valid_hours_per_day") or quality_settings.get("minimumValidHoursPerDay")
    if min_hours is not None:
        method_parts.append(f"A valid day required at least {float(min_hours):g} analyzable hours after masks and non-wear handling.")

    return {
        "schema_version": "activity-processing-1.1",
        "custom_raw_signal_processing": custom if custom.get("enabled") and raw_generated else None,
        "activity_mapping": mapping_details,
        "signal_settings": signal_settings,
        "epoch_seconds": epoch_seconds,
        "threshold_method": threshold_method if raw_generated and mapping in {"zcm", "tat"} else None,
        "threshold_mg": threshold_mg if raw_generated and mapping in {"zcm", "tat"} else None,
        "joined_recordings": bool((participant_join or {}).get("joined")),
        "native_sampling_rates_hz": (participant_join or {}).get("sampling_harmonization", {}).get("native_sample_rates_hz", []),
        "methods_text": " ".join(method_parts),
        "reference": {
            "citation": "Maczák B, Vadai G, Dér A, Szendi I, Gingl Z. Detailed analysis and comparison of different activity metrics. PLOS ONE. 2021;16(12):e0261718.",
            "doi": "10.1371/journal.pone.0261718",
        },
    }


def _load_native_supported_file(
    file_path: str,
    activity_mapping: str = "auto",
    purpose: str = "activity",
    csv_mapping=None,
    csv_separator: str = ",",
    activity_signal_settings=None,
):
    """Load native recordings and mapped tabular files through one path."""
    if not isinstance(csv_separator, str) and hasattr(csv_separator, "default"):
        csv_separator = csv_separator.default
    csv_separator = str(csv_separator or ",")
    reader_type = infer_reader_type(file_path)

    if reader_type == "tabular":
        if (activity_signal_settings or {}).get("raw_signal", (activity_signal_settings or {}).get("rawSignal", {})).get("enabled"):
            raise ValueError("Custom raw acceleration filtering requires an original X/Y/Z recording (ActiGraph .gt3x, GENEActiv .bin, or Axivity .cwa), not an already-aggregated CSV or spreadsheet.")
        requested_mapping = normalize_activity_mapping(activity_mapping)
        mapping = _clean_csv_mapping(csv_mapping)
        require_activity = str(purpose or "activity").strip().lower() != "light"
        if not mapping.get("timestamp_col"):
            dataframe_header = read_tabular_file(file_path, sep=csv_separator or ",")
            mapping = detect_csv_mapping(dataframe_header)
        if all(mapping.get(field) for field in ("x_col", "y_col", "z_col")) and not mapping.get("activity_col"):
            from .tabular_xyz import load_xyz_as_baseraw
            frame = read_tabular_file(file_path, sep=csv_separator or ",")
            if "consumer_activity_proxy" in frame.columns:
                raise ValueError("Consumer wearable activity proxies cannot be remapped as raw acceleration.")
            raw = load_xyz_as_baseraw(
                frame, mapping, name=Path(file_path).name,
                epoch_seconds=int((activity_signal_settings or {}).get("epoch_seconds", 30)),
                activity_mapping=requested_mapping, signal_settings=activity_signal_settings,
            )
            raw.metadata = {**(getattr(raw, "metadata", None) or {}), "detected_mapping": mapping}
            from .nonwear import select_nonwear
            return select_nonwear(raw, activity_signal_settings, raw_mapping_metadata(raw)), "tabular_raw_xyz"
        if mapping.get("timestamp_col"):
            dataframe = load_custom_tabular(
                file_path=file_path,
                timestamp_col=mapping["timestamp_col"],
                time_col=mapping.get("time_col"),
                activity_col=mapping.get("activity_col"),
                light_col=mapping.get("light_col"),
                temperature_col=mapping.get("temperature_col"),
                nonwear_col=mapping.get("nonwear_col"),
                sep=csv_separator or ",",
                require_activity=require_activity,
            )
        else:
            dataframe, mapping = load_auto_tabular(
                file_path,
                sep=csv_separator or ",",
                require_activity=require_activity,
            )

        raw = build_baseraw_from_dataframe(
            dataframe,
            name=Path(file_path).name,
            uuid=f"mapped-{Path(file_path).stem}",
            require_activity=require_activity,
        )
        consumer_proxy = bool(getattr(raw, "_ui_consumer_activity_proxy", False))
        if consumer_proxy and requested_mapping not in {"auto", "original"}:
            raise ValueError("Consumer wearable activity classifications require Auto or Original. They are not raw XYZ or acceleration-derived metrics.")
        if consumer_proxy and (activity_signal_settings or {}).get("nonwear_method") in {"choi", "troiano"}:
            raise ValueError("Choi/Troiano non-wear detection is not valid for binary consumer activity classifications. Select None.")
        resolved_mapping = "original" if requested_mapping in {"auto", "original"} else requested_mapping
        mapping_details = mapping_metadata(
            requested_mapping,
            resolved_mapping,
            source="mapped_tabular_activity_column",
            activity_column=mapping.get("activity_col"),
            available_mappings=["auto", "original", "accelerometer", "mad", "enmo", "pim", "zcm", "tat"],
            note=(
                "The selected mapped activity column is treated as the requested activity basis; "
                "no raw-sample reconstruction is performed for generic tabular uploads."
            ),
        )
        if consumer_proxy:
            mapping_details.update({
                "source": "consumer_wearable_binary_proxy", "units": "binary_activity_classification",
                "label": "Consumer wearable binary activity proxy", "available_mappings": ["auto", "original"],
                "note": "Manufacturer-derived classification; not acceleration, device counts, or validated sleep input. Already binary: metric re-binarization is disabled.",
                "metric_binarization": False,
                "observed_rows": raw.metadata.get("consumer_observed_rows"),
                "inferred_rows": raw.metadata.get("consumer_inferred_rows"),
                "consumer_provenance": raw.metadata.get("consumer_provenance", {}),
            })
        raw.metadata = {
            **(getattr(raw, "metadata", None) or {}),
            "detected_mapping": mapping,
            "activity_mapping": mapping_details,
        }
        from .nonwear import select_nonwear
        raw = attach_mapping_metadata(raw, mapping_details)
        if str(purpose).lower() != "light": raw = select_nonwear(raw, activity_signal_settings, mapping_details)
        return raw, "tabular_mapped"

    raw = load_native_file(
        file_path,
        reader_type,
        activity_mapping=activity_mapping,
        purpose=purpose,
        activity_signal_settings=activity_signal_settings,
    )
    if str(purpose).lower() != "light":
        from .nonwear import select_nonwear
        raw = select_nonwear(raw, activity_signal_settings, raw_mapping_metadata(raw))
    return raw, reader_type


def _light_detection_payload(raw, reader_type: str) -> dict:
    channels_payload = get_basic_light_channels(raw)
    channels = channels_payload.get("channels") or []
    metadata = getattr(raw, "metadata", None) or {}
    gt3x_summary = metadata.get("gt3x_summary") if isinstance(metadata, dict) else None
    available = bool(channels)
    return {
        "inspected": True,
        "available": available,
        "status": "available" if available else "not_present",
        "message": (
            f"Embedded light data were found in {len(channels)} channel(s)."
            if available
            else NO_LIGHT_MEASUREMENTS_DETAIL
        ),
        "detected_input_type": reader_type,
        "channels": channels,
        "default_channel": channels_payload.get("default_channel"),
        "gt3x": (
            {
                "record_type": gt3x_summary.get("_gt3x_light_record_type"),
                "source_member": gt3x_summary.get("_gt3x_light_source_member"),
                "lux_records": gt3x_summary.get("_gt3x_lux_records"),
                "events_read": gt3x_summary.get("_gt3x_light_events_read"),
                "epoch_period_seconds": gt3x_summary.get("_gt3x_light_epoch_period_seconds"),
                "serial_number": gt3x_summary.get("serial_number"),
                "device": gt3x_summary.get("device"),
            }
            if isinstance(gt3x_summary, dict)
            else None
        ),
    }


@app.post("/api/accelerometer/convert-lite")
def convert_accelerometer_lite(
    file: UploadFile = File(...),
    epochPeriod: int = Form(30),
    javaHeapMb: Optional[int] = Form(DEFAULT_JAVA_HEAP_MB or 0),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
):
    """Diagnostic endpoint for raw .bin/.cwa/.gt3x files or uploaded timeSeries CSVs.

    This returns a compact summary rather than running the full pyActigraphy analysis.
    It is useful on low-memory Render instances to confirm that the conversion/loading path works.
    """
    tmp_path = None
    try:
        tmp_path = _write_upload_to_temp(file)
        requested_mapping = normalize_activity_mapping(activityMapping)
        signal_settings = _clean_activity_signal_settings(activitySignalSettings, requested_mapping)
        suffix = Path(file.filename or tmp_path).suffix.lower()

        if str(file.filename or tmp_path).lower().endswith((".bin", ".cwa", ".gt3x", ".bin.gz", ".cwa.gz")):
            raw, detected = _load_native_supported_file(tmp_path,activity_mapping=requested_mapping,activity_signal_settings={**signal_settings,"epoch_seconds":epochPeriod})
            payload = {"summary":raw_recording_summary(raw),"activity_mapping":raw_mapping_metadata(raw),"detected_input_type":detected}
            mode = "actipy_disk_backed"
        else:
            payload = summarize_uploaded_accelerometer_csv(tmp_path, epoch_period=epochPeriod, activity_mapping=requested_mapping)
            mode = "uploaded_accelerometer_timeseries_csv"

        return JSONResponse(
            content={
                "ok": True,
                "mode": mode,
                "actipy_max_file_mb": float(os.getenv("ACTILAB_ACTIPY_MAX_FILE_MB", "0")),
                **payload,
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"ok": False, "detail": str(e)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "detail": "Server error: {}".format(str(e))})
    finally:
        _cleanup_temp_paths([tmp_path])


@app.post("/api/tabular/columns")
def inspect_tabular_columns(
    file: UploadFile = File(...),
    csvSeparator: str = Form(","),
):
    """Inspect a CSV/text/spreadsheet upload for optional manual mapping."""
    tmp_path = None
    try:
        tmp_path = _write_upload_to_temp(file)
        reader_type = infer_reader_type(tmp_path)
        if reader_type not in {"tabular", "rpx", "tal", "mesa", "atr"}:
            raise ValueError(
                "Manual column mapping is intended for CSV, text, or spreadsheet uploads."
            )

        dataframe = read_tabular_file(tmp_path, sep=csvSeparator or ",")
        mapping = detect_csv_mapping(dataframe)
        guidance = tabular_guidance(dataframe)
        return _safe_json_response(
            status_code=200,
            content={
                "ok": True,
                "columns": [str(column) for column in dataframe.columns],
                "detected_mapping": mapping,
                "detected_input_type": reader_type,
                "source_encoding": (
                    dataframe.attrs.get("source_encoding")
                    or (detect_text_encoding(tmp_path) if Path(tmp_path).suffix.lower() in {".csv", ".txt", ".gz"} else None)
                ),
                "guidance": guidance,
            },
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"detail": f"Server error: {exc}"})
    finally:
        _cleanup_temp_paths([tmp_path])


@app.post("/api/preview/basic")
def preview_basic(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityChannel: str = Form("VM"),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    resampleFreq: str = Form("1min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
    supportFileSettings: str = Form("{}"),
):
    temp_paths: List[str] = []
    try:
        parsed_csv_mapping = _clean_csv_mapping(csvMapping)
        requested_mapping = normalize_activity_mapping(activityMapping)
        signal_settings = _clean_activity_signal_settings(activitySignalSettings, requested_mapping)
        _validate_joined_threshold_settings(
            1 + len(_upload_file_list(additionalFiles)), requested_mapping, signal_settings
        )

        tmp_path = _write_upload_to_temp(file)
        temp_paths.append(tmp_path)
        raw, reader_type = _load_native_supported_file(
            tmp_path,
            activity_mapping=requested_mapping,
            csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator,
            activity_signal_settings=signal_settings,
        )
        raw_items = [raw]
        source_names = [file.filename or Path(tmp_path).name]
        additional_reader_types = []
        for upload in _upload_file_list(additionalFiles):
            path = _write_upload_to_temp(upload)
            temp_paths.append(path)
            additional_raw, additional_reader = _load_native_supported_file(
                path,
                activity_mapping=requested_mapping,
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
                activity_signal_settings=signal_settings,
            )
            raw_items.append(additional_raw)
            source_names.append(upload.filename or Path(path).name)
            additional_reader_types.append(additional_reader)

        participant_join = {"joined": False, "source_files": source_names}
        if len(raw_items) > 1:
            if any(item != reader_type for item in additional_reader_types):
                raise ValueError("Joined participant preview requires all selected files to use the same detected input type.")
            raw, participant_join = _concatenate_raw_recordings(raw_items, source_names)

        support_paths = []
        for uploads in (maskingFiles, sleepDiaryFiles, startStopFiles):
            paths = []
            for upload in _upload_file_list(uploads):
                path = _write_upload_to_temp(upload)
                temp_paths.append(path)
                paths.append(path)
            support_paths.append(paths)
        support_summary = _apply_support_file_logic(raw, masking_paths=support_paths[0], diary_paths=support_paths[1], start_stop_paths=support_paths[2], support_settings=json.loads(supportFileSettings) if isinstance(supportFileSettings, str) else {}, source_filename=source_names[0] if len(source_names)==1 else None)
        mapping_details = raw_mapping_metadata(raw)
        preview = build_native_preview(
            raw=raw,
            activity_channel=activityChannel,
            resample_freq=resampleFreq,
        )

        return _safe_json_response(
            status_code=200,
            content={
                **preview,
                "support_summary": support_summary,
                "support_intervals": _plot_support_intervals(raw, json.loads(supportFileSettings) if isinstance(supportFileSettings, str) else supportFileSettings),
                "nonwear_detection": _preview_nonwear_details(raw),
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
                "activity_mapping": mapping_details,
                "participant_join": participant_join,
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error: {}".format(str(e))}
        )
    finally:
        _cleanup_temp_paths(temp_paths)


@app.post("/api/qc/initial")
def initial_data_qc(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
):
    """Inspect per-day coverage immediately after loading a recording.

    In joined-participant mode the selected files are timestamp-concatenated
    first, so Step 2 reports the same participant-level timeline that later
    preprocessing and analysis will use.
    """

    temp_paths: List[str] = []
    try:
        parsed_csv_mapping = _clean_csv_mapping(csvMapping)
        requested_mapping = normalize_activity_mapping(activityMapping)
        signal_settings = _clean_activity_signal_settings(activitySignalSettings, requested_mapping)
        _validate_joined_threshold_settings(
            1 + len(_upload_file_list(additionalFiles)), requested_mapping, signal_settings
        )

        tmp_path = _write_upload_to_temp(file)
        temp_paths.append(tmp_path)
        raw, reader_type = _load_native_supported_file(
            tmp_path,
            activity_mapping=requested_mapping,
            csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator,
            activity_signal_settings=signal_settings,
        )
        raw_items = [raw]
        source_names = [file.filename or Path(tmp_path).name]
        additional_reader_types = []
        for upload in _upload_file_list(additionalFiles):
            path = _write_upload_to_temp(upload)
            temp_paths.append(path)
            additional_raw, additional_reader = _load_native_supported_file(
                path,
                activity_mapping=requested_mapping,
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
                activity_signal_settings=signal_settings,
            )
            raw_items.append(additional_raw)
            source_names.append(upload.filename or Path(path).name)
            additional_reader_types.append(additional_reader)

        from .settings_compatibility import settings_compatibility_profile
        settings_compatibility = [settings_compatibility_profile(item, kind, _native_sample_rate_hz) for item, kind in zip(raw_items, [reader_type, *additional_reader_types])]
        participant_join = {"joined": False, "source_files": source_names}
        if len(raw_items) > 1:
            if any(item != reader_type for item in additional_reader_types):
                raise ValueError("Joined participant QC requires all selected files to use the same detected input type.")
            raw, participant_join = _concatenate_raw_recordings(raw_items, source_names)

        payload = inspect_initial_data_coverage(raw)
        return _safe_json_response(
            status_code=200,
            content={
                **payload,
                "detected_input_type": reader_type,
                "settings_compatibility": settings_compatibility,
                "native_reader_used": reader_type != "tabular_mapped",
                "activity_mapping": raw_mapping_metadata(raw),
                "participant_join": participant_join,
            },
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"detail": f"Server error: {exc}"})
    finally:
        _cleanup_temp_paths(temp_paths)


def _load_joined_light_uploads(
    file: UploadFile,
    additional_files: Optional[List[UploadFile]] = None,
    *,
    csv_mapping: Optional[Dict[str, Any]] = None,
    csv_separator: str = ",",
):
    """Load one or more light-capable files and join them by timestamp."""
    temp_paths: List[str] = []
    try:
        uploads = [file, *(_upload_file_list(additional_files))]
        for upload in uploads:
            _validate_light_upload_format(upload)

        raw_items = []
        source_names = []
        reader_types = []
        for upload in uploads:
            path = _write_upload_to_temp(upload)
            temp_paths.append(path)
            raw, reader_type = _load_native_supported_file(
                path,
                purpose="light",
                csv_mapping=csv_mapping or {},
                csv_separator=csv_separator,
            )
            raw_items.append(raw)
            source_names.append(upload.filename or Path(path).name)
            reader_types.append(reader_type)

        reader_type = reader_types[0]
        if any(item != reader_type for item in reader_types[1:]):
            raise ValueError("Joined participant light processing requires all selected files to use the same detected input type.")

        participant_join = {"joined": False, "source_files": source_names}
        raw = raw_items[0]
        if len(raw_items) > 1:
            raw, participant_join = _concatenate_raw_recordings(raw_items, source_names)
        return raw, reader_type, participant_join, temp_paths
    except Exception:
        _cleanup_temp_paths(temp_paths)
        raise


@app.post("/api/light/preview")
def preview_light(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    resampleFreq: str = Form("1min"),
    rgbResampleFreq: str = Form("5min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
):
    temp_paths: List[str] = []
    try:
        _validate_light_upload_format(file)
        for upload in _upload_file_list(additionalFiles):
            _validate_light_upload_format(upload)
        parsed_csv_mapping = _clean_csv_mapping(csvMapping)

        tmp_path = _write_upload_to_temp(file)
        temp_paths.append(tmp_path)
        raw, reader_type = _load_native_supported_file(
            tmp_path,
            purpose="light",
            csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator,
        )
        raw_items = [raw]
        source_names = [file.filename or Path(tmp_path).name]
        additional_reader_types = []
        for upload in _upload_file_list(additionalFiles):
            path = _write_upload_to_temp(upload)
            temp_paths.append(path)
            additional_raw, additional_reader = _load_native_supported_file(
                path,
                purpose="light",
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
            )
            raw_items.append(additional_raw)
            source_names.append(upload.filename or Path(path).name)
            additional_reader_types.append(additional_reader)

        participant_join = {"joined": False, "source_files": source_names}
        if len(raw_items) > 1:
            if any(item != reader_type for item in additional_reader_types):
                raise ValueError("Joined participant light preview requires all selected files to use the same detected input type.")
            raw, participant_join = _concatenate_raw_recordings(raw_items, source_names)

        preview = build_light_preview(raw=raw, resample_freq=resampleFreq)
        detection = _light_detection_payload(raw, reader_type)

        if not preview.get("light_preview_available"):
            return _safe_json_response(
                status_code=200,
                content={
                    **preview,
                    "channels": [],
                    "default_channel": None,
                    "rgb_preview": [],
                    "rgb_summary": {},
                    "rgb_resample_freq": rgbResampleFreq,
                    "light_detection": detection,
                    "message": detection["message"],
                    "skipped": True,
                    "detected_input_type": reader_type,
                    "native_reader_used": reader_type != "tabular_mapped",
                    "participant_join": participant_join,
                },
            )

        channels_payload = get_basic_light_channels(raw)
        rgb_payload = build_light_rgb_preview(raw=raw, resample_freq=rgbResampleFreq)
        return _safe_json_response(
            status_code=200,
            content={
                **preview,
                **channels_payload,
                "rgb_preview": rgb_payload.get("rgb_preview", []),
                "rgb_summary": rgb_payload.get("rgb_summary", {}),
                "rgb_resample_freq": rgbResampleFreq,
                "light_detection": detection,
                "message": detection["message"],
                "skipped": False,
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
                "participant_join": participant_join,
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error: {}".format(str(e))}
        )
    finally:
        _cleanup_temp_paths(temp_paths)


@app.post("/api/light/rgb-preview")
def preview_light_rgb(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    resampleFreq: str = Form("5min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
):
    temp_paths: List[str] = []
    try:
        parsed_csv_mapping = _clean_csv_mapping(csvMapping)
        raw, reader_type, participant_join, temp_paths = _load_joined_light_uploads(
            file,
            additionalFiles,
            csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator,
        )

        payload = build_light_rgb_preview(raw=raw, resample_freq=resampleFreq)
        detection = _light_detection_payload(raw, reader_type)

        return _safe_json_response(
            status_code=200,
            content={
                **payload,
                "light_detection": detection,
                "message": detection["message"],
                "skipped": not detection["available"],
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
                "participant_join": participant_join,
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error: {}".format(str(e))}
        )
    finally:
        _cleanup_temp_paths(temp_paths)


@app.post("/api/light/channels")
def light_channels(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
):
    temp_paths: List[str] = []
    try:
        parsed_csv_mapping = _clean_csv_mapping(csvMapping)
        raw, reader_type, participant_join, temp_paths = _load_joined_light_uploads(
            file,
            additionalFiles,
            csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator,
        )

        payload = get_basic_light_channels(raw)
        detection = _light_detection_payload(raw, reader_type)

        return _safe_json_response(
            status_code=200,
            content={
                **payload,
                "light_detection": detection,
                "message": detection["message"],
                "skipped": not detection["available"],
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
                "participant_join": participant_join,
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error: {}".format(str(e))}
        )
    finally:
        _cleanup_temp_paths(temp_paths)


@app.post("/api/light/analyze")
def analyze_light(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    metricId: str = Form(...),
    channel: Optional[str] = Form(None),
    thresholdLux: Optional[str] = Form(None),
    startTime: Optional[str] = Form(None),
    stopTime: Optional[str] = Form(None),
    bins: str = Form("24h"),
    agg: str = Form("mean"),
    aggFuncs: str = Form(""),
    outputFormat: str = Form("minute"),
    lmxLength: str = Form("5h"),
    lowest: str = Form("true"),
    binarize: str = Form("false"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
):
    session = DiagnosticSession("/api/light/analyze", source_file_name=file.filename).activate()
    temp_paths = []
    status_code = 200
    response_content = {}
    final_status = "completed"
    caught_exception = None

    try:
        _validate_light_upload_format(file)
        for additional_upload in _upload_file_list(additionalFiles):
            _validate_light_upload_format(additional_upload)
        with session.stage("request.parse_light_metric", category="request"):
            parsed_csv_mapping = _clean_csv_mapping(csvMapping)
            agg_funcs = [x.strip() for x in aggFuncs.split(",") if x.strip()] if aggFuncs else None
            update_current_stage(
                metric_id=metricId,
                channel=channel or None,
                threshold_lux=thresholdLux,
                start_time=startTime,
                stop_time=stopTime,
                bins=bins,
                aggregation=agg,
                aggregation_functions=agg_funcs,
                output_format=outputFormat,
                lmx_length=lmxLength,
                lowest=str(lowest).lower() == "true",
                binarize=str(binarize).lower() == "true",
            )

        with session.stage("upload.primary_file", category="upload"):
            raw, reader_type, participant_join, joined_temp_paths = _load_joined_light_uploads(
                file,
                additionalFiles,
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
            )
            temp_paths.extend(joined_temp_paths)
            primary_path = joined_temp_paths[0] if joined_temp_paths else None
            if primary_path:
                session.input_file = uploaded_file_summary(primary_path, file.filename, file.content_type)
            update_current_stage(
                **(session.input_file or {}),
                participant_file_count=1 + len(_upload_file_list(additionalFiles)),
                participant_join=participant_join,
            )

        with session.stage("input.detect_reader", category="reader"):
            update_current_stage(detected_input_type=reader_type)

        with session.stage("input.load_recording", category="reader", details={"detected_input_type": reader_type}):
            update_current_stage(raw_class=type(raw).__name__, raw_module=type(raw).__module__, participant_join=participant_join)

        with session.stage("input.inspect_recording", category="data_validation"):
            session.recording = raw_recording_summary(raw)
            update_current_stage(**session.recording)
            if not session.recording.get("light", {}).get("available"):
                detection = _light_detection_payload(raw, reader_type)
                response_content = {
                    "metric_id": metricId,
                    "result": None,
                    "skipped": True,
                    "light_available": False,
                    "light_detection": detection,
                    "message": detection["message"],
                    "detected_input_type": reader_type,
                    "native_reader_used": reader_type != "tabular_mapped",
                    "participant_join": participant_join,
                }
                final_status = "completed_with_warnings"
                mark_current_stage("warning")

        if session.recording.get("light", {}).get("available"):
            with session.stage(
                f"metric.light.{metricId}",
                category="light_metric",
                details={"metric_id": metricId, "channel": channel or None},
            ):
                payload = run_basic_pylight_analysis(
                    raw=raw,
                    metric_id=metricId,
                    channel=channel or None,
                    threshold_lux=thresholdLux,
                    start_time=startTime,
                    stop_time=stopTime,
                    bins=bins,
                    agg=agg,
                    agg_funcs=agg_funcs,
                    oformat=outputFormat,
                    lmx_length=lmxLength,
                    lowest=str(lowest).lower() == "true",
                    binarize=str(binarize).lower() == "true",
                )
                update_current_stage(result_kind=(payload.get("result") or {}).get("kind"), channel_used=payload.get("channel"))

            response_content = {
                **payload,
                "skipped": False,
                "light_available": True,
                "light_detection": _light_detection_payload(raw, reader_type),
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
                "participant_join": participant_join,
            }

    except ValueError as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 400
        response_content = {"detail": str(exc)}
    except Exception as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 500
        response_content = {"detail": "Server error: {}".format(str(exc))}
    finally:
        try:
            with session.stage("request.cleanup_temp_files", category="cleanup"):
                cleanup_summary = _cleanup_temp_paths(temp_paths)
                update_current_stage(**cleanup_summary)
                if cleanup_summary.get("errors"):
                    mark_current_stage("warning")
        except Exception:
            pass
        session.finish(final_status, caught_exception)
        diagnostics_payload = session.payload()
        response_content["diagnostics"] = diagnostics_payload
        _persist_diagnostics(diagnostics_payload)
        session.deactivate()

    return _safe_json_response(status_code=status_code, content=response_content)


@app.post("/api/light/analyze-batch")
def analyze_light_batch(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    metricIds: str = Form("[]"),
    channel: Optional[str] = Form(None),
    thresholdLux: Optional[str] = Form(None),
    startTime: Optional[str] = Form(None),
    stopTime: Optional[str] = Form(None),
    bins: str = Form("24h"),
    agg: str = Form("mean"),
    aggFuncs: str = Form(""),
    outputFormat: str = Form("minute"),
    lmxLength: str = Form("5h"),
    lowest: str = Form("true"),
    binarize: str = Form("false"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    requestId: Optional[str] = Form(None),
):
    """Inspect once and run all selected light metrics on one loaded recording."""
    session = DiagnosticSession(
        "/api/light/analyze-batch",
        source_file_name=file.filename,
        request_id=requestId,
    ).activate()
    temp_paths = []
    status_code = 200
    response_content = {}
    final_status = "completed"
    caught_exception = None

    try:
        with session.stage("request.parse_light_metrics", category="request"):
            parsed_csv_mapping = _clean_csv_mapping(csvMapping)
            try:
                parsed_metric_ids = json.loads(metricIds or "[]")
            except Exception as exc:
                raise ValueError("metricIds must be a JSON array of light metric identifiers.") from exc
            if not isinstance(parsed_metric_ids, list):
                raise ValueError("metricIds must be a JSON array of light metric identifiers.")
            selected_metric_ids = list(
                dict.fromkeys(str(item).strip() for item in parsed_metric_ids if str(item).strip())
            )
            if not selected_metric_ids:
                raise ValueError("Select at least one light metric.")
            agg_funcs = [item.strip() for item in aggFuncs.split(",") if item.strip()] or None
            session.set_expected_stage_total(4 + len(selected_metric_ids))
            update_current_stage(metric_ids=selected_metric_ids)

        additional_paths = []
        with session.stage("upload.primary_file", category="upload"):
            tmp_path = _write_upload_to_temp(file)
            temp_paths.append(tmp_path)
            session.input_file = uploaded_file_summary(tmp_path, file.filename, file.content_type)
            for upload in _upload_file_list(additionalFiles):
                path = _write_upload_to_temp(upload)
                temp_paths.append(path)
                additional_paths.append((path, upload))
            update_current_stage(
                **session.input_file,
                participant_file_count=1 + len(additional_paths),
                participant_files=[file.filename, *[upload.filename for _, upload in additional_paths]],
            )

        with session.stage("input.detect_reader", category="reader"):
            reader_type = infer_reader_type(tmp_path)
            additional_reader_types = [infer_reader_type(path) for path, _ in additional_paths]
            if any(item != reader_type for item in additional_reader_types):
                raise ValueError("Joined participant light analysis requires all selected files to use the same detected input type.")
            update_current_stage(detected_input_type=reader_type)

        with session.stage(
            "input.inspect_light",
            category="reader",
            details={"detected_input_type": reader_type},
        ):
            raw, reader_type = _load_native_supported_file(
                tmp_path,
                purpose="light",
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
            )
            raw_items = [raw]
            source_names = [file.filename or Path(tmp_path).name]
            for path, upload in additional_paths:
                additional_raw, _ = _load_native_supported_file(
                    path,
                    purpose="light",
                    csv_mapping=parsed_csv_mapping,
                    csv_separator=csvSeparator,
                )
                raw_items.append(additional_raw)
                source_names.append(upload.filename or Path(path).name)
            participant_join = {"joined": False, "source_files": source_names}
            if len(raw_items) > 1:
                raw, participant_join = _concatenate_raw_recordings(raw_items, source_names)

            session.recording = raw_recording_summary(raw)
            detection = _light_detection_payload(raw, reader_type)
            update_current_stage(
                raw_class=type(raw).__name__,
                light_available=detection["available"],
                light_channels=detection["channels"],
                participant_join=participant_join,
            )
            if not detection["available"]:
                mark_current_stage("warning")

        results = {}
        metric_diagnostics = {}
        metric_errors = []

        if detection["available"]:
            for metric_id in selected_metric_ids:
                try:
                    with session.stage(
                        f"metric.light.{metric_id}",
                        category="light_metric",
                        details={"metric_id": metric_id, "channel": channel or None},
                    ):
                        payload = run_basic_pylight_analysis(
                            raw=raw,
                            metric_id=metric_id,
                            channel=channel or None,
                            threshold_lux=thresholdLux,
                            start_time=startTime,
                            stop_time=stopTime,
                            bins=bins,
                            agg=agg,
                            agg_funcs=agg_funcs,
                            oformat=outputFormat,
                            lmx_length=lmxLength,
                            lowest=str(lowest).lower() == "true",
                            binarize=str(binarize).lower() == "true",
                        )
                        results[metric_id] = payload
                        metric_diagnostics[metric_id] = {
                            "status": "completed",
                            "metric_id": metric_id,
                            "channel": payload.get("channel"),
                        }
                        update_current_stage(
                            result_kind=(payload.get("result") or {}).get("kind"),
                            channel_used=payload.get("channel"),
                        )
                except Exception as exc:
                    metric_errors.append(f"{metric_id}: {exc}")
                    metric_diagnostics[metric_id] = {
                        "status": "failed",
                        "metric_id": metric_id,
                        "message": str(exc),
                    }
                    final_status = "completed_with_warnings"
        else:
            final_status = "completed_with_warnings"
            metric_diagnostics = {
                metric_id: {
                    "status": "skipped",
                    "metric_id": metric_id,
                    "message": detection["message"],
                }
                for metric_id in selected_metric_ids
            }

        response_content = {
            "results": results,
            "metric_diagnostics": metric_diagnostics,
            "metric_errors": metric_errors,
            "light_available": detection["available"],
            "light_detection": detection,
            "skipped": not detection["available"],
            "message": (
                detection["message"]
                if not detection["available"]
                else (
                    "Some light metrics could not be calculated."
                    if metric_errors
                    else "Selected light metrics completed."
                )
            ),
            "detected_input_type": reader_type,
            "native_reader_used": reader_type != "tabular_mapped",
            "participant_join": participant_join,
        }

    except ValueError as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 400
        response_content = {"detail": str(exc)}
    except Exception as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 500
        response_content = {"detail": f"Server error: {exc}"}
    finally:
        try:
            with session.stage("request.cleanup_temp_files", category="cleanup"):
                cleanup_summary = _cleanup_temp_paths(temp_paths)
                update_current_stage(**cleanup_summary)
                if cleanup_summary.get("errors"):
                    mark_current_stage("warning")
        except Exception:
            pass
        session.finish(final_status, caught_exception)
        diagnostics_payload = session.payload()
        response_content["diagnostics"] = diagnostics_payload
        _persist_diagnostics(diagnostics_payload)
        session.deactivate()

    return _safe_json_response(status_code=status_code, content=response_content)


@app.post("/api/light/manipulate")
def manipulate_light(
    file: UploadFile = File(...),
    channels: str = Form(""),
    truncateStart: Optional[str] = Form(None),
    truncateStop: Optional[str] = Form(None),
    dailyStartTime: Optional[str] = Form(None),
    dailyStopTime: Optional[str] = Form(None),
    resampleFreq: Optional[str] = Form(""),
    binarize: str = Form("false"),
    thresholdLux: Optional[str] = Form(None),
    filterMethod: str = Form("none"),
    filterWindow: str = Form("15min"),
):
    tmp_path = None
    try:
        _validate_light_upload_format(file)
        tmp_path = _write_upload_to_temp(file)
        raw, reader_type = _load_native_supported_file(tmp_path, purpose="light")

        selected_channels = [x.strip() for x in channels.split(",") if x.strip()] if channels else None

        payload = manipulate_light_data(
            raw=raw,
            channels=selected_channels,
            truncate_start=truncateStart or None,
            truncate_stop=truncateStop or None,
            daily_start_time=dailyStartTime or None,
            daily_stop_time=dailyStopTime or None,
            resample_freq=resampleFreq or None,
            binarize=str(binarize).lower() == "true",
            threshold_lux=thresholdLux,
            filter_method=filterMethod or "none",
            filter_window=filterWindow or "15min",
        )

        return JSONResponse(
            content={
                **payload,
                "detected_input_type": reader_type,
                "native_reader_used": reader_type != "tabular_mapped",
            }
        )

    except ValueError as e:
        return JSONResponse(status_code=400, content={"detail": str(e)})
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error: {}".format(str(e))}
        )
    finally:
        _cleanup_temp_paths([tmp_path])



def _read_support_table(file_path: str):
    try:
        if file_path.lower().endswith((".xls", ".xlsx")):
            import pandas as pd
            return pd.read_excel(file_path)
        import pandas as pd
        return pd.read_csv(file_path)
    except Exception:
        try:
            import pandas as pd
            return pd.read_csv(file_path, sep=None, engine="python")
        except Exception:
            return None


def _find_column(df, candidates):
    if df is None:
        return None
    lookup = {str(c).strip().lower(): c for c in df.columns}
    for candidate in candidates:
        if candidate.lower() in lookup:
            return lookup[candidate.lower()]
    return None


FILE_ID_COLUMNS = [
    "file_id", "fileid", "file", "filename", "file_name", "source_file",
    "recording", "recording_id", "subject_file", "actigraphy_file",
]


def _file_key_parts(value):
    if value is None:
        return set()
    text = str(value).strip().lower()
    if not text:
        return set()

    candidates = {text}
    simplified = re.sub(r"^joined\s+participant\s*[:(]?\s*", "", text).rstrip(")").strip()
    if simplified:
        candidates.add(simplified)
    for token in re.split(r"\s*(?:\+|\||;|,)\s*", simplified or text):
        token = token.strip(" ()[]{}\t\r\n")
        if token:
            candidates.add(token)

    parts = set()
    for candidate in candidates:
        parts.add(candidate)
        try:
            path = Path(candidate)
            parts.add(path.name)
            parts.add(path.stem)
        except Exception:
            pass
    return {part for part in parts if part}


def _matches_source_file(value, source_filename=None):
    if value is None or str(value).strip() == "":
        return True
    text = str(value).strip().lower()
    if text in {"all", "__all__", "global", "*"}:
        return True
    if not source_filename:
        return True
    return bool(_file_key_parts(value).intersection(_file_key_parts(source_filename)))


def _interval_applies_to_source(interval, source_filename=None):
    if not source_filename:
        return True
    file_id = (
        interval.get("fileId")
        or interval.get("file_id")
        or interval.get("fileName")
        or interval.get("filename")
        or interval.get("source_file")
    )
    return _matches_source_file(file_id, source_filename)


def _filter_table_for_source_file(df, source_filename=None):
    if df is None or not source_filename:
        return df, False
    file_col = _find_column(df, FILE_ID_COLUMNS)
    if not file_col:
        return df, False
    mask = df[file_col].apply(lambda value: _matches_source_file(value, source_filename))
    return df.loc[mask].copy(), True


def _normalize_start_stop_pair(start, stop):
    import pandas as pd

    start_ts = pd.to_datetime(start)
    stop_ts = pd.to_datetime(stop)
    if pd.isna(start_ts) or pd.isna(stop_ts):
        return None, None
    if stop_ts <= start_ts:
        # Supports midnight-crossing rows where users enter 23:00 -> 02:00
        # with the same calendar date, or diary exports with time-only values.
        stop_ts = stop_ts + pd.Timedelta(days=1)
    return start_ts, stop_ts


def _extract_sleep_windows_from_table(df, source_filename=None, all_states=False):
    import pandas as pd

    windows = []
    if df is None or len(df) == 0:
        return windows
    df, _had_file_filter = _filter_table_for_source_file(df, source_filename)
    if df is None or len(df) == 0:
        return windows

    state_col = _find_column(df, [
        "state", "type", "status", "event", "label", "period", "category", "sleep_state"
    ])
    start_col = _find_column(df, [
        "start", "start_time", "startTime", "onset", "begin", "from", "bedtime",
        "bed_time", "lights_off", "sleep_start", "Start_time"
    ])
    stop_col = _find_column(df, [
        "stop", "end", "end_time", "stopTime", "offset", "to", "wake_time",
        "wake", "rise_time", "get_up_time", "Stop_time"
    ])

    if not start_col or not stop_col:
        return windows

    night_like_terms = ("night", "sleep", "bed", "in_bed", "in bed", "main")
    excluded_terms = ("nap", "nowear", "no wear", "nonwear", "active")

    for _, row in df.iterrows():
        raw_state = str(row[state_col]).strip() if state_col else "NIGHT"
        state = raw_state.lower()
        if state_col and not all_states:
            if any(term in state for term in excluded_terms):
                continue
            if not any(term in state for term in night_like_terms):
                continue
        try:
            start, stop = _normalize_start_stop_pair(row[start_col], row[stop_col])
            if start is None or stop is None or stop <= start:
                continue
            windows.append({
                "start": start.isoformat(),
                "stop": stop.isoformat(),
                "state": raw_state or "NIGHT",
                "source": "sleep_diary",
            })
        except Exception:
            continue
    return windows


def _read_sleep_diary_table(file_path: str, source_filename=None):
    # pyActigraphy sleep diaries often include a small preamble before the table;
    # try normal parsing first, then retry with skipped header rows.
    df = _read_support_table(file_path)
    if df is not None and _extract_sleep_windows_from_table(df, source_filename=source_filename, all_states=True):
        return df

    try:
        import pandas as pd
        for skiprows in range(1, 6):
            try:
                candidate = pd.read_csv(file_path, skiprows=skiprows)
                if _extract_sleep_windows_from_table(candidate, source_filename=source_filename, all_states=True):
                    return candidate
            except Exception:
                try:
                    candidate = pd.read_csv(file_path, sep=None, engine="python", skiprows=skiprows)
                    if _extract_sleep_windows_from_table(candidate, source_filename=source_filename, all_states=True):
                        return candidate
                except Exception:
                    pass
    except Exception:
        pass

    return df

def _apply_support_file_logic(raw, masking_paths=None, diary_paths=None, start_stop_paths=None, support_settings=None, source_filename=None):
    import pandas as pd

    support_settings = support_settings or {}
    start_stop_settings = support_settings.get("startStop", {}) or {}
    masking_settings = support_settings.get("masking", {}) or {}
    diary_settings = support_settings.get("sleepDiary", {}) or {}

    summary = {
        "masking_files_received": len(masking_paths or []),
        "sleep_diary_files_received": len(diary_paths or []),
        "start_stop_files_received": len(start_stop_paths or []),
        "manual_start_stop_intervals_received": len(start_stop_settings.get("manualIntervals", []) or []),
        "manual_mask_intervals_received": len(masking_settings.get("manualIntervals", []) or []),
        "manual_sleep_diary_windows_received": len(diary_settings.get("manualIntervals", []) or []),
        "mask_intervals_applied": 0,
        "sleep_diary_rows_loaded": 0,
        "sleep_windows_loaded": 0,
        "start_stop_applied": False,
        "source_file": source_filename,
        "notes": [],
    }

    def apply_interval(start, stop, source):
        if start is None or stop is None:
            return
        try:
            start_ts, stop_ts = _normalize_start_stop_pair(start, stop)
            if start_ts is None or stop_ts is None or stop_ts <= start_ts:
                summary["notes"].append(f"{source}: skipped invalid or empty interval.")
                return
            intervals = list(getattr(raw, "_ui_mask_intervals", None) or [])
            intervals.append({"start": start_ts.isoformat(), "stop": stop_ts.isoformat(), "source": source})
            raw._ui_mask_intervals = intervals
            summary["mask_intervals_applied"] += 1
        except Exception as exc:
            summary["notes"].append(f"{source}: could not apply interval ({exc}).")

    def apply_start_stop_window(start, stop, source="start/stop"):
        try:
            start, stop = _normalize_start_stop_pair(start, stop)
            if start is None or stop is None or stop <= start:
                summary["notes"].append(f"{source}: skipped invalid start/stop interval.")
                return
            intervals = list(getattr(raw, "_ui_start_stop_intervals", None) or [])
            intervals.append({"start": start.isoformat(), "stop": stop.isoformat(), "source": source})
            raw._ui_start_stop_intervals = intervals
            starts = [pd.to_datetime(item["start"]) for item in intervals]
            stops = [pd.to_datetime(item["stop"]) for item in intervals]
            raw._ui_analysis_start = min(starts).isoformat()
            raw._ui_analysis_stop = max(stops).isoformat()
            summary["start_stop_applied"] = True
            summary["start_stop_intervals_applied"] = len(intervals)
            summary["notes"].append(f"{source}: applied recording interval before masking and sleep scoring.")
        except Exception as exc:
            summary["notes"].append(f"{source}: data truncation failed ({exc}).")

    # 1) Apply start/stop first, because pyActigraphy's SST-log use case is to remove
    #    leading/trailing periods when the device was not yet worn or no longer worn.
    if start_stop_settings.get("apply", True):
        for interval in start_stop_settings.get("manualIntervals", []) or []:
            if not _interval_applies_to_source(interval, source_filename):
                continue
            apply_start_stop_window(interval.get("start"), interval.get("stop"), f"manual start/stop{f' for {source_filename}' if source_filename else ''}")

    for path in (start_stop_paths or []) if start_stop_settings.get("apply", True) else []:
        df = _read_support_table(path)
        start_col = _find_column(df, ["start", "start_time", "startTime", "onset", "begin", "Start_time"])
        stop_col = _find_column(df, ["stop", "end", "end_time", "stopTime", "offset", "Stop_time"])
        if df is not None and len(df) > 0 and start_col and stop_col:
            filtered_df, had_file_filter = _filter_table_for_source_file(df, source_filename)
            if filtered_df is None or len(filtered_df) == 0:
                if had_file_filter:
                    summary["notes"].append(f"Start/stop file had file IDs, but no rows matched {source_filename}.")
                continue
            for _, row in filtered_df.iterrows():
                apply_start_stop_window(row[start_col], row[stop_col], "start/stop file")
        else:
            summary["notes"].append("Start/stop file received, but start/stop columns were not recognized.")

    # 2) Apply masks after truncation.
    if masking_settings.get("apply", True):
        for interval in masking_settings.get("manualIntervals", []) or []:
            if not _interval_applies_to_source(interval, source_filename):
                continue
            apply_interval(interval.get("start"), interval.get("stop"), f"manual masking{f' for {source_filename}' if source_filename else ''}")

    for path in (masking_paths or []) if masking_settings.get("apply", True) else []:
        df = _read_support_table(path)
        start_col = _find_column(df, ["start", "start_time", "startTime", "onset", "begin", "Start_time"])
        stop_col = _find_column(df, ["stop", "end", "end_time", "stopTime", "offset", "Stop_time"])
        if df is not None and start_col and stop_col:
            filtered_df, had_file_filter = _filter_table_for_source_file(df, source_filename)
            if filtered_df is None or len(filtered_df) == 0:
                if had_file_filter:
                    summary["notes"].append(f"Masking file had file IDs, but no rows matched {source_filename}.")
                continue
            for _, row in filtered_df.iterrows():
                apply_interval(row[start_col], row[stop_col], "masking")
        else:
            summary["notes"].append("Masking file received, but start/stop columns were not recognized.")

    # 3) Load diary metadata last so downstream sleep summaries can use the cleaned/truncated signal.
    sleep_windows = []
    diary_intervals = []
    if diary_settings.get("apply", True):
        for interval in diary_settings.get("manualIntervals", []) or []:
            if not _interval_applies_to_source(interval, source_filename):
                continue
            try:
                start, stop = _normalize_start_stop_pair(interval.get("start"), interval.get("stop"))
                if start is None or stop is None or stop <= start:
                    continue
                state = str(interval.get("state") or "NIGHT")
                diary_intervals.append({"start": start.isoformat(), "stop": stop.isoformat(), "state": state, "source": "manual_sleep_diary"})
                if any(term in state.lower() for term in ("night", "sleep", "bed", "main")) and not any(term in state.lower() for term in ("nap", "nowear", "no wear", "nonwear", "active")):
                    sleep_windows.append({
                        "start": start.isoformat(),
                        "stop": stop.isoformat(),
                        "state": state,
                        "source": "manual_sleep_diary",
                    })
                    summary["sleep_windows_loaded"] += 1
            except Exception as exc:
                summary["notes"].append(f"manual sleep diary: could not parse interval ({exc}).")

    for path in (diary_paths or []) if diary_settings.get("apply", True) else []:
        df = _read_sleep_diary_table(path, source_filename=source_filename)
        if df is not None:
            summary["sleep_diary_rows_loaded"] += int(len(df))
            diary_intervals.extend(_extract_sleep_windows_from_table(df, source_filename=source_filename, all_states=True))
            windows = _extract_sleep_windows_from_table(df, source_filename=source_filename)
            sleep_windows.extend(windows)
            summary["sleep_windows_loaded"] += int(len(windows))
            if windows:
                summary["notes"].append(f"Loaded {len(windows)} sleep diary NIGHT/sleep window(s) for WASO and sleep efficiency.")
            else:
                summary["notes"].append("Sleep diary parsed, but no NIGHT/sleep windows were recognized.")
            if hasattr(raw, "read_sleep_diary"):
                try:
                    raw.read_sleep_diary(path)
                    summary["notes"].append("Sleep diary also loaded with raw.read_sleep_diary.")
                except Exception as exc:
                    summary["notes"].append(f"Sleep diary parsed but raw.read_sleep_diary failed ({exc}).")
            else:
                summary["notes"].append("Sleep diary parsed; this raw object does not expose read_sleep_diary.")
        else:
            summary["notes"].append("Sleep diary file received but could not be parsed.")

    # Store parsed windows on the raw object so analysis.py can calculate TST, WASO,
    # and sleep efficiency consistently across all scoring algorithms.
    try:
        raw._ui_sleep_windows = sleep_windows
        raw._ui_diary_intervals = diary_intervals
    except Exception:
        pass

    if ("waso" in str(sleep_windows).lower() or "sleep_efficiency" in str(sleep_windows).lower()) and not sleep_windows:
        summary["notes"].append("WASO and sleep efficiency require a diary-defined in-bed/sleep window.")

    return summary



def _preview_nonwear_details(raw):
    from .data_quality import _nonwear_details, _detected_wear_mask, _numeric_activity_series
    index = _numeric_activity_series(raw).index
    return _nonwear_details(raw, _detected_wear_mask(raw, index) is not None)


def _plot_support_intervals(raw, settings=None):
    from .plot_annotations import plot_support_intervals
    if isinstance(settings, str): settings = _json_or_empty(settings)
    return plot_support_intervals(raw, settings)


def _estimate_analysis_stage_total(metric_requests, family_requests, analysis_scope):
    """Estimate the stages visible in structured diagnostics.

    A full-file run with all ten rest/activity metrics and all four sleep
    metrics has 26 stages: ten request/pipeline stages, ten metric stages,
    two sleep setup stages, and four sleep-metric stages. Selected-interval
    runs can add more metric stages; DiagnosticSession grows the total if
    additional stages are encountered.
    """
    rest_ids = {"ra", "is", "iv", "ism", "ivm", "isp", "ivp", "rap", "kra", "kar"}
    sleep_ids = {"sri", "tst", "waso", "sleep_efficiency"}
    selected = [item.get("id") for item in (metric_requests or []) if item.get("id")]
    if analysis_scope == "family" and not selected:
        family_map = {
            "amplitude": ["ra", "rap"],
            "rhythm": ["is", "iv", "ism", "ivm", "isp", "ivp"],
            "sleep": ["sri", "tst", "waso", "sleep_efficiency"],
            "fragmentation": ["kra", "kar"],
        }
        for family in family_requests or []:
            selected.extend(family_map.get(family.get("id"), []))
    selected = list(dict.fromkeys(selected))
    rest_count = sum(metric_id in rest_ids for metric_id in selected)
    sleep_count = sum(metric_id in sleep_ids for metric_id in selected)
    base_pipeline_stages = 10
    sleep_setup_stages = 2 if sleep_count else 0
    return base_pipeline_stages + rest_count + sleep_setup_stages + sleep_count

def _activity_series_for_concatenation(raw: Any) -> pd.Series:
    data = None
    try:
        data = getattr(raw, "raw_data", None)
    except Exception:
        data = None
    if data is None:
        data = getattr(raw, "data", None)
    if isinstance(data, pd.DataFrame):
        numeric = data.select_dtypes(include="number")
        if numeric.shape[1] == 0:
            raise ValueError("A selected file does not expose a numeric activity series.")
        preferred = next((c for c in ["VM", "vm", "activity", "Activity", "data", "counts", "acc", "ACC_mg", "ENMO_mg", "MAD_mg", "PIM_mg_s", "ZCM_crossings", "TAT_seconds"] if c in numeric.columns), numeric.columns[0])
        data = numeric[preferred]
    if not isinstance(data, pd.Series):
        data = pd.Series(data)
    series = pd.to_numeric(data, errors="coerce").copy()
    if not isinstance(series.index, pd.DatetimeIndex):
        series.index = pd.to_datetime(series.index, errors="coerce")
    series = series.loc[~pd.isna(series.index)].sort_index()
    if len(series) < 2:
        raise ValueError("Each file in a joined participant analysis must contain at least two timestamped activity epochs.")
    return series


def _median_epoch(series: pd.Series) -> pd.Timedelta:
    diffs = series.index.to_series().diff().dropna()
    diffs = diffs[diffs > pd.Timedelta(0)]
    if diffs.empty:
        raise ValueError("Could not determine the sampling interval for one of the selected files.")
    return pd.Timedelta(diffs.median())


def _light_channels_for_concatenation(raw: Any) -> Dict[str, pd.Series]:
    """Return timestamped light channels exposed by a loaded recording.

    The join path deliberately uses the public LightRecording-like API already
    consumed by the light analysis code. This keeps native pyActigraphy readers,
    mapped tables, streamed GT3X light, and GENEActiv-compatible objects on the
    same path without assuming a specific concrete light class.
    """
    payload = get_basic_light_channels(raw)
    channels = payload.get("channels") or []
    light_obj = getattr(raw, "light", None)
    if light_obj is None or not hasattr(light_obj, "get_channel"):
        return {}

    result: Dict[str, pd.Series] = {}
    for channel in channels:
        try:
            series = light_obj.get_channel(channel)
        except Exception:
            continue
        if isinstance(series, pd.DataFrame):
            if series.shape[1] == 0:
                continue
            series = series.iloc[:, 0]
        if not isinstance(series, pd.Series):
            continue
        values = pd.to_numeric(series, errors="coerce").copy()
        if not isinstance(values.index, pd.DatetimeIndex):
            values.index = pd.to_datetime(values.index, errors="coerce")
        values = values.loc[~pd.isna(values.index)].sort_index().dropna()
        if len(values):
            result[str(channel)] = values.rename(str(channel))
    return result


def _joined_light_recording(raw_items: List[Any], source_names: List[str]) -> tuple[Optional[SimpleLightRecording], Dict[str, Any]]:
    """Build one timestamp-preserving light recording for all selected files.

    This returns a new ``SimpleLightRecording`` instead of trying to mutate the
    first pyActigraphy Raw object.  ``BaseRaw.light`` is read-only in
    pyActigraphy, so mutation silently left joined workflows pointing at the
    first file's light data only.
    """
    per_file_channels = [_light_channels_for_concatenation(raw) for raw in raw_items]
    all_channels = sorted({channel for item in per_file_channels for channel in item})
    source_files_with_light = [
        source_names[index]
        for index, channels in enumerate(per_file_channels)
        if channels
    ]

    light_segments: List[Dict[str, Any]] = []
    for index, channels in enumerate(per_file_channels):
        available = [series for series in channels.values() if len(series)]
        if not available:
            continue
        starts = [series.index.min() for series in available]
        stops = [series.index.max() for series in available]
        light_segments.append(
            {
                "source_file": source_names[index],
                "start": min(starts).isoformat(),
                "stop": max(stops).isoformat(),
                "channels": sorted(channels.keys()),
                "rows_by_channel": {name: int(len(series)) for name, series in channels.items()},
            }
        )

    if not all_channels:
        return None, {
            "available": False,
            "channels": [],
            "source_files_with_light": [],
            "source_file_count_with_light": 0,
            "duplicate_timestamps_removed": {},
            "segments": [],
        }

    joined_channels: Dict[str, pd.Series] = {}
    duplicates_by_channel: Dict[str, int] = {}
    starts: List[pd.Timestamp] = []
    stops: List[pd.Timestamp] = []

    for channel in all_channels:
        pieces_with_sources = [
            (source_names[index], channels[channel])
            for index, channels in enumerate(per_file_channels)
            if channel in channels
        ]
        pieces = [series for _, series in pieces_with_sources]
        if not pieces:
            continue
        light_epochs = [
            (source_name, _median_epoch(series))
            for source_name, series in pieces_with_sources
            if len(series) >= 2
        ]
        if len(light_epochs) > 1:
            reference_light_epoch = light_epochs[0][1]
            incompatible_light = [
                source_name
                for source_name, epoch in light_epochs
                if abs(epoch - reference_light_epoch) > max(pd.Timedelta(milliseconds=1), reference_light_epoch * 0.01)
            ]
            if incompatible_light:
                raise ValueError(
                    f"Joined participant light channel {channel} requires compatible sampling intervals across files. "
                    f"Files with a different interval: {', '.join(incompatible_light)}."
                )
        combined = pd.concat(pieces).sort_index()
        duplicate_count = int(combined.index.duplicated(keep="first").sum())
        combined = combined.loc[~combined.index.duplicated(keep="first")].dropna()
        if not len(combined):
            continue
        joined_channels[channel] = combined.rename(channel)
        duplicates_by_channel[channel] = duplicate_count
        starts.append(combined.index.min())
        stops.append(combined.index.max())

    if not joined_channels:
        return None, {
            "available": False,
            "channels": [],
            "source_files_with_light": source_files_with_light,
            "source_file_count_with_light": len(source_files_with_light),
            "duplicate_timestamps_removed": duplicates_by_channel,
            "segments": light_segments,
        }

    return SimpleLightRecording(joined_channels), {
        "available": True,
        "channels": list(joined_channels.keys()),
        "source_files_with_light": source_files_with_light,
        "source_file_count_with_light": len(source_files_with_light),
        "duplicate_timestamps_removed": duplicates_by_channel,
        "start": min(starts).isoformat() if starts else None,
        "stop": max(stops).isoformat() if stops else None,
        "segments": light_segments,
    }


def _copy_join_ui_attributes(source: Any, target: Any) -> None:
    """Copy ActiLab/loader metadata needed after rebuilding a joined BaseRaw."""
    try:
        for key, value in vars(source).items():
            if key.startswith("_ui_"):
                setattr(target, key, value)
    except Exception:
        pass


def _build_joined_recording(
    first: Any,
    combined: pd.Series,
    reference_epoch: pd.Timedelta,
    joined_light: Optional[SimpleLightRecording],
    source_names: List[str],
) -> Any:
    """Return a recording whose public ``data``/``light`` APIs expose the join.

    pyActigraphy's ``BaseRaw.data`` and ``BaseRaw.light`` properties have no
    setters.  The previous implementation copied the first Raw and assigned
    ``_data``/``_light`` attributes, but those are *not* the name-mangled
    private fields used by BaseRaw.  Consequently ``raw.data`` and ``raw.light``
    still returned the first file.  Reconstructing a fresh BaseRaw is the safe
    supported way to change its data window.
    """
    joined_name = "Joined participant: " + " + ".join(source_names)

    if PyActigraphyBaseRaw is not None and isinstance(first, PyActigraphyBaseRaw):
        try:
            first_uuid = str(getattr(first, "uuid", "recording"))
        except Exception:
            first_uuid = "recording"
        joined = PyActigraphyBaseRaw(
            name=joined_name,
            uuid=f"joined-{first_uuid}",
            format=f"Joined participant ({getattr(first, 'format', 'actigraphy')})",
            axial_mode=getattr(first, "axial_mode", None),
            start_time=combined.index[0],
            period=combined.index[-1] - combined.index[0],
            frequency=reference_epoch,
            data=combined,
            light=joined_light,
            fpath=None,
        )
        _copy_join_ui_attributes(first, joined)
        with contextlib.suppress(Exception):
            joined.display_name = joined_name
        return joined

    joined = copy.copy(first)
    try:
        joined.data = combined
    except Exception as exc:
        raise ValueError(
            "This file type cannot currently expose a joined participant activity timeline through its public data attribute."
        ) from exc

    # Verify that assignment changed what downstream preview/analysis reads.
    try:
        exposed = _activity_series_for_concatenation(joined)
        if len(exposed) != len(combined) or exposed.index.min() != combined.index.min() or exposed.index.max() != combined.index.max():
            raise ValueError(
                "The joined recording did not expose the full combined activity timeline after assignment."
            )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Could not verify the joined participant activity timeline.") from exc

    if joined_light is not None:
        try:
            joined.light = joined_light
        except Exception as exc:
            raise ValueError(
                "This file type exposes light data but does not allow the joined light timeline to be attached."
            ) from exc

    for attribute, value in (
        ("start_time", combined.index[0]),
        ("period", combined.index[-1] - combined.index[0]),
        ("frequency", reference_epoch),
    ):
        with contextlib.suppress(Exception):
            setattr(joined, attribute, value)
    return joined



def _coerce_positive_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not pd.notna(number) or number <= 0:
        return None
    return number


def _native_sample_rate_hz(raw: Any) -> Optional[float]:
    """Best-effort native/raw accelerometer sampling rate for provenance.

    The joined timeline itself is epoch-level.  Native frequency is therefore
    metadata used to decide whether two raw recordings can be compared safely;
    it is not inferred from the already-aggregated epoch index.
    """
    summary_candidates = [
        getattr(raw, "_ui_gt3x_summary", None),
        getattr(raw, "_ui_accelerometer_summary", None),
        getattr(raw, "metadata", None),
    ]
    for summary in summary_candidates:
        if not isinstance(summary, dict):
            continue
        for key in (
            "sample_rate",
            "sample_rate_hz",
            "_sample_rate_hz",
            "measurement frequency",
            "measurement_frequency",
            "frequency_hz",
        ):
            rate = _coerce_positive_float(summary.get(key))
            if rate is not None:
                return rate
        header = summary.get("header")
        if isinstance(header, dict):
            for key in ("measurement frequency", "measurement_frequency", "sample rate", "sample_rate"):
                value = header.get(key)
                if isinstance(value, str):
                    match = re.search(r"[-+]?\d+(?:\.\d+)?", value)
                    value = match.group(0) if match else value
                rate = _coerce_positive_float(value)
                if rate is not None:
                    return rate
    return None


def _rates_materially_differ(rates: List[float]) -> bool:
    if len(rates) < 2:
        return False
    low = min(rates)
    high = max(rates)
    return (high - low) > max(0.01, low * 0.001)


def _sampling_harmonization_for_join(
    raw_items: List[Any],
    source_names: List[str],
    mapping_items: List[Dict[str, Any]],
    epochs: List[pd.Timedelta],
) -> Dict[str, Any]:
    """Describe/validate native-frequency handling for a participant join.

    Every file is reduced independently to the common analytical epoch before
    timestamp concatenation.  We never append 30-Hz and 100-Hz raw samples into
    one raw stream and we do not silently pretend that common epochs eliminate
    all native-frequency sensitivity of derived metrics.
    """
    source_rates = [
        {
            "source_file": source_names[index],
            "native_sample_rate_hz": _native_sample_rate_hz(raw),
            "processed_epoch_seconds": float(epochs[index].total_seconds()),
            "activity_basis": mapping_items[index].get("resolved"),
            "activity_units": mapping_items[index].get("units"),
        }
        for index, raw in enumerate(raw_items)
    ]
    known_rates = [item["native_sample_rate_hz"] for item in source_rates if item["native_sample_rate_hz"] is not None]
    rates_differ = _rates_materially_differ(known_rates)
    all_rates_known = len(known_rates) == len(source_rates)
    unique_rates = sorted({round(float(rate), 6) for rate in known_rates})
    resolved_bases = [str(item.get("resolved") or "").lower() for item in mapping_items]
    reference_basis = resolved_bases[0] if resolved_bases else ""
    epoch_seconds = float(epochs[0].total_seconds()) if epochs else None

    payload: Dict[str, Any] = {
        "native_rates_differ": bool(rates_differ),
        "all_native_rates_known": bool(all_rates_known),
        "native_sample_rates_hz": unique_rates,
        "processed_epoch_seconds": epoch_seconds,
        "resolved_activity_basis": reference_basis or None,
        "raw_frequency_resampled": False,
        "common_epoch_harmonized": True,
        "source_rates": source_rates,
        "severity": "none",
        "decision": "allowed",
        "message": None,
    }

    if not rates_differ:
        return payload

    rate_text = ", ".join(f"{rate:g} Hz" for rate in unique_rates)
    epoch_text = f"{epoch_seconds:g}-second" if epoch_seconds is not None else "common"
    common_process = (
        f"Native accelerometer sampling rates differ ({rate_text}). Each recording is processed independently "
        f"at its native sampling rate into the same {epoch_text} {reference_basis.upper() if reference_basis else 'activity'} "
        "epochs, and those epoch-level series are then joined by their real timestamps. Raw samples are not directly concatenated or resampled to a common raw Hz."
    )

    if reference_basis == "original":
        payload.update(
            {
                "severity": "blocked",
                "decision": "blocked",
                "message": (
                    f"{common_process} ActiLab does not join source/device activity or ActiGraph counts across different native sampling rates because their equivalence cannot be assumed. "
                    "Choose ENMO or Processed acceleration for a common derived representation, or provide externally harmonized/validated counts."
                ),
            }
        )
        return payload

    if reference_basis in {"enmo", "accelerometer"}:
        payload.update(
            {
                "severity": "info",
                "decision": "allowed_with_information",
                "message": (
                    f"{common_process} This is allowed for {reference_basis.upper() if reference_basis == 'enmo' else 'processed acceleration'}, "
                    "and the original native rates are retained in provenance."
                ),
            }
        )
    elif reference_basis in {"mad", "pim", "tat"}:
        payload.update(
            {
                "severity": "warning",
                "decision": "allowed_with_warning",
                "message": (
                    f"{common_process} The join is allowed, but {reference_basis.upper()} can retain some sensitivity to native sampling frequency. "
                    "Interpret cross-recording comparisons cautiously; the native rates are retained in provenance."
                ),
            }
        )
    elif reference_basis == "zcm":
        payload.update(
            {
                "severity": "strong_warning",
                "decision": "allowed_with_strong_warning",
                "message": (
                    f"{common_process} ZCM is particularly sensitive to sampling frequency because zero-crossing counts depend on the sampled signal. "
                    "ActiLab will allow the joined analysis but strongly warns that matching the analytical epoch does not make the 30-Hz and 100-Hz ZCM values equivalent. "
                    "For cross-recording comparability, use ENMO/processed acceleration or harmonize the raw sampling frequency before ZCM calculation."
                ),
            }
        )
    else:
        payload.update(
            {
                "severity": "warning",
                "decision": "allowed_with_warning",
                "message": f"{common_process} Review the metric definition before interpreting values across recordings with different native rates.",
            }
        )
    return payload

def _concatenate_raw_recordings(raw_items: List[Any], source_names: List[str]) -> tuple[Any, Dict[str, Any]]:
    if len(raw_items) < 2:
        light_summary = _light_channels_for_concatenation(raw_items[0]) if raw_items else {}
        return raw_items[0], {
            "joined": False,
            "source_files": source_names,
            "light": {
                "available": bool(light_summary),
                "channels": list(light_summary.keys()),
                "source_files_with_light": source_names if light_summary else [],
                "source_file_count_with_light": len(source_names) if light_summary else 0,
                "duplicate_timestamps_removed": {},
                "segments": [],
            },
        }

    if any(getattr(raw, "_ui_consumer_activity_proxy", False) for raw in raw_items):
        raise ValueError("Analyze consumer wearable proxy files separately. Do not concatenate different proprietary activity classifications or observed/reconstructed variants.")
    series_items = [_activity_series_for_concatenation(raw) for raw in raw_items]
    epochs = [_median_epoch(series) for series in series_items]
    reference_epoch = epochs[0]

    mapping_items = [raw_mapping_metadata(raw) for raw in raw_items]
    native_rates = [_native_sample_rate_hz(raw) for raw in raw_items]
    known_native_rates = [rate for rate in native_rates if rate is not None]
    native_rates_differ = _rates_materially_differ(known_native_rates)
    reference_basis = (mapping_items[0].get("resolved"), mapping_items[0].get("units"))
    incompatible_basis = [
        source_names[index]
        for index, mapping in enumerate(mapping_items)
        if (mapping.get("resolved"), mapping.get("units")) != reference_basis
    ]
    if incompatible_basis:
        if native_rates_differ and any(str(mapping.get("resolved") or "").lower() == "original" for mapping in mapping_items):
            rates = sorted({round(float(rate), 6) for rate in known_native_rates})
            rate_text = ", ".join(f"{rate:g} Hz" for rate in rates)
            raise ValueError(
                f"Native sampling-rate difference detected ({rate_text}), and the selected mapping does not resolve to the same activity basis for every file. "
                "ActiLab will not combine source/device activity or ActiGraph counts with processed acceleration, or assume counts from different native rates are equivalent. "
                "Choose ENMO or Processed acceleration so every recording can be independently reduced to the same analytical epoch before joining."
            )
        raise ValueError(
            "Joined participant analysis requires the same resolved activity basis and units across all files. "
            f"Files with a different resolved basis: {', '.join(incompatible_basis)}. "
            "Choose an activity mapping that can be calculated consistently for every selected file."
        )
    incompatible = [
        source_names[index]
        for index, epoch in enumerate(epochs)
        if abs(epoch - reference_epoch) > max(pd.Timedelta(milliseconds=1), reference_epoch * 0.01)
    ]
    if incompatible:
        raise ValueError(
            "Joined participant analysis requires compatible sampling intervals after processing across all files. "
            f"Files with a different interval: {', '.join(incompatible)}."
        )

    sampling_harmonization = _sampling_harmonization_for_join(
        raw_items, source_names, mapping_items, epochs
    )
    if sampling_harmonization.get("decision") == "blocked":
        raise ValueError(sampling_harmonization.get("message") or "This sampling-rate combination cannot be joined safely.")

    activity_segments = []
    for index, (series, epoch) in enumerate(zip(series_items, epochs)):
        activity_segments.append(
            {
                "source_file": source_names[index],
                "start": series.index.min().isoformat(),
                "stop": series.index.max().isoformat(),
                "rows": int(len(series)),
                "non_missing_rows": int(series.notna().sum()),
                "epoch_seconds": float(epoch.total_seconds()),
                "raw_sample_rate_hz": _native_sample_rate_hz(raw_items[index]),
                "activity_basis": mapping_items[index].get("resolved"),
                "activity_units": mapping_items[index].get("units"),
            }
        )

    combined = pd.concat(series_items).sort_index()
    duplicate_rows = int(combined.index.duplicated(keep="first").sum())
    combined = combined.loc[~combined.index.duplicated(keep="first")]
    if len(combined) < 2:
        raise ValueError("The joined participant timeline contains fewer than two unique timestamps.")

    joined_light, light_join = _joined_light_recording(raw_items, source_names)
    first = _build_joined_recording(
        raw_items[0],
        combined=combined,
        reference_epoch=reference_epoch,
        joined_light=joined_light,
        source_names=source_names,
    )

    # Reader masks are file-local; concatenate them only when every file exposes one.
    masks = []
    for raw, series in zip(raw_items, series_items):
        try:
            mask = getattr(raw, "mask", None)
        except Exception:
            mask = None
        if isinstance(mask, pd.DataFrame) and mask.shape[1]:
            mask = mask.iloc[:, 0]
        if isinstance(mask, pd.Series):
            masks.append(pd.to_numeric(mask, errors="coerce").reindex(series.index))
        else:
            masks = []
            break
    if masks:
        combined_mask = pd.concat(masks).sort_index()
        combined_mask = combined_mask.loc[~combined_mask.index.duplicated(keep="first")].reindex(combined.index)
        with contextlib.suppress(Exception):
            first.mask = combined_mask

    summaries = [getattr(raw, "_ui_nonwear_summary", None) or {} for raw in raw_items]
    first._ui_nonwear_intervals = [interval for raw in raw_items for interval in (getattr(raw, "_ui_nonwear_intervals", []) or [])]
    first._ui_nonwear_summary = {**summaries[0], "windows_checked": sum(int(x.get("windows_checked") or 0) for x in summaries), "nonwear_intervals": first._ui_nonwear_intervals, "source_summaries": [{k:v for k,v in x.items() if k != "nonwear_intervals"} for x in summaries]}
    for field in ("candidate_windows", "windows_skipped_coverage", "qualifying_windows", "native_samples_screened", "sample_count_in_tested_windows"):
        values = [x.get(field) for x in summaries]
        if any(v is not None for v in values):
            first._ui_nonwear_summary[field] = sum(v or 0 for v in values)
    longest = [x.get("longest_stationary_minutes") for x in summaries]
    if any(v is not None for v in longest):
        first._ui_nonwear_summary["longest_stationary_minutes"] = max(v or 0 for v in longest)
    participant_join = {
        "joined": True,
        "source_files": source_names,
        "source_file_count": len(source_names),
        "duplicate_timestamps_removed": duplicate_rows,
        "epoch_seconds": float(reference_epoch.total_seconds()),
        "start": combined.index.min().isoformat(),
        "stop": combined.index.max().isoformat(),
        "segments": activity_segments,
        "sampling_harmonization": sampling_harmonization,
        "light": light_join,
    }
    metadata = dict(getattr(first, "metadata", None) or {})
    metadata["participant_join"] = participant_join
    with contextlib.suppress(Exception):
        first.metadata = metadata
    with contextlib.suppress(Exception):
        first._ui_participant_join = participant_join
    return first, participant_join


@app.post("/api/analyze/basic")
def analyze_basic(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityChannel: str = Form("VM"),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    activityTransform: str = Form("none"),
    lightTransform: str = Form("none"),
    analysisMode: str = Form("standard"),
    analysisConfig: str = Form("{}"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
    sourceFileName: Optional[str] = Form(None),
    requestId: Optional[str] = Form(None),
):
    source_filename = sourceFileName or file.filename
    session = DiagnosticSession(
        "/api/analyze/basic",
        source_file_name=source_filename,
        request_id=requestId,
        expected_stage_total=10,
    ).activate()
    temp_paths = []
    status_code = 200
    response_content = {}
    final_status = "completed"
    caught_exception = None

    try:
        with session.stage("request.parse_analysis_config", category="request"):
            analysis_config = json.loads(analysisConfig or "{}")
            requested_mapping = normalize_activity_mapping(activityMapping)
            signal_settings = _clean_activity_signal_settings(activitySignalSettings, requested_mapping)
            _validate_joined_threshold_settings(
                1 + len(_upload_file_list(additionalFiles)), requested_mapping, signal_settings
            )
            metric_requests = analysis_config.get("metrics", [])
            family_requests = analysis_config.get("families", [])
            analysis_scope = analysis_config.get("analysisScope", "metric")
            algorithm_request = analysis_config.get("algorithm")
            sleep_window_settings = analysis_config.get("sleepWindowSettings", {})
            session.set_expected_stage_total(
                _estimate_analysis_stage_total(metric_requests, family_requests, analysis_scope)
            )
            analysis_window_settings = analysis_config.get("analysisWindowSettings", {}) or {}
            analysis_window_settings = {**analysis_window_settings, "sourceFileName": source_filename}
            parsed_csv_mapping = _clean_csv_mapping(csvMapping)
            update_current_stage(
                analysis_mode=analysisMode,
                analysis_scope=analysis_scope,
                requested_metrics=[item.get("id") for item in metric_requests if item.get("id")],
                requested_families=[item.get("id") for item in family_requests if item.get("id")],
                algorithm=(algorithm_request or {}).get("id"),
                analysis_window_mode=analysis_window_settings.get("mode", "full"),
                activity_mapping_requested=requested_mapping,
                activity_signal_settings=signal_settings,
                participant_file_count=1 + len(_upload_file_list(additionalFiles)),
                support_file_counts={
                    "masking": len(maskingFiles or []),
                    "sleep_diary": len(sleepDiaryFiles or []),
                    "start_stop": len(startStopFiles or []),
                },
            )

        with session.stage("upload.primary_file", category="upload"):
            tmp_path = _write_upload_to_temp(file)
            temp_paths.append(tmp_path)
            session.input_file = uploaded_file_summary(
                tmp_path,
                original_name=source_filename,
                content_type=file.content_type,
            )
            update_current_stage(**session.input_file)

        with session.stage("input.detect_reader", category="reader"):
            reader_type = infer_reader_type(tmp_path)
            update_current_stage(detected_input_type=reader_type)

        with session.stage(
            "input.load_recording",
            category="reader",
            details={"detected_input_type": reader_type},
        ):
            raw, reader_type = _load_native_supported_file(
                tmp_path,
                activity_mapping=requested_mapping,
                csv_mapping=parsed_csv_mapping,
                csv_separator=csvSeparator,
                activity_signal_settings=signal_settings,
            )
            raw_items = [raw]
            joined_source_names = [file.filename or Path(tmp_path).name]
            additional_reader_types = []
            for additional_upload in _upload_file_list(additionalFiles):
                additional_path = _write_upload_to_temp(additional_upload)
                temp_paths.append(additional_path)
                additional_raw, additional_reader = _load_native_supported_file(
                    additional_path,
                    activity_mapping=requested_mapping,
                    csv_mapping=parsed_csv_mapping,
                    csv_separator=csvSeparator,
                    activity_signal_settings=signal_settings,
                )
                raw_items.append(additional_raw)
                joined_source_names.append(additional_upload.filename or Path(additional_path).name)
                additional_reader_types.append(additional_reader)

            participant_join = {"joined": False, "source_files": joined_source_names}
            if len(raw_items) > 1:
                if any(item != reader_type for item in additional_reader_types):
                    raise ValueError("Joined participant analysis requires all selected files to use the same detected input type.")
                raw, participant_join = _concatenate_raw_recordings(raw_items, joined_source_names)

            support_source_filename = (
                source_filename
                if len(joined_source_names) <= 1
                else f"Joined participant ({' + '.join(joined_source_names)})"
            )
            mapping_details = raw_mapping_metadata(raw)
            update_current_stage(
                raw_class=type(raw).__name__,
                raw_module=type(raw).__module__,
                activity_mapping=mapping_details,
                participant_join=participant_join,
            )

        with session.stage("input.inspect_recording", category="data_validation"):
            session.recording = raw_recording_summary(raw)
            update_current_stage(**session.recording)
            data_summary = session.recording.get("data", {})
            if not data_summary.get("available"):
                raise ValueError("The file loaded, but the reader did not expose an activity data series.")
            activity_summary = data_summary.get("activity", {})
            if activity_summary.get("valid_rows", 0) < 2:
                raise ValueError("The file loaded, but fewer than two valid activity rows were available.")
            if activity_summary.get("zero_fraction") == 1:
                mark_current_stage("warning", outcome="activity_series_is_entirely_zero")

        masking_paths = []
        diary_paths = []
        start_stop_paths = []
        with session.stage("upload.support_files", category="upload"):
            support_upload_summaries = {"masking": [], "sleep_diary": [], "start_stop": []}
            for item in maskingFiles or []:
                path = _write_upload_to_temp(item)
                temp_paths.append(path)
                masking_paths.append(path)
                support_upload_summaries["masking"].append(uploaded_file_summary(path, item.filename, item.content_type))
            for item in sleepDiaryFiles or []:
                path = _write_upload_to_temp(item)
                temp_paths.append(path)
                diary_paths.append(path)
                support_upload_summaries["sleep_diary"].append(uploaded_file_summary(path, item.filename, item.content_type))
            for item in startStopFiles or []:
                path = _write_upload_to_temp(item)
                temp_paths.append(path)
                start_stop_paths.append(path)
                support_upload_summaries["start_stop"].append(uploaded_file_summary(path, item.filename, item.content_type))
            update_current_stage(files=support_upload_summaries)

        with session.stage("preprocessing.apply_support_files", category="preprocessing"):
            support_file_summary = _apply_support_file_logic(
                raw,
                masking_paths=masking_paths,
                diary_paths=diary_paths,
                start_stop_paths=start_stop_paths,
                support_settings=analysis_config.get("supportFileSettings", {}),
                source_filename=support_source_filename,
            )
            update_current_stage(summary=support_file_summary)
            session.recording["after_support_files"] = raw_recording_summary(raw).get("data", {})

        annotated_preview = build_native_preview(raw, activity_channel=activityChannel, resample_freq="1min")
        annotated_preview["support_intervals"] = _plot_support_intervals(raw, analysis_config.get("supportFileSettings", {}))
        annotated_preview["nonwear_detection"] = _preview_nonwear_details(raw)
        with session.stage("preprocessing.missingness_nonwear_valid_days", category="preprocessing"):
            raw, data_quality = apply_data_quality_control(
                raw,
                support_settings=analysis_config.get("supportFileSettings", {}),
            )
            update_current_stage(
                settings=data_quality.get("settings"),
                calendar_days=data_quality.get("calendar_days"),
                valid_days=data_quality.get("valid_days"),
                longest_consecutive_valid_days=data_quality.get("longest_consecutive_valid_days"),
                invalid_days=data_quality.get("invalid_days"),
                completely_missing_days=data_quality.get("completely_missing_days"),
                detected_nonwear_hours=data_quality.get("detected_nonwear_hours"),
                manual_mask_hours=data_quality.get("manual_mask_hours"),
                recording_gap_hours=data_quality.get("recording_gap_hours"),
            )
            if data_quality.get("warnings"):
                mark_current_stage("warning", warnings=data_quality.get("warnings"))
            session.recording["after_data_quality"] = raw_recording_summary(raw).get("data", {})

        with session.stage("analysis.execute", category="analysis"):
            results = run_basic_pyactigraphy_analysis(
                raw=raw,
                metric_requests=metric_requests,
                family_requests=family_requests,
                analysis_scope=analysis_scope,
                algorithm_request=algorithm_request,
                sleep_window_settings=sleep_window_settings,
                analysis_window_settings=analysis_window_settings,
            )
            update_current_stage(result_keys=list(results.keys()), result_count=len(results))

        with session.stage("analysis.quality_control", category="quality_control"):
            try:
                warnings = quick_qc(results)
            except Exception as qc_exc:
                # Quality-control checks are advisory. Preserve the metric results
                # even if a future QC rule encounters an unexpected return type.
                record_suppressed_exception(
                    "quick_qc",
                    qc_exc,
                    note="QC is non-fatal; analysis metric results were preserved.",
                )
                warnings = [
                    "Automated quality-control checks could not be completed. "
                    "The calculated metric results were preserved; see diagnostics for the QC exception."
                ]

            warnings = list(data_quality.get("warnings") or []) + list(warnings or [])
            if getattr(raw, "_ui_consumer_activity_proxy", False):
                warnings.append("Consumer wearable binary activity proxy: interpret rhythm and amplitude metrics as classification-derived, not raw acceleration. Metric re-binarization is disabled to preserve the original 0/1 values. Sleep scoring and count-dependent fragmentation metrics are unavailable; use manufacturer sleep summaries separately.")
                if mapping_details.get("inferred_rows"):
                    warnings.append(f"This input includes {mapping_details['inferred_rows']} inferred minutes. Compare with the observed-only file and report the reconstruction method.")


            sampling_harmonization = (participant_join or {}).get("sampling_harmonization") or {}
            if sampling_harmonization.get("severity") in {"warning", "strong_warning"} and sampling_harmonization.get("message"):
                warnings.append(sampling_harmonization["message"])

            if signal_settings.get("raw_signal", {}).get("enabled"):
                warnings.append(
                    "A custom raw-acceleration preprocessing pipeline was applied. Activity metric values are custom signal variants; "
                    "do not assume that published device-count thresholds or sleep-wake algorithm validation apply to this signal. "
                    "Report filter order/cutoffs, magnitude/filter ordering, gravity normalization, native sampling rate, and output units."
                )

            if reader_type in {"gt3x", "geneactiv_bin_accelerometer", "raw_accelerometer_needs_conversion", "tabular_raw_xyz"} and (algorithm_request or {}).get("id") in {"cole_kripke", "sadeh", "oakley", "scripps"}:
                warnings.append(
                    "The selected classic activity-count sleep scorer is not automatically validated for raw-derived acceleration in mg. "
                    "ActiLab does not currently implement GGIR HDCZA/SIB equivalence. Interpret sleep results cautiously, "
                    "consider validated input transformation or compatible diary windows, and report device/epoch/units."
                )
            if requested_mapping != "original" and (algorithm_request or {}).get("id"):
                warnings.append(
                    f"{requested_mapping.upper()} was used as the activity mapping. "
                    "Sleep-algorithm thresholds are scale-specific; retain the selected signal units and threshold in the analysis configuration."
                )

            if warnings:
                mark_current_stage("warning", warning_count=len(warnings), warnings=warnings)
            else:
                update_current_stage(warning_count=0, warnings=[])

        failed_or_warning_stages = [
            stage for stage in session.stages
            if stage.get("status") in {"failed", "warning"}
            and stage.get("name") not in {"analysis.execute"}
        ]
        if failed_or_warning_stages:
            final_status = "completed_with_warnings"

        processing_provenance = _build_processing_provenance(
            mapping_details=mapping_details,
            signal_settings=signal_settings,
            participant_join=participant_join,
            data_quality=data_quality,
        )

        # Generate export levels in the same request as analysis. The rows are
        # derived from the *resolved* final quality mask, not a second guess in JS.
        from .release_exports import build_release_tables, effective_methods_manifest
        release_tables = build_release_tables(
            raw, results, data_quality, source_name=support_source_filename,
            analysis_config=analysis_config,
        )
        release_methods = effective_methods_manifest(
            file_names=joined_source_names,
            reader_type=reader_type, activity_mapping=mapping_details,
            settings=signal_settings, analysis_config=analysis_config,
            data_quality=data_quality, provenance=processing_provenance,
            participant_join=participant_join, csv_mapping=parsed_csv_mapping,
            csv_separator=csvSeparator, results=results,
        )
        response_content = {
            "annotated_preview": annotated_preview,
            "release_tables": release_tables,
            "effective_methods": release_methods,
            "results": results,
            "qcWarnings": warnings,
            "supportFileSummary": support_file_summary,
            "dataQuality": data_quality,
            "detected_input_type": reader_type,
            "native_reader_used": reader_type != "tabular_mapped",
            "activity_mapping": mapping_details,
            "participant_join": participant_join,
            "processing_provenance": processing_provenance,
        }

    except ValueError as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 400
        response_content = {"detail": str(exc)}
    except Exception as exc:
        caught_exception = exc
        final_status = "failed"
        status_code = 500
        response_content = {"detail": "Server error: {}".format(str(exc))}
    finally:
        try:
            with session.stage("request.cleanup_temp_files", category="cleanup"):
                cleanup_summary = _cleanup_temp_paths(temp_paths)
                update_current_stage(**cleanup_summary)
                if cleanup_summary.get("errors"):
                    mark_current_stage("warning")
        except Exception:
            pass

        session.finish(final_status, caught_exception)
        diagnostics_payload = session.payload()
        response_content["diagnostics"] = diagnostics_payload
        _persist_diagnostics(diagnostics_payload)
        session.deactivate()

    return _safe_json_response(status_code=status_code, content=response_content)


def _background_initial_qc_worker(primary_spec: dict, additional_specs: List[dict], options: dict) -> dict:
    primary_uploads, primary_opened = _uploads_from_job_specs([primary_spec])
    additional_uploads, additional_opened = _uploads_from_job_specs(additional_specs)
    opened = primary_opened + additional_opened
    try:
        response = initial_data_qc(
            file=primary_uploads[0],
            additionalFiles=additional_uploads or None,
            activityMapping=options.get("activityMapping", "auto"),
            activitySignalSettings=options.get("activitySignalSettings", "{}"),
            csvMapping=options.get("csvMapping", "{}"),
            csvSeparator=options.get("csvSeparator", ","),
        )
        return _response_outcome(response)
    finally:
        for handle in opened:
            try:
                handle.close()
            except Exception:
                pass


def _background_preview_worker(primary_spec: dict, additional_specs: List[dict], options: dict) -> dict:
    primary_uploads, primary_opened = _uploads_from_job_specs([primary_spec])
    additional_uploads, additional_opened = _uploads_from_job_specs(additional_specs)
    opened = primary_opened + additional_opened
    support = {}
    for key in ("maskingFiles", "sleepDiaryFiles", "startStopFiles"):
        uploads, handles = _uploads_from_job_specs(options.get(key, []))
        support[key] = uploads or None
        opened.extend(handles)
    try:
        response = preview_basic(
            file=primary_uploads[0],
            **support,
            supportFileSettings=options.get("supportFileSettings", "{}"),
            additionalFiles=additional_uploads or None,
            activityChannel=options.get("activityChannel", "VM"),
            activityMapping=options.get("activityMapping", "auto"),
            activitySignalSettings=options.get("activitySignalSettings", "{}"),
            resampleFreq=options.get("resampleFreq", "1min"),
            csvMapping=options.get("csvMapping", "{}"),
            csvSeparator=options.get("csvSeparator", ","),
        )
        return _response_outcome(response)
    finally:
        for handle in opened:
            try:
                handle.close()
            except Exception:
                pass


def _background_light_worker(primary_spec: dict, additional_specs: List[dict], operation: str, options: dict) -> dict:
    """Run a light read operation after the upload request has returned."""
    primary_uploads, primary_opened = _uploads_from_job_specs([primary_spec])
    additional_uploads, additional_opened = _uploads_from_job_specs(additional_specs)
    opened = primary_opened + additional_opened
    try:
        upload = primary_uploads[0]
        if operation == "preview":
            response = preview_light(
                file=upload,
                additionalFiles=additional_uploads or None,
                resampleFreq=options.get("resampleFreq", "1min"),
                rgbResampleFreq=options.get("rgbResampleFreq", "5min"),
                csvMapping=options.get("csvMapping", "{}"),
                csvSeparator=options.get("csvSeparator", ","),
                maskingFiles=None,
                sleepDiaryFiles=None,
                startStopFiles=None,
            )
        elif operation == "rgb_preview":
            response = preview_light_rgb(
                file=upload,
                additionalFiles=additional_uploads or None,
                resampleFreq=options.get("resampleFreq", "5min"),
                csvMapping=options.get("csvMapping", "{}"),
                csvSeparator=options.get("csvSeparator", ","),
            )
        elif operation == "channels":
            response = light_channels(
                file=upload,
                additionalFiles=additional_uploads or None,
                csvMapping=options.get("csvMapping", "{}"),
                csvSeparator=options.get("csvSeparator", ","),
            )
        elif operation == "analyze":
            response = analyze_light_batch(
                file=upload,
                additionalFiles=additional_uploads or None,
                metricIds=options.get("metricIds", "[]"),
                channel=options.get("channel") or None,
                thresholdLux=options.get("thresholdLux") or None,
                startTime=options.get("startTime") or None,
                stopTime=options.get("stopTime") or None,
                bins=options.get("bins", "24h"),
                agg=options.get("agg", "mean"),
                aggFuncs=options.get("aggFuncs", ""),
                outputFormat=options.get("outputFormat", "minute"),
                lmxLength=options.get("lmxLength", "5h"),
                lowest=options.get("lowest", "true"),
                binarize=options.get("binarize", "false"),
                csvMapping=options.get("csvMapping", "{}"),
                csvSeparator=options.get("csvSeparator", ","),
                requestId=options.get("requestId"),
            )
        else:
            raise ValueError(f"Unsupported background light operation: {operation}")
        return _response_outcome(response)
    finally:
        for handle in opened:
            try:
                handle.close()
            except Exception:
                pass


def _background_analysis_worker(primary_spec: dict, additional_specs: List[dict], support_specs: dict, options: dict) -> dict:
    primary_uploads, primary_opened = _uploads_from_job_specs([primary_spec])
    additional_uploads, additional_opened = _uploads_from_job_specs(additional_specs)
    masking_uploads, masking_opened = _uploads_from_job_specs(support_specs.get("masking"))
    diary_uploads, diary_opened = _uploads_from_job_specs(support_specs.get("sleep_diary"))
    start_stop_uploads, start_stop_opened = _uploads_from_job_specs(support_specs.get("start_stop"))
    opened = primary_opened + additional_opened + masking_opened + diary_opened + start_stop_opened
    try:
        response = analyze_basic(
            file=primary_uploads[0],
            additionalFiles=additional_uploads or None,
            activityChannel=options.get("activityChannel", "VM"),
            activityMapping=options.get("activityMapping", "auto"),
            activitySignalSettings=options.get("activitySignalSettings", "{}"),
            activityTransform=options.get("activityTransform", "none"),
            lightTransform=options.get("lightTransform", "none"),
            analysisMode=options.get("analysisMode", "standard"),
            analysisConfig=options.get("analysisConfig", "{}"),
            csvMapping=options.get("csvMapping", "{}"),
            csvSeparator=options.get("csvSeparator", ","),
            maskingFiles=masking_uploads or None,
            sleepDiaryFiles=diary_uploads or None,
            startStopFiles=start_stop_uploads or None,
            sourceFileName=options.get("sourceFileName"),
            requestId=options.get("requestId"),
        )
        return _response_outcome(response)
    finally:
        for handle in opened:
            try:
                handle.close()
            except Exception:
                pass


def _start_background_light_job(
    *,
    file: UploadFile,
    additional_files: Optional[List[UploadFile]],
    operation: str,
    options: dict,
    requested_job_id: Optional[str],
):
    created_job_id = None
    try:
        # Capability is content-based. GT3X files enter the queue and use the
        # light-only streaming reader; files without lux records finish as a
        # successful, explicit skip rather than a crash or format rejection.
        _validate_light_upload_format(file)
        for upload in _upload_file_list(additional_files):
            _validate_light_upload_format(upload)
        created_job_id, directory = create_job_record(
            f"light_{operation}",
            requested_job_id=requested_job_id,
            request_id=requested_job_id,
            source_file_name=file.filename,
        )
        primary_spec = _write_upload_to_job(file, directory, "light")
        additional_specs = [
            _write_upload_to_job(upload, directory, f"participant-light-{index}")
            for index, upload in enumerate(_upload_file_list(additional_files))
        ]
        submit_job(
            created_job_id,
            lambda: _background_light_worker(primary_spec, additional_specs, operation, options),
        )
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "job_id": created_job_id,
                "request_id": created_job_id,
                "status": "queued",
                "status_url": f"/api/jobs/{created_job_id}",
                "operation": operation,
                "runtime": job_runtime_info(),
            },
        )
    except ValueError as exc:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "code": "unsupported_light_source",
                "detail": str(exc),
            },
        )
    except Exception as exc:
        if created_job_id:
            try:
                update_job(
                    created_job_id,
                    status="failed",
                    message=str(exc),
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
            except Exception:
                pass
        return JSONResponse(
            status_code=500,
            content={"ok": False, "detail": f"Could not start light {operation} job: {exc}"},
        )


@app.get("/api/jobs/{job_id}")
def background_job_status(job_id: str):
    record = get_job(job_id)
    if record is None:
        return JSONResponse(
            status_code=404,
            content={
                "ok": False,
                "code": "background_job_not_found",
                "detail": (
                    "Background job state is not visible on this backend instance. "
                    "This is retryable briefly; persistent failures usually mean polling "
                    "reached another replica/revision or the original replica restarted."
                ),
                "retryable": True,
                "runtime": job_runtime_info(),
            },
        )

    payload = {"ok": True, **record, "runtime": job_runtime_info()}
    request_id = record.get("request_id")
    progress_payload = get_progress(request_id) if request_id else None
    if progress_payload is not None:
        payload["progress"] = progress_payload

    if record.get("result_available"):
        stored_result = get_job_result(job_id) or {}
        payload["result_http_status"] = int(stored_result.get("http_status", 500))
        payload["result"] = stored_result.get("content", {})
    return _safe_json_response(status_code=200, content=payload)


@app.post("/api/jobs/qc/initial")
def start_background_initial_qc(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    jobId: Optional[str] = Form(None),
):
    created_job_id = None
    try:
        created_job_id, directory = create_job_record(
            "initial_qc",
            requested_job_id=jobId,
            request_id=jobId,
            source_file_name=file.filename,
        )
        primary_spec = _write_upload_to_job(file, directory, "primary")
        additional_specs = [
            _write_upload_to_job(upload, directory, f"participant-{index}")
            for index, upload in enumerate(_upload_file_list(additionalFiles))
        ]
        options = {
            "activityMapping": activityMapping,
            "activitySignalSettings": activitySignalSettings,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
        }
        submit_job(
            created_job_id,
            lambda: _background_initial_qc_worker(primary_spec, additional_specs, options),
        )
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "job_id": created_job_id,
                "request_id": created_job_id,
                "status": "queued",
                "status_url": f"/api/jobs/{created_job_id}",
                "runtime": job_runtime_info(),
            },
        )
    except Exception as exc:
        if created_job_id:
            try:
                update_job(
                    created_job_id,
                    status="failed",
                    message=str(exc),
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
            except Exception:
                pass
        return JSONResponse(status_code=500, content={"ok": False, "detail": f"Could not start initial QC job: {exc}"})


@app.post("/api/jobs/preview/basic")
def start_background_preview_basic(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityChannel: str = Form("VM"),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    resampleFreq: str = Form("1min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
    supportFileSettings: str = Form("{}"),
    jobId: Optional[str] = Form(None),
):
    created_job_id = None
    try:
        created_job_id, directory = create_job_record(
            "preview_basic",
            requested_job_id=jobId,
            request_id=jobId,
            source_file_name=file.filename,
        )
        primary_spec = _write_upload_to_job(file, directory, "primary")
        additional_specs = [
            _write_upload_to_job(upload, directory, f"participant-{index}")
            for index, upload in enumerate(_upload_file_list(additionalFiles))
        ]
        options = {
            "activityChannel": activityChannel,
            "activityMapping": activityMapping,
            "activitySignalSettings": activitySignalSettings,
            "resampleFreq": resampleFreq,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
        }
        options["supportFileSettings"] = supportFileSettings
        for key, uploads in (("maskingFiles", maskingFiles), ("sleepDiaryFiles", sleepDiaryFiles), ("startStopFiles", startStopFiles)):
            options[key] = [_write_upload_to_job(upload, directory, f"{key}-{i}") for i, upload in enumerate(_upload_file_list(uploads))]
        submit_job(
            created_job_id,
            lambda: _background_preview_worker(primary_spec, additional_specs, options),
        )
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "job_id": created_job_id,
                "request_id": created_job_id,
                "status": "queued",
                "status_url": f"/api/jobs/{created_job_id}",
                "runtime": job_runtime_info(),
            },
        )
    except Exception as exc:
        if created_job_id:
            try:
                update_job(created_job_id, status="failed", message=str(exc), finished_at=datetime.now(timezone.utc).isoformat())
            except Exception:
                pass
        return JSONResponse(status_code=500, content={"ok": False, "detail": f"Could not start preview job: {exc}"})


@app.post("/api/jobs/light/preview")
def start_background_light_preview(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    resampleFreq: str = Form("1min"),
    rgbResampleFreq: str = Form("5min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    jobId: Optional[str] = Form(None),
):
    return _start_background_light_job(
        file=file,
        additional_files=additionalFiles,
        operation="preview",
        options={
            "resampleFreq": resampleFreq,
            "rgbResampleFreq": rgbResampleFreq,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
        },
        requested_job_id=jobId,
    )


@app.post("/api/jobs/light/rgb-preview")
def start_background_light_rgb_preview(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    resampleFreq: str = Form("5min"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    jobId: Optional[str] = Form(None),
):
    return _start_background_light_job(
        file=file,
        additional_files=additionalFiles,
        operation="rgb_preview",
        options={"resampleFreq": resampleFreq, "csvMapping": csvMapping, "csvSeparator": csvSeparator},
        requested_job_id=jobId,
    )


@app.post("/api/jobs/light/channels")
def start_background_light_channels(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    jobId: Optional[str] = Form(None),
):
    return _start_background_light_job(
        file=file,
        additional_files=additionalFiles,
        operation="channels",
        options={"csvMapping": csvMapping, "csvSeparator": csvSeparator},
        requested_job_id=jobId,
    )


@app.post("/api/jobs/light/analyze")
def start_background_light_analysis(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    metricIds: str = Form("[]"),
    channel: Optional[str] = Form(None),
    thresholdLux: Optional[str] = Form(None),
    startTime: Optional[str] = Form(None),
    stopTime: Optional[str] = Form(None),
    bins: str = Form("24h"),
    agg: str = Form("mean"),
    aggFuncs: str = Form(""),
    outputFormat: str = Form("minute"),
    lmxLength: str = Form("5h"),
    lowest: str = Form("true"),
    binarize: str = Form("false"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    requestId: Optional[str] = Form(None),
    jobId: Optional[str] = Form(None),
):
    resolved_job_id = jobId or requestId
    return _start_background_light_job(
        file=file,
        additional_files=additionalFiles,
        operation="analyze",
        options={
            "metricIds": metricIds,
            "channel": channel or "",
            "thresholdLux": thresholdLux or "",
            "startTime": startTime or "",
            "stopTime": stopTime or "",
            "bins": bins,
            "agg": agg,
            "aggFuncs": aggFuncs,
            "outputFormat": outputFormat,
            "lmxLength": lmxLength,
            "lowest": lowest,
            "binarize": binarize,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
            "requestId": requestId or resolved_job_id,
        },
        requested_job_id=resolved_job_id,
    )




def _background_processed_activity_export_worker(primary_spec, additional_specs, support_specs, options, artifact_path, job_id):
    """Recreate the analysis input with the completed run's frozen options."""
    from .processed_activity_export import write_processed_activity_archive

    primary_uploads, primary_opened = _uploads_from_job_specs([primary_spec])
    additional_uploads, additional_opened = _uploads_from_job_specs(additional_specs)
    masking_uploads, masking_opened = _uploads_from_job_specs(support_specs.get("masking"))
    diary_uploads, diary_opened = _uploads_from_job_specs(support_specs.get("sleep_diary"))
    start_stop_uploads, start_stop_opened = _uploads_from_job_specs(support_specs.get("start_stop"))
    opened = primary_opened + additional_opened + masking_opened + diary_opened + start_stop_opened
    try:
        requested_mapping = normalize_activity_mapping(options.get("activityMapping", "auto"))
        signal_settings = _clean_activity_signal_settings(options.get("activitySignalSettings", "{}"), requested_mapping)
        analysis_config = json.loads(options.get("analysisConfig", "{}") or "{}")
        parsed_csv_mapping = _clean_csv_mapping(options.get("csvMapping", "{}"))
        _validate_joined_threshold_settings(1 + len(additional_uploads), requested_mapping, signal_settings)
        names = [primary_uploads[0].filename]
        reader_types = []
        raw_items = []
        for upload in primary_uploads + additional_uploads:
            raw, reader_type = _load_native_supported_file(
                upload.file.name,
                activity_mapping=requested_mapping,
                activity_signal_settings=signal_settings,
                csv_mapping=parsed_csv_mapping,
                csv_separator=options.get("csvSeparator", ","),
            )
            raw_items.append(raw)
            reader_types.append(reader_type)
            if upload is not primary_uploads[0]:
                names.append(upload.filename)
        if len(set(reader_types)) > 1:
            raise ValueError("Joined participant export requires all files to use the same detected input type.")
        raw = raw_items[0]
        participant_join = {"joined": False, "source_files": names}
        if len(raw_items) > 1:
            raw, participant_join = _concatenate_raw_recordings(raw_items, names)
        source_name = options.get("sourceFileName") or (names[0] if len(names) == 1 else f"Joined participant ({' + '.join(names)})")
        mapping_details = raw_mapping_metadata(raw)
        support_summary = _apply_support_file_logic(
            raw,
            masking_paths=[upload.file.name for upload in masking_uploads],
            diary_paths=[upload.file.name for upload in diary_uploads],
            start_stop_paths=[upload.file.name for upload in start_stop_uploads],
            support_settings=analysis_config.get("supportFileSettings", {}),
            source_filename=source_name,
        )
        cleaned, quality = apply_data_quality_control(raw, support_settings=analysis_config.get("supportFileSettings", {}))
        provenance = _build_processing_provenance(
            mapping_details=mapping_details, signal_settings=signal_settings,
            participant_join=participant_join, data_quality=quality,
        )
        archive = write_processed_activity_archive(
            artifact_path, raw, cleaned, source_names=names,
            mapping_details=mapping_details, signal_settings=signal_settings,
            analysis_config=analysis_config, data_quality=quality,
            support_summary=support_summary, processing_provenance=provenance,
            participant_join=participant_join, analysis_source_name=source_name,
            csv_mapping=parsed_csv_mapping, csv_separator=options.get("csvSeparator", ","),
        )
        return {"http_status": 200, "content": {
            "download_url": f"/api/jobs/{job_id}/download",
            "file_name": "ActiLab_preprocessed_activity.zip", **archive,
        }}
    except ValueError as exc:
        return {"http_status": 400, "content": {"detail": str(exc)}}
    finally:
        for handle in opened:
            with contextlib.suppress(Exception):
                handle.close()


@app.post("/api/jobs/export/processed-activity")
def start_processed_activity_export(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    analysisConfig: str = Form("{}"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
    sourceFileName: Optional[str] = Form(None),
    requestId: Optional[str] = Form(None),
    jobId: Optional[str] = Form(None),
):
    """Run a bounded background export so large native recordings avoid HTTP timeouts."""
    created_job_id = None
    try:
        created_job_id, directory = create_job_record(
            "processed_activity_export", requested_job_id=jobId or requestId,
            request_id=requestId or jobId, source_file_name=sourceFileName or file.filename,
        )
        primary = _write_upload_to_job(file, directory, "export-primary")
        additional = [_write_upload_to_job(f, directory, f"export-participant-{i}") for i, f in enumerate(_upload_file_list(additionalFiles))]
        support = {"masking": [], "sleep_diary": [], "start_stop": []}
        for key, uploads in (("masking", maskingFiles), ("sleep_diary", sleepDiaryFiles), ("start_stop", startStopFiles)):
            support[key] = [_write_upload_to_job(f, directory, f"export-{key}-{i}") for i, f in enumerate(uploads or [])]
        options = {
            "activityMapping": activityMapping,
            "activitySignalSettings": activitySignalSettings,
            "analysisConfig": analysisConfig,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
            "sourceFileName": sourceFileName or file.filename,
        }
        artifact_path = directory / "processed_activity.zip"
        submit_job(created_job_id, lambda: _background_processed_activity_export_worker(primary, additional, support, options, artifact_path, created_job_id))
        return JSONResponse(status_code=202, content={
            "ok": True, "job_id": created_job_id, "status": "queued",
            "status_url": f"/api/jobs/{created_job_id}", "runtime": job_runtime_info(),
        })
    except Exception as exc:
        if created_job_id:
            with contextlib.suppress(Exception):
                update_job(created_job_id, status="failed", message=str(exc)[:400], finished_at=datetime.now(timezone.utc).isoformat())
        return JSONResponse(status_code=500, content={"detail": f"Could not start processed activity export: {exc}"})


@app.get("/api/jobs/{job_id}/download")
def download_processed_activity_export(job_id: str):
    record = get_job(job_id)
    if not record or record.get("job_type") != "processed_activity_export" or record.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Completed export is unavailable or expired.")
    path = get_job_artifact_path(job_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Export file was not found or has expired.")
    return FileResponse(
        path, media_type="application/zip", filename="ActiLab_preprocessed_activity.zip",
        headers={"Cache-Control": "no-store"},
    )

@app.post("/api/jobs/analyze/basic")
def start_background_analyze_basic(
    file: UploadFile = File(...),
    additionalFiles: Optional[List[UploadFile]] = File(None),
    activityChannel: str = Form("VM"),
    activityMapping: str = Form("auto"),
    activitySignalSettings: str = Form("{}"),
    activityTransform: str = Form("none"),
    lightTransform: str = Form("none"),
    analysisMode: str = Form("standard"),
    analysisConfig: str = Form("{}"),
    csvMapping: str = Form("{}"),
    csvSeparator: str = Form(","),
    maskingFiles: Optional[List[UploadFile]] = File(None),
    sleepDiaryFiles: Optional[List[UploadFile]] = File(None),
    startStopFiles: Optional[List[UploadFile]] = File(None),
    sourceFileName: Optional[str] = Form(None),
    requestId: Optional[str] = Form(None),
    jobId: Optional[str] = Form(None),
):
    created_job_id = None
    source_filename = sourceFileName or file.filename
    try:
        created_job_id, directory = create_job_record(
            "analyze_basic",
            requested_job_id=jobId or requestId,
            request_id=requestId or jobId,
            source_file_name=source_filename,
        )
        effective_request_id = requestId or created_job_id
        primary_spec = _write_upload_to_job(file, directory, "primary")
        additional_specs = [
            _write_upload_to_job(upload, directory, f"participant-{index}")
            for index, upload in enumerate(_upload_file_list(additionalFiles))
        ]
        support_specs = {"masking": [], "sleep_diary": [], "start_stop": []}
        for index, upload in enumerate(maskingFiles or []):
            support_specs["masking"].append(_write_upload_to_job(upload, directory, f"masking-{index}"))
        for index, upload in enumerate(sleepDiaryFiles or []):
            support_specs["sleep_diary"].append(_write_upload_to_job(upload, directory, f"diary-{index}"))
        for index, upload in enumerate(startStopFiles or []):
            support_specs["start_stop"].append(_write_upload_to_job(upload, directory, f"start-stop-{index}"))
        options = {
            "activityChannel": activityChannel,
            "activityMapping": activityMapping,
            "activitySignalSettings": activitySignalSettings,
            "activityTransform": activityTransform,
            "lightTransform": lightTransform,
            "analysisMode": analysisMode,
            "analysisConfig": analysisConfig,
            "csvMapping": csvMapping,
            "csvSeparator": csvSeparator,
            "sourceFileName": source_filename,
            "requestId": effective_request_id,
        }
        submit_job(
            created_job_id,
            lambda: _background_analysis_worker(primary_spec, additional_specs, support_specs, options),
        )
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "job_id": created_job_id,
                "request_id": effective_request_id,
                "status": "queued",
                "status_url": f"/api/jobs/{created_job_id}",
                "runtime": job_runtime_info(),
            },
        )
    except Exception as exc:
        if created_job_id:
            try:
                update_job(created_job_id, status="failed", message=str(exc), finished_at=datetime.now(timezone.utc).isoformat())
            except Exception:
                pass
        return JSONResponse(status_code=500, content={"ok": False, "detail": f"Could not start analysis job: {exc}"})
