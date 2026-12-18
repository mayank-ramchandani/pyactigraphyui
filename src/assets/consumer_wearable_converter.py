#!/usr/bin/env python3
"""Local, privacy-conscious converter for Fitbit Takeout and Garmin Connect exports.

Requires pandas. Never extracts archive members to disk, never connects to the
network, and only exports allowlisted sensor/summary fields. See documentation.
"""
import argparse
import io
import json
import re
import zipfile
from collections import Counter
from datetime import timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

FIT_EPOCH = pd.Timestamp("1989-12-31", tz="UTC")
MAX_MEMBER = 512 * 1024**2
MAX_TOTAL = 2 * 1024**3
MAX_MINUTES = 366 * 24 * 60
SERVER_MAX_EXPANDED = 512 * 1024**2
SERVER_MAX_MEMBER = 128 * 1024**2
CONVERTER_VERSION = "2.1"
LEVELS = {"SEDENTARY": 0, "LIGHTLY_ACTIVE": 1, "MODERATELY_ACTIVE": 2, "VERY_ACTIVE": 3}


def checked_members(z, max_total=MAX_TOTAL, max_member=MAX_MEMBER):
    members = [m for m in z.infolist() if not m.is_dir()]
    if len(members) > 20000 or sum(m.file_size for m in members) > max_total:
        raise ValueError("Archive exceeds safety limits; split the export by date.")
    if any(m.file_size > max_member for m in members):
        raise ValueError("An archive member exceeds the permitted size; split the export.")
    return members


def offset_zone(value):
    if not re.fullmatch(r"[+-]\d{2}:\d{2}", value):
        raise ValueError("Use a fixed offset such as +00:00 or -05:00.")
    hh, mm = map(int, value[1:].split(":"))
    if hh > 14 or mm > 59 or (hh == 14 and mm):
        raise ValueError("Invalid UTC offset.")
    return timezone(timedelta(minutes=(hh * 60 + mm) * (-1 if value[0] == "-" else 1)))


def utc_times(values):
    # Source uses ISO timestamps with explicit UTC offsets. Parsing scalar ISO
    # entries avoids pandas 1.x/2.x mixed fractional-second differences.
    opts = {"format": "mixed"} if int(pd.__version__.split(".")[0]) >= 2 else {}
    return pd.to_datetime(values, errors="coerce", utc=True, **opts)


def load_csv_group(z, members, folder, columns):
    pattern = f"/Physical Activity_GoogleData/{folder}/"
    chunks = []
    for m in members:
        if pattern in "/" + m.filename and m.filename.lower().endswith(".csv"):
            with z.open(m) as f:
                frame = pd.read_csv(f, usecols=lambda c: c in columns, low_memory=False)
            if columns[0] in frame:
                chunks.append(frame)
    if not chunks:
        return pd.DataFrame(columns=columns)
    x = pd.concat(chunks, ignore_index=True)
    x["timestamp"] = utc_times(x["timestamp"])
    return x.dropna(subset=["timestamp"]).drop_duplicates().sort_values("timestamp")


def write_csv(df, out, filename):
    df.to_csv(out / filename, index=False)


def minute_index(times):
    times = pd.DatetimeIndex(times).dropna()
    if len(times) == 0:
        raise ValueError("No valid timestamped activity observations.")
    first, last = times.min().floor("min"), times.max().floor("min")
    if (last - first).total_seconds() / 60 >= MAX_MINUTES:
        raise ValueError("Activity span exceeds 366 days; split export before conversion.")
    return pd.date_range(first, last, freq="min")


def unique_values(frame, col):
    """Conflicting values at one timestamp become missing, not arbitrary choices."""
    g = frame.groupby("timestamp")[col]
    return g.first().where(g.nunique() == 1)


