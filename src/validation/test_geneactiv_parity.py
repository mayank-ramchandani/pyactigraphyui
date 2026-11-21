"""Metric regression tests for the GENEActiv-to-pyActigraphy delegate.

Unit-level tests always run; exact comparison against installed pyActigraphy
1.2.2 runs on an environment that actually has pyActigraphy available.
"""
from __future__ import annotations
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
import pandas as pd

from backend.geneactiv_bin import GeneActivRaw, SimpleLightRecording
from validation.actilab_cli import build_metric_requests



def _real_pyactigraphy_available():
    try:
        spec = importlib.util.find_spec('pyActigraphy')
        return spec is not None and bool(spec.origin)
    except (ValueError, ImportError):
        return False

class SpyBaseRaw:
    calls = []
    created = []

    def __init__(self, **kwargs):
        SpyBaseRaw.created.append(self)
        self.initial = kwargs
        self.mask = None
        self.mask_inactivity = False
        self.exclude_if_mask = False

    def __getattr__(self, name):
        def method(*args, **kwargs):
            SpyBaseRaw.calls.append((name, args, kwargs))
            return 0.42
        return method


class MetricAdapterUnitTests(unittest.TestCase):
    def test_native_wrapper_and_parameter_forwarding(self):
        fake_pkg=types.ModuleType('pyActigraphy')
        fake_io=types.ModuleType('pyActigraphy.io')
        fake_io.BaseRaw=SpyBaseRaw
        fake_pkg.io=fake_io
        SpyBaseRaw.calls.clear();SpyBaseRaw.created.clear()
        idx=pd.date_range('2026-01-01',periods=480,freq='30s')
        data=pd.Series(np.arange(len(idx),dtype=float),index=idx)
        data.iloc[30:37]=np.nan
        rec=GeneActivRaw(data=data,light=SimpleLightRecording({}))
        with patch.dict(sys.modules,{'pyActigraphy':fake_pkg,'pyActigraphy.io':fake_io}):
            self.assertEqual(rec.IS(freq='30min',binarize=True,threshold=40),.42)
            self.assertEqual(rec.ISm(freqs=['1min','10min'],binarize=False),.42)
            self.assertEqual(rec.kRA(threshold=40,frac=.25,it=2,logit=True,freq='2min'),.42)
            self.assertEqual(rec.kAR(threshold=40,start='AonT',offset='30min'),.42)
            self.assertEqual(rec.L5(binarize=False),.42)
            self.assertEqual(rec.RA(binarize=False),.42)
            self.assertEqual(rec.CK(),.42)
        self.assertEqual(SpyBaseRaw.calls[0],('IS',(),{'freq':'30min','binarize':True,'threshold':40}))
        self.assertEqual(SpyBaseRaw.calls[1][2]['freqs'],['1min','10min'])
        self.assertEqual(SpyBaseRaw.calls[2][2]['frac'],.25)
        self.assertEqual(SpyBaseRaw.calls[3][2]['offset'],'30min')
        self.assertTrue(SpyBaseRaw.created[0].mask_inactivity)
        self.assertTrue(SpyBaseRaw.created[0].exclude_if_mask)
        self.assertEqual(int((SpyBaseRaw.created[0].mask==0).sum()),7)
        self.assertEqual(SpyBaseRaw.created[0].initial['frequency'],pd.Timedelta('30s'))

    def test_cli_uses_same_transition_parameters_as_reference(self):
        args=SimpleNamespace(binarize=True,binarize_isiv_only=True,activity_threshold=40,
                             metric_freq='1min',period='7D')
        by_id={entry['id']:entry['params'] for entry in build_metric_requests(
            ['is','ism','kra','kar','pra','par','isp','l5p','average_daily_activity','ra'],args)}
        self.assertEqual(by_id['kra']['period'],None)
        self.assertEqual(by_id['kar']['period'],None)
        self.assertEqual(by_id['pra']['period'],None)
        self.assertEqual(by_id['isp']['period'],'7D')
        self.assertEqual(by_id['average_daily_activity']['freq'],'5min')
        self.assertTrue(by_id['is']['binarize'])
        self.assertTrue(by_id['ism']['binarize'])
        self.assertFalse(by_id['ra']['binarize'])
        self.assertFalse(by_id['kra']['binarize'])

    def test_per_period_metric_names_and_parity_threshold(self):
        from backend.analysis import compute_metric
        from validation.harmonized_batch import pyactigraphy_parity
        class FakeRaw:
            _ui_longest_consecutive_valid_days=4
            _ui_min_valid_days_for_rhythm=2
            def L5p(self, **kwargs): return [0.1,0.2]
            def M10p(self, **kwargs): return [0.3,0.4]
        raw=FakeRaw()
        self.assertEqual(compute_metric(raw,'l5p',{'period':'2D','binarize':False}),[0.1,0.2])
        self.assertEqual(compute_metric(raw,'m10p',{'period':'2D','binarize':False}),[0.3,0.4])
        pair=pd.DataFrame([
            {'file':'a','metric':'ism','left_tool':'actilab','right_tool':'pyactigraphy','left_value':0.2,'right_value':0.2000004},
            {'file':'b','metric':'kra','left_tool':'actilab','right_tool':'pyactigraphy','left_value':0.05,'right_value':0.1},
        ])
        audit=pyactigraphy_parity(pair)
        self.assertEqual(list(audit['match']),[True,False])

    def test_refuses_off_grid_epochs(self):
        fake_pkg=types.ModuleType('pyActigraphy')
        fake_io=types.ModuleType('pyActigraphy.io');fake_io.BaseRaw=SpyBaseRaw
        fake_pkg.io=fake_io
        idx=pd.DatetimeIndex(['2026-01-01 00:00:00','2026-01-01 00:00:30',
                              '2026-01-01 00:01:07','2026-01-01 00:01:30'])
        rec=GeneActivRaw(data=pd.Series([1.,2.,3.,4.],index=idx),light=SimpleLightRecording({}))
        with patch.dict(sys.modules,{'pyActigraphy':fake_pkg,'pyActigraphy.io':fake_io}):
            with self.assertRaisesRegex(ValueError,'off-grid'):
                rec.IS()


