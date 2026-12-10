#!/usr/bin/env python3
"""ActiLab/GGIR/pyActigraphy batch orchestrator and auditable comparison.

This tool synchronizes requested parameters, not mathematically different algorithms.
The pyActigraphy `.bin` pathway consumes independently calculated pyActigraphy
metrics on ActiLab-produced time series: it is NOT a third raw preprocessing engine.

Run: python -m validation.harmonized_batch run --config CONFIG.json --inputs FOLDER --out RESULTS
     python -m validation.harmonized_batch report --out RESULTS
     python -m validation.harmonized_batch check --config CONFIG.json
"""
from __future__ import annotations
import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
import numpy as np
import pandas as pd

from validation.compare_outputs import _numeric, _categorical

DEFAULT = {
    "timezone": "America/Halifax",
    "preprocessing": {
        "activity_metric": "enmo", "epoch_seconds": 30,
        "minimum_valid_hours": 16, "minimum_consecutive_days": 2,
        "sleep_window_coverage": 0.8, "nonwear_approach": "2023",
        "ggir_calibration": True, "nonwear_window_seconds": 3600,
        "nonwear_step_seconds": 900, "day_mode": "calendar_day",
        "imputation": False
    },
    "analysis": {
        "isiv_frequency": "1h", "isiv_binarize": True,
        "activity_threshold_mg": 40, "ggir_light_threshold_mg": 40,
        "pyactigraphy_period": "7D", "max_ggir_part": 6,
        "actilab_sleep_algorithm": "roenneberg", "actilab_rest_method": "roenneberg_aot",
        "ggir_sleep_algorithm": "HDCZA", "light_threshold_lux": 500,
        "metrics": ["average_daily_activity","is","ism","isp","iv","ivm","ivp", "l5","l5p","m10","m10p","ra","rap","pra","par","kra","kar"],
        "sleep_metrics": ["sri","sleep_midpoint","tst","waso","sleep_efficiency"]
    },
    "execution": {"stop_on_error": False, "ggir": True, "resume": True}
}

OUTCOLS = ["recording_id","file","engine","metric","value","source","status","input_provenance","analysis_window"]
PY_MAP = {"is":"IS","ism":"ISm","isp":"ISp","iv":"IV","ivm":"IVm","ivp":"IVp", "l5":"L5","l5p":"L5p","m10":"M10","m10p":"M10p","ra":"RA","rap":"RAp","pra":"pRA","par":"pAR","kra":"kRA","kar":"kAR", "average_daily_activity":"average_daily_activity"}
GGIR_PART2 = {"is":"IS", "iv":"IV"}
GGIR_PART6 = {"is":"IS", "iv":"IV"}


def now(): return datetime.now(timezone.utc).isoformat()
def save_json(path, obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,default=str,allow_nan=False)+"\n",encoding="utf-8")

def cfg_merge(base, update):
    result = json.loads(json.dumps(base))
    for k,v in update.items():
        if isinstance(v, dict) and isinstance(result.get(k),dict): result[k]=cfg_merge(result[k],v)
        else: result[k]=v
    return result

def validate_config(cfg):
    p,a=cfg['preprocessing'],cfg['analysis']
    if p['activity_metric']!='enmo': raise ValueError('Current GGIR-alignment experiment supports ENMO only')
    if int(p['epoch_seconds']) not in (5,10,15,30,60): raise ValueError('epoch_seconds must be 5,10,15,30,60')
    if not (0<float(p['minimum_valid_hours'])<=24): raise ValueError('minimum_valid_hours must be (0,24]')
    if p['nonwear_approach'] not in ('2013','2023'): raise ValueError('GGIR nonwear_approach must be 2013 or 2023')
    if p['nonwear_window_seconds']!=3600 or p['nonwear_step_seconds']!=900:
        raise ValueError('This release only supports 3600/900 non-wear window and step')
    if p['day_mode']!='calendar_day': raise ValueError('Comparison requires calendar_day mode')
    if a['actilab_sleep_algorithm'] not in ('roenneberg','crespo','cole_kripke','sadeh','oakley','scripps'): raise ValueError('Invalid ActiLab sleep algorithm')
    if a['ggir_sleep_algorithm']!='HDCZA': raise ValueError('Current GGIR runner supports only its native HDCZA sleep-window detection')
    if int(a['max_ggir_part']) not in (2,5,6): raise ValueError('max_ggir_part must be 2,5,6')
    if not 0<float(a['activity_threshold_mg'])<1000: raise ValueError('Invalid activity threshold')
    if not 0<float(a['ggir_light_threshold_mg'])<1000: raise ValueError('Invalid GGIR threshold')
    if not a['isiv_frequency']: raise ValueError('isiv_frequency required')
    if not cfg.get('timezone'): raise ValueError('timezone required (use device local timezone)')


