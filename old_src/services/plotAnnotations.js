// Pure plotting helpers: annotations are display-only, using half-open [start, stop) intervals.
export const intervalColor = (type, state = "") => ({
  masking: '#dc2626', nonwear: '#c2410c', startStop: '#059669', analysis: '#2563eb', draft: '#475569',
}[type] || (/no[ _-]?wear/i.test(state) ? '#b45309' : /nap/i.test(state) ? '#a16207' : /active|wake/i.test(state) ? '#0891b2' : '#7c3aed'));

export function timestampMs(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : NaN;
  if (typeof value !== 'string' || !value.trim()) return NaN;
  return Date.parse(value.trim().replace(/^(\d{4}-\d{2}-\d{2})\s+/, '$1T'));
}

export function annotationBands(intervals = {}) {
  const labels = {masking:'Manual / uploaded mask', nonwear:'Detected non-wear', startStop:'Recording interval', analysis:'Analysis interval', draft:'Draft selection'};
  const bands = Object.entries(intervals || {}).flatMap(([type, rows]) => (Array.isArray(rows) ? rows : []).flatMap(row => {
    const startT = timestampMs(row?.start), stopT = timestampMs(row?.stop);
    if (!Number.isFinite(startT) || !Number.isFinite(stopT) || stopT <= startT) return [];
    return [{...row,type,startT,stopT,color:intervalColor(type,row.state),label:type==='sleepDiary' ? `Diary: ${row.state || 'NIGHT'}` : labels[type] || type}];
  }));
  // Join touching detector blocks only, preserving provenance and exclusion status.
  const others = bands.filter(b => b.type !== 'nonwear');
  const groups = new Map();
  for (const b of bands.filter(b=>b.type==='nonwear').sort((a,b)=>a.startT-b.startT)) {
    const key = JSON.stringify([b.method,b.excluded,b.source,b.state]);
    const group = groups.get(key) || [];
    const last = group[group.length-1];
    if (last && b.startT <= last.stopT) {
      if (b.stopT > last.stopT) { last.stopT=b.stopT; last.stop=b.stop; }
    } else group.push({...b});
    groups.set(key,group);
  }
  return [...others,...[...groups.values()].flat()].sort((a,b)=>a.startT-b.startT || a.stopT-b.stopT);
}

export function visibleBands(bands, start, stop) {
  return bands.filter(b => b.startT < stop && b.stopT > start).map(b=>({...b, x1:Math.max(start,b.startT), x2:Math.min(stop,b.stopT)}));
}
export function bandsAt(bands, t) { return bands.filter(b=>b.startT<=t && t<b.stopT); }

// Assign overlapping intervals to different rows, even for the same diary state.
export function annotationTracks(bands) {
  const byLabel=new Map();
  for (const band of [...bands].sort((a,b)=>a.x1-b.x1 || a.x2-b.x2)) {
    const rows=byLabel.get(band.label)||[];
    const row=rows.find(r=>r[r.length-1].x2<=band.x1);
    if(row) row.push(band); else rows.push([band]);
    byLabel.set(band.label,rows);
  }
  return [...byLabel].map(([label,rows])=>({label, color:rows[0][0].color,rows}));
}
export function intervalDetails(b) {
  return [b.label, `${b.start} → ${b.stop}`, `Duration: ${((b.stopT-b.startT)/60000).toFixed(1)} min`,
    b.method && `Method: ${b.method}`, b.source && `Source: ${b.source}`,
    b.type==='nonwear' && typeof b.excluded==='boolean' && (b.excluded?'Selected for exclusion in QC':'Detected only — non-wear exclusion off')].filter(Boolean);
}
