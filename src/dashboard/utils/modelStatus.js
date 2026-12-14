import { formatTimestampWithTimezone } from "./predictionMetadata.js";

export const MODEL_HEALTH_STATUS = {
  AVAILABLE: "AVAILABLE",
  DEGRADED: "DEGRADED",
  UNAVAILABLE: "UNAVAILABLE",
  VALIDATION_FAILED: "VALIDATION_FAILED",
  UNKNOWN: "UNKNOWN",
};

export const VALID_MODEL_HEALTH_STATUSES = new Set(Object.values(MODEL_HEALTH_STATUS));

export const MODEL_HEALTH_UI_CONFIG = {
  AVAILABLE: {
    status: "AVAILABLE",
    label: "AVAILABLE",
    shortLabel: "Available",
    tone: "teal",
    description: "Model artifact is loaded, manifest-verified, and responding within operational latency thresholds.",
  },
  DEGRADED: {
    status: "DEGRADED",
    label: "DEGRADED",
    shortLabel: "Degraded",
    tone: "amber",
    description: "Model is serving in a degraded state (elevated latency, inference errors, timeouts, or input drift detected).",
  },
  UNAVAILABLE: {
    status: "UNAVAILABLE",
    label: "UNAVAILABLE",
    shortLabel: "Unavailable",
    tone: "red",
    description: "Model artifact or backend inference service is currently unavailable.",
  },
  VALIDATION_FAILED: {
    status: "VALIDATION_FAILED",
    label: "VALIDATION FAILED",
    shortLabel: "Validation Failed",
    tone: "red",
    description: "Artifact integrity, checksum, schema, or compatibility verification failed. Do not rely on predictions.",
  },
  UNKNOWN: {
    status: "UNKNOWN",
    label: "UNKNOWN",
    shortLabel: "Unknown",
    tone: "muted",
    description: "Authoritative backend model health status could not be confirmed.",
  },
};

export const PRODUCTION_MODEL_SPECS = [
  {
    predictionKey: "forecast",
    monitoringKey: "patient_volume_model",
    modelId: "patient_volume_ridge",
    overviewVersionKey: "patient_volume",
    fallbackDisplayLabel: "Patient Arrival Forecaster",
  },
  {
    predictionKey: "waiting_time",
    monitoringKey: "waiting_time_model",
    modelId: "waiting_time_regressor",
    overviewVersionKey: "waiting_time",
    fallbackDisplayLabel: "Waiting Time Regressor",
  },
  {
    predictionKey: "crowding_risk",
    monitoringKey: "crowding_model",
    modelId: "crowding_classifier",
    overviewVersionKey: "crowding_risk",
    fallbackDisplayLabel: "Crowding Risk Classifier",
  },
  {
    predictionKey: "flow_pattern",
    monitoringKey: "flow_pattern_model",
    modelId: "flow_pattern_clusterer",
    overviewVersionKey: "flow_pattern",
    fallbackDisplayLabel: "Flow Pattern Clusterer",
  },
  {
    predictionKey: "surge_detection",
    monitoringKey: "high_demand_model",
    modelId: "surge_detector",
    overviewVersionKey: "surge_detection",
    fallbackDisplayLabel: "Hybrid Surge Detector",
  },
];

export const MODEL_KEY_LOOKUP = PRODUCTION_MODEL_SPECS.reduce((acc, item) => {
  acc[item.predictionKey] = item;
  acc[item.monitoringKey] = item;
  acc[item.modelId] = item;
  acc[item.overviewVersionKey] = item;
  return acc;
}, {});

export function normalizeModelVersion(version) {
  if (version === null || version === undefined || version === "") return null;
  const cleaned = String(version).trim().replace(/^v/i, "");
  return cleaned || null;
}

export function normalizeValidationStatusFail(validationStatus) {
  if (!validationStatus) return false;
  const upper = String(validationStatus).trim().toUpperCase();
  return upper.startsWith("FAIL") || upper.includes("VALIDATION_FAILED") || upper.includes("CHECKSUM_MISMATCH");
}

