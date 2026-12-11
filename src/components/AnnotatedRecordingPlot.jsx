import NonwearStatus from "./NonwearStatus";
import React, {useMemo,useState} from 'react';
import {ResponsiveContainer,LineChart,Line,XAxis,YAxis,Tooltip,CartesianGrid,ReferenceArea,Brush} from 'recharts';
import {annotationBands,annotationTracks,bandsAt,intervalDetails,timestampMs,visibleBands} from '../services/plotAnnotations';

const fmt=t=>new Date(t).toLocaleString();
const tick=t=>new Date(t).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});

function RecordingTooltip({active,label,payload,bands,valueLabel,valueKey}) {
  if(!active || label==null || !Number.isFinite(Number(label)))return null;
  const t=Number(label), activeBands=bandsAt(bands,t);
  const point=payload?.find(p=>p.dataKey===valueKey)?.payload;
  return <div style={{background:'white',border:'1px solid #cbd5e1',borderRadius:8,padding:10,fontSize:12,maxWidth:360,maxHeight:300,overflowY:'auto'}}>
    <strong>{fmt(t)}</strong>
    <div>{valueLabel}: {point?.[valueKey] ?? 'No sampled value'}</div>
    {activeBands.map((b,i)=><div key={i} style={{borderLeft:`3px solid ${b.color}`,paddingLeft:6,marginTop:7}}>{intervalDetails(b).map((s,j)=><div key={j}>{j===0?<strong>{s}</strong>:s}</div>)}</div>)}
  </div>;
}

function IntervalTracks({bands,domain}) {
  const [hover,setHover]=useState(null);
  const tracks=annotationTracks(bands), span=domain[1]-domain[0];
  if(!tracks.length || span<=0)return null;
  return <div style={{marginTop:8,fontSize:12}}>
    <div style={{color:'#475569',marginBottom:6}}>Interval tracks · hover, tap or focus a bar for exact start, stop, duration and source.</div>
    {tracks.map(({label,color,rows})=><div key={label} style={{marginLeft:71,marginRight:20,marginBottom:5}}>
      <span style={{color:'#334155',overflowWrap:'anywhere'}}><span style={{display:'inline-block',width:9,height:9,marginRight:5,background:color}}/>{label}</span>
      <div style={{marginTop:3}}>{rows.map((row,i)=><div key={i} style={{position:'relative',height:15,background:'#f1f5f9',borderRadius:3,marginBottom:2}}>{row.map((b,j)=><button type="button" key={`${b.startT}-${b.stopT}-${j}`} aria-label={intervalDetails(b).join('. ')} title={intervalDetails(b).join('\n')} onMouseEnter={()=>setHover(b)} onMouseLeave={()=>setHover(null)} onFocus={()=>setHover(b)} onBlur={()=>setHover(null)} onClick={()=>setHover(b)} style={{position:'absolute',left:`${(b.x1-domain[0])/span*100}%`,width:`${(b.x2-b.x1)/span*100}%`,minWidth:2,top:1,bottom:1,border:0,borderRadius:2,padding:0,background:b.color,cursor:'pointer',opacity:b.excluded===false?.55:.9}}/>)}</div>)}</div>
    </div>)}
    {hover && bands.some(b=>b.label===hover.label&&b.startT===hover.startT&&b.stopT===hover.stopT) && <div role="status" style={{borderLeft:`3px solid ${hover.color}`,background:'#f8fafc',padding:8,marginTop:6}}>{intervalDetails(hover).map((s,i)=><div key={i}>{i===0?<strong>{s}</strong>:s}</div>)}</div>}
  </div>;
}

