# Import Garmin and Fitbit data

ActiLab can analyze a prepared **binary activity proxy**, rather than raw
acceleration, from consumer wearables. Normal Garmin Connect FIT wellness
exports and Fitbit Google Takeout do not necessarily expose raw tri-axial
acceleration. A FIT filename or a seconds-level heart-rate stream does not
imply raw accelerometry.

## Automatic import in ActiLab

1. Request/export your data from Garmin Connect (account ZIP or a wellness
   monitoring FIT file) or Google Takeout (Fitbit ZIP). Keep the original
   archive unchanged. A workout-only GPX/TCX/FIT file, an arbitrary ZIP, an
   encrypted ZIP, and archives that contain only summary sleep/step totals are
   not supported inputs for this activity workflow.
2. In Step 1 (File selection), use **Garmin Connect / Fitbit Takeout uploads**.
   Confirm the authorization/de-identification checkbox. Enter the fixed
   analysis UTC offset (default +00:00; select the participant's actual clock
   where known). This affects the daily coverage calendar and time-of-day
   metrics; it is NOT automatic local-time or daylight-saving correction.
3. For Garmin, leave **Observed intensity only** selected for the conservative
   primary analysis. Optionally choose **Bounded reconstruction (experimental)**
   for a sensitivity analysis, using the rules below. The choice has no effect
   on Fitbit exports. Upload the original ZIP/FIT using the ordinary actigraphy
   file picker. Several exports can be selected; each is converted separately.
   Do not mix these exports with ordinary actigraphy files in one selection.
4. ActiLab uploads the archive to its backend and starts a background conversion
   job (not browser-local computation). It identifies the supported vendor
   schema, decodes allowlisted activity and physiological streams,
   constructs an explicit one-minute grid and produces an activity CSV and
   daily coverage CSV. It also builds daily sensor summaries and a downloadable ZIP of allowlisted native sensor CSVs. The webpage automatically retrieves the activity and coverage files.
   No manual extraction, installation, column mapping, or CSV re-upload is
   necessary. The generated activity file replaces the original archive in the
   selected-recordings list, and is reused for QC, preview, masking, analysis
   and processed-data export. The coverage report is informational only.
5. Review the observed, inferred, missing and valid-coverage totals before
   continuing. The optional download buttons save the prepared recording and
   daily coverage CSV for reproducibility. Keep Step 1 open until the import
   completes. If one export in a batch fails, the existing recording selection
   is preserved; correct the indicated problem and retry. An unrecognized or
   incomplete export is rejected instead of inventing activity.
6. Continue through Initial QC and the usual analytical workflow. The
   representation is fixed to Original binary activity at native 60-second
   epochs. There is no additional filtering, raw acceleration processing,
   non-wear estimation, re-binarization with device-count thresholds, resampling to a finer epoch, or manufacturer-sleep
   scoring. The existing daily validity and minimum consecutive-day rules
   apply; the default 16-hour threshold is not automatically reduced.
7. On Step 8, choose a recording and any detected consumer sensor; select a descriptive metric and inspect its separate coverage. Download the sensor ZIP for native streams and the daily summary CSV. Sensor analysis is independent of Step 9 activity results.

**Online limits:** 100 MiB per uploaded archive or FIT file, 512 MiB expanded
archive content, 128 MiB per archive member and aggregate Garmin FIT data,
and up to 366 days in the activity grid. At least two valid activity minutes
are required. Network and hosting constraints can impose lower limits.
For oversized, incompatible, or privacy-sensitive exports, use local
conversion or obtain an export covering a shorter date range.

**Privacy:** Full account exports may contain identifying profile, device,
location and health information, even if the filename is anonymous. Only
upload exports you are authorized to process and that satisfy institutional
de-identification requirements. The online conversion reads allowlisted
activity and sensor/summary fields only. Temporary conversion files and the original
archive are deleted after the job finishes (also on handled failures); the
generated activity/coverage/sensor artifacts and job data follow ActiLab's existing
retention policy of at most 30 days. Unexpected service interruption may
require retention cleanup. The derived sensor CSVs, activity CSV and reports remain sensitive
health data. If account exports cannot be adequately de-identified, use the
local converter instead and upload only the prepared activity CSV.

### Generated activity CSV

| Column | Meaning |
|---|---|
| `timestamp` | Analysis-clock timestamp, one row every 60 seconds |
| `consumer_activity_proxy` | 0 = reported inactive; 1 = reported active; blank = missing |
| `observation_status` | `observed`, `inferred` (optional Garmin reconstruction), or `missing` |
| `timestamp_utc` | Original minute grid in UTC |
| `consumer_device` | Fitbit or Garmin |
| `consumer_conversion_method` | Exact vendor-specific binary conversion method |
| `consumer_utc_offset` | User-selected fixed analysis offset |
| `consumer_reconstruction_limit_minutes` | 0 for observed-only, 30 for online bounded Garmin |
| `consumer_converter_version` | Converter version for reproducibility |

