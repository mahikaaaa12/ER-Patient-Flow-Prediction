/**
 * Shared frontend API error parsing and hospital input validation helpers.
 */

const INTEGER_RANGES = [
  { key: "hour_of_day", min: 0, max: 23, label: "Hour of day" },
  { key: "day_of_week", min: 0, max: 6, label: "Day of week" },
  { key: "month", min: 1, max: 12, label: "Month" },
];

const NON_NEGATIVE_FIELDS = [
  { key: "arrival_rate", label: "Arrival rate" },
  { key: "available_beds", label: "Available beds" },
  { key: "available_doctors", label: "Available doctors" },
  { key: "available_nurses", label: "Available nurses" },
  { key: "patients_waiting", label: "Patients waiting" },
];

const STATUS_DEFAULT_CODES = {
  400: "BAD_REQUEST",
  401: "UNAUTHORIZED",
  403: "FORBIDDEN",
  404: "NOT_FOUND",
  409: "CONFLICT",
  422: "VALIDATION_ERROR",
  429: "RATE_LIMIT_EXCEEDED",
  500: "INTERNAL_SERVER_ERROR",
  502: "BAD_GATEWAY",
  503: "SERVICE_UNAVAILABLE",
  504: "GATEWAY_TIMEOUT",
};

export function createRequestId(prefix = "fe") {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function sanitizeClientErrorText(rawMessage, fallback = "An unexpected error occurred.") {
  if (!rawMessage) return fallback;
  let cleaned = String(rawMessage).split("Traceback (most recent call last):")[0];
  cleaned = cleaned.replace(/(?:postgres(?:ql)?(?:\+\w+)?|sqlite(?:\+\w+)?|mysql(?:\+\w+)?):\/\/[^\s'"]+/gi, "[redacted-dsn]");
  cleaned = cleaned.replace(/\bBearer\s+[A-Za-z0-9\-._~+/]+=*/gi, "Bearer [redacted-token]");
  cleaned = cleaned.replace(/(?:[A-Za-z]:\\[^\s'"]+|\/(?:[\w.-]+\/)+[\w.-]+)/g, "[internal-path]");
  cleaned = cleaned.replace(/\s+/g, " ").trim();
  if (!cleaned) return fallback;
  return cleaned.length > 280 ? `${cleaned.slice(0, 277)}...` : cleaned;
}

export function isAbortError(error) {
  return Boolean(error && (error.isAborted || error.name === "AbortError"));
}

export function classifyErrorCategory(status, errorCode = "", { isNetworkError = false, isTimeout = false, isMalformedResponse = false } = {}) {
  if (isTimeout || status === 504 || errorCode === "INFERENCE_EXECUTION_TIMEOUT" || errorCode === "GATEWAY_TIMEOUT") {
    return "timeout";
  }
  if (isMalformedResponse || errorCode === "MALFORMED_RESPONSE") {
    return "bad_gateway";
  }
  if (isNetworkError || status === 503 || errorCode === "SERVICE_UNAVAILABLE" || errorCode === "NETWORK_ERROR") {
    return "unavailable";
  }
  if (status === 400 || status === 422) return "validation";
  if (status === 401) return "auth";
  if (status === 403) return "permission";
  if (status === 404) return "not_found";
  if (status === 409) return "conflict";
  if (status === 429) return "rate_limit";
  if (status === 502) return "bad_gateway";
  if (status >= 500) return "internal";
  return "http_error";
}

function formatDetailItem(item) {
  if (typeof item === "string") return item;
  if (item && typeof item === "object") {
    const field = Array.isArray(item.loc)
      ? item.loc.filter((part) => !["body", "query", "path"].includes(String(part))).join(".")
      : item.field;
    const msg = item.msg || item.message || "Invalid value";
    return field ? `${field}: ${msg}` : msg;
  }
  return String(item);
}

/**
 * Parse canonical `{success: false, error: {...}}` or legacy FastAPI error payloads cleanly.
 */
export function parseApiErrorResponse(errJson, status, statusText = "", extra = {}) {
  const fallback = `HTTP ${status}${statusText ? ` ${statusText}` : ""}`.trim();
  const isValidationError = status === 400 || status === 422;
  const fallbackCode = STATUS_DEFAULT_CODES[status] || (isValidationError ? "VALIDATION_ERROR" : "HTTP_ERROR");
  const fallbackReqId = extra.requestId || null;
  const retryAfterSeconds = extra.retryAfterSeconds ?? null;

  if (!errJson || typeof errJson !== "object") {
    const category = classifyErrorCategory(status, fallbackCode, extra);
    return {
      success: false,
      message: fallback,
      errorCode: fallbackCode,
      field: null,
      errors: [],
      details: [],
      requestId: fallbackReqId,
      status,
      category,
      retryAfterSeconds,
      isValidationError,
      isAuthError: category === "auth",
      isPermissionError: category === "permission",
      isRateLimitError: category === "rate_limit",
      isServiceUnavailable: category === "unavailable",
      isTimeout: category === "timeout",
      isMalformedResponse: Boolean(extra.isMalformedResponse || fallbackCode === "MALFORMED_RESPONSE"),
      isNetworkError: Boolean(extra.isNetworkError),
      isInternalError: category === "internal" || category === "bad_gateway",
    };
  }

  const canonicalErr = errJson.error && typeof errJson.error === "object" ? errJson.error : null;
  const rawErrors = Array.isArray(canonicalErr?.details)
    ? canonicalErr.details
    : Array.isArray(errJson.errors)
      ? errJson.errors
      : [];

  const resolvedCode =
    canonicalErr?.code ||
    errJson.error_code ||
    rawErrors[0]?.code ||
    rawErrors[0]?.error_code ||
    fallbackCode;

  const resolvedField =
    canonicalErr?.field ||
    errJson.field ||
    rawErrors[0]?.field ||
    null;

  const errors = rawErrors.map((item) => ({
    code: item?.code || item?.error_code || resolvedCode,
    error_code: item?.error_code || item?.code || resolvedCode,
    field: item?.field || resolvedField || "request",
    message: sanitizeClientErrorText(item?.message || formatDetailItem(item)),
  }));

  let message = canonicalErr?.message || errJson.message;
  if (!message) {
    if (typeof errJson.detail === "string") {
      message = errJson.detail;
    } else if (Array.isArray(errJson.detail)) {
      message = errJson.detail.map(formatDetailItem).join("; ");
    } else if (errJson.detail && typeof errJson.detail === "object") {
      message = formatDetailItem(errJson.detail);
    } else if (errors.length > 0) {
      message = errors.map((e) => `${e.field}: ${e.message}`).join("; ");
    } else {
      message = fallback;
    }
  }
  message = sanitizeClientErrorText(message, fallback);

  const requestId = canonicalErr?.request_id || errJson.request_id || fallbackReqId;
  const category = classifyErrorCategory(status, resolvedCode, extra);

  return {
    success: false,
    message,
    errorCode: resolvedCode,
    field: resolvedField,
    errors,
    details: errors,
    requestId,
    status,
    category,
    retryAfterSeconds,
    isValidationError: category === "validation",
    isAuthError: category === "auth",
    isPermissionError: category === "permission",
    isRateLimitError: category === "rate_limit",
    isServiceUnavailable: category === "unavailable",
    isTimeout: category === "timeout",
    isMalformedResponse: Boolean(extra.isMalformedResponse || resolvedCode === "MALFORMED_RESPONSE"),
    isNetworkError: Boolean(extra.isNetworkError),
    isInternalError: category === "internal" || category === "bad_gateway",
  };
}

/**
 * Build an Error instance annotated with standardized API error metadata and category flags.
 */
export function buildApiError(errJson, status, statusText = "", extra = {}) {
  const parsed = parseApiErrorResponse(errJson, status, statusText, extra);
  const error = new Error(parsed.message);
  error.success = false;
  error.status = parsed.status;
  error.errorCode = parsed.errorCode;
  error.field = parsed.field;
  error.errors = parsed.errors;
  error.details = parsed.details;
  error.requestId = parsed.requestId;
  error.category = parsed.category;
  error.retryAfterSeconds = parsed.retryAfterSeconds;
  error.isValidationError = parsed.isValidationError;
  error.isAuthError = parsed.isAuthError;
  error.isPermissionError = parsed.isPermissionError;
  error.isRateLimitError = parsed.isRateLimitError;
  error.isServiceUnavailable = parsed.isServiceUnavailable;
  error.isTimeout = parsed.isTimeout;
  error.isMalformedResponse = parsed.isMalformedResponse;
  error.isNetworkError = parsed.isNetworkError;
  error.isInternalError = parsed.isInternalError;
  return error;
}

/**
 * Distinguish expected ML model unavailability (e.g. insufficient real-mode history) from HTTP failures.
 */
export function isModelUnavailablePayload(payload) {
  if (!payload || typeof payload !== "object") return false;
  if (payload.is_available === false) return true;
  if (String(payload.status || "").toLowerCase() === "unavailable") return true;
  const code = String(payload.error_code || "");
  return ["MISSING_HISTORY", "INSUFFICIENT_REAL_HISTORY", "MODEL_UNAVAILABLE", "ARTIFACT_NOT_LOADED"].includes(code);
}

/**
 * Detect partial prediction responses where at least one engine succeeded and at least one degraded.
 */
export function isPartialPredictionPayload(overviewPayload) {
  const statuses = overviewPayload?.engine_status;
  if (!statuses || typeof statuses !== "object") return false;
  const vals = Object.values(statuses);
  const hasSuccess = vals.some((s) => s === "success" || s === "demo");
  const hasDegraded = vals.some((s) => s === "failed" || s === "timeout" || s === "unavailable");
  return hasSuccess && hasDegraded;
}

/**
 * Categorize overall operational outcome across invalid input, unavailable model, partial prediction, or failure.
 */
export function classifyOperationalOutcome(payload = null, error = null) {
  if (error) {
    if (error.isValidationError) return "invalid_request";
    if (error.isAuthError) return "auth_error";
    if (error.isPermissionError) return "permission_error";
    if (error.isRateLimitError) return "rate_limited";
    if (error.isTimeout) return "timeout";
    return "service_failure";
  }
  if (isPartialPredictionPayload(payload)) return "partial_prediction";
  if (isModelUnavailablePayload(payload)) return "model_unavailable";
  return "ok";
}

function isAbsentOrBoolean(raw) {
  return raw === undefined || raw === null || raw === "" || typeof raw === "boolean";
}

/**
 * Validate operational hospital inputs client-side before dispatching backend inference.
 * Explicitly accepts valid 0 values while rejecting null, undefined, blank, or non-finite values.
 */
export function validateHospitalOperationalInput(form = {}) {
  const errors = {};

  for (const { key } of NON_NEGATIVE_FIELDS) {
    const raw = form[key];
    if (isAbsentOrBoolean(raw)) {
      errors[key] = raw === null ? "Value cannot be null" : "Required value is missing";
      continue;
    }
    const val = Number(raw);
    if (!Number.isFinite(val) || val < 0) {
      errors[key] = "Must be a finite number >= 0";
    }
  }

  const rawOcc = form.occupancy_percent;
  let occ = NaN;
  if (isAbsentOrBoolean(rawOcc)) {
    errors.occupancy_percent = rawOcc === null ? "Occupancy value cannot be null" : "Occupancy value is missing";
  } else {
    occ = Number(rawOcc);
    if (!Number.isFinite(occ) || occ < 0 || occ > 100) {
      errors.occupancy_percent = "Must be between 0 and 100%";
    }
  }

  if (form.severity_level !== undefined && form.severity_level !== null && form.severity_level !== "") {
    if (typeof form.severity_level === "boolean") {
      errors.severity_level = "Must be a number between 1 and 5";
    } else {
      const sev = Number(form.severity_level);
      if (!Number.isFinite(sev) || sev < 1 || sev > 5) {
        errors.severity_level = "Must be between 1 and 5";
      }
    }
  }

  for (const { key, min, max, label } of INTEGER_RANGES) {
    if (form[key] !== undefined && form[key] !== null && form[key] !== "") {
      if (typeof form[key] === "boolean") {
        errors[key] = `${label} must be an integer between ${min} and ${max}`;
        continue;
      }
      const num = Number(form[key]);
      if (!Number.isInteger(num) || num < min || num > max) {
        errors[key] = `${label} must be an integer between ${min} and ${max}`;
      }
    }
  }

  const beds = isAbsentOrBoolean(form.available_beds) ? NaN : Number(form.available_beds);
  if (Number.isFinite(occ) && Number.isFinite(beds) && occ === 100 && beds > 0) {
    errors.available_beds = "Cannot have available beds > 0 when occupancy is 100%";
  }

  if (form.total_beds !== undefined && form.total_beds !== null && form.total_beds !== "") {
    const totalBeds = Number(form.total_beds);
    if (!Number.isFinite(totalBeds) || totalBeds < 1) {
      errors.total_beds = "Total beds must be >= 1";
    } else if (Number.isFinite(beds) && beds > totalBeds) {
      errors.available_beds = `Available beds (${beds}) cannot exceed configured total_beds (${totalBeds})`;
    }
  }

  return {
    valid: Object.keys(errors).length === 0,
    errors,
  };
}
