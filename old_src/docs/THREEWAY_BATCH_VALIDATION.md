# ActiLab / GGIR / pyActigraphy: audited three-way batch validation CLI

**Version:** 2026-11-19 | **Status:** beta, testing with real ENABLE recordings required

## What this tool does

Run a group of GENEActiv `.bin` recordings, producing separate ActiLab, native GGIR (Parts 1–6), and direct pyActigraphy method outputs. Use **one JSON configuration** for the preprocessing settings that the packages can accept and generate a machine-readable audit of the settings that cannot be equivalent. The report combines data from all recordings and computes recording-level paired differences, MAE, RMSE, correlation, Lin concordance, ICC(A,1), Bland–Altman bias/limits where sample size permits, and day-level QC agreement/kappa.

**Crucial methodological limitation:** Neither `pyActigraphy` nor the previous CLI provides a verified native parser and calibrated triaxial preprocessing path for GENEActiv `.bin`. The `pyActigraphy` branch in this version uses **ActiLab-generated cleaned epochs** and then calls **native pyActigraphy metric methods**. Thus, the raw processing is only **two-way independent**, while the *analysis method* on those epochs is independently callable. `parameter_equivalence_audit.csv` records this. Do **not** describe these as three equivalent, independent raw-data processing pipelines in a paper.

GGIR's HDCZA sleep-period algorithm is not Roenneberg/Crespo, and ActiLab's nonwear detector is GGIR-inspired but not a port. The tool does not silently substitute one sleep or nonwear method for another.

## Installation on Mac (using your working ActiLab toolkit)