def audit(cfg):
    p,a=cfg['preprocessing'],cfg['analysis']
    def row(stage,parameter,actilab,ggir,py,status,explanation):
        return dict(stage=stage,parameter=parameter,actilab=str(actilab),ggir=str(ggir),pyactigraphy=str(py),equivalence=status,notes=explanation)
    rows=[
      row('input','source','original .bin','original .bin','ActiLab converted/cleaned epochs','NOT_IDENTICAL', 'pyActigraphy has no verified native GENEActiv .bin reader; raw stages not independent'),
      row('time','timezone','ActiLab native timestamps',cfg['timezone'],'inherits ActiLab timestamps','NOT_IDENTICAL','The CLI cannot force ActiLab native reader timestamps into the GGIR desiredtz clock; verify timestamps and calendar days'),
      row('raw','filtering','ActiLab native processing','GGIR native signal handling','inherits ActiLab epochs','NOT_IDENTICAL','No verified common native filtering/sampling pipeline'),
      row('raw','calibration','ActiLab raw loader',f"do.cal={p['ggir_calibration']}",'inherits ActiLab epochs','NOT_IDENTICAL','GGIR and ActiLab calibration implementations not validated equivalent'),
      row('activity','ENMO',"ActiLab ENMO",'GGIR ENMO','ActiLab ENMO to BaseRaw','APPROXIMATE','Same units requested (mg); check sensor calibration, filters and sample-to-epoch averaging'),
      row('activity','epoch_seconds',p['epoch_seconds'],p['epoch_seconds'],p['epoch_seconds'],'MATCHED_PARAMETER','Epoch boundaries and resampling may still differ'),
      row('QC','nonwear','ActiLab GGIR-inspired triaxial','GGIR native '+p['nonwear_approach'],'ActiLab QC mask','NOT_IDENTICAL','ActiLab does not implement GGIR full non-wear algorithm'),
      row('QC','valid_day_hours',p['minimum_valid_hours'],p['minimum_valid_hours'],'inherits ActiLab QC','MATCHED_THRESHOLD','Valid-hour definitions and mask differ'),
      row('QC','missing_imputation','no explicit imputation',p['imputation'],'inherits ActiLab QC','APPROXIMATE','Not guaranteed identical due to independently determined non-wear'),
      row('circadian','IS/IV input', f"binarize={a['isiv_binarize']} threshold={a['activity_threshold_mg']}mg", f"GGIR > threshold.lig={a['ggir_light_threshold_mg']}mg", f"binarize={a['isiv_binarize']} threshold={a['activity_threshold_mg']}mg", 'NOT_IDENTICAL','GGIR >=3.1-6 uses its own indicator and missing-data-aware calculation; pyActigraphy differs'),
      row('circadian','IS/IV frequency',a['isiv_frequency'],'GGIR native definition',a['isiv_frequency'],'NOT_IDENTICAL','GGIR deprecated IVIS frequency options since 3.1-6; matching frequency is not supported'),
      row('circadian','Part2 vs Part6','recording scope','part2 full; part6 selected window','recording scope','NOT_IDENTICAL','Part 2 and Part 6 are separate reference definitions'),
      row('sleep','sleep-window detection',a['actilab_rest_method'],a['ggir_sleep_algorithm'],'no native .bin sleep window','NOT_IDENTICAL','GGIR HDCZA and ActiLab Roenneberg/Crespo are different algorithms'),
      row('sleep','sleep scoring',a['actilab_sleep_algorithm'],'GGIR native HASIB','not scored by reference runner','NOT_IDENTICAL','Do not interpret sleep timing/TST/WASO as algorithm-identical'),
      row('circadian','Metric-specific binarization','IS/IV only; L5/M10/RA continuous','GGIR native IS/IV threshold; L5/M5 continuous','IS/IV only; L5/M10/RA continuous','APPROXIMATE','Binarizing RA/L5/M10 would change their definition, so these remain continuous'),
      row('parity','ActiLab GENEActiv metric engine','native pyActigraphy BaseRaw delegate','GGIR separate code','native pyActigraphy BaseRaw on exported ActiLab epochs','SAME_LIBRARY_METHODS','Applies to corrected .bin metric adapters only; input epoch/mask agreement still requires per-recording validation'),
      row('circadian','L5/M10/RA','pyActigraphy methods on ActiLab input','GGIR L5/M5 or MXLX; not M10','same pyActigraphy methods on ActiLab input','NOT_IDENTICAL','Do not pair GGIR M5 with pyActigraphy M10 or assume same L5 definition'),
    ]
    return pd.DataFrame(rows)


def paths(paths, recursive=False):
    candidates=[]
    for item in paths:
        x=Path(item).expanduser()
        if x.is_file(): candidates.append(x)
        elif x.is_dir(): candidates.extend(x.rglob('*.bin') if recursive else x.glob('*.bin'))
        else:
            import glob
            candidates.extend(Path(p) for p in glob.glob(str(x),recursive=recursive))
    found={str(x.resolve()):x.resolve() for x in candidates if x.is_file() and x.suffix.lower()=='.bin'}
    if not found: raise ValueError('No .bin files found. Pass --inputs /folder, a .bin path, or quoted glob.')
    return sorted(found.values())


