export const DATA_QUALITY_STATUS = {
  COMPLETE: "COMPLETE",
  PENDING: "PENDING",
  PARTIAL: "PARTIAL",
  MISSING_REQUIRED: "MISSING_REQUIRED",
  INSUFFICIENT_HISTORY: "INSUFFICIENT_HISTORY",
  UNAVAILABLE: "UNAVAILABLE",
};

export const DATA_QUALITY_UI_CONFIG = {
  COMPLETE: {
    status: "COMPLETE",
    label: "Complete Data",
    tone: "teal",
    description: "Required operational inputs and backend signals are present and valid.",
  },
  PENDING: {
    status: "PENDING",
    label: "Pending Evaluation",
    tone: "blue",
    description: "Prediction assessment has not completed yet for the current operational state.",
  },
  PARTIAL: {
    status: "PARTIAL",
    label: "Partial Data",
    tone: "amber",
    description: "Prediction is partially available; one or more signals or bounds are missing, fallback-derived, or estimated.",
  },
  MISSING_REQUIRED: {
    status: "MISSING_REQUIRED",
    label: "Missing Required Data",
    tone: "red",
    description: "One or more required operational inputs are null, omitted, or invalid.",
  },
  INSUFFICIENT_HISTORY: {
    status: "INSUFFICIENT_HISTORY",
    label: "Insufficient Historical Data",
    tone: "amber",
    description: "Historical observation window is absent or shorter than the model requirement.",
  },
  UNAVAILABLE: {
    status: "UNAVAILABLE",
    label: "Data Unavailable",
    tone: "red",
    description: "Prediction output or required monitoring signals could not be retrieved from the backend.",
  },
};

export const OPERATIONAL_FIELD_LABELS = {
  arrival_rate: "Patient arrival rate",
  occupancy_percent: "Occupancy information",
  patients_waiting: "Waiting queue count",
  available_beds: "Available bed capacity",
  available_doctors: "Active physician staffing",
  available_nurses: "Active nursing staffing",
  severity_level: "Average acuity / severity",
  waiting_time_minutes: "Observed waiting time",
  arrival_history: "Patient arrival history",
  recent_arrival_history: "Patient arrival history",
  prediction_interval: "Calibrated prediction interval",
  cluster_anomaly: "K-Means cluster anomaly signal",
  statistical_anomaly: "Statistical arrival Z-score signal",
  operational_threshold: "Occupancy capacity signal",
};

const BACKEND_STATUS_MAP = {
  complete: DATA_QUALITY_STATUS.COMPLETE,
  partial: DATA_QUALITY_STATUS.PARTIAL,
  missing_required: DATA_QUALITY_STATUS.MISSING_REQUIRED,
  insufficient_history: DATA_QUALITY_STATUS.INSUFFICIENT_HISTORY,
  unavailable: DATA_QUALITY_STATUS.UNAVAILABLE,
};

/**
 * Strictly inspect a single numeric field without ever treating explicit 0 as missing.
 * Distinguishes valid (including 0), null, omitted/empty, boolean, and invalid/non-finite.
 */
export function inspectFieldValue(obj, key, options = {}) {
  const hasOwn = obj !== null && obj !== undefined && Object.prototype.hasOwnProperty.call(obj, key);
  if (!hasOwn) {
    return { kind: "omitted", isMissing: true, isNull: false, isZero: false, isInvalid: false, isValid: false, value: undefined };
  }
  const raw = obj[key];
  if (raw === undefined || raw === "") {
    return { kind: "omitted", isMissing: true, isNull: false, isZero: false, isInvalid: false, isValid: false, value: undefined };
  }
  if (raw === null) {
    return { kind: "null", isMissing: true, isNull: true, isZero: false, isInvalid: false, isValid: false, value: null };
  }
  if (typeof raw === "boolean") {
    return { kind: "invalid", isMissing: false, isNull: false, isZero: false, isInvalid: true, isValid: false, value: raw };
  }
  const num = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(num)) {
    return { kind: "invalid", isMissing: false, isNull: false, isZero: false, isInvalid: true, isValid: false, value: raw };
  }
  const { min = -Infinity, max = Infinity } = options;
  if (num < min || num > max) {
    return { kind: "invalid", isMissing: false, isNull: false, isZero: num === 0, isInvalid: true, isValid: false, value: num };
  }
  return {
    kind: num === 0 ? "zero" : "valid",
    isMissing: false,
    isNull: false,
    isZero: num === 0,
    isInvalid: false,
    isValid: true,
    value: num,
  };
}

