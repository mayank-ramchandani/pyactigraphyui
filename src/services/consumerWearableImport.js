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
  if (!["activity", "coverage"].includes(kind)) return false;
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