def run_step(argv, out_dir, stage, cwd, dry=False):
    record={'stage':stage,'command':list(map(str,argv)),'timestamp':now()}
    if dry:
        print('  [DRY RUN] '+shlex.join(map(str,argv)),flush=True)
        record.update(status='dry_run',returncode=None);return record
    out_dir.mkdir(parents=True,exist_ok=True)
    logfile=out_dir/(stage+'.log')
    start=time.monotonic()
    with logfile.open('w',encoding='utf-8') as log:
        try: code=subprocess.run(argv,cwd=str(cwd),stdout=log,stderr=subprocess.STDOUT,check=False).returncode
        except OSError as e: log.write(str(e)); code=127
    record.update(status='completed' if code==0 else 'failed',returncode=code,
                  elapsed_seconds=round(time.monotonic()-start,3),log=str(logfile))
    print(f"  {stage}: {record['status']} ({record['elapsed_seconds']}s), {logfile}",flush=True)
    return record


def _status_folder(path):
    s=path/'batch_status.csv'
    if not s.is_file():return None
    df=pd.read_csv(s)
    if len(df)!=1 or str(df.iloc[0].get('success')).lower() not in ('true','1'): return None
    fold=Path(df.iloc[0]['output_folder'])
    if not fold.is_dir():
        possible=list(path.glob('*.bin_*/aggregated.csv'))
        if len(possible)==1:fold=possible[0].parent
    return fold if (fold/'aggregated.csv').is_file() else None


def _sha256(path):
    sha=hashlib.sha256()
    with open(path,'rb') as f:
        while True:
            data=f.read(4*1024*1024)
            if not data:break
            sha.update(data)
    return sha.hexdigest()


def code_fingerprint(src):
    """Fingerprint analysis code and pyActigraphy version to prevent stale reuse."""
    from importlib.metadata import version, PackageNotFoundError
    root = Path(src)
    files = [
        'backend/geneactiv_bin.py', 'backend/analysis.py',
        'backend/data_quality.py', 'backend/release_exports.py',
        'validation/actilab_cli.py', 'validation/pyactigraphy_reference.py',
        'validation/ggir_harmonized.R', 'validation/harmonized_batch.py',
    ]
    digest = hashlib.sha256()
    for relative in files:
        path = root / relative
        digest.update(relative.encode('utf-8'))
        digest.update(path.read_bytes())
    try:
        py_version = version('pyActigraphy')
    except PackageNotFoundError:
        py_version = 'not_installed'
    digest.update(('pyActigraphy=' + py_version).encode('utf-8'))
    return {'sha256': digest.hexdigest(), 'pyactigraphy_version': py_version}


def execute(recording, folder, src, cfg, dry=False, resume=True, no_ggir=False):
    p,a=cfg['preprocessing'],cfg['analysis']
    fingerprint = code_fingerprint(src)
    folder=Path(folder); steps=[]
    if not dry:
        prior=folder/'run_manifest.json'
        if prior.exists():
            old=json.loads(prior.read_text())
            if old.get('code_fingerprint') != fingerprint:
                raise ValueError(
                    f'Existing {folder} was generated with another code/pyActigraphy version. '
                    'Use a NEW --out directory and rerun the raw files; cached metric '
                    'outputs cannot be reused after correctness fixes.'
                )
            if old.get('configuration')!=cfg or old.get('file')!=str(recording) or old.get('file_bytes')!=recording.stat().st_size:
                raise ValueError(f'Existing results have different configuration or recording: {folder}. Choose a NEW --out directory; refusing to mix versions.')
            if old.get('file_sha256') and old['file_sha256'] != _sha256(recording):
                raise ValueError(f'Input file bytes changed since prior run: {recording}. Choose a NEW --out directory.')
            if not resume:
                raise ValueError(f'Cannot run --no-resume into existing {folder}. Choose a NEW --out directory.')
        folder.mkdir(parents=True,exist_ok=True)
    cli_root=folder/'actilab'; py_root=folder/'pyactigraphy'; gg_root=folder/'ggir'
    user_cfg={"sleep_window_settings":{"estimateWithoutDiary":True,"method":a['actilab_rest_method']}}
    cfg_file=folder/'actilab_config.json'
    if not dry:save_json(cfg_file,user_cfg)
    cmd=[sys.executable,'-m','validation.actilab_cli',str(recording),
         '--out',str(cli_root),'--stage','all','--activity','enmo',
         '--epoch',str(p['epoch_seconds']),'--min-valid-hours',str(p['minimum_valid_hours']),
         '--min-consecutive-days',str(p['minimum_consecutive_days']),
         '--min-sleep-coverage',str(p['sleep_window_coverage']),
         '--sleep-algorithm',a['actilab_sleep_algorithm'],
         '--metric-freq',a['isiv_frequency'],'--activity-threshold',str(a['activity_threshold_mg']),
         '--period',a['pyactigraphy_period'], '--metrics',','.join(a['metrics']),
         '--sleep-metrics',','.join(a['sleep_metrics']),
         '--light-threshold',str(a['light_threshold_lux']),
         '--day-mode',p['day_mode'], '--config',str(cfg_file),'--fail-fast']
    if a['isiv_binarize']:cmd.extend(['--binarize','--binarize-isiv-only'])
    if resume and not dry and _status_folder(cli_root):
        steps.append({'stage':'actilab','status':'reused'})
    else:steps.append(run_step(cmd,folder,'actilab',src,dry=dry))
    cli_folder=_status_folder(cli_root) if not dry else Path('<actilab-recording-folder>')
    if cli_folder is not None:
        py_cmd=[sys.executable,'-m','validation.pyactigraphy_reference',
                '--epochs',str(cli_folder/'cleaned_epochs.csv'),'--source-name',recording.name,
                '--metrics',','.join(dict.fromkeys(PY_MAP[m] for m in a['metrics'] if m in PY_MAP)),
                '--freq',a['isiv_frequency'],'--threshold',str(a['activity_threshold_mg']),
                '--period',a['pyactigraphy_period'],'--out',str(py_root)]
        if a['isiv_binarize']:py_cmd.extend(['--binarize','--binarize-isiv-only'])
        if resume and not dry and (py_root/'pyactigraphy_metric_status.csv').exists() and (py_root/'pyactigraphy_aggregated.csv').exists():
            steps.append({'stage':'pyactigraphy','status':'reused'})
        else:steps.append(run_step(py_cmd,folder,'pyactigraphy',src,dry=dry))
    else:steps.append({'stage':'pyactigraphy','status':'skipped','reason':'ActiLab cleaned epochs unavailable'})
    if no_ggir or not cfg['execution']['ggir']:
        steps.append({'stage':'ggir','status':'skipped','reason':'disabled'})
    else:
        r_script=Path(__file__).with_name('ggir_harmonized.R')
        r_cmd=['Rscript',str(r_script),str(recording),str(gg_root),cfg['timezone'],
               str(p['epoch_seconds']),p['nonwear_approach'],str(p['minimum_valid_hours']),
               str(p['ggir_calibration']).lower(),str(a['ggir_light_threshold_mg']),
               str(a['max_ggir_part'])]
        if resume and not dry and list(gg_root.rglob('part2_summary.csv')) and (a['max_ggir_part']<6 or list(gg_root.rglob('part6_summary.csv'))):
            steps.append({'stage':'ggir','status':'reused'})
        else:steps.append(run_step(r_cmd,folder,'ggir',src,dry=dry))
    if not dry:
        manifest={'source_file':recording.name,'recording_id':folder.name,'file':str(recording), 'file_sha256':_sha256(recording),
                  'file_bytes':recording.stat().st_size,'timestamp':now(),'steps':steps,
                  'configuration':cfg, 'code_fingerprint':fingerprint,
                  'methodology':'Native GGIR and ActiLab; pyActigraphy metrics on ActiLab epochs (NOT independent raw BIN preprocessing)'}
        save_json(folder/'run_manifest.json',manifest)
    return steps