/**
 * Inspect required operational inputs for a specific module; optional omitted fields
 * are never flagged as unreliable or missing required data.
 */
export function inspectOperationalInputs(state, fieldSpecs = []) {
  const nullFields = [];
  const omittedFields = [];
  const invalidFields = [];
  const zeroFields = [];

  for (const spec of fieldSpecs) {
    const inspected = inspectFieldValue(state, spec.key, spec);
    if (inspected.isNull) {
      nullFields.push(spec.key);
    } else if (inspected.isMissing) {
      omittedFields.push(spec.key);
    } else if (inspected.isInvalid) {
      invalidFields.push(spec.key);
    } else if (inspected.isZero) {
      zeroFields.push(spec.key);
    }
  }

  return {
    nullFields,
    omittedFields,
    invalidFields,
    zeroFields,
    missingFields: [...nullFields, ...omittedFields],
    hasMissingRequired: nullFields.length > 0 || omittedFields.length > 0,
    hasInvalidRequired: invalidFields.length > 0,
  };
}

/**
 * Deduplicate warnings and caveats by normalized message or key so users are
 * never overwhelmed by repeated alerts for the same root data issue.
 */
export function dedupeWarnings(items = []) {
  const byMessage = new Map();
  for (const item of items) {
    if (!item) continue;
    const msg = typeof item === "string" ? item.trim() : String(item.message || "").trim();
    if (!msg) continue;
    const dedupeKey = msg.toLowerCase();
    const normalized =
      typeof item === "string"
        ? { code: "DATA_QUALITY_NOTICE", severity: "warning", field: null, message: msg, impact: null }
        : {
            code: item.code || "DATA_QUALITY_NOTICE",
            severity: item.severity || "warning",
            field: item.field || null,
            message: msg,
            impact: item.impact || null,
          };
    const existing = byMessage.get(dedupeKey);
    if (!existing) {
      byMessage.set(dedupeKey, normalized);
    } else if (!existing.impact && normalized.impact) {
      existing.impact = normalized.impact;
    }
  }
  return Array.from(byMessage.values());
}

function normalizeBackendStatus(raw) {
  if (!raw || typeof raw !== "string") return null;
  return BACKEND_STATUS_MAP[raw.trim().toLowerCase()] || null;
}

const SEVERITY_RANK = {
  UNAVAILABLE: 6,
  MISSING_REQUIRED: 5,
  INSUFFICIENT_HISTORY: 4,
  PARTIAL: 3,
  PENDING: 2,
  COMPLETE: 1,
};

function pickWorstStatus(statuses = []) {
  let best = DATA_QUALITY_STATUS.COMPLETE;
  let bestRank = 0;
  for (const st of statuses) {
    if (!st) continue;
    const rank = SEVERITY_RANK[st] || 1;
    if (rank > bestRank) {
      bestRank = rank;
      best = st;
    }
  }
  return best;
}

