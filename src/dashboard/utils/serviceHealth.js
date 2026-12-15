import { PRODUCTION_MODEL_SPECS } from "./modelStatus.js";

export const SERVICE_AVAILABILITY_STATUS = {
  OPERATIONAL: "OPERATIONAL",
  DEGRADED: "DEGRADED",
  UNAVAILABLE: "UNAVAILABLE",
  UNKNOWN: "UNKNOWN",
  CHECKING: "CHECKING",
  DEMO: "DEMO",
};

const ENGINE_DISPLAY_LABELS = {
  forecast: "Forecast",
  waiting_time: "Wait Time",
  crowding_risk: "Crowding",
  flow_pattern: "Flow Patterns",
  surge_detection: "Surge",
};

function mapHealthAndRuntimeToStatus({
  isRealMode,
  engineRuntimeStatus,
  health,
  healthLoading,
  healthError,
  manifestVerified,
  healthModelStatus,
  predictionsError,
  predictionKey = null,
  forecastErrorCode = null,
}) {
  if (!isRealMode) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.DEMO,
      label: "Simulated",
      tone: "amber",
    };
  }

  const runtime = typeof engineRuntimeStatus === "string" ? engineRuntimeStatus.trim().toLowerCase() : null;
  const modelHealth = typeof healthModelStatus === "string" ? healthModelStatus.trim().toUpperCase() : null;
  const isMissingForecastHistory =
    predictionKey === "forecast" &&
    (runtime === "awaiting_history" ||
      ["MISSING_HISTORY", "INSUFFICIENT_HISTORY", "MISSING_TIMESTAMPS", "INSUFFICIENT_REAL_HISTORY"].includes(
        String(forecastErrorCode || "").toUpperCase()
      ));

  if (
    isMissingForecastHistory &&
    modelHealth === "AVAILABLE" &&
    health?.artifacts_loaded !== false &&
    manifestVerified !== false
  ) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL,
      label: "Awaiting History",
      tone: "teal",
    };
  }

  if (
    runtime === "unavailable" ||
    modelHealth === "UNAVAILABLE" ||
    modelHealth === "VALIDATION_FAILED" ||
    health?.artifacts_loaded === false
  ) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.UNAVAILABLE,
      label: modelHealth === "VALIDATION_FAILED" ? "Validation Failed" : "Unavailable",
      tone: "red",
    };
  }

  if (
    runtime === "failed" ||
    runtime === "error" ||
    runtime === "timeout" ||
    runtime === "degraded" ||
    modelHealth === "DEGRADED" ||
    manifestVerified === false
  ) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.DEGRADED,
      label: runtime === "timeout" ? "Timed Out" : "Degraded",
      tone: "amber",
    };
  }

  if (runtime === "success") {
    return {
      status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL,
      label: "Operational",
      tone: "teal",
    };
  }

  if (healthError && !health) {
    return {
      // A failed health probe says model availability could not be verified.
      // Only explicit artifact/model health or runtime failures prove ML is offline.
      status: SERVICE_AVAILABILITY_STATUS.UNKNOWN,
      label: "Not Verified",
      tone: "muted",
    };
  }

  if (healthLoading && !health) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.CHECKING,
      label: "Checking",
      tone: "blue",
    };
  }

  if (health) {
    if (modelHealth === "AVAILABLE" && health.artifacts_loaded !== false && manifestVerified !== false) {
      return {
        status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL,
        label: "Operational",
        tone: "teal",
      };
    }
    if (health.status === "initializing") {
      return {
        status: SERVICE_AVAILABILITY_STATUS.CHECKING,
        label: "Initializing",
        tone: "blue",
      };
    }
    if (modelHealth === "UNKNOWN" || !modelHealth) {
      return {
        status: SERVICE_AVAILABILITY_STATUS.UNKNOWN,
        label: "Status Unknown",
        tone: "muted",
      };
    }
  }

  if (predictionsError && !predictionsError.isAuthError && !predictionsError.isPermissionError && !predictionsError.isValidationError) {
    return {
      status: SERVICE_AVAILABILITY_STATUS.UNAVAILABLE,
      label: "Offline",
      tone: "red",
    };
  }

  return {
    status: SERVICE_AVAILABILITY_STATUS.UNKNOWN,
    label: "Status Unknown",
    tone: "muted",
  };
}

