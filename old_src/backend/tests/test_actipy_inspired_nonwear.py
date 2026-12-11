import sys
import types
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from backend.activity_mapping import normalize_activity_signal_settings
from backend.actipy_loader import reduce_decoded
from backend.nonwear import ActipyInspiredNonwear, select_nonwear
from backend.data_quality import inspect_initial_data_coverage, apply_data_quality_control
from backend.geneactiv_bin import GeneActivRaw, SimpleLightRecording
from backend.plot_annotations import plot_support_intervals


class ActipyInspiredTest(unittest.TestCase):
    origin = pd.Timestamp('2026-01-01').timestamp()

    def test_boundary_and_chunks(self):
        # A constant 90 min episode should survive arbitrary chunk boundaries.
        data = np.tile([0., 0., 1.], (5400, 1))
        for split in (1, 137, 5399):
            screen = ActipyInspiredNonwear()
            for start, part in ((0, data[:split]), (split, data[split:])):
                screen.add(part, self.origin+start, 1)
            result = screen.finish()
            self.assertEqual(result['windows_checked'], 540)
            self.assertEqual(result['nonwear_intervals'], [{'start':'2026-01-01T00:00:00','stop':'2026-01-01T01:30:00'}])
            self.assertEqual(result, screen.finish())
        screen = ActipyInspiredNonwear()
        screen.add(data[:5390], self.origin, 1)
        self.assertFalse(screen.finish()['nonwear_intervals'])

    def test_gap_and_movement_break_bouts(self):
        static = np.tile([0.,0.,1.], (3600,1))
        screen = ActipyInspiredNonwear()
        screen.add(static, self.origin, 1)
        screen.add(static, self.origin+3610, 1)
        self.assertFalse(screen.finish()['nonwear_intervals'])
        screen = ActipyInspiredNonwear()
        # Motion on one axis is enough to reject every stationary window.
        static[:,0] = .1 * (-1.)**np.arange(len(static))
        screen.add(np.tile(static,(2,1)), self.origin, 1)
        self.assertEqual(screen.finish()['qualifying_windows'], 0)

    def test_coverage_and_sample_sd(self):
        screen = ActipyInspiredNonwear()
        screen.add(np.tile([0.,0.,1.], (8,1)), self.origin, 1)
        self.assertEqual(screen.finish()['windows_skipped_coverage'], 1)
        screen = ActipyInspiredNonwear()
        screen.add(np.tile([0.,0.,1.], (54000,1)), self.origin+3.2, 10)
        self.assertEqual(screen.finish()['windows_checked'], 540)

    def test_loader_qc_plot_and_exclusion(self):
        t=np.arange(14400)
        axes=np.column_stack([.2*np.sin(t*.4), .2*np.cos(t*.5), 1+.15*np.sin(t*.2)])
        axes[3600:10800]=[0,0,1]
        arr=np.zeros(len(t),dtype=[('time','datetime64[ns]'),('x','f4'),('y','f4'),('z','f4')])
        arr['time']=pd.date_range('2026-01-01',periods=len(t),freq='s').values
        for i,key in enumerate('xyz'): arr[key]=axes[:,i]
        fake=types.ModuleType('backend.io_helpers')
        fake.build_baseraw_from_dataframe=lambda frame,**kw:GeneActivRaw(frame.activity,SimpleLightRecording({}),metadata={})
        settings=normalize_activity_signal_settings({'nonwearMethod':'actipy_inspired'},'enmo')
        with patch.dict(sys.modules,{'backend.io_helpers':fake}):
            for suffix in ('bin','gt3x','cwa'):
                raw=reduce_decoded(arr,{'SampleRate':1},'test.'+suffix,30,'enmo',settings)
                select_nonwear(raw,settings,{})
                qc=inspect_initial_data_coverage(raw)
                self.assertEqual(qc['nonwear_detection']['status'],'detected')
                self.assertEqual(qc['nonwear_detection']['windows_checked'],1440)
                self.assertEqual(qc['nonwear_detection']['qualifying_windows'],720)
                self.assertEqual(qc['modes']['calendar_day']['windows'][0]['detected_nonwear_hours'],2)
                for respect in (True,False):
                    _,final=apply_data_quality_control(raw,{'masking':{'respectNonwear':respect,'minimumValidHoursPerDay':1}})
                    self.assertEqual(final['detected_nonwear_hours'],2)
                    self.assertEqual(final['excluded_nonwear_hours'],2*int(respect))
                    bands=plot_support_intervals(raw,{'masking':{'respectNonwear':respect}})['nonwear']
                    self.assertEqual(len(bands),1)
                    self.assertEqual(bands[0]['excluded'],respect)
                    self.assertEqual(bands[0]['method'],'actipy_inspired_10s_90m')
                select_nonwear(raw,{'nonwear_method':'van_hees'},{})
                self.assertEqual(inspect_initial_data_coverage(raw)['nonwear_detection']['status'],'unavailable')

if __name__=='__main__': unittest.main()
