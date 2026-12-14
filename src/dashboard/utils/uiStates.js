import { classifyOperationalOutcome } from "../../services/apiError.js";

export const UI_OPERATIONAL_STATE = {
  LOADING: "LOADING",
  EMPTY: "EMPTY",
  UNAVAILABLE: "UNAVAILABLE",
  DEGRADED: "DEGRADED",
  ERROR: "ERROR",
  STALE: "STALE",
  READY: "READY",
};

const SENSITIVE_TEXT_PATTERNS = [
  /Traceback\s*\(most recent call last\)[\s\S]*/gi,
  /(?:[A-Za-z]:\\|\/(?:var|usr|opt|app|home|tmp|srv)\/)[^\s'"]+/g,
  /\b(?:postgres(?:ql)?|sqlite|mysql|redis|amqps?):\/\/[^\s'"]+/gi,
  /\b[\w.-]+\.(?:pkl|joblib|keras|h5|pt|pth|onnx)\b/gi,
];

/**
 * Strip accidental internal stack traces, file paths, DSNs, or artifact filenames
 * before displaying error messages in UI state banners.
 */
export function sanitizeUiErrorMessage(err, fallback = "The service encountered an unexpected issue. Please retry.") {
  const raw = typeof err === "string" ? err : err?.message;
  if (!raw || typeof raw !== "string") return fallback;
  let cleaned = raw;
  for (const pat of SENSITIVE_TEXT_PATTERNS) {
    cleaned = cleaned.replace(pat, "[redacted]");
  }
  cleaned = cleaned.replace(/\s+/g, " ").trim();
  return cleaned || fallback;
}

/**
 * Explicitly verify finite numbers without treating 0 as missing or failing.
 */
export function hasFiniteNumber(val) {
  if (val === null || val === undefined || val === "" || typeof val === "boolean") {
    return false;
  }
  const num = typeof val === "number" ? val : Number(val);
  return Number.isFinite(num);
}

/**
 * Guard retry actions against duplicate clicks or infinite automatic retry loops.
 */
export function canTriggerManualRetry({
  loading = false,
  retrying = false,
  inFlight = false,
  maxConsecutiveRetries = 5,
  consecutiveRetries = 0,
} = {}) {
  if (loading || retrying || inFlight) return false;
  if (consecutiveRetries >= maxConsecutiveRetries) return false;
  return true;
}

/**
 * Classify normalized HTTP / API error category into tailored user-facing guidance.
 */
export function describeErrorState(error, { serviceLabel = "Prediction service" } = {}) {
  if (!error) return null;
  const status = typeof error === "object" ? error.status : null;
  const category =
    (typeof error === "object" && error.category) ||
    (status === 401
      ? "auth"
      : status === 403
      ? "permission"
      : status === 400 || status === 422
      ? "validation"
      : status === 429
      ? "rate_limit"
      : status === 504
      ? "timeout"
      : status === 503 || status === 502
      ? "unavailable"
      : "internal");

  const isTimeout = Boolean(error?.isTimeout || category === "timeout");
  const isValidation = Boolean(error?.isValidationError || category === "validation");
  const isAuth = Boolean(error?.isAuthError || category === "auth");
  const isPermission = Boolean(error?.isPermissionError || category === "permission");
  const isRateLimit = Boolean(error?.isRateLimitError || category === "rate_limit");
  const isNetwork = Boolean(error?.isNetworkError || category === "network");
  const isUnavailable = Boolean(error?.isServiceUnavailable || category === "unavailable" || category === "bad_gateway");

  let title = `${serviceLabel} error`;
  let message = sanitizeUiErrorMessage(error);
  let retryAllowed = true;

  if (isValidation) {
    title = "Invalid operational input parameters";
    retryAllowed = false;
  } else if (isAuth) {
    title = "Authentication required";
    message = "Your clinical session has expired or requires sign-in before requesting real-data services.";
    retryAllowed = false;
  } else if (isPermission) {
    title = "Access restricted by role policy";
    message = "Your assigned role does not grant permission for this operation.";
    retryAllowed = false;
  } else if (isRateLimit) {
    title = "Request rate limit reached";
    message = error?.retryAfterSeconds
      ? `Too many requests sent. Please wait ${error.retryAfterSeconds}s before retrying.`
      : "Too many requests were sent in a short period. Please wait a moment and retry.";
  } else if (isTimeout) {
    title = `${serviceLabel} timed out`;
    message = `The ${serviceLabel.toLowerCase()} took longer than expected to respond.`;
  } else if (isNetwork) {
    title = "Network connection unavailable";
    message = `Unable to connect to the ${serviceLabel.toLowerCase()}. Check your connection and retry.`;
  } else if (isUnavailable) {
    title = `${serviceLabel} is currently unavailable`;
    message = `${serviceLabel} is temporarily unavailable. No new results could be generated.`;
  } else {
    title = `Unexpected ${serviceLabel.toLowerCase()} error`;
  }

  const resolvedCategory = isTimeout
    ? "timeout"
    : isValidation
    ? "validation"
    : isAuth
    ? "auth"
    : isPermission
    ? "permission"
    : isRateLimit
    ? "rate_limit"
    : isNetwork
    ? "network"
    : isUnavailable
    ? "unavailable"
    : category;

  return {
    category: resolvedCategory,
    title,
    message,
    status: status || (isTimeout ? 504 : isNetwork ? 0 : 500),
    requestId: typeof error === "object" ? error.requestId || null : null,
    details: Array.isArray(error?.errors) ? error.errors : [],
    retryAllowed,
    requiresSignIn: isAuth,
  };
}

/**
 * Determine whether previously valid cached/in-memory predictions can be preserved
 * cleanly as explicitly-labeled STALE results after a refresh failure.
 * Never preserves across mismatched operational inputs or REAL/DEMO modes.
 */
export function shouldPreserveStaleOnRefreshError({
  previousEnvelope,
  currentMode,
  currentInputSignature,
} = {}) {
  if (!previousEnvelope || !previousEnvelope.results) return false;
  if (previousEnvelope.mode !== currentMode) return false;
  if (
    currentInputSignature &&
    previousEnvelope.operational_state_version &&
    previousEnvelope.operational_state_version !== currentInputSignature
  ) {
    return false;
  }
  return true;
}

/**
 * Determine if a backend sub-engine returned a fallback/failed result that must NOT
 * be presented as a normal prediction.
 */
export function isEngineFallbackOrFailed({ overviewPayload = null, engineKey = null, modelPayload = null } = {}) {
  const st = engineKey ? overviewPayload?.engine_status?.[engineKey] : null;
  if (st === "failed" || st === "timeout" || st === "unavailable") {
    return { blocked: true, reason: `Backend ${engineKey.replace("_", " ")} engine status: ${st}` };
  }
  if (modelPayload && typeof modelPayload === "object") {
    if (modelPayload.is_available === false || String(modelPayload.status || "").toLowerCase() === "unavailable") {
      return { blocked: true, reason: modelPayload.error || "Model output marked unavailable by backend" };
    }
    if (String(modelPayload.model_name || "").includes("(Fallback)")) {
      return { blocked: true, reason: "Model engine failed and returned an unverified placeholder" };
    }
    if (modelPayload.data_quality?.status === "unavailable") {
      return { blocked: true, reason: modelPayload.data_quality?.warnings?.[0] || "Required signal data unavailable" };
    }
  }
  return { blocked: false, reason: null };
}

/**
 * Unified UI operational state resolver for ERFlow dashboard cards & routes.
 */
export function resolveModuleUiState({
  loading = false,
  error = null,
  payload = null,
  overviewPayload = null,
  engineKey = null,
  isStale = false,
  hasData = false,
  isEmpty = false,
  serviceLabel = "Prediction service",
} = {}) {
  const outcome = classifyOperationalOutcome(overviewPayload || payload, error);
  const engineCheck = isEngineFallbackOrFailed({ overviewPayload, engineKey, modelPayload: payload });

  if (loading && !hasData && !isStale) {
    return {
      state: UI_OPERATIONAL_STATE.LOADING,
      outcome,
      errorInfo: null,
      unavailableReason: null,
    };
  }

  if (error && !isStale) {
    const info = describeErrorState(error, { serviceLabel });
    if (info && (info.category === "unavailable" || info.category === "timeout")) {
      return {
        state: UI_OPERATIONAL_STATE.UNAVAILABLE,
        outcome,
        errorInfo: info,
        unavailableReason: info.message,
      };
    }
    return {
      state: UI_OPERATIONAL_STATE.ERROR,
      outcome,
      errorInfo: info,
      unavailableReason: null,
    };
  }

  if (isStale && hasData) {
    return {
      state: UI_OPERATIONAL_STATE.STALE,
      outcome,
      errorInfo: error ? describeErrorState(error, { serviceLabel }) : null,
      unavailableReason: null,
    };
  }

  if (engineCheck.blocked) {
    return {
      state: UI_OPERATIONAL_STATE.UNAVAILABLE,
      outcome: "model_unavailable",
      errorInfo: null,
      unavailableReason: engineCheck.reason,
    };
  }

  if (outcome === "partial_prediction" || payload?.data_quality?.status === "partial" || payload?.data_quality?.status === "insufficient_history") {
    return {
      state: UI_OPERATIONAL_STATE.DEGRADED,
      outcome,
      errorInfo: null,
      unavailableReason: payload?.data_quality?.warnings?.[0] || null,
    };
  }

  if (isEmpty || !hasData) {
    return {
      state: UI_OPERATIONAL_STATE.EMPTY,
      outcome,
      errorInfo: null,
      unavailableReason: null,
    };
  }

  return {
    state: UI_OPERATIONAL_STATE.READY,
    outcome,
    errorInfo: null,
    unavailableReason: null,
  };
}