def _read_unique(path):
    if path is None:return None
    df=pd.read_csv(path,low_memory=False)
    return df if not df.empty else None


def unique_match(folder,basename):
    paths=list(Path(folder).rglob(basename)) if Path(folder).is_dir() else []
    return paths[0] if len(paths)==1 else None


def _value(v):
    n=pd.to_numeric(v,errors='coerce')
    try:return float(n) if np.isfinite(n) else None
    except (TypeError,ValueError):return None


def _add_metric(rows,rec,eng,metric,val,source,window,provenance,status='available'):
    rows.append({'recording_id':rec,'file':rec,'engine':eng,'metric':metric,'value':_value(val),
                 'source':source,'status':status if _value(val) is not None else 'not_available',
                 'analysis_window':window,'input_provenance':provenance})


def collect_one(folder):
    folder=Path(folder);manifest_file=folder/'run_manifest.json'
    if not manifest_file.exists():return [],[],[]
    man=json.loads(manifest_file.read_text());rec=man.get('recording_id',man.get('source_file',folder.name))
    rows=[];qc=[];issues=[]
    cli=_status_folder(folder/'actilab')
    if cli is not None:
        agg=_read_unique(cli/'aggregated.csv')
        if agg is not None and len(agg)==1:
            for metric in ['is','ism','iv','ivm','l5','m10','ra','kra','kar','sri','tst','waso','sleep_efficiency']:
                if metric in agg.columns:
                    _add_metric(rows,rec,'actilab',metric,agg.iloc[0][metric],'aggregated.csv','recording','ActiLab native')
        qc_csv=_read_unique(cli/'qc_daily.csv')
        if qc_csv is not None:
            for _,r in qc_csv.iterrows():
                qc.append({'file':rec,'engine':'actilab','date':r.get('date',r.get('window_start')),
                           'valid_hours':_value(r.get('N_valid_hours',r.get('analyzable_hours',r.get('valid_hours',r.get('wear_hours'))))),
                           'valid_day':r.get('is_valid',r.get('valid',r.get('valid_day')))})
    ref=_read_unique(folder/'pyactigraphy'/'pyactigraphy_aggregated.csv')
    if ref is not None and len(ref)==1:
        for metric,col in PY_MAP.items():
            if col in ref.columns:
                _add_metric(rows,rec,'pyactigraphy',metric,ref.iloc[0][col],'pyactigraphy_aggregated.csv','recording',
                            'ActiLab epochs; pyActigraphy native method')
    for tag,basemap in [('ggir_part2',GGIR_PART2),('ggir_part6',GGIR_PART6)]:
        path=unique_match(folder/'ggir',('part2_summary.csv' if tag=='ggir_part2' else 'part6_summary.csv'))
        df=_read_unique(path)
        if df is not None and len(df)==1:
            for metric,col in basemap.items():
                if col in df.columns:
                    _add_metric(rows,rec,tag,metric,df.iloc[0][col],path.name,'full recording' if tag.endswith('2') else 'part6Window','GGIR native raw BIN')
    days_path=unique_match(folder/'ggir','part2_daysummary.csv')
    days=_read_unique(days_path)
    if days is not None:
        date_col=next((x for x in ('calendar_date','date','Date') if x in days),None)
        hours_col=next((x for x in ('N valid hours','N_valid_hours','N.valid.hours') if x in days),None)
        if date_col and hours_col:
            for _,r in days.iterrows():
                qc.append({'file':rec,'engine':'ggir_part2','date':r[date_col],
                           'valid_hours':_value(r[hours_col]),'valid_day':None})
    statuses=_read_unique(folder/'pyactigraphy'/'pyactigraphy_metric_status.csv')
    if statuses is not None:
        for _,r in statuses.iterrows():
            if r.get('status')!='available':issues.append({'file':rec,'engine':'pyactigraphy','metric':r.get('metric'),'message':r.get('reason')})
    for stage in man.get('steps',[]):
        if stage.get('status') not in ('completed','reused','existing'):
            issues.append({'file':rec,'engine':stage.get('stage'),'metric':'stage','message':str(stage)})
    return rows,qc,issues


