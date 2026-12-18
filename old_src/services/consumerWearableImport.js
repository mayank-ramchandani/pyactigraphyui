export const CONSUMER_CONVERSION_PATH = "api/jobs/consumer-wearable/convert";

function backendImportError(message, status = null) {
  const error = new Error(message);
  error.httpStatus = status;
  return error;
}

// Check the exact deployment route before sending potentially identifiable
// account ZIPs. An HTML SPA fallback (200) is not a working API.
export async function checkConsumerImportBackend(url, fetchImpl = fetch) {
  let response;
  try {
    response = await fetchImpl(url, { method: "GET", credentials: "include", cache: "no-store" });
  } catch {
    throw backendImportError("Could not reach the wearable import backend. Check the backend URL, network connection, and allowed frontend origin.");
  }
  if ([404, 405].includes(response.status)) {
    throw backendImportError(`The wearable import endpoint is unavailable (HTTP ${response.status}). The frontend is newer than the backend, or the API route is not exposed. Deploy the matching backend revision and verify the configured API URL.`, response.status);
  }
  if (!response.ok) {
    throw backendImportError(`The wearable import availability check failed (HTTP ${response.status}). Check backend health and routing.`, response.status);
  }
  let info;
  try {
    info = await response.json();
  } catch {
    throw backendImportError("The configured API URL does not return wearable import JSON. Check that it points to the backend, not the frontend.");
  }
  if (info?.ok !== true || info?.consumer_wearable_import !== true) {
    throw backendImportError("The responding backend does not advertise wearable import support. Deploy the matching backend revision.");
  }
  return info;
}

export function consumerImportErrorMessage(error, stage) {
  const message = error?.message || "Unknown error";
  const status = Number(error?.httpStatus || 0);
  if (status === 404 && stage !== "availability check") {
    if (stage === "upload") return "The upload route was not found (HTTP 404) after the availability check. Check deployment routing and whether all backend replicas are running the same revision.";
    if (stage === "conversion job polling") return "The conversion job or status endpoint was not found (HTTP 404). Check Azure replica affinity, active revisions, and shared APP_DATA_DIR storage.";
    if (stage === "CSV retrieval") return "The converted CSV artifact was not found (HTTP 404). Check that all requests reach the same backend revision and shared job storage, and that the job has not expired.";
  }
  return message;
}

export const isConsumerExport = (file) => /\.(zip|fit)$/i.test(String(file?.name || file || ""));
export const isConsumerProxy = (file) => /^(fitbit|garmin)_activity_proxy(?:_[^.]+)?\.csv$/i.test(String(file?.name || file || "")) && !/_daily_qc\.csv$/i.test(String(file?.name || file || ""));
export const CONSUMER_UPLOAD_LIMIT = 100 * 1024 * 1024;
export const CONSUMER_UNSUPPORTED_METRICS = new Set(["sri", "sleep_midpoint", "tst", "waso", "sleep_efficiency", "pra", "par", "kra", "kar"]);

export function validFixedOffset(offset) {
  const m = /^([+-])(\d{2}):(\d{2})$/.exec(String(offset));
  return Boolean(m && Number(m[2]) <= 14 && Number(m[3]) <= 59 && (Number(m[2]) < 14 || Number(m[3]) === 0));
}

export function convertedFileName(name, utcOffset, index = 0) {
  if (!/^(fitbit_activity_proxy|garmin_activity_proxy_(observed|bounded))\.csv$/.test(name)) {
    throw new Error("The server did not return a recognized activity CSV.");
  }
  if (!validFixedOffset(utcOffset)) throw new Error("Invalid analysis time offset.");
  const clock = utcOffset.replace("+", "p").replace("-", "m").replace(":", "");
  return name.replace(/\.csv$/, `_utc_${clock}_${String(index + 1).padStart(2, "0")}.csv`);
}

export function validateConsumerDownload(url, kind) {
  if (!["activity", "coverage", "sensors"].includes(kind)) return false;
  return new RegExp(`^/api/jobs/[A-Za-z0-9_-]{8,128}/consumer-wearable/${kind}$`).test(String(url || ""));
}

export function downloadPreparedFile(file) {
  const url = URL.createObjectURL(file);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.name;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