const MODULE_FIELD_REQUIREMENTS = {
  forecast: [
    { key: "arrival_rate", min: 0 },
  ],
  patient_volume: [
    { key: "arrival_rate", min: 0 },
  ],
  crowding_risk: [
    { key: "occupancy_percent", min: 0, max: 100 },
    { key: "patients_waiting", min: 0 },
    { key: "available_beds", min: 0 },
    { key: "available_doctors", min: 0 },
    { key: "available_nurses", min: 0 },
  ],
  waiting_time: [
    { key: "patients_waiting", min: 0 },
    { key: "arrival_rate", min: 0 },
    { key: "occupancy_percent", min: 0, max: 100 },
    { key: "available_beds", min: 0 },
    { key: "available_doctors", min: 0 },
    { key: "available_nurses", min: 0 },
  ],
  flow_pattern: [
    { key: "arrival_rate", min: 0 },
    { key: "occupancy_percent", min: 0, max: 100 },
    { key: "available_beds", min: 0 },
    { key: "available_doctors", min: 0 },
    { key: "available_nurses", min: 0 },
  ],
  surge_detection: [
    { key: "arrival_rate", min: 0 },
    { key: "occupancy_percent", min: 0, max: 100 },
  ],
  scenario_simulator: [
    { key: "arrival_rate", min: 0 },
    { key: "occupancy_percent", min: 0, max: 100 },
    { key: "patients_waiting", min: 0 },
    { key: "available_beds", min: 0 },
    { key: "available_doctors", min: 0 },
    { key: "available_nurses", min: 0 },
    { key: "severity_level", min: 1, max: 5 },
  ],
};

const FIELD_IMPACT_MESSAGES = {
  occupancy_percent: {
    crowding_risk: {
      message: "Occupancy information is unavailable. This assessment may be incomplete.",
      impact: "Bed occupancy is a primary driver of crowding severity classification and capacity alerts.",
    },
    surge_detection: {
      message: "One or more required detection signals are unavailable.",
      impact: "Occupancy threshold checks cannot verify capacity pressure when bed occupancy is missing.",
    },
  },
  arrival_rate: {
    surge_detection: {
      message: "One or more required detection signals are unavailable.",
      impact: "Diurnal arrival Z-score and spike detection depend on current patient arrival rates.",
    },
  },
  patients_waiting: {
    waiting_time: {
      message: "Waiting-time observation queue counts are unavailable or invalid.",
      impact: "Predicted triage wait durations rely heavily on current waiting queue depth.",
    },
  },
};

function labelFields(keys = []) {
  return keys.map((k) => OPERATIONAL_FIELD_LABELS[k] || k);
}

/**
 * Evaluate module-specific data quality by combining:
 * 1) Live operational input checks (zero !== missing; optional omitted !== unreliable)
 * 2) Authoritative backend `data_quality`, `engine_status`, `history_window`, and signal presence
 * 3) Service error/unavailability status
 */
