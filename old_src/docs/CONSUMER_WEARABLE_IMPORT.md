# Import Garmin and Fitbit data

ActiLab can analyze a prepared **binary activity proxy**, rather than raw
acceleration, from consumer wearables. Normal Garmin Connect FIT wellness
exports and Fitbit Google Takeout do not necessarily expose raw tri-axial
acceleration. A FIT filename or a seconds-level heart-rate stream does not
imply raw accelerometry.

## Local preparation (recommended)

The source package contains the standalone `src/assets/consumer_wearable_converter.py`
script. It is also downloadable from the expandable Garmin / Fitbit help on
Step 1. Python 3.9+ and pandas/numpy are needed.

```bash
python -m pip install pandas numpy
python consumer_wearable_converter.py export.zip --out prepared
# If the participant's recording clock was UTC-05:00 throughout:
python consumer_wearable_converter.py export.zip --out prepared_local --utc-offset=-05:00
```

Windows users may substitute `py -3` for `python`. Each output folder must be
empty. One export at a time. No API credentials, Internet connection, upload,
or archive extraction is needed. Keep the original account export locally;
its profile/device/account fields can identify the wearer. The converter
writes only allowlisted sensor/summary fields. The outputs are still sensitive
health data. Use approved storage and de-identification procedures.

Default analysis timestamps use UTC. The optional fixed offset changes the
analysis clock without shifting the separately preserved `timestamp_utc`.
Choose the participant's actual recording offset; for recordings spanning
daylight-saving or travel, use UTC or a carefully harmonized analysis clock.
Native sensor files retain UTC timestamps or vendor-provided time fields.

## Fitbit

The converter recognizes Google Takeout `Physical Activity_GoogleData` CSV
folders. It exports separately timestamped activity classifications, steps,
heart rate, active energy, distance, live pace, micro-stillness, temperature,
HRV and oxygen saturation where present, and manufacturer sleep-session and
stage records. It does not calculate new physiological metrics from them.
The main `fitbit_activity_proxy.csv` maps **recorded** sedentary classifications
to 0, and recorded light/moderate/very-active classifications to 1. All
unclassified minutes are missing; positive-only step files are **not** filled
with zero. Ordinal classifications and reported steps are available separately
in the CSV. Step counts and activity classifications measure different
constructs and should not be treated as accelerometer counts.

## Garmin

The converter reads FIT binary headers and monitoring messages in a standard
Garmin Connect export (including nested UploadedFiles ZIP), and exports
activity-type/intensity codes, valid heart rate, encoded cumulative cycle
counter values, sleep level codes where present, and selected JSON daily and
sleep summaries. Encoded cycle counters are retained, not assumed to be
per-minute steps. The narrow FIT reader does not implement all Garmin SDK
profile messages, developer-field semantics, or FIT CRC validation. Use
Garmin's full FIT SDK if comprehensive decoding or checksum checks are needed.

- `garmin_activity_proxy_observed.csv`: 0/1 from observed monitoring intensity
  codes only (zero versus positive); conflicting observations remain missing.
- `garmin_activity_proxy_bounded.csv`: exploratory second output. Non-step
  intensity logging can be change-only. Between two intensity records in the
  same FIT file, the previous generic/sedentary binary state can be carried
  across a gap of at most 30 minutes only when the target minute has a valid
  heart-rate observation. No inference after ambulatory records, across file
  edges, past recording boundaries, or over conflicting observed states.
  Every reconstructed minute is flagged `inferred`. Heart rate is supportive
  evidence of sensor availability, not a validated wear classification.
  Disable this additional output with `--garmin-reconstruct 0`, or set a
  shorter maximum gap. Do not interpret the inferred signal as recorded data.

For Garmin FIT file structure, see https://developer.garmin.com/fit/protocol/.
See also the Garmin FIT SDK developer forum discussion of change-based
monitoring intensity:
https://forums.garmin.com/developer/fit-sdk/f/discussion/287708/what-does-intensity-in-fit-monitoring-mean

## ActiLab workflow

1. Review `conversion_report.json` and the `*_daily_qc.csv` reports; the
   16-hour column is coverage, not a confirmed wear-time calculation.
2. Upload **one** `*_activity_proxy*.csv` (not the accompanying daily QC CSV)
   at Step 1. CSV auto mapping recognizes `timestamp` and
   `consumer_activity_proxy`. If mapping manually, choose those columns.
3. Use Auto/Original (one-minute native sampling), no raw-signal processing,
   non-wear method None. Prepared proxies are not additive counts. Van Hees,
   ActiPy-inspired, Choi and Troiano are not appropriate.
4. Inspect Initial QC, timestamp range, missingness, and activity preview.
   Do not relax 16-hour daily validity thresholds by default.
5. Select rhythm/amplitude metrics (IS, IV, RA, L5/M10, CPD, cosinor where
   supported by coverage). These characterize the activity classification
   signal, not movement magnitude. Average daily activity on the binary
   scale denotes average activity classification, not steps or acceleration.
   Sleep/SRI outputs and count-dependent fragmentation (pRA/pAR/kRA/kAR) return
   unavailable for the tagged proxy. Analyze manufacturer sleep data separately.
6. Do not join Garmin and Fitbit or the observed and bounded variants into
   one recording. They are separate sensitivity analyses, not equivalent signals.

Use the native sensor CSVs for additional standalone physiology analysis.
The current ActiLab's Other Sensors step does not compute generic HR/HRV,
temperature or oxygen-saturation metrics. No new raw signals are recovered
from archives. For prospective raw data collection, Garmin Health SDK offers
accelerometer streaming/logging for supported models subject to approval:
https://developer.garmin.com/health-sdk/. Fitbit's documented intraday API
offers finer-grained **processed** activity data:
https://dev.fitbit.com/build/reference/web-api/intraday/.
