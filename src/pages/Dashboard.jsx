import React, { useEffect, useMemo, useRef, useState } from "react";

import appConfig from "../config/appConfig.json";
import metricRegistry from "../config/metricRegistry.json";
import algorithmRegistry from "../config/algorithmRegistry.json";
import exportRegistry from "../config/exportRegistry.json";
import sharedParamRegistry from "../config/sharedParamRegistry.json";
import analysisFamilyRegistry from "../config/analysisFamilyRegistry.json";


import WorkflowSidebar from "../components/WorkflowSidebar";
import FileSelectionPanel from "../components/FileSelectionPanel";
import CsvMappingPanel from "../components/CsvMappingPanel";
import PreviewPanel from "../components/PreviewPanel";
import ActivityMappingPanel from "../components/ActivityMappingPanel";
import MetricsPanel from "../components/MetricsPanel";
import ResultsPanel from "../components/ResultsPanel";
import ExportPanel from "../components/ExportPanel";
import SupportFilesStep from "../components/SupportFilesStep";
import PreprocessingPanel from "../components/PreprocessingPanel";
import OtherSensorsPanel from "../components/OtherSensorsPanel";
import AuthBar from "../components/AuthBar";
import RunHistoryPanel from "../components/RunHistoryPanel";
import FeedbackButton from "../components/FeedbackButton";
import DocumentationPanel from "../components/DocumentationPanel";
import TermsOfUseContent from "../components/TermsOfUseContent";
import BrandLogo from "../components/BrandLogo";
import { InfoBubble } from "../components/RawSignalProcessingPanel";

import {
  getDefaultAlgorithm,
  getDefaultSelectedMetrics,
  getVisibleWorkflowSteps,
} from "../services/configUtils";
import { buildAnalysisPayload } from "../services/analysisConfigUtils";
import { supabase, supabaseConfigured } from "../services/supabaseClient";
import { buildFileEntries, fileSelectionKey, resolveFileSelection } from "../services/fileIdentityUtils";
import { recordingSignature, makeSession, restoreSession, makePreset, readPreset, mergePortableSettings, profileFromQc, requireCompatible, recordingFormat, PRESET_SCHEMA } from "../services/sessionState";
import { downloadBlob, makeSafeFilename } from "../services/exportUtils";
import { getRawSignalFileEligibility } from "../services/rawSignalEligibility";

import { isConsumerProxy, convertedFileName, validateConsumerDownload, CONSUMER_UNSUPPORTED_METRICS, CONSUMER_CONVERSION_PATH, checkConsumerImportBackend, consumerImportErrorMessage } from "../services/consumerWearableImport";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/";
const ENABLE_AUTH_RUNS = import.meta.env.VITE_ENABLE_AUTH_RUNS === "true";
const JOINED_PARTICIPANT_KEY = "__joined_participant__";

function buildApiUrl(path) {
  const base = API_BASE_URL.endsWith("/") ? API_BASE_URL : `${API_BASE_URL}/`;
  const cleanPath = path.startsWith("/") ? path.slice(1) : path;
  return `${base}${cleanPath}`;
}

