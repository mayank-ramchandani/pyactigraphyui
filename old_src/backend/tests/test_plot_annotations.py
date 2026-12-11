import unittest
from types import SimpleNamespace
import pandas as pd
from backend.plot_annotations import plot_support_intervals

class PlotAnnotationTests(unittest.TestCase):
    def test_detected_nonwear_visible_even_when_exclusion_off(self):
        raw=SimpleNamespace(_ui_nonwear_intervals=[{'start':'2026-12-10T00:00','stop':'2026-12-10T00:30'}],_ui_nonwear_summary={'method':'van_hees'},_ui_diary_intervals=[{'state':'NAP'}])
        for enabled in (True,False):
            result=plot_support_intervals(raw,{'masking':{'respectNonwear':enabled}})
            self.assertEqual(len(result['nonwear']),1)
            self.assertEqual(result['nonwear'][0]['excluded'],enabled)
            self.assertEqual(result['nonwear'][0]['method'],'van_hees')
            self.assertEqual(result['sleepDiary'],[{'state':'NAP'}])
        self.assertNotIn('excluded',raw._ui_nonwear_intervals[0])
    def test_timezone_matches_recording_and_invalid_intervals_ignored(self):
        raw=SimpleNamespace(raw_data=pd.Series([1],index=pd.date_range('2026-12-10',periods=1,tz='America/Halifax')),_ui_nonwear_intervals=[{'start':'2026-12-10T00:00','stop':'2026-12-10T00:30'},{'start':'bad','stop':'bad'}])
        result=plot_support_intervals(raw)['nonwear']
        self.assertEqual(len(result),1)
        self.assertTrue(result[0]['start'].endswith('-04:00'))
    def test_no_detector_no_annotations(self):
        self.assertEqual(plot_support_intervals(SimpleNamespace())['nonwear'],[])