def inventory_native_metrics(root):
    """Preserve all native numeric columns, even where no justified common mapping exists."""
    rows=[]
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir() and (p/'run_manifest.json').exists()):
        manifest=json.loads((folder/'run_manifest.json').read_text())
        rec=manifest.get('recording_id',manifest.get('source_file',folder.name))
        sources=[]
        cli=_status_folder(folder/'actilab')
        if cli is not None: sources += [('actilab',cli/'aggregated.csv')]
        ref=folder/'pyactigraphy'/'pyactigraphy_aggregated.csv'
        if ref.exists():sources.append(('pyactigraphy',ref))
        for native_file in ('part2_summary.csv','part6_summary.csv','part4_summary_sleep_cleaned.csv','data_quality_report.csv'):
            file=unique_match(folder/'ggir',native_file)
            if file is not None:sources.append(('ggir_'+native_file.replace('.csv',''),file))
        for file in sorted((folder/'ggir').rglob('part5_personsummary*.csv')):
            sources.append(('ggir_part5_personsummary',file))
        for engine,path in sources:
            try:
                frame=pd.read_csv(path,low_memory=False)
                if len(frame)!=1:continue
                entry=frame.iloc[0]
                for metric,value in entry.items():
                    numeric=_value(value)
                    if numeric is not None:
                        rows.append({'file':rec,'engine':engine,'native_column':metric,'value':numeric,
                                     'source':str(path.relative_to(folder))})
            except Exception as err:
                rows.append({'file':rec,'engine':engine,'native_column':'READ_ERROR','value':None,
                             'source':str(err)})
    return pd.DataFrame(rows,columns=['file','engine','native_column','value','source'])


def _qc_normalize(qc,config):
    q=qc.copy()
    if q.empty:return q
    q['date']=pd.to_datetime(q['date'],errors='coerce').dt.strftime('%Y-%m-%d')
    q['valid_hours']=pd.to_numeric(q['valid_hours'],errors='coerce')
    q['valid_day']=q['valid_hours'].ge(config['preprocessing']['minimum_valid_hours']).where(q['valid_hours'].notna(),pd.NA)
    q=q.dropna(subset=['date']).copy()
    q=q.drop_duplicates(['file','engine','date'],keep=False)
    return q