function createRequestId() {
  try {
    return crypto.randomUUID();
  } catch (_error) {
    return `analysis-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
}

function postFormDataWithUploadProgress(url, formData, onUploadProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url, true);
    // Required for Azure Container Apps cookie-based session affinity when
    // the frontend and backend are hosted on different origins.
    xhr.withCredentials = true;

    xhr.upload.onprogress = (event) => {
      if (typeof onUploadProgress === "function" && event.lengthComputable) {
        onUploadProgress(event.loaded, event.total);
      }
    };

    xhr.onerror = () => reject(new Error("Network error while uploading the recording."));
    xhr.ontimeout = () => reject(new Error("The upload or analysis request timed out."));
    xhr.onabort = () => reject(new Error("The upload or analysis request was cancelled."));
    xhr.onload = () => {
      const responseText = xhr.responseText || "";
      const contentType = xhr.getResponseHeader("content-type") || "";
      resolve({
        ok: xhr.status >= 200 && xhr.status < 300,
        status: xhr.status,
        statusText: xhr.statusText,
        url,
        headers: {
          get: (name) => String(name || "").toLowerCase() === "content-type" ? contentType : null,
        },
        text: async () => responseText,
      });
    };

    xhr.send(formData);
  });
}

function getExtension(name) {
  const parts = name?.toLowerCase().split(".") || [];
  return parts.length > 1 ? `.${parts.pop()}` : "";
}

function createApiError(message, res, data = null) {
  const error = new Error(message);
  error.httpStatus = res?.status || null;
  error.diagnostics = data?.diagnostics || {
    schema_version: "client-transport-1.0",
    request_id: null,
    endpoint: res?.url || null,
    status: "failed",
    transport: {
      http_status: res?.status || null,
      status_text: res?.statusText || null,
      content_type: res?.headers?.get?.("content-type") || null,
      message,
    },
  };
  return error;
}

function clientFailureDiagnostics(error, file, endpoint) {
  const existing = error?.diagnostics || {};
  return {
    schema_version: existing.schema_version || "client-transport-1.0",
    request_id: existing.request_id || null,
    endpoint: existing.endpoint || endpoint,
    source_file_name: existing.source_file_name || file?.name || null,
    status: existing.status || "failed",
    started_at: existing.started_at || new Date().toISOString(),
    finished_at: new Date().toISOString(),
    total_duration_seconds: existing.total_duration_seconds ?? null,
    error: existing.error || null,
    input_file: existing.input_file || {
      file_name: file?.name || null,
      extension: getExtension(file?.name),
      size_bytes: file?.size ?? null,
      size_mb: file?.size != null ? Number((file.size / (1024 * 1024)).toFixed(3)) : null,
      content_type: file?.type || null,
      sha256: null,
      sha256_status: "not_calculated_in_browser",
    },
    recording: existing.recording || {},
    stages: existing.stages || [],
    events: existing.events || [],
    environment: existing.environment || { browser: navigator.userAgent },
    transport: {
      ...(existing.transport || {}),
      endpoint,
      file_name: file?.name || null,
      file_size_mb: file?.size != null ? Number((file.size / (1024 * 1024)).toFixed(3)) : null,
      message: error?.message || "Request failed before structured backend diagnostics were returned.",
    },
  };
}

export default function Dashboard() {
  const [currentStep, setCurrentStep] = useState("1");
  const [documentationOpen, setDocumentationOpen] = useState(false);
  const [termsOpen, setTermsOpen] = useState(false);
  const [maxUnlockedStep, setMaxUnlockedStep] = useState("1");
  const [visitedSteps, setVisitedSteps] = useState(["1"]);
  const workflowContentRef = useRef(null);
  const previousStepRef = useRef("1");
  // Prevent a preview requested with obsolete filtering/mapping settings from
  // repainting the chart after the user has changed those settings.
  const activityPreviewRequestVersionRef = useRef(0);

  const [uploadedFiles, setUploadedFiles] = useState({
    actigraphy: [],
    masking: [],
    sleepDiary: [],
    light: [],
    temperature: [],
    startStop: [],
  });

  const [selectedPreviewFile, setSelectedPreviewFile] = useState("");
  const [selectedLightPreviewFile, setSelectedLightPreviewFile] = useState("");
  const [selectedAnalysisFileNames, setSelectedAnalysisFileNames] = useState([]);
  const [initialQcByFile, setInitialQcByFile] = useState({});
  const [initialQcLoadingByFile, setInitialQcLoadingByFile] = useState({});
  const [initialQcErrorByFile, setInitialQcErrorByFile] = useState({});
  const initialQcRequestedRef = useRef(new Set());

  const [analysisMode, setAnalysisMode] = useState("standard");
  const [participantFileMode, setParticipantFileMode] = useState("separate");
  const [analysisScope, setAnalysisScope] = useState("metric");
  const [selectedFamilies, setSelectedFamilies] = useState(() =>
    (analysisFamilyRegistry.families || []).filter((family) => !family.planned).map((family) => family.id)
  );
  const [fileError, setFileError] = useState("");
  const [consumerImportBusy, setConsumerImportBusy] = useState(false);
  const [consumerImportProgress, setConsumerImportProgress] = useState("");
  const [consumerImportReports, setConsumerImportReports] = useState([]);
  const consumerImportRef = useRef(false);

  const [previewLoaded, setPreviewLoaded] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const [previewData, setPreviewData] = useState(null);
  const [activityPreviewByFile, setActivityPreviewByFile] = useState({});

  const [lightPreviewLoaded, setLightPreviewLoaded] = useState(false);
  const [lightPreviewData, setLightPreviewData] = useState(null);

  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState("");
  const [analysisProgress, setAnalysisProgress] = useState({
    phase: "",
    current: 0,
    total: 0,
    percent: 0,
    filePercent: 0,
    detail: "",
    requestId: null,
  });

  const [selectedMetrics, setSelectedMetrics] = useState(
    getDefaultSelectedMetrics(metricRegistry)
  );
  const [selectedAlgorithm, setSelectedAlgorithm] = useState(
    getDefaultAlgorithm(algorithmRegistry)
  );

  const [sharedValues, setSharedValues] = useState({});
  const [metricOverrides, setMetricOverrides] = useState({});
  const [algorithmParams, setAlgorithmParams] = useState({});
  const [sleepWindowSettings, setSleepWindowSettings] = useState({
    estimateWithoutDiary: true,
    method: "roenneberg_aot",
    minRestWindowHours: 3,
    maxRestWindowHours: 14,
    crespoParams: {
      mode: "default",
      zeta: 15,
      zeta_r: 30,
      zeta_a: 2,
      t: 0.33,
      alpha: "8h",
      beta: "1h",
      estimate_zeta: false,
      seq_length_max: 100,
      verbose: false,
    },
    roennebergParams: {
      mode: "default",
      trend_period: "24h",
      min_trend_period: "12h",
      threshold: 0.15,
      min_seed_period: "30Min",
      max_test_period: "12h",
      r_consec_below: "30Min",
      rsfreq: "",
    },
  });

  const [supportFileSettings, setSupportFileSettings] = useState({
    startStop: { apply: true, manualIntervals: [] },
    masking: {
      apply: true,
      manualIntervals: [],
      respectNonwear: true,
      customizeDataQualityThresholds: false,
      validDayWindowMode: "calendar_day",
      minimumValidHoursPerDay: 16,
      minimumValidDaysForRhythm: 2,
      minimumSleepWindowCoverage: 0.8,
    },
    sleepDiary: { apply: true, manualIntervals: [] },
  });
  const [analysisWindowSettings, setAnalysisWindowSettings] = useState({
    mode: "full",
    intervalPreset: "manual",
    specificDays: [],
    dailyStartTime: "",
    dailyStopTime: "",
    manualIntervals: [],
  });

  const [selectedLightMetrics, setSelectedLightMetrics] = useState(["exposure_level"]);
  const [lightMetricSettings, setLightMetricSettings] = useState({
    channel: "",
    thresholdLux: "",
    startTime: "",
    stopTime: "",
    bins: "24h",
    agg: "mean",
    aggFuncs: "mean,median,sum,std,min,max",
    outputFormat: "minute",
    lmxLength: "5h",
    lowest: true,
    binarizeMetric: false,
  });
  const [lightResults, setLightResults] = useState({});
  const [lightAnalysisError, setLightAnalysisError] = useState("");

  const [activityChannel, setActivityChannel] = useState("VM");
  const [previewActivityMapping, setPreviewActivityMapping] = useState("auto");
  const [activityMapping, setActivityMapping] = useState("auto");
  const [activitySignalSettings, setActivitySignalSettings] = useState({
    nonwearMethod: "van_hees",
    countInputConfirmed: false,
    thresholdMethod: "adaptive",
    thresholdMg: 4,
    epochSeconds: 30,
  });
  // A custom raw-signal pipeline has one scientific activity basis for both
  // preview plots and downstream analysis; the independent preview selector is
  // retained only for standard (non-custom) processing.
  const customRawProcessingEnabled = getRawSignalFileEligibility(uploadedFiles.actigraphy).eligible
    && Boolean(activitySignalSettings.rawSignal?.enabled);
  const effectivePreviewActivityMapping = customRawProcessingEnabled ? activityMapping : previewActivityMapping;
  const [activityTransform, setActivityTransform] = useState("none");
  const [lightTransform, setLightTransform] = useState("none");

  const [csvMapping, setCsvMapping] = useState({
    timestamp_col: "",
    time_col: "",
    x_col: "", y_col: "", z_col: "", acceleration_unit: "",
    activity_col: "",
    light_col: "",
    temperature_col: "",
    nonwear_col: "",
  });
  const [csvSeparator, setCsvSeparator] = useState(",");
  const [showManualMapping, setShowManualMapping] = useState(false);

  const [exportPreferences, setExportPreferences] = useState({ daily: true, aggregate: true });
  const [resultsGenerated, setResultsGenerated] = useState(false);
  const [selectedResultMetric, setSelectedResultMetric] = useState("");
  const [qcWarnings, setQcWarnings] = useState([]);
  const [summaryResults, setSummaryResults] = useState({});
  const [supportFileSummary, setSupportFileSummary] = useState(null);
  const [dataQuality, setDataQuality] = useState(null);
  const [multiFileResults, setMultiFileResults] = useState([]);
  const [processedActivityDownloadState, setProcessedActivityDownloadState] = useState({ status: "idle" });
  const [currentUser, setCurrentUser] = useState(null);
  const [runSaveStatus, setRunSaveStatus] = useState("");
  const [runHistoryRefresh, setRunHistoryRefresh] = useState(0);

  const actigraphyFiles = uploadedFiles.actigraphy || [];
  const containsConsumerProxy = actigraphyFiles.some(isConsumerProxy);
  const lightFiles = uploadedFiles.light || [];
  const joinedParticipantMode = participantFileMode === "join" && actigraphyFiles.length > 1;
  const joinedParticipantLabel = joinedParticipantMode
    ? `Joined participant (${actigraphyFiles.length} files)`
    : "";

  const actigraphySelection = resolveFileSelection(actigraphyFiles, selectedPreviewFile);
  const actigraphyFile = joinedParticipantMode ? actigraphyFiles[0] || null : actigraphySelection?.file || null;

  const requestedLightSelection = selectedLightPreviewFile
    ? resolveFileSelection(lightFiles, selectedLightPreviewFile)
    : null;
  const participantLightFiles = joinedParticipantMode
    ? (lightFiles.length > 0 ? lightFiles : actigraphyFiles)
    : [];
  const requestedLightFile = joinedParticipantMode
    ? participantLightFiles[0] || null
    : requestedLightSelection?.file || actigraphyFile || lightFiles[0] || null;
  const lightFile = requestedLightFile;
  const lightAdditionalFiles = joinedParticipantMode ? participantLightFiles.slice(1) : [];
  const lightFileKey = joinedParticipantMode
    ? JOINED_PARTICIPANT_KEY
    : requestedLightSelection?.key ||
      actigraphySelection?.key ||
      (lightFiles[0] ? fileSelectionKey(lightFiles[0], 0) : "");
  const lightInspectionMatchesSelection =
    Boolean(lightFile) &&
    (joinedParticipantMode
      ? lightPreviewData?.light_preview_file_key === JOINED_PARTICIPANT_KEY || Boolean(lightPreviewData?.participant_join?.joined)
      : lightPreviewData?.light_preview_file_key
        ? lightPreviewData.light_preview_file_key === lightFileKey
        : lightPreviewData?.light_preview_file_name === lightFile.name) &&
    Boolean(lightPreviewData?.light_detection?.inspected);
  const selectedFileHasNoLight =
    lightInspectionMatchesSelection &&
    lightPreviewData?.light_detection?.available === false;
  const lightSourceMessage = selectedFileHasNoLight
    ? lightPreviewData?.message ||
      "This file contains no embedded light measurements. Light preview and metrics will be skipped."
    : "";
  const lightMetricFile = selectedFileHasNoLight ? null : lightFile;

  const selectedAnalysisFiles = useMemo(() => {
    if (!actigraphyFiles.length) return [];
    if (participantFileMode === "join" && actigraphyFiles.length > 1) return actigraphyFiles;
    const selectedNames = new Set(selectedAnalysisFileNames || []);
    return actigraphyFiles.filter((file) => selectedNames.has(file.name));
  }, [actigraphyFiles, participantFileMode, selectedAnalysisFileNames]);

  useEffect(() => {
    if (!actigraphyFiles.length) {
      setSelectedAnalysisFileNames([]);
      return;
    }
    setSelectedAnalysisFileNames((prev) => {
      const available = new Set(actigraphyFiles.map((file) => file.name));
      const kept = (prev || []).filter((name) => available.has(name));
      return kept.length ? kept : actigraphyFiles.map((file) => file.name);
    });
  }, [actigraphyFiles]);

  useEffect(() => {
    if (previousStepRef.current === currentStep) return;
    previousStepRef.current = currentStep;

    const frame = window.requestAnimationFrame(() => {
      workflowContentRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });

    return () => window.cancelAnimationFrame(frame);
  }, [currentStep]);

  useEffect(() => {
    if (!actigraphyFiles.length) {
      setMaxUnlockedStep("1");
      setVisitedSteps(["1"]);
      if (currentStep !== "1") setCurrentStep("1");
      return;
    }

    setMaxUnlockedStep(resultsGenerated ? "10" : "9");
    if (!resultsGenerated && currentStep === "10") setCurrentStep("9");
  }, [actigraphyFiles.length, currentStep, resultsGenerated]);

  const workflowSteps = useMemo(
    () =>
      getVisibleWorkflowSteps(appConfig, {
        enableCleaning: true,
        enableDiary: true,
      }),
    []
  );

  const currentStepIndex = workflowSteps.findIndex((step) => step.id === currentStep);

  const familyMetricIds = useMemo(() => {
    const familyLookup = Object.fromEntries(
      (analysisFamilyRegistry.families || []).map((family) => [family.id, family.metrics || []])
    );
    const merged = new Set();
    selectedFamilies.forEach((familyId) => {
      (familyLookup[familyId] || []).forEach((metricId) => merged.add(metricId));
    });
    return [...merged];
  }, [selectedFamilies]);

  const resolvedSelectedMetrics = useMemo(() => {
    const ids = analysisScope === "family" ? familyMetricIds : analysisMode === "standard" ? getDefaultSelectedMetrics(metricRegistry) : selectedMetrics;
    return containsConsumerProxy ? ids.filter(id => !CONSUMER_UNSUPPORTED_METRICS.has(id)) : ids;
  }, [analysisMode, analysisScope, familyMetricIds, selectedMetrics, containsConsumerProxy]);

  const resolvedAnalysisConfig = useMemo(
    () => ({
      ...buildAnalysisPayload({
        metricRegistry,
        sharedRegistry: sharedParamRegistry,
        algorithmRegistry,
        analysisFamilyRegistry,
        selectedMetrics: containsConsumerProxy ? selectedMetrics.filter(id => !CONSUMER_UNSUPPORTED_METRICS.has(id)) : selectedMetrics,
        selectedFamilies: containsConsumerProxy ? selectedFamilies.filter(id => !["sleep", "fragmentation"].includes(id)) : selectedFamilies,
        analysisScope,
        selectedAlgorithm: containsConsumerProxy ? null : selectedAlgorithm,
        sharedValues: containsConsumerProxy ? { ...sharedValues, activity_binarize: false, activity_threshold: 0 } : sharedValues,
        metricOverrides: containsConsumerProxy ? Object.fromEntries(metricRegistry.metrics.map(metric => [metric.id, { ...metricOverrides[metric.id], binarize: false, threshold: 0 }])) : metricOverrides,
        algorithmParams,
      }),
      sleepWindowSettings,
      supportFileSettings,
      analysisWindowSettings,
      activitySignalSettings,
      lightAnalysisSettings: {
        selectedLightMetrics,
        lightMetricSettings,
      },
      futureSensorAttachments: {
        temperatureAndOther: (uploadedFiles.temperature || []).map((file) => ({
          name: file.name,
          sizeBytes: file.size,
          contentType: file.type || null,
          lastModified: file.lastModified || null,
        })),
        analysisStatus: "not_implemented",
      },
    }),
    [
      containsConsumerProxy,
      selectedMetrics,
      selectedFamilies,
      analysisScope,
      selectedAlgorithm,
      sharedValues,
      metricOverrides,
      algorithmParams,
      sleepWindowSettings,
      supportFileSettings,
      analysisWindowSettings,
      activitySignalSettings,
      selectedLightMetrics,
      lightMetricSettings,
      uploadedFiles.temperature,
    ]
  );

  const setProgressStage = (phase, current, total) => {
    const safeTotal = Math.max(1, Number(total) || 1);
    const safeCurrent = Math.min(Math.max(0, Number(current) || 0), safeTotal);
    setAnalysisProgress((previous) => ({
      ...previous,
      phase,
      current: safeCurrent,
      total: safeTotal,
      percent: Math.round((safeCurrent / safeTotal) * 100),
      filePercent: Math.round((safeCurrent / safeTotal) * 100),
      detail: "",
    }));
  };

  const parseJsonResponse = async (res) => {
    const text = await res.text();
    const contentType = res.headers.get("content-type") || "";

    if (!text) {
      const error = createApiError(`Empty response from server (${res.status})`, res);
      error.diagnostics.transport.response_preview = "";
      throw error;
    }

    const looksLikeJson = contentType.includes("application/json") || /^[\s\r\n]*[\[{]/.test(text);

    if (!looksLikeJson) {
      const serverMessage = text
        .replace(/<script[\s\S]*?<\/script>/gi, " ")
        .replace(/<style[\s\S]*?<\/style>/gi, " ")
        .replace(/<[^>]+>/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 1000);

      const message =
        `Server returned ${res.status} ${res.statusText || "non-JSON response"} instead of JSON. ` +
        `This usually means the upload was rejected, the backend ran out of memory, or the request timed out.` +
        (serverMessage ? ` Server message: ${serverMessage}` : "");
      const error = createApiError(message, res);
      error.diagnostics.transport.response_preview = serverMessage;
      error.diagnostics.transport.response_length = text.length;
      throw error;
    }

    try {
      return JSON.parse(text);
    } catch (parseError) {
      const message =
        `Server response was not valid JSON (${res.status}). ` +
        `This can happen when a large raw file crashes the backend during conversion or analysis.`;
      const error = createApiError(message, res);
      error.diagnostics.transport.response_preview = text.slice(0, 1000);
      error.diagnostics.transport.parse_error = parseError.message;
      throw error;
    }
  };

  const waitForBackgroundJob = async (jobId, onUpdate = null, acceptedRuntime = null) => {
    const startedAt = Date.now();
    const maxWaitMs = 6 * 60 * 60 * 1000;
    const discoveryGraceMs = 60 * 1000;
    let consecutivePollFailures = 0;
    let lastMissingJobPayload = null;

    while (Date.now() - startedAt < maxWaitMs) {
      try {
        const statusResponse = await fetch(buildApiUrl(`api/jobs/${encodeURIComponent(jobId)}`), {
          cache: "no-store",
          credentials: "include",
        });
        const statusData = await parseJsonResponse(statusResponse);
        if (!statusResponse.ok) {
          if (
            statusResponse.status === 404 &&
            statusData?.code === "background_job_not_found" &&
            Date.now() - startedAt < discoveryGraceMs
          ) {
            // A different replica/revision may answer one poll. Keep trying
            // long enough for affinity/routing to settle instead of discarding
            // a job which is still processing successfully elsewhere.
            lastMissingJobPayload = statusData;
            consecutivePollFailures = 0;
            await new Promise((resolve) => window.setTimeout(resolve, 1000));
            continue;
          }
          if (statusResponse.status === 404 && statusData?.code === "background_job_not_found") {
            const accepted = acceptedRuntime || {};
            const polled = statusData?.runtime || lastMissingJobPayload?.runtime || {};
            const acceptedLocation = [accepted.revision, accepted.replica].filter(Boolean).join(" / ");
            const polledLocation = [polled.revision, polled.replica].filter(Boolean).join(" / ");
            const locationDetail =
              acceptedLocation || polledLocation
                ? ` Upload accepted by ${acceptedLocation || "an unknown instance"}; polling reached ${polledLocation || "an unknown instance"}.`
                : "";
            const error = createApiError(
              `Background job state was lost or is stored on another backend replica.${locationDetail} ` +
                "Use one active revision and one replica, or mount shared persistent storage at APP_DATA_DIR.",
              statusResponse,
              statusData
            );
            error.backgroundJobTerminal = true;
            throw error;
          }
          throw createApiError(statusData?.detail || "Could not read background job status.", statusResponse, statusData);
        }
        consecutivePollFailures = 0;
        if (typeof onUpdate === "function") onUpdate(statusData);

        if (statusData.status === "completed") {
          const resultStatus = Number(statusData.result_http_status || 200);
          const result = statusData.result || {};
          if (resultStatus < 200 || resultStatus >= 400) {
            const error = new Error(result?.detail || "Background processing returned an error.");
            error.httpStatus = resultStatus;
            error.diagnostics = result?.diagnostics || null;
            error.backgroundJobTerminal = true;
            throw error;
          }
          return result;
        }

        if (statusData.status === "failed") {
          const result = statusData.result || {};
          const error = new Error(result?.detail || statusData.message || "Background processing failed.");
          error.httpStatus = Number(statusData.result_http_status || 500);
          error.diagnostics = result?.diagnostics || null;
          error.backgroundJobTerminal = true;
          throw error;
        }
      } catch (error) {
        // A transient polling failure should not discard a job that is still
        // running successfully in the container.
        const pollStatus = Number(error?.httpStatus || 0);
        if (error?.backgroundJobTerminal || (pollStatus >= 400 && pollStatus < 500)) throw error;
        consecutivePollFailures += 1;
        if (consecutivePollFailures >= 8) throw error;
      }

      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }

    throw new Error("Background processing exceeded the six-hour job wait limit.");
  };

  const runBackgroundFormJob = async ({
    path,
    formData,
    jobId,
    onUploadProgress = null,
    onUpdate = null,
    onAccepted = null,
  }) => {
    if (!formData.has("jobId")) formData.append("jobId", jobId);
    let startResponse;

    try {
      startResponse = await postFormDataWithUploadProgress(
        buildApiUrl(path),
        formData,
        onUploadProgress
      );
      const startData = await parseJsonResponse(startResponse);
      if (!startResponse.ok) {
        throw createApiError(startData?.detail || "Could not start background processing.", startResponse, startData);
      }
      if (typeof onAccepted === "function") onAccepted(startData);
      return waitForBackgroundJob(startData.job_id || jobId, onUpdate, startData.runtime || null);
    } catch (error) {
      // If ingress closed exactly as the upload completed, the server may still
      // have accepted the known client-generated job ID. Recover by polling it.
      if ([503, 504].includes(Number(error?.httpStatus))) {
        try {
          const recoveryResponse = await fetch(buildApiUrl(`api/jobs/${encodeURIComponent(jobId)}`), {
            cache: "no-store",
            credentials: "include",
          });
          if (recoveryResponse.ok) {
            if (typeof onAccepted === "function") onAccepted({ job_id: jobId });
            return waitForBackgroundJob(jobId, onUpdate);
          }
        } catch (_recoveryError) {
          // Preserve the original transport error when no job was created.
        }
      }
      throw error;
    }
  };

  useEffect(() => {
    if (currentStep !== "2" || !actigraphyFiles.length) return undefined;

    let cancelled = false;
    const entries = joinedParticipantMode
      ? [{ key: JOINED_PARTICIPANT_KEY, file: actigraphyFiles[0], joinedFiles: actigraphyFiles }]
      : buildFileEntries(actigraphyFiles);

    const inspectFilesSequentially = async () => {
      for (const entry of entries) {
        if (cancelled) return;
        const filesForEntry = entry.joinedFiles || [entry.file];
        const fileSignature = filesForEntry.map((file) => `${file.name}:${file.size}:${file.lastModified || 0}`).join("|");
        const requestToken = `${entry.key}:${fileSignature}:${activityMapping}:${JSON.stringify(activitySignalSettings)}:${showManualMapping ? JSON.stringify(csvMapping) : "native"}:${csvSeparator}`;
        if (initialQcRequestedRef.current.has(requestToken)) continue;
        initialQcRequestedRef.current.add(requestToken);
        setInitialQcLoadingByFile((previous) => ({ ...previous, [entry.key]: true }));
        setInitialQcErrorByFile((previous) => ({ ...previous, [entry.key]: "" }));

        try {
          const formData = new FormData();
          formData.append("file", filesForEntry[0]);
          filesForEntry.slice(1).forEach((file) => formData.append("additionalFiles", file));
          formData.append("activityMapping", activityMapping);
          formData.append("activitySignalSettings", JSON.stringify(activitySignalSettings));
          formData.append("csvMapping", JSON.stringify(showManualMapping ? csvMapping : {}));
          formData.append("csvSeparator", csvSeparator);
          const data = await runBackgroundFormJob({
            path: "api/jobs/qc/initial",
            formData,
            jobId: createRequestId(),
          });
          if (!cancelled) {
            setInitialQcByFile((previous) => ({
              ...previous,
              [entry.key]: {
                ...data,
                source_file_name: joinedParticipantMode ? joinedParticipantLabel : entry.file.name,
              },
            }));
          }
        } catch (error) {
          initialQcRequestedRef.current.delete(requestToken);
          if (!cancelled) {
            setInitialQcErrorByFile((previous) => ({
              ...previous,
              [entry.key]: error?.message || "Initial data-coverage QC could not be completed.",
            }));
          }
        } finally {
          if (cancelled) initialQcRequestedRef.current.delete(requestToken);
          if (!cancelled) {
            setInitialQcLoadingByFile((previous) => ({ ...previous, [entry.key]: false }));
          }
        }
      }
    };

    void inspectFilesSequentially();
    return () => {
      cancelled = true;
    };
  }, [currentStep, actigraphyFiles, joinedParticipantMode, joinedParticipantLabel, activityMapping, activitySignalSettings, showManualMapping, csvMapping, csvSeparator]);

  const goToStep = (stepId) => {
    if (consumerImportRef.current) return;
    if (Number(stepId) <= Number(maxUnlockedStep)) {
      const resolvedStepId = String(stepId);
      setCurrentStep(resolvedStepId);
      setVisitedSteps((previous) => Array.from(new Set([...(previous || []), resolvedStepId])));
    }
  };

  const unlockStep = (stepId) => {
    const n = Number(stepId);
    if (n > Number(maxUnlockedStep)) {
      setMaxUnlockedStep(String(n));
    }
  };

  const unlockAndGoToStep = (stepId) => {
    const resolvedStepId = String(stepId);
    unlockStep(resolvedStepId);
    setCurrentStep(resolvedStepId);
    setVisitedSteps((previous) => Array.from(new Set([...(previous || []), resolvedStepId])));
  };

  const goPrevious = () => {
    if (currentStepIndex > 0) {
      const prev = workflowSteps[currentStepIndex - 1];
      goToStep(prev.id);
    }
  };

  const resetPreviewAndResults = (preserveWindows = false) => {
    activityPreviewRequestVersionRef.current += 1;
    setPreviewLoading(false);
    setPreviewLoaded(false);
    setPreviewData(null);
    setActivityPreviewByFile({});
    setLightPreviewLoaded(false);
    setLightPreviewData(null);
    setPreviewError("");
    setResultsGenerated(false);
    setSummaryResults({});
    setMultiFileResults([]);
    setProcessedActivityDownloadState({ status: "idle" });
    setQcWarnings([]);
    setAnalysisError("");
    setLightAnalysisError("");
    setLightResults({});
    setSupportFileSummary(null);
    setDataQuality(null);
    if (!preserveWindows) setAnalysisWindowSettings({
      mode: "full",
      intervalPreset: "manual",
      specificDays: [],
      dailyStartTime: "",
      dailyStopTime: "",
      manualIntervals: [],
    });
  };

  const handlePreviewActivityMappingChange = (nextMapping) => {
    activityPreviewRequestVersionRef.current += 1;
    setPreviewLoading(false);
    setPreviewActivityMapping(nextMapping);
    setPreviewLoaded(false);
    setPreviewData(null);
    setActivityPreviewByFile({});
    setPreviewError("");
  };

  const handlePreviewFileSelectionChange = (nextSelection) => {
    activityPreviewRequestVersionRef.current += 1;
    setPreviewLoading(false);
    setSelectedPreviewFile(nextSelection);
    const entry = resolveFileSelection(actigraphyFiles, nextSelection);
    const cached =
      activityPreviewByFile[nextSelection] ||
      (!String(nextSelection || "").startsWith("upload-") && entry
        ? activityPreviewByFile[entry.file?.name]
        : null);
    setPreviewData(cached || null);
    setPreviewLoaded(Boolean(cached));
    setLightPreviewLoaded(false);
    setLightPreviewData(null);
    setPreviewError("");
  };

  const handleLightPreviewFileSelectionChange = (nextSelection) => {
    setSelectedLightPreviewFile(nextSelection);
    setLightPreviewLoaded(false);
    setLightPreviewData(null);
    setPreviewError("");
  };

  const handleActivityMappingChange = (nextMapping) => {
    activityPreviewRequestVersionRef.current += 1;
    setPreviewLoading(false);
    setActivityMapping(nextMapping);
    setPreviewActivityMapping(nextMapping);
    if (nextMapping === "zcm") {
      setActivitySignalSettings((previous) => ({ ...previous, thresholdMethod: joinedParticipantMode ? "fixed" : previous.thresholdMethod, thresholdMg: 4 }));
    } else if (nextMapping === "tat") {
      setActivitySignalSettings((previous) => ({ ...previous, thresholdMethod: joinedParticipantMode ? "fixed" : previous.thresholdMethod, thresholdMg: 150 }));
    }
    setPreviewLoaded(false);
    setPreviewData(null);
    setActivityPreviewByFile({});
    setResultsGenerated(false);
    setSummaryResults({});
    setMultiFileResults([]);
    setAnalysisError("");
    setInitialQcByFile({});
    setInitialQcErrorByFile({});
    initialQcRequestedRef.current = new Set();
  };

  const handleParticipantFileModeChange = (nextMode) => {
    if (containsConsumerProxy && nextMode === "join") return;
    const resolvedMode = nextMode === "join" ? "join" : "separate";
    setParticipantFileMode(resolvedMode);
    if (resolvedMode === "join") {
      if (["zcm", "tat"].includes(activityMapping)) {
        setActivitySignalSettings((previous) => ({ ...previous, thresholdMethod: "fixed" }));
      }
      setSelectedAnalysisFileNames(actigraphyFiles.map((file) => file.name));
      setSelectedPreviewFile(actigraphyFiles.length > 1 ? JOINED_PARTICIPANT_KEY : (actigraphyFiles[0] ? fileSelectionKey(actigraphyFiles[0], 0) : ""));
      setSelectedLightPreviewFile("");
    } else {
      setSelectedPreviewFile(actigraphyFiles[0] ? fileSelectionKey(actigraphyFiles[0], 0) : "");
      setSelectedLightPreviewFile(lightFiles[0] ? fileSelectionKey(lightFiles[0], 0) : "");
    }
    setInitialQcByFile({});
    setInitialQcLoadingByFile({});
    setInitialQcErrorByFile({});
    initialQcRequestedRef.current = new Set();
    setSupportFileSettings((previous) => ({
      ...previous,
      startStop: { ...(previous.startStop || {}), manualIntervals: [] },
      masking: { ...(previous.masking || {}), manualIntervals: [] },
      sleepDiary: { ...(previous.sleepDiary || {}), manualIntervals: [] },
    }));
    setAnalysisWindowSettings((previous) => ({ ...previous, manualIntervals: [] }));
    resetPreviewAndResults();
  };

  const sessionSetters = {analysisMode:setAnalysisMode, participantFileMode:setParticipantFileMode, analysisScope:setAnalysisScope, selectedFamilies:setSelectedFamilies, selectedMetrics:setSelectedMetrics, selectedAlgorithm:setSelectedAlgorithm, sharedValues:setSharedValues, metricOverrides:setMetricOverrides, algorithmParams:setAlgorithmParams, sleepWindowSettings:setSleepWindowSettings, supportFileSettings:setSupportFileSettings, analysisWindowSettings:setAnalysisWindowSettings, selectedLightMetrics:setSelectedLightMetrics, lightMetricSettings:setLightMetricSettings, activityChannel:setActivityChannel, previewActivityMapping:setPreviewActivityMapping, activityMapping:setActivityMapping, activitySignalSettings:setActivitySignalSettings, activityTransform:setActivityTransform, lightTransform:setLightTransform, csvMapping:setCsvMapping, csvSeparator:setCsvSeparator, showManualMapping:setShowManualMapping, exportPreferences:setExportPreferences, selectedAnalysisFileNames:setSelectedAnalysisFileNames};
  const sessionSettings = {analysisMode,participantFileMode,analysisScope,selectedFamilies,selectedMetrics,selectedAlgorithm,sharedValues,metricOverrides,algorithmParams,sleepWindowSettings,supportFileSettings,analysisWindowSettings,selectedLightMetrics,lightMetricSettings,activityChannel,previewActivityMapping,activityMapping,activitySignalSettings,activityTransform,lightTransform,csvMapping,csvSeparator,showManualMapping,exportPreferences,selectedAnalysisFileNames};
  const sessionsRef = useRef(new Map());
  const [sessionMessage, setSessionMessage] = useState("");
  const [sessionBusy, setSessionBusy] = useState(false);
  const [includeParticipantData, setIncludeParticipantData] = useState(false);
  const sessionInputRef = useRef(null);
  const sessionOperationRef = useRef(false);
  const latestSessionRef = useRef(null);
  latestSessionRef.current = { uploadedFiles, settingsJson: JSON.stringify(sessionSettings), analysisLoading, previewLoading };
  const registries = {
    metrics: (metricRegistry.metrics || []).map(item => item.id),
    algorithms: (algorithmRegistry.algorithms || []).map(item => item.id),
    families: (analysisFamilyRegistry.families || []).map(item => item.id),
  };
  const ensureUnchanged = (snapshot) => {
    const now = latestSessionRef.current;
    if (now.uploadedFiles !== snapshot.uploadedFiles || now.settingsJson !== snapshot.settingsJson || now.analysisLoading || now.previewLoading) {
      throw new Error("Recordings or settings changed during verification. Please try again; no configuration was applied.");
    }
  };
  const clearSessionResults = () => {
    resetPreviewAndResults(true);
    setDataQuality(null);
    setInitialQcByFile({});
    setInitialQcErrorByFile({});
    setInitialQcLoadingByFile({});
    initialQcRequestedRef.current = new Set();
  };
  const applySession = (settings, support, recordings) => {
    if (recordings.some(isConsumerProxy)) {
      settings = { ...settings, activityMapping: "original", previewActivityMapping: "original",
        participantFileMode: "separate", showManualMapping: false, csvSeparator: ",", activityTransform: "none",
        activitySignalSettings: { ...settings.activitySignalSettings, epochSeconds: 60,
          nonwearMethod: "none", countInputConfirmed: false, rawSignal: { ...settings.activitySignalSettings?.rawSignal, enabled: false } } };
    }
    for (const [key, setter] of Object.entries(sessionSetters)) if (Object.prototype.hasOwnProperty.call(settings,key)) setter(settings[key]);
    setUploadedFiles({...support,actigraphy:recordings});
    setSelectedPreviewFile(settings.participantFileMode === "join" && recordings.length > 1 ? JOINED_PARTICIPANT_KEY : fileSelectionKey(recordings[0],0));
    setSelectedLightPreviewFile("");
    setMaxUnlockedStep("9");
  };
  // Inspect every recording independently, even in joined mode. Use the saved
  // CSV mapping and signal configuration so the detected basis is comparable.
  const inspectSettingsProfiles = async (recordings, settings, snapshot) => {
    const profiles = [];
    for (let index = 0; index < recordings.length; index += 1) {
      ensureUnchanged(snapshot);
      setSessionMessage(`Verifying recording ${index + 1} of ${recordings.length} (format, input frequency and activity basis)…`);
      const formData = new FormData();
      formData.append("file", recordings[index]);
      formData.append("activityMapping", settings.activityMapping);
      formData.append("activitySignalSettings", JSON.stringify(settings.activitySignalSettings));
      formData.append("csvMapping", JSON.stringify(settings.showManualMapping ? settings.csvMapping : {}));
      formData.append("csvSeparator", settings.csvSeparator);
      const qc = await runBackgroundFormJob({path:"api/jobs/qc/initial", formData, jobId:createRequestId()});
      ensureUnchanged(snapshot);
      profiles.push(profileFromQc(recordings[index], qc));
    }
    return profiles;
  };
  const runSessionOperation = async operation => {
    if (sessionOperationRef.current || analysisLoading || previewLoading || !actigraphyFiles.length) return;
    sessionOperationRef.current = true;
    setSessionBusy(true);
    const snapshot = latestSessionRef.current;
    try { await operation(snapshot); }
    catch (error) { setSessionMessage(error?.message || "Could not process the settings file."); }
    finally { sessionOperationRef.current = false; setSessionBusy(false); }
  };
  const saveSessionFile = () => runSessionOperation(async snapshot => {
    if (includeParticipantData) {
      if (!window.confirm("Include participant-specific timestamps, file identifiers, diaries, masks and other support files in an unencrypted download? Store it securely and use it only with the original recordings.")) return;
      const session = await makeSession(uploadedFiles, sessionSettings, registries);
      ensureUnchanged(snapshot);
      downloadBlob(JSON.stringify(session,null,2),"ActiLab_session.json","application/json");
      setSessionMessage("Full session downloaded. Keep it securely with the original recordings.");
    } else {
      const formats = new Set(actigraphyFiles.map(recordingFormat));
      if (formats.size !== 1) throw new Error("A reusable settings file requires recordings of the same format and input frequency. Save separate protocols for different formats.");
      const profiles = await inspectSettingsProfiles(actigraphyFiles, sessionSettings, snapshot);
      const preset = makePreset(sessionSettings, profiles, registries);
      ensureUnchanged(snapshot);
      if ((preset.manualWindowOmitted || preset.omittedMetricStarts) && !window.confirm("Portable settings omit absolute analysis windows and participant-specific metric start dates. The exported protocol will use whole-file mode if manual windows were selected, and omitted metric starts will reset. Continue?")) { setSessionMessage("Settings download cancelled."); return; }
      downloadBlob(JSON.stringify(preset,null,2),"ActiLab_analysis_settings.json","application/json");
      setSessionMessage(`Reusable analysis settings downloaded (${preset.compatibility.format.toUpperCase()}, ${Number(preset.compatibility.rate_hz.toPrecision(6))} Hz ${preset.compatibility.rate_kind === "native" ? "native" : "input epoch"}). Participant-specific files and intervals were omitted.${preset.manualWindowOmitted ? " Manual analysis windows were omitted; whole-file mode will be restored." : ""}${preset.omittedMetricStarts ? " Absolute metric start dates were omitted." : ""}`);
    }
  });
  const importSessionFile = file => runSessionOperation(async snapshot => {
    if (!file) return;
    setSessionMessage("Reading and validating configuration…");
    const document = JSON.parse(await file.text());
    ensureUnchanged(snapshot);
    if (document?.schema === PRESET_SCHEMA) {
      const preset = readPreset(document, registries);
      if (actigraphyFiles.some(recording => recordingFormat(recording) !== preset.compatibility.format)) throw new Error("Recording format differs from the saved protocol. No settings were applied.");
      const profiles = await inspectSettingsProfiles(actigraphyFiles, preset.settings, snapshot);
      requireCompatible(preset.compatibility, profiles);
      ensureUnchanged(snapshot);
      const unknownUnits = !preset.compatibility.activity_unit || !preset.compatibility.source_unit && preset.compatibility.representation === "raw_xyz" || preset.compatibility.reader === "tabular_mapped";
      const countBased = ["choi", "troiano"].includes(preset.settings.activitySignalSettings.nonwearMethod);
      if ((unknownUnits || countBased) && !window.confirm("Format, frequency and detected activity basis match. The physical activity units or count calibration cannot be independently verified by ActiLab. Confirm the new recordings use the same units and compatible activity representation/counts before loading.")) {
        setSessionMessage("Settings not applied. Verify the input units and count representation first."); return;
      }
      if (preset.settings.participantFileMode !== participantFileMode && Object.values(supportFileSettings).some(value => value?.manualIntervals?.length) && !window.confirm("The saved protocol changes separate/joined recording mode. Review existing file-specific manual intervals before analysis. Continue?")) { setSessionMessage("Settings load cancelled."); return; }
      const settings = mergePortableSettings(preset.settings, sessionSettings);
      ensureUnchanged(snapshot);
      clearSessionResults();
      // Keep the new participant's own support files, intervals and selection.
      applySession(settings, uploadedFiles, actigraphyFiles);
      setSessionMessage(`Settings loaded: ${preset.compatibility.format.toUpperCase()}, ${Number(preset.compatibility.rate_hz.toPrecision(6))} Hz, ${preset.settings.activityMapping.toUpperCase()}, ${preset.settings.activitySignalSettings.epochSeconds || 30}s requested epoch, ${preset.settings.activitySignalSettings.nonwearMethod || "van_hees"}, ${preset.settings.selectedAlgorithm || "no sleep algorithm"}. Current participant support files were retained. Review them and regenerate QC/results.${preset.manualWindowOmitted ? " Saved manual analysis windows were omitted; reselect any needed windows." : ""}${preset.omittedMetricStarts ? " Absolute metric start dates were omitted; review those metric parameters." : ""}`);
    } else {
      const restored = await restoreSession(document, actigraphyFiles, registries);
      ensureUnchanged(snapshot);
      if (!window.confirm("Restore this full session, replacing the current support files and participant-specific intervals?")) { setSessionMessage("Session restoration cancelled."); return; }
      clearSessionResults();
      applySession(restored.settings, restored.files, actigraphyFiles);
      setSessionMessage("Full session restored, including participant-specific attachments and intervals. Regenerate QC and results as needed.");
    }
  });

  const handleActigraphyFilesChange = (files, { forceReset = false, keepConsumerReports = false } = {}) => {
    if (!keepConsumerReports) setConsumerImportReports([]);
    const previousKey=recordingSignature(actigraphyFiles), nextKey=recordingSignature(files);
    if (actigraphyFiles.length) sessionsRef.current.set(previousKey,{settings:sessionSettings,files:uploadedFiles});
    const cached=sessionsRef.current.get(nextKey);
    if (previousKey !== nextKey) setSessionMessage(files.length ? "New recording selection. Re-load a saved protocol to verify compatibility for these files." : "");
    if(files.length && cached && !forceReset && !files.some(isConsumerProxy)) {
      resetPreviewAndResults(true);setInitialQcByFile({});setInitialQcErrorByFile({});setInitialQcLoadingByFile({});initialQcRequestedRef.current=new Set();
      applySession(cached.settings,cached.files,files);setSessionMessage("Previous in-memory session restored for this recording selection.");return;
    }
    // Different recording: keep general analysis preferences, never reuse another participant's support files or intervals.
    setMetricOverrides(previous => Object.fromEntries(Object.entries(previous).map(([id,params]) => [id, typeof params?.start === "string" && !/^(?:[0-2]?\d:[0-5]\d(?::[0-5]\d)?|AonT|AoffT)$/i.test(params.start.trim()) ? {...params,start:null} : params])));
    setSupportFileSettings(prev=>({...prev,startStop:{...prev.startStop,manualIntervals:[]},masking:{...prev.masking,manualIntervals:[]},sleepDiary:{...prev.sleepDiary,manualIntervals:[]}}));
    // Never carry previously enabled raw preprocessing into an unsupported
    // upload, including when the user replaces a raw recording with CSV/counts.
    if (!getRawSignalFileEligibility(files).eligible) {
      setActivitySignalSettings((previous) => previous.rawSignal?.enabled
        ? { ...previous, rawSignal: { ...previous.rawSignal, enabled: false } }
        : previous);
    }
    const consumerProxySelection = files.some(isConsumerProxy);
    if (!consumerProxySelection && containsConsumerProxy) {
      setActivityMapping("auto");
      setPreviewActivityMapping("auto");
      setActivitySignalSettings(previous => ({ ...previous, epochSeconds: 30, nonwearMethod: "van_hees" }));
    }
    if (consumerProxySelection) {
      setActivityTransform("none");
      setCsvSeparator(",");
      setActivityMapping("original");
      setPreviewActivityMapping("original");
      setParticipantFileMode("separate");
      setActivitySignalSettings(previous => ({ ...previous, epochSeconds: 60, nonwearMethod: "none", countInputConfirmed: false,
        rawSignal: { ...previous.rawSignal, enabled: false } }));
    }
    setUploadedFiles({actigraphy:files,masking:[],sleepDiary:[],startStop:[],light:[],temperature:[]});
    setSelectedPreviewFile(!consumerProxySelection && participantFileMode === "join" && (files?.length || 0) > 1 ? JOINED_PARTICIPANT_KEY : (files?.[0] ? fileSelectionKey(files[0], 0) : ""));
    setSelectedLightPreviewFile("");
    setSelectedAnalysisFileNames((files || []).map((file) => file.name));
    setInitialQcByFile({});
    setInitialQcLoadingByFile({});
    setInitialQcErrorByFile({});
    initialQcRequestedRef.current = new Set();
    resetPreviewAndResults();

    if (!forceReset && !consumerProxySelection && files?.length && files.length === actigraphyFiles.length && files.every((f, i) => f.name === actigraphyFiles[i].name && f.size === actigraphyFiles[i].size && f.lastModified === actigraphyFiles[i].lastModified)) return;
    setShowManualMapping(false);
    setCsvMapping({
      timestamp_col: "",
      time_col: "",
      x_col: "", y_col: "", z_col: "", acceleration_unit: "",
      activity_col: "",
      light_col: "",
      temperature_col: "",
      nonwear_col: "",
    });

    setMaxUnlockedStep(files?.length ? "9" : "1");
    setVisitedSteps(["1"]);
  };

  const handleConsumerFilesImport = async (files, { utcOffset, garminMode }) => {
    if (consumerImportRef.current || analysisLoading || previewLoading || sessionBusy) {
      setFileError("Wait for current processing to finish before importing a wearable export.");
      return;
    }
    consumerImportRef.current = true;
    setConsumerImportBusy(true);
    setFileError("");
    let importStage = "availability check";
    try {
      setConsumerImportProgress("Checking wearable import availability…");
      const availability = await checkConsumerImportBackend(buildApiUrl(CONSUMER_CONVERSION_PATH));
      if (Number(availability.max_upload_bytes) > 0 && files.some(file => file.size > availability.max_upload_bytes)) {
        throw new Error("An export exceeds this server's upload limit. Use the local converter or a shorter export.");
      }
      const results = [];
      for (let i = 0; i < files.length; i += 1) {
        const source = files[i];
        const label = `Export ${i + 1} of ${files.length}`;
        importStage = "upload";
        setConsumerImportProgress(`${label}: uploading…`);
        const formData = new FormData();
        formData.append("file", source, /\.fit$/i.test(source.name) ? "wearable-export.fit" : "wearable-export.zip");
        formData.append("utcOffset", utcOffset);
        formData.append("garminMode", garminMode);
        const report = await runBackgroundFormJob({
          path: CONSUMER_CONVERSION_PATH,
          formData, jobId: createRequestId(),
          onAccepted: () => { importStage = "conversion job polling"; },
          onUploadProgress: (loaded, total) => setConsumerImportProgress(`${label}: uploading ${Math.round(100 * loaded / total)}%…`),
          onUpdate: () => setConsumerImportProgress(`${label}: preparing activity, coverage and sensor data…`),
        });
        importStage = "CSV retrieval";
        if (!validateConsumerDownload(report.download_url, "activity") || !validateConsumerDownload(report.coverage_download_url, "coverage")) {
          throw new Error("Invalid conversion artifact response.");
        }
        const loadCsv = async (url) => {
          const response = await fetch(buildApiUrl(url), { credentials: "include", cache: "no-store" });
          if (!response.ok) throw createApiError(`Unable to retrieve prepared CSV (HTTP ${response.status}).`, response);
          if (!response.headers.get("content-type")?.includes("text/csv")) throw new Error("The CSV download endpoint returned a non-CSV response.");
          const blob = await response.blob();
          if (!blob.size) throw new Error("The prepared CSV was empty.");
          return blob;
        };
        const [activity, coverage] = await Promise.all([loadCsv(report.download_url), loadCsv(report.coverage_download_url)]);
        const name = convertedFileName(report.file_name, utcOffset, i);
        results.push({
          sourceName: source.name, report,
          file: new File([activity], name, { type: "text/csv", lastModified: source.lastModified }),
          coverage: new File([coverage], name.replace(/\.csv$/, "_daily_qc.csv"), { type: "text/csv" }),
        });
      }
      handleActigraphyFilesChange(results.map(item => item.file), { forceReset: true, keepConsumerReports: true });
      setConsumerImportReports(results);
      setCurrentStep("1");
    } catch (error) {
      setFileError(`Consumer wearable import failed during ${importStage}: ${consumerImportErrorMessage(error, importStage)} Existing recording selection was not replaced.`);
    } finally {
      consumerImportRef.current = false;
      setConsumerImportBusy(false);
      setConsumerImportProgress("");
    }
  };

  const handleCsvNeedsMapping = () => {
    if (containsConsumerProxy) return;
    setShowManualMapping(true);
  };

  const loadActivityPreviewForFile = async (selection = selectedPreviewFile) => {
    const joining = participantFileMode === "join" && actigraphyFiles.length > 1;
    const targetEntry = joining ? null : (resolveFileSelection(actigraphyFiles, selection) || actigraphySelection);
    const filesForPreview = joining ? actigraphyFiles : (targetEntry?.file ? [targetEntry.file] : []);
    const targetFile = filesForPreview[0] || null;
    if (!targetFile) return null;
    const requestVersion = ++activityPreviewRequestVersionRef.current;

    try {
      setPreviewLoading(true);
      setPreviewError("");

      const formData = new FormData();
      formData.append("file", targetFile);
      filesForPreview.slice(1).forEach((file) => formData.append("additionalFiles", file));
      formData.append("activityChannel", activityChannel);
      formData.append("activityMapping", effectivePreviewActivityMapping);
      formData.append("activitySignalSettings", JSON.stringify(activitySignalSettings));
      formData.append("resampleFreq", "1min");
      formData.append("csvMapping", JSON.stringify(showManualMapping ? csvMapping : {}));
      formData.append("csvSeparator", csvSeparator);
      (uploadedFiles.masking || []).forEach((file) => formData.append("maskingFiles", file));
      (uploadedFiles.sleepDiary || []).forEach((file) => formData.append("sleepDiaryFiles", file));
      (uploadedFiles.startStop || []).forEach((file) => formData.append("startStopFiles", file));
      formData.append("supportFileSettings", JSON.stringify(supportFileSettings));
      const previewJobId = createRequestId();
      const data = await runBackgroundFormJob({
        path: "api/jobs/preview/basic",
        formData,
        jobId: previewJobId,
      });
      if (requestVersion !== activityPreviewRequestVersionRef.current) return null;

      const previewKey = joining ? JOINED_PARTICIPANT_KEY : targetEntry.key;
      const previewName = joining ? joinedParticipantLabel : targetFile.name;
      const labeledData = {
        ...data,
        preview_file_name: previewName,
        preview_file_key: previewKey,
        joined_source_files: joining ? filesForPreview.map((file) => file.name) : undefined,
      };
      setSelectedPreviewFile(previewKey);
      setPreviewData(labeledData);
      setActivityPreviewByFile((prev) => ({
        ...prev,
        [previewKey]: labeledData,
        [previewName]: labeledData,
        ...(joining ? {} : { [targetFile.name]: labeledData }),
      }));
      setPreviewLoaded(true);
      unlockStep("4");
      return labeledData;
    } catch (err) {
      if (requestVersion !== activityPreviewRequestVersionRef.current) return null;
      setPreviewError(err.message || "Failed to load activity preview.");
      setPreviewLoaded(false);
      throw err;
    } finally {
      if (requestVersion === activityPreviewRequestVersionRef.current) setPreviewLoading(false);
    }
  };

  const supportRefreshRef = useRef(null);
  useEffect(() => {
    const current = {settings:supportFileSettings,masking:uploadedFiles.masking,diary:uploadedFiles.sleepDiary,startStop:uploadedFiles.startStop};
    const old=supportRefreshRef.current;supportRefreshRef.current=current;
    if(!old || (old.settings===current.settings && old.masking===current.masking && old.diary===current.diary && old.startStop===current.startStop)) return;
    activityPreviewRequestVersionRef.current += 1;
    setResultsGenerated(false);setMultiFileResults([]);setSummaryResults({});setActivityPreviewByFile({});
    if (previewData && ["4","5","6"].includes(currentStep)) {
      const timer=window.setTimeout(()=>{void loadActivityPreviewForFile().catch(()=>{});},350);
      return ()=>window.clearTimeout(timer);
    }
    setPreviewLoaded(false);setPreviewData(null);
  },[supportFileSettings,uploadedFiles.masking,uploadedFiles.sleepDiary,uploadedFiles.startStop]);

  const onActivityPreview = async () => {
    try {
      await loadActivityPreviewForFile(selectedPreviewFile);
    } catch (error) {
      // loadActivityPreviewForFile already updates previewError for the UI.
    }
  };

  const onLightPreview = async () => {
    if (!lightFile) {
      setPreviewError(lightSourceMessage || "Select a supported light file before loading the light preview.");
      setLightPreviewLoaded(false);
      setLightPreviewData(null);
      return;
    }

    try {
      setPreviewLoading(true);
      setPreviewError("");
      setLightPreviewLoaded(false);
      setLightPreviewData(null);

      const formData = new FormData();
      formData.append("file", lightFile);
      lightAdditionalFiles.forEach((file) => formData.append("additionalFiles", file));
      formData.append("resampleFreq", "1min");
      formData.append("rgbResampleFreq", "5min");
      formData.append("csvMapping", JSON.stringify(showManualMapping ? csvMapping : {}));
      formData.append("csvSeparator", csvSeparator);
      const lightPreviewJobId = createRequestId();
      const data = await runBackgroundFormJob({
        path: "api/jobs/light/preview",
        formData,
        jobId: lightPreviewJobId,
      });

      const labeledData = {
        ...data,
        light_preview_file_name: joinedParticipantMode ? joinedParticipantLabel : lightFile.name,
        light_preview_file_key: lightFileKey,
        joined_source_files: joinedParticipantMode ? participantLightFiles.map((file) => file.name) : undefined,
      };
      setLightPreviewData(labeledData);
      setLightPreviewLoaded(true);
      unlockStep(data?.light_preview_available ? "5" : "6");
    } catch (err) {
      setPreviewError(err.message || "Failed to load light preview.");
      setLightPreviewLoaded(false);
    } finally {
      setPreviewLoading(false);
    }
  };

  const runSelectedLightMetrics = async (targetFile = lightFile, additionalFiles = lightAdditionalFiles, startingStep = 1, totalSteps = 1, fileLabel = "") => {
    if (selectedLightMetrics.length === 0) {
      return { results: {}, diagnostics: {} };
    }
    const targetAlreadyInspectedWithoutLight =
      Boolean(targetFile) &&
      (joinedParticipantMode
        ? lightPreviewData?.light_preview_file_key === JOINED_PARTICIPANT_KEY || Boolean(lightPreviewData?.participant_join?.joined)
        : lightPreviewData?.light_preview_file_name === targetFile.name) &&
      lightPreviewData?.light_detection?.inspected === true &&
      lightPreviewData?.light_detection?.available === false;
    if (targetAlreadyInspectedWithoutLight) {
      const message =
        lightPreviewData?.message ||
        "This file contains no embedded light measurements, so light metrics were skipped.";
      const diagnostics = Object.fromEntries(
        selectedLightMetrics.map((metricId) => [
          metricId,
          { status: "skipped", metric_id: metricId, message },
        ])
      );
      setLightResults({});
      setLightAnalysisError(message);
      setProgressStage(
        `${fileLabel ? `${fileLabel}: ` : ""}No light data found; light metrics skipped`,
        startingStep + selectedLightMetrics.length,
        totalSteps
      );
      return {
        results: {},
        diagnostics,
        detection: lightPreviewData.light_detection,
        skipped: true,
      };
    }
    if (!targetFile) {
      const message =
        lightSourceMessage ||
        "No supported light source is available, so the selected light metrics were skipped.";
      setLightAnalysisError(message);
      return {
        results: {},
        diagnostics: {
          light_source: {
            status: "skipped",
            message,
          },
        },
      };
    }

    setProgressStage(
      `${fileLabel ? `${fileLabel}: ` : ""}Inspecting light data and running ${selectedLightMetrics.length} selected light metric(s)`,
      startingStep,
      totalSteps
    );

    try {
      const formData = new FormData();
      formData.append("file", targetFile);
      (additionalFiles || []).forEach((file) => formData.append("additionalFiles", file));
      formData.append("metricIds", JSON.stringify(selectedLightMetrics));
      formData.append("channel", lightMetricSettings.channel || "");
      formData.append("thresholdLux", lightMetricSettings.thresholdLux || "");
      formData.append("startTime", lightMetricSettings.startTime || "");
      formData.append("stopTime", lightMetricSettings.stopTime || "");
      formData.append("bins", lightMetricSettings.bins || "24h");
      formData.append("agg", lightMetricSettings.agg || "mean");
      formData.append("aggFuncs", lightMetricSettings.aggFuncs || "mean,median,sum,std,min,max");
      formData.append("outputFormat", lightMetricSettings.outputFormat || "minute");
      formData.append("lmxLength", lightMetricSettings.lmxLength || "5h");
      formData.append("lowest", String(lightMetricSettings.lowest !== false));
      formData.append("binarize", String(Boolean(lightMetricSettings.binarizeMetric)));
      formData.append("csvMapping", JSON.stringify(showManualMapping ? csvMapping : {}));
      formData.append("csvSeparator", csvSeparator);

      const lightAnalysisJobId = createRequestId();
      formData.append("requestId", lightAnalysisJobId);
      const data = await runBackgroundFormJob({
        path: "api/jobs/light/analyze",
        formData,
        jobId: lightAnalysisJobId,
        onUpdate: (jobData) => {
          const progressData = jobData?.progress;
          if (!progressData) return;
          setAnalysisProgress((previous) => ({
            ...previous,
            phase: `${fileLabel ? `${fileLabel}: ` : ""}${progressData.message || "Inspecting and analyzing light data"}`,
            detail: progressData.stage_label || "",
          }));
        },
      });

      const nextLightResults = data?.results || {};
      const nextLightDiagnostics = data?.metric_diagnostics || {};
      if (data?.diagnostics && selectedLightMetrics.length > 0) {
        const firstMetric = selectedLightMetrics[0];
        nextLightDiagnostics[firstMetric] = {
          ...(nextLightDiagnostics[firstMetric] || {}),
          pipeline_diagnostics: data.diagnostics,
        };
      }

      const errors = Array.isArray(data?.metric_errors) ? data.metric_errors : [];
      const message = data?.skipped ? data?.message || "No embedded light data were found." : "";
      setLightResults(nextLightResults);
      setLightAnalysisError(errors.length ? errors.join(" | ") : message);
      setProgressStage(
        `${fileLabel ? `${fileLabel}: ` : ""}${
          data?.skipped ? "No light data found; light metrics skipped" : "Light metrics complete"
        }`,
        startingStep + selectedLightMetrics.length,
        totalSteps
      );
      return {
        results: nextLightResults,
        diagnostics: nextLightDiagnostics,
        detection: data?.light_detection || null,
        skipped: Boolean(data?.skipped),
      };
    } catch (err) {
      const endpoint = buildApiUrl("api/jobs/light/analyze");
      const diagnostics = Object.fromEntries(
        selectedLightMetrics.map((metricId) => [
          metricId,
          clientFailureDiagnostics(err, targetFile, endpoint),
        ])
      );
      setLightAnalysisError(err.message || "Light analysis failed.");
      return { results: {}, diagnostics };
    }
  };

  const handleDownloadProcessedActivity = async (item, index) => {
    const snapshot = item?.exportContext;
    if (!snapshot?.files?.length) {
      setProcessedActivityDownloadState({ status: "error", index, message: "The original files are no longer available. Re-upload the recording and regenerate results to export it." });
      return;
    }
    setProcessedActivityDownloadState({ status: "running", index, message: "Uploading files and recreating the processed epoch-level signal…" });
    try {
      const formData = new FormData();
      formData.append("file", snapshot.files[0]);
      snapshot.files.slice(1).forEach((file) => formData.append("additionalFiles", file));
      Object.entries(snapshot.settings || {}).forEach(([key, value]) => formData.append(key, value));
      (snapshot.supportFiles?.masking || []).forEach((file) => formData.append("maskingFiles", file));
      (snapshot.supportFiles?.sleepDiary || []).forEach((file) => formData.append("sleepDiaryFiles", file));
      (snapshot.supportFiles?.startStop || []).forEach((file) => formData.append("startStopFiles", file));
      const exportId = createRequestId();
      formData.append("requestId", exportId);
      formData.append("jobId", exportId);
      const completed = await runBackgroundFormJob({
        path: "api/jobs/export/processed-activity",
        formData,
        jobId: exportId,
        onUpdate: (jobData) => {
          setProcessedActivityDownloadState({
            status: "running", index,
            message: jobData?.status === "queued" ? "Export queued…" : "Regenerating processed epochs, masks, and methods manifest…",
          });
        },
      });
      if (!completed?.download_url || !/^\/api\/jobs\/[A-Za-z0-9_-]+\/download$/.test(completed.download_url)) {
        throw new Error("The export completed without a valid download URL.");
      }
      setProcessedActivityDownloadState({ status: "running", index, message: "Downloading activity ZIP…" });
      const response = await fetch(buildApiUrl(completed.download_url), { credentials: "include", cache: "no-store" });
      if (!response.ok) {
        const details = await response.text();
        throw new Error(`Could not download the processed activity archive (${response.status}): ${details.slice(0, 200)}`);
      }
      const archive = await response.blob();
      const label = makeSafeFilename(item.fileName || `file_${index + 1}`).slice(0, 70);
      downloadBlob(archive, `ActiLab_${label}_preprocessed_activity.zip`, "application/zip");
      setProcessedActivityDownloadState({ status: "complete", index });
    } catch (error) {
      setProcessedActivityDownloadState({ status: "error", index, message: error.message || "Could not export processed activity." });
    }
  };

  const handleGenerateResults = async () => {
    if (sessionOperationRef.current) { setSessionMessage("Finish the settings verification before running analysis."); return; }
    const selectedFilesForRun = selectedAnalysisFiles;
    if (!selectedFilesForRun.length) {
      setAnalysisError("Select at least one file to analyze.");
      return;
    }

    const joinParticipantFiles = participantFileMode === "join" && selectedFilesForRun.length > 1;
    const filesToAnalyze = joinParticipantFiles ? [selectedFilesForRun[0]] : selectedFilesForRun;
    const joinedFileLabel = joinParticipantFiles
      ? `Joined participant (${selectedFilesForRun.length} files)`
      : null;
    const lightMetricCount = selectedLightMetrics.length;
    const totalSteps = Math.max(1, filesToAnalyze.length * (1 + lightMetricCount));
    let completedSteps = 0;
    const batchResults = [];

    try {
      setAnalysisLoading(true);
      setAnalysisError("");
      setLightAnalysisError("");
      setLightResults({});
      setResultsGenerated(false);
      setMultiFileResults([]);
      setProcessedActivityDownloadState({ status: "idle" });
      setProgressStage(joinParticipantFiles ? `Preparing ${selectedFilesForRun.length} files as one participant timeline` : `Preparing ${filesToAnalyze.length} file(s) for analysis`, 0, totalSteps);

      for (let fileIndex = 0; fileIndex < filesToAnalyze.length; fileIndex += 1) {
        const sourceFile = filesToAnalyze[fileIndex];
        const fileLabel = joinedFileLabel || `${sourceFile.name} (${fileIndex + 1}/${filesToAnalyze.length})`;

        try {
          setProgressStage(`Uploading and analyzing ${fileLabel}`, completedSteps, totalSteps);

          const formData = new FormData();
          formData.append("file", sourceFile);
          if (joinParticipantFiles) {
            selectedFilesForRun.slice(1).forEach((file) => formData.append("additionalFiles", file));
          }
          formData.append("sourceFileName", joinParticipantFiles ? joinedFileLabel : sourceFile.name);
          formData.append("activityChannel", activityChannel);
          formData.append("activityMapping", activityMapping);
          formData.append("activitySignalSettings", JSON.stringify(activitySignalSettings));
          formData.append("activityTransform", activityTransform);
          formData.append("lightTransform", lightTransform);
          formData.append("analysisMode", analysisMode);
          formData.append("analysisConfig", JSON.stringify(resolvedAnalysisConfig));
          formData.append("csvMapping", JSON.stringify(showManualMapping ? csvMapping : {}));
          formData.append("csvSeparator", csvSeparator);
          (uploadedFiles.masking || []).forEach((file) => formData.append("maskingFiles", file));
          (uploadedFiles.sleepDiary || []).forEach((file) => formData.append("sleepDiaryFiles", file));
          (uploadedFiles.startStop || []).forEach((file) => formData.append("startStopFiles", file));

          const requestId = createRequestId();
          formData.append("requestId", requestId);

          let progressTimer = null;
          let lastBackendProgress = 0;
          const updateOverallFileProgress = (fileFraction, progressPayload = {}) => {
            const boundedFileFraction = Math.min(1, Math.max(0, Number(fileFraction) || 0));
            const overallPercent = Math.round(((completedSteps + boundedFileFraction) / totalSteps) * 100);
            setAnalysisProgress((previous) => ({
              ...previous,
              phase: progressPayload.phase || previous.phase,
              current: progressPayload.current ?? previous.current,
              total: progressPayload.total ?? previous.total,
              percent: overallPercent,
              filePercent: Math.round(boundedFileFraction * 100),
              detail: progressPayload.detail || "",
              requestId,
            }));
          };

          const pollBackendProgress = async () => {
            try {
              const progressResponse = await fetch(buildApiUrl(`api/progress/${encodeURIComponent(requestId)}`), {
                cache: "no-store",
                credentials: "include",
              });
              if (!progressResponse.ok) return;
              const progressData = await progressResponse.json();
              const backendPercent = Math.max(lastBackendProgress, Number(progressData.percent) || 0);
              lastBackendProgress = backendPercent;
              const fileFraction = 0.05 + (backendPercent / 100) * 0.95;
              const detailParts = [];
              if (progressData.details?.pages_decoded != null) {
                detailParts.push(`${Number(progressData.details.pages_decoded).toLocaleString()} pages decoded`);
              }
              if (progressData.details?.samples_decoded != null) {
                detailParts.push(`${Number(progressData.details.samples_decoded).toLocaleString()} samples decoded`);
              }
              updateOverallFileProgress(fileFraction, {
                phase: `${fileLabel}: ${progressData.message || progressData.stage_label || "Running analysis"}`,
                current: progressData.stage_current || 0,
                total: progressData.stage_total || 0,
                detail: detailParts.join(" · "),
              });
            } catch (_error) {
              // Progress polling is advisory; the analysis request remains authoritative.
            }
          };

          progressTimer = window.setInterval(pollBackendProgress, 750);
          const data = await runBackgroundFormJob({
            path: "api/jobs/analyze/basic",
            formData,
            jobId: requestId,
            onUploadProgress: (loaded, total) => {
              const uploadFraction = total > 0 ? loaded / total : 0;
              updateOverallFileProgress(uploadFraction * 0.05, {
                phase: `${fileLabel}: Uploading recording (${Math.round(uploadFraction * 100)}%)`,
                current: 0,
                total: 0,
                detail: `${(loaded / (1024 * 1024)).toFixed(1)} of ${(total / (1024 * 1024)).toFixed(1)} MB uploaded`,
              });
            },
            onUpdate: (jobData) => {
              const progressData = jobData?.progress;
              if (!progressData) return;
              const backendPercent = Math.max(lastBackendProgress, Number(progressData.percent) || 0);
              lastBackendProgress = backendPercent;
              updateOverallFileProgress(0.05 + (backendPercent / 100) * 0.95, {
                phase: `${fileLabel}: ${progressData.message || progressData.stage_label || jobData.message || "Running analysis"}`,
                current: progressData.stage_current || 0,
                total: progressData.stage_total || 0,
              });
            },
          }).finally(() => {
            if (progressTimer) window.clearInterval(progressTimer);
          });
          await pollBackendProgress();

          completedSteps += 1;
          setProgressStage(`Activity/sleep metrics complete for ${fileLabel}`, completedSteps, totalSteps);

          const results = data.results || {};
          const lightFilesForRun = joinParticipantFiles
            ? (lightFiles.length > 0 ? lightFiles : selectedFilesForRun)
            : [lightFiles.length > 0 ? lightFile : sourceFile].filter(Boolean);
          const lightTargetFile = lightFilesForRun[0] || null;
          const generatedLightRun = await runSelectedLightMetrics(
            lightTargetFile,
            lightFilesForRun.slice(1),
            completedSteps,
            totalSteps,
            fileLabel
          );
          const generatedLightResults = generatedLightRun.results;
          const generatedLightDiagnostics = generatedLightRun.diagnostics;
          completedSteps += lightMetricCount;
          setProgressStage(`Finished all selected metrics for ${fileLabel}`, completedSteps, totalSteps);

          const lightHasFailures = Object.values(generatedLightDiagnostics || {}).some(
            (diagnostic) => diagnostic?.status === "failed"
          );
          const activityStatus = data.diagnostics?.status || "completed";
          const combinedStatus = lightHasFailures && activityStatus === "completed"
            ? "completed_with_warnings"
            : activityStatus;

          const exportContext = {
            files: joinParticipantFiles ? [...selectedFilesForRun] : [sourceFile],
            supportFiles: {
              masking: [...(uploadedFiles.masking || [])],
              sleepDiary: [...(uploadedFiles.sleepDiary || [])],
              startStop: [...(uploadedFiles.startStop || [])],
            },
            settings: {
              sourceFileName: joinParticipantFiles ? joinedFileLabel : sourceFile.name,
              activityMapping,
              activitySignalSettings: JSON.stringify(activitySignalSettings),
              analysisConfig: JSON.stringify(resolvedAnalysisConfig),
              csvMapping: JSON.stringify(showManualMapping ? csvMapping : {}),
              csvSeparator,
            },
          };
          const row = {
            exportContext,
            fileName: joinParticipantFiles ? joinedFileLabel : sourceFile.name,
            fileSizeMb: Number(((joinParticipantFiles ? selectedFilesForRun.reduce((sum, file) => sum + file.size, 0) : sourceFile.size) / (1024 * 1024)).toFixed(3)),
            status: combinedStatus,
            results,
            qcWarnings: data.qcWarnings || [],
            supportFileSummary: data.supportFileSummary || null,
            dataQuality: data.dataQuality || null,
            detectedInputType: data.detected_input_type || null,
            activityMapping: data.activity_mapping || { requested: activityMapping, resolved: activityMapping },
            diagnostics: data.diagnostics || null,
            participantJoin: data.participant_join || null,
            processingProvenance: data.processing_provenance || null,
            annotatedPreview: data.annotated_preview || null,
            releaseTables: data.release_tables || null,
            effectiveMethods: data.effective_methods || null,
            lightResults: generatedLightResults,
            lightDiagnostics: generatedLightDiagnostics,
          };
          batchResults.push(row);
          setMultiFileResults([...batchResults]);

          void saveRunRecord({
            sourceFile,
            sourceFileName: joinParticipantFiles ? joinedFileLabel : null,
            sourceFileSize: joinParticipantFiles ? selectedFilesForRun.reduce((sum, file) => sum + file.size, 0) : null,
            sourceFileType: joinParticipantFiles ? "joined_participant" : null,
            status: combinedStatus,
            results,
            qcWarnings: data.qcWarnings || [],
            supportFileSummary: data.supportFileSummary || null,
            detectedInputType: data.detected_input_type || null,
            lightResults: generatedLightResults,
          });
        } catch (err) {
          completedSteps += 1 + lightMetricCount;
          const message = err.message || "Failed to generate results.";
          const row = {
            fileName: joinParticipantFiles ? joinedFileLabel : sourceFile.name,
            fileSizeMb: Number(((joinParticipantFiles ? selectedFilesForRun.reduce((sum, file) => sum + file.size, 0) : sourceFile.size) / (1024 * 1024)).toFixed(3)),
            status: "failed",
            error: message,
            results: {},
            qcWarnings: [],
            supportFileSummary: null,
            dataQuality: null,
            detectedInputType: null,
            activityMapping: { requested: activityMapping, resolved: activityMapping },
            diagnostics: clientFailureDiagnostics(err, sourceFile, buildApiUrl("api/analyze/basic")),
            lightResults: {},
            lightDiagnostics: {},
          };
          batchResults.push(row);
          setMultiFileResults([...batchResults]);
          setProgressStage(`Failed ${fileLabel}: ${message}`, completedSteps, totalSteps);
          void saveRunRecord({
            sourceFile,
            sourceFileName: joinParticipantFiles ? joinedFileLabel : null,
            sourceFileSize: joinParticipantFiles ? selectedFilesForRun.reduce((sum, file) => sum + file.size, 0) : null,
            sourceFileType: joinParticipantFiles ? "joined_participant" : null,
            status: "failed",
            errorMessage: message,
          });
        }
      }

      const successful = batchResults.filter((item) => ["completed", "completed_with_warnings"].includes(item.status));
      const failed = batchResults.filter((item) => item.status === "failed");

      if (!successful.length) {
        const message = failed.map((item) => `${item.fileName}: ${item.error}`).join(" | ") || "No files could be analyzed.";
        throw new Error(message);
      }

      setSummaryResults(successful[0]?.results || {});
      setQcWarnings(batchResults.flatMap((item) => (item.qcWarnings || []).map((warning) => `${item.fileName}: ${warning}`)));
      setSupportFileSummary(successful.length === 1 ? successful[0].supportFileSummary : null);
      setDataQuality(successful.length === 1 ? successful[0].dataQuality : null);
      setLightResults(successful.length === 1 ? successful[0].lightResults || {} : {});
      setSelectedResultMetric(Object.keys(successful[0]?.results || {})[0] || "");
      setProgressStage(
        failed.length ? `Analysis complete with ${failed.length} file error(s)` : "Analysis complete",
        totalSteps,
        totalSteps
      );
      setResultsGenerated(true);
      setAnalysisError(failed.length ? `Some files could not be analyzed: ${failed.map((item) => `${item.fileName}: ${item.error}`).join(" | ")}` : "");
      unlockStep("10");
    } catch (err) {
      const message = err.message || "Failed to generate results.";
      setAnalysisError(message);
      setAnalysisProgress((prev) => ({
        ...prev,
        phase: message,
      }));
      setResultsGenerated(false);
    } finally {
      setAnalysisLoading(false);
    }
  };

  const saveRunRecord = async ({
    sourceFile = actigraphyFile,
    sourceFileName = null,
    sourceFileSize = null,
    sourceFileType = null,
    status = "completed",
    results = {},
    qcWarnings: savedWarnings = [],
    supportFileSummary: savedSupportFileSummary = null,
    detectedInputType: savedDetectedInputType = null,
    lightResults: savedLightResults = {},
    errorMessage = "",
  }) => {
    if (!ENABLE_AUTH_RUNS || !supabaseConfigured || !supabase || !currentUser || !sourceFile) return;

    try {
      const row = {
        user_id: currentUser.id,
        user_email: currentUser.email || null,
        original_filename: sourceFileName || sourceFile.name,
        file_type: sourceFileType || getExtension(sourceFile.name),
        file_size_mb: Number(((sourceFileSize ?? sourceFile.size) / (1024 * 1024)).toFixed(3)),
        status,
        analysis_mode: analysisMode,
        selected_algorithm: selectedAlgorithm,
        activity_channel: activityChannel,
        activity_mapping: activityMapping,
        detected_input_type: savedDetectedInputType || detectedInputType,
        results: results || {},
        qc_warnings: savedWarnings || [],
        support_file_summary: savedSupportFileSummary || null,
        analysis_config: resolvedAnalysisConfig || {},
        error_message: errorMessage || null,
        app_version: import.meta.env.VITE_APP_VERSION || "frontend-dev",
      };

      const { error } = await supabase.from("analysis_runs").insert(row);
      if (error) throw error;

      setRunSaveStatus("Saved this analysis to your account.");
      setRunHistoryRefresh((value) => value + 1);
    } catch (err) {
      setRunSaveStatus(`Could not save run history: ${err.message || "Unknown error"}`);
    }
  };

  const handleLoadSavedRun = (run) => {
    const savedResults = run.results || {};
    setActivityMapping(containsConsumerProxy ? "original" : run.activity_mapping || "auto");
    setSummaryResults(savedResults);
    setQcWarnings(run.qc_warnings || []);
    setSupportFileSummary(run.support_file_summary || null);
    setMultiFileResults([]);
    setSelectedResultMetric(Object.keys(savedResults)[0] || "");
    setResultsGenerated(Object.keys(savedResults).length > 0);
    setAnalysisError(run.error_message || "");
    setLightResults({});
    setLightAnalysisError("");
    unlockAndGoToStep("9");
  };

  const getStepValidation = () => {
    const dataQuality = supportFileSettings.masking || {};
    const customThresholdsValid =
      !dataQuality.customizeDataQualityThresholds ||
      (
        Number(dataQuality.minimumValidHoursPerDay) >= 1 &&
        Number(dataQuality.minimumValidHoursPerDay) <= 24 &&
        Number(dataQuality.minimumValidDaysForRhythm) >= 1 &&
        Number(dataQuality.minimumSleepWindowCoverage) >= 0 &&
        Number(dataQuality.minimumSleepWindowCoverage) <= 1
      );

    const hasMetrics = containsConsumerProxy
      ? (analysisScope === "family" ? selectedFamilies.some(id => !["sleep", "fragmentation"].includes(id)) : resolvedSelectedMetrics.length > 0)
      : analysisScope === "family"
        ? selectedFamilies.length > 0
        : analysisMode === "standard"
        ? resolvedSelectedMetrics.length > 0
        : selectedMetrics.length > 0;

    switch (currentStep) {
      case "1": {
        if (consumerImportBusy) return { valid: false, message: "Wait for consumer wearable conversion to finish." };
        const mappingValid = !showManualMapping || Boolean(csvMapping.timestamp_col && (csvMapping.activity_col || (csvMapping.x_col && csvMapping.y_col && csvMapping.z_col && csvMapping.acceleration_unit)));
        return {
          valid: actigraphyFiles.length > 0 && mappingValid,
          message: !actigraphyFiles.length
            ? "Upload at least one actigraphy file."
            : !mappingValid
            ? "Map timestamp and activity, or timestamp and X/Y/Z with explicit acceleration units."
            : "",
        };
      }
      case "2":
        return { valid: true, message: "" };
      case "3":
        return {
          valid: Boolean(activityMapping),
          message: activityMapping ? "" : "Choose an activity metric / acceleration-magnitude option.",
        };
      case "4":
        return {
          valid: true,
          message: previewLoaded
            ? ""
            : "Activity preview is optional, but it is needed for plot-based interval selection on later pages.",
        };
      case "5":
        return { valid: true, message: "" };
      case "6":
        return {
          valid: containsConsumerProxy || Boolean(selectedAlgorithm),
          message: containsConsumerProxy || selectedAlgorithm ? "" : "Choose a sleep/rest classification algorithm.",
        };
      case "7":
        return {
          valid: customThresholdsValid && selectedAnalysisFileNames.length > 0 && hasMetrics,
          message: !customThresholdsValid
            ? "Use 1–24 valid hours, at least 1 consecutive valid window, and sleep-window coverage between 0 and 1."
            : !selectedAnalysisFileNames.length
            ? "Select at least one uploaded file to analyze."
            : !hasMetrics
            ? "Choose at least one analysis family or metric."
            : "",
        };
      case "8":
        return {
          valid: true,
          message: lightPreviewLoaded ? "" : "Light and other sensor processing is optional.",
        };
      case "9":
        return {
          valid: resultsGenerated,
          message: resultsGenerated ? "" : "Generate results on this page to unlock Export Outputs.",
        };
      default:
        return { valid: true, message: "" };
    }
  };

  const stepValidation = getStepValidation();

  const goNext = () => {
    if (!stepValidation.valid) return;
    if (currentStepIndex < workflowSteps.length - 1) {
      const next = workflowSteps[currentStepIndex + 1];
      unlockAndGoToStep(next.id);
    }
  };

  const detectedInputType =
    previewData?.detected_input_type ||
    getExtension(actigraphyFile?.name || "").replace(".", "") ||
    "unknown";

  const metricsPanelProps = {
    consumerProxy: containsConsumerProxy,
    metricRegistry: containsConsumerProxy ? { ...metricRegistry, metrics: metricRegistry.metrics.filter(m => !CONSUMER_UNSUPPORTED_METRICS.has(m.id)).map(m => ({ ...m, parameterSchema: (m.parameterSchema || []).filter(p => !["binarize", "threshold"].includes(p.backendArgName || p.name) && !["activity_binarize", "activity_threshold"].includes(p.sharedParamId)) })) } : metricRegistry,
    algorithmRegistry,
    analysisFamilyRegistry: containsConsumerProxy ? { ...analysisFamilyRegistry, families: analysisFamilyRegistry.families.filter(f => !["sleep", "fragmentation"].includes(f.id)) } : analysisFamilyRegistry,
    sharedParamRegistry,
    selectedMetrics: containsConsumerProxy ? selectedMetrics.filter(id => !CONSUMER_UNSUPPORTED_METRICS.has(id)) : selectedMetrics,
    setSelectedMetrics,
    selectedFamilies: containsConsumerProxy ? selectedFamilies.filter(id => !["sleep", "fragmentation"].includes(id)) : selectedFamilies,
    setSelectedFamilies,
    analysisScope,
    setAnalysisScope,
    selectedAlgorithm,
    setSelectedAlgorithm,
    sharedValues,
    setSharedValues,
    metricOverrides,
    setMetricOverrides,
    algorithmParams,
    setAlgorithmParams,
    sleepWindowSettings,
    setSleepWindowSettings,
    analysisMode,
    inputType: detectedInputType,
    previewData,
    analysisWindowSettings,
    setAnalysisWindowSettings,
    dataQualitySettings: supportFileSettings.masking,
    setDataQualitySettings: (settings) =>
      setSupportFileSettings((previous) => ({ ...previous, masking: settings })),
  };

  let content = null;

  if (currentStep === "1") {
    content = (
      <div style={{ display: "grid", gap: 16 }}>
        <FileSelectionPanel
          title={appConfig.panels.fileSelection.title}
          uploadedFiles={uploadedFiles}
          setUploadedFiles={setUploadedFiles}
          setCurrentStep={setCurrentStep}
          analysisMode={analysisMode}
          setAnalysisMode={setAnalysisMode}
          participantFileMode={participantFileMode}
          setParticipantFileMode={handleParticipantFileModeChange}
          setPreviewLoaded={setPreviewLoaded}
          setPreviewData={setPreviewData}
          setPreviewError={setPreviewError}
          setAnalysisError={setAnalysisError}
          setResultsGenerated={setResultsGenerated}
          fileError={fileError}
          setFileError={setFileError}
          onActigraphyFilesChange={handleActigraphyFilesChange}
          onConsumerFilesImport={handleConsumerFilesImport}
          consumerImportBusy={consumerImportBusy}
          consumerImportProgress={consumerImportProgress}
          consumerImportReports={consumerImportReports.filter(item => actigraphyFiles.includes(item.file))}
          onCsvNeedsMapping={handleCsvNeedsMapping}
          showManualMapping={showManualMapping}
          setShowManualMapping={setShowManualMapping}
        />
        {showManualMapping && (
          <CsvMappingPanel
            title="Manual CSV Column Mapping"
            csvFile={actigraphyFile}
            csvMapping={csvMapping}
            setCsvMapping={setCsvMapping}
            csvSeparator={csvSeparator}
            setCsvSeparator={setCsvSeparator}
            onContinue={goNext}
          />
        )}
      </div>
    );
  } else if (currentStep === "2") {
    content = (
      <PreprocessingPanel
        title={appConfig.panels.preprocessing.title}
        consumerProxy={containsConsumerProxy}
        settings={supportFileSettings.masking}
        nonwearMethod={activitySignalSettings.nonwearMethod || "van_hees"}
        countInputConfirmed={Boolean(activitySignalSettings.countInputConfirmed)}
        onNonwearChange={(patch) => {setActivitySignalSettings(prev=>({...prev,...patch}));setInitialQcByFile({});initialQcRequestedRef.current=new Set();resetPreviewAndResults(true);}}
        rawSignalSettings={activitySignalSettings.rawSignal}
        activityMapping={activityMapping}
        onRawSignalSettingsChange={(rawSignal) => {
          activityPreviewRequestVersionRef.current += 1;
          setPreviewLoading(false);
          setActivitySignalSettings((previous) => ({ ...previous, rawSignal }));
          setPreviewLoaded(false);
          setPreviewData(null);
          setActivityPreviewByFile({});
          setResultsGenerated(false);
          setSummaryResults({});
          setMultiFileResults([]);
          setQcWarnings([]);
          setAnalysisError("");
          setInitialQcByFile({});
          initialQcRequestedRef.current = new Set();
        }}
        actigraphyFiles={actigraphyFiles}
        initialQcByFile={initialQcByFile}
        initialQcLoadingByFile={initialQcLoadingByFile}
        initialQcErrorByFile={initialQcErrorByFile}
        participantFileMode={participantFileMode}
        joinedParticipantKey={JOINED_PARTICIPANT_KEY}
        joinedParticipantLabel={joinedParticipantLabel}
      />
    );
  } else if (currentStep === "3") {
    content = (
      <ActivityMappingPanel
        title={appConfig.panels.activityMapping.title}
        consumerProxy={containsConsumerProxy}
        value={activityMapping}
        onChange={handleActivityMappingChange}
        signalSettings={activitySignalSettings}
        onSignalSettingsChange={(nextSettings) => {
          activityPreviewRequestVersionRef.current += 1;
          setPreviewLoading(false);
          setActivitySignalSettings(nextSettings);
          setPreviewLoaded(false);
          setPreviewData(null);
          setActivityPreviewByFile({});
          setResultsGenerated(false);
          setSummaryResults({});
          setMultiFileResults([]);
          setQcWarnings([]);
          setAnalysisError("");
          setInitialQcByFile({});
          initialQcRequestedRef.current = new Set();
        }}
      />
    );
  } else if (currentStep === "4") {
    content = (
      <PreviewPanel
        title={appConfig.panels.preview.title}
        mode="activity"
        previewLoaded={previewLoaded}
        previewLoading={previewLoading}
        previewError={previewError}
        previewData={previewData}
        actigraphyFiles={actigraphyFiles}
        selectedPreviewFile={selectedPreviewFile}
        setSelectedPreviewFile={handlePreviewFileSelectionChange}
        participantFileMode={participantFileMode}
        joinedParticipantLabel={joinedParticipantLabel}
        lightFiles={lightFiles}
        selectedLightPreviewFile={selectedLightPreviewFile}
        setSelectedLightPreviewFile={handleLightPreviewFileSelectionChange}
        activityMapping={effectivePreviewActivityMapping}
        customRawProcessingEnabled={customRawProcessingEnabled}
        consumerProxy={containsConsumerProxy}
        setActivityMapping={handlePreviewActivityMappingChange}
        onPreview={onActivityPreview}
      />
    );
  } else if (currentStep === "5") {
    content = (
      <div style={{ display: "grid", gap: 16 }}>
        <SupportFilesStep
          title={appConfig.panels.startStop.title}
          type="startStop"
          description="Define the true effective recording interval for each file before masks and sleep windows are applied."
          files={uploadedFiles.startStop}
          onFilesChange={(files) => setUploadedFiles((previous) => ({ ...previous, startStop: files }))}
          settings={supportFileSettings.startStop}
          onSettingsChange={(settings) =>
            setSupportFileSettings((previous) => ({ ...previous, startStop: settings }))
          }
          options={[
            { id: "apply", label: "Apply uploaded or manually selected start/stop intervals", defaultValue: true },
          ]}
          previewData={previewData}
          previewDataByFile={activityPreviewByFile}
          actigraphyFiles={actigraphyFiles}
          participantFileMode={participantFileMode}
          joinedParticipantKey={JOINED_PARTICIPANT_KEY}
          joinedParticipantLabel={joinedParticipantLabel}
          onLoadPreviewForFile={loadActivityPreviewForFile}
        />
        <SupportFilesStep
          title={appConfig.panels.masking.title}
          type="masking"
          description="Upload exclusion intervals or select per-file masks directly on the activity plot. Detected or mapped non-wear handling is configured in Analysis Set-up."
          files={uploadedFiles.masking}
          onFilesChange={(files) => setUploadedFiles((previous) => ({ ...previous, masking: files }))}
          settings={supportFileSettings.masking}
          onSettingsChange={(settings) =>
            setSupportFileSettings((previous) => ({ ...previous, masking: settings }))
          }
          options={[
            { id: "apply", label: "Apply uploaded or manually selected masking intervals", defaultValue: true },
          ]}
          previewData={previewData}
          previewDataByFile={activityPreviewByFile}
          actigraphyFiles={actigraphyFiles}
          participantFileMode={participantFileMode}
          joinedParticipantKey={JOINED_PARTICIPANT_KEY}
          joinedParticipantLabel={joinedParticipantLabel}
          onLoadPreviewForFile={loadActivityPreviewForFile}
        />
      </div>
    );
  } else if (currentStep === "6") {
    content = containsConsumerProxy ? (
      <div style={{background:"white",border:"1px solid #e2e8f0",borderRadius:16,padding:20}}>
        <h2>Sleep and wake analysis</h2>
        <p>Not available for consumer wearable activity proxies. Fitbit and Garmin's processed movement classifications are not validated inputs to ActiLab's sleep algorithms. Inactive minutes are not necessarily sleep. Use the manufacturer's separately exported sleep summaries instead.</p>
        <p>Continue to Analysis Set-up for classification-based rest–activity rhythm metrics.</p>
      </div>
    ) : (
      <div style={{ display: "grid", gap: 16 }}>
        <SupportFilesStep
          title={appConfig.panels.sleepDiary.title}
          type="sleepDiary"
          description="Upload sleep diaries or create per-file bedtime/wake-time windows using timestamps or the activity plot."
          files={uploadedFiles.sleepDiary}
          onFilesChange={(files) => setUploadedFiles((previous) => ({ ...previous, sleepDiary: files }))}
          settings={supportFileSettings.sleepDiary}
          onSettingsChange={(settings) =>
            setSupportFileSettings((previous) => ({ ...previous, sleepDiary: settings }))
          }
          options={[
            { id: "apply", label: "Use uploaded or manually selected diary windows when available", defaultValue: true },
          ]}
          previewData={previewData}
          previewDataByFile={activityPreviewByFile}
          actigraphyFiles={actigraphyFiles}
          participantFileMode={participantFileMode}
          joinedParticipantKey={JOINED_PARTICIPANT_KEY}
          joinedParticipantLabel={joinedParticipantLabel}
          onLoadPreviewForFile={loadActivityPreviewForFile}
        />
        <MetricsPanel
          {...metricsPanelProps}
          title={appConfig.panels.sleepWake.title}
          mode="sleep"
        />
      </div>
    );
  } else if (currentStep === "7") {
    content = (
      <MetricsPanel
        {...metricsPanelProps}
        title={appConfig.panels.metrics.title}
        mode="metrics"
      />
    );
  } else if (currentStep === "8") {
    content = (
      <OtherSensorsPanel
        title={appConfig.panels.otherSensors.title}
        consumerImportReports={consumerImportReports.filter(item => actigraphyFiles.includes(item.file))}
        buildApiUrl={buildApiUrl}
        participantFileMode={participantFileMode}
        joinedParticipantLabel={joinedParticipantLabel}
        lightFiles={lightFiles}
        onLightFilesChange={(files) => {
          setUploadedFiles((previous) => ({ ...previous, light: files }));
          setSelectedLightPreviewFile(files?.[0] ? fileSelectionKey(files[0], 0) : "");
          setLightPreviewLoaded(false);
          setLightPreviewData(null);
        }}
        temperatureFiles={uploadedFiles.temperature || []}
        onTemperatureFilesChange={(files) =>
          setUploadedFiles((previous) => ({ ...previous, temperature: files }))
        }
        previewProps={{
          title: appConfig.panels.lightPreview.title,
          mode: "light",
          previewLoaded: lightPreviewLoaded,
          previewLoading,
          previewError,
          previewData: lightPreviewData,
          actigraphyFiles,
          selectedPreviewFile,
          setSelectedPreviewFile: handlePreviewFileSelectionChange,
          participantFileMode,
          joinedParticipantLabel,
          lightFiles,
          selectedLightPreviewFile,
          setSelectedLightPreviewFile: handleLightPreviewFileSelectionChange,
          lightSourceAvailable: Boolean(lightFile),
          lightSourceMessage,
          onPreview: onLightPreview,
        }}
        lightFile={lightMetricFile}
        lightAdditionalFiles={lightAdditionalFiles}
        csvMapping={showManualMapping ? csvMapping : {}}
        csvSeparator={csvSeparator}
        lightPreviewLoaded={lightPreviewLoaded}
        lightPreviewData={lightPreviewData}
        selectedLightMetrics={selectedLightMetrics}
        setSelectedLightMetrics={setSelectedLightMetrics}
        lightMetricSettings={lightMetricSettings}
        setLightMetricSettings={setLightMetricSettings}
        lightSourceMessage={lightSourceMessage}
        onLightInspection={(data) => {
          if (!lightFile || data?.light_detection?.available !== false) return;
          setLightPreviewData({ ...data, light_preview_file_name: joinedParticipantMode ? joinedParticipantLabel : lightFile.name, light_preview_file_key: lightFileKey });
          setLightPreviewLoaded(true);
        }}
      />
    );
  } else if (currentStep === "9") {
    content = (
      <ResultsPanel
        title={appConfig.panels.results.title}
        consumerProxy={containsConsumerProxy}
        actigraphyFiles={actigraphyFiles}
        selectedAnalysisFileNames={selectedAnalysisFileNames}
        setSelectedAnalysisFileNames={setSelectedAnalysisFileNames}
        participantFileMode={participantFileMode}
        setParticipantFileMode={handleParticipantFileModeChange}
        multiFileResults={multiFileResults}
        onDownloadProcessedActivity={handleDownloadProcessedActivity}
        processedActivityDownloadState={processedActivityDownloadState}
        resultsGenerated={resultsGenerated}
        onGenerate={handleGenerateResults}
        selectedResultMetric={selectedResultMetric}
        setSelectedResultMetric={setSelectedResultMetric}
        selectedMetrics={resolvedSelectedMetrics}
        summaryResults={summaryResults}
        qcWarnings={qcWarnings}
        metricRegistry={metricRegistry}
        algorithmRegistry={algorithmRegistry}
        selectedAlgorithm={selectedAlgorithm}
        analysisConfig={resolvedAnalysisConfig}
        analysisError={analysisError}
        analysisLoading={analysisLoading}
        analysisProgress={analysisProgress}
        analysisMode={analysisMode}
        activityMapping={activityMapping}
        supportFileSummary={supportFileSummary}
        dataQuality={dataQuality}
        lightResults={lightResults}
        selectedLightMetrics={selectedLightMetrics}
        lightMetricSettings={lightMetricSettings}
        lightAnalysisError={lightAnalysisError}
      />
    );
  } else {
    content = (
      <ExportPanel
        title={appConfig.panels.export.title}
        exportRegistry={exportRegistry}
        exportPreferences={exportPreferences}
        onExportPreferencesChange={setExportPreferences}
        multiFileResults={multiFileResults}
        onDownloadProcessedActivity={handleDownloadProcessedActivity}
        processedActivityDownloadState={processedActivityDownloadState}
        resultsGenerated={resultsGenerated}
        summaryResults={summaryResults}
        qcWarnings={qcWarnings}
        metricRegistry={metricRegistry}
        algorithmRegistry={algorithmRegistry}
        analysisConfig={resolvedAnalysisConfig}
        selectedAlgorithm={selectedAlgorithm}
        analysisMode={analysisMode}
        supportFileSummary={supportFileSummary}
        dataQuality={dataQuality}
        lightResults={lightResults}
      />
    );
  }

  const canGoPrevious = currentStepIndex > 0;
  const canGoNext = currentStepIndex < workflowSteps.length - 1 && stepValidation.valid;

  return (
    <div
      className="app-center-aligned"
      style={{
        padding: 24,
        fontFamily: "Arial, sans-serif",
        background: "#f8fafc",
        minHeight: "100vh",
      }}
    >
      <div style={{ maxWidth: 1400, margin: "0 auto" }}>
        <div
          className="workflow-centered"
          style={{
            display: "grid",
            gridTemplateColumns: appConfig.layout.sidebarEnabled ? "310px minmax(0, 1fr)" : "1fr",
            gap: 24,
            alignItems: "start",
          }}
        >
          {appConfig.layout.sidebarEnabled && (
            <div className="workflow-sidebar-sticky" style={{ position: "sticky", top: 16, alignSelf: "start" }}>
              <WorkflowSidebar
                workflow={workflowSteps}
                currentStep={currentStep}
                maxUnlockedStep={consumerImportBusy ? "1" : maxUnlockedStep}
                visitedSteps={visitedSteps}
                onStepClick={goToStep}
              />
            </div>
          )}

          <div style={{ minWidth: 0, display: "grid", gap: 16 }}>
            <div className="app-header-centered" style={{ display: "flex", justifyContent: "center", alignItems: "center", gap: 16, flexWrap: "wrap", background: "white", border: "1px solid #e2e8f0", borderRadius: 20, padding: 20 }}>
              <div style={{ width: "100%", display: "grid", justifyItems: "center", gap: 8 }}>
                <BrandLogo width={250} />
                <h1 style={{ fontSize: 30, margin: 0 }}>{appConfig.appName}</h1>
                <p style={{ color: "#475569", margin: 0, lineHeight: 1.5, maxWidth: 900 }}>
                  Guided 10-step actigraphy workflow covering preprocessing, activity estimation, cleaning, sleep-wake classification, other sensors, analysis, results, and export.
                </p>
              </div>
              <section className="analysis-settings-panel" aria-labelledby="analysis-settings-title">
                <div className="analysis-settings-heading">
                  <h2 id="analysis-settings-title">Analysis settings</h2>
                  <InfoBubble text="Reuse algorithms, preprocessing, QC and metrics across recordings with matching formats, input frequencies and activity representations. Upload the recording(s) first. Compatibility checks use the server's Initial QC and may require processing each file again." />
                </div>
                <div className="analysis-settings-participant">
                  <label>
                    <input type="checkbox" checked={includeParticipantData} disabled={sessionBusy} onChange={e=>setIncludeParticipantData(e.target.checked)} />
                    <span>Include participant-specific information</span>
                  </label>
                  <InfoBubble text="Optional. Include diaries, masks, start/stop times, manual analysis intervals and support files. Full sessions require the original recording selection and may contain sensitive, unencrypted data. Leave unchecked to save a reusable analysis protocol without participant-specific information." />
                </div>
                <div className="analysis-settings-actions">
                  <button type="button" disabled={!actigraphyFiles.length || sessionBusy || analysisLoading || previewLoading || consumerImportBusy} onClick={saveSessionFile}>{includeParticipantData ? "Download full analysis session" : "Download analysis settings"}</button>
                  <button type="button" disabled={!actigraphyFiles.length || sessionBusy || analysisLoading || previewLoading || consumerImportBusy} onClick={()=>sessionInputRef.current?.click()}>Load analysis settings / session</button>
                  <input ref={sessionInputRef} type="file" accept=".json,application/json" hidden onChange={e=>{const file=e.target.files?.[0];e.target.value="";void importSessionFile(file);}} />
                </div>
                {sessionMessage && <div role="status" aria-live="polite" className="analysis-settings-status">{sessionMessage}</div>}
              </section>
              <div className="analysis-settings-links">
                <button
                  type="button"
                  onClick={() => setTermsOpen(true)}
                  style={{ padding: "10px 14px", borderRadius: 12, background: "white", color: "#0f172a", border: "1px solid #cbd5e1", cursor: "pointer", fontWeight: 700 }}
                >
                  Terms of Use
                </button>
                <button
                  type="button"
                  onClick={() => setDocumentationOpen((value) => !value)}
                  style={{ padding: "10px 14px", borderRadius: 12, background: documentationOpen ? "#0f172a" : "white", color: documentationOpen ? "white" : "#0f172a", border: "1px solid #cbd5e1", cursor: "pointer", fontWeight: 700 }}
                >
                  {documentationOpen ? "Close Documentation" : "Documentation"}
                </button>
              </div>
            </div>

            {ENABLE_AUTH_RUNS && (
              <>
                <AuthBar onUserChange={setCurrentUser} />
                {runSaveStatus && (
                  <div
                    style={{
                      background: runSaveStatus.startsWith("Saved") ? "#f0fdf4" : "#fef2f2",
                      border: runSaveStatus.startsWith("Saved") ? "1px solid #bbf7d0" : "1px solid #fecaca",
                      color: runSaveStatus.startsWith("Saved") ? "#166534" : "#b91c1c",
                      borderRadius: 12,
                      padding: 10,
                      fontSize: 14,
                    }}
                  >
                    {runSaveStatus}
                  </div>
                )}
                <RunHistoryPanel
                  user={currentUser}
                  refreshToken={runHistoryRefresh}
                  onLoadRun={handleLoadSavedRun}
                />
              </>
            )}

            {documentationOpen ? (
              <DocumentationPanel onClose={() => setDocumentationOpen(false)} />
            ) : (
              <div
                ref={workflowContentRef}
                className="workflow-page-centered"
                style={{ display: "grid", gap: 16, scrollMarginTop: 16 }}
              >
                {content}

                <div
                  style={{
                    display: "flex",
                    justifyContent: "center",
                    gap: 12,
                    alignItems: "center",
                    background: "white",
                    border: "1px solid #e2e8f0",
                    borderRadius: 16,
                    padding: 16,
                  }}
                >
                  <button
                    type="button"
                    onClick={goPrevious}
                    disabled={!canGoPrevious}
                    style={{
                      padding: "10px 16px",
                      borderRadius: 12,
                      background: canGoPrevious ? "white" : "#e2e8f0",
                      color: canGoPrevious ? "#0f172a" : "#94a3b8",
                      border: "1px solid #cbd5e1",
                      cursor: canGoPrevious ? "pointer" : "not-allowed",
                      fontWeight: 600,
                    }}
                  >
                    Previous
                  </button>

                  <div
                    style={{
                      flex: 1,
                      textAlign: "center",
                      color: stepValidation.valid ? "#64748b" : "#b91c1c",
                      fontSize: 14,
                    }}
                  >
                    {stepValidation.message}
                  </div>

                  <div style={{ display: "flex", gap: 10, justifyContent: "center" }}>
                    <button
                      type="button"
                      onClick={goNext}
                      disabled={!canGoNext}
                      style={{
                        padding: "10px 16px",
                        borderRadius: 12,
                        background: canGoNext ? "#0f172a" : "#94a3b8",
                        color: "white",
                        border: "none",
                        cursor: canGoNext ? "pointer" : "not-allowed",
                        fontWeight: 600,
                      }}
                    >
                      {currentStep === "8" ? "Go to Generate Results" : currentStep === "9" ? "Go to Export Outputs" : "Next"}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      {termsOpen && (
        <div
          role="presentation"
          onClick={() => setTermsOpen(false)}
          style={{ position: "fixed", inset: 0, zIndex: 3000, background: "rgba(15, 23, 42, 0.55)", display: "flex", alignItems: "center", justifyContent: "center", padding: 18 }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="terms-of-use-title"
            onClick={(event) => event.stopPropagation()}
            style={{ width: "min(920px, 100%)", maxHeight: "88vh", overflowY: "auto", background: "#f8fafc", borderRadius: 20, padding: 20, boxShadow: "0 28px 80px rgba(15,23,42,0.35)" }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, marginBottom: 14 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <BrandLogo width={105} compact />
                <div>
                  <div style={{ color: "#64748b", fontSize: 12, fontWeight: 800, textTransform: "uppercase", letterSpacing: "0.06em" }}>{appConfig.appName} · OBI-hosted web application</div>
                  <h2 id="terms-of-use-title" style={{ margin: "5px 0 0" }}>Terms of Use</h2>
                </div>
              </div>
              <button type="button" onClick={() => setTermsOpen(false)} aria-label="Close terms of use" style={{ width: 36, height: 36, borderRadius: 999, border: "none", background: "#e2e8f0", cursor: "pointer", fontSize: 22 }}>×</button>
            </div>
            <TermsOfUseContent />
          </div>
        </div>
      )}

      <FeedbackButton
        buildApiUrl={buildApiUrl}
        user={currentUser}
        context={{
          currentStep,
          fileName: actigraphyFile?.name || "",
          fileType: getExtension(actigraphyFile?.name || ""),
          fileSizeMb: actigraphyFile ? Number((actigraphyFile.size / (1024 * 1024)).toFixed(3)) : null,
          previewError,
          analysisError,
          fileError,
          endpoint: analysisError ? "api/analyze/basic" : previewError ? "api/preview/basic" : "",
          appVersion: import.meta.env.VITE_APP_VERSION || "frontend-dev",
          backendUrl: API_BASE_URL,
          requestId: analysisProgress.requestId || null,
          progress: analysisProgress,
          selectedFiles: Object.entries(uploadedFiles).flatMap(([category, files]) =>
            (files || []).map((file) => ({
              category,
              name: file.name,
              type: getExtension(file.name || ""),
              sizeMb: Number((file.size / (1024 * 1024)).toFixed(3)),
              selectedForAnalysis: category === "actigraphy"
                ? selectedAnalysisFileNames.includes(file.name)
                : null,
            }))
          ),
          configuration: {
            activityMapping,
            analysisMode,
            analysisScope,
            participantFileMode,
            selectedFamilies,
            selectedMetrics: resolvedSelectedMetrics,
            selectedAlgorithm,
            resolvedAnalysisConfig,
            sleepWindowSettings,
            supportFileSettings,
            analysisWindowSettings,
            selectedLightMetrics,
            lightMetricSettings,
            csvMapping: showManualMapping ? csvMapping : null,
            selectedPreviewFile,
            selectedLightPreviewFile,
            selectedAnalysisFileNames,
          },
          recentErrors: [
            previewError ? { area: "activity_preview", message: previewError } : null,
            analysisError ? { area: "activity_analysis", message: analysisError } : null,
            fileError ? { area: "file_upload", message: fileError } : null,
            lightAnalysisError ? { area: "light_analysis", message: lightAnalysisError } : null,
          ].filter(Boolean),
        }}
      />
    </div>
  );
}
