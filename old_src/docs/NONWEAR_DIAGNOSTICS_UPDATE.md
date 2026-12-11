# Non-wear diagnostics update (December 2026)

## What changed

- Initial QC, activity previews and final QC report detector execution explicitly: detected, completed with zero detections, insufficient coverage, disabled, or unavailable. An imported/device mask is separate from automatic detection. The initial QC CSV includes the execution status, eligible windows, coverage skips and sample counts.
- Final QC reports detected/mapped hours independently of exclusion. `excluded_nonwear_hours` reports hours actually removed by the non-wear setting. If exclusion is disabled, detected hours and plot bands remain visible; manual masking and analytic validity retain their previous behavior. Detected and manual-mask hours can overlap in that case.
- Preview plotting now receives the parsed support-file configuration, including respectNonwear, instead of a JSON string.
- Candidate windows are starts anchored to occupied raw sample blocks (not every possible window in a gap). Windows without both blocks or sufficient total finite sample coverage are skipped. Counts methods report complete one-minute bins, not independent 60/90-minute trials. Interval blocks are counted before display merging.
- Default thresholds and classification logic are unchanged. The Van Hees operational variant tests non-overlapping clock-aligned 30-minute windows with 90% total sample coverage, using SD <3 mg on at least two axes OR range <50 mg on at least two axes. It is not an exact GGIR replication, nor ActiPy's built-in non-wear routine. A device removed for a short time or between window boundaries may be missed. Long periods of stillness can also be false positives. The decoder does not perform extra gravity calibration or use ActiPy's detector.

## Smoke test using synthetic data

`docs/samples/synthetic_nonwear_xyz.csv` has 3 h of 1 Hz synthetic XYZ in g: moving 00:00–01:00, stationary 01:00–02:00, moving 02:00–03:00 on January 1, 2026. Import it as CSV; map `timestamp`, `x_g`, `y_g`, `z_g`, unit `g`, no activity column, and select ENMO, 30-second epoch, Van Hees. Leave custom native filtering off. Initial QC should show six eligible windows, two qualifying, one detected hour (four 15-minute interval blocks). The activity preview should show one merged orange band. A three-hour recording does not meet the normal 16-hour daily threshold; this is expected. The fixture is a detector smoke test, not a device calibration or physiological validation.

## Verification and limitations

26 selected backend tests and 13 frontend JS helper tests passed. Modified JSX syntax checks passed. Synthetic decoded CWA-like data were passed through the raw epoch reducer, initial/final QC and annotation payload with exclusion on and off. No real CWA/BIN/GT3X recording was supplied; Java/ActiPy and pyActigraphy are not installed in the test environment, so device decoding and full browser rendering are not verified. Do not interpret zero detections as proof of continuous wear. Test a real device with a logged stationary interval (preferably at least 60 minutes) and compare with independent wear logs or a reference implementation before scientific use.
