import test from "node:test";
import assert from "node:assert/strict";
import {isConsumerExport,isConsumerProxy,validFixedOffset,convertedFileName,validateConsumerDownload,CONSUMER_UNSUPPORTED_METRICS,checkConsumerImportBackend,consumerImportErrorMessage,CONSUMER_CONVERSION_PATH} from "../services/consumerWearableImport.js";

test("only original ZIP/FIT and recognized activity proxy names are selected", () => {
  assert(isConsumerExport({name:"EXPORT.ZIP"}));
  assert(isConsumerExport({name:"wellness.FIT"}));
  assert(!isConsumerExport({name:"raw.gt3x"}));
  assert(isConsumerProxy({name:"garmin_activity_proxy_bounded_utc_m0500_01.csv"}));
  assert(isConsumerProxy("fitbit_activity_proxy.csv"));
  assert(!isConsumerProxy("fitbit_activity_proxy_utc_m0500_01_daily_qc.csv"));
});
test("fixed UTC offsets and server-generated safe names", () => {
  for (const v of ["+00:00","-05:00","+05:30","+14:00"]) assert(validFixedOffset(v));
  for (const v of ["UTC","-05","+14:30","+99:00","+00:60"]) assert(!validFixedOffset(v));
  assert.equal(convertedFileName("fitbit_activity_proxy.csv","-05:00",1),"fitbit_activity_proxy_utc_m0500_02.csv");
  assert.throws(() => convertedFileName("../profile.csv","+00:00"));
});
test("artifact URL allowlist and incompatible metrics", () => {
  assert(validateConsumerDownload("/api/jobs/job-123456/consumer-wearable/activity","activity"));
  assert(!validateConsumerDownload("https://unknown.example/api/jobs/job-123456/consumer-wearable/activity","activity"));
  assert(!validateConsumerDownload("/api/jobs/job-123456/consumer-wearable/coverage","activity"));
  assert(CONSUMER_UNSUPPORTED_METRICS.has("sri"));
  assert(CONSUMER_UNSUPPORTED_METRICS.has("kra"));
  assert(!CONSUMER_UNSUPPORTED_METRICS.has("ra"));
});

test("wearable preflight checks exact route without uploading or caching", async () => {
  const url = "https://backend.example/" + CONSUMER_CONVERSION_PATH;
  const result = await checkConsumerImportBackend(url, async (path, options) => {
    assert.equal(path, url);
    assert.equal(options.method, "GET");
    assert.equal(options.credentials, "include");
    assert.equal(options.cache, "no-store");
    assert.equal(options.body, undefined);
    return { ok:true, status:200, json:async()=>({ok:true,consumer_wearable_import:true,max_upload_bytes:104857600}) };
  });
  assert.equal(result.max_upload_bytes,104857600);
});

test("preflight identifies old backend, wrong API URL and service failures", async () => {
  const url = "https://backend.example/" + CONSUMER_CONVERSION_PATH;
  for (const status of [404,405]) {
    await assert.rejects(checkConsumerImportBackend(url, async()=>({status,ok:false})), /Deploy the matching backend revision/);
  }
  await assert.rejects(checkConsumerImportBackend(url, async()=>({status:503,ok:false})), /HTTP 503/);
  await assert.rejects(checkConsumerImportBackend(url, async()=>({status:200,ok:true,json:async()=>{throw new Error("HTML")}})), /points to the backend/);
  await assert.rejects(checkConsumerImportBackend(url, async()=>({status:200,ok:true,json:async()=>({ok:true})})), /does not advertise/);
  await assert.rejects(checkConsumerImportBackend(url, async()=>{throw new Error("network")}), /Could not reach/);
});

test("404 errors identify the failing import stage", () => {
  const error = Object.assign(new Error("Not Found"), {httpStatus:404});
  assert.match(consumerImportErrorMessage(error,"upload"),/upload route/);
  assert.match(consumerImportErrorMessage(error,"conversion job polling"),/status endpoint/);
  assert.match(consumerImportErrorMessage(error,"CSV retrieval"),/CSV artifact/);
  assert.equal(consumerImportErrorMessage(error,"availability check"),"Not Found");
});

test("sensor artifact path must be an exact job-scoped wearable download", () => {
  assert.equal(validateConsumerDownload("/api/jobs/abcd1234/consumer-wearable/sensors","sensors"),true);
  assert.equal(validateConsumerDownload("/api/jobs/abcd1234/consumer-wearable/activity","sensors"),false);
  assert.equal(validateConsumerDownload("https://example.org/api/jobs/abcd1234/consumer-wearable/sensors","sensors"),false);
});