export function RecordingTimeline({plotPoints=[],intervals={},valueKey='activity',valueLabel='Activity',onClick,showReset=true}) {
  const points=useMemo(()=>plotPoints.map(p=>({...p,t:timestampMs(p.timestamp ?? p.time)})).filter(p=>Number.isFinite(p.t)).sort((a,b)=>a.t-b.t),[plotPoints]);
  const bands=useMemo(()=>annotationBands(intervals),[intervals]);
  const [hidden,setHidden]=useState([]);
  const [range,setRange]=useState(null);
  const [resetKey,setResetKey]=useState(0);
  if(!points.length)return null;
  const maxIndex=points.length-1;
  const startIndex=Math.min(Math.max(range?.startIndex??0,0),maxIndex);
  const endIndex=Math.min(Math.max(range?.endIndex??maxIndex,startIndex),maxIndex);
  const first=points[startIndex].t,last=points[endIndex].t;
  const domain=[first,Math.max(last,first+1)];
  const filtered=bands.filter(b=>!hidden.includes(b.label));
  const visible=visibleBands(filtered,...domain);
  const legends=[...new Map(bands.map(b=>[b.label,b.color])).entries()];
  return <div>
    <div style={{display:'flex',flexWrap:'wrap',alignItems:'center',gap:10,fontSize:12,marginBottom:5}}>
      {legends.map(([label,color])=><label key={label} style={{display:'inline-flex',alignItems:'center',gap:5,cursor:'pointer'}}><input type="checkbox" checked={!hidden.includes(label)} onChange={()=>setHidden(old=>old.includes(label)?old.filter(x=>x!==label):[...old,label])}/><span style={{width:9,height:9,background:color,display:'inline-block'}}/>{label}</label>)}
      {showReset && <button type="button" onClick={()=>{setRange(null);setResetKey(x=>x+1);}} style={{marginLeft:'auto',fontSize:12}}>Reset zoom</button>}
    </div>
    <div style={{width:'100%',height:300}}><ResponsiveContainer key={resetKey} width="100%" height="100%">
      <LineChart data={points} onClick={onClick} margin={{top:8,right:20,left:5,bottom:10}}>
        <CartesianGrid strokeDasharray="3 3"/>
        <XAxis dataKey="t" type="number" scale="time" domain={domain} allowDataOverflow tickFormatter={tick} minTickGap={65} tick={{fontSize:11}}/>
        <YAxis width={66} tick={{fontSize:11}}/>
        <Tooltip filterNull={false} content={<RecordingTooltip bands={filtered} valueLabel={valueLabel} valueKey={valueKey}/>}/>
        {visible.map((b,i)=><ReferenceArea key={`${b.type}-${i}`} x1={b.x1} x2={b.x2} fill={b.color} fillOpacity={b.type==='draft'?.14:.09} stroke={b.color} strokeOpacity={.25} ifOverflow="hidden"/>)}
        <Line name={valueLabel} dataKey={valueKey} stroke="#2563eb" dot={false} isAnimationActive={false} connectNulls={false}/>
        {points.length>1 && <Brush dataKey="t" startIndex={startIndex} endIndex={endIndex} onChange={v=>{if(v?.startIndex!=null&&v?.endIndex!=null)setRange({startIndex:v.startIndex,endIndex:v.endIndex});}} tickFormatter={tick} height={26} travellerWidth={10}/>}
      </LineChart>
    </ResponsiveContainer></div>
    <IntervalTracks bands={visible} domain={domain}/>
  </div>;
}

export default function AnnotatedRecordingPlot({preview,valueLabel='Activity',showReset=true}) {
  if(!preview?.full_recording_preview?.length)return null;
  return <div style={{border:'1px solid #e2e8f0',borderRadius:12,padding:12,marginBottom:12}}>
    <strong>Annotated activity recording</strong>
    <p style={{fontSize:12,color:'#64748b'}}>Activity before final quality exclusions. Shading shows annotations, not automatically scored sleep. Hover over the trace or interval tracks for details. The range selector zooms the plot; narrow annotations remain visible in the tracks even between sampled points.</p>
    <NonwearStatus details={preview.nonwear_detection} compact/>
    <RecordingTimeline key={preview.preview_file_key || preview.preview_file_name || preview.summary?.start} plotPoints={preview.full_recording_preview} intervals={preview.support_intervals} valueLabel={valueLabel} showReset={showReset}/>
  </div>;
}