def proxy_export(series, status, out, filename, offset, extra=None, reconstruction_limit=0):
    zone = offset_zone(offset)
    idx = series.index
    local = idx.tz_convert(zone).tz_localize(None)
    frame = pd.DataFrame({
        "timestamp": local.strftime("%Y-%m-%dT%H:%M:%S"),
        "consumer_activity_proxy": series.to_numpy(),
        "observation_status": status.reindex(idx).fillna("missing").to_numpy(),
        "timestamp_utc": idx.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "consumer_device": "fitbit" if filename.startswith("fitbit") else "garmin",
        "consumer_conversion_method": ("fitbit_binary_classification" if filename.startswith("fitbit") else
                                       "garmin_bounded_binary_intensity" if "_bounded" in filename else "garmin_observed_binary_intensity"),
        "consumer_utc_offset": offset,
        "consumer_reconstruction_limit_minutes": reconstruction_limit,
        "consumer_converter_version": CONVERTER_VERSION,
    })
    if extra:
        for k, v in extra.items():
            frame[k] = v.reindex(idx).to_numpy()
    write_csv(frame, out, filename)
    present = series.notna()
    by_day = pd.DataFrame({"date": local.date, "present": present.to_numpy(),
                          "observed": status.reindex(idx).eq("observed").to_numpy(),
                          "inferred": status.reindex(idx).eq("inferred").to_numpy()})
    daily = by_day.groupby("date").agg(minutes_in_grid=("present", "size"),
        analyzable_minutes=("present", "sum"), observed_minutes=("observed", "sum"),
        inferred_minutes=("inferred", "sum")).reset_index()
    daily["missing_minutes"] = daily.minutes_in_grid - daily.analyzable_minutes
    daily["meets_16_hour_coverage"] = daily.analyzable_minutes >= 960
    write_csv(daily, out, filename.replace(".csv", "_daily_qc.csv"))
    return {"file": filename, "grid_minutes": len(idx), "available_minutes": int(present.sum()),
            "observed_minutes": int(status.eq("observed").sum()),
            "inferred_minutes": int(status.eq("inferred").sum()),
            "days_with_16h": int(daily.meets_16_hour_coverage.sum()),
            "utc_start": str(idx[0]), "utc_stop": str(idx[-1]),
            "analysis_fixed_utc_offset": offset}


def fitbit(z, members, out, offset, activity_only=False):
    fields = {
        "Steps": ["timestamp", "steps"],
        "Activity Level": ["timestamp", "level"],
        "Heart Rate": ["timestamp", "beats per minute"],
        "Live Pace": ["timestamp", "steps", "distance millimeters", "altitude gain millimeters"],
        "Micro Stillness": ["timestamp", "still"],
        "Active Energy Burned": ["timestamp", "Kilocalories"],
        "Body Temperature": ["timestamp", "temperature celsius"],
        "Heart Rate Variability": ["timestamp", "root mean square of successive differences milliseconds", "standard deviation milliseconds"],
        "Oxygen Saturation": ["timestamp", "oxygen saturation percentage"],
        "Distance": ["timestamp", "distance"],
        "Daily Heart Rate Variability": ["timestamp", "average heart rate variability milliseconds",
            "non rem heart rate beats per minute", "entropy", "deep sleep root mean square of successive differences milliseconds"],
        "Daily Respiratory Rate": ["timestamp", "breaths per minute"],
        "Daily Sleep Temperature Derivations": ["timestamp", "nightly temperature celsius",
            "baseline temperature celsius", "relative nightly stddev 30d celsius"],
        "Daily Oxygen Saturation": ["timestamp", "average percentage", "lower bound percentage",
            "upper bound percentage", "baseline percentage", "standard deviation percentage"],

    }
    streams = {}
    for folder, cols in fields.items():
        if activity_only and folder not in {"Activity Level", "Steps", "Heart Rate"}:
            continue
        name = folder.lower().replace(" ", "_")
        frame = load_csv_group(z, members, folder, cols)
        if not frame.empty:
            streams[name] = frame
            if not activity_only: write_csv(frame, out, "fitbit_" + name + "_native.csv")
    if "activity_level" not in streams:
        raise ValueError("No Fitbit Activity Level CSVs found. The converter does not assume absent step entries are zero.")
    a = streams["activity_level"].copy()
    a["ordinal"] = a["level"].astype(str).str.strip().str.upper().map(LEVELS)
    # Activity classification is minute-level. Reject unexpected non-minute
    # records rather than silently shift the timing.
    a = a[a.timestamp.eq(a.timestamp.dt.floor("min"))]
    ordinal = unique_values(a, "ordinal")
    idx = minute_index(ordinal.index)
    ordinal = ordinal.reindex(idx)
    binary = ordinal.gt(0).astype(float).where(ordinal.notna())
    statuses = pd.Series(np.where(binary.notna(), "observed", "missing"), index=idx)
    extra = {"fitbit_ordinal_activity": ordinal}
    if "steps" in streams:
        s = streams["steps"].copy()
        s["steps"] = pd.to_numeric(s.steps, errors="coerce")
        s = s[s.timestamp.eq(s.timestamp.dt.floor("min"))]
        extra["reported_steps"] = unique_values(s, "steps").reindex(idx)
    if "heart_rate" in streams:
        h = streams["heart_rate"].copy()
        h["bpm"] = pd.to_numeric(h["beats per minute"], errors="coerce")
        extra["mean_heart_rate_bpm"] = h.groupby(h.timestamp.dt.floor("min")).bpm.mean()
    reports = [proxy_export(binary, statuses, out, "fitbit_activity_proxy.csv", offset, extra)]
    # Device-classified sleep intervals and session durations; no personal IDs.
    sleep_columns = {
        "UserSleeps_": ["sleep_type", "sleep_start", "sleep_end", "start_utc_offset", "end_utc_offset",
                       "minutes_in_sleep_period", "minutes_asleep", "minutes_awake", "minutes_to_fall_asleep", "minutes_after_wake_up"],
        "UserSleepStages_": ["sleep_stage_type", "sleep_stage_start", "sleep_stage_end", "start_utc_offset", "end_utc_offset"],
    }
    for prefix, cols in ({} if activity_only else sleep_columns).items():
        parts = []
        for m in members:
            if Path(m.filename).name.startswith(prefix) and m.filename.endswith(".csv"):
                with z.open(m) as f:
                    parts.append(pd.read_csv(f, usecols=lambda c: c in cols))
        if parts:
            write_csv(pd.concat(parts, ignore_index=True).drop_duplicates(), out, f"fitbit_{prefix.rstrip('_')}_native.csv")
    return {"device": "fitbit", "streams": {k: len(v) for k, v in streams.items()}, "activity_outputs": reports,
            "signal": "Binary Fitbit activity-level classification (0 sedentary; 1 any active classification). No zero-fill or sleep scoring."}


