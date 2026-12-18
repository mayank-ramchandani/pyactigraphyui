import test from "node:test";
import assert from "node:assert/strict";
import {isConsumerExport,isConsumerProxy,validFixedOffset,convertedFileName,validateConsumerDownload,CONSUMER_UNSUPPORTED_METRICS} from "../services/consumerWearableImport.js";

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
