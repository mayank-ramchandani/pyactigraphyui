import React from "react";
import {ResponsiveContainer,LineChart,Line,XAxis,YAxis,Tooltip,CartesianGrid,ReferenceArea,Brush} from "recharts";
export const intervalColor=(type,state="")=>type==='masking'?'#dc2626':type==='nonwear'?'#ea580c':type==='startStop'?'#059669':/nap/i.test(state)?'#d97706':/no.?wear/i.test(state)?'#ea580c':/active|wake/i.test(state)?'#0891b2':'#7c3aed';
export function annotationBands(intervals={}) {
  return Object.entries(intervals).flatMap(([type,rows])=>(rows||[]).map(row=>({...row,type,color:intervalColor(type,row.state),label:type==='sleepDiary'?`Diary: ${row.state||'NIGHT'}`:({masking:'Mask',nonwear:'Detected non-wear',startStop:'Recording interval'}[type]||type)})));
}
export function alignedBands(points, intervals) {
  const times=points.map(p=>({t:Date.parse(p.timestamp),key:p.timestamp})).filter(p=>Number.isFinite(p.t));
  return annotationBands(intervals).flatMap(b=>{const start=Date.parse(b.start),stop=Date.parse(b.stop);const inside=times.filter(p=>p.t>=start&&p.t<stop);return inside.length?[{...b,x1:inside[0].key,x2:inside[inside.length-1].key}]:[];});
}
export default function AnnotatedRecordingPlot({preview}) {
  const points=(preview?.full_recording_preview||[]).map(p=>({...p,t:Date.parse(p.timestamp)})).filter(p=>Number.isFinite(p.t));
  if(!points.length)return null;
  const first=points[0].t,last=points[points.length-1].t;
  const bands=annotationBands(preview.support_intervals).map(b=>({...b,startT:Math.max(first,Date.parse(b.start)),stopT:Math.min(last,Date.parse(b.stop))})).filter(b=>b.stopT>b.startT);
  const legends=[...new Map(bands.map(b=>[b.label,b.color])).entries()];
  return <div style={{border:'1px solid #e2e8f0',borderRadius:12,padding:12,marginBottom:12}}><strong>Annotated activity recording</strong><p style={{fontSize:12,color:'#64748b'}}>Activity before final quality exclusions. Shading marks annotations, not automatically scored sleep; missing intervals may be absent from this sampled preview.</p><div style={{height:290,width:'100%'}}><ResponsiveContainer><LineChart data={points}><CartesianGrid strokeDasharray="3 3"/><XAxis dataKey="t" type="number" scale="time" domain={['dataMin','dataMax']} tickFormatter={v=>new Date(v).toLocaleString()} minTickGap={70}/><YAxis/><Tooltip labelFormatter={v=>new Date(v).toLocaleString()}/>{bands.map((b,i)=><ReferenceArea key={i} x1={b.startT} x2={b.stopT} fill={b.color} fillOpacity={.15} stroke={b.color} strokeOpacity={.25} ifOverflow="hidden"/>)}<Line dataKey="activity" stroke="#2563eb" dot={false} isAnimationActive={false} connectNulls={false}/><Brush dataKey="t" tickFormatter={v=>new Date(v).toLocaleString()} height={24}/></LineChart></ResponsiveContainer></div><div style={{display:'flex',flexWrap:'wrap',gap:12,fontSize:12}}>{legends.map(([label,color])=><span key={label}><span style={{display:'inline-block',width:10,height:10,background:color,marginRight:5}}/>{label}</span>)}</div></div>;
}