def fit_records(blob):
    """Narrow FIT binary demultiplexer: raw numeric fields, no proprietary assumptions.
    Supports normal/compressed record headers and developer-field skipping.
    Does not implement FIT profile component expansion or CRC validation.
    """
    if len(blob) < 14 or blob[8:12] != b".FIT":
        raise ValueError("Invalid FIT header")
    p = blob[0]
    end = p + int.from_bytes(blob[4:8], "little")
    if p < 12 or end > len(blob) or len(blob) - end not in (0, 2):
        raise ValueError("Truncated or unsupported FIT data size")
    definitions = {}
    timestamp = None
    def take(n):
        nonlocal p
        if p + n > end:
            raise ValueError("Truncated FIT message")
        data = blob[p:p+n]
        p += n
        return data
    while p < end:
        h = take(1)[0]
        compressed = bool(h & 128)
        local = (h >> 5) & 3 if compressed else h & 15
        if not compressed and h & 64:
            definition = take(5)
            if definition[1] not in (0, 1):
                raise ValueError("Invalid FIT architecture")
            order = "big" if definition[1] else "little"
            global_id = int.from_bytes(definition[2:4], order)
            fields = [tuple(take(3)) for _ in range(definition[4])]
            dev = [tuple(take(3)) for _ in range(take(1)[0])] if h & 32 else []
            definitions[local] = global_id, order, fields, dev
            continue
        if local not in definitions:
            raise ValueError("FIT record references undefined message")
        global_id, order, fields, dev = definitions[local]
        values = {}
        if compressed:
            if timestamp is None:
                raise ValueError("Compressed timestamp lacks reference")
            t = (timestamp & ~31) | (h & 31)
            timestamp = t + 32 if t < timestamp else t
            values[253] = timestamp
        for field, size, base in fields:
            if compressed and field == 253:
                continue
            raw = take(size)
            if size in (1, 2, 4, 8) and (base & 31) != 7:
                # Retain unsigned integer encoding. Signed physiological
                # values are decoded by the specific field reader (below).
                values[field] = int.from_bytes(raw, order)
        for _, size, _ in dev:
            take(size)
        if 253 in values and values[253] != 0xffffffff:
            timestamp = values[253]
        yield global_id, values


