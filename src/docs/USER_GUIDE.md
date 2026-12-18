# User guide

### Garmin and Fitbit uploads

Original supported Garmin Connect ZIP/wellness FIT and Fitbit Google Takeout ZIP exports can be selected in Step 1. The backend automatically converts each to an original, 60-second binary activity classification CSV and a separate coverage report; the generated CSV is used for every subsequent step. Select a fixed UTC offset and observed-only Garmin (default) or optional explicitly flagged bounded reconstruction. Missing minutes stay missing; no raw acceleration, non-wear estimator, sleep scoring, or count-dependent fragmentation is applied. See [Consumer wearable import](CONSUMER_WEARABLE_IMPORT.md) for methods, compatible metrics, privacy, safety limits and the local alternative.


This guide follows the ten pages in the application. For a standard first analysis, review preprocessing QC, keep the recommended analysis and activity settings, preview every recording, review warnings, and export the configuration with the results.

## Before you begin

- Upload only data that you are authorized to process.
- Remove names, health-card numbers, dates of birth, and other direct identifiers from filenames and support files.
- Prepare one or more actigraphy recordings in a supported format.
- Use the same file extension when uploading multiple files together.
- When multiple files are uploaded, choose in Step 1 whether they should be analyzed separately (default) or joined as one participant timeline. Use joined mode only when every file belongs to the same participant. The choice applies end-to-end, including QC, previews, cleaning/masking, sleep-wake processing, light processing, and final metrics. Original timestamps and real gaps are preserved.
- Keep sleep diaries, start/stop files, masks, and separate sensor files ready if they are part of the study protocol.

## 1. Importing Actigraphy Files

Upload one or more actigraphy recordings. Supporting files are added later, beside the setting they affect:

- start/stop files and masks: Step 5;
- sleep diaries: Step 6;
- separate light or other sensor files: Step 8.

For CSV or TXT files, the application attempts to detect timestamp, activity, light, temperature, and non-wear columns. Enable manual mapping only when the detected columns are incorrect.

After upload, confirm that each file appears in the list and that duplicate filenames can be distinguished by their file ID.

## 2. Preprocessing/Initial QC

Review the initial recording-coverage table for each uploaded recording. This page is intended for early quality-control review before activity estimation, cleaning, sleep-wake classification, and final analysis.

The table summarizes recorded time, gaps, detected or mapped non-wear, and the current validity assessment. Final analysis settings—including the quality-window definition, thresholds, and whether detected or mapped non-wear should be respected—are configured in **Step 7: Analysis Set-up**.

**QC-only download:** Once the initial inspection finishes, choose **Download this QC CSV** inside a file card or **Export initial QC CSV** above the cards for a combined report. The combined file includes every file whose initial QC has succeeded; files still loading or in error are omitted (the on-screen counter shows how many are ready). No sleep scoring, final metrics, or Steps 9–10 are required. Each row includes file name, window bounds, recorded hours, timestamp gaps, detected non-wear *when available*, analyzable hours, validity threshold, valid/invalid assessment, input reader and epoch. The export reflects the **currently displayed** window mode, non-wear choice, and validity threshold.