Device-specific columns retain relevant ordinal classification, reported
steps, heart rate or intensity codes when available; these are contextual
fields, not the analyzed activity column. Each minute is classified using the
vendor rules below. The daily coverage CSV reports full grid, available,
observed, inferred and missing coverage by analysis-clock date and whether
16 hours are available. A missing minute is never treated as zero, and a
classified or inferred minute is not proof of device wear.

## Troubleshooting: "Not Found"

If the online import reports an HTTP 404, the frontend is reaching a route
that the server cannot find. This does not necessarily indicate a malformed export.
The updated importer checks the backend's availability before transmitting a
ZIP/FIT file. If the check fails, ask the deployment administrator to verify
that the matching backend release is active and the frontend points to it.
If an upload is accepted but job polling or CSV retrieval fails, a different
backend revision/replica or expired job artifacts may be responsible. The
error identifies the failed phase. The prepared CSV from local conversion
can still be uploaded directly while the online service is being corrected.

## Local preparation (privacy-preserving fallback)

The source package contains the standalone `src/assets/consumer_wearable_converter.py`
script. It is also downloadable from the Garmin / Fitbit import panel on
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

The shared converter recognizes Google Takeout `Physical Activity_GoogleData` CSV
folders. In local mode, it exports separately timestamped activity classifications, steps,
heart rate, active energy, distance, live pace, micro-stillness, temperature,
HRV and oxygen saturation where present, and manufacturer sleep-session and
stage records, plus daily vendor HRV, respiratory, sleep temperature, and oxygen saturation summaries. It computes descriptive sensor summaries without re-estimating vendor physiological metrics.
The main `fitbit_activity_proxy.csv` maps **recorded** sedentary classifications
to 0, and recorded light/moderate/very-active classifications to 1. All
unclassified minutes are missing; positive-only step files are **not** filled
with zero. Ordinal classifications and reported steps are available separately
in the CSV. Step counts and activity classifications measure different
constructs and should not be treated as accelerometer counts.

## Garmin

The converter reads FIT binary headers and monitoring messages in a standard
Garmin Connect export (including nested UploadedFiles ZIP) or individual wellness FIT file. In local mode it exports
activity-type/intensity codes, valid heart rate, respiration and stress estimates, encoded cumulative cycle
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

## Using a locally prepared CSV in ActiLab

1. Review `conversion_report.json` and the `*_daily_qc.csv` reports; the
   16-hour column is coverage, not a confirmed wear-time calculation.
2. Upload **one** `*_activity_proxy*.csv` (not the accompanying daily QC CSV)
   at Step 1. CSV auto mapping recognizes `timestamp` and
   `consumer_activity_proxy`. Tagged proxy CSVs require these original columns. Do not rename or remove them.
3. Use Auto/Original (one-minute native sampling), no raw-signal processing,
   non-wear method None. Prepared proxies are not additive counts. Van Hees,
   ActiPy-inspired, Choi and Troiano are not appropriate.
4. Inspect Initial QC, timestamp range, missingness, and activity preview.
   Do not relax 16-hour daily validity thresholds by default.
5. Select rhythm/amplitude metrics (IS, IV, RA, L5/M10, cosinor where
   supported by coverage). ActiLab forces metric binarization off for this already-binary signal (the traditional count threshold of 4 would erase all active minutes). These characterize the activity classification
   signal, not movement magnitude. Average daily activity on the binary
   scale denotes average activity classification, not steps or acceleration.
   Sleep/SRI outputs and count-dependent fragmentation (pRA/pAR/kRA/kAR) return
   unavailable for the tagged proxy. Analyze manufacturer sleep data separately.
6. Do not join Garmin and Fitbit or the observed and bounded variants into
   one recording. They are separate sensitivity analyses, not equivalent signals.

## Consumer sensor analysis (Step 8)

Available streams are discovered from the archive, rather than assumed based on the brand.

| Stream | Source/units | Analysis |
|---|---|---|
| Heart rate | Fitbit BPM or Garmin monitoring HR | Daily mean, median, minimum, maximum, sample SD of minute-mean BPM |
| Heart rate variability | Fitbit reported RMSSD (ms) and vendor SD (ms) | Descriptive summaries of reported values; constant streams flagged, vendor SD is NOT necessarily SDNN |
| Nightly HRV | Fitbit vendor daily RMSSD, deep-sleep RMSSD, non-REM heart rate and heartbeat-interval entropy | Daily descriptive summaries by logged timestamp; no raw HRV recomputation |
| SpO2 | Fitbit intraday percent and vendor daily average | Descriptive summaries, quality limitations |
| Temperature | Fitbit temperature in Celsius and vendor nightly skin temperature | Descriptive summaries, not core temperature |
| Respiration | Garmin breaths/min, Fitbit vendor nightly breaths/min | Descriptive summaries |
| Stress | Garmin vendor score 0–100 | Descriptive summaries only, not an HRV value |