/**
 * Derive authoritative service-availability summary from real health-check endpoints
 * (/api/health, model manifest, database status) and runtime engine statuses.
 * Never infers availability solely from missing errors, and keeps chatbot availability
 * strictly isolated so chatbot downtime does not disable ML dashboard modules.
 */
export function resolvePredictionServicesSummary({
  isRealMode = true,
  health = null,
  healthLoading = false,
  healthError = null,
  manifestVerified = null,
  modelStatus = null,
  overviewPayload = null,
  predictionsError = null,
  chatbotHealth = null,
  chatbotError = null,
} = {}) {
  const engines = PRODUCTION_MODEL_SPECS.map((spec) => {
    const engineRuntimeStatus =
      overviewPayload?.engine_status?.[spec.predictionKey] ||
      modelStatus?.[spec.predictionKey] ||
      null;
    const healthModelStatus = health?.model_health?.[spec.monitoringKey] || null;
    const resolved = mapHealthAndRuntimeToStatus({
      isRealMode,
      engineRuntimeStatus,
      health,
      healthLoading,
      healthError,
      manifestVerified: manifestVerified ?? health?.manifest_verified ?? null,
      healthModelStatus,
      predictionsError,
      predictionKey: spec.predictionKey,
      forecastErrorCode: overviewPayload?.forecast?.error_code || null,
    });

    return {
      key: spec.predictionKey,
      monitoringKey: spec.monitoringKey,
      name: ENGINE_DISPLAY_LABELS[spec.predictionKey] || spec.fallbackDisplayLabel,
      status: resolved.status,
      statusLabel: resolved.label,
      tone: resolved.tone,
    };
  });

  let database = null;
  if (!isRealMode) {
    database = { status: SERVICE_AVAILABILITY_STATUS.DEMO, label: "Simulated", tone: "amber" };
  } else if (health?.database) {
    database = health.database.connected
      ? { status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL, label: "Connected", tone: "teal" }
      : { status: SERVICE_AVAILABILITY_STATUS.DEGRADED, label: "Disconnected", tone: "amber" };
  } else if (healthError && !health) {
    database = { status: SERVICE_AVAILABILITY_STATUS.UNAVAILABLE, label: "Unavailable", tone: "red" };
  } else {
    database = { status: SERVICE_AVAILABILITY_STATUS.UNKNOWN, label: "Unknown", tone: "muted" };
  }

  // Auxiliary microservice status: strictly isolated from core ML service availability
  let chatbot = null;
  if (!isRealMode) {
    chatbot = { status: SERVICE_AVAILABILITY_STATUS.DEMO, label: "Demo Assistant", tone: "amber" };
  } else if (chatbotHealth?.status === "healthy") {
    chatbot = { status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL, label: "Online", tone: "teal" };
  } else if (chatbotHealth?.status === "degraded") {
    chatbot = { status: SERVICE_AVAILABILITY_STATUS.DEGRADED, label: "Degraded (Backend/RAG)", tone: "amber" };
  } else if (chatbotError) {
    chatbot = { status: SERVICE_AVAILABILITY_STATUS.UNAVAILABLE, label: "Offline (Isolated)", tone: "muted" };
  } else {
    chatbot = { status: SERVICE_AVAILABILITY_STATUS.UNKNOWN, label: "Unknown", tone: "muted" };
  }

  let overall;
  if (!isRealMode) {
    overall = {
      status: SERVICE_AVAILABILITY_STATUS.DEMO,
      label: "DEMO (Simulated)",
      tone: "amber",
    };
  } else {
    const unavailableCount = engines.filter((e) => e.status === SERVICE_AVAILABILITY_STATUS.UNAVAILABLE).length;
    const degradedCount = engines.filter((e) => e.status === SERVICE_AVAILABILITY_STATUS.DEGRADED).length;
    const operationalCount = engines.filter((e) => e.status === SERVICE_AVAILABILITY_STATUS.OPERATIONAL).length;
    const checkingCount = engines.filter((e) => e.status === SERVICE_AVAILABILITY_STATUS.CHECKING).length;

    if (unavailableCount === engines.length) {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.UNAVAILABLE,
        label: "Backend Unavailable",
        tone: "red",
      };
    } else if (
      unavailableCount > 0 ||
      degradedCount > 0 ||
      health?.status === "degraded" ||
      database.status === SERVICE_AVAILABILITY_STATUS.DEGRADED ||
      manifestVerified === false
    ) {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.DEGRADED,
        label: operationalCount > 0 ? "Partial Availability" : "Degraded",
        tone: "amber",
      };
    } else if (checkingCount > 0 && operationalCount === 0) {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.CHECKING,
        label: "Checking Health...",
        tone: "blue",
      };
    } else if (operationalCount === engines.length) {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.OPERATIONAL,
        label: "All Services Operational",
        tone: "teal",
      };
    } else if (operationalCount > 0) {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.DEGRADED,
        label: `${operationalCount}/${engines.length} Verified`,
        tone: "amber",
      };
    } else {
      overall = {
        status: SERVICE_AVAILABILITY_STATUS.UNKNOWN,
        label: "Status Unknown",
        tone: "muted",
      };
    }
  }

  const normalizeCanonicalServiceStatus = (statusStr, fallback = "UNKNOWN") => {
    const up = String(statusStr || "").trim().toUpperCase();
    if (up === "OPERATIONAL" || up === "AVAILABLE") return "AVAILABLE";
    if (up === "DEGRADED" || up === "CHECKING") return "DEGRADED";
    if (up === "UNAVAILABLE" || up === "VALIDATION_FAILED") return "UNAVAILABLE";
    if (up === "DEMO") return "AVAILABLE";
    return fallback;
  };

  const backendServices = health?.services && typeof health.services === "object" ? health.services : {};

  const services = !isRealMode
    ? {
        mainApi: { status: "AVAILABLE", label: "Simulated (DEMO)" },
        authService: { status: "AVAILABLE", label: "Active" },
        predictionServices: { status: "AVAILABLE", label: "Simulated (DEMO)" },
        mlModels: { status: "AVAILABLE", label: "Simulated (DEMO)" },
        database: { status: "AVAILABLE", label: "Simulated (DEMO)" },
        chatbot: { status: "AVAILABLE", label: "Simulated (DEMO)" },
      }
    : {
        mainApi: {
          status: normalizeCanonicalServiceStatus(
            backendServices.main_api?.status || (health ? "AVAILABLE" : healthError ? "UNAVAILABLE" : "UNKNOWN")
          ),
          label: health ? "Available" : healthError ? "Unavailable" : healthLoading ? "Checking" : "Unknown",
        },
        authService: {
          status: normalizeCanonicalServiceStatus(
            backendServices.auth_service?.status || (health ? "AVAILABLE" : healthError ? "UNAVAILABLE" : "UNKNOWN")
          ),
          label: backendServices.auth_service?.status || (health ? "Available" : healthError ? "Unavailable" : "Unknown"),
        },
        predictionServices: {
          status: normalizeCanonicalServiceStatus(
            backendServices.prediction_services?.status || overall.status
          ),
          label: overall.label,
        },
        mlModels: {
          status: normalizeCanonicalServiceStatus(
            backendServices.ml_models?.status || overall.status
          ),
          label: `${engines.filter((e) => e.status === SERVICE_AVAILABILITY_STATUS.OPERATIONAL).length}/${engines.length} Verified`,
        },
        database: {
          status: normalizeCanonicalServiceStatus(
            backendServices.database?.status || database.status
          ),
          label: database.label,
        },
        chatbot: {
          status: normalizeCanonicalServiceStatus(chatbot.status),
          label: chatbot.label,
        },
      };

  return {
    overall,
    engines,
    database,
    chatbot,
    services,
    checkedAt: health ? new Date().toISOString() : null,
  };
}
