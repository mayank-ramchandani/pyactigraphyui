import unittest, sys, types
from unittest.mock import patch
import numpy as np
import pandas as pd
from backend.actipy_loader import reduce_decoded
from backend.nonwear import VanHeesNonwear, select_nonwear
from backend.data_quality import inspect_initial_data_coverage, apply_data_quality_control
from backend.plot_annotations import plot_support_intervals
from backend.geneactiv_bin import GeneActivRaw, SimpleLightRecording

class NonwearDiagnosticsTest(unittest.TestCase):
    def make_raw(self, motion=True, duration=10800):
        t=np.arange(duration)
        axes=np.column_stack([.2*np.sin(t*.4), .2*np.cos(t*.5), 1+.15*np.sin(t*.2)])
        if motion and duration==10800: axes[3600:7200]=[0,0,1]
        arr=np.zeros(duration,dtype=[('time','datetime64[ns]'),('x','f4'),('y','f4'),('z','f4')]);arr['time']=pd.date_range('2026-01-01',periods=duration,freq='s').values
        for i,key in enumerate('xyz'):arr[key]=axes[:,i]
        fake=types.ModuleType('backend.io_helpers')
        fake.build_baseraw_from_dataframe=lambda frame,**kw:GeneActivRaw(frame.activity,SimpleLightRecording({}),metadata={})
        with patch.dict(sys.modules,{'backend.io_helpers':fake}):
            return reduce_decoded(arr,{'SampleRate':1},'test.cwa',30,'enmo')
    def test_raw_reduction_through_qc_and_plot(self):
        raw=self.make_raw()
        qc=inspect_initial_data_coverage(raw)
        self.assertEqual(qc['nonwear_detection']['status'],'detected')
        self.assertEqual(qc['nonwear_detection']['windows_checked'],6)
        self.assertEqual(qc['nonwear_detection']['qualifying_windows'],2)
        self.assertEqual(qc['modes']['calendar_day']['windows'][0]['detected_nonwear_hours'],1)
        for respect in (True,False):
            _,final=apply_data_quality_control(raw,{'masking':{'respectNonwear':respect,'minimumValidHoursPerDay':1}})
            self.assertEqual(final['detected_nonwear_hours'],1)
            self.assertEqual(final['excluded_nonwear_hours'],int(respect))
            self.assertEqual(final['daily_qc'][0]['analyzable_hours'],3-int(respect))
            bands=plot_support_intervals(raw,{'masking':{'respectNonwear':respect}})['nonwear']
            self.assertEqual(len(bands),4)
            self.assertTrue(all(x['excluded']==respect for x in bands))
    def test_zero_and_insufficient_are_distinct(self):
        for duration,status in ((3600,'completed_no_nonwear'),(120,'insufficient_coverage')):
            q=inspect_initial_data_coverage(self.make_raw(False,duration))
            self.assertEqual(q['nonwear_detection']['status'],status)
            self.assertEqual(q['detected_nonwear_available'],duration==3600)
    def test_disabled_and_missing_xyz(self):
        raw=self.make_raw()
        select_nonwear(raw,{'nonwear_method':'none'},{})
        self.assertEqual(inspect_initial_data_coverage(raw)['nonwear_detection']['status'],'disabled')
        del raw._ui_nonwear_summary
        select_nonwear(raw,{'nonwear_method':'van_hees'},{})
        self.assertEqual(inspect_initial_data_coverage(raw)['nonwear_detection']['status'],'unavailable')

if __name__=='__main__':unittest.main()
