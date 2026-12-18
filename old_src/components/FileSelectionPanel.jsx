import React, { useState } from "react";
import wearableConverterUrl from "../assets/consumer_wearable_converter.py?url";
import { isConsumerExport, isConsumerProxy, validFixedOffset, CONSUMER_UPLOAD_LIMIT, downloadPreparedFile } from "../services/consumerWearableImport";

const acceptedActigraphyExtensions = [
  ".agd",
  ".atr",
  ".awd",
  ".bba",
  ".bin",
  ".csv",
  ".cwa",
  ".dqt",
  ".gt3x",
  ".mesa",
  ".mtn",
  ".rpx",
  ".tal",
  ".txt",
  ".gz",
  ".zip",
  ".fit",
];

function getExtension(name) {
  const parts = String(name || "").toLowerCase().split(".");
  return parts.length > 1 ? `.${parts.pop()}` : "";
}

export default function FileSelectionPanel({
  title,
  uploadedFiles,
  setCurrentStep = () => {},
  analysisMode,
  setAnalysisMode,
  participantFileMode = "separate",
  setParticipantFileMode = () => {},
  setPreviewLoaded,
  setPreviewData,
  setPreviewError,
  setAnalysisError,
  setResultsGenerated,
  fileError,
  setFileError,
  onActigraphyFilesChange,
  onConsumerFilesImport,
  consumerImportBusy = false,
  consumerImportProgress = "",
  consumerImportReports = [],
  onCsvNeedsMapping,
  showManualMapping = false,
  setShowManualMapping = () => {},
}) {
  const [uploadError, setUploadError] = useState("");
  const [uploadHelpOpen, setUploadHelpOpen] = useState(false);
  const [utcOffset, setUtcOffset] = useState("+00:00");
  const [garminMode, setGarminMode] = useState("observed");
  const [authorized, setAuthorized] = useState(false);
  const actigraphyFiles = uploadedFiles.actigraphy || [];
  const containsProxy = actigraphyFiles.some(isConsumerProxy);
  const hasCsvActigraphy = !containsProxy && actigraphyFiles.length > 0 && actigraphyFiles.every((file) => getExtension(file.name) === ".csv");

  const handleFiles = async (fileList) => {
    if (consumerImportBusy) return;
    const files = Array.from(fileList || []);
    setUploadError("");
    setFileError?.("");

    if (files.length > 0) {
      const invalid = files.find((file) => {
        const lower = file.name.toLowerCase();
        return !acceptedActigraphyExtensions.some((extension) => lower.endsWith(extension));
      });

      if (invalid) {
        const message = `Unsupported file format: ${invalid.name}. Accepted actigraphy files: ${acceptedActigraphyExtensions.join(", ")}`;
        setUploadError(message);
        setFileError?.(message);
        return;
      }

      if (files.some(isConsumerExport)) {
        let message = "";
        if (!files.every(isConsumerExport)) message = "Select only Garmin/Fitbit ZIP or FIT exports in this upload; select normal actigraphy recordings separately.";
        else if (!authorized) message = "Confirm authorization in the Garmin / Fitbit import settings before uploading an account export.";
        else if (!validFixedOffset(utcOffset)) message = "Enter a fixed UTC offset in +HH:MM or -HH:MM format.";
        else if (files.some(file => file.size > CONSUMER_UPLOAD_LIMIT)) message = "Online conversion is limited to 100 MiB per archive. Use the local converter for larger files.";
        if (message) { setUploadError(message); setFileError?.(message); return; }
        await onConsumerFilesImport?.(files, { utcOffset, garminMode });
        return;
      }
      if (files.some(isConsumerProxy) && !files.every(isConsumerProxy)) {
        const message = "Select consumer activity proxy CSVs separately from ordinary actigraphy recordings.";
        setUploadError(message); setFileError?.(message); return;
      }
      const extensions = [...new Set(files.map((file) => getExtension(file.name)))];
      if (extensions.length > 1) {
        const message = "Please upload only one actigraphy file type at a time. Multiple files are allowed, but they must all have the same extension.";
        setUploadError(message);
        setFileError?.(message);
        return;
      }
    }

    onActigraphyFilesChange?.(files);
    setPreviewLoaded?.(false);
    setPreviewData?.(null);
    setPreviewError?.("");
    setAnalysisError?.("");
    setResultsGenerated?.(false);
    setCurrentStep("1");
  };

  return (
    <div style={{ background: "white", border: "1px solid #e2e8f0", borderRadius: 20, padding: 20 }}>
      <h2 style={{ marginTop: 0, marginBottom: 8 }}>{title}</h2>
      <p style={{ color: "#64748b", marginTop: 0, marginBottom: 16 }}>
        Upload actigraphy recordings here. Sleep diaries, masks, start/stop files, light files, and other sensor files are added later in the step where they are used.
      </p>

      <div style={{ marginBottom: 16, padding: "14px 16px", border: "1px solid #bfdbfe", borderRadius: 12, background: "#f8fafc" }}>
        <strong>Garmin Connect / Fitbit Takeout uploads</strong>
        <p style={{ fontSize: 13, color: "#475569", lineHeight: 1.55 }}>
          Select the original export ZIP (or an individual Garmin wellness FIT) in the file picker below.
          ActiLab converts it once into a 60-second activity CSV and coverage report, then uses that CSV for every workflow step.
          Archive contents may include account identifiers and sensitive health data; upload only authorized, de-identified data.
        </p>
        <div className="two-option-grid" style={{ display: "grid", gridTemplateColumns: "repeat(2,minmax(0,1fr))", gap: 12, marginBottom: 10 }}>
          <label style={{ fontSize: 13, fontWeight: 700 }}>
            Analysis clock (fixed UTC offset)
            <input value={utcOffset} disabled={consumerImportBusy} onChange={e => setUtcOffset(e.target.value)} placeholder="+00:00" style={{width:"100%", boxSizing:"border-box", padding:8, display:"block", marginTop:5}}/>
            <span style={{display:"block", fontWeight:400, color:"#64748b", marginTop:3}}>Default UTC. Use the participant's known constant offset, e.g. -05:00.</span>
          </label>
          <label style={{ fontSize: 13, fontWeight: 700 }}>
            Garmin activity reconstruction
            <select value={garminMode} disabled={consumerImportBusy} onChange={e => setGarminMode(e.target.value)} style={{width:"100%", padding:8, display:"block", marginTop:5}}>
              <option value="observed">Observed only (recommended)</option>
              <option value="bounded">Exploratory bounded reconstruction</option>
            </select>
            <span style={{display:"block", fontWeight:400, color:"#64748b", marginTop:3}}>Optional HR-supported inference, max 30 minutes. Every inferred epoch is flagged. Fitbit is unaffected.</span>
          </label>
        </div>
        <label style={{display:"flex", gap:8, alignItems:"flex-start", fontSize:13, color:"#334155"}}>
          <input type="checkbox" checked={authorized} disabled={consumerImportBusy} onChange={e => setAuthorized(e.target.checked)} style={{marginTop:2}} />
          I am authorized to upload these account exports and have addressed participant identifiers and privacy requirements.
        </label>
        <p style={{fontSize:12,color:"#64748b",marginBottom:0}}>Online: 100 MiB compressed per export. For private or larger exports, <a href={wearableConverterUrl} download="consumer_wearable_converter.py">download the local Python converter</a>.</p>
      </div>

      {consumerImportBusy && <div role="status" aria-live="polite" style={{marginBottom:14,padding:12,borderRadius:10,background:"#eff6ff",color:"#1e40af",fontWeight:700}}>{consumerImportProgress || "Preparing wearable activity CSV…"}</div>}

      {consumerImportReports.map((item, i) => (
        <div key={item.file.name} style={{marginBottom:12,padding:14,border:"1px solid #bbf7d0",borderRadius:12,background:"#f0fdf4"}}>
          <strong>{item.sourceName} → {item.file.name}</strong>
          <p style={{fontSize:13,color:"#334155",margin:"6px 0"}}>{item.report.device === "fitbit" ? "Fitbit activity classifications" : item.report.garmin_mode === "bounded" ? "Garmin bounded reconstruction" : "Garmin observed intensity"} · UTC{item.report.analysis_fixed_utc_offset} · 60-second epochs</p>
          <p style={{fontSize:13,color:"#334155",margin:"6px 0"}}>{item.report.activity.observed_minutes.toLocaleString()} observed, {item.report.activity.inferred_minutes.toLocaleString()} inferred, {(item.report.activity.grid_minutes - item.report.activity.available_minutes).toLocaleString()} missing minutes; {item.report.activity.days_with_16h} days with ≥16 hours of available activity.</p>
          {item.report.activity.days_with_16h === 0 && <p style={{color:"#92400e",fontSize:13}}>No days meet the default 16-hour activity coverage criterion. Garmin may record intensity only when its state changes. This is not proof of non-wear. The threshold is not automatically lowered.</p>}
          <p style={{fontSize:13,color:"#334155",margin:"6px 0"}}>Activity UTC range: {item.report.activity.utc_start} – {item.report.activity.utc_stop}</p>
          {(item.report.sensor_streams || []).filter(stream=>stream.id==="heart_rate").map(stream=><p key={stream.id} style={{fontSize:13,color:"#334155",margin:"6px 0"}}>Heart rate: {stream.observed_minutes.toLocaleString()} minutes with samples; {stream.days_with_16h_sample_presence} dates with at least 960 sampled minutes. This is separate from activity coverage and is not confirmed wear time.</p>)}
          {!Array.isArray(item.report.sensor_streams) && <p style={{fontSize:13,color:"#92400e"}}>This backend returned activity only. Deploy the sensor-enabled revision to access additional streams.</p>}
          {(item.report.sensor_streams || []).length > 0 && <p style={{fontSize:13,color:"#334155",margin:"6px 0"}}>{item.report.sensor_streams.length} additional sensor streams available on Step 8. Sensor availability is assessed separately from activity coverage.</p>}
          <div style={{display:"flex",gap:8,flexWrap:"wrap"}}>
            <button type="button" onClick={() => downloadPreparedFile(item.file)}>Download prepared CSV</button>
            <button type="button" onClick={() => downloadPreparedFile(item.coverage)}>Download coverage CSV</button>
          </div>
        </div>
      ))}

      {containsProxy && (
        <div role="note" style={{ marginBottom: 14, padding: 12, borderRadius: 12, background: "#fffbeb", border: "1px solid #fcd34d", color: "#78350f", fontSize: 13 }}>
          Consumer wearable activity is a manufacturer-derived binary proxy (0/1), not calibrated actigraphy.
          Recordings are analyzed separately. Raw processing, algorithmic non-wear detection and sleep scoring are unavailable.
        </div>
      )}

      {(uploadError || fileError) && (
        <div style={{ marginBottom: 16, padding: 12, borderRadius: 12, border: "1px solid #fecaca", background: "#fef2f2", color: "#991b1b", fontSize: 14 }}>
          {uploadError || fileError}
        </div>
      )}

      <label
        onMouseEnter={() => setUploadHelpOpen(true)}
        onMouseLeave={() => setUploadHelpOpen(false)}
        style={{ display: "block", position: "relative", border: "2px dashed #cbd5e1", borderRadius: 16, padding: 24, background: "#f8fafc", cursor: "pointer" }}
      >
        {uploadHelpOpen && (
          <div
            role="tooltip"
            style={{
              position: "absolute",
              left: "50%",
              bottom: "calc(100% + 10px)",
              transform: "translateX(-50%)",
              zIndex: 100,
              width: "min(620px, calc(100vw - 64px))",
              padding: 14,
              borderRadius: 14,
              border: "1px solid #bfdbfe",
              background: "white",
              color: "#334155",
              boxShadow: "0 12px 30px rgba(15,23,42,0.16)",
              fontSize: 13,
              lineHeight: 1.5,
              textAlign: "left",
              pointerEvents: "none",
            }}
          >
            <div style={{ fontWeight: 800, color: "#1e3a8a", marginBottom: 4 }}>Accepted actigraphy files</div>
            <div>Supported actigraphy file types: {acceptedActigraphyExtensions.join(", ")}. ActiGraph .gt3x, GENEActiv .bin and Axivity .cwa recordings are inspected for embedded light later on the Other Sensors page.</div>
            <div style={{ fontWeight: 800, color: "#1e3a8a", marginTop: 10, marginBottom: 4 }}>Multiple files allowed</div>
            <div>Multiple ordinary actigraphy files can be uploaded together when they use the same extension. Consumer export ZIP/FIT files are converted separately and never joined. Choose whether they are separate recordings or files from one participant that should be joined by their real timestamps. Joined mode applies throughout the workflow. Each file is processed independently to a common analytical epoch before joining. Different native accelerometer sampling rates are retained in provenance and trigger metric-specific information or warnings; incompatible source/device activity is rejected.</div>
          </div>
        )}
        <div style={{ fontWeight: 800, fontSize: 17 }}>Actigraphy files</div>
        <div style={{ fontSize: 13, color: "#64748b", marginTop: 6 }}>
          {actigraphyFiles.length ? `${actigraphyFiles.length} file(s) selected` : "No actigraphy files selected"}
        </div>
        {actigraphyFiles.length > 0 && (
          <div style={{ marginTop: 8, color: "#475569", fontSize: 13, lineHeight: 1.5 }}>
            {actigraphyFiles.map((file) => file.name).join(", ")}
          </div>
        )}
        <input
          type="file"
          multiple
          disabled={consumerImportBusy}
          accept={acceptedActigraphyExtensions.join(",")}
          style={{ display: "none" }}
          onChange={(event) => { const files = Array.from(event.target.files || []); event.target.value = ""; void handleFiles(files); }}
        />
        <div style={{ marginTop: 14, display: "inline-block", padding: "9px 13px", borderRadius: 10, border: "1px solid #cbd5e1", background: "white", fontWeight: 700 }}>
          Choose actigraphy files
        </div>
      </label>

      {actigraphyFiles.length > 1 && !containsProxy && (
        <div style={{ marginTop: 20, border: "1px solid #bfdbfe", borderRadius: 16, padding: 16, background: "#eff6ff" }}>
          <div style={{ fontWeight: 800, marginBottom: 6 }}>How should these files be treated?</div>
          <div style={{ color: "#475569", fontSize: 13, lineHeight: 1.5, marginBottom: 12 }}>
            Choose this before continuing because it controls the entire workflow, not only the final Results page. Changing the mode later resets loaded previews and manually drawn intervals so file-scoped selections are not accidentally reused with a different timeline.
          </div>
          <div className="two-option-grid" style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 10 }}>
            <label style={{ display: "block", border: participantFileMode === "separate" ? "2px solid #2563eb" : "1px solid #cbd5e1", borderRadius: 14, padding: 13, cursor: "pointer", background: participantFileMode === "separate" ? "white" : "#f8fafc" }}>
              <input type="radio" name="participantFileModeImport" checked={participantFileMode === "separate"} onChange={() => setParticipantFileMode("separate")} />
              <span style={{ marginLeft: 8, fontWeight: 800 }}>Analyze files separately</span>
              <span style={{ display: "block", color: "#475569", fontSize: 13, lineHeight: 1.5, marginTop: 6 }}>Use this when files are different participants or should produce independent previews, QC, and metric results.</span>
            </label>
            <label style={{ display: "block", border: participantFileMode === "join" ? "2px solid #2563eb" : "1px solid #cbd5e1", borderRadius: 14, padding: 13, cursor: "pointer", background: participantFileMode === "join" ? "white" : "#f8fafc" }}>
              <input type="radio" name="participantFileModeImport" checked={participantFileMode === "join"} onChange={() => setParticipantFileMode("join")} />
              <span style={{ marginLeft: 8, fontWeight: 800 }}>Join as one participant timeline</span>
              <span style={{ display: "block", color: "#475569", fontSize: 13, lineHeight: 1.5, marginTop: 6 }}>Use only when every uploaded file belongs to the same participant. Each recording is processed independently to the common analytical epoch, then activity and light are joined by real timestamps. Gaps remain missing, duplicate boundaries are de-duplicated, and different native accelerometer sampling rates are explicitly assessed before the join.</span>
            </label>
          </div>
        </div>
      )}

      {hasCsvActigraphy && (
        <div style={{ marginTop: 20, border: "1px solid #dbeafe", borderRadius: 16, padding: 16, background: "#eff6ff" }}>
          <label style={{ display: "flex", gap: 10, alignItems: "flex-start", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={showManualMapping}
              onChange={(event) => {
                const checked = event.target.checked;
                setShowManualMapping(checked);
                if (checked) onCsvNeedsMapping?.();
              }}
              style={{ marginTop: 3 }}
            />
            <span>
              <strong>Manually map CSV columns</strong>
              <span style={{ display: "block", color: "#475569", fontSize: 14, lineHeight: 1.5, marginTop: 4 }}>
                Use this when automatic detection misses timestamps, activity/counts, raw X/Y/Z acceleration, units, light, temperature or non-wear columns. Raw XYZ requires explicit units if they cannot be inferred safely. The mapping form remains on this importing page.
              </span>
            </span>
          </label>
        </div>
      )}

      <div style={{ marginTop: 20, border: "1px solid #e2e8f0", borderRadius: 16, padding: 16, background: "#f8fafc" }}>
        <div style={{ fontWeight: 700, marginBottom: 10 }}>Analysis type</div>
        <div className="two-option-grid" style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 10 }}>
          {[
            {
              id: "standard",
              label: "Standard / Default Analysis",
              description: "Uses the standard preprocessing rules and default metric selections while still allowing review of every stage.",
            },
            {
              id: "custom",
              label: "Customized Analysis",
              description: "Lets you change preprocessing thresholds, algorithms, metrics, mappings, and advanced parameters.",
            },
          ].map((mode) => {
            const selected = analysisMode === mode.id;
            return (
              <button
                key={mode.id}
                type="button"
                onClick={() => setAnalysisMode(mode.id)}
                style={{
                  padding: "12px 14px",
                  borderRadius: 14,
                  border: selected ? "1px solid #0f172a" : "1px solid #cbd5e1",
                  background: selected ? "#0f172a" : "white",
                  color: selected ? "white" : "#0f172a",
                  cursor: "pointer",
                  textAlign: "center",
                  width: "100%",
                  minHeight: 104,
                }}
              >
                <div style={{ fontWeight: 700 }}>{mode.label}</div>
                <div style={{ fontSize: 13, marginTop: 6, color: selected ? "rgba(255,255,255,0.9)" : "#475569" }}>
                  {mode.description}
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
