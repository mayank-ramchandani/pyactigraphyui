"""Streaming GGIR-*inspired* triaxial non-wear screening (not a GGIR port).

Uses native calibrated XYZ samples (in g), four consecutive 15-minute blocks
per 60-minute test, with minimum sample coverage, two qualifying axes and
no imputation of missing samples. GGIR has brand-specific thresholds and extra
post-processing; comparisons to GGIR QC remain essential.

Crespo and Roenneberg detect rest/sleep, NOT non-wear.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

WINDOW_SECONDS = 3600
STEP_SECONDS = 900
DEFAULT_SD_G = 0.013
DEFAULT_RANGE_G = 0.050


@dataclass
class _Moments:
    n: int
    total: np.ndarray
    squared: np.ndarray
    minimum: np.ndarray
    maximum: np.ndarray


class TriaxialNonwear:
    """Bounded-memory sample-level summaries; requires known native rate in Hz.

    Conservative AND criterion per axis. This intentionally does not claim to
    replicate GGIR's post-processing or model-specific parameterization.
    """

    def __init__(self, sd_g=DEFAULT_SD_G, range_g=DEFAULT_RANGE_G, min_coverage=0.9,
                 approach="central", min_axes=2, window_blocks=4, axis_rule="and", stride_blocks=1):
        if approach not in {"central", "full"}:
            raise ValueError("Non-wear approach must be central (GGIR 2013-like) or full (2023-like)")
        self.sd_g, self.range_g = float(sd_g), float(range_g)
        self.min_coverage = float(min_coverage)
        self.approach = approach
        self.min_axes = int(min_axes)
        self.window_blocks = int(window_blocks)
        self.axis_rule = axis_rule
        self.stride_blocks = int(stride_blocks)
        self.blocks: dict[int, _Moments] = {}
        self.sample_rates: list[float] = []
        self.n_samples = 0

    def add(self, xyz: np.ndarray, start_seconds: float, sample_rate_hz: float) -> None:
        xyz = np.asarray(xyz, dtype=np.float64)
        rate = float(sample_rate_hz)
        if xyz.ndim != 2 or xyz.shape[1] != 3 or rate <= 0 or not len(xyz):
            return
        finite = np.all(np.isfinite(xyz), axis=1)
        secs = start_seconds + np.arange(len(xyz), dtype=np.float64) / rate
        buckets = np.floor(secs / STEP_SECONDS).astype(np.int64)
        cuts = np.r_[0, np.flatnonzero(np.diff(buckets))+1, len(buckets)]
        for a, b in zip(cuts[:-1], cuts[1:]):
            key = buckets[a]
            part = xyz[a:b][finite[a:b]]
            if not len(part):
                continue
            old = self.blocks.get(int(key))
            total = np.sum(part, axis=0)
            squared = np.sum(part * part, axis=0)
            minimum = np.min(part, axis=0)
            maximum = np.max(part, axis=0)
            if old:
                old.n += len(part)
                old.total += total
                old.squared += squared
                old.minimum = np.minimum(old.minimum, minimum)
                old.maximum = np.maximum(old.maximum, maximum)
            else:
                self.blocks[int(key)] = _Moments(len(part), total, squared, minimum, maximum)
            self.n_samples += len(part)
        if not self.sample_rates or abs(self.sample_rates[-1] - rate) > 0.01:
            self.sample_rates.append(rate)

    def finish(self) -> dict[str, Any]:
        flags: set[int] = set()
        windows_checked = 0
        candidate_windows = 0
        skipped_coverage = 0
        qualifying_windows = 0
        screened_samples = 0
        rate = float(np.median(self.sample_rates)) if self.sample_rates else None
        if rate:
            for key in sorted(self.blocks):
                if key % self.stride_blocks: continue
                candidate_windows += 1
                pieces = [self.blocks.get(key + j) for j in range(self.window_blocks)]
                if any(p is None for p in pieces):
                    skipped_coverage += 1
                    continue
                n = sum(p.n for p in pieces)
                if n < self.min_coverage * self.window_blocks * STEP_SECONDS * rate:
                    skipped_coverage += 1
                    continue
                total = sum((p.total for p in pieces), np.zeros(3))
                squared = sum((p.squared for p in pieces), np.zeros(3))
                lo = np.minimum.reduce([p.minimum for p in pieces])
                hi = np.maximum.reduce([p.maximum for p in pieces])
                sd = np.sqrt(np.maximum(squared / n - (total / n) ** 2, 0))
                windows_checked += 1
                screened_samples += n
                low_sd=sd < self.sd_g; low_range=(hi-lo)<self.range_g
                qualifies=(np.count_nonzero(low_sd)>=self.min_axes or np.count_nonzero(low_range)>=self.min_axes) if self.axis_rule=="or" else np.count_nonzero(low_sd & low_range)>=self.min_axes
                if qualifies:
                    qualifying_windows += 1
                    # Central 15m block or entire 60m; require measured coverage.
                    for candidate in ([key + 1] if self.approach == "central" else list(range(key,key+self.window_blocks))):
                        flags.add(candidate)
        intervals = [
            {"start": pd.Timestamp(int(key * STEP_SECONDS), unit="s").isoformat(),
             "stop": pd.Timestamp(int((key + 1) * STEP_SECONDS), unit="s").isoformat()}
            for key in sorted(flags)
        ]
        return {"method": "triaxial_sd_range_60m_15m_ggir_inspired", "approach": self.approach,
                "sd_threshold_g": self.sd_g, "range_threshold_g": self.range_g,
                "min_axes": self.min_axes, "minimum_coverage": self.min_coverage,
                "native_sample_rate_hz": rate, "windows_checked": windows_checked,
                "native_samples_screened": self.n_samples, "nonwear_intervals": intervals,
                "candidate_windows": candidate_windows, "windows_skipped_coverage": skipped_coverage,
                "qualifying_windows": qualifying_windows, "window_minutes": self.window_blocks * STEP_SECONDS / 60,
                "step_minutes": self.stride_blocks * STEP_SECONDS / 60, "axis_rule": self.axis_rule,
                "sample_count_in_tested_windows": screened_samples,
                "limitations": "Approximation, not GGIR-identical: no GGIR brand calibration, "
                               "surrounded-wear rule, epoch imputation or full 2013/2023 refinements."}



class VanHeesNonwear(TriaxialNonwear):
    """Original 30-minute SD/range rule (3 mg or 50 mg on >=2 axes).

    Nonoverlapping clock-aligned windows, 90% coverage guard. This is an
    operational variant, not a replication of GGIR's modern postprocessing.
    """
    def __init__(self):
        super().__init__(sd_g=.003, range_g=.050, approach='full',window_blocks=2,axis_rule='or',stride_blocks=2)
    def finish(self):
        result=super().finish()
        result.update(method='van_hees_30m_sd_or_range',window_minutes=30,step_minutes=30,
            limitations='Van Hees 30-minute operational variant: SD <3 mg OR range <50 mg on at least two axes; 90% observed coverage. Not a GGIR-identical implementation.')
        return result

class ActipyInspiredNonwear:
    """Streaming adaptation of ActiPy 3.6.1 stationary-bout detection.

    Recording-origin 10 s bins, sample SD <15 mg on ALL three axes, and
    >=90 min contiguous stationary bins. Missing/undercovered bins break bouts.
    Unlike upstream, no forward filling, calibration or low-pass preprocessing,
    and all complete qualifying bins are included in half-open intervals.
    Only the current bin and current stationary run are kept in memory.
    """
    method = 'actipy_inspired_10s_90m'
    def __init__(self):
        self.origin = None
        self.key = None
        self.n = 0
        self.total = np.zeros(3)
        self.squared = np.zeros(3)
        self.rate = None
        self.run_start = None
        self.run_end = None
        self.intervals = []
        self.checked = self.skipped = self.stationary = self.samples = 0
        self.longest_run = 0

    def _close_run(self):
        if self.run_start is not None:
            length = (self.run_end - self.run_start + 1) * 10
            self.longest_run = max(self.longest_run, length)
            if length >= 90 * 60:
                self.intervals.append({
                    'start': pd.Timestamp(self.origin + self.run_start*10, unit='s').isoformat(),
                    'stop': pd.Timestamp(self.origin + (self.run_end+1)*10, unit='s').isoformat(),
                })
        self.run_start = self.run_end = None

    def _close_bin(self):
        if self.key is None:
            return
        if self.n < max(2, .9 * 10 * self.rate):
            self.skipped += 1
            self._close_run()
        else:
            self.checked += 1
            variance = np.maximum((self.squared - self.total**2 / self.n)/(self.n-1), 0)
            if np.all(np.sqrt(variance) < .015):
                self.stationary += 1
                if self.run_end is None or self.key != self.run_end + 1:
                    self._close_run()
                    self.run_start = self.key
                self.run_end = self.key
            else:
                self._close_run()
        self.key = None
        self.n = 0
        self.total.fill(0)
        self.squared.fill(0)

    def add(self, xyz, start_seconds, sample_rate_hz):
        xyz = np.asarray(xyz, dtype=np.float64)
        rate = float(sample_rate_hz)
        if xyz.ndim != 2 or xyz.shape[1] != 3 or not len(xyz) or not np.isfinite(rate) or rate <= 0:
            return
        if self.origin is None:
            self.origin = float(start_seconds)
            self.rate = rate
        if not np.isclose(rate, self.rate, rtol=1e-4):
            raise ValueError('ActiPy-inspired non-wear requires a consistent native sampling rate.')
        keys = np.floor(((float(start_seconds)-self.origin) + np.arange(len(xyz))/rate + 1e-6)/10).astype(np.int64)
        cuts = np.r_[0, np.flatnonzero(np.diff(keys))+1, len(keys)]
        for a, b in zip(cuts[:-1], cuts[1:]):
            key = int(keys[a])
            if self.key is not None and key < self.key:
                raise ValueError('Non-increasing non-wear sample timestamps.')
            if self.key != key:
                self._close_bin()
                self.key = key
            part = xyz[a:b]
            part = part[np.isfinite(part).all(axis=1)]
            self.n += len(part)
            self.samples += len(part)
            self.total += part.sum(axis=0)
            self.squared += (part*part).sum(axis=0)

    def finish(self):
        self._close_bin()
        self._close_run()
        return {'method': self.method, 'sd_threshold_g': .015, 'min_axes': 3,
                'axis_rule': 'all', 'minimum_coverage': .9, 'window_minutes': 10/60,
                'step_minutes': 10/60, 'minimum_duration_minutes': 90,
                'native_sample_rate_hz': self.rate, 'native_samples_screened': self.samples,
                'windows_checked': self.checked, 'candidate_windows': self.checked+self.skipped,
                'windows_skipped_coverage': self.skipped, 'qualifying_windows': self.stationary,
                'longest_stationary_minutes': self.longest_run/60,
                'nonwear_intervals': list(self.intervals),
                'limitations': 'ActiPy 3.6.1-inspired, not its native flag_nonwear: unfiltered XYZ, no extra calibration or forward filling; 90% bin coverage; gaps break bouts; >=90 min including the last complete bin. Qualifying windows are stationary 10-second bins, not necessarily non-wear.'}


def raw_nonwear_detector(settings=None):
    method = (settings or {}).get('nonwear_method', (settings or {}).get('nonwearMethod', 'van_hees'))
    return ActipyInspiredNonwear() if method == 'actipy_inspired' else VanHeesNonwear()


def wear_mask_from_intervals(index: pd.DatetimeIndex, intervals: list[dict]) -> pd.Series:
    """Convert half-open non-wear intervals to an epoch mask without filling gaps."""
    valid = np.ones(len(index), dtype=bool)
    for pair in intervals:
        start, stop = pd.Timestamp(pair["start"]), pd.Timestamp(pair["stop"])
        # Timestamp conversions must match the source reader's timezone.
        if index.tz is not None and start.tzinfo is None:
            start, stop = start.tz_localize(index.tz), stop.tz_localize(index.tz)
        if index.tz is None and start.tzinfo is not None:
            start, stop = start.tz_localize(None), stop.tz_localize(None)
        valid &= ~((index >= start) & (index < stop))
    return pd.Series(valid, index=index, dtype=bool)


def count_nonwear_intervals(series: pd.Series, method: str, epoch_seconds: float) -> dict:
    """Count-based nonwear on complete, additive minute counts; gaps break bouts.

    Choi: 90 minutes, <=2-minute interruptions flanked by 30 zero minutes
    on both sides. Troiano: 60 minutes with up to two consecutive low-count
    minutes (<=100), only between zero runs. Operational implementation, not
    a claim of equivalence to a particular manufacturer's software.
    """
    if method not in {'choi','troiano'} or epoch_seconds <= 0 or 60 % epoch_seconds:
        raise ValueError('Count non-wear requires Choi/Troiano and epochs that divide 60 seconds.')
    s = pd.to_numeric(series,errors='coerce').sort_index().asfreq(pd.Timedelta(seconds=epoch_seconds))
    if (s.dropna()<0).any(): raise ValueError('Count non-wear requires nonnegative activity counts.')
    minute=s.resample('1min').sum(min_count=int(60/epoch_seconds))
    v=minute.to_numpy(dtype=float); zero=v==0; eligible=zero.copy()
    n=len(v); i=0
    while i<n:
        if not np.isfinite(v[i]) or zero[i]: i+=1; continue
        j=i+1
        while j<n and np.isfinite(v[j]) and not zero[j]: j+=1
        if j-i<=2 and i>0 and j<n and zero[i-1] and zero[j]:
            if method=='troiano' and np.all(v[i:j]<=100): eligible[i:j]=True
            if method=='choi' and i>=30 and j+30<=n and zero[i-30:i].all() and zero[j:j+30].all(): eligible[i:j]=True
        i=j
    minimum=90 if method=='choi' else 60
    changes=np.flatnonzero(np.diff(np.r_[False,eligible,False].astype(int)))
    intervals=[{'start':minute.index[a].isoformat(),'stop':(minute.index[b-1]+pd.Timedelta(minutes=1)).isoformat()} for a,b in zip(changes[::2],changes[1::2]) if b-a>=minimum]
    return {'method':method,'windows_checked':int(np.isfinite(v).sum()),'nonwear_intervals':intervals,
            'minimum_duration_minutes':minimum,'candidate_windows':n,'windows_skipped_coverage':int((~np.isfinite(v)).sum()),'qualifying_windows':None,'window_minutes':1,'step_minutes':1,'limitations':'Count-based operational implementation on complete one-minute sums; not validated against proprietary software.'}


def select_nonwear(raw, settings, mapping):
    """Select one estimator; imported/device wear masks remain separate."""
    method=(settings or {}).get('nonwear_method',(settings or {}).get('nonwearMethod','van_hees'))
    if getattr(raw, "_ui_consumer_activity_proxy", False) and method != "none":
        if method in {"choi", "troiano"}:
            raise ValueError("Count-based non-wear detection is not supported for consumer activity classifications.")
        raw._ui_nonwear_summary = {"method": method, "windows_checked": 0, "nonwear_intervals": [],
            "unavailable_reason": "Consumer wearable proxy does not include raw acceleration or a validated wear indicator."}
        raw._ui_nonwear_intervals = []
        return raw

    if method in {'van_hees', 'actipy_inspired'}:
        existing = getattr(raw, '_ui_nonwear_summary', None) or {}
        compatible = existing.get('method') == ActipyInspiredNonwear.method if method == 'actipy_inspired' else bool(existing) and existing.get('method') not in {ActipyInspiredNonwear.method, 'none', 'choi', 'troiano', 'actipy_inspired'}
        if not compatible:
            raw._ui_nonwear_summary={'method':method,'windows_checked':0,'nonwear_intervals':[],
                'unavailable_reason':'This reader did not supply native triaxial acceleration for screening.'}
            raw._ui_nonwear_intervals=[]
        return raw
    if method=='none':
        summary={'method':'none','windows_checked':0,'nonwear_intervals':[]}
    else:
        known_counts=str(mapping.get('units','')).lower()=='counts'
        confirmed=(settings or {}).get('count_input_confirmed') and mapping.get('resolved')=='original'
        if not (known_counts or confirmed):
            raise ValueError('Choi/Troiano require additive activity counts. Choose Original counts (30 Hz GT3X), or explicitly confirm an imported original count column. ENMO/MAD/PIM/ZCM/TAT are not counts.')
        series=getattr(raw,'raw_data',None)
        if not isinstance(series,pd.Series): series=raw.data
        epoch=pd.Timedelta(raw.frequency).total_seconds()
        summary=count_nonwear_intervals(series,method,epoch)
    raw._ui_nonwear_summary=summary;raw._ui_nonwear_intervals=summary['nonwear_intervals']
    return raw