def stats(table,qc):
    stats_rows=[];matched_rows=[]
    for (eng_a,eng_b) in [('actilab','pyactigraphy'),('actilab','ggir_part2'),('actilab','ggir_part6'),
                          ('pyactigraphy','ggir_part2'),('pyactigraphy','ggir_part6'),('ggir_part2','ggir_part6')]:
        for metric in sorted(table.metric.dropna().unique()) if not table.empty else []:
            a=table[(table.engine==eng_a)&(table.metric==metric)][['file','value']].rename(columns={'value':'a'})
            b=table[(table.engine==eng_b)&(table.metric==metric)][['file','value']].rename(columns={'value':'b'})
            if a.empty or b.empty:continue
            if a.file.duplicated().any() or b.file.duplicated().any():
                raise ValueError(f'Duplicate recording identifiers: {metric} {eng_a} {eng_b}')
            merged=a.merge(b,on='file',how='inner',validate='one_to_one')
            if merged.empty:continue
            cont=_numeric(merged.a,merged.b)
            record={'left_tool':eng_a,'right_tool':eng_b,'metric':metric,
                    'scope':'across_recordings','n_files':len(merged),**cont}
            stats_rows.append(record)
            for _,r in merged.iterrows():matched_rows.append({'file':r.file,'left_tool':eng_a,'right_tool':eng_b,'metric':metric,
                                                               'left_value':r.a,'right_value':r.b,'difference_left_minus_right':r.a-r.b})
    if not qc.empty:
        for left,right in [('actilab','ggir_part2')]:
            a=qc[qc.engine==left][['file','date','valid_day','valid_hours']].rename(columns={'valid_day':'a','valid_hours':'hours_a'})
            b=qc[qc.engine==right][['file','date','valid_day','valid_hours']].rename(columns={'valid_day':'b','valid_hours':'hours_b'})
            merged=a.merge(b,on=['file','date'],validate='one_to_one')
            if len(merged):
                k=_categorical(merged.a,merged.b,positive='True')
                stats_rows.append({'left_tool':left,'right_tool':right,'metric':'valid_day','scope':'across_days_clustered_by_file',
                                   'n_files':merged.file.nunique(),'n_day_pairs':len(merged),**k})
                v=_numeric(merged.hours_a,merged.hours_b)
                stats_rows.append({'left_tool':left,'right_tool':right,'metric':'valid_hours','scope':'across_days_clustered_by_file',
                                   'n_files':merged.file.nunique(),'n_day_pairs':len(merged),**v})
    return pd.DataFrame(stats_rows),pd.DataFrame(matched_rows)


PARITY_METRICS = ('is', 'iv', 'ism', 'ivm', 'l5', 'm10', 'ra', 'kra', 'kar')


def pyactigraphy_parity(matched, atol=2e-6):
    """Per-recording same-epoch parity gate (not an independent raw comparison)."""
    columns = ['file','metric','actilab','pyactigraphy','absolute_difference','tolerance','match']
    if matched.empty:
        return pd.DataFrame(columns=columns)
    pairs = matched[
        (matched['left_tool']=='actilab') &
        (matched['right_tool']=='pyactigraphy') &
        (matched['metric'].isin(PARITY_METRICS))
    ].copy()
    if pairs.empty:
        return pd.DataFrame(columns=columns)
    pairs['absolute_difference'] = (pairs['left_value']-pairs['right_value']).abs()
    pairs['tolerance'] = atol
    pairs['match'] = pairs['absolute_difference'] <= atol
    return pairs.rename(columns={'left_value':'actilab',
                                 'right_value':'pyactigraphy'})[
        ['file','metric','actilab','pyactigraphy','absolute_difference','tolerance','match']
    ].sort_values(['file','metric']).reset_index(drop=True)


