import React, { useEffect, useMemo, useState } from "react";

import appConfig from "../config/appConfig.json";
import metricRegistry from "../config/metricRegistry.json";
import algorithmRegistry from "../config/algorithmRegistry.json";
import analysisFamilyRegistry from "../config/analysisFamilyRegistry.json";
import { ACTIVITY_MAPPING_OPTIONS } from "./ActivityMappingPanel";
import TermsOfUseContent from "./TermsOfUseContent";
import BrandLogo from "./BrandLogo";

// Bundled static toolkit: downloadable without a backend request or GitHub access.
const cliToolkitUrl = new URL("../assets/actilab-cli-toolkit.zip", import.meta.url).href;

const DEFAULT_REPOSITORY_URL = "https://github.com/mayank-ramchandani/pyactigraphyui";
const DEFAULT_DOCS_URL = "https://github.com/mayank-ramchandani/pyactigraphyui/tree/main/src/docs";

const FILE_ROWS = [
  ["Garmin Connect .zip / wellness .fit", "FIT wellness Monitoring intensity, optional HR", "Original 60-second binary intensity", "Automatically converted. Observed only by default; optional flagged bounded reconstruction."],
  ["Fitbit Google Takeout .zip", "Timestamped activity-level classifications, optional steps/HR", "Original 60-second binary activity", "Automatically converted; absent classifications stay missing."],
  ["GENEActiv .bin", "Raw X/Y/Z acceleration, with embedded light and temperature", "Recommended source / processed acc", "ENMO, MAD, PIM, ZCM, and TAT are available. Embedded light is used only when present."],
  ["Axivity .cwa", "Raw X/Y/Z acceleration", "Processed acc", "ActiPy decodes native XYZ; ENMO, MAD, PIM, ZCM and TAT are available."],
  ["ActiGraph .gt3x", "Raw X/Y/Z acceleration, with optional lux", "Recommended source / processed acc", "Activity analysis still works when the file contains no light data."],
  ["ActiGraph .agd", "Device activity counts", "Source/device activity", "Use this when the analysis should remain on the ActiGraph count scale."],
  ["Actiwatch .awd and other native pyActigraphy formats", "Device activity", "Source/device activity", "Available options depend on the information contained in the file."],
  ["Oxford timeSeries.csv(.gz)", "Epoch-level processed acceleration", "Existing acc column", "Existing ENMO, MAD, PIM, ZCM, or TAT columns can also be selected."],
  ["Philips Actiware/RPX CSV", "Epoch activity with optional white/RGB light", "Source activity", "English, French, and German exports are supported, including Windows-1252 files."],
  ["Generic CSV/TXT", "User-defined columns", "Mapped activity column", "The app detects columns automatically; manual mapping is available when needed."],
  ["NHANES PAXHR_H", "Hourly summaries for multiple participants", "PAXMTSH after preparation", "Select one participant and create a documented participant-relative time index before upload."],
];

const NARRATIVE_SEARCH_TEXT = {
  overview: "start here user guide upload de-identified data recommended settings preview analysis results export research educational privacy feedback",
  plugplay: "plug and play raw xyz csv timestamp acceleration unit enmo epoch length 5 10 15 30 60 GGIR HDCZA SIB not implemented daily aggregated metadata reproducibility comparison benchmark",
  cli: "download Linux python terminal toolkit python3.10 virtual environment batch files QC nonwear GGIR pairwise pyActigraphy native reference kappa concordance ICC Bland Altman three way comparison catalog",
  workflow: appConfig.workflow.map((step) => `${step.id} ${step.title} ${step.description}`).join(" "),
  preprocessing: "pre-processing recommended settings 16 analyzable hours calendar day recording aligned 24 hour consecutive valid windows sleep coverage 80 percent gaps non-wear masks missing data",
  files: `${FILE_ROWS.flat().join(" ")} encoding utf-8 windows-1252 localized actiware french german generic csv manual mapping nhanes paxhr`,
  activity: `${ACTIVITY_MAPPING_OPTIONS.map((option) => `${option.label} ${option.units} ${option.description}`).join(" ")} recommended default processed acceleration enmo mad pim zcm source counts`,
  cleaning: "recording start stop masking exclusion non-wear file-specific intervals crossing midnight missing epochs unavailable not zero",
  sleep: `${algorithmRegistry.algorithms.map((algorithm) => JSON.stringify(algorithm)).join(" ")} sleep diary custom windows bedtime wake time crespo roenneberg no fallback coverage unavailable`,
  sensors: "light lux rgb preview exposure temperature other sensors embedded separate file HRV heart rate SpO2 respiration stress Garmin Fitbit",
  metrics: `${metricRegistry.metrics.map((metric) => JSON.stringify(metric)).join(" ")} ${analysisFamilyRegistry.families.map((family) => JSON.stringify(family)).join(" ")} analysis families metrics parameters relative amplitude ra is iv m10 l5 sri fragmentation cosinor`,
  results: "generate results plots tables quality control warnings multi-file export csv json configuration three significant figures",
  troubleshooting: "warning failed skipped 413 500 503 504 timeout background job no light csv metric unavailable relative amplitude sleep window feedback request id",
  methods: "pyactigraphy methods reproducibility provenance activity mapping units parameters preprocessing masks valid windows software version citation data handling feedback 30 days",
  terms: "terms of use Ontario Brain Institute Centre for Analytics privacy de-identification research educational medical device acceptable use feedback retention",
};

