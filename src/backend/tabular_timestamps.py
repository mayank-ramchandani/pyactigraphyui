"""Parse ISO year-first timestamps without changing legacy DMY formats."""
import pandas as pd


def parse_tabular_timestamps(values):
    text = values.astype("string").str.strip()
    iso = text.str.match(r"^\d{4}-\d{2}-\d{2}(?:[ T]|$)", na=False)
    # pandas >=2 enforces one inferred format; mixed supports fractional
    # seconds, date/time separators and per-record ISO offsets.
    opts = {"format": "mixed"} if int(pd.__version__.split(".")[0]) >= 2 else {}
    if iso.all():
        return pd.to_datetime(text, errors="coerce", dayfirst=False, **opts)
    if not iso.any():
        return pd.to_datetime(text, errors="coerce", dayfirst=True, **opts)
    # Preserve row order in mixed legacy/ISO files. Mixed aware/naive or
    # incompatible zones are intentionally not converted to local time.
    parsed = pd.concat([
        pd.to_datetime(text[iso], errors="coerce", dayfirst=False, **opts),
        pd.to_datetime(text[~iso], errors="coerce", dayfirst=True, **opts),
    ]).reindex(values.index)
    return parsed
