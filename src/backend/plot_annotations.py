"""Display annotations independent of analytical exclusion settings."""
from typing import Any
import pandas as pd


def plot_support_intervals(raw: Any, settings=None):
    settings = settings if isinstance(settings, dict) else {}
    excluded = bool((settings.get('masking') or {}).get('respectNonwear', True))
    summary = getattr(raw, '_ui_nonwear_summary', None) or {}
    series = getattr(raw, 'raw_data', None)
    if not isinstance(series, pd.Series):
        series = getattr(raw, 'data', None)
    index = getattr(series, 'index', None)
    tz = getattr(index, 'tz', None)
    nonwear = []
    for interval in getattr(raw, '_ui_nonwear_intervals', []) or []:
        try:
            a, b = pd.Timestamp(interval['start']), pd.Timestamp(interval['stop'])
            # Match the detector wear-mask timezone handling, not browser-local assumptions.
            if isinstance(index, pd.DatetimeIndex):
                def align(t):
                    if tz is not None and t.tzinfo is None: return t.tz_localize(tz)
                    if tz is None and t.tzinfo is not None: return t.tz_localize(None)
                    return t.tz_convert(tz) if tz is not None else t
                a, b = align(a), align(b)
            if pd.isna(a) or pd.isna(b) or b <= a: continue
            nonwear.append({**interval, 'start':a.isoformat(), 'stop':b.isoformat(),
                            'method':interval.get('method') or summary.get('method'),
                            'source':interval.get('source') or 'algorithm', 'excluded':excluded})
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
    return {'masking':getattr(raw, '_ui_mask_intervals', []) or [],
            'sleepDiary':getattr(raw, '_ui_diary_intervals', []) or [],
            'startStop':getattr(raw, '_ui_start_stop_intervals', []) or [],
            'nonwear':nonwear}
