#!/usr/bin/env python3
"""Add group-level paired inference to ActiLab/GGIR/pyActigraphy batch reports.

Inputs are the files produced by validation.harmonized_batch report.  Does
not reprocess raw recordings, and never calls any vendor-specific algorithms.
"""
from __future__ import annotations
import argparse
import html
import json
from pathlib import Path
import warnings

import numpy as np
import pandas as pd
from scipy import stats


def to_float(value):
    try:
        x = float(value)
        return x if np.isfinite(x) else np.nan
    except (ValueError, TypeError):
        return np.nan


def ci_mean(x, alpha=0.05):
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 2:
        return np.nan, np.nan
    sd = x.std(ddof=1)
    h = float(stats.t.ppf(1 - alpha / 2, n - 1) * sd / np.sqrt(n))
    return float(x.mean() - h), float(x.mean() + h)


def boot_mean_ci(difference, rng, B):
    v=np.asarray(difference,dtype=float)
    if len(v)<3 or B<100:return np.nan,np.nan
    means=v[rng.integers(0,len(v),size=(B,len(v)))].mean(axis=1)
    return tuple(float(x) for x in np.quantile(means,[0.025,0.975]))


def boot_kappa_ci(frame,rng,B):
    if frame.participant_id.nunique()<3 or B<100:return np.nan,np.nan
    counts=[]
    for _,g in frame.groupby('participant_id'):
        a=g.a.astype(bool).to_numpy();b=g.b.astype(bool).to_numpy()
        counts.append([np.count_nonzero(a & b),np.count_nonzero(a & ~b),
                       np.count_nonzero(~a & b),np.count_nonzero(~a & ~b)])
    counts=np.asarray(counts,float)
    sampled=counts[rng.integers(0,len(counts),size=(B,len(counts)))].sum(axis=1)
    total=sampled.sum(axis=1)
    obs=(sampled[:,0]+sampled[:,3])/total
    ap=(sampled[:,0]+sampled[:,1])/total
    bp=(sampled[:,0]+sampled[:,2])/total
    chance=ap*bp+(1-ap)*(1-bp)
    with np.errstate(invalid='ignore',divide='ignore'):
        kappa=(obs-chance)/(1-chance)
    finite=kappa[np.isfinite(kappa)]
    if len(finite)<.8*B:return np.nan,np.nan
    return tuple(float(x) for x in np.quantile(finite,[0.025,0.975]))


def bh_adjust(p_values):
    x = np.asarray(p_values, dtype=float)
    result = np.full(x.shape, np.nan)
    keep = np.flatnonzero(np.isfinite(x))
    if len(keep) == 0:
        return result
    idx = keep[np.argsort(x[keep])]
    r = x[idx]
    n = len(r)
    adj = np.minimum.accumulate((r * n / np.arange(1, n + 1))[::-1])[::-1]
    result[idx] = np.minimum(adj, 1)
    return result


def cohens_kappa(a, b):
    a = pd.Series(a).astype('boolean')
    b = pd.Series(b).astype('boolean')
    mask = a.notna() & b.notna()
    if not mask.any():
        return np.nan
    aa = a[mask].astype(bool).to_numpy(dtype=int)
    bb = b[mask].astype(bool).to_numpy(dtype=int)
    obs = (aa == bb).mean()
    pa, pb = aa.mean(), bb.mean()
    expected = pa*pb + (1-pa)*(1-pb)
    if np.isclose(expected,1):
        return np.nan   # kappa undefined if both classifiers always give same category
    return float((obs-expected)/(1-expected))


def clean_pairwise(path, participant_map=None):
    if not path.exists():
        raise FileNotFoundError(f'Missing {path}. Run the batch CLI report stage first.')
    df = pd.read_csv(path)
    required = {'file','left_tool','right_tool','metric','left_value','right_value'}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f'paired_values.csv missing columns {sorted(missing)}')
    for col in ('left_value','right_value'):
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df.replace([np.inf,-np.inf],np.nan).dropna(subset=['left_value','right_value'])
    df['file'] = df['file'].astype(str)
    keys=['file','left_tool','right_tool','metric']
    if df.duplicated(keys).any():
        raise ValueError('Duplicated matched file/tool/metric rows. Fix the report before inference.')
    if participant_map is None:
        df['participant_id'] = df.file
    else:
        mapdf = pd.read_csv(participant_map,dtype=str)
        if not {'file','participant_id'} <= set(mapdf):
            raise ValueError('Participant map must have file,participant_id columns.')
        mapdf = mapdf[['file','participant_id']]
        if mapdf.file.duplicated().any():
            raise ValueError('Duplicate file in participant map')
        df = df.merge(mapdf,on='file',how='left',validate='many_to_one')
        if df.participant_id.isna().any():
            ex = df.loc[df.participant_id.isna(),'file'].unique()[:5]
            raise ValueError(f'Missing participant_id mapping for files like {list(ex)}')
        # When participant has repeats, form one pair per person, avoiding pseudo-replication.
        df = df.groupby(['participant_id','left_tool','right_tool','metric'],as_index=False).agg(
            left_value=('left_value','mean'),right_value=('right_value','mean'),
            n_recordings=('file','nunique'))
        df['file'] = df['participant_id']
    df['difference'] = df.left_value - df.right_value
    return df