/**
 * Resolve the authoritative backend model health status without ever inferring
 * AVAILABLE merely from an HTTP 200 response or local heuristic.
 */
export function resolveAuthoritativeModelHealth({
  backendHealthStatus = null,
  manifestVerified = null,
  sha256Verified = null,
  validationStatus = null,
  engineStatus = null,
  isDemoMode = false,
  metadataUnavailable = false,
} = {}) {
  if (isDemoMode) {
    return MODEL_HEALTH_STATUS.UNKNOWN;
  }

  if (manifestVerified === false || sha256Verified === false || normalizeValidationStatusFail(validationStatus)) {
    return MODEL_HEALTH_STATUS.VALIDATION_FAILED;
  }

  const normalizedBackend = typeof backendHealthStatus === "string"
    ? backendHealthStatus.trim().toUpperCase().replace(/\s+/g, "_")
    : null;

  if (normalizedBackend && VALID_MODEL_HEALTH_STATUSES.has(normalizedBackend)) {
    return normalizedBackend;
  }

  if (engineStatus && typeof engineStatus === "string") {
    const normalizedEngine = engineStatus.trim().toLowerCase();
    if (normalizedEngine === "failed" || normalizedEngine === "unavailable" || normalizedEngine === "offline") {
      return MODEL_HEALTH_STATUS.UNAVAILABLE;
    }
    if (normalizedEngine === "degraded" || normalizedEngine === "timeout" || normalizedEngine === "partial") {
      return MODEL_HEALTH_STATUS.DEGRADED;
    }
  }

  if (metadataUnavailable) {
    return MODEL_HEALTH_STATUS.UNKNOWN;
  }

  return MODEL_HEALTH_STATUS.UNKNOWN;
}

/**
 * Compare the model version that produced a prediction payload against the deployed
 * backend manifest/health version without using any hardcoded version literals.
 */
export function detectModelVersionMismatch(predictionVersion, deployedVersion) {
  const pred = normalizeModelVersion(predictionVersion);
  const deployed = normalizeModelVersion(deployedVersion);
  if (!pred || !deployed) {
    return {
      hasMismatch: false,
      predictionVersion: pred,
      deployedVersion: deployed,
      message: null,
    };
  }
  const hasMismatch = pred !== deployed;
  return {
    hasMismatch,
    predictionVersion: pred,
    deployedVersion: deployed,
    message: hasMismatch
      ? `Version mismatch: prediction was generated by v${pred}, while backend deployed manifest reports v${deployed}.`
      : null,
  };
}

/**
 * Build warnings for UI banners & model panels without hiding operational caveats.
 */
export function collectModelWarnings({
  healthStatus = MODEL_HEALTH_STATUS.UNKNOWN,
  versionMismatch = null,
  metadataUnavailable = false,
  restrictedByRbac = false,
  isDemoMode = false,
  validationStatus = null,
  errorMessage = null,
} = {}) {
  const warnings = [];

  if (isDemoMode) {
    warnings.push({
      code: "DEMO_MODE",
      severity: "warning",
      message: "DEMO mode active: outputs are generated by the browser simulation engine, not production backend ML artifacts.",
    });
    return warnings;
  }

  if (healthStatus === MODEL_HEALTH_STATUS.VALIDATION_FAILED) {
    warnings.push({
      code: "VALIDATION_FAILED",
      severity: "critical",
      message: "Artifact manifest or SHA-256 validation failed. Prediction reliability cannot be guaranteed.",
    });
  } else if (healthStatus === MODEL_HEALTH_STATUS.UNAVAILABLE) {
    warnings.push({
      code: "MODEL_UNAVAILABLE",
      severity: "critical",
      message: errorMessage || "Model inference backend is unavailable. No verified predictions are being served.",
    });
  } else if (healthStatus === MODEL_HEALTH_STATUS.DEGRADED) {
    warnings.push({
      code: "MODEL_DEGRADED",
      severity: "warning",
      message: "Model is operating in a degraded state (errors, timeouts, elevated latency, or input drift recorded).",
    });
  }

  if (versionMismatch?.hasMismatch) {
    warnings.push({
      code: "VERSION_MISMATCH",
      severity: "warning",
      message: versionMismatch.message,
    });
  }

  if (metadataUnavailable) {
    warnings.push({
      code: "METADATA_UNAVAILABLE",
      severity: restrictedByRbac ? "info" : "warning",
      message: restrictedByRbac
        ? "Detailed manifest provenance and evaluation reports require monitoring permissions (monitoring:view)."
        : "Backend model metadata is temporarily unavailable; displaying verified payload fields only.",
    });
  }

  if (validationStatus && String(validationStatus).toUpperCase().includes("SYNTHETIC")) {
    warnings.push({
      code: "SYNTHETIC_CAVEAT",
      severity: "info",
      message: "Validation status reflects offline/synthetic benchmark evaluation only — not prospective clinical validation.",
    });
  }

  return warnings;
}

