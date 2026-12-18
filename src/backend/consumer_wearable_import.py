"""One-time online preparation of consumer wearable exports.

The selected activity CSV, coverage report and allowlisted sensor data
become job artifacts. The original account archive is removed by the existing job manager
when the worker finishes, whether successful or unsuccessful.
"""
from pathlib import Path
from typing import Optional
from datetime import datetime, timezone
import contextlib
import shutil
import tempfile
import zipfile

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from .consumer_wearable_converter import CONVERTER_VERSION, SENSOR_STREAMS, convert, offset_zone
from .job_manager import create_job_record, get_job, get_job_artifact_path, get_job_result, job_runtime_info, submit_job, update_job

router = APIRouter()
MAX_UPLOAD_BYTES = 100 * 1024**2
ARTIFACT_FILENAMES = {"activity": "consumer_activity.csv", "coverage": "consumer_coverage.csv", "sensors": "consumer_sensors.zip"}


def prepare_consumer_activity(source: Path, directory: Path, utc_offset: str, garmin_mode: str):
    """Run shared converter in a disposable work directory and select one signal."""
    if garmin_mode not in ("observed", "bounded"):
        raise ValueError("Choose observed or bounded Garmin activity.")
    offset_zone(utc_offset)
    with tempfile.TemporaryDirectory(prefix="wearable-conversion-", dir=directory) as tmp:
        prepared = Path(tmp)
        report = convert(source, prepared, utc_offset, 30 if garmin_mode == "bounded" else 0, activity_only=False, server_limits=True)
        outputs = report["activity_outputs"]
        selected = outputs[-1] if report["device"] == "garmin" and garmin_mode == "bounded" else outputs[0]
        if selected["available_minutes"] < 2:
            raise ValueError("Fewer than two valid activity minutes; choose a more complete export.")
        activity_name = selected["file"]
        # Names are emitted by our converter, not taken from archive members.
        if activity_name not in {"fitbit_activity_proxy.csv", "garmin_activity_proxy_observed.csv", "garmin_activity_proxy_bounded.csv"}:
            raise ValueError("Unsupported conversion result.")
        (prepared / activity_name).replace(directory / ARTIFACT_FILENAMES["activity"])
        (prepared / activity_name.replace(".csv", "_daily_qc.csv")).replace(directory / ARTIFACT_FILENAMES["coverage"])
        # Only converter-generated, explicitly allowlisted sensor CSVs.
        # No original archive, account settings, identifiers or arbitrary FIT messages.
        if report.get("sensor_streams"):
            with zipfile.ZipFile(directory / ARTIFACT_FILENAMES["sensors"], "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for name in sorted({stream[0] for stream in SENSOR_STREAMS} |
                                   {"consumer_sensor_daily.csv", "conversion_report.json",
                                    "fitbit_UserSleeps_native.csv", "fitbit_UserSleepStages_native.csv",
                                    "fitbit_steps_native.csv", "fitbit_activity_level_native.csv",
                                    "fitbit_distance_native.csv", "fitbit_active_energy_burned_native.csv",
                                    "fitbit_live_pace_native.csv", "fitbit_micro_stillness_native.csv",
                                    "garmin_daily_summaries.csv", "garmin_sleep_summaries.csv",
                                    "garmin_sleep_level_codes_native.csv", "garmin_monitoring_intensity_native.csv",
                                    "garmin_cycle_counters_native.csv"}):
                    if (prepared / name).is_file():
                        bundle.write(prepared / name, arcname=name)
        return {"device": report["device"], "converter_version": report.get("converter_version"),
                "activity": selected, "file_name": activity_name, "signal": report["signal"],
                "source_kind": "fit" if source.suffix == ".fit" else "zip",
                "garmin_mode": garmin_mode if report["device"] == "garmin" else None,
                "reconstruction_limit_minutes": report.get("max_bounded_reconstruction_gap_minutes", 0),
                "analysis_fixed_utc_offset": utc_offset,
                "coverage_file_name": activity_name.replace(".csv", "_daily_qc.csv"),
                "missing_data": report["missing_data"],
                "sensor_streams": report.get("sensor_streams", []),
                "fit_message_counts": report.get("fit_message_counts", {})}


