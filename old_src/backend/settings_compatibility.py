"""Technical metadata for portable settings; no recording identifiers or dates."""
from typing import Any, Callable, Optional
import math
import pandas as pd
from .activity_mapping import raw_mapping_metadata

def _positive(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (ValueError, TypeError, OverflowError):
        return None

def settings_compatibility_profile(raw: Any, reader_type: str, native_rate_lookup: Callable[[Any], Optional[float]]) -> dict:
    """Only technical metadata; never include a recording name or time range."""
    mapping = raw_mapping_metadata(raw)
    source = mapping.get("source", "")
    xyz = getattr(raw, "_ui_tabular_xyz_info", None) or {}
    if source == "consumer_wearable_binary_proxy":
        provenance = mapping.get("consumer_provenance") or {}
        # Distinguish vendor/method/clock for reusable protocols; no personal IDs.
        source = ":".join([source, *(str(provenance.get(key, "unknown")) for key in (
            "consumer_device", "consumer_conversion_method", "consumer_utc_offset",
            "consumer_reconstruction_limit_minutes", "consumer_converter_version"))])
    is_raw = bool(xyz) or source in {
        "actipy_raw_axes", "pygt3x_streaming_raw_axes", "direct_geneactiv_streaming_acc",
        "csv_xyz_unautomatically_calibrated",
    }
    if is_raw:
        rate = _positive(mapping.get("native_sample_rate_hz")) or _positive(native_rate_lookup(raw))
        if rate is None and xyz.get("estimated_sample_seconds"):
            rate = 1.0 / float(xyz["estimated_sample_seconds"])
        rate_kind = "native"
    else:
        # Already aggregated input: use its original activity epoch, not a
        # device's acquisition rate that cannot be reconstructed from counts.
        try:
            seconds = pd.Timedelta(raw.frequency).total_seconds()
            rate = 1.0 / seconds if seconds > 0 else None
        except (ValueError, TypeError, AttributeError, ZeroDivisionError):
            rate = None
        rate_kind = "input_epoch"
    metadata = getattr(raw, "metadata", None) or {}
    columns = (metadata.get("detected_mapping") or {}) if isinstance(metadata, dict) else {}
    if not isinstance(columns, dict):
        columns = {}
    columns = {key: columns[key] for key in ("timestamp_col", "time_col", "activity_col", "light_col", "temperature_col", "nonwear_col") if columns.get(key)}
    if xyz:
        axes = xyz.get("axis_columns") or []
        if isinstance(axes, (list, tuple)):
            columns.update(dict(zip(("x_col", "y_col", "z_col"), axes)))
        elif isinstance(axes, dict):
            columns.update({str(k): str(v) for k, v in axes.items()})
    return {"reader": reader_type, "representation": "raw_xyz" if is_raw else "epoch_activity",
            "rate_kind": rate_kind, "rate_hz": _positive(rate), "activity_basis": mapping.get("resolved"),
            "activity_unit": mapping.get("units"), "source_unit": xyz.get("input_unit") or mapping.get("source_unit") or ("g" if is_raw else None),
            "columns": columns, "representation_source": source or None}