@unittest.skipUnless(_real_pyactigraphy_available(),
                     'Install pyActigraphy==1.2.2 to execute actual parity checks')
class RealPyActigraphyParity(unittest.TestCase):
    def test_real_metrics_on_identical_masked_epochs(self):
        from pyActigraphy.io import BaseRaw
        from validation.pyactigraphy_reference import load_common_epochs
        rng=np.random.default_rng(17)
        index=pd.date_range('2026-01-01 00:00:00',periods=7*24*60,freq='1min')
        minute=np.arange(len(index))
        # Synthetic daily modulation plus variable rest/active bouts.
        activity=np.maximum(0.,70+65*np.sin(minute*2*np.pi/1440)+rng.normal(0,30,len(index)))
        values=pd.Series(activity,index=index,name='Activity')
        values.iloc[135:160]=np.nan
        values.iloc[3500:3575]=np.nan
        raw=GeneActivRaw(data=values,light=SimpleLightRecording({}))
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'cleaned_epochs.csv'
            pd.DataFrame({'timestamp':index,'activity_after_qc':values.to_numpy()}).to_csv(path,index=False)
            reference=load_common_epochs(path,'test')
            methods=[
                ('IS',{'freq':'1h','binarize':True,'threshold':40}),
                ('IS',{'freq':'1min','binarize':False,'threshold':40}),
                ('IV',{'freq':'1min','binarize':True,'threshold':40}),
                ('ISm',{'binarize':True,'threshold':40}),
                ('IVm',{'binarize':False,'threshold':40}),
                ('L5',{'binarize':False,'threshold':40}),
                ('M10',{'binarize':False,'threshold':40}),
                ('RA',{'binarize':False,'threshold':40}),
                ('kRA',{'threshold':40,'freq':'1min','frac':.3,'it':0}),
                ('kAR',{'threshold':40,'freq':'1min','frac':.3,'it':0}),
            ]
            for name,params in methods:
                with self.subTest(name=name,params=params):
                    # Both call the same library code; if a dataset is too
                    # degenerate for a method it should fail on BOTH paths.
                    try: actual=getattr(raw,name)(**params)
                    except Exception as exc:
                        with self.assertRaises(type(exc)):
                            getattr(reference,name)(**params)
                        continue
                    expected=getattr(reference,name)(**params)
                    if np.isnan(actual) and np.isnan(expected):continue
                    self.assertAlmostEqual(float(actual),float(expected),places=10)


if __name__=='__main__':
    unittest.main()
