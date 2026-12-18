import importlib.util
import tempfile
import unittest
from pathlib import Path
import struct
import zipfile

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("consumer_converter", ROOT / "assets" / "consumer_wearable_converter.py")
converter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(converter)
spec2 = importlib.util.spec_from_file_location("tabular_timestamps", ROOT / "backend" / "tabular_timestamps.py")
timestamps = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(timestamps)


class ConsumerWearableTest(unittest.TestCase):
    def test_fitbit_missing_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "test.zip"
            with zipfile.ZipFile(src, "w") as z:
                p = "Takeout/Google Health/Physical Activity_GoogleData/"
                z.writestr(p + "Activity Level/activity_level_2026-11-04.csv",
                    "timestamp,level,data source\n2026-11-04T12:00:00Z,SEDENTARY,example\n"
                    "2026-11-04T12:02:00Z,LIGHTLY_ACTIVE,example\n")
                z.writestr(p + "Steps/steps_2026-11-04.csv",
                    "timestamp,steps,data source\n2026-11-04T12:02:00Z,7,example\n")
            out = Path(tmp) / "prepared"
            report = converter.convert(src, out, "-05:00")
            x = pd.read_csv(out / "fitbit_activity_proxy.csv")
            self.assertEqual(x.timestamp.iloc[0], "2026-11-04T07:00:00")
            self.assertEqual(x.consumer_activity_proxy.iloc[0], 0)
            self.assertTrue(pd.isna(x.consumer_activity_proxy.iloc[1]))
            self.assertTrue(pd.isna(x.reported_steps.iloc[0]))
            self.assertEqual(x.consumer_activity_proxy.iloc[2], 1)
            self.assertEqual(report["activity_outputs"][0]["available_minutes"], 2)

    def test_fit_timestamp_16_rollover_and_bounded_inference(self):
        def definition(local, glob, fields):
            return bytes([0x40 | local, 0, 0]) + struct.pack("<H", glob) + bytes([len(fields)]) + bytes(v for f in fields for v in f)
        # 65536 wrap between start and HR minute; use exact epoch minutes.
        base = ((1163300000 // 65536 + 1) * 65536 // 60) * 60
        if base % 65536 < 60:
            base -= 60
        self.assertGreater(base % 65536, (base + 60) % 65536)
        data = definition(0, 0, [(0, 1, 0)]) + bytes([0, 32])
        data += definition(1, 55, [(253, 4, 0x86), (24, 1, 2)])
        data += bytes([1]) + struct.pack("<IB", base, 8)
        data += definition(2, 55, [(26, 2, 0x84), (27, 1, 2)])
        data += bytes([2]) + struct.pack("<HB", (base + 60) & 65535, 70)
        data += bytes([1]) + struct.pack("<IB", base + 120, 40)
        hdr = struct.pack("<BBHI4s", 12, 0x20, 0, len(data), b".FIT")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "garmin.zip"
            with zipfile.ZipFile(src,"w") as z:
                z.writestr("synthetic.fit", hdr+data+b"\x00\x00")
            out = Path(tmp) / "prepared"
            report = converter.convert(src, out, "+00:00", 30)
            observed = pd.read_csv(out / "garmin_activity_proxy_observed.csv")
            bounded = pd.read_csv(out / "garmin_activity_proxy_bounded.csv")
            self.assertTrue(pd.isna(observed.consumer_activity_proxy.iloc[1]))
            self.assertEqual(bounded.consumer_activity_proxy.tolist(),[0,0,1])
            self.assertEqual(bounded.observation_status.tolist(),["observed","inferred","observed"])
            self.assertEqual(report["activity_outputs"][1]["inferred_minutes"],1)

    def test_iso_does_not_swap_day_month(self):
        actual = timestamps.parse_tabular_timestamps(pd.Series(["2026-11-04T12:00:00", "2026-12-03T12:00:00"]))
        self.assertEqual(actual.iloc[0], pd.Timestamp("2026-11-04 12:00"))
        self.assertEqual(actual.iloc[1], pd.Timestamp("2026-12-03 12:00"))
        dmy = timestamps.parse_tabular_timestamps(pd.Series(["04/11/2026 12:00:00"]))
        self.assertEqual(dmy.iloc[0], pd.Timestamp("2026-11-04 12:00"))

if __name__ == "__main__":
    unittest.main()
