import unittest
from types import SimpleNamespace
import pandas as pd
from backend.settings_compatibility import settings_compatibility_profile

class SettingsCompatibilityTests(unittest.TestCase):
    def raw(self, source, **extra):
        return SimpleNamespace(frequency=pd.Timedelta(seconds=30), metadata={'recording_name':'private'}, _ui_activity_mapping_metadata={'resolved':'enmo','units':'mg','source':source,**extra})
    def test_native_rate_not_output_epoch(self):
        raw=self.raw('actipy_raw_axes',native_sample_rate_hz=100)
        result=settings_compatibility_profile(raw,'gt3x',lambda raw:None)
        self.assertEqual(result['rate_hz'],100)
        self.assertEqual(result['rate_kind'],'native')
        self.assertEqual(result['source_unit'],'g')
        self.assertNotIn('private',str(result))
    def test_csv_raw_profile(self):
        raw=self.raw('csv_xyz_unautomatically_calibrated')
        raw._ui_tabular_xyz_info={'estimated_sample_seconds':0.02,'axis_columns':['X','Y','Z'],'input_unit':'mg'}
        raw.metadata['detected_mapping']={'timestamp_col':'time','acceleration_unit':'mg'}
        result=settings_compatibility_profile(raw,'tabular_raw_xyz',lambda raw:None)
        self.assertEqual(result['rate_hz'],50)
        self.assertEqual(result['columns'],{'timestamp_col':'time','x_col':'X','y_col':'Y','z_col':'Z'})
        self.assertEqual(result['source_unit'],'mg')
    def test_epoch_activity_rate_not_device_rate(self):
        raw=self.raw('mapped_tabular_activity_column')
        result=settings_compatibility_profile(raw,'tabular_mapped',lambda raw:100)
        self.assertEqual(result['rate_hz'],1/30)
        self.assertEqual(result['rate_kind'],'input_epoch')
        self.assertEqual(result['representation'],'epoch_activity')
    def test_unknown_raw_rate_does_not_use_epoch(self):
        raw=self.raw('actipy_raw_axes')
        self.assertIsNone(settings_compatibility_profile(raw,'gt3x',lambda raw:None)['rate_hz'])
    def test_nonfinite_rate_rejected(self):
        raw=self.raw('actipy_raw_axes',native_sample_rate_hz=float('inf'))
        self.assertIsNone(settings_compatibility_profile(raw,'gt3x',lambda raw:None)['rate_hz'])