def garmin(z, members, out, offset, reconstruct_minutes, activity_only=False, direct_fit=None, server_limits=False):
    fit_blobs = [direct_fit] if direct_fit is not None else []
    total_fit_bytes = len(direct_fit) if direct_fit is not None else 0
    nested_expanded = sum(m.file_size for m in members)
    for m in members:
        if m.filename.lower().endswith(".fit"):
            total_fit_bytes += m.file_size
            if server_limits and total_fit_bytes > SERVER_MAX_MEMBER:
                raise ValueError("Garmin FIT data exceed the online conversion limit; use local conversion.")
            fit_blobs.append(z.read(m))
        elif "DI-Connect-Uploaded-Files/" in m.filename and m.filename.lower().endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(z.read(m))) as nested:
                nested_members = checked_members(nested,
                    SERVER_MAX_EXPANDED if server_limits else MAX_TOTAL,
                    SERVER_MAX_MEMBER if server_limits else MAX_MEMBER)
                nested_expanded += sum(child.file_size for child in nested_members)
                if server_limits and nested_expanded > SERVER_MAX_EXPANDED:
                    raise ValueError("Nested archive exceeds the online expanded-size limit; use local conversion.")
                for child in nested_members:
                    if child.filename.lower().endswith(".fit"):
                        total_fit_bytes += child.file_size
                        if server_limits and total_fit_bytes > SERVER_MAX_MEMBER:
                            raise ValueError("Garmin FIT data exceed the online conversion limit; use local conversion.")
                        fit_blobs.append(nested.read(child))
    monitoring, hr, counters, sleep_levels = [], [], [], []
    stress, respiration = [], []
    message_counts = Counter()
    counts = Counter()
    for file_index, blob in enumerate(fit_blobs):
        records = list(fit_records(blob))
        filetype = next((f.get(0) for g, f in records if g == 0), None)
        counts[str(filetype)] += 1
        last = None
        for g, f in records:
            message_counts[str(g)] += 1
            # FIT profile: stress_level (227), sint16 field 0 with
            # stress_level_time in field 1; respiration_rate (297), sint16
            # field 0 scaled by 100, and standard timestamp 253.
            # Negative values are device status/sentinel codes, NOT samples.
            if not activity_only and g in (227, 297):
                t = f.get(1 if g == 227 else 253)
                value = f.get(0)
                if t is not None and 0 < t < 0xffffffff and value is not None and 0 <= value < 32767:
                    if g == 227 and value <= 100:
                        stress.append((t, value))
                    elif g == 297 and value > 0:
                        respiration.append((t, value / 100.0))
            if g == 275 and 253 in f and f.get(0, 255) != 255:
                sleep_levels.append((f[253], f[0]))
            if g not in (55, 103) or filetype not in (15, 28, 32):
                continue
            if 253 in f and f[253] != 0xffffffff:
                last = f[253]
            elif 26 in f and f[26] != 0xffff and last is not None:
                t = (last & ~65535) | f[26]
                last = t + 65536 if t < last else t
            else:
                continue
            if g != 55:
                continue
            if 24 in f and f[24] != 255:
                # FIT field 24: low five bits activity type; high three bits
                # the device's intensity. This is not calibrated acceleration.
                monitoring.append((last, file_index, f[24] & 31, f[24] >> 5))
            if 27 in f and 0 < f[27] < 255:
                hr.append((last, f[27]))
            if 3 in f and f[3] != 0xffffffff:
                typ = f.get(5)
                if typ is None and f.get(24, 255) != 255:
                    typ = f[24] & 31
                counters.append((last, file_index, typ, f[3]))
    def timestamp_frame(rows, cols):
        d = pd.DataFrame(rows, columns=cols)
        d["timestamp"] = FIT_EPOCH + pd.to_timedelta(d.timestamp, unit="s")
        return d.drop_duplicates().sort_values("timestamp")
    m = timestamp_frame(monitoring, ["timestamp", "file_index", "activity_type_code", "intensity_code"])
    h = timestamp_frame(hr, ["timestamp", "heart_rate_bpm"])
    c = timestamp_frame(counters, ["timestamp", "file_index", "activity_type_code", "encoded_cumulative_cycles"])
    if not activity_only:
        write_csv(m, out, "garmin_monitoring_intensity_native.csv")
        write_csv(h, out, "garmin_heart_rate_native.csv")
        write_csv(c, out, "garmin_cycle_counters_native.csv")
        if stress:
            write_csv(timestamp_frame(stress, ["timestamp", "stress_score"]), out, "garmin_stress_native.csv")
        if respiration:
            write_csv(timestamp_frame(respiration, ["timestamp", "breaths_per_minute"]), out, "garmin_respiration_native.csv")
        if sleep_levels:
            write_csv(timestamp_frame(sleep_levels, ["timestamp", "sleep_level_code"]), out, "garmin_sleep_level_codes_native.csv")
        # Vendor summaries are useful independent of the monitoring stream.
        daily_fields = ["calendarDate", "totalSteps", "totalDistanceMeters", "totalKilocalories", "activeKilocalories",
                        "highlyActiveSeconds", "activeSeconds", "moderateIntensityMinutes", "vigorousIntensityMinutes",
                        "minHeartRate", "maxHeartRate", "restingHeartRate", "wellnessStartTimeGmt", "wellnessEndTimeGmt"]
        sleep_fields = ["calendarDate", "sleepStartTimestampGMT", "sleepEndTimestampGMT", "deepSleepSeconds",
                        "lightSleepSeconds", "remSleepSeconds", "awakeSleepSeconds", "unmeasurableSeconds", "awakeCount"]
        for keyword, fields, name in [("UDSFile", daily_fields, "garmin_daily_summaries.csv"), ("sleepData", sleep_fields, "garmin_sleep_summaries.csv")]:
            rows = []
            for member in members:
                if keyword in Path(member.filename).name and member.filename.endswith(".json"):
                    data = json.loads(z.read(member))
                    if isinstance(data, list):
                        rows.extend({key: row.get(key) for key in fields} for row in data if isinstance(row, dict))
            if rows:
                write_csv(pd.DataFrame(rows).drop_duplicates(), out, name)
    if m.empty:
        raise ValueError("No Garmin FIT Monitoring intensity records found.")
    m = m[m.timestamp.eq(m.timestamp.dt.floor("min"))].copy()
    m["binary"] = m.intensity_code.gt(0).astype(float)
    # Distinguish observed motion from non-motion, not intensity magnitude.
    observed = unique_values(m, "binary")
    idx = minute_index(m.timestamp)
    observed = observed.reindex(idx)
    status = pd.Series(np.where(observed.notna(), "observed", "missing"), index=idx)
    hr_minutes = h.groupby(h.timestamp.dt.floor("min")).heart_rate_bpm.mean()
    extra = {"mean_heart_rate_bpm": hr_minutes}
    reports = [proxy_export(observed, status, out, "garmin_activity_proxy_observed.csv", offset, extra)]
    if reconstruct_minutes > 0:
        candidates = {}
        # Non-step intensity messages may be change-only. Propagate binary
        # state solely between two observations in the SAME FIT file, for a
        # bounded interval following a generic/sedentary message, and only
        # with a valid HR observation in that minute. No forward fill of a
        # numerical intensity or an ambulatory state, or across file edges.
        for _, group in m.groupby("file_index"):
            group = group.sort_values("timestamp")
            for (a, b) in zip(group.itertuples(), list(group.itertuples())[1:]):
                delta = (b.timestamp - a.timestamp).total_seconds() / 60
                if a.activity_type_code not in (0, 8) or not 1 < delta <= reconstruct_minutes:
                    continue
                if pd.isna(observed.get(a.timestamp, np.nan)):
                    continue
                for t in pd.date_range(a.timestamp + pd.Timedelta(minutes=1), b.timestamp - pd.Timedelta(minutes=1), freq="min"):
                    if t in hr_minutes.index and t in observed.index and pd.isna(observed[t]):
                        candidates.setdefault(t, set()).add(a.binary)
        augmented = observed.copy()
        aug_status = status.copy()
        explicitly_recorded = set(m.timestamp)
        for t, states in candidates.items():
            if len(states) == 1 and t not in explicitly_recorded:
                augmented[t] = next(iter(states))
                aug_status[t] = "inferred"
        reports.append(proxy_export(augmented, aug_status, out, "garmin_activity_proxy_bounded.csv", offset, extra, reconstruction_limit=reconstruct_minutes))
    return {"device": "garmin", "fit_files": len(fit_blobs), "fit_file_types": dict(counts),
            "monitoring_intensity_rows": len(m), "heart_rate_rows": len(h), "counter_rows": len(c),
            "fit_message_counts": dict(message_counts),
            "activity_outputs": reports, "signal": "Binary Garmin FIT monitoring motion-intensity > 0. Bounded reconstruction is exploratory, HR-supported and explicitly flagged. Encoded cycle counters are retained, not treated as per-minute steps.",
            "max_bounded_reconstruction_gap_minutes": reconstruct_minutes}


