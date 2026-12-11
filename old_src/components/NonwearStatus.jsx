import React from 'react';

const labels = {
  actipy_inspired_10s_90m: 'ActiPy-inspired (raw XYZ)', actipy_inspired: 'ActiPy-inspired (raw XYZ)',
  van_hees_30m_sd_or_range: 'Van Hees (30-minute raw XYZ)',
  triaxial_sd_range_60m_15m_ggir_inspired: 'GGIR-inspired raw XYZ',
  van_hees: 'Van Hees (raw XYZ)', choi: 'Choi (counts)', troiano: 'Troiano (counts)',
  none: 'None', native_or_uploaded_reader_wear_mask: 'Imported/device wear mask', unavailable: 'Unavailable',
};
const num = n => n == null ? '—' : Number(n).toLocaleString();

export default function NonwearStatus({ details, hours, excludedHours, compact=false }) {
  if (!details) return <p style={{fontSize:12,color:'#92400e'}}>Non-wear diagnostics missing from this response. Regenerate QC; check that the backend is updated.</p>;
  const status=details.status || (details.windows_checked ? 'legacy_completed' : 'unavailable');
  const message={detected:'Detection completed — non-wear identified',completed_no_nonwear:'Detection completed — no non-wear identified',insufficient_coverage:'Not estimable — no eligible windows',disabled:'Automatic detection disabled',unavailable:'Automatic detection unavailable',legacy_completed:'Detector reported tested windows; refresh to obtain detailed status'}[status] || status;
  const completed=['detected','completed_no_nonwear','legacy_completed'].includes(status);
  const unit=['choi','troiano'].includes(details.method)?'one-minute count bins':'screening windows';
  return <div role="status" style={{border:'1px solid #cbd5e1',borderRadius:9,padding:compact?8:12,background:'#f8fafc',margin:'8px 0',fontSize:13,color:'#334155',lineHeight:1.55}}>
    <strong style={{color:completed?'#155e75':'#92400e'}}>{message}</strong>
    <div>Method: {labels[details.method] || details.method || 'Unknown'} · {num(details.windows_checked)} eligible {unit} tested</div>
    <div>{details.candidate_windows != null && <>Candidates: {num(details.candidate_windows)} · Skipped for coverage: {num(details.windows_skipped_coverage)} · </>}{details.qualifying_windows != null && <>{details.method==='actipy_inspired_10s_90m' ? 'Stationary windows' : 'Qualifying windows'}: {num(details.qualifying_windows)} · </>}Detected interval blocks: {num(details.interval_count)}</div>
    {details.native_samples_screened != null && <div>Finite XYZ samples received: {num(details.native_samples_screened)} · Native rate: {num(details.native_sample_rate_hz)} Hz</div>}
    {details.sd_threshold_g != null && <div>SD threshold: {num(details.sd_threshold_g*1000)} mg{details.range_threshold_g != null && <> · Range: {num(details.range_threshold_g*1000)} mg</>} · {num(details.min_axes)} axes ({String(details.axis_rule||'').toUpperCase()}) · {details.window_minutes < 1 ? `${Math.round(details.window_minutes*60)} s` : `${num(details.window_minutes)} min`} window / {details.step_minutes < 1 ? `${Math.round(details.step_minutes*60)} s` : `${num(details.step_minutes)} min`} step · {num(details.minimum_coverage*100)}% minimum coverage</div>}
    {details.minimum_duration_minutes != null && <div>Minimum bout: {details.minimum_duration_minutes} min</div>}
    {details.longest_stationary_minutes != null && <div>Longest stationary bout: {Number(details.longest_stationary_minutes).toFixed(2)} min (90 min required)</div>}
    {hours != null && details.detected_mask_available !== false && <div>Detected/mapped non-wear: <strong>{Number(hours).toFixed(2)} h</strong>{excludedHours != null && <> · Excluded from analysis: <strong>{Number(excludedHours).toFixed(2)} h</strong></>}</div>}
    {details.unavailable_reason && <div>{details.unavailable_reason}</div>}
    {details.detected_mask_available && !completed && <div>An imported/device wear mask is available independently of the automatic detector.</div>}
    {status==='completed_no_nonwear' && <div>Zero detections is not proof of continuous wear. Short removals, movement during removal or device noise can prevent detection.</div>}
    {!compact && details.limitations && <div style={{fontSize:12,marginTop:3}}>{details.limitations}</div>}
  </div>;
}
