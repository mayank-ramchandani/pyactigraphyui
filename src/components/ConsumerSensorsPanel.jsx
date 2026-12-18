import React, { useState } from "react";
import { downloadPreparedFile, validateConsumerDownload } from "../services/consumerWearableImport";

const metricNames = {
  mean: "Mean", median: "Median", min: "Minimum", max: "Maximum", std: "SD of minute-level values",
};
const fmt = value => value == null || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });

export default function ConsumerSensorsPanel({ reports = [], apiUrl }) {
  const [recording, setRecording] = useState("");
  const [sensor, setSensor] = useState("");
  const [metric, setMetric] = useState("median");
  const [downloadStatus, setDownloadStatus] = useState("");
  const entry = reports.find(r => r.file.name === recording) || reports[0];
  if (!entry) return null;
  const streams = entry.report.sensor_streams || [];
  const selected = streams.find(s => s.id === sensor) || streams[0];
  const summary = selected?.kind === "vendor_summary";
  const download = async () => {
    setDownloadStatus("Downloading…");
    try {
      const url = entry.report.sensor_download_url;
      if (!validateConsumerDownload(url, "sensors")) throw new Error("Invalid sensor download URL.");
      const response = await fetch(apiUrl(url), { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error(`Download unavailable (HTTP ${response.status}); reimport the archive if the job has expired.`);
      if (!response.headers.get("content-type")?.includes("application/zip")) throw new Error("Expected a ZIP archive.");
      downloadPreparedFile(new File([await response.blob()], entry.file.name.replace(/\.csv$/, "_sensors.zip"), { type: "application/zip" }));
      setDownloadStatus("");
    } catch (e) { setDownloadStatus(e.message || "Sensor download failed."); }
  };
  return (
    <section style={{background:"white",border:"1px solid #e2e8f0",borderRadius:20,padding:20}}>
      <h3 style={{margin:"0 0 8px"}}>Consumer wearable sensors</h3>
      <p style={{color:"#475569",fontSize:13,lineHeight:1.55}}>
        Independent descriptive analysis of available sensor values from the imported ZIP/FIT archive.
        Data are grouped by the selected import clock, not the actigraphy valid-day, non-wear, masking or sleep settings.
        An observed minute means at least one usable sample, not confirmed wear or a full minute of signal.
      </p>
      <label style={{display:"block",fontWeight:600,fontSize:13}}>Recording
        <select value={entry.file.name} onChange={e=>{setRecording(e.target.value);setSensor("");setDownloadStatus("");}} style={{display:"block",width:"100%",padding:8,margin:"5px 0 12px"}}>
          {reports.map(r=><option key={r.file.name} value={r.file.name}>{r.file.name}</option>)}
        </select>
      </label>
      {!selected ? <p style={{color:"#64748b",fontSize:13}}>No supported additional sensor values were returned. Reimport with the matching sensor-enabled backend if the archive has additional data.</p> : <>
        <div style={{display:"flex",gap:12,flexWrap:"wrap",marginBottom:12}}>
          <label style={{flex:"1 1 240px",fontSize:13,fontWeight:600}}>Sensor
            <select value={selected.id} onChange={e=>setSensor(e.target.value)} style={{display:"block",width:"100%",padding:8,marginTop:4}}>
              {streams.map(s=><option key={s.id} value={s.id}>{s.label}</option>)}
            </select>
          </label>
          <label style={{flex:"1 1 200px",fontSize:13,fontWeight:600}}>Daily metric
            <select value={metric} onChange={e=>setMetric(e.target.value)} style={{display:"block",width:"100%",padding:8,marginTop:4}}>
              {Object.entries(metricNames).map(([k,v])=><option key={k} value={k}>{summary && k==="std" ? "SD of summary values" : v}</option>)}
            </select>
          </label>
        </div>
        <div style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(130px,1fr))",gap:8,marginBottom:12}}>
          {[
            ["Valid native timestamps",fmt(selected.native_valid_timestamps)],
            [summary ? "Dates with summaries" : "Observed minutes",fmt(summary ? selected.daily.filter(day=>day.summary_records>0).length : selected.observed_minutes)],
            ["Mean",`${fmt(selected.mean)} ${selected.unit}`],
            ["Median",`${fmt(selected.median)} ${selected.unit}`],
          ].map(([name,value])=><div key={name} style={{background:"#f8fafc",padding:12,borderRadius:10}}><div style={{fontSize:12,color:"#64748b"}}>{name}</div><strong>{value}</strong></div>)}
        </div>
        {selected.constant_signal && <p role="note" style={{fontSize:13,color:"#92400e"}}>All values are identical. Verify whether this is a placeholder or measurement artifact before interpreting this stream.</p>}
        {selected.id.includes("rmssd") || selected.id.startsWith("reported_hrv") || selected.id === "nightly_ibi_entropy" ?
          <p style={{fontSize:13,color:"#92400e"}}>Vendor-reported beat-interval statistics only. The tool does not derive HRV from heart rate (BPM); the vendor standard-deviation field is not assumed to be SDNN. Intermittent HRV does not need 16-hour coverage.</p> : null}
        {["spo2","daily_spo2","temperature","nightly_temperature"].includes(selected.id) && <p style={{fontSize:13,color:"#92400e"}}>Values are manufacturer estimates. Check contact, off-wrist periods and signal quality; temperature is not necessarily core body temperature. These summaries are not a clinical measurement or diagnosis.</p>}
        {selected.id === "heart_rate" && <p style={{fontSize:13,color:"#64748b"}}>SD describes variation in minute-averaged heart rate, not beat-to-beat HRV or resting heart rate.</p>}
        <div style={{fontSize:12,color:"#64748b",marginBottom:6}}>Analysis clock: UTC{entry.report.analysis_fixed_utc_offset}. Full observed stream; no zero-fill. Days without samples within this stream's span are shown as missing. {summary && "Dates use the vendor summary’s logged timestamp, not a reconstructed sleep date."}</div>
        <div style={{maxHeight:360,overflow:"auto",border:"1px solid #e2e8f0",borderRadius:10}}>
          <table style={{width:"100%",borderCollapse:"collapse",fontSize:13}}>
            <thead style={{position:"sticky",top:0,background:"#f8fafc"}}>
              <tr>{["Date",summary ? "Summary records" : "Minutes with samples",`${summary && metric==="std" ? "SD of summary values" : metricNames[metric]} (${selected.unit})`].map(h=><th key={h} scope="col" style={{padding:9,textAlign:"left"}}>{h}</th>)}</tr>
            </thead>
            <tbody>{selected.daily.map(day=><tr key={day.date} style={{borderTop:"1px solid #e2e8f0"}}>
              <td style={{padding:9}}>{day.date}</td>
              <td style={{padding:9}}>{fmt(summary ? day.summary_records : day.observed_minutes)} {!summary && <div aria-hidden="true" style={{height:5,background:"#e2e8f0",borderRadius:3,marginTop:4}}><div style={{width:`${Math.min(100,day.observed_minutes/1440*100)}%`,height:"100%",background:"#0d9488",borderRadius:3}}/></div>}</td>
              <td style={{padding:9}}>{fmt(day[metric])}</td>
            </tr>)}</tbody>
          </table>
        </div>
        <p style={{fontSize:12,color:"#64748b"}}>{summary ? "Vendor summaries are counted as records; their timestamp is not a measure of wear duration. SD is sample SD (n−1) across summary values." : "Bars represent minutes with samples out of a 24-hour day. Neither the bar nor the summary certifies wear time. SD is sample SD (n−1) across observed minute means."}</p>
        {entry.report.sensor_download_url && <button type="button" disabled={downloadStatus==="Downloading…"} onClick={download}>Download native sensor CSVs and daily summaries (ZIP)</button>}
        {downloadStatus && <p role="status" style={{fontSize:13}}>{downloadStatus}</p>}
      </>}
    </section>
  );
}