# Extensible registry of processed scalar streams. No raw beat intervals are
# available in the tested exports; never calculate HRV from sampled BPM.
# Bounds are schema/physical validity checks, not clinical reference ranges.
SENSOR_STREAMS = (
    ("fitbit_heart_rate_native.csv", "beats per minute", "heart_rate", "Heart rate", "bpm", 0, 255, False),
    ("garmin_heart_rate_native.csv", "heart_rate_bpm", "heart_rate", "Heart rate", "bpm", 0, 255, False),
    ("fitbit_heart_rate_variability_native.csv", "root mean square of successive differences milliseconds",
     "reported_rmssd", "Device-reported HRV (RMSSD)", "ms", 0, None, True),
    ("fitbit_heart_rate_variability_native.csv", "standard deviation milliseconds",
     "reported_hrv_sd", "Device-reported HRV standard deviation", "ms", 0, None, True),
    ("fitbit_oxygen_saturation_native.csv", "oxygen saturation percentage", "spo2", "Oxygen saturation", "%", 0, 100, False),
    ("fitbit_body_temperature_native.csv", "temperature celsius", "temperature", "Device-reported temperature", "°C", None, None, True),
    ("garmin_stress_native.csv", "stress_score", "stress", "Device-reported stress score", "score (0–100)", 0, 100, True),
    ("garmin_respiration_native.csv", "breaths_per_minute", "respiration", "Respiration rate", "breaths/min", 0, None, False),
    ("fitbit_daily_heart_rate_variability_native.csv", "average heart rate variability milliseconds",
        "nightly_rmssd", "Vendor nightly HRV (RMSSD)", "ms", 0, None, True),
    ("fitbit_daily_heart_rate_variability_native.csv", "deep sleep root mean square of successive differences milliseconds",
        "deep_rmssd", "Vendor deep-sleep HRV (RMSSD)", "ms", 0, None, True),
    ("fitbit_daily_heart_rate_variability_native.csv", "non rem heart rate beats per minute",
        "nightly_nonrem_hr", "Vendor non-REM heart rate", "bpm", 0, 255, False),
    ("fitbit_daily_heart_rate_variability_native.csv", "entropy",
        "nightly_ibi_entropy", "Vendor heartbeat-interval entropy", "vendor units", 0, None, True),
    ("fitbit_daily_respiratory_rate_native.csv", "breaths per minute",
        "nightly_respiration", "Vendor nightly respiration rate", "breaths/min", 0, None, False),
    ("fitbit_daily_sleep_temperature_derivations_native.csv", "nightly temperature celsius",
        "nightly_temperature", "Vendor nightly skin temperature", "°C", None, None, True),
    ("fitbit_daily_oxygen_saturation_native.csv", "average percentage",
        "daily_spo2", "Vendor daily oxygen saturation", "%", 0, 100, True),
)

