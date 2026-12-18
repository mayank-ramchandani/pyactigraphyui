"""Exercise actual background conversion and download routes without pyActigraphy."""
import io
import os
import struct
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.consumer_wearable_import import router
from backend.job_manager import get_job

def fitbit_export():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        root = "Takeout/Google Health/Physical Activity_GoogleData/"
        z.writestr(root + "Activity Level/activity_level.csv",
            "timestamp,level,data source\n2026-11-04T12:00:00Z,SEDENTARY,example\n2026-11-04T12:02:00Z,VERY_ACTIVE,example\n")
        z.writestr(root + "Heart Rate/heart_rate.csv",
            "timestamp,beats per minute,data source\n2026-11-04T12:00:15Z,70,secret_identifier\n2026-11-04T12:01:15Z,80,secret_identifier\n")
        z.writestr("profile.csv","secret_account,secret_identifier\n")
    return data.getvalue()

def garmin_fit():
    def definition(local, glob, fields):
        return bytes([0x40 | local, 0, 0]) + struct.pack("<H", glob) + bytes([len(fields)]) + bytes(v for field in fields for v in field)
    base = (1163300000 // 60) * 60
    data = definition(0, 0, [(0, 1, 0)]) + bytes([0, 32])
    data += definition(1, 55, [(253, 4, 0x86), (24, 1, 2)])
    data += bytes([1]) + struct.pack("<IB", base, 8)
    data += definition(2, 55, [(253, 4, 0x86), (27, 1, 2)])
    data += bytes([2]) + struct.pack("<IB", base + 60, 70)
    data += bytes([1]) + struct.pack("<IB", base + 120, 40)
    return struct.pack("<BBHI4s", 12, 0x20, 0, len(data), b".FIT") + data + b"\x00\x00"

class ConsumerImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ,{"APP_DATA_DIR":self.tmp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def run_job(self, name, content, **data):
        resp = self.client.post("/api/jobs/consumer-wearable/convert",
            files={"file":(name, content,"application/octet-stream")}, data=data)
        self.assertEqual(resp.status_code,202,resp.text)
        job = resp.json()["job_id"]
        deadline = time.monotonic()+30
        while get_job(job)["status"] not in ("completed","failed") and time.monotonic()<deadline:
            time.sleep(.05)
        record = get_job(job)
        self.assertIn(record["status"], ("completed","failed"))
        self.assertFalse((Path(self.tmp.name)/"jobs"/job/"inputs").exists())
        self.assertNotIn(name,str(record))
        return job, record

    def artifact(self, job, kind):
        resp = self.client.get(f"/api/jobs/{job}/consumer-wearable/{kind}")
        self.assertEqual(resp.status_code,200,resp.text)
        self.assertEqual(resp.headers["cache-control"],"no-store")
        self.assertNotIn(b"secret_identifier",resp.content)
        return pd.read_csv(io.BytesIO(resp.content))

    def test_availability_check_is_read_only(self):
        response = self.client.get("/api/jobs/consumer-wearable/convert")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["consumer_wearable_import"])
        self.assertTrue(response.json()["consumer_sensor_analysis"])
        self.assertEqual(response.json()["supported_extensions"], [".zip", ".fit"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertFalse((Path(self.tmp.name) / "jobs").exists())
        # GET and POST must both be registered on the same exact URL.
        schema = self.client.get("/openapi.json").json()
        methods = schema["paths"]["/api/jobs/consumer-wearable/convert"]
        self.assertIn("get", methods)
        self.assertIn("post", methods)

    def test_fitbit_zip(self):
        job, record = self.run_job("account-identifier.zip",fitbit_export(),utcOffset="-05:00")
        self.assertEqual(record["status"],"completed")
        a = self.artifact(job,"activity")
        q = self.artifact(job,"coverage")
        self.assertEqual(a.observation_status.tolist(),["observed","missing","observed"])
        self.assertTrue(pd.isna(a.consumer_activity_proxy.iloc[1]))
        self.assertEqual(a.timestamp.iloc[0],"2026-11-04T07:00:00")
        self.assertEqual(a.consumer_device.iloc[0],"fitbit")
        self.assertEqual(a.consumer_utc_offset.iloc[0],"-05:00")
        self.assertEqual(q.missing_minutes.sum(),1)
        sensor_response = self.client.get(f"/api/jobs/{job}/consumer-wearable/sensors")
        self.assertEqual(sensor_response.status_code, 200)
        self.assertEqual(sensor_response.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(sensor_response.content)) as bundle:
            self.assertIn("consumer_sensor_daily.csv",bundle.namelist())
            self.assertNotIn("profile.csv",bundle.namelist())
            self.assertNotIn(b"secret_identifier",bundle.read("fitbit_heart_rate_native.csv"))
            summary = pd.read_csv(bundle.open("consumer_sensor_daily.csv"))
            self.assertEqual(summary.observed_minutes.iloc[0],2)
            self.assertEqual(summary["mean"].iloc[0],75)
        self.assertEqual(self.client.get(f"/api/jobs/{job}/consumer-wearable/unknown").status_code,404)

    def test_standalone_fit_and_bounded_modes(self):
        for mode in ("observed","bounded"):
            job, record = self.run_job("private-device.fit",garmin_fit(),garminMode=mode)
            self.assertEqual(record["status"],"completed")
            a = self.artifact(job,"activity")
            self.assertEqual(a.observation_status.tolist(),["observed","inferred" if mode=="bounded" else "missing","observed"])
            self.assertEqual(a.consumer_reconstruction_limit_minutes.iloc[0],30 if mode=="bounded" else 0)

    def test_invalid_upload_fails_without_artifact(self):
        job, record = self.run_job("unrecognized.zip",b"not a zip")
        self.assertEqual(record["status"],"failed")
        self.assertEqual(self.client.get(f"/api/jobs/{job}/consumer-wearable/activity").status_code,404)
        resp = self.client.post("/api/jobs/consumer-wearable/convert",files={"file":("bad.zip",b"nope")},data={"utcOffset":"+99:00"})
        self.assertEqual(resp.status_code,400)

class BinaryMetricGuardTest(unittest.TestCase):
    def test_count_threshold_cannot_erase_binary_signal(self):
        from backend.analysis import compute_metric, compute_sleep_metrics
        class Raw:
            _ui_consumer_activity_proxy = True
            _ui_longest_consecutive_valid_days = 3
            def RA(self, **kwargs):
                assert kwargs["binarize"] is False
                assert kwargs["threshold"] == 0
                return 0.5
            def IS(self, **kwargs):
                assert kwargs["binarize"] is False
                return 0.6
        raw = Raw()
        self.assertEqual(compute_metric(raw,"ra",{"binarize":True,"threshold":4}),0.5)
        self.assertEqual(compute_metric(raw,"is",{"binarize":True,"threshold":4}),0.6)
        self.assertIsNone(compute_metric(raw,"kra"))
        self.assertEqual(compute_sleep_metrics(raw,["sri","tst"]),{"sri":None,"tst":None})

if __name__ == "__main__":
    unittest.main()