export function assessModuleDataQuality({
  moduleKey,
  operationalState = null,
  predictionPayload = null,
  overviewPayload = null,
  validationErrors = null,
  error = null,
  loading = false,
  isDemoMode = false,
  horizon = null,
} = {}) {
  const warnings = [];
  const candidateStatuses = [];
  const missingSignals = [];
  const impactNotes = [];

  const reqSpecs = MODULE_FIELD_REQUIREMENTS[moduleKey] || [];
  const inputAudit = operationalState ? inspectOperationalInputs(operationalState, reqSpecs) : null;

  // Check client validationErrors object if provided (scenario/control form invalid values)
  if (validationErrors && typeof validationErrors === "object") {
    const relevantErrKeys = Object.keys(validationErrors).filter((k) => Boolean(validationErrors[k]));
    if (relevantErrKeys.length > 0) {
      candidateStatuses.push(DATA_QUALITY_STATUS.MISSING_REQUIRED);
      for (const k of relevantErrKeys) {
        missingSignals.push(OPERATIONAL_FIELD_LABELS[k] || k);
        warnings.push({
          code: "INVALID_OR_MISSING_INPUT",
          severity: "critical",
          field: k,
          message: `${OPERATIONAL_FIELD_LABELS[k] || k}: ${validationErrors[k]}`,
          impact: "Predictions using invalid or missing inputs are blocked or unreliable until corrected.",
        });
      }
    }
  }

  // Check missing / null / invalid required operational inputs (never flagging explicit 0)
  if (inputAudit && (inputAudit.hasMissingRequired || inputAudit.hasInvalidRequired)) {
    candidateStatuses.push(DATA_QUALITY_STATUS.MISSING_REQUIRED);
    for (const fieldKey of [...inputAudit.nullFields, ...inputAudit.omittedFields, ...inputAudit.invalidFields]) {
      const label = OPERATIONAL_FIELD_LABELS[fieldKey] || fieldKey;
      missingSignals.push(label);
      const custom = FIELD_IMPACT_MESSAGES[fieldKey]?.[moduleKey];
      const kindDesc = inputAudit.nullFields.includes(fieldKey)
        ? "null value"
        : inputAudit.invalidFields.includes(fieldKey)
        ? "invalid value"
        : "missing value";
      warnings.push({
        code: `${fieldKey.toUpperCase()}_UNAVAILABLE`,
        severity: "critical",
        field: fieldKey,
        message: custom ? custom.message : `${label} is unavailable (${kindDesc}). This assessment may be incomplete.`,
        impact: custom ? custom.impact : `${label} contributes directly to ${moduleKey.replace("_", " ")} inference accuracy.`,
      });
    }
  }

  // Backend service error check
  if (error) {
    candidateStatuses.push(DATA_QUALITY_STATUS.UNAVAILABLE);
    warnings.push({
      code: "BACKEND_UNAVAILABLE",
      severity: "critical",
      field: null,
      message: typeof error === "string" ? error : error.message || "Prediction backend is unavailable.",
      impact: "Live model predictions could not be computed due to service unavailability.",
    });
  }

  // Sub-engine failure / fallback check inside Overview
  const engineKey = moduleKey === "patient_volume" ? "forecast" : moduleKey;
  const engineSt = overviewPayload?.engine_status?.[engineKey];
  if (engineSt === "failed" || engineSt === "timeout") {
    candidateStatuses.push(DATA_QUALITY_STATUS.UNAVAILABLE);
    const engineLabel =
      engineKey === "surge_detection"
        ? "One or more required detection signals are unavailable."
        : `${moduleKey.replace("_", " ")} inference engine ${engineSt}.`;
    warnings.push({
      code: "ENGINE_DEGRADED",
      severity: "critical",
      field: engineKey,
      message: engineLabel,
      impact: "Fallback placeholder values may be present; operational decisions should not rely on unavailable engine outputs.",
    });
  }

  // Authoritative backend `data_quality` metadata if present
  const backendDq = predictionPayload?.data_quality;
  if (backendDq && typeof backendDq === "object") {
    const mapped = normalizeBackendStatus(backendDq.status);
    if (mapped) {
      candidateStatuses.push(mapped);
    }
    for (const f of backendDq.missing_fields || []) {
      missingSignals.push(OPERATIONAL_FIELD_LABELS[f] || f);
    }
    for (const f of backendDq.null_fields || []) {
      missingSignals.push(OPERATIONAL_FIELD_LABELS[f] || f);
    }
    for (const s of backendDq.unavailable_signals || []) {
      missingSignals.push(OPERATIONAL_FIELD_LABELS[s] || s);
    }
    for (const w of backendDq.warnings || []) {
      warnings.push({
        code: `BACKEND_${String(backendDq.status || "NOTICE").toUpperCase()}`,
        severity: mapped === DATA_QUALITY_STATUS.MISSING_REQUIRED || mapped === DATA_QUALITY_STATUS.UNAVAILABLE ? "critical" : "warning",
        field: null,
        message: w,
        impact: backendDq.impact_explanation || null,
      });
    }
    if (backendDq.impact_explanation) {
      impactNotes.push(backendDq.impact_explanation);
    }
  }

  // Module-specific response checks (honoring valid partial responses without false positives)
  if ((moduleKey === "forecast" || moduleKey === "patient_volume") && predictionPayload) {
    const hw = predictionPayload.history_window || backendDq?.history_status;
    if (predictionPayload.is_available === false || engineSt === "unavailable") {
      const provided = Number(hw?.provided_hours ?? 0);
      const required = Number(hw?.required_hours ?? 168);
      const isShortHistory =
        (provided > 0 && provided < required) ||
        ["MISSING_HISTORY", "INSUFFICIENT_REAL_HISTORY"].includes(predictionPayload.error_code);

      candidateStatuses.push(isShortHistory ? DATA_QUALITY_STATUS.INSUFFICIENT_HISTORY : DATA_QUALITY_STATUS.UNAVAILABLE);
      warnings.push({
        code: "FORECAST_HISTORY_UNAVAILABLE",
        severity: isShortHistory ? "warning" : "critical",
        field: "arrival_history",
        message:
          "Insufficient historical observations are available for this forecast horizon.",
        impact:
          hw && Number.isFinite(provided) && Number.isFinite(required)
            ? `Observed ${provided} of ${required} required contiguous hourly arrival records. Direct Ridge forecasting omits predictions rather than fabricating history.`
            : predictionPayload.error || "Forecast cannot be generated without verified arrival history.",
      });
    } else if (predictionPayload.prediction_interval && predictionPayload.prediction_interval.is_available === false) {
      candidateStatuses.push(DATA_QUALITY_STATUS.PARTIAL);
      missingSignals.push("Calibrated prediction interval");
      warnings.push({
        code: "INTERVAL_UNAVAILABLE",
        severity: "warning",
        field: "prediction_interval",
        message: `Calibrated uncertainty intervals are unavailable for the ${horizon || predictionPayload.horizon || "selected"} horizon.`,
        impact: predictionPayload.prediction_interval.unavailable_reason || "Central arrival forecast remains valid, but empirical confidence bounds are unavailable.",
      });
    }
  }

  if (moduleKey === "crowding_risk" && predictionPayload) {
    const rawLevel = predictionPayload.crowding_level;
    const hasProbs = predictionPayload.probabilities && Object.keys(predictionPayload.probabilities).length > 0;
    if (!rawLevel || !hasProbs || String(predictionPayload.model_name || "").includes("(Fallback)")) {
      candidateStatuses.push(
        String(predictionPayload.model_name || "").includes("(Fallback)")
          ? DATA_QUALITY_STATUS.UNAVAILABLE
          : DATA_QUALITY_STATUS.PARTIAL
      );
      if (!hasProbs) missingSignals.push("Class probability distribution");
      warnings.push({
        code: "CROWDING_PARTIAL",
        severity: "warning",
        field: "crowding_risk",
        message: "Occupancy information or crowding probability details are incomplete. This assessment may be partially constrained.",
        impact: "Verify bed occupancy and waiting-queue counts when acting on crowding severity.",
      });
    }
  }

  if (moduleKey === "waiting_time" && predictionPayload) {
    const waitMissing = inspectFieldValue(predictionPayload, "waiting_time_minutes", { min: 0 });
    if (waitMissing.isMissing || waitMissing.isInvalid || String(predictionPayload.model_name || "").includes("(Fallback)")) {
      candidateStatuses.push(
        String(predictionPayload.model_name || "").includes("(Fallback)")
          ? DATA_QUALITY_STATUS.UNAVAILABLE
          : DATA_QUALITY_STATUS.PARTIAL
      );
      missingSignals.push("Waiting-time prediction");
      warnings.push({
        code: "WAITING_TIME_UNAVAILABLE",
        severity: "critical",
        field: "waiting_time_minutes",
        message: "Waiting-time model output is unavailable or fallback-derived.",
        impact: "Displayed wait projections cannot be verified from live XGBoost inference.",
      });
    }
  }

  if (moduleKey === "flow_pattern" && predictionPayload) {
    const distMissing = inspectFieldValue(predictionPayload, "centroid_distance", { min: 0 });
    const simMissing = inspectFieldValue(predictionPayload, "similarity_score", { min: 0 });
    if (distMissing.isMissing || simMissing.isMissing || String(predictionPayload.model_name || "").includes("(Fallback)")) {
      candidateStatuses.push(
        String(predictionPayload.model_name || "").includes("(Fallback)")
          ? DATA_QUALITY_STATUS.UNAVAILABLE
          : DATA_QUALITY_STATUS.PARTIAL
      );
      missingSignals.push("K-Means centroid distance");
      warnings.push({
        code: "FLOW_PATTERN_PARTIAL",
        severity: "warning",
        field: "centroid_distance",
        message: "Flow pattern cluster proximity metrics are unavailable or fallback-derived.",
        impact: "Cluster assignment is displayed without full geometric distance calibration.",
      });
    }
  }

  if (moduleKey === "surge_detection" && predictionPayload && !isDemoMode) {
    const signalsObj = predictionPayload.signals;
    const requiredSignalKeys = ["cluster_anomaly", "statistical_anomaly", "operational_threshold"];
    const absentSignals = !signalsObj || typeof signalsObj !== "object"
      ? requiredSignalKeys
      : requiredSignalKeys.filter((k) => !signalsObj[k] || typeof signalsObj[k] !== "object");

    if (absentSignals.length > 0 || String(predictionPayload.model_name || "").includes("(Fallback)")) {
      candidateStatuses.push(
        absentSignals.length === requiredSignalKeys.length || String(predictionPayload.model_name || "").includes("(Fallback)")
          ? DATA_QUALITY_STATUS.UNAVAILABLE
          : DATA_QUALITY_STATUS.PARTIAL
      );
      for (const sk of labelFields(absentSignals)) {
        missingSignals.push(sk);
      }
      warnings.push({
        code: "SURGE_SIGNALS_UNAVAILABLE",
        severity: "critical",
        field: "signals",
        message: "One or more required detection signals are unavailable.",
        impact: `Unavailable surge component(s): ${labelFields(absentSignals).join(", ")}. Surge detection may miss multi-signal anomalies.`,
      });
    }
  }

  // Distinguish true backend engine failure from initial/in-flight pending evaluation
  if (!predictionPayload && !error && moduleKey !== "scenario_simulator" && !inputAudit?.hasMissingRequired && !inputAudit?.hasInvalidRequired) {
    const engineStatusRaw = String(overviewPayload?.engine_status?.[moduleKey] || "").toLowerCase();
    if (engineStatusRaw === "failed" || engineStatusRaw === "unavailable" || engineStatusRaw === "error") {
      candidateStatuses.push(DATA_QUALITY_STATUS.UNAVAILABLE);
      warnings.push({
        code: "ENGINE_UNAVAILABLE",
        severity: "critical",
        field: null,
        message: "The backend engine reported an execution failure for this module.",
        impact: "Prediction output could not be generated for this module. Retry this module or inspect service health.",
      });
    } else {
      candidateStatuses.push(DATA_QUALITY_STATUS.PENDING);
      warnings.push({
        code: loading ? "PREDICTION_LOADING" : "PREDICTION_PENDING",
        severity: "info",
        field: null,
        message: loading
          ? "Fetching live backend prediction assessment for this module..."
          : "Backend prediction evaluation has not completed for the current operational state yet.",
        impact: loading
          ? "Module completeness will update as soon as the prediction response finishes."
          : "Run or refresh predictions to evaluate input and signal completeness.",
      });
    }
  }

  const dedupedWarnings = dedupeWarnings(warnings);
  const status = pickWorstStatus(candidateStatuses);
  const uniqueMissingSignals = [...new Set(missingSignals)];
  const historyWindow = predictionPayload?.history_window || backendDq?.history_status || null;

  return {
    moduleKey,
    status,
    config: DATA_QUALITY_UI_CONFIG[status] || DATA_QUALITY_UI_CONFIG.UNAVAILABLE,
    warnings: dedupedWarnings,
    missingSignals: uniqueMissingSignals,
    estimatedFields: [...(backendDq?.estimated_fields || [])],
    zeroFields: inputAudit?.zeroFields || [],
    impactExplanation:
      impactNotes[0] ||
      dedupedWarnings.find((w) => w.impact)?.impact ||
      null,
    historyWindow,
    isComplete: status === DATA_QUALITY_STATUS.COMPLETE,
    isPartial: status === DATA_QUALITY_STATUS.PARTIAL,
    isDemoMode: Boolean(isDemoMode),
  };
}

