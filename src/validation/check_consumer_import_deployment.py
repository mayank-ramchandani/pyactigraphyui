#!/usr/bin/env python3
"""Verify the Garmin/Fitbit API deployed at the configured backend URL.

The optional smoke test sends only a small, generated archive with invented
timestamps/classifications; it never reads participant data. Standard library only.
"""
import argparse
import csv
import http.cookiejar
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

PATH = "/api/jobs/consumer-wearable/convert"


def synthetic_archive():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(
            "Takeout/Google Health/Physical Activity_GoogleData/Activity Level/activity_level_test.csv",
            "timestamp,level\n2026-01-01T12:00:00Z,SEDENTARY\n"
            "2026-01-01T12:01:00Z,LIGHTLY_ACTIVE\n"
            "2026-01-01T12:03:00Z,MODERATELY_ACTIVE\n",
        )
        z.writestr(
            "Takeout/Google Health/Physical Activity_GoogleData/Heart Rate/heart_rate_test.csv",
            "timestamp,beats per minute\n2026-01-01T12:00:15Z,70\n2026-01-01T12:01:15Z,80\n",
        )
    return data.getvalue()


def multipart_upload():
    boundary = "actilab-deployment-check-" + uuid.uuid4().hex
    body = []
    for key, value in {"utcOffset": "+00:00", "garminMode": "observed", "jobId": str(uuid.uuid4())}.items():
        body.extend([f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()])
    body.extend([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"synthetic-fitbit.zip\"\r\nContent-Type: application/zip\r\n\r\n".encode(),
        synthetic_archive(),
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    return b"".join(body), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def verify(backend_url, synthetic_upload=False, timeout=90):
    parsed = urllib.parse.urlsplit(backend_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("--backend-url must be the HTTP(S) backend base URL without credentials, query or fragment.")
    base = backend_url.rstrip("/")
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(path, data=None, headers=None):
        req = urllib.request.Request(base + path, data=data, headers=headers or {})
        try:
            with opener.open(req, timeout=30) as resp:
                return resp.status, resp.headers.get("Content-Type", ""), resp.read()
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"{req.get_method()} {path}: HTTP {exc.code}. Verify backend deployment, route and revision.") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach {path}: {exc.reason}") from exc

    def read_json(path, data=None, headers=None):
        status, ctype, raw = request(path, data, headers)
        if "application/json" not in ctype:
            raise RuntimeError(f"{path}: expected JSON but received {ctype or 'unknown content type'} (HTTP {status}); verify backend URL.")
        return status, json.loads(raw)

    # Check exact path first, not merely an older version endpoint.
    status, capability = read_json(PATH)
    if status != 200 or capability.get("consumer_wearable_import") is not True:
        raise RuntimeError("Backend does not advertise consumer wearable import.")
    if capability.get("consumer_sensor_analysis") is not True:
        raise RuntimeError("Backend is not the sensor-enabled wearable import revision.")
    print("PASS: wearable import availability:", json.dumps(capability))
    _, version = read_json("/api/version")
    print("Backend version:", version.get("app_version"), "commit:", version.get("git_commit"))
    if version.get("features", {}).get("consumer_wearable_import") is not True:
        raise RuntimeError("Version endpoint does not advertise the same consumer import feature; check revision routing.")
    if version.get("features", {}).get("consumer_sensor_analysis") is not True:
        raise RuntimeError("Version endpoint does not advertise consumer sensor analysis; check revision routing.")
    if not synthetic_upload:
        return

    body, headers = multipart_upload()
    status, accepted = read_json(PATH, body, headers)
    job_id = accepted.get("job_id", "")
    if status != 202 or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", job_id):
        raise RuntimeError("Synthetic upload was not accepted as a conversion job.")
    print("PASS: synthetic ZIP accepted; job:", job_id)
    deadline = time.monotonic() + timeout
    result = {}
    while time.monotonic() < deadline:
        _, job = read_json(f"/api/jobs/{job_id}")
        if job.get("status") == "completed":
            result = job.get("result") or {}
            if int(job.get("result_http_status") or 500) != 200:
                raise RuntimeError("Conversion returned an unsuccessful result.")
            break
        if job.get("status") == "failed":
            raise RuntimeError(f"Synthetic job failed: {job.get('result', {}).get('detail') or job.get('message')}")
        time.sleep(1)
    else:
        raise RuntimeError("Conversion job timed out.")
    print("PASS: synthetic ZIP converted")
    for kind, field in (("activity", "download_url"), ("coverage", "coverage_download_url")):
        expected = f"/api/jobs/{job_id}/consumer-wearable/{kind}"
        if result.get(field) != expected:
            raise RuntimeError("Unexpected artifact path.")
        status, ctype, raw = request(expected)
        if status != 200 or "text/csv" not in ctype:
            raise RuntimeError(f"{kind} artifact did not return CSV.")
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        if kind == "activity":
            values = [r["consumer_activity_proxy"] for r in rows]
            observed = [r["observation_status"] for r in rows]
            if len(values) != 4 or values[2] != "" or observed != ["observed", "observed", "missing", "observed"]:
                raise RuntimeError("Synthetic activity CSV did not preserve missingness.")
        elif sum(int(r["missing_minutes"]) for r in rows) != 1:
            raise RuntimeError("Synthetic coverage report did not preserve missingness.")
        print(f"PASS: {kind} CSV retrieved and checked")
    sensor_path = f"/api/jobs/{job_id}/consumer-wearable/sensors"
    if result.get("sensor_download_url") != sensor_path:
        raise RuntimeError("Sensor ZIP unavailable.")
    status, ctype, raw = request(sensor_path)
    if status != 200 or "application/zip" not in ctype:
        raise RuntimeError("Sensor ZIP did not return a valid download.")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        rows = list(csv.DictReader(io.StringIO(z.read("consumer_sensor_daily.csv").decode("utf-8"))))
        if not rows or rows[0]["sensor"] != "heart_rate" or int(rows[0]["observed_minutes"]) != 2 or float(rows[0]["mean"]) != 75:
            raise RuntimeError("Unexpected daily heart-rate summary.")
    print("PASS: sensor ZIP and daily heart-rate summary checked")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-url", required=True)
    parser.add_argument("--synthetic-upload", action="store_true", help="Run a job with invented Fitbit data; no participant files are read.")
    parser.add_argument("--timeout", type=int, default=90)
    args = parser.parse_args()
    try:
        verify(args.backend_url, args.synthetic_upload, args.timeout)
    except (RuntimeError, ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")


if __name__ == "__main__":
    main()