def paired_stats(df, rng, bootstrap):
    rows=[]
    for (left,right,metric),grp in df.groupby(['left_tool','right_tool','metric']):
        n=len(grp)
        x=grp.left_value.to_numpy(float); y=grp.right_value.to_numpy(float)
        d=x-y
        mean=float(d.mean())
        sd=float(d.std(ddof=1)) if n>=2 else np.nan
        lo,hi=ci_mean(d)
        t_stat=float(stats.ttest_rel(x,y).statistic) if n>=2 and sd>0 else np.nan
        t_p=float(stats.ttest_rel(x,y).pvalue) if n>=2 and sd>0 else (0.0 if n>=2 and abs(mean)>0 else np.nan)
        dz=mean/sd if n>=2 and sd>0 else np.nan
        # Small sample Hedges correction for standardized paired difference (dz).
        correction=(1 - 3/(4*(n-1)-1)) if n>=3 else np.nan
        gz=dz*correction if np.isfinite(dz) and np.isfinite(correction) else np.nan
        if n>=2 and np.any(d!=0):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', RuntimeWarning)
                    w_p=float(stats.wilcoxon(d,zero_method='wilcox',alternative='two-sided').pvalue)
            except ValueError:
                w_p=np.nan
        else:w_p=np.nan
        b_lo,b_hi=boot_mean_ci(d,rng,bootstrap)
        rows.append({
            'left_tool':left,'right_tool':right,'metric':metric,'n_independent_units':n,
            'left_mean':float(x.mean()),'left_sd':float(x.std(ddof=1)) if n>=2 else np.nan,
            'right_mean':float(y.mean()),'right_sd':float(y.std(ddof=1)) if n>=2 else np.nan,
            'mean_paired_difference_left_minus_right':mean,'sd_paired_difference':sd,
            'mean_difference_95ci_lower':lo,'mean_difference_95ci_upper':hi,
            'bootstrap_difference_95ci_lower':b_lo,'bootstrap_difference_95ci_upper':b_hi,
            'cohens_dz':dz,'hedges_gz_small_sample':gz,
            'paired_t_statistic':t_stat,'paired_t_pvalue':t_p,'wilcoxon_pvalue':w_p,
            'median_difference':float(np.median(d)),
            'median_absolute_difference':float(np.median(np.abs(d))),
            'percent_actilab_larger':float((d>0).mean()*100) if 'actilab' in left else np.nan,
        })
    output=pd.DataFrame(rows)
    if not output.empty:
        output['paired_t_fdr_bh_qvalue']=bh_adjust(output['paired_t_pvalue'].values)
        output['wilcoxon_fdr_bh_qvalue']=bh_adjust(output['wilcoxon_pvalue'].values)
    return output