def sensor_summaries(out, offset):
    """Daily descriptive analysis, independent of activity validity.

    Retain timestamps, discard conflicting values at identical timestamps,
    average readings within each observed minute and summarize only those
    minutes. Sample presence is not equivalent to continuous recording/wear.
    No interpolation, no sleep or activity mask, no invented values.
    """
    streams, rows = [], []
    zone = offset_zone(offset)
    for filename, col, key, label, unit, low, high, inclusive in SENSOR_STREAMS:
        if not (out / filename).is_file():
            continue
        frame = pd.read_csv(out / filename)
        if frame.empty or col not in frame or "timestamp" not in frame:
            continue
        frame = frame[["timestamp", col]].copy()
        frame["timestamp"] = utc_times(frame["timestamp"])
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
        ok = frame.timestamp.notna() & np.isfinite(frame[col])
        if low is not None:
            ok &= frame[col].ge(low) if inclusive else frame[col].gt(low)
        if high is not None:
            ok &= frame[col].le(high)
        clean = frame.loc[ok].drop_duplicates()
        native = unique_values(clean, col).dropna()
        if native.empty:
            continue
        is_summary = filename.startswith("fitbit_daily_")
        # Vendor daily/nightly summaries are records, not sampled minutes.
        values = native.sort_index() if is_summary else native.groupby(native.index.floor("min")).mean().sort_index()
        local = values.index.tz_convert(zone)
        if (local[-1] - local[0]).total_seconds() > MAX_MINUTES * 60:
            raise ValueError("Activity span exceeds 366 days; split export before conversion.")
        dates = pd.date_range(local[0].date(), local[-1].date(), freq="D")
        by_day = values.groupby(local.date)
        daily = by_day.agg(["count", "mean", "median", "min", "max", "std"]).reindex(dates.date)
        daily["count"] = daily["count"].fillna(0).astype(int)
        daily = daily.round(4)
        def number(value):
            return None if pd.isna(value) else float(value)
        overall = {
            "id": key, "label": label, "unit": unit, "source_file": filename,
            "source_column": col, "native_valid_timestamps": int(len(native)),
            "kind": "vendor_summary" if is_summary else "minute_samples",
            "observed_minutes": None if is_summary else int(len(values)),
            "days_with_16h_sample_presence": None if is_summary else int(daily["count"].ge(960).sum()),
            "utc_start": values.index[0].isoformat(), "utc_stop": values.index[-1].isoformat(),
            "mean": number(round(values.mean(), 4)), "median": number(round(values.median(), 4)),
            "min": number(round(values.min(), 4)), "max": number(round(values.max(), 4)),
            "sd": number(round(values.std(), 4)),
            "constant_signal": bool(values.nunique() == 1 and len(values) > 1),
            "daily": [],
        }
        for date, d in daily.iterrows():
            row = {"date": str(date), "observed_minutes": None if is_summary else int(d["count"]),
                   "summary_records": int(d["count"]) if is_summary else None,
                   **{name: number(d[name]) for name in ("mean", "median", "min", "max", "std")}}
            overall["daily"].append(row)
            rows.append({"sensor": key, "unit": unit, "kind": overall["kind"], **row})
        streams.append(overall)
    # Fixed columns allow a valid empty export.
    pd.DataFrame(rows, columns=["sensor","unit","kind","date","observed_minutes","summary_records","mean","median","min","max","std"]).to_csv(
        out / "consumer_sensor_daily.csv", index=False)
    return streams