const SECTIONS = [
  { id: "overview", label: "Start here" },
  { id: "plugplay", label: "Plug-and-play & outputs" },
  { id: "cli", label: "Terminal / CLI & comparisons" },
  { id: "workflow", label: "10-step workflow" },
  { id: "preprocessing", label: "Preprocessing/Initial QC" },
  { id: "files", label: "File formats" },
  { id: "activity", label: "Choosing an activity representation" },
  { id: "cleaning", label: "Cleaning & masking" },
  { id: "sleep", label: "Sleep-wake classification" },
  { id: "metrics", label: "Metrics & analysis" },
  { id: "sensors", label: "Light & other sensors" },
  { id: "results", label: "Results & export" },
  { id: "troubleshooting", label: "Troubleshooting" },
  { id: "methods", label: "Methods & reproducibility" },
  { id: "citation", label: "How to cite ActiLab" },
  { id: "terms", label: "Terms of use" },
];

function Card({ title, children }) {
  return (
    <section className="documentation-card" style={{ background: "white", border: "1px solid #e2e8f0", borderRadius: 16, padding: 18 }}>
      <h3 style={{ margin: "0 0 10px", fontSize: 18, color: "#0f172a", textAlign: "center" }}>{title}</h3>
      <div style={{ color: "#475569", lineHeight: 1.7, fontSize: 14, textAlign: "left" }}>{children}</div>
    </section>
  );
}