/**
 * Produce a consolidated, deduplicated data-quality summary across all ERFlow pillars
 * for the Overview dashboard.
 */
export function assessOverviewDataQuality({
  operationalState = null,
  predictions = null,
  error = null,
  loading = false,
  validationErrors = null,
  isDemoMode = false,
} = {}) {
  const pillars = [
    {
      key: "forecast",
      title: "Patient Arrival History",
      assessment: assessModuleDataQuality({
        moduleKey: "forecast",
        operationalState,
        predictionPayload: predictions?.forecast || null,
        overviewPayload: predictions,
        validationErrors,
        error,
        loading,
        isDemoMode,
      }),
    },
    {
      key: "crowding_risk",
      title: "Occupancy & Crowding Risk",
      assessment: assessModuleDataQuality({
        moduleKey: "crowding_risk",
        operationalState,
        predictionPayload: predictions?.crowding_risk || null,
        overviewPayload: predictions,
        validationErrors,
        error,
        loading,
        isDemoMode,
      }),
    },
    {
      key: "waiting_time",
      title: "Waiting-Time Observations",
      assessment: assessModuleDataQuality({
        moduleKey: "waiting_time",
        operationalState,
        predictionPayload: predictions?.waiting_time || null,
        overviewPayload: predictions,
        validationErrors,
        error,
        loading,
        isDemoMode,
      }),
    },
    {
      key: "flow_pattern",
      title: "Flow Pattern Signals",
      assessment: assessModuleDataQuality({
        moduleKey: "flow_pattern",
        operationalState,
        predictionPayload: predictions?.flow_pattern || null,
        overviewPayload: predictions,
        validationErrors,
        error,
        loading,
        isDemoMode,
      }),
    },
    {
      key: "surge_detection",
      title: "Surge Detection Signals",
      assessment: assessModuleDataQuality({
        moduleKey: "surge_detection",
        operationalState,
        predictionPayload: predictions?.surge_detection || null,
        overviewPayload: predictions,
        validationErrors,
        error,
        loading,
        isDemoMode,
      }),
    },
  ];

  const allStatuses = pillars.map((p) => p.assessment.status);
  const allComplete = allStatuses.every((s) => s === DATA_QUALITY_STATUS.COMPLETE);
  const allPending = allStatuses.every((s) => s === DATA_QUALITY_STATUS.PENDING);
  const allUnavailable = allStatuses.every((s) => s === DATA_QUALITY_STATUS.UNAVAILABLE);

  let overallStatus = DATA_QUALITY_STATUS.COMPLETE;
  if (allPending) {
    overallStatus = DATA_QUALITY_STATUS.PENDING;
  } else if (allUnavailable) {
    overallStatus = DATA_QUALITY_STATUS.UNAVAILABLE;
  } else if (!allComplete) {
    // Preserve MISSING_REQUIRED when required inputs are broken; otherwise consolidated mix is PARTIAL
    if (allStatuses.includes(DATA_QUALITY_STATUS.MISSING_REQUIRED)) {
      overallStatus = DATA_QUALITY_STATUS.MISSING_REQUIRED;
    } else if (allStatuses.some((s) => s === DATA_QUALITY_STATUS.COMPLETE)) {
      overallStatus = DATA_QUALITY_STATUS.PARTIAL;
    } else {
      overallStatus = pickWorstStatus(allStatuses);
    }
  }

  const combinedWarnings = dedupeWarnings(
    pillars.flatMap((p) => p.assessment.warnings)
  );
  const combinedMissing = [
    ...new Set(pillars.flatMap((p) => p.assessment.missingSignals)),
  ];

  return {
    overallStatus,
    config: DATA_QUALITY_UI_CONFIG[overallStatus] || DATA_QUALITY_UI_CONFIG.UNAVAILABLE,
    pillars,
    warnings: combinedWarnings,
    missingSignals: combinedMissing,
    isDemoMode: Boolean(isDemoMode),
  };
}
