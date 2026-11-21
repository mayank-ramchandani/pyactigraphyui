# pyActigraphy metric parity — 2026-11-20

## Scope

This release corrects the **GENEActiv `.bin` / `GeneActivRaw`** metric path used by the ActiLab web backend and the local ActiLab CLI. It does **not** establish identical raw preprocessing between GGIR and ActiLab or claim independent pyActigraphy preprocessing for `.bin` files.

## What changed

| ActiLab metric | Previous problem | Corrected method |
| --- | --- | --- |
| `IS`, `IV` | Ignored requested frequency and calculated on hard-coded hourly bins | Calls `pyActigraphy.io.BaseRaw.IS/IV(freq=..., binarize=..., threshold=...)` |
| `ISm`, `IVm` | Returned plain IS/IV | Calls native `BaseRaw.ISm/IVm` with the full multi-frequency list / custom `freqs` |
| `kRA`, `kAR` | Adjacent-epoch transition fraction; ignored LOWESS and window settings | Calls native `BaseRaw.kRA/kAR`, forwarding `start`, `period`, `frac`, `it`, `logit`, `freq`, `offset` |
| `L5`, `M10`, `RA` | Local calculation of average-day windows | Calls native `BaseRaw.L5/M10/RA` |
| `ISp`, `IVp`, `RAp`, `L5p`, `M10p` | Local resampling/period approximations; L5p/M10p dispatcher case error | Calls native period methods; dispatch corrected to `L5p` and `M10p` |
| `pRA`, `pAR`, `average_daily_activity` | Missing or inconsistent GENEActiv methods | Calls native `BaseRaw` methods |
| CK, Sadeh, Scripps, Oakley, Crespo, Roenneberg / onset-offset | Simplified threshold fallbacks could be mistaken for validated sleep scorers | Delegates to the native pyActigraphy scoring methods; errors are reported rather than replaced with artificial binary sleep |

The GENEActiv metric adapter builds a native `BaseRaw` **from ActiLab's already-QC-filtered activity series**. It creates a regular epoch grid and explicit `NaN` mask. The pyActigraphy reference CLI now builds the same mask from `cleaned_epochs.csv`, including `exclude_if_mask=True`. These use native pyActigraphy's **sum-based** resampling, not the previous GENEActiv fallback's mean-based resampling.

In the 3-way CLI, `kRA/kAR/pRA/pAR` no longer receive the global `7D` `period` setting; both ActiLab and pyActigraphy now use `period=None` unless explicitly configured through the underlying API. Ordinary `IS/IV` use the requested frequency. Binarization is limited to the IS/IV family when `--binarize-isiv-only` is set; kRA/kAR use their native `threshold` argument.

## Run the tests on macOS (Python 3.10, pyActigraphy 1.2.2)

```bash
cd ~/ActiLab_Validation/src
source .venv/bin/activate
python -m pip install pytest
python -m pytest -q validation/test_geneactiv_parity.py validation/test_harmonized_batch.py
```

The real-library regression compares `GeneActivRaw` against direct `pyActigraphy.io.BaseRaw` on synthetic timestamp-aligned masked epochs. It should **not** be skipped on your Mac; if it is, pyActigraphy is not available in the active environment. Check `python -c 'import pyActigraphy; print(pyActigraphy.__file__)'`.

## Re-run the 46 recordings

**Do not reuse an old validation output directory.** Old `ISm`, `IVm`, `kRA`, and `kAR` values are invalid for same-definition comparisons. The batch runner now fingerprints analysis source files and the installed pyActigraphy version and refuses to resume an old recording folder with another fingerprint.

```bash
cd ~/ActiLab_Validation/src
source .venv/bin/activate

caffeinate -i python -m validation.harmonized_batch run \
  --config ../ENABLE_BATCH_CONFIG.json \
  --inputs "/path/to/46_recordings" \
  --recursive \
  --out "$HOME/Desktop/ENABLE_validation_parity_20261120"

python -m validation.harmonized_batch report \
  --config ../ENABLE_BATCH_CONFIG.json \
  --out "$HOME/Desktop/ENABLE_validation_parity_20261120"

python -m validation.group_statistics \
  --results "$HOME/Desktop/ENABLE_validation_parity_20261120" \
  --bootstrap 2000
```

Open `validation_report.html`, `actilab_vs_pyactigraphy_parity.csv`, `agreement_statistics.csv`, and `group_statistics/group_statistics.html`.

The new `actilab_vs_pyactigraphy_parity.csv` flags differences larger than 2e-6 for matched output scalars. This accounts for the release export's 6-decimal rounding. Missing metrics are reported elsewhere and **are not counted as passing**. Any mismatches after these changes indicate another issue (input, mask, parameters, version, window, dispatch, or export) and should be investigated before treating results as equivalent.

## Scientific limitations / other areas needing audit

- pyActigraphy and ActiLab share the same post-QC epochs in this three-way benchmark; agreement therefore **does not validate raw calibration or non-wear detection independently**.
- GGIR Part 2 versus Part 6 and GGIR's IS/IV implementations have distinct definitions and analysis windows. Their values are not expected to be identical to `pyActigraphy.BaseRaw` in every setting.
- Native pyActigraphy sleep scorers may expect device-specific activity-count scales. Running those methods on ENMO (mg) is a methodological choice that requires separate sleep/wake validation against reference annotations and GGIR. Errors now yield missing metrics instead of placeholder sleep scores.
- Standalone light calculations remain ActiLab-specific approximations in some paths, including the light scale and window assumptions; light processing is not asserted to be pyActigraphy-equivalent.
- GT3X and other reader pathways were not changed to the GENEActiv delegate in this release; each needs separate input and metric parity tests.
- Native `kRA/kAR` can be undefined when the activity/rest bouts are insufficient for the LOWESS stable-region estimator. Such results should remain unavailable, not be replaced with the old adjacent-epoch fraction.
- A single `.bin` file cannot establish population-level metric agreement. Continue to compare individual recordings and statistical agreement across independent participants.

## Upstream algorithm reference

- [pyActigraphy v1.2.2 `metrics.py`](https://github.com/ghammad/pyActigraphy/blob/v1.2.2/pyActigraphy/metrics/metrics.py)
- [pyActigraphy v1.2.2 `BaseRaw`](https://github.com/ghammad/pyActigraphy/blob/v1.2.2/pyActigraphy/io/base.py)
- [pyActigraphy non-parametric metrics documentation](https://ghammad.github.io/pyActigraphy/pyActigraphy-Non-parametric-variables.html)
- [pyActigraphy state-transition metrics documentation](https://ghammad.github.io/pyActigraphy/pyActigraphy-StateTransitionProb.html)