function Table({ headers, rows }) {
  return (
    <div style={{ overflowX: "auto", border: "1px solid #e2e8f0", borderRadius: 12 }}>
      <table style={{ width: "100%", borderCollapse: "collapse", minWidth: 680, fontSize: 13 }}>
        <thead>
          <tr style={{ background: "#f8fafc" }}>
            {headers.map((header) => (
              <th key={header} style={{ textAlign: "left", padding: 10, borderBottom: "1px solid #e2e8f0", color: "#334155" }}>{header}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={`${rowIndex}-${row[0]}`}>
              {row.map((cell, cellIndex) => (
                <td key={cellIndex} style={{ padding: 10, verticalAlign: "top", textAlign: "left", borderBottom: rowIndex === rows.length - 1 ? "none" : "1px solid #f1f5f9", color: cellIndex === 0 ? "#0f172a" : "#475569", fontWeight: cellIndex === 0 ? 700 : 400 }}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Code({ children }) {
  return <code style={{ background: "#f1f5f9", borderRadius: 6, padding: "2px 5px", color: "#0f172a" }}>{children}</code>;
}

function extractDocumentationText(value) {
  if (value == null || typeof value === "boolean" || typeof value === "function") return "";
  if (typeof value === "string" || typeof value === "number") return String(value);
  if (Array.isArray(value)) return value.map(extractDocumentationText).join(" ");
  if (React.isValidElement(value)) {
    const props = value.props || {};
    return [props.title, props.label, props.headers, props.rows, props.children].map(extractDocumentationText).join(" ");
  }
  if (typeof value === "object") {
    return Object.entries(value)
      .filter(([key]) => key !== "style")
      .map(([, nested]) => extractDocumentationText(nested))
      .join(" ");
  }
  return "";
}

export default function DocumentationPanel({ onClose }) {
  const [activeSection, setActiveSection] = useState("overview");
  const [query, setQuery] = useState("");

  const repositoryUrl = String(import.meta.env.VITE_GITHUB_REPOSITORY_URL || DEFAULT_REPOSITORY_URL).replace(/\/$/, "");
  const derivedDocsUrl = repositoryUrl === DEFAULT_REPOSITORY_URL ? DEFAULT_DOCS_URL : `${repositoryUrl}/tree/main/src/docs`;
  const githubDocsUrl = String(import.meta.env.VITE_GITHUB_DOCS_URL || derivedDocsUrl).replace(/\/$/, "");

  const metricRows = metricRegistry.metrics.map((metric) => [
    metric.shortLabel || metric.label,
    metric.label,
    metricRegistry.categories.find((category) => category.id === metric.category)?.label || metric.category,
    metric.summary || metric.description || "",
  ]);

  const algorithmRows = algorithmRegistry.algorithms.map((algorithm) => [
    algorithm.label,
    algorithm.context || "General actigraphy",
    algorithm.summary || algorithm.description || "",
    algorithm.note || "Review the selected parameters and activity scale.",
  ]);

  const familyRows = analysisFamilyRegistry.families.map((family) => [
    family.label,
    family.metrics.length ? family.metrics.join(", ").toUpperCase() : (family.id === "cosinor" ? "Mesor, amplitude, acrophase, fit statistics" : "Configured family output"),
    family.description,
  ]);

  const sectionContent = {
    overview: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="What this application is for">
          The {appConfig.appName} helps researchers import actigraphy recordings, review data quality, choose preprocessing and analysis settings, calculate activity and sleep-related measures, inspect results, and export a reproducible record of the analysis.
        </Card>
        <Card title="A simple way to get started">
          <ol style={{ margin: 0, paddingLeft: 22 }}>
            <li>Upload de-identified actigraphy files.</li>
            <li>Review preprocessing QC, then keep the recommended Analysis settings and activity settings unless your protocol requires something different.</li>
            <li>Preview each recording and review gaps, dates, and signal quality.</li>
            <li>Add cleaning intervals, sleep windows, or light data when applicable.</li>
            <li>Select metrics, generate results, review warnings, and export the outputs.</li>
          </ol>
        </Card>
        <Card title="Before uploading data">
          Remove participant names, health-card numbers, dates of birth, and other direct identifiers from filenames and support files. This tool supports research and educational use; it does not provide a diagnosis or treatment recommendation.
        </Card>
      </div>
    ),
    workflow: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="The complete workflow">
          <Table headers={["Step", "Page", "What you do"]} rows={appConfig.workflow.map((step) => [step.id, step.title, step.description])} />
        </Card>
        <Card title="Where to add supporting files">
          Upload actigraphy recordings on Step 1. Add start/stop files and masks on Step 5, sleep diaries on Step 6, and separate light or other sensor files on Step 8. Steps 2–9 can be opened from the left workflow after at least one actigraphy file is uploaded. Export unlocks after results are generated.
        </Card>
      </div>
    ),
    preprocessing: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Preprocessing/Initial QC and Analysis settings">
          <p>Step 2 is for initial recording-coverage and quality-control review. The settings below are configured later under <strong>Analysis settings</strong> on Step 7: Analysis Set-up.</p>
          <ul style={{ margin: 0, paddingLeft: 22 }}>
            <li><strong>Valid quality window:</strong> at least 16 analyzable hours.</li>
            <li><strong>Multi-day rhythm and SRI eligibility:</strong> at least 2 consecutive valid quality windows.</li>
            <li><strong>Sleep-window coverage:</strong> at least 80% of expected epochs remain available and scorable.</li>
          </ul>
          <p style={{ marginBottom: 0 }}>Keep these settings for a standard analysis. Step 7 also contains the calendar-day versus recording-aligned 24-hour definition and the option to respect detected or mapped non-wear.</p>
        </Card>
        <Card title="Custom raw acceleration signal processing (Step 2)">
          <p>Raw acceleration processing is optional and <strong>disabled by default</strong>. It operates on calibrated high-frequency X/Y/Z samples before the activity metric is aggregated into analysis epochs. Native GT3X, GENEActiv BIN and Axivity CWA use the ActiPy raw pipeline. The Step 2 checkbox is disabled whenever the uploaded actigraphy files are not eligible; hover over or focus the adjacent <strong>i</strong> bubble to see why. If multiple recordings are uploaded, all must be eligible, because the same raw-processing settings apply to the whole analysis. Switching to an incompatible upload turns custom processing off automatically. The server also verifies that .bin content is actually GENEActiv raw data. Already-converted CWA files, activity-count exports, and CSV time-series cannot use these raw operations.</p>
          <p><strong>Acceleration magnitude:</strong> <Code>sqrt(X² + Y² + Z²)</Code> expresses movement as the length of the triaxial acceleration vector. <strong>Filtering:</strong> choose no filter, low-pass, high-pass or band-pass Butterworth filtering; select filter order (1–8), cutoff frequencies (Hz), and whether to filter each axis before magnitude or the scalar magnitude afterwards. This ordering matters because filtering and vector magnitude do not commute.</p>
          <p><strong>Normalization:</strong> keep the magnitude, take its absolute amplitude, subtract a gravity reference (usually 1 g), take the absolute deviation <Code>|magnitude − 1 g|</Code>, or retain only positive deviations <Code>max(magnitude − 1 g, 0)</Code> (ENMO-type correction). A high-/band-pass filter attenuates static gravity; subtracting another 1 g afterward is therefore blocked as misleading. Choose the output unit (mg, g, or m/s²).</p>
          <p><strong>What happens to previews and downstream analyses?</strong> With custom raw processing enabled, the processed activity signal from Step 2 is aggregated using the activity metric selected in Step 3. The Step 4 activity plot uses that same metric and the actual processed units; its separate metric selector is hidden to avoid comparing the wrong signal. Initial QC and downstream masking, rest/activity, and sleep workflows use the processed epoch-level series. Raw X/Y/Z diagnostic samples and independent light/temperature measures remain unfiltered. Previously generated plots/results are cleared after changing the settings; reload the preview and rerun the analysis.</p>
          <p>The filters are <strong>forward-only (causal)</strong> for memory-safe streaming, with resets at gaps and per-file Nyquist validation. They are not forward-backward zero-phase filters, and filtered/normalized acceleration is not automatically equivalent to the count scales on which some sleep classifiers were validated. Detailed methods and original paper names are in the linked preprocessing documentation: <a href="https://doi.org/10.1371/journal.pone.0261718" target="_blank" rel="noreferrer">Maczák et al. (2021)</a>.</p>
        </Card>
        <Card title="Calendar day or recording-aligned window?">
          <p><strong>Calendar day</strong> is the recommended default. It evaluates midnight-to-midnight periods and keeps daily summaries aligned with clock dates.</p>
          <p style={{ marginBottom: 0 }}><strong>Recording-aligned 24-hour windows</strong> begin at the first retained timestamp. They can be useful for short recordings or studies organized around the device-deployment time. The selected approach is included in the results and exports.</p>
        </Card>
        <Card title="How missing and excluded data are handled">
          Recording gaps, detected non-wear, and manual masks remain unavailable. They are not changed to zero activity. Initial quality information appears on Step 2. Final quality is recalculated during analysis using the settings selected in Step 7 after start/stop limits and masks are applied.
        </Card>
        <Card title="Sleep-window coverage">
          Coverage compares the expected epochs inside a sleep window with the epochs still available after gaps, non-wear, start/stop limits, and masks. At the recommended threshold of <Code>0.8</Code>, at least 80% must remain. Lower-coverage windows are excluded from sleep summaries rather than filled in.
        </Card>
      </div>
    ),
    plugplay: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="What plug-and-play currently means">
          ActiLab identifies file structure, chooses the appropriate reader, selects source activity or processed acceleration, applies its documented gap/non-wear/valid-day processing and runs the chosen pyActigraphy analyses. An automatic file reader does not by itself validate a sleep algorithm for every device. Counts and ENMO (mg) are fundamentally different scales. For a GGIR-style raw acceleration measure, choose ENMO explicitly in Step 3 rather than assuming the auto processed-acceleration metric is identical.
        </Card>
        <Card title="Choosing a raw activity epoch">
          Step 3 provides 5, 10, 15, 30 or 60 seconds; 30 seconds is the legacy ActiLab default, while GGIR commonly uses a five-second base epoch. This setting applies when loading eligible raw acceleration, not when the file already contains count or acceleration epochs. Choosing the length before plotting/Initial QC avoids inconsistencies. Changes to the epoch alter metric scale and some scorer compatibility.
        </Card>
        <Card title="XYZ CSV, activity CSV and units">
          For CSV containing only timestamp and existing activity, map those two fields. For XYZ acceleration, use X, Y and Z and specify g, mg or m/s². ActiLab can infer units only when column names explicitly contain matching unit suffixes (for example x_g/y_g/z_g). Raw XYZ is reduced to the chosen ENMO/MAD/PIM/ZCM/TAT with a documented epoch; it does not perform GGIR-equivalent auto-calibration or Z-axis angle-based sleep detection. Optional light, temperature and non-wear columns are accepted when provided. Confirm the result plots, wear, timestamps and units before use.
        </Card>
        <Card title="Sleep selection: not all signals are validated">
          The current implemented scorer uses the pyActigraphy algorithms exposed in Step 6, including classic count-scoring methods and Crespo/Roenneberg rest-window detection. GGIR's <strong>HDCZA guider plus sustained inactivity bouts (SIB)</strong> is NOT implemented as an interchangeable auto sleep option. Cole–Kripke, Sadeh or Oakley applied to raw-derived mg acceleration require input-scale and population validation. Use a suitable diary or independent reference method where appropriate. No unsupported sleep outputs are silently invented.
        </Card>
        <Card title="Download and load analysis settings">
          The Analysis settings panel saves a reusable protocol by default. It includes activity representation, epochs, filters, non-wear, sleep algorithms, QC, metric and light settings, recurring analysis windows, CSV mapping and output choices. Upload new recording(s) before loading. The app verifies each recording using Initial QC, including file format, reader, native sampling frequency (or supplied activity epoch for processed data), resolved activity basis and known units/column mapping. Different frequencies or formats are rejected; unknown units require confirmation. These checks may reprocess each recording. The saved analysis epoch is restored, not compared with the current UI choice.
          <p>Participant filenames, diaries, masks, manual date/time intervals and attachments are omitted by default. If you used absolute analysis intervals, the portable protocol resets to whole-file mode; absolute metric start dates are omitted. Repeated weekday/time-of-day rules are preserved. Current participant attachments remain in place when a portable protocol loads. Review them before running analysis.</p>
          <p>Choose <strong>Include participant-specific information</strong> only to download a full session. It contains support files and timestamps and can restore only onto the original recording selection (matched by filename, size, modification time and order, not content hash). The file is not encrypted. Neither export embeds the original actigraphy recordings or previous results. Settings JSON is not the Step 10 results metadata JSON. The compatibility check is not a guarantee of device calibration or methodological validity; review sensor availability and input units.</p>
        </Card>
        <Card title="Daily CSV, aggregated CSV, complete metadata">
          Export offers two independent CSV selections. <strong>Daily</strong> contains one QC quality-window row per day (or recording-aligned 24h window), valid wear/coverage and valid-epoch activity summary. <strong>Aggregated</strong> contains one row per recording or joined participant, including scalar multi-day metrics from ActiLab itself. These are GGIR-inspired output <em>levels</em>, not matching GGIR Parts 4/5 column-for-column. <strong>Metadata</strong> is downloadable in every successful run, including default and overridden options, source mapping, effective quality settings, epoch, algorithm/metric parameters, provenance, QC and software versions.
        </Card>
        <Card title="What is validated and what remains outstanding?">
          Download the separate terminal toolkit from <strong>Terminal / CLI & comparisons</strong>. The updated <Code>validation/compare_outputs.py</Code> reports matched categorical and continuous agreement; <Code>validation/compare_three.py</Code> adds all three pairings. See <Code>docs/CLI_AND_VALIDATION.md</Code> for the high-priority workbook audit. GGIR parity needs paired raw recordings with aligned calibration, non-wear, epochs, sleep methods and statistical tolerances. The candidate catalogue of pyActigraphy/GGIR metrics is in <Code>docs/METRIC_CATALOG_CANDIDATES.csv</Code> and is not a list of implemented measures. Review the source documentation before an official research release.
        </Card>
        <Card title="Scientific references">
          <a href="https://wadpac.github.io/GGIR/articles/chapter4_AccMetrics.html" target="_blank" rel="noreferrer">GGIR raw acceleration and metrics</a>; <a href="https://wadpac.github.io/GGIR/articles/GGIRParameters.html" target="_blank" rel="noreferrer">GGIR parameters and HDCZA</a>; <a href="https://ghammad.github.io/pyActigraphy/MetricsMixin.html" target="_blank" rel="noreferrer">pyActigraphy metrics</a>; <a href="https://doi.org/10.1371/journal.pone.0261718" target="_blank" rel="noreferrer">Maczák et al. (2021)</a>. Each source informs a distinct step; no one source validates all file types automatically.
        </Card>
      </div>
    ),
    cli: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Download the local Python toolkit">
          <p>Use ActiLab locally on Linux, macOS or WSL without uploading actigraphy files to a server. The toolkit contains the backend processing code, batch CLI, independent direct pyActigraphy method calls, GGIR R benchmark script, pairwise / three-way agreement tests, and full instructions.</p>
          <a href={cliToolkitUrl} download="actilab-cli-toolkit.zip" style={{ display: "inline-block", padding: "10px 14px", borderRadius: 10, background: "#0f766e", color: "white", fontWeight: 700, textDecoration: "none" }}>Download ActiLab terminal toolkit (.zip)</a>
          <p>Unzip, open the included <Code>src/docs/CLI_AND_VALIDATION.md</Code>, create a Python 3.10 environment and install <Code>src/backend/requirements.txt</Code>. The GGIR comparison additionally requires R and the GGIR package.</p>
        </Card>
        <Card title="Stage-by-stage terminal processing">
          <p>From inside the extracted <Code>src</Code> folder, run <Code>python -m validation.actilab_cli /path/to/recording.bin --stage qc --out results</Code> for non-wear and missingness, or change the stage to <Code>rhythm</Code>, <Code>sleep</Code>, <Code>light</Code>, or <Code>all</Code>. Use <Code>--activity enmo --epoch 30 --min-valid-hours 16</Code> and select any optional sleep or threshold settings.</p>
          <p>Outputs include initial and final QC, detected non-wear, cleaned epoch data, metric availability, daily/aggregated CSV, and machine-readable configuration. The default Van Hees raw XYZ screen uses 30-minute non-overlapping windows; ActiPy-inspired uses 10-second windows (all XYZ SD below 15 mg) and at least 90 consecutive stationary minutes, with a 90% coverage guard and no forward filling. Choi and Troiano are count-based alternatives. These implementations require validation against reference software. Crespo and Roenneberg remain rest/sleep classifiers. Step 2 and the activity preview now report the number of eligible detection windows and whether zero detections, insufficient data, or a disabled detector explains an empty non-wear plot. The final QC distinguishes detected and excluded non-wear hours. See <Code>docs/NONWEAR_DIAGNOSTICS_UPDATE.md</Code> for the synthetic verification recording and expected results.</p>
        </Card>
        <Card title="Compare ActiLab, GGIR and pyActigraphy">
          <p><Code>validation/compare_outputs.py</Code> computes Cohen's kappa, categorical agreement, ICC, Lin's concordance, Bland–Altman limits, MAE, RMSE, and correlations for explicitly matched columns. <Code>validation/compare_three.py</Code> reports all three pairwise comparisons and triply matched rows. <Code>validation/pyactigraphy_reference.py</Code> separately calls native library methods on a common epoch input or supported pyActigraphy native recording. Read the guide for example commands and the metric mapping JSON.</p>
          <p>The uploaded High-priority metric catalog is audited in <Code>docs/METRIC_CATALOG_IMPLEMENTATION_STATUS.csv</Code>. GGIR standard/extended-cosinor parity and SPT-specific non-wear percentages remain pending; the toolkit does not invent these outputs.</p>
        </Card>
      </div>
    ),
    files: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Supported file patterns">
          <Table headers={["Format", "Typical content", "Recommended activity basis", "What to know"]} rows={FILE_ROWS} />
        </Card>
        <Card title="Automatic Garmin / Fitbit import">
          <ol>
            <li>In Step 1 choose a fixed analysis UTC offset (default UTC), confirm authorization/de-identification, and select the original supported export. Use Garmin observed-only by default, or choose the optional experimental bounded reconstruction.</li>
            <li>ActiLab converts the archive on its server once in a background job. It automatically selects the generated activity CSV and offers downloads of that file and the daily coverage report. Step 8 provides independent additional sensor analysis and the sensor ZIP download. Each export is analyzed separately.</li>
            <li>Fitbit recorded sedentary = 0, light/moderate/very active = 1. Garmin observed monitoring intensity zero = 0, positive = 1; conflicts remain missing. Bounded Garmin reconstruction carries a previous generic/sedentary binary state only between observations in the same FIT file, across gaps up to 30 minutes and with a valid heart-rate observation for the target minute. Inferred minutes are flagged; heart rate does not establish wear.</li>
            <li>The one-minute grid preserves missing data, UTC timestamps, classification source and observed/inferred status. Review daily coverage; the default 16-hour threshold is unchanged. No raw acceleration is recovered. No additional raw/count non-wear detection, acceleration metrics, re-binarization, sleep scoring or count-dependent fragmentation is available. Rhythm/amplitude metrics describe the binary classifications, not raw acceleration.</li>
            <li>100 MiB per upload, 512 MiB expanded archive, 128 MiB per member/aggregate Garmin FIT data, up to 366 days, at least two valid minutes. Unsupported structures are rejected. Account archives can contain personal identifiers; use the downloadable local converter where necessary. Original archives and temporary conversion files are removed after completed jobs or handled failures; prepared files follow existing retention.</li>
          </ol>
          <p><strong>Import reports “Not Found” (HTTP 404):</strong> ActiLab checks that its server supports wearable conversion before uploading an archive. If the availability check fails, contact the deployment administrator; the server route or backend revision may be missing. If job polling or CSV retrieval fails after upload, the job may be unavailable on the responding server. Use the local converter and upload the prepared activity CSV while the online import service is corrected.</p>
          See the detailed Consumer Wearable Import guide in the project documentation for the full CSV schema, processing rules and local converter instructions.
        </Card>
        <Card title="CSV and text files">
          The application first tries to identify timestamp, existing activity/counts, raw X/Y/Z axes, light, temperature, and non-wear columns automatically. Turn on manual CSV mapping only when the detected columns are incorrect. Confirm the preview before continuing.
        </Card>
        <Card title="Localized Actiware/RPX files">
          English, French, and German Actiware exports are supported. The importer can read common UTF-8 and Windows-1252 encodings and can retain white, red, green, and blue light channels when they are present.
        </Card>
        <Card title="NHANES PAXHR_H files">
          PAXHR_H contains hourly summaries for many participants rather than one continuous recording. Prepare one participant at a time, construct a documented participant-relative time index, and map PAXMTSH as the activity column. Do not upload the full cohort file as one recording.
        </Card>
      </div>
    ),
    activity: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Recommended choice for most users">
          Choose <strong>Recommended source / processed acc</strong> unless your protocol requires a specific signal. It uses the activity series already supplied by count-based files and creates an epoch-level processed acceleration series for supported raw accelerometer files.
        </Card>
        <Card title="Available activity measures">
          <Table headers={["Option", "Units", "When it is useful"]} rows={ACTIVITY_MAPPING_OPTIONS.map((option) => [option.label, option.units || "Source-dependent", option.description])} />
        </Card>
        <Card title="Why the choice matters">
          All selected rest-activity metrics use the chosen epoch-level activity series. Counts, mg, mg·s/epoch, and crossings/epoch are different scales, so thresholds must be chosen for the selected measure. The resolved measure, units, epoch duration, and settings are included with the results.
        </Card>
        <Card title="Using a processed signal with activity metrics">
          If Step 2 custom preprocessing is enabled, the selected Step 3 metric is computed from that transformed scalar raw signal. MAD becomes an epoch-level mean absolute deviation of the transformed signal; PIM integrates its absolute amplitude; ZCM/TAT thresholds apply to its absolute amplitude (in internal mg); acceleration-based epoch means preserve signed values if chosen. Results and exports include the specific signal settings, units, and processing order. Such results should be treated as customized variants rather than implicitly validated standard activity metrics.
        </Card>
        <Card title="Metric-specific raw processing">
          With custom raw preprocessing <strong>off</strong>, ENMO and MAD use unfiltered vector magnitude. PIM integrates unfiltered <Code>|VM - 1 g|</Code>. ZCM counts crossings of a positive threshold in that normalized magnitude, and TAT reports seconds above it. ZCM/TAT can use a recording-level SD threshold or a fixed mg threshold. This explicit separation follows the reproducibility concern described by <a href="https://doi.org/10.1371/journal.pone.0261718" target="_blank" rel="noreferrer">Maczák et al. (2021)</a>: filtering order and metric definition are part of the method. The paper compared correlations in a young healthy sample, so it does not establish one universally optimal clinical pipeline.
        </Card>
        <Card title="Joining recordings with different native sampling rates">
          In joined participant mode, ActiLab does not directly concatenate raw 30-Hz, 100-Hz, or other differently sampled streams. Each source is processed independently at its native rate into the selected activity representation and the same analytical epoch, then the epoch-level series are joined by timestamp. Native rates remain visible in QC, previews, results, and provenance. ENMO and processed acceleration are allowed with an informational notice; MAD, PIM, and TAT are allowed with a warning; ZCM receives a strong warning because it is sampling-frequency sensitive; and source/device activity or ActiGraph counts are blocked across differing native rates unless already externally harmonized/validated. Joined ZCM/TAT requires one fixed threshold across all sources. A join is also blocked when processed epoch durations, resolved activity bases, or units differ.
        </Card>
      </div>
    ),
    cleaning: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Recording start and stop">
          Use start/stop intervals to define the period that should be analysed for each file. You can upload intervals or select them from the activity plot. Full timestamps are supported, including intervals that cross midnight.
        </Card>
        <Card title="Masks and non-wear">
          Masks remove invalid periods from analysis. Uploaded and manually selected intervals remain linked to the correct file, so an exclusion for one recording is not applied to another. Missing, masked, and non-wear epochs remain unavailable rather than becoming zero activity.
        </Card>
        <Card title="What to review before continuing">
          Check that each interval is assigned to the intended file, start times occur before stop times, and overnight intervals use the correct next-day date. Review the updated plot whenever manual intervals are added.
        </Card>
      </div>
    ),
    sleep: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Sleep windows">
          Upload a sleep diary or create file-specific bedtime and wake-time windows. When no diary is available, Roenneberg_AoT is the default and Crespo_AoT is the alternative for estimating a main rest window. The application does not create a lowest-activity fallback window when the selected method finds no usable onset and offset.
        </Card>
        <Card title="Classification algorithms">
          <Table headers={["Algorithm", "Context", "Purpose", "Important note"]} rows={algorithmRows} />
        </Card>
        <Card title="When a sleep result is unavailable">
          A sleep metric may be unavailable because no window was supplied or detected, the selected algorithm could not score the data, or the window did not meet the configured coverage threshold. Review the sleep-window QC message before changing settings.
        </Card>
      </div>
    ),
    sensors: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Light data">
          Step 8 can inspect light embedded in a supported actigraphy file or use a separate light file. Review the available channels, preview the signal, and select light metrics before generating results. A recording with no usable light can still be analysed for activity; only the light outputs are skipped. In joined participant mode, light data are also joined by their real timestamps across the participant timeline, and periods without light remain missing rather than being treated as zero exposure.
        </Card>
        <Card title="RGB and multichannel light">
          When red, green, blue, white, or lux channels are available, the preview identifies them separately. Confirm the units and channel used by each selected light metric, especially when choosing thresholds.
        </Card>
        <Card title="Temperature and additional sensors">
          Consumer Garmin/Fitbit ZIP and FIT imports automatically identify supported heart rate, vendor HRV/RMSSD, oxygen saturation, temperature, breathing and stress streams where present. Step 8 displays per-stream daily mean, median, minimum, maximum and SD plus sample availability; download native and daily CSVs in a ZIP. Vendor nightly summaries are counted as records, not minutes. Activity valid-day and masking rules do not govern these independent analyses. Heart-rate SD is not HRV, and the vendor HRV SD column is not assumed to be SDNN. Missing samples are not filled and constant streams are flagged. Separate generic sensor attachments remain for record-keeping only.
        </Card>
      </div>
    ),
    metrics: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Analysis families">
          <Table headers={["Family", "Included outputs", "Purpose"]} rows={familyRows} />
        </Card>
        <Card title="Available metrics">
          <Table headers={["Code", "Metric", "Category", "What it describes"]} rows={metricRows} />
        </Card>
        <Card title="Choosing Standard or Custom mode">
          Step 7 first lets you review the Analysis settings for validity thresholds, 24-hour period definition, sleep-window coverage, and non-wear handling. Use Standard mode for common analysis groups with their recommended starting parameters. Use Custom mode when you need individual metrics or protocol-specific settings. Step 7 configures the analysis; Step 8 handles optional sensor review; Step 9 runs the analysis.
        </Card>
      </div>
    ),
    results: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Generate and review results">
          Step 9 runs the selected files and analyses. Review the file-level status, summary values, plots, daily recording quality, valid-window counts, sleep-window coverage, warnings, selected activity measure, and light results where available.
        </Card>
        <Card title="Understanding warnings">
          A warning means processing continued but something needs review, such as an excluded low-coverage day, an unavailable metric, or missing light data. A failed status means that the affected stage could not produce a usable result. Other successful outputs may still be valid.
        </Card>
        <Card title="Export outputs">
          Step 10 offers independent daily QC/activity CSV and aggregated recording-level CSV choices, a comprehensive metadata JSON with all effective defaults, plus full results JSON and the processed-activity ZIP. These output levels are GGIR-inspired but are not identical to GGIR Parts 4 and 5. The daily file does not fabricate nightly sleep metrics. Supporting information includes analysis settings, quality-control details and diagnostics. Keep the exported configuration with the result tables so the analysis can be reproduced later.
        </Card>
      </div>
    ),
    troubleshooting: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Status meanings">
          <Table headers={["Status", "Meaning", "What to do"]} rows={[
            ["Passed", "The stage completed normally.", "No action is required."],
            ["Warning", "Processing continued, but a value or quality issue needs review.", "Read the message and confirm whether the result is suitable for your analysis."],
            ["Failed", "The stage could not produce a usable result.", "Review the error, file format, selected settings, and affected file."],
            ["Skipped", "A required signal, window, or supported method was unavailable.", "Confirm that the necessary data and settings were supplied."],
          ]} />
        </Card>
        <Card title="Common problems">
          <Table headers={["Message", "Likely meaning", "Recommended action"]} rows={[
            ["413 / file too large", "The upload was rejected before processing began.", "Try a smaller file or contact the service team with the file size and format."],
            ["500, 503, or 504", "The service encountered an error, timeout, or temporary interruption.", "Retry once, preferably with one file. If it repeats, submit feedback with the request ID and visible error."],
            ["Background job not found", "The saved processing job is no longer available.", "Start the preview or analysis again. Avoid refreshing or closing the page during the run."],
            ["No light data", "No usable light channel was found.", "Continue with activity analysis or upload a separate light file."],
            ["Metric unavailable or null", "The metric lacked enough valid data, required windows, or a supported signal.", "Review daily QC, consecutive valid windows, sleep-window coverage, and metric requirements."],
            ["No Crespo/Roenneberg window", "The selected method did not find a usable main rest interval.", "Review gaps, wear time, activity measure, and recording duration; add a diary window when available."],
          ]} />
        </Card>
        <Card title="Before submitting feedback">
          Note the affected filename, file format, selected activity measure, workflow step, request ID, and exact message. Do not include participant identifiers or raw measurements in the feedback text. A contact email is required so the team can follow up.
        </Card>
      </div>
    ),
    methods: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="pyActigraphy foundation">
          Native epoch-file readers, non-parametric activity metrics, Crespo_AoT and Roenneberg_AoT procedures, and Cosinor modelling use pyActigraphy. The application prepares the selected scalar activity series, applies the chosen preprocessing, and then calls the corresponding methods. See the <a href="https://ghammad.github.io/pyActigraphy/" target="_blank" rel="noreferrer">pyActigraphy documentation</a>, <a href="https://github.com/ghammad/pyActigraphy" target="_blank" rel="noreferrer">source code</a>, and <a href="https://doi.org/10.1371/journal.pcbi.1009514" target="_blank" rel="noreferrer">package paper</a>.
        </Card>
        <Card title="What is recorded with the analysis">
          Results retain the source file and reader, resolved activity measure and units, epoch duration, selected preprocessing thresholds, start/stop intervals, masks, valid-window decisions, sleep-window coverage, algorithms, metric parameters, application version, and quality-control messages. Missing and excluded epochs remain unavailable rather than being treated as zero activity.
        </Card>
        <Card title="Data handling and feedback">
          Uploaded recording files, support files, job data, and temporary processing data are automatically deleted no later than 30 days after upload; temporary files may be deleted sooner after processing. Feedback requires a contact email and may include non-raw technical context such as filenames, selected settings, request IDs, and visible errors. Feedback and its attached context are retained for a maximum of 30 days, then automatically deleted. A minimal notification email may include the submitter email, filename, workflow step, category, and feedback ID, but not the feedback message or detailed diagnostic context. Do not include participant identifiers in filenames or feedback.
        </Card>
      </div>
    ),
    citation: (
      <Card title="How to cite ActiLab">
        <p>ActiLab. Open-source actigraphy analysis platform [computer software]. Cite the version or Git commit used and access date. <a href={DEFAULT_REPOSITORY_URL}>Source repository</a>.</p>
        <p>Also cite Hammad et al. (2021). pyActigraphy: Open-source python package for actigraphy data visualization and analysis. PLOS Computational Biology, 17(10), e1009514. <a href="https://doi.org/10.1371/journal.pcbi.1009514">DOI</a>.</p>
        <p>For raw BIN, GT3X and CWA processing, also acknowledge ActiPy (version 3.6.1; <a href="https://github.com/OxWearables/actipy" target="_blank" rel="noreferrer">software repository</a>). Report the raw reader, activity representation, epoch, non-wear settings and sleep algorithm separately.</p>
      </Card>
    ),
    terms: (
      <div style={{ display: "grid", gap: 14 }}>
        <Card title="Hosting and support">
          This web tool is hosted by the Ontario Brain Institute (OBI), with development supported through the Centre for Analytics.
        </Card>
        <TermsOfUseContent compact />
      </div>
    ),
  };

  const visibleSections = useMemo(() => {
    const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (!terms.length) return SECTIONS;

    return SECTIONS.filter((section) => {
      const renderedText = extractDocumentationText(sectionContent[section.id]);
      const corpus = `${section.label} ${NARRATIVE_SEARCH_TEXT[section.id] || ""} ${renderedText}`.toLowerCase();
      return terms.every((term) => corpus.includes(term));
    });
  }, [query]);

  useEffect(() => {
    if (visibleSections.length > 0 && !visibleSections.some((section) => section.id === activeSection)) {
      setActiveSection(visibleSections[0].id);
    }
  }, [activeSection, visibleSections]);

  return (
    <div className="documentation-centered" style={{ display: "grid", gap: 16, textAlign: "center" }}>
      <div style={{ background: "white", border: "1px solid #e2e8f0", borderRadius: 18, padding: 20 }}>
        <div style={{ display: "flex", justifyContent: "center", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ width: "100%", display: "grid", justifyItems: "center", gap: 5 }}>
            <BrandLogo width={175} />
            <div style={{ fontSize: 12, textTransform: "uppercase", letterSpacing: "0.06em", color: "#64748b", fontWeight: 800 }}>{appConfig.appName} · Help & methods</div>
            <h2 style={{ margin: "3px 0 6px", fontSize: 26, color: "#0f172a" }}>Documentation</h2>
            <div style={{ color: "#475569", lineHeight: 1.5 }}>Searchable guidance for completing the workflow, choosing settings, understanding results, and resolving common problems.</div>
          </div>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", justifyContent: "center", width: "100%" }}>
            <a href={githubDocsUrl} target="_blank" rel="noreferrer" style={{ padding: "9px 13px", borderRadius: 10, border: "1px solid #cbd5e1", color: "#0f172a", textDecoration: "none", fontWeight: 700, fontSize: 13 }}>
              Open full user guide
            </a>
            <button type="button" onClick={onClose} style={{ padding: "9px 13px", borderRadius: 10, border: "none", background: "#0f172a", color: "white", fontWeight: 700, cursor: "pointer" }}>
              Return to workflow
            </button>
          </div>
        </div>
      </div>

      <div className="documentation-content-grid" style={{ display: "grid", gridTemplateColumns: "minmax(220px, 280px) minmax(0, 1fr)", gap: 16, alignItems: "start" }}>
        <aside style={{ background: "white", border: "1px solid #e2e8f0", borderRadius: 16, padding: 14, position: "sticky", top: 24 }}>
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search the user guide"
            aria-label="Search all documentation content"
            style={{ width: "100%", boxSizing: "border-box", padding: "10px 11px", borderRadius: 9, border: "1px solid #cbd5e1", marginBottom: 7 }}
          />
          <div style={{ color: "#64748b", fontSize: 12, lineHeight: 1.4, marginBottom: 10 }}>
            Searches workflow steps, settings, file formats, metrics, results, and troubleshooting guidance.
          </div>
          <div style={{ display: "grid", gap: 6 }}>
            {visibleSections.map((section) => (
              <button
                key={section.id}
                type="button"
                onClick={() => setActiveSection(section.id)}
                style={{ border: activeSection === section.id ? "1px solid #0f172a" : "1px solid transparent", background: activeSection === section.id ? "#f1f5f9" : "transparent", borderRadius: 9, padding: "9px 10px", textAlign: "center", cursor: "pointer", color: "#0f172a", fontWeight: activeSection === section.id ? 800 : 600 }}
              >
                {section.label}
              </button>
            ))}
            {visibleSections.length === 0 && <div style={{ color: "#64748b", fontSize: 13, padding: 8 }}>No guide content matched this search.</div>}
          </div>
        </aside>

        <main>{visibleSections.length > 0 ? sectionContent[activeSection] : null}</main>
      </div>
    </div>
  );
}