def report(out,cfg):
    root=Path(out); root.mkdir(parents=True,exist_ok=True)
    roots=sorted(p for p in root.iterdir() if p.is_dir() and (p/'run_manifest.json').exists())
    rows=[];qc=[];issues=[]
    for folder in roots:
        a,b,c=collect_one(folder);rows+=a;qc+=b;issues+=c
    data=pd.DataFrame(rows,columns=OUTCOLS)
    inventory_native_metrics(root).to_csv(root/'all_native_numeric_metrics.csv',index=False)
    if not data.empty and data.duplicated(['file','engine','metric']).any():raise ValueError('Duplicate file/metric results')
    qc_frame=_qc_normalize(pd.DataFrame(qc,columns=['file','engine','date','valid_hours','valid_day']),cfg)
    full_stats,matched=stats(data,qc_frame)
    same_epoch_parity = pyactigraphy_parity(matched)
    same_epoch_parity.to_csv(root/'actilab_vs_pyactigraphy_parity.csv', index=False)
    for df,name in [(data,'metrics_long.csv'),(qc_frame,'qc_days_long.csv'),(full_stats,'agreement_statistics.csv'),
                    (matched,'paired_values.csv'),(audit(cfg),'parameter_equivalence_audit.csv'),
                    (pd.DataFrame(issues,columns=['file','engine','metric','message']),'unavailable_metrics_and_errors.csv')]:
        df.to_csv(root/name,index=False)
    data_pivot=data.pivot_table(index=['file','metric'],columns='engine',values='value',aggfunc='first') if not data.empty else pd.DataFrame()
    if not data_pivot.empty:
        data_pivot.reset_index().to_csv(root/'three_way_metrics_wide.csv',index=False)
    else:pd.DataFrame(columns=['file','metric']).to_csv(root/'three_way_metrics_wide.csv',index=False)
    # A single file can yield differences, not cross-recording agreement estimates.
    n=data.file.nunique() if not data.empty else 0
    stages=[]
    for folder in roots:
        try:
            m=json.loads((folder/'run_manifest.json').read_text())
            for st in m.get('steps',[]):
                stages.append({'file':m.get('recording_id',m.get('source_file',folder.name)),'stage':st.get('stage'),'status':st.get('status'),'log':st.get('log','')})
        except Exception:continue
    pd.DataFrame(stages,columns=['file','stage','status','log']).to_csv(root/'pipeline_status.csv',index=False)
    isiv=(data[data.metric.isin(['is','iv'])].pivot_table(index=['file','metric'],columns='engine',values='value',aggfunc='first').reset_index()
          if not data.empty and data.metric.isin(['is','iv']).any() else pd.DataFrame())
    if not isiv.empty:
        for left,right in [('actilab','pyactigraphy'),('actilab','ggir_part2'),('actilab','ggir_part6'),('pyactigraphy','ggir_part2')]:
            if left in isiv and right in isiv:
                isiv[f'difference_{left}_minus_{right}']=isiv[left]-isiv[right]
        isiv['definition_warning']='Native GGIR >=3.1-6 thresholded missingness-aware IS/IV not identical to pyActigraphy'
        isiv.to_csv(root/'is_iv_diagnostics.csv',index=False)
    else:pd.DataFrame(columns=['file','metric']).to_csv(root/'is_iv_diagnostics.csv',index=False)
    def html_table(frame,max_rows=60):
        return frame.head(max_rows).to_html(index=False,escape=True,classes='data') if len(frame) else '<p>No results available.</p>'
    stat_display=full_stats.copy()
    columns=['left_tool','right_tool','metric','n_files','n_day_pairs','numeric_pairs','bias','mae','rmse','pearson_r','lin_ccc','icc_a1_absolute_agreement','bland_altman_loa_lower','bland_altman_loa_upper','cohen_kappa','percent_agreement']
    stat_display=stat_display[[col for col in columns if col in stat_display]] if len(stat_display) else stat_display
    if not stat_display.empty:
        for col in stat_display.select_dtypes(include='number').columns:
            stat_display[col]=stat_display[col].round(4)
    plot_files=[]
    # Optional per-metric Bland-Altman plots. Each dot is one independent file;
    # do not pool thousands of autocorrelated epochs as independent samples.
    if len(matched):
        try:
            import matplotlib
            matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            plot_root=root/'plots';plot_root.mkdir(exist_ok=True)
            for (left,right,metric),group in matched.groupby(['left_tool','right_tool','metric']):
                if metric not in ('is','iv') or len(group)<3:continue
                av=pd.to_numeric(group.left_value,errors='coerce')
                bv=pd.to_numeric(group.right_value,errors='coerce')
                good=av.notna()&bv.notna();av=av[good];bv=bv[good]
                if len(av)<3:continue
                xs=(av+bv)/2;diff=av-bv
                fig,ax=plt.subplots(figsize=(6.5,4))
                ax.scatter(xs,diff,alpha=.8)
                mean=diff.mean();sd=diff.std(ddof=1)
                ax.axhline(mean,linestyle='-',label='Mean difference')
                ax.axhline(mean+1.96*sd,linestyle='--',label='Limits of agreement')
                ax.axhline(mean-1.96*sd,linestyle='--')
                ax.set(xlabel=f'Mean of {left} and {right}',ylabel=f'{left} minus {right}',title=f'{metric.upper()}: {left} vs {right} (n={len(av)})')
                ax.legend(loc='best',fontsize=8)
                fig.tight_layout()
                file=plot_root/f'{metric}_{left}_vs_{right}_bland_altman.png'
                fig.savefig(file,dpi=150);plt.close(fig)
                plot_files.append(str(file.relative_to(root)))
        except ImportError:pass
    errs=pd.DataFrame(issues)
    if errs.empty:errs=pd.DataFrame(columns=['file','engine','metric','message'])
    body='''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>ActiLab Three-Way Validation</title><style>
    body{font-family:system-ui,-apple-system,sans-serif;margin:42px auto;max-width:1180px;padding:0 20px;color:#223044;line-height:1.55}
    h1,h2{color:#102f51} .data{border-collapse:collapse;font-size:13px;display:block;overflow-x:auto;margin:12px 0 32px;width:100%}
    .data td,.data th{padding:8px 10px;border-bottom:1px solid #dce4ee;text-align:left;white-space:nowrap}
    .data th{background:#eef3f8} .info{border-left:4px solid #c38c31;padding:12px 18px;background:#fdf8eb;margin:15px 0}
    code{background:#eaf0f7;padding:2px 4px} p{max-width:95ch} .meta{color:#52657a}</style></head><body>'''
    body+=f"<h1>Three-way actigraphy comparison</h1><p class='meta'>Generated {html.escape(now())} · {n} distinct recording(s) · {len(roots)} result folder(s)</p>"
    body+="<div class='info'><b>Methodology:</b> The three sources are not independent raw-data pipelines: pyActigraphy uses ActiLab-cleaned epochs. GGIR 3.1-6+ uses thresholded IS/IV and its own missing-data rules; ActiLab and pyActigraphy methods may differ. Sleep scoring and non-wear are not identical. These tables quantify differences, not scientific equivalence.</div>"
    if n<3:body+="<p><strong>Limited sample:</strong> Cross-recording ICC, correlation and Bland–Altman limits of agreement are generally not interpretable with fewer than three independent recordings. Missing values indicate calculations not supported by the data.</p>"
    body+='<h2>IS and IV — all available sources</h2>'+html_table(isiv,100)
    body+='<h2>ActiLab versus pyActigraphy: identical-input metric gate</h2>'
    if len(same_epoch_parity):
        nfail = int((~same_epoch_parity['match']).sum())
        body+=f'<p>Compared {len(same_epoch_parity)} matched same-epoch metric pairs; <strong>{nfail} outside 2×10⁻⁶ tolerance</strong>. Check <code>actilab_vs_pyactigraphy_parity.csv</code>. Missing metrics are listed separately.</p>'
        body+=html_table(same_epoch_parity[~same_epoch_parity['match']],30)
    else:
        body+='<p>No comparable native pyActigraphy metric pairs were available.</p>'
    body+='<h2>Paired statistical analysis</h2>'+html_table(stat_display,120)
    if plot_files:
        body+='<h2>Bland–Altman visual diagnostics</h2>'
        for plot in plot_files:
            body+=f'<img style="max-width:650px;width:100%;height:auto;display:block;margin:20px 0" src="{html.escape(plot)}" alt="Bland–Altman plot">'
    body+='<h2>Setting equivalence audit</h2>'+html_table(audit(cfg),40)
    body+='<h2>Pipeline completion</h2>'+html_table(pd.DataFrame(stages,columns=['file','stage','status','log']),100)
    body+='<h2>Missing metrics and execution problems</h2>'+html_table(errs,80)
    body+='<p><small>Cross-recording statistics assume independent recordings. If repeated sessions belong to the same participant, use subject-clustered inference. Full results and audit are saved as CSV. See README.</small></p></body></html>'
    (root/'validation_report.html').write_text(body,encoding='utf-8')
    save_json(root/'report_manifest.json',{'generated':now(),'n_recordings':n,'recording_folders':len(roots),
                                           'configuration':cfg,'metric_rows':len(data),'statistics_rows':len(full_stats),'plots':plot_files,'parity_pairs':len(same_epoch_parity), 'parity_mismatches':int((~same_epoch_parity['match']).sum()) if len(same_epoch_parity) else None,
                                           'known_limitations':['Py reference is not raw-independent','IS/IV definitions differ in GGIR>=3.1-6','Part2 and Part6 use different windows','Nonwear and sleep are not identical']})
    print(f'Validation report: {root/"validation_report.html"} | recordings={n} | metrics={len(data)} | statistics={len(full_stats)}')
    return {'recordings':n,'metrics':len(data),'statistics':len(full_stats)}


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='command',required=True)
    for name in ('check','run','report'):
        p=sub.add_parser(name)
        p.add_argument('--config',type=Path,required=True)
        if name in ('check','run'):p.add_argument('--require-identical',action='store_true',help='Refuse to run if any required native algorithm cannot match')
        if name!='check':p.add_argument('--out',type=Path,required=True)
        if name=='run':
            p.add_argument('--inputs',nargs='+',required=True,help='GENEActiv .bin file(s), folders or quoted globs')
            p.add_argument('--recursive',action='store_true')
            p.add_argument('--src-dir',type=Path,help='ActiLab src folder (default: package parent)')
            p.add_argument('--dry-run',action='store_true')
            p.add_argument('--no-ggir',action='store_true',help='Skip GGIR during command tests')
            p.add_argument('--no-resume',action='store_true')
    args=ap.parse_args(argv)
    cfg=cfg_merge(DEFAULT,json.loads(args.config.expanduser().read_text()))
    validate_config(cfg)
    if getattr(args,'require_identical',False) and (audit(cfg).equivalence=='NOT_IDENTICAL').any():
        ap.error('Exact native algorithm equivalence is unavailable; see check audit, omit --require-identical for audited comparisons')
    if args.command=='check':
        print(audit(cfg).to_string(index=False));return 0
    root=args.out.expanduser().resolve()
    if args.command=='report':report(root,cfg);return 0
    src=(args.src_dir or Path(__file__).resolve().parent.parent).expanduser().resolve()
    if not (src/'validation/actilab_cli.py').is_file():ap.error('Invalid --src-dir: must contain validation/actilab_cli.py')
    files=paths(args.inputs,args.recursive)
    if not args.dry_run:
        root.mkdir(parents=True,exist_ok=True)
        save_json(root/'resolved_configuration.json',cfg)
    print(f'Inputs: {len(files)}. Output: {root}; dry run: {args.dry_run}',flush=True)
    for number,file in enumerate(files,1):
        # Prefix with name; path hash avoids silently merging unrelated recordings with same name.
        digest=hashlib.sha256(str(file).encode()).hexdigest()[:10]
        dest=root/(file.stem[:80]+'_'+digest)
        print(f'[{number}/{len(files)}] {file.name}',flush=True)
        steps=execute(file,dest,src,cfg,dry=args.dry_run,resume=cfg['execution']['resume'] and not args.no_resume,no_ggir=args.no_ggir)
        if cfg['execution']['stop_on_error'] and any(x['status']=='failed' for x in steps):break
    if args.dry_run:print('Dry-run complete; no metrics calculated.');return 0
    results=report(root,cfg)
    failed=False
    status_file=root/'pipeline_status.csv'
    if status_file.exists():
        statuses=pd.read_csv(status_file)
        failed=bool(statuses.status.eq('failed').any()) if 'status' in statuses else True
    return 2 if not results['recordings'] else (1 if failed else 0)

if __name__=='__main__':raise SystemExit(main())