1. Extract this ZIP in Downloads. It contains `src/validation/` with the new batch runner and R bridge, plus **patched `actilab_cli.py` and `pyactigraphy_reference.py`** to apply IS/IV binarization only where appropriate, and the configuration.
2. Copy the new scripts **and patched metric runners** into the existing local ActiLab toolkit directory (the previous toolkit's `src`):

```bash
cd "$HOME/Downloads"
unzip -o ActiLab_ThreeWay_Batch_CLI_2026-11-19.zip -d ActiLab_ThreeWay_Batch_CLI_2026-11-19
cp ActiLab_ThreeWay_Batch_CLI_2026-11-19/src/validation/*.py \
   "$HOME/ActiLab_Validation/src/validation/"
cp ActiLab_ThreeWay_Batch_CLI_2026-11-19/src/validation/*.R \
   "$HOME/ActiLab_Validation/src/validation/"
cp ActiLab_ThreeWay_Batch_CLI_2026-11-19/ENABLE*.json \
   "$HOME/ActiLab_Validation/"
```

3. Activate your **already working** Python 3.10 environment. Do not reinstall all dependencies unless necessary.

```bash
cd "$HOME/ActiLab_Validation/src"
source .venv/bin/activate
python -m validation.harmonized_batch check --config ../ENABLE_BATCH_CONFIG.json
Rscript -e 'library(GGIR); cat(as.character(packageVersion("GGIR")),"\n")'
```

If Python raises `No module named validation`, check that you are in the `src` directory, and that `validation/harmonized_batch.py` exists. The previous repaired Python environment must contain `numpy`, `pandas`, `scipy`, and `pyActigraphy`. R needs `GGIR` 3.2-5 or newer for Part 6.

Linux: use `python -m venv` and `source .venv/bin/activate`; run the same Python commands (omit `caffeinate`). R and GGIR must be installed separately. File input/output paths are local. No upload is performed.

## Run one ENABLE file

```bash
cd "$HOME/ActiLab_Validation/src"
source .venv/bin/activate
caffeinate -i python -m validation.harmonized_batch run \
  --config ../ENABLE_BATCH_CONFIG.json \
  --inputs "/Users/LENOVO/Desktop/Dr. Benicio Frey : Andre/analysis/pyActigraphy/pyActigraphy/tests/data/CBN18_DAL_0123_01_SE01_ACT.bin" \
  --out "$HOME/Desktop/ENABLE_validation_batch_v1"
```

**Important:** `America/Halifax` in the example config must reflect the device recording timezone. Confirm the true timezone of each recording. Avoid mixing files from different recording timezones in one invocation.

## Quickest one-command option

After installing the files, run this from your Downloads folder if you prefer:

```bash
bash ActiLab_ThreeWay_Batch_CLI_2026-11-19/run_enable_batch.sh \
  "/path/to/your/ENABLE_recordings_folder" \
  "$HOME/Desktop/ENABLE_validation_batch_v1"
```

The shell script activates `~/ActiLab_Validation/src/.venv`, invokes Python with `caffeinate -i` on macOS, and runs the batch pipeline. It does not install dependencies.

## Optional 5-second IS/IV sensitivity run

If you want to test whether activity-epoch averaging is responsible for an IS/IV mismatch, use the provided `ENABLE_ISIV_SENSITIVITY_5SEC.json` **with a new output folder**:

```bash
cd "$HOME/ActiLab_Validation/src"
source .venv/bin/activate
caffeinate -i python -m validation.harmonized_batch run \
  --config ../ENABLE_ISIV_SENSITIVITY_5SEC.json \
  --inputs "/path/to/ENABLE_recordings_folder" --recursive \
  --out "$HOME/Desktop/ENABLE_validation_5sec"
```

The 5-second setting better matches GGIR's traditional base epoch, but is **not** a guarantee of equal non-wear or IS/IV algorithms. This sensitivity run can help isolate epoch-size effects.

## Run a folder of ENABLE files

Put multiple `.bin` files in one folder (or point to their existing folder):

```bash
cd "$HOME/ActiLab_Validation/src"
source .venv/bin/activate
caffeinate -i python -m validation.harmonized_batch run \
  --config ../ENABLE_BATCH_CONFIG.json \
  --inputs "/Volumes/DISK_IMG/ENABLE Actigraphy" \
  --recursive \
  --out "$HOME/Desktop/ENABLE_validation_batch_v1"
```

By default, the CLI processes files sequentially to avoid memory overload. It uses per-recording subdirectories and preserves individual GGIR/ActiLab/pyActigraphy outputs. You may also pass multiple explicit file paths or a **quoted glob**. Resume is enabled: successful stages can be reused when configuration/input matches. **Use a new output directory whenever the configuration changes.** The CLI refuses to mix configurations in an existing recording folder.

## What is harmonized, and what isn't?

| Parameter | Intended rule | Actual guarantee |
|---|---|---|
| Input | Same original `.bin` | Native raw for ActiLab/GGIR; pyActigraphy derives from ActiLab epochs |
| Acceleration | ENMO (mg) | Nominally same metric; calibration/filter/epoch averaging not guaranteed identical |
| Epoch | 30 seconds | Same *requested* epoch, boundaries may differ |
| Calibration | GGIR `do.cal=true`; ActiLab native | Separate calibrators; not algorithm-equivalent |
| Non-wear | GGIR 2023, 60-minute/15-minute windows | ActiLab approximates, py reference inherits ActiLab mask |
| Valid day | 16 valid hours | Same threshold, underlying valid hours can differ |
| IS/IV | 40 mg activity threshold | GGIR 3.1-6+ implementation differs from pyActigraphy; no common frequency control for GGIR |
| Sleep | Roenneberg + GGIR HDCZA | Different algorithms; no direct equivalence |
| Light | 500 lux where supported | Different capabilities; don't compare without confirmed channels |

**IS/IV-only binarization:** The updated scripts apply the 40 mg binarization to IS, IV, ISm/IVm, and per-period IS/IV only; **L5, M10, RA, and other activity-magnitude metrics remain continuous**. Globally binarizing RA would create a different variable and is intentionally avoided.

**GGIR IS/IV background:** In current GGIR, IS/IV use an acceleration-above-`threshold.lig` activity indicator and account for missingness. Old `IVIS_*` control arguments are deprecated. Our earlier experiment compared GGIR's thresholded values with *non-binarized* pyActigraphy at `1min` and therefore should not be treated as a like-for-like comparison. The new config requests `isiv_binarize=true`, `40 mg`, and `1h` for ActiLab/pyActigraphy, and `threshold.lig=40` mg for GGIR. This reduces one mismatch but cannot remove all algorithmic differences.

Sources:
- GGIR circadian chapter: https://wadpac.github.io/GGIR/articles/chapter13_CircadianRhythm.html
- GGIR parameter catalog: https://wadpac.github.io/GGIR/articles/GGIRParameters.html
- pyActigraphy metrics: https://ghammad.github.io/pyActigraphy/MetricsMixin.html
- pyActigraphy pandas data: https://ghammad.github.io/pyActigraphy/pyActigraphy-Pandas.html

## Customize the JSON configuration

The included `ENABLE_BATCH_CONFIG.json` controls everything offered by the pipeline. For example:

```json
{
  "timezone": "America/Halifax",
  "preprocessing": {
    "activity_metric": "enmo",
    "epoch_seconds": 30,
    "minimum_valid_hours": 16,
    "nonwear_approach": "2023",
    "ggir_calibration": true
  },
  "analysis": {
    "isiv_frequency": "1h",
    "isiv_binarize": true,
    "activity_threshold_mg": 40,
    "ggir_light_threshold_mg": 40,
    "actilab_sleep_algorithm": "roenneberg",
    "actilab_rest_method": "roenneberg_aot",
    "ggir_sleep_algorithm": "HDCZA",
    "max_ggir_part": 6
  }
}
```

Unsupported options raise a clear error; e.g. this version does **not** support replacing GGIR's HDCZA by Roenneberg from within GGIR. `--require-identical` is intentionally strict and refuses to run when unmatched native algorithms are requested:

```bash
python -m validation.harmonized_batch check \
  --config ../ENABLE_BATCH_CONFIG.json --require-identical
```

To review exact effective settings without running data:

```bash
python -m validation.harmonized_batch check --config ../ENABLE_BATCH_CONFIG.json
```

Dry run shows all subprocess arguments without analyzing recordings:

```bash
python -m validation.harmonized_batch run --config ../ENABLE_BATCH_CONFIG.json \
 --inputs "/path/to/recordings" --out "$HOME/Desktop/VALIDATION_DRY" --dry-run
```

## Output structure

```text
ENABLE_validation_batch_v1/
  resolved_configuration.json
  <recording>_<pathhash>/
      run_manifest.json                # original input path, SHA256, per-stage outcome
      actilab.log / pyactigraphy.log / ggir.log
      actilab/                       # per-file QC, cleaned_epochs, native output
      pyactigraphy/                  # scalar metrics, per-method status
      ggir/                          # full GGIR results Parts 1-6 + exported epochs
  metrics_long.csv                   # safe common mapping of available metrics
  three_way_metrics_wide.csv        # matched values per recording, engine
  is_iv_diagnostics.csv             # IS / IV values + gaps for all available engines
  all_native_numeric_metrics.csv    # every scalar numeric column from native summaries
  qc_days_long.csv                  # daily valid-hour and valid-day decisions
  agreement_statistics.csv          # MAE/RMSE/CCC/ICC/correlations/kappa etc.
  paired_values.csv                 # each matched input value and signed difference
  unavailable_metrics_and_errors.csv
  pipeline_status.csv
  parameter_equivalence_audit.csv
  plots/                              # Bland–Altman figures when >=3 paired recordings
  validation_report.html             # readable summary; open locally in browser
  report_manifest.json
```

**GGIR Part 2 and Part 6 are deliberately separate reference engines**: different valid-time windows can cause different IS/IV values. Even if settings align, GGIR's 3.1-6+ IS/IV mathematics is not the same implementation as pyActigraphy's.

The exporter includes **all scalar numeric columns** from GGIR's available Part 2, Part 4, and Part 6 summaries (and all ActiLab + reference scalar aggregates), but only automatically performs paired comparisons for explicitly mapped, similarly named metrics. `all_native_numeric_metrics.csv` is for selecting further metrics to align after their definitions/units/windows have been verified. GGIR L5 does not imply pyActigraphy L5 parity; GGIR M5 must never be paired with pyActigraphy M10.

## Build/rebuild statistics from stored results without raw reprocessing

```bash
python -m validation.harmonized_batch report \
 --config ../ENABLE_BATCH_CONFIG.json \
 --out "$HOME/Desktop/ENABLE_validation_batch_v1"
open "$HOME/Desktop/ENABLE_validation_batch_v1/validation_report.html"
```

For reliable across-person estimates, provide multiple **independent recordings** (ideally participants). `ICC(A,1)` and Bland–Altman limits are generated only when there are enough pairs; confidence intervals are exploratory with small samples. If subjects have repeated recordings, correlations and CIs need participant clustering or mixed-effects analysis; this starter report does not estimate these. Within-person days do not make a single recording a population-level agreement sample. Kappa on daily QC is descriptive, not an independent-samples inference.

## Interpreting failed metrics and missingness

- If ActiLab fails, pyActigraphy is skipped because the cleaned epochs were not produced. GGIR may still run independently.
- If GGIR fails, examine the per-file `ggir.log` and `ggir/ggir_part_timing.csv` before interpreting incomplete comparisons.
- If pyActigraphy L5/M10/RA fail (e.g., library-specific time-index errors), their `pyactigraphy_metric_status.csv` records the error. They are not silently replaced with approximations.
- `pipeline_status.csv` lists completed/failed/skipped stages; `unavailable_metrics_and_errors.csv` lists missing methods.
- IS/IV mismatches require inspecting raw calibration, non-wear masks, valid-day inclusion, binarization thresholds, temporal resolution, and GGIR Part 2 vs Part 6 windows *before* declaring a bug in metric formula.

## Quality-assurance status

Validated with local syntax compilation, CLI command dry runs, synthetic multi-file reporting, and report regeneration against an uploaded previous ENABLE output archive. **NOT yet tested end-to-end on a real `.bin` on macOS with current GGIR and pyActigraphy.** Test one file before processing the full dataset. For cross-recording science, manually inspect at least a few GGIR/ActiLab non-wear plots and sleep-window decisions.

## November 2026 metric parity update

GENEActiv ActiLab activity metrics are now delegated to native pyActigraphy methods on the **same QC-cleaned epochs**, rather than using local approximations. See [pyActigraphy metric parity changes](./PYACTIGRAPHY_METRIC_PARITY_FIX.md). Use a fresh output directory after updating: the batch runner checks a fingerprint of the metric-processing code and pyActigraphy version before reusing outputs. The new `actilab_vs_pyactigraphy_parity.csv` lists per-recording scalar differences and flags mismatches above 2e-6. This assesses metric-level agreement, not GGIR pipeline interchangeability.
