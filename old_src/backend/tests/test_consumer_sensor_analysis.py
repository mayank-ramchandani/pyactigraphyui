"""Test sensor semantics and Garmin FIT decoding, not device accuracy."""
import io
import tempfile
import unittest
import zipfile
import struct
from pathlib import Path

import pandas as pd

from backend.consumer_wearable_converter import convert, sensor_summaries


class SensorTests(unittest.TestCase):
    def test_sampled_and_summary_metrics_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "fitbit_heart_rate_native.csv").write_text(
                "timestamp,beats per minute\n"
                "2026-11-04T12:00:00Z,60\n2026-11-04T12:00:20Z,80\n"
                "2026-11-04T12:00:20Z,80\n2026-11-04T12:02:00Z,90\n"
                "2026-11-04T12:03:00Z,0\n2026-11-04T12:04:00Z,55\n"
                "2026-11-04T12:04:00Z,75\n2026-11-06T12:00:00Z,100\n")
            (p / "fitbit_heart_rate_variability_native.csv").write_text(
                "timestamp,root mean square of successive differences milliseconds,standard deviation milliseconds\n"
                "2026-11-04T12:00:00Z,25,0\n2026-11-04T12:01:00Z,35,0\n")
            (p / "fitbit_daily_heart_rate_variability_native.csv").write_text(
                "timestamp,average heart rate variability milliseconds\n"
                "2026-11-04T04:00:00Z,30\n2026-11-06T04:00:00Z,40\n")
            streams = {x["id"]: x for x in sensor_summaries(p, "-05:00")}
            hr = streams["heart_rate"]
            self.assertEqual(hr["native_valid_timestamps"], 4)
            self.assertEqual(hr["observed_minutes"], 3)
            self.assertEqual(hr["daily"][0]["mean"], 80.0)
            self.assertEqual(hr["daily"][0]["observed_minutes"], 2)
            self.assertIsNone(hr["daily"][1]["mean"])
            self.assertEqual(hr["daily"][1]["observed_minutes"], 0)
            self.assertIsNone(hr["daily"][2]["std"])
            self.assertEqual(streams["reported_rmssd"]["median"], 30)
            self.assertTrue(streams["reported_hrv_sd"]["constant_signal"])
            nightly = streams["nightly_rmssd"]
            self.assertEqual(nightly["kind"], "vendor_summary")
            self.assertIsNone(nightly["observed_minutes"])
            self.assertEqual(nightly["daily"][0]["date"], "2026-11-03")
            self.assertEqual(nightly["daily"][0]["summary_records"], 1)
            self.assertIsNone(nightly["daily"][0]["observed_minutes"])
            self.assertEqual(nightly["daily"][1]["summary_records"], 0)

    def test_garmin_stress_and_respiration_status_filter(self):
        def definition(local, glob, fields):
            return bytes([0x40 | local,0,0])+struct.pack("<H",glob)+bytes([len(fields)])+bytes(v for f in fields for v in f)
        base = 1163300040
        data = definition(0,0,[(0,1,0)])+bytes([0,32])
        data += definition(1,55,[(253,4,0x86),(24,1,2)])
        data += bytes([1])+struct.pack("<IB",base,8)
        data += bytes([1])+struct.pack("<IB",base+60,40)
        data += definition(2,227,[(1,4,0x86),(0,2,0x83)])
        for i,v in enumerate([0,42,-1,-2,101,32767]):
            data += bytes([2])+struct.pack("<Ih",base+i*60,v)
        data += definition(3,297,[(253,4,0x86),(0,2,0x83)])
        for i,v in enumerate([1250,1625,-100,-200,0,32767]):
            data += bytes([3])+struct.pack("<Ih",base+i*60,v)
        payload = struct.pack("<BBHI4s",12,0x20,0,len(data),b".FIT")+data+b"\0\0"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/"synthetic.fit"
            src.write_bytes(payload)
            result = convert(src, root/"out", server_limits=True)
            streams = {s["id"]:s for s in result["sensor_streams"]}
            self.assertEqual(streams["stress"]["native_valid_timestamps"],2)
            self.assertEqual(streams["stress"]["mean"],21.0)
            self.assertEqual(streams["respiration"]["native_valid_timestamps"],2)
            self.assertEqual(streams["respiration"]["mean"],14.375)
            self.assertEqual(result["fit_message_counts"]["227"],6)
            self.assertEqual(result["activity_outputs"][0]["available_minutes"],2)

if __name__ == "__main__":
    unittest.main()