**Interpretation:** Step 2 QC uses the post-import activity epochs and is **before** start/stop, uploaded/manual masking, and final analytical exclusions. Incomplete first/last calendar days can have large “gap hours” solely because the reporting window is 24 hours. An unavailable non-wear detector is not evidence of zero non-wear. See [Automatic pipelines by file type](AUTOMATIC_PIPELINES_BY_FORMAT.md#what-step-2-quick-qc-does-and-does-not-tell-you).

## 3. Estimating Activity Metric

For most analyses, choose **Recommended source / processed acc**. It uses the file’s existing activity series when available and produces processed epoch-level acceleration for supported raw accelerometer files.

Other choices are:

- **Processed acceleration (acc):** gravity-adjusted epoch-level acceleration;
- **ENMO:** positive Euclidean Norm Minus One;
- **MAD:** mean amplitude deviation;
- **PIM:** integral of unfiltered `|vector magnitude - 1 g|` within each epoch;
- **ZCM:** crossings of a positive threshold in unfiltered gravity-normalized vector magnitude;
- **TAT:** seconds per epoch above a positive threshold in unfiltered gravity-normalized vector magnitude.

ZCM and TAT can use an adaptive recording-level SD threshold or a fixed mg threshold. Joined-participant ZCM/TAT requires a fixed threshold so every source uses the same definition. The resolved value appears in the processing summary.

The selected measure becomes the activity basis for the chosen rest-activity metrics. Thresholds must match the selected units.

### Different native sampling rates in joined mode

If joined recordings were collected at different native sampling rates (for example, 30 Hz and 100 Hz), ActiLab does not append those raw samples directly. Each file is processed independently at its native rate into the selected activity representation, summarized to the same analytical epoch, and then joined by timestamp. The original native rates remain visible in QC, preview information, results, and provenance.

- **ENMO / processed acceleration:** allowed with an informational notice.
- **MAD / PIM / TAT:** allowed with a warning.
- **ZCM:** allowed with a strong warning because it is especially sensitive to sampling frequency.
- **Joined ZCM/TAT threshold:** one fixed mg value is required across all source files.
- **Source/device activity or ActiGraph counts:** blocked across different native rates unless already externally harmonized/validated.
- **Different processed epoch durations, activity bases, or units:** blocked.

This means a 30-Hz recording and a 100-Hz recording may be combined at a common 30-second analytical epoch when the selected representation is compatible, while still being documented as recordings with different native frequencies.

## 4. Activity Preview

Preview each recording before analysis. In joined participant mode, the preview instead shows the complete timestamp-preserving participant timeline across all uploaded files. Check:

- recording start and stop dates;
- expected recording duration;
- long gaps or missing periods;
- constant or all-zero sections;
- implausible spikes;
- clock or timezone shifts;
- whether the selected file and activity measure are correct.

The preview is also needed for plot-based interval selection in later steps.

### Interactive annotation tracks

The chronological activity preview, cleaning/masking and diary plots, activity analysis interval selector and final per-recording activity plot use the same interactive timeline. Colors distinguish detected non-wear, uploaded/manual masks, recording windows and individual diary states. No text labels are drawn inside the shaded bands. Separate tracks below the chart prevent labels from colliding, and overlapping intervals of the same type use separate rows. Hover on the activity trace to see all annotations at the sampled time, or hover, tap or keyboard-focus an interval bar for its exact start, stop, duration and available source/method. Use the checkboxes to hide/show categories (visual only), drag the range selector to zoom, and reset zoom to view the whole recording. Click the trace to set a start/stop time on interval-editing pages; typed date/time fields still provide precise selection.

Detected algorithm non-wear is shown even if **Respect detected or mapped non-wear** is disabled. Hover details distinguish detection from the configured QC exclusion setting. Adjacent detected blocks with the same method/source and exclusion status are combined for display only. The plot does not infer non-wear from low activity or missing data. Native/imported wear masks without detector interval records may still affect QC but are not separately plotted by this update. No displayed non-wear intervals does not prove continuous wear. The activity line remains a sampled pre-final-QC preview, not a fully masked series. Reload the preview after changing settings or support files if it is stale.

## 5. Cleaning and Masking

### Recording start and stop

Use start/stop intervals to define the effective recording period. In separate mode, intervals can be file-specific. In joined participant mode, the interactive plot represents the complete participant timeline and manual intervals apply to that joined timeline. Uploaded support files can still use constituent filenames where applicable. Full timestamps are supported, including intervals that cross midnight.

### Masks and non-wear

Use masks to exclude known invalid or non-wear periods. Confirm that each interval is assigned to the correct file ID.

Missing, masked, and non-wear epochs remain unavailable. They are not converted to zero activity.

## 6. Sleep-wake Classification

Upload a sleep diary or create file-specific bedtime and wake-time windows when available.

Choose the sleep/rest classification method required by the protocol. When no diary window is available, Crespo_AoT or Roenneberg_AoT can estimate a main rest window. The application does not create a lowest-activity fallback window if the selected method finds no usable interval.

A sleep result may be unavailable when:

- no sleep window was supplied or detected;
- the classification method could not score the signal;
- the window did not meet the configured coverage threshold.

## 7. Analysis Set-up

Configure the **Analysis settings** first. The recommended starting settings are:

- at least **16 analyzable hours** for a valid quality window;
- **calendar-day windows** as the recommended 24-hour definition;
- at least **2 consecutive valid quality windows** for multi-day rhythm metrics and SRI eligibility;
- at least **80% sleep-window coverage** for sleep summaries;
- detected or mapped non-wear respected when available.

Choose recording-aligned 24-hour windows or customize the thresholds only when required by the study protocol or a planned sensitivity analysis.

Use **Standard mode** for common analysis groups and recommended starting parameters. Use **Custom mode** when individual metrics or protocol-specific settings are required.

Available families include:

- amplitude;
- rhythm;
- sleep;
- fragmentation;
- Cosinor.

Step 7 configures the analysis. It does not run it.


## 8. Other Sensors

### Light

Use light embedded in a supported actigraphy file or upload separate light files. In joined participant mode, all separate light files are joined by their real timestamps; when no separate light files are supplied, embedded light is collected across the joined actigraphy files. Files or periods without light remain missing rather than being interpreted as zero lux. Review the joined channels and preview before selecting light metrics.

A file with no usable light still proceeds through activity analysis. Only the light outputs are skipped.

### Temperature and additional sensors

Consumer ZIP/FIT imports expose recognised heart rate, vendor HRV, breathing, oxygen saturation, temperature and stress streams where present. Step 8 lets you select each stream and inspect independent daily descriptive statistics and sample coverage; download native and daily CSVs in a ZIP. This is distinct from main activity QC and does not estimate HRV from BPM. See [Consumer wearable import](CONSUMER_WEARABLE_IMPORT.md) for methodology and limitations. Generic separate sensor attachments are still for record-keeping only.

## 9. Generate Results

In separate mode, select the files to analyse. In joined participant mode, all uploaded actigraphy files are included as one participant timeline. Then choose **Generate Results**.

Review:

- file-level status;
- summary values and plots;
- daily recording-quality information;
- total valid windows and longest consecutive valid-window run;
- sleep-window coverage and exclusions;
- warnings and unavailable metrics;
- requested and resolved activity measure;
- light results when supported.

A warning means processing continued but something requires review. A failed status means the affected stage could not produce a usable result. Other successful outputs may still be available.

### Download the preprocessed activity time series

Once **Generate Results** has completed, Step 9 includes **Download Preprocessed Activity Data** (also available on Step 10: Export Outputs). Click the download button for each successfully analyzed file. If you selected **join participant recordings**, the button exports the complete joined epoch timeline, including real gaps. Exporting individual recordings creates separate ZIP files.

This export reprocesses the original uploaded recording(s) using a snapshot of the *same preprocessing and analysis settings used when those results were generated*, including raw acceleration filtering, magnitude/normalization, selected activity metric, uploaded/manual masks, non-wear handling and quality-window thresholds. The new file is created by a background job, which allows large recordings to finish without a long-running download request. Keep the page open until the archive download begins. The original uploaded files must still be present in the browser session; saved historical run summaries do not contain those raw files.

Each ZIP contains:

- `preprocessed_activity.csv` — complete epoch-level timestamps and processed activity values before QC (`processed_activity_pre_qc`) and after exclusions (`activity_used_for_analysis`); the recorded/non-wear/manual-mask/invalid-quality-window flags, exclusion reasons, and interval membership are also included. A blank value is **missing/excluded**, not zero activity.
- `processing_manifest.json` — source names, the activity unit, epoch length, selected filter/magnitude/normalization settings, chosen activity metric, analysis/QC settings, participant concatenation metadata, processing provenance, and interpretation notes.
- `README.txt` — column meanings and analysis-scope guidance.

In **selected-interval-only** mode, activity is blank outside the selected windows; in **whole-file plus intervals** mode, the eligible value column corresponds to the full-recording branch, and `within_selected_interval` marks the interval branch. Metrics such as RA, Cosinor and sleep estimates are *not* themselves contained in this CSV; continue using the normal summary CSV/JSON for those results. The processed activity series represents an **epoch-level derivative**, not the original high-frequency X/Y/Z signal. Timestamp timezones are not inferred.

You should download the ZIP when the run finishes. Background export files expire with temporary jobs and are not a permanent cloud storage service.

## 10. Export Outputs

Download the outputs needed for analysis and reporting. Keep the exported configuration and quality-control information with the result tables.

Exports can include:

- result summaries and CSV-ready tables;
- plots;
- selected files and file IDs;
- activity measure, units, and epoch duration;
- preprocessing thresholds and intervals;
- sleep/rest algorithms and parameters;
- warnings and unavailable-result explanations;
- application version and reproducibility information.

## Final review checklist

Before using the results:

1. Confirm the correct files and recording dates were analysed.
2. Review gaps, non-wear, masks, and valid-window decisions.
3. Review sleep-window coverage and any excluded windows.
4. Confirm that the activity measure and thresholds match the study plan.
5. Review every warning, failed stage, and unavailable metric.
6. Save the result tables, configuration, quality-control outputs, and version information together.

## Getting help

Use the feedback form when a problem cannot be resolved from the troubleshooting guide. Include the workflow step, affected filename, file format, selected activity measure, request ID, and exact visible message. Do not include participant identifiers or raw measurements in the feedback text.


## Optional raw-signal processing (Step 2)

With custom raw processing enabled, the **Step 3 activity measure** is the single basis for both the **Step 4 preview** and subsequent metric calculations; the Step 4 preview selector is replaced with a reminder to change the measure in Step 3. Previews must be reloaded after modifying processing choices. The raw X/Y/Z diagnostic samples and light/temperature analyses are unaffected. Non-wear handling and masking are performed downstream on the selected epoch-level activity series. Customized signals are not automatically validated for device-count-based sleep scoring.

If your input is native GT3X, GENEActiv BIN or Axivity CWA raw X/Y/Z data, Step 2 includes a switch to enable optional signal filtering, magnitude, and normalization before creating epoch-level activity values. It is **off by default**. For other formats the switch is **disabled**, with an **i** bubble explaining that raw X/Y/Z samples are required. With multiple uploaded actigraphy files, all files must be eligible; an incompatible replacement automatically switches previously enabled custom processing off. Only GENEActiv `.bin` content is accepted (other `.bin` variants are checked and rejected by the server). Hover over or focus the **i** bubbles beside each control for explanations. Choose a preset or independently set Butterworth low-/high-/band-pass, order, frequency cutoffs, filter-before-/after-magnitude, normalization, gravity reference, and output units. The backend validates Nyquist limits and prevents physically incompatible gravity normalization. This feature does not apply to count-based or already-aggregated data, and arbitrary processed signals may not be valid inputs for count-based sleep scoring algorithms. Full details and citations: [Preprocessing and provenance](PREPROCESSING_AND_PROVENANCE.md).

### Reuse analysis settings between recordings
Use the Analysis settings panel above the workflow to download a reusable JSON (participant-specific information excluded by default) and load it after uploading compatible recordings. Every source is checked against the saved format, native/input-epoch frequency, reader, activity representation and mapped columns/units. Select the optional participant-data checkbox to export a full session with support files and absolute intervals instead. Full sessions require the original recording selection. See `docs/PORTABLE_ANALYSIS_SETTINGS.md` for precise compatibility, privacy and validation details.
