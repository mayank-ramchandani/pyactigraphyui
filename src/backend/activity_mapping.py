"""Shared activity-basis helpers for actigraphy and raw accelerometer inputs.

The recommended ``auto`` mode keeps a device/source activity series when the
file already contains one, and uses an epoch-level accelerometer ``acc`` series
for raw tri-axial inputs. ``mad``, ``enmo``, proportional-integrating mode
(PIM), zero-crossing mode (ZCM), and time above threshold (TAT) remain
available as explicit alternatives.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .raw_signal_processing import normalize_raw_signal_settings


ACTIVITY_MAPPING_OPTIONS: Dict[str, Dict[str, Any]] = {
    "auto": {
        "label": "Recommended source / processed `acc`",
        "units": None,
        "description": (
            "Use the file's source/device activity when it exists; otherwise use the "
            "epoch-level accelerometer-processed `acc` signal for raw X/Y/Z recordings."
        ),
    },
    "accelerometer": {
        "label": "Processed acceleration (`acc` basis)",
        "units": "mg",
        "description": (
            "Use the Oxford accelerometer `acc` column when available, or the memory-safe "
            "compatible processed-acceleration path for supported raw recordings."
        ),
    },
    "original": {
        "label": "Source / device activity",
        "units": None,
        "description": "Use an activity/count series already supplied by the file or native reader.",
    },
    "mad": {
        "label": "MAD",
        "units": "mg",
        "description": "Mean amplitude deviation of vector magnitude within each epoch.",
    },
    "enmo": {
        "label": "ENMO",
        "units": "mg",
        "description": "Epoch mean of positive Euclidean Norm Minus One from calibrated vector magnitude.",
    },
    "pim": {
        "label": "PIM",
        "units": "mg·s/epoch",
        "description": "Proportional-integrating mode: integral of absolute dynamic vector magnitude within each epoch.",
    },
    "zcm": {
        "label": "ZCM",
        "units": "crossings/epoch",
        "description": "Zero-crossing mode: level crossings of a positive threshold in gravity-normalized vector magnitude.",
    },
    "tat": {
        "label": "TAT",
        "units": "s/epoch",
        "description": "Time above threshold in gravity-normalized vector magnitude within each epoch.",
    },
}


_ALIASES = {
    "": "auto",
    "default": "auto",
    "recommended": "auto",
    "automatic": "auto",
    "source_or_acc": "auto",
    "native": "original",
    "device": "original",
    "device_activity": "original",
    "original_activity": "original",
    "acc": "accelerometer",
    "processed_acc": "accelerometer",
    "accelerometer_acc": "accelerometer",
    "accelerometer_processed": "accelerometer",
    "enmo_mg": "enmo",
    "euclidean_norm_minus_one": "enmo",
    "mean_amplitude_deviation": "mad",
    "mad_mg": "mad",
    "proportional_integrating_mode": "pim",
    "proportionalintegratingmode": "pim",
    "pim_mg_s": "pim",
    "zero_crossing_mode": "zcm",
    "zerocrossingmode": "zcm",
    "zero_crossings": "zcm",
    "time_above_threshold": "tat",
    "timeabovethreshold": "tat",
    "tat_seconds": "tat",
}


def normalize_activity_mapping(value: Any) -> str:
    text = str(value or "auto").strip().lower()
    text = _ALIASES.get(text, text)
    if text not in ACTIVITY_MAPPING_OPTIONS:
        supported = ", ".join(ACTIVITY_MAPPING_OPTIONS)
        raise ValueError(f"Unsupported activity mapping '{value}'. Supported values: {supported}.")
    return text


def normalize_activity_signal_settings(value: Any, activity_mapping: Any = "auto") -> Dict[str, Any]:
    """Validate metric-specific raw-signal options from API or UI payloads."""
    mapping = normalize_activity_mapping(activity_mapping)
    payload = value if isinstance(value, dict) else {}
    method = str(payload.get("thresholdMethod") or payload.get("threshold_method") or "adaptive").strip().lower()
    if method == "custom":
        method = "fixed"
    if method not in {"adaptive", "fixed"}:
        raise ValueError("Threshold method must be 'adaptive' or 'fixed'.")

    threshold_value = payload.get("thresholdMg", payload.get("threshold_mg"))
    threshold_mg = None
    if threshold_value not in (None, ""):
        try:
            threshold_mg = float(threshold_value)
        except (TypeError, ValueError) as exc:
            raise ValueError("The activity threshold must be a number in mg.") from exc
        if threshold_mg < 0:
            raise ValueError("The activity threshold must be zero or greater.")
    if mapping in {"zcm", "tat"} and method == "fixed" and threshold_mg is None:
        raise ValueError(f"{mapping.upper()} fixed-threshold mode requires a threshold in mg.")

    epoch_requested = payload.get("epochSeconds", payload.get("epoch_seconds", 30))
    try:
        epoch_seconds = int(epoch_requested)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("Raw activity epoch length must be 5, 10, 15, 30 or 60 seconds.") from exc
    if epoch_seconds not in (5, 10, 15, 30, 60):
        raise ValueError("Raw activity epoch length must be 5, 10, 15, 30 or 60 seconds.")
    raw_signal = normalize_raw_signal_settings(payload.get("rawSignal", payload.get("raw_signal")))
    if raw_signal["enabled"] and mapping == "original":
        raise ValueError("Custom raw-acceleration processing cannot be applied to original device activity/counts. Select a raw-derived activity representation.")
    if raw_signal["enabled"] and mapping == "enmo" and raw_signal["normalization"] != "positive_deviation":
        raise ValueError("ENMO requires positive (magnitude − 1 g) normalization. Select that normalization or use processed acceleration for another custom signal.")
    nonwear_method = str(payload.get("nonwearMethod", payload.get("nonwear_method", "van_hees"))).lower()
    if nonwear_method not in {"van_hees", "actipy_inspired", "choi", "troiano", "none"}:
        raise ValueError("Unknown non-wear method.")
    return {
        "nonwear_method": nonwear_method,
        "count_input_confirmed": payload.get("countInputConfirmed", payload.get("count_input_confirmed", False)) is True,
        "epoch_seconds": epoch_seconds,
        "raw_signal": raw_signal,
        "threshold_method": method,
        "threshold_mg": threshold_mg,
        "input_signal": "unfiltered_abs_vm_minus_1g_mg",
        "filtering": "none",
    }


def mapping_metadata(requested: Any, resolved: Optional[str] = None, **extra: Any) -> Dict[str, Any]:
    requested_norm = normalize_activity_mapping(requested)
    resolved_norm = normalize_activity_mapping(resolved or requested_norm)
    option = ACTIVITY_MAPPING_OPTIONS[resolved_norm]
    payload: Dict[str, Any] = {
        "requested": requested_norm,
        "resolved": resolved_norm,
        "label": option["label"],
        "units": option.get("units"),
        "description": option.get("description"),
    }
    payload.update(extra)
    return payload


def attach_mapping_metadata(raw: Any, metadata: Dict[str, Any]) -> Any:
    """Attach activity-basis details to pyActigraphy and lightweight raw objects."""
    try:
        raw._ui_activity_mapping = metadata.get("resolved")
        raw._ui_activity_mapping_requested = metadata.get("requested")
        raw._ui_activity_units = metadata.get("units")
        raw._ui_activity_mapping_metadata = metadata
    except Exception:
        pass

    existing = getattr(raw, "metadata", None)
    if isinstance(existing, dict):
        existing["activity_mapping"] = metadata
    return raw


def raw_mapping_metadata(raw: Any) -> Dict[str, Any]:
    details = getattr(raw, "_ui_activity_mapping_metadata", None)
    if isinstance(details, dict):
        return details

    metadata = getattr(raw, "metadata", None)
    if isinstance(metadata, dict) and isinstance(metadata.get("activity_mapping"), dict):
        return metadata["activity_mapping"]

    resolved = getattr(raw, "_ui_activity_mapping", None) or "original"
    requested = getattr(raw, "_ui_activity_mapping_requested", None) or resolved
    try:
        return mapping_metadata(requested, resolved)
    except Exception:
        return mapping_metadata("auto", "original")
