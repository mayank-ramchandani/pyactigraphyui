import unittest, sys, types
from unittest.mock import patch
import numpy as np
import pandas as pd
from backend.nonwear import VanHeesNonwear, count_nonwear_intervals
from backend.actipy_loader import reduce_decoded
from backend.geneactiv_bin import GeneActivRaw, SimpleLightRecording

class UpdateTest(unittest.TestCase):
    def test_count_methods(self):
        idx=pd.date_range('2026-01-01',periods=100,freq='min')
        s=pd.Series(0.,index=idx);s.iloc[45:47]=50
        self.assertEqual(len(count_nonwear_intervals(s,'choi',60)['nonwear_intervals']),1)
        self.assertEqual(len(count_nonwear_intervals(s,'troiano',60)['nonwear_intervals']),1)
        s.iloc[48]=np.nan
        self.assertFalse(count_nonwear_intervals(s,'choi',60)['nonwear_intervals'])
    def test_vanhees(self):
        screen=VanHeesNonwear();screen.add(np.tile([0.,0.,1.],(1800,1)),pd.Timestamp('2026-01-01').timestamp(),1)
        self.assertEqual(screen.finish()['windows_checked'],1)
        self.assertEqual(len(screen.finish()['nonwear_intervals']),2)
    def test_decoded_reduction(self):
        arr=np.zeros(120,dtype=[('time','datetime64[ns]'),('x','f4'),('y','f4'),('z','f4'),('light','f4')]);arr['time']=pd.date_range('2026-01-01',periods=120,freq='s').values;arr['z']=1.1;arr['light']=20
        def build(frame,**kw):return GeneActivRaw(frame.activity,SimpleLightRecording({'LIGHT':frame['light__LIGHT']}),metadata={})
        fake=types.ModuleType('backend.io_helpers');fake.build_baseraw_from_dataframe=build
        with patch.dict(sys.modules,{'backend.io_helpers':fake}):
            for suffix in ('bin','gt3x','cwa'):
                raw=reduce_decoded(arr,{'SampleRate':1},'test.'+suffix,30,'enmo')
                np.testing.assert_allclose(raw.data.values,100,atol=.001)
                np.testing.assert_allclose(raw.white_light.values,20)
            raw=reduce_decoded(arr,{'SampleRate':1},'test.cwa',30,'enmo',{'rawSignal':{'enabled':True,'output_unit':'g'}})
            np.testing.assert_allclose(raw.data.values,.1,atol=.0001)

if __name__=='__main__':unittest.main()