def convert(archive, out, offset="+00:00", reconstruct_minutes=30, activity_only=False, server_limits=False):
    server_limits = server_limits or activity_only
    offset_zone(offset)
    if not 0 <= reconstruct_minutes <= 60:
        raise ValueError("Reconstruction limit must be between 0 and 60 minutes.")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Output directory must be empty to avoid mixing recordings.")
    archive = Path(archive)
    if archive.suffix.lower() == ".fit":
        if archive.stat().st_size > (SERVER_MAX_MEMBER if server_limits else MAX_MEMBER):
            raise ValueError("FIT file exceeds the conversion limit.")
        report = garmin(None, [], out, offset, reconstruct_minutes, activity_only, archive.read_bytes(), server_limits)
    else:
        with zipfile.ZipFile(archive) as z:
            members = checked_members(z,
                SERVER_MAX_EXPANDED if server_limits else MAX_TOTAL,
                SERVER_MAX_MEMBER if server_limits else MAX_MEMBER)
            is_fitbit = any("/Physical Activity_GoogleData/" in "/" + m.filename for m in members)
            is_garmin = any(m.filename.lower().endswith(".fit") or "DI-Connect-Uploaded-Files/" in m.filename for m in members)
            if is_fitbit and is_garmin:
                raise ValueError("Mixed vendor archive: upload each original export separately.")
            if is_fitbit:
                report = fitbit(z, members, out, offset, activity_only)
            elif is_garmin:
                report = garmin(z, members, out, offset, reconstruct_minutes, activity_only, server_limits=server_limits)
            else:
                raise ValueError("Unsupported export; expected Fitbit Google Takeout or Garmin Connect FIT archive.")
    if not activity_only:
        report["sensor_streams"] = sensor_summaries(out, offset)
    report["converter_version"] = CONVERTER_VERSION
    report["analysis_fixed_utc_offset"] = offset
    report["missing_data"] = "Missing epochs remain blank; actual zeros only from recorded state or separately flagged bounded inference. HR availability is supporting evidence, not certified wear."
    (out / "conversion_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--utc-offset", default="+00:00", help="Fixed offset for the analysis clock, e.g. --utc-offset=-05:00; default UTC")
    p.add_argument("--garmin-reconstruct", type=int, default=30,
                   help="Maximum bounded reconstruction gap in minutes (0 to disable; default 30). Use observed-only file for strict analysis.")
    a = p.parse_args()
    print(json.dumps(convert(a.archive, a.out, a.utc_offset, a.garmin_reconstruct), indent=2))


if __name__ == "__main__":
    main()