export function buildModelAvailabilityVsQualityNote(healthStatus, validationStatus) {
  const availabilitySummary =
    healthStatus === MODEL_HEALTH_STATUS.AVAILABLE
      ? "Operational Availability: Model artifact loaded and serving."
      : healthStatus === MODEL_HEALTH_STATUS.DEGRADED
      ? "Operational Availability: Serving in degraded condition."
      : healthStatus === MODEL_HEALTH_STATUS.VALIDATION_FAILED
      ? "Operational Availability: Blocked or unverified due to artifact validation failure."
      : healthStatus === MODEL_HEALTH_STATUS.UNAVAILABLE
      ? "Operational Availability: Offline / unavailable."
      : "Operational Availability: Status unconfirmed.";

  const qualitySummary = validationStatus
    ? `Predictive Quality (Separate Concern): ${validationStatus}. Loading successfully does not guarantee real-world clinical accuracy.`
    : "Predictive Quality (Separate Concern): Operational availability does not imply predictive or clinical accuracy; review offline evaluation metrics before acting.";

  return { availabilitySummary, qualitySummary };
}

/**
 * Merge authoritative backend sources (/api/models/metadata, /api/monitoring, /api/health,
 * and active prediction payload) into a single sanitized view-model for a specific ERFlow model.
 */