def qc_group(root, mapping, rng, bootstrap):
    path=root/'qc_days_long.csv'
    if not path.exists():return pd.DataFrame()
    q=pd.read_csv(path)
    required={'file','engine','date','valid_day'}
    if not required <= set(q):return pd.DataFrame()
    left=q[q.engine=='actilab'][['file','date','valid_day']].rename(columns={'valid_day':'a'})
    right=q[q.engine=='ggir_part2'][['file','date','valid_day']].rename(columns={'valid_day':'b'})
    if left.duplicated(['file','date']).any() or right.duplicated(['file','date']).any():
        raise ValueError('Duplicate file+date in QC results')
    m=left.merge(right,on=['file','date'],validate='one_to_one')
    if m.empty:return pd.DataFrame()
    def boolparse(v):
        s=str(v).strip().lower()
        return True if s in ('true','1','yes') else False if s in ('false','0','no') else pd.NA
    for col in ('a','b'):
        m[col]=m[col].map(boolparse).astype('boolean')
    m=m.dropna(subset=['a','b']).copy()
    if m.empty:return pd.DataFrame()
    if mapping is None:m['participant_id']=m.file.astype(str)
    else:
        m=m.merge(mapping,on='file',how='left',validate='many_to_one')
        if m.participant_id.isna().any():raise ValueError('QC participant map lacks one or more files')
    kappa=cohens_kappa(m.a,m.b)
    pa=m.a.astype(bool).to_numpy();pb=m.b.astype(bool).to_numpy()
    agree=float((pa==pb).mean())
    klo,khi=boot_kappa_ci(m,rng,bootstrap)
    perfile=m.groupby('file')[['a','b']].apply(lambda g: pd.Series({'n_days':len(g),'n_disagreements':int((g.a!=g.b).sum())}))
    dest=root/'group_statistics'
    dest.mkdir(exist_ok=True,parents=True)
    perfile.to_csv(dest/'qc_disagreements_per_recording.csv')
    return pd.DataFrame([{'left_tool':'actilab','right_tool':'ggir_part2','n_files':m.file.nunique(),
        'n_participants':m.participant_id.nunique(),'n_day_pairs':len(m),'agreement_pct':100*agree,
        'cohens_kappa':kappa,'cluster_bootstrap_kappa_ci_lower':klo,'cluster_bootstrap_kappa_ci_upper':khi,
        'both_valid_days':int((pa&pb).sum()),'both_invalid_days':int((~pa&~pb).sum()),
        'actilab_valid_ggir_invalid':int((pa&~pb).sum()),
        'actilab_invalid_ggir_valid':int((~pa&pb).sum())}])


def threeway_stats(root, df, rng):
    results=[]
    for ggir in ('ggir_part2','ggir_part6'):
        for metric in sorted(df.metric.unique()):
            sub=df[df.metric==metric]
            # Each pair must share exact participant id; recover three values via rows.
            r=[]
            for _,v in sub.iterrows():
                if v.left_tool=='actilab' and v.right_tool=='pyactigraphy':
                    r.append((v.participant_id,'actilab',v.left_value));r.append((v.participant_id,'pyactigraphy',v.right_value))
                if v.left_tool=='actilab' and v.right_tool==ggir:
                    r.append((v.participant_id,ggir,v.right_value))
            if not r:continue
            pv=pd.DataFrame(r,columns=['participant_id','engine','value']).drop_duplicates(['participant_id','engine'])
            pivot=pv.pivot(index='participant_id',columns='engine',values='value')
            names=['actilab','pyactigraphy',ggir]
            if not all(name in pivot for name in names):continue
            pivot=pivot[names].dropna()
            n=len(pivot)
            if n<3:continue
            fr=stats.friedmanchisquare(*(pivot[col].to_numpy(float) for col in names))
            results.append({'metric':metric,'ggir_reference':ggir,'n_complete_triplets':n,
                            'friedman_chi_square':float(fr.statistic),'friedman_pvalue':float(fr.pvalue),
                            'actilab_mean':float(pivot.actilab.mean()),
                            'pyactigraphy_mean':float(pivot.pyactigraphy.mean()),
                            'ggir_mean':float(pivot[ggir].mean())})
    result=pd.DataFrame(results)
    if not result.empty:result['friedman_fdr_bh_qvalue']=bh_adjust(result.friedman_pvalue.values)
    return result


