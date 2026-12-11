# December 2026 development update

## Implementation

- Native Axivity CWA, GENEActiv BIN and ActiGraph GT3X now share the pinned ActiPy 3.6.1 Java decoder. ActiLab uses the decoder's disk-backed `data.npy` with a read-only memory map and chunked epoch reduction, rather than materializing an entire raw DataFrame. This relies on a version-pinned internal ActiPy API. Java and temporary disk usage still matter. Existing Oxford converted CSV imports and specialized GT3X light reader are retained. Unsupported binary devices are rejected. No automatic ActiPy multi-day gravity auto-calibration is applied; header/decoder calibration is not GGIR calibration.
- The old Oxford 2 MiB conversion limit is no longer used for native raw recordings. `ACTILAB_ACTIPY_MAX_FILE_MB` defaults to 0 (no configured raw-file size gate); operators may set a safe maximum. `ACTILAB_MAX_EPOCHS` defaults to 5000000. Upload/proxy/platform limits are separate.
- CWA is eligible for the same optional raw filters, axes/magnitude and normalization settings as BIN/GT3X. Activity reductions are ActiLab implementations, not vendor-certified counts. ATR native measures and imported columns are not reconstructed.
- Non-wear: Van Hees raw XYZ is default, using 30-minute non-overlapping clock-aligned windows, 3 mg SD OR 50 mg range on at least two axes and at least 90% coverage. Choi: 90 min and up to two nonzero minutes with 30 zero minutes on either side. Troiano: 60 min and up to two consecutive nonzero minutes at or below 100 counts. These are explicit operational implementations; equivalence to original software and population/device suitability are unverified. Choi/Troiano require original activity counts, never arbitrary ENMO. Select None to disable added detection; trusted source masks can remain. Rest classifiers are not non-wear algorithms.
- Roenneberg_AoT is the default inferred rest window; Crespo_AoT is alternate. Explicit diary/manual nighttime windows take precedence. All diary states are available for plot annotations; nap, active and non-wear states are not treated as nighttime sleep windows. Manual mask, start/stop and detected non-wear are annotated in preview and result plots. Missing values may not be represented as continuous gaps in every legacy plot.
- Same recording selection (name, size, modification time and order) restores in-memory settings and support files. Different recording selections do not inherit participant-specific support files. Save/restore session JSON is explicit, not automatic persistence after refresh. It can include unencrypted support files; store securely. Recording identity is a metadata match, not a content hash.
- Sample sleep diary download is synthetic. The actual user's diary was not supplied; review timestamp format, timezone and interval semantics before research use.
- Light scalar metrics are exposed alongside batch results when light data exist; detailed existing light output is retained. Missing sensor data are not fabricated.
- Citation and privacy guidance are in the documentation UI and terms. GDPR compliance requires institutional review of the actual deployment; the legal wording is not a waiver of operator duties.

## Deployment and release validation

1. Rebuild the backend with the complete requirements file and Java (Aptfile lists OpenJDK). Use the original application's full repository/build configuration; this source-only archive does not include the root frontend package manifest or deployment infrastructure.
2. Provision sufficient temporary disk for decoded samples and sufficient memory for Java and epoch outputs. Begin with a single raw-processing job at a time on constrained infrastructure. Configure a tested upload/file size cap where needed. Do not assume free Render is adequate. Inspect actual service routing and backend environment.
3. Run dependency resolution, backend integration tests and full frontend build in the project's supported Python/Node environments. Run real BIN, GT3X and CWA tests including files larger than 2 MiB, long recordings, custom filtering, gaps, timestamp irregularity, sensor units, and count mapping. The adapter currently rejects non-increasing raw timestamps rather than silently repairing them.
4. Compare per-file and group metrics against pyActigraphy/GGIR and legacy ActiLab, including activity, light, sleep and non-wear; revalidate the count algorithms and signal scales. New reader/calibration differences can change values. Test diary imports, masks and session restoration in the browser across timezones.
5. Confirm hosting and retention behavior with the operator and obtain institutional privacy/legal approval before uploading personal research data.

## References

- ActiPy: https://github.com/OxWearables/actipy (pin 3.6.1).
- pyActigraphy: https://doi.org/10.1371/journal.pcbi.1009514
- Van Hees et al.: https://doi.org/10.1371/journal.pone.0061691
- Choi et al.: https://doi.org/10.1249/MSS.0b013e3181ed61a3
- Troiano et al.: https://doi.org/10.1249/mss.0b013e31815a51b3
- GDPR: https://eur-lex.europa.eu/eli/reg/2016/679/oj

### CWA eligibility follow-up
The original frontend rejected CWA files in `services/rawSignalEligibility.js`; the December frontend accepts native CWA and CWA.GZ (case-insensitive), including names containing spaces. This follow-up clarifies all raw-control copy, adds regression tests, and updates the tabular rejection message. If the browser still reports that only GT3X and BIN are supported, verify the deployed frontend commit, rebuild and deploy it, and reload without cache. Deploy the matching backend as well. Eligibility tests do not establish that a real CWA file decodes successfully.

### Interactive annotation follow-up
- Shared numeric-time Recharts timeline for activity preview, support-file editors, analysis interval selection and final per-file activity plots. Existing light-window selector also uses the timeline for its own selected windows, but independent light previews do not receive activity detector intervals.
- Removed inline annotation labels, added category toggles, separate interval tracks with overlap packing, hover/tap/focus details, zoom clipping, and exact timestamp positioning independent of sampled activity points. Adjacent non-wear detector windows merge for display only.
- Backend emits algorithm non-wear intervals even when `respectNonwear` is false, with method/source and configured exclusion status. No change to detector thresholds, QC, or metric calculations. Native/imported wear masks not represented in `_ui_nonwear_intervals` are not newly visualized.
- Validation: 13 frontend helper tests, 3 backend annotation tests, Python compilation and JSX transpilation checks. Real-device, browser rendering, zoom/interaction and full application integration testing remain outstanding (root frontend build configuration and pyActigraphy dependency absent in this environment).