export function buildModelInfoRecord({
  identifier,
  registryState = null,
  predictionPayload = null,
  predictionMeta = null,
  isDemoMode = false,
  canViewDetailedMonitoring = false,
}) {
  const spec = MODEL_KEY_LOOKUP[identifier] || {
    predictionKey: identifier,
    monitoringKey: identifier,
    modelId: identifier,
    overviewVersionKey: identifier,
    fallbackDisplayLabel: identifier,
  };

  const manifestEntry =
    registryState?.manifestModels?.[spec.modelId] ||
    Object.values(registryState?.manifestModels || {}).find((m) => m.monitoring_key === spec.monitoringKey) ||
    null;

  const monitoringEntry = registryState?.monitoringModels?.[spec.monitoringKey] || null;
  const healthMap = registryState?.health?.model_health || {};
  const healthVersions = registryState?.health?.model_versions || {};

  const predictionVersion =
    predictionPayload?.model_version ||
    predictionMeta?.model_versions?.[spec.overviewVersionKey] ||
    null;

  const deployedVersion =
    manifestEntry?.model_version ||
    monitoringEntry?.model_version ||
    healthVersions?.[spec.monitoringKey] ||
    null;

  const versionMismatch = isDemoMode
    ? { hasMismatch: false, predictionVersion: normalizeModelVersion(predictionVersion), deployedVersion: null, message: null }
    : detectModelVersionMismatch(predictionVersion, deployedVersion);

  const rawBackendHealth =
    manifestEntry?.health_status ||
    monitoringEntry?.health_status ||
    healthMap?.[spec.monitoringKey] ||
    null;

  const manifestVerified =
    manifestEntry?.sha256_verified ??
    registryState?.manifestVerified ??
    registryState?.health?.manifest_verified ??
    null;

  const validationStatus =
    manifestEntry?.validation_status ||
    monitoringEntry?.validation_status ||
    predictionPayload?.validation_status ||
    null;

  const engineStatus = predictionMeta?.engine_status?.[spec.predictionKey] || null;

  const metadataUnavailable = !isDemoMode && !manifestEntry && !monitoringEntry && !registryState?.health;
  const restrictedByRbac = !isDemoMode && !canViewDetailedMonitoring && !manifestEntry;

  const healthStatus = resolveAuthoritativeModelHealth({
    backendHealthStatus: rawBackendHealth,
    manifestVerified,
    sha256Verified: manifestEntry?.sha256_verified ?? null,
    validationStatus,
    engineStatus,
    isDemoMode,
    metadataUnavailable: metadataUnavailable || (!rawBackendHealth && restrictedByRbac),
  });

  const lastLoadedRaw =
    manifestEntry?.last_loaded_at ||
    monitoringEntry?.last_loaded_at ||
    registryState?.lastLoadedAt ||
    registryState?.health?.last_loaded_at ||
    null;

  const lastEvalRaw =
    manifestEntry?.last_evaluation_timestamp ||
    monitoringEntry?.last_evaluation_timestamp ||
    null;

  const warnings = collectModelWarnings({
    healthStatus,
    versionMismatch,
    metadataUnavailable: metadataUnavailable || restrictedByRbac,
    restrictedByRbac,
    isDemoMode,
    validationStatus,
    errorMessage: registryState?.error || null,
  });

  const qualityNote = buildModelAvailabilityVsQualityNote(healthStatus, validationStatus);

  return {
    modelId: manifestEntry?.model_id || monitoringEntry?.model_id || spec.modelId,
    monitoringKey: spec.monitoringKey,
    modelName: isDemoMode
      ? predictionPayload?.model_name || `${spec.fallbackDisplayLabel} (DEMO)`
      : manifestEntry?.model_name ||
        monitoringEntry?.manifest_model_name ||
        monitoringEntry?.model_name ||
        predictionPayload?.model_name ||
        spec.fallbackDisplayLabel,
    modelVersion: isDemoMode
      ? predictionVersion || "DEMO"
      : deployedVersion || predictionVersion || null,
    predictionVersion: normalizeModelVersion(predictionVersion),
    deployedVersion: normalizeModelVersion(deployedVersion),
    algorithm: isDemoMode
      ? "Browser Demo Simulator"
      : manifestEntry?.model_algorithm ||
        manifestEntry?.model_type ||
        monitoringEntry?.model_algorithm ||
        null,
    lifecycleStage: isDemoMode
      ? "DEMO"
      : manifestEntry?.lifecycle_stage || monitoringEntry?.lifecycle_stage || null,
    validationStatus: isDemoMode ? "DEMO SIMULATION (NOT PRODUCTION ML)" : validationStatus,
    manifestVerified: isDemoMode ? false : manifestVerified,
    lastLoadedAt: lastLoadedRaw,
    lastLoadedMeta: formatTimestampWithTimezone(lastLoadedRaw),
    lastEvaluationTimestamp: lastEvalRaw,
    lastEvaluationMeta: formatTimestampWithTimezone(lastEvalRaw),
    evaluationReport: isDemoMode
      ? null
      : manifestEntry?.evaluation_report || monitoringEntry?.evaluation_report || null,
    evaluationDecision: isDemoMode
      ? null
      : manifestEntry?.evaluation_decision || monitoringEntry?.evaluation_decision || null,
    latestExperimentId: isDemoMode
      ? null
      : manifestEntry?.latest_experiment_id || monitoringEntry?.latest_experiment_id || null,
    trainingDatasetVersion: isDemoMode
      ? "Synthetic Demo State"
      : manifestEntry?.training_dataset_version || null,
    checksumPrefix: manifestEntry?.checksum_prefix || null,
    healthStatus,
    versionMismatch,
    metadataUnavailable,
    restrictedByRbac,
    warnings,
    availabilityVsQuality: qualityNote,
  };
}