def main():
    p=argparse.ArgumentParser(description='Across-recording group inference for ActiLab three-way batch results')
    p.add_argument('--results',type=Path,required=True,help='Batch results folder containing paired_values.csv')
    p.add_argument('--participant-map',type=Path,help='Optional CSV: file,participant_id (required for repeated sessions)')
    p.add_argument('--bootstrap',type=int,default=2000,help='Number of clustered bootstrap replicates (default 2000)')
    p.add_argument('--seed',type=int,default=2026)
    args=p.parse_args()
    root=args.results.expanduser().resolve()
    if args.bootstrap<0: p.error('--bootstrap must be nonnegative')
    rng=np.random.default_rng(args.seed)
    mapping=None
    if args.participant_map:
        mapping=pd.read_csv(args.participant_map,dtype=str)
        if not {'file','participant_id'}<=set(mapping):p.error('Participant map needs file,participant_id columns')
        mapping=mapping[['file','participant_id']]
        if mapping.file.duplicated().any():p.error('Participant map has duplicate file entries')
    pairs=clean_pairwise(root/'paired_values.csv',args.participant_map)
    summaries=paired_stats(pairs,rng,args.bootstrap)
    qc=qc_group(root,mapping,rng,args.bootstrap)
    threeway=threeway_stats(root,pairs,rng)
    rawstats=root/'agreement_statistics.csv'
    if rawstats.exists() and not summaries.empty and args.participant_map is None:
        native=pd.read_csv(rawstats)
        cols=['left_tool','right_tool','metric','mae','rmse','pearson_r','lin_ccc','icc_a1_absolute_agreement','bland_altman_loa_lower','bland_altman_loa_upper']
        use=[c for c in cols if c in native.columns]
        summaries=summaries.merge(native[use],on=['left_tool','right_tool','metric'],how='left',validate='one_to_one')
    out=root/'group_statistics'
    out.mkdir(parents=True,exist_ok=True)
    summaries.to_csv(out/'group_metric_statistics.csv',index=False)
    qc.to_csv(out/'group_qc_agreement.csv',index=False)
    threeway.to_csv(out/'three_way_friedman.csv',index=False)
    meta={'n_recordings':int(pd.read_csv(root/'paired_values.csv').file.nunique()),
          'n_analysis_units':int(pairs.participant_id.nunique()),
          'unit':'participant' if args.participant_map else 'recording (assumed independent)',
          'n_stat_rows':len(summaries),'bootstrap_replicates':args.bootstrap,
          'signed_difference':'left_tool minus right_tool',
          'caveats':['Analysis uses only complete matched values for each tool pair and metric.',
          'Cohen dz is within-pair standardized mean difference, not an agreement measure.',
          'Kappa is for pooled matched days, not for continuous metrics; CI clustered by file or participant.',
          'pyActigraphy inherits ActiLab-cleaned epochs and is not independent raw preprocessing.',
          'GGIR IS/IV and sleep metrics may differ in definition; significance is not interchangeability.',
          'Friedman assesses difference in ranks/distributions, not agreement.',
          'Multiple testing correction computed across all included metric/tool-pair tests.']}
    (out/'analysis_manifest.json').write_text(json.dumps(meta,indent=2)+'\n')
    def table(frame):
        return frame.round(5).to_html(index=False,escape=True,classes='tbl',na_rep='—') if not frame.empty else '<p>No eligible matched data.</p>'
    shown=['left_tool','right_tool','metric','n_independent_units','left_mean','right_mean','mean_paired_difference_left_minus_right','mean_difference_95ci_lower','mean_difference_95ci_upper','cohens_dz','hedges_gz_small_sample','paired_t_pvalue','paired_t_fdr_bh_qvalue','wilcoxon_pvalue','icc_a1_absolute_agreement','lin_ccc']
    headline=summaries[[c for c in shown if c in summaries]].copy() if not summaries.empty else summaries
    markup=f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>ActiLab group validation statistics</title><style>
    body{{max-width:1250px;margin:36px auto;padding:0 20px;font:15px/1.55 system-ui,sans-serif;color:#203047}}h1,h2{{color:#193c5d}}
    .tbl{{border-collapse:collapse;display:block;max-width:100%;overflow:auto;font-size:12px;margin:16px 0 30px}}.tbl th,.tbl td{{border-bottom:1px solid #d8e0ea;padding:7px 9px;text-align:left;white-space:nowrap}}.tbl th{{background:#eff3f8}}.muted{{color:#586b80}}
    </style><body><h1>Group-level three-way validation</h1><p class="muted">{meta['n_recordings']} recordings · {meta['n_analysis_units']} independent analysis units ({html.escape(meta['unit'])})</p>
    <p>Positive paired differences indicate <b>left tool − right tool</b> is positive. Cohen's <i>d</i><sub>z</sub> standardizes paired differences; it does not measure interchangeability.</p>
    <h2>Across-recording metric comparisons</h2>{table(headline)}
    <h2>Day-level QC agreement</h2>{table(qc)}
    <h2>Matched three-way Friedman comparisons</h2>{table(threeway)}
    <p>Friedman tests differences rather than agreement. GGIR Part 2 and Part 6 are separate references. Statistical tests assume independent analysis units; use participant mapping when repeated recordings belong to the same person. Kappa may be undefined when both pipelines assign only one category. With large samples, small nonzero differences can be statistically significant without being clinically meaningful.</p>
    <p>For the complete metrics and all statistics, see <code>group_metric_statistics.csv</code>. This extension does not change or recompute underlying ActiLab, GGIR, or pyActigraphy metrics.</p></body></html>'''
    (out/'group_statistics.html').write_text(markup,encoding='utf-8')
    print(f'Group report: {out/"group_statistics.html"} | metric pairs={len(summaries)} | three-way tests={len(threeway)} | QC days={qc.n_day_pairs.iloc[0] if len(qc) else 0}')

if __name__=='__main__':main()