Garmin wellness FIT message 227 uses signed stress field 0 and timestamp field
1; negative status codes are not observations. Message 297 uses signed field
0 scaled by 100, timestamp 253; nonpositive and invalid codes are excluded.
The converter records counts of FIT message types to aid investigation, without
guessing the meaning of unknown fields. These two fields are documented in
the FIT-derived profiles (https://ext-fit.hexdocs.pm/ExtFit.Profile.Messages.StressLevel.html
and https://ext-fit.hexdocs.pm/ExtFit.Profile.Messages.RespirationRate.html).
For broad model support and independent decoding validation use Garmin's
official FIT SDK (https://developer.garmin.com/fit/get-the-sdk/).

For each scalar stream, timestamps are parsed in UTC, missing/nonfinite/out-of-
schema values excluded, duplicate identical readings collapsed, and conflicting
values at the same instant excluded. Multiple readings within each minute are
averaged; no interpolation or zero-filling. Mean, median, min/max, and sample
SD (n−1; blank with fewer than two values) are calculated across observed minute
means per calendar date and across the full observed stream. Daily vendor
summary records are instead summarized as records, not counted as minutes;
dates represent their logged timestamps, not assigned sleep nights.
Dates without data between a stream's first and last timestamp have blank
statistics. Constant streams are flagged in the UI because they may be
placeholders. The daily sensor CSV includes the sensor ID, unit, kind,
observed-minute or summary-record count, and descriptive metrics.

These analyses do NOT apply the main activity masks, non-wear estimates,
start/stop, sleep windows, or 16-hour valid-day rule. One sampled minute
means at least one observation, not proof of continuous measurement or
wear. HRV/SpO2 and nightly outputs are often available only intermittently.
Review contact, off-wrist periods, artifacts, and vendor quality fields before
research interpretation. In particular SD of averaged BPM is not HRV.
Temperature is not necessarily core body temperature, and device SpO2/stress
outputs are not clinical diagnostics. Vendor sleep/step/energy/distance and
other selected contextual CSVs are included in the download where present,
but not automatically scored as raw signals. Download within the existing job
retention period; sensor analyses are not persisted in the portable settings
or automatically merged into Step 9 or Step 10 exports.

Future extensions: raw ECG or PPG / true beat-interval imports with documented
artifact rejection, validated RR/NN interval windows, NeuroKit2 time-domain and
frequency-domain HRV, PPG pulse-rate variability with distinct provenance,
sleep-aligned and circadian physiology metrics, explicit sensor-window QC,
and synchronized multimodal analyses. Never estimate RMSSD, SDNN, pNN50 or
LF/HF from sampled BPM. See https://neuropsychology.github.io/NeuroKit/functions/hrv.html.
No new raw signals are recovered from archives. For prospective raw data collection, Garmin Health SDK offers
accelerometer streaming/logging for supported models subject to approval:
https://developer.garmin.com/health-sdk/. Fitbit's documented intraday API
offers finer-grained **processed** activity data:
https://dev.fitbit.com/build/reference/web-api/intraday/.

## Test examples

The automatic conversion endpoint was exercised with the supplied Garmin and
Fitbit export structures using a fixed UTC-05:00 clock. Fitbit produced 27,457
observed minutes across a 41,973-minute grid, with 15 dates meeting 16 hours
of available classification. Garmin produced 2,801 observed minutes across
a 12,474-minute grid (0 dates meeting 16 hours); bounded reconstruction
added 3,853 inferred minutes (still 0 qualifying dates). These counts are
coverage checks of example files, not validation of device algorithms or
proof of wear. A successful conversion need not have enough data to compute
all rhythm metrics.


### UTC versus fixed UTC-05:00
The example Fitbit file has 16 dates with at least 960 activity minutes in UTC
(15 at UTC-05:00); Garmin observed intensity has none in either clock.
Bounded Garmin reconstruction yields 2 qualifying UTC dates, 0 in UTC-05:00.
Coverage depends on the actual date boundary, and reconstruction is inferred.
Garmin's sample has 7,663 distinct HR minutes, 7,909 valid stress minutes and
8,548 valid respiration minutes; these are independently available streams,
not valid activity minutes. Garmin's FIT inventory includes records beyond
activity and heart rate; the converter leaves unidentified fields untouched.