def _worker(job_id: str, source: Path, directory: Path, offset: str, mode: str):
    try:
        converted = prepare_consumer_activity(source, directory, offset, mode)
        converted.update({
            "download_url": f"/api/jobs/{job_id}/consumer-wearable/activity",
            "coverage_download_url": f"/api/jobs/{job_id}/consumer-wearable/coverage",
        })
        if converted["sensor_streams"]:
            converted["sensor_download_url"] = f"/api/jobs/{job_id}/consumer-wearable/sensors"
        return {"http_status": 200, "content": converted}
    except (ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        # Archive member names and source metadata can contain identifiers.
        # Converter ValueErrors are user-facing; avoid raw decompression errors.
        # Only our controlled converter errors may be exposed. Pandas and
        # archive/parser exceptions can otherwise include source identifiers.
        safe_prefixes = (
            "Archive exceeds safety limits", "An archive member exceeds", "Activity span exceeds",
            "No valid timestamped activity", "No Fitbit Activity Level CSVs", "No Garmin FIT Monitoring",
            "Garmin FIT data exceed", "Nested archive exceeds", "FIT file exceeds",
            "Mixed vendor archive", "Unsupported export", "Fewer than two valid activity minutes",
            "Invalid FIT header", "Truncated", "FIT record references undefined", "Invalid FIT architecture",
            "Compressed timestamp lacks reference",
        )
        # Every matching error in our converter is a static string; never
        # return exception-derived text with unexpected multiline context.
        message = str(exc)
        detail = message if isinstance(exc, ValueError) and message.startswith(safe_prefixes) and len(message) < 180 and "\n" not in message else "Unable to read this ZIP/FIT export; check the file format, schema, size or encryption."
        return {"http_status": 400, "content": {"detail": detail}}
    except Exception:
        return {"http_status": 500, "content": {"detail": "Consumer wearable conversion could not complete. Check the export or use the local converter."}}
    finally:
        # Redundant with the job-manager cleanup, so conversion does not keep
        # the account archive even before the completed status is published.
        with contextlib.suppress(OSError):
            source.unlink()


@router.get("/api/jobs/consumer-wearable/convert")
def consumer_wearable_capabilities():
    """Check the exact upload path without uploading a wearable archive."""
    return JSONResponse(
        content={"ok": True, "consumer_wearable_import": True,
                 "converter_version": CONVERTER_VERSION,
                 "consumer_sensor_analysis": True,
                 "max_upload_bytes": MAX_UPLOAD_BYTES,
                 "supported_extensions": [".zip", ".fit"],
                 "runtime": job_runtime_info()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/jobs/consumer-wearable/convert")
def start_consumer_wearable_conversion(
    file: UploadFile = File(...),
    utcOffset: str = Form("+00:00"),
    garminMode: str = Form("observed"),
    jobId: Optional[str] = Form(None),
):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".zip", ".fit"}:
        return JSONResponse(status_code=400, content={"detail": "Upload an original Garmin Connect ZIP/FIT or Fitbit Google Takeout ZIP."})
    try:
        offset_zone(utcOffset)
        if garminMode not in ("observed", "bounded"):
            raise ValueError("Choose observed or bounded Garmin activity.")
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc)})
    job_id = None
    directory = None
    try:
        # Do not record the account-export filename, which can be identifying.
        job_id, directory = create_job_record("consumer_wearable_conversion", requested_job_id=jobId,
            request_id=jobId, source_file_name="consumer wearable export")
        source = directory / "inputs" / f"source{suffix}"
        size = 0
        with source.open("wb") as handle:
            file.file.seek(0)
            while True:
                chunk = file.file.read(1024**2)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise ValueError("Online export conversion is limited to 100 MiB compressed. Use the local converter or split by recording date.")
                handle.write(chunk)
        if not size:
            raise ValueError("The selected file is empty.")
        submit_job(job_id, lambda: _worker(job_id, source, directory, utcOffset, garminMode))
        return JSONResponse(status_code=202, content={"ok": True, "job_id": job_id,
            "request_id": job_id, "status": "queued", "status_url": f"/api/jobs/{job_id}", "runtime": job_runtime_info()})
    except Exception as exc:
        if directory is not None:
            shutil.rmtree(directory / "inputs", ignore_errors=True)
        if job_id is not None:
            with contextlib.suppress(Exception):
                update_job(job_id, status="failed", message="Consumer wearable upload failed.", finished_at=datetime.now(timezone.utc).isoformat())
        return JSONResponse(status_code=400 if isinstance(exc, ValueError) else 500,
            content={"detail": str(exc) if isinstance(exc, ValueError) else "Could not start consumer wearable conversion."})


@router.get("/api/jobs/{job_id}/consumer-wearable/{artifact}")
def download_consumer_wearable_artifact(job_id: str, artifact: str):
    record = get_job(job_id)
    if artifact not in ARTIFACT_FILENAMES or not record or record.get("job_type") != "consumer_wearable_conversion" or record.get("status") != "completed":
        raise HTTPException(status_code=404, detail="Completed wearable conversion is unavailable or expired.")
    path = get_job_artifact_path(job_id, ARTIFACT_FILENAMES[artifact])
    if path is None:
        raise HTTPException(status_code=404, detail="Converted wearable file is unavailable or expired.")
    content = (get_job_result(job_id) or {}).get("content") or {}
    filename = (ARTIFACT_FILENAMES["sensors"] if artifact == "sensors" else
                content.get("file_name" if artifact == "activity" else "coverage_file_name") or ARTIFACT_FILENAMES[artifact])
    return FileResponse(path, media_type="application/zip" if artifact == "sensors" else "text/csv",
                        filename=filename, headers={"Cache-Control": "no-store"})
