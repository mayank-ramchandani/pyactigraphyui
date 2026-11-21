"""Synthetic-data tests for the batch comparison and configuration audit.

These tests do not assert that GGIR, pyActigraphy and ActiLab native raw algorithms
are equivalent. They test report joins, provenance, statistics and failure policy.
"""
from __future__ import annotations
import json
from pathlib import Path
import tempfile
import unittest
import pandas as pd
from validation import harmonized_batch as m


class HarmonizedBatchTests(unittest.TestCase):
    def test_validation_audit_explicitly_disclaims_equivalence(self):
        c=m.cfg_merge(m.DEFAULT,{})
        m.validate_config(c)
        a=m.audit(c)
        self.assertIn('NOT_IDENTICAL',list(a.equivalence))
        self.assertIn('IS/IV input',list(a.parameter))

    def test_isiv_only_binarization_keeps_ra_continuous(self):
        from validation.pyactigraphy_reference import native_metrics
        class FakeRaw:
            def __init__(self):self.seen={}
            def IS(self, **kwargs):self.seen['IS']=kwargs;return 0.45
            def RA(self, **kwargs):self.seen['RA']=kwargs;return 0.75
        x=FakeRaw()
        results=native_metrics(x,['IS','RA'],freq='1h',threshold=40,binarize=True,isiv_only=True)
        self.assertTrue(x.seen['IS']['binarize'])
        self.assertFalse(x.seen['RA']['binarize'])
        self.assertEqual(results['IS']['status'],'available')

    def test_glob_deduplicates_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ['a.bin','b.bin']:(root/name).write_bytes(b'')
            found=m.paths([str(root),str(root/'a.bin')])
            self.assertEqual(len(found),2)

    def test_multi_recording_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for index in range(5):
                name=f'ENABLE_{index:03}.bin'
                folder=root/f'ENABLE_{index:03}_unique'
                act=folder/'actilab'/'processed';py=folder/'pyactigraphy';gg=folder/'ggir'/'output_study'/'results'
                for path in (act,py,gg):path.mkdir(parents=True,exist_ok=True)
                save={'source_file':name,'recording_id':folder.name,'file':f'/input/{name}',
                      'steps':[{'stage':'actilab','status':'completed'},
                               {'stage':'pyactigraphy','status':'completed'},{'stage':'ggir','status':'completed'}]}
                m.save_json(folder/'run_manifest.json',save)
                pd.DataFrame([{'file':name,'success':True,'output_folder':str(act)}]).to_csv(folder/'actilab'/'batch_status.csv',index=False)
                pd.DataFrame([{'source_file':name,'is':.2+index*.08,'iv':.3+index*.10}]).to_csv(act/'aggregated.csv',index=False)
                pd.DataFrame([{'date':f'2026-01-{x:02}','N_valid_hours':24 if x>1 else 8} for x in range(1,5)]).to_csv(act/'qc_daily.csv',index=False)
                pd.DataFrame([{'source_file':name,'IS':.2+index*.08+.015,'IV':.3+index*.10+.012}]).to_csv(py/'pyactigraphy_aggregated.csv',index=False)
                pd.DataFrame([{'source_file':name,'metric':'IS','status':'available'}]).to_csv(py/'pyactigraphy_metric_status.csv',index=False)
                pd.DataFrame([{'filename':name,'IS':.22+index*.082,'IV':.34+index*.11}]).to_csv(gg/'part2_summary.csv',index=False)
                pd.DataFrame([{'filename':name,'IS':.24+index*.083,'IV':.38+index*.11}]).to_csv(gg/'part6_summary.csv',index=False)
                pd.DataFrame([{'calendar_date':f'2026-01-{x:02}','N valid hours':24 if x>1 else 8} for x in range(1,5)]).to_csv(gg/'part2_daysummary.csv',index=False)
            result=m.report(root,m.DEFAULT)
            self.assertEqual(result['recordings'],5)
            stat=pd.read_csv(root/'agreement_statistics.csv')
            metric=stat.query("left_tool == 'actilab' and right_tool == 'pyactigraphy' and metric == 'is'").iloc[0]
            self.assertEqual(metric['numeric_pairs'],5)
            self.assertAlmostEqual(metric['mae'],.015,places=6)
            self.assertGreater(metric['pearson_r'],.99)
            self.assertTrue((root/'validation_report.html').is_file())
            qc=stat.query("metric == 'valid_day'").iloc[0]
            self.assertEqual(qc['cohen_kappa'],1.0)
            audit=pd.read_csv(root/'parameter_equivalence_audit.csv')
            self.assertGreater((audit.equivalence=='NOT_IDENTICAL').sum(),4)


if __name__=='__main__':unittest.main()
