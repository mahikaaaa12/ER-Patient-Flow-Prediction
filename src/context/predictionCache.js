/**
 * Mode-Isolated Prediction Cache & Metadata Envelope Utilities
 *
 * Guarantees strict separation between REAL and DEMO prediction lifecycles:
 * - Separate storage keys per mode (`erflow_predictions_REAL`, `erflow_predictions_DEMO`)
 * - Explicit prediction metadata envelope (mode, generated_at, request_id, model_version, data_version, operational_state_version)
 * - Strict schema, freshness, mode, and operational-state compatibility validation
 */

export const VALID_MODES = ["REAL", "DEMO"];
export const LEGACY_PREDICTION_CACHE_KEY = "erflow_predictions";
export const LEGACY_LAST_UPDATED_KEY = "erflow_last_updated";

export const DEFAULT_CACHE_MAX_AGE_MS = {
  REAL: 15 * 60 * 1000, // 15 minutes
  DEMO: 30 * 60 * 1000, // 30 minutes
};

export function normalizeMode(mode) {
  return mode === "DEMO" ? "DEMO" : "REAL";
}

export function getPredictionCacheKey(mode) {
  return `erflow_predictions_${normalizeMode(mode)}`;
}

/**
 * Deterministic version string for the current HospitalState snapshot
 * (including any supplied 168h arrival history).
 */
export function computeOperationalStateVersion(state) {
  if (!state || typeof state !== "object") return "empty";
  const histArr = Array.isArray(state.recent_arrival_history) ? state.recent_arrival_history : [];
  const obsArr = Array.isArray(state.arrival_observations) ? state.arrival_observations : [];
  const histSig =
    histArr.length > 0
      ? `h:${histArr.length}:${histArr[0]}:${histArr[histArr.length - 1]}`
      : "h:0";
  const obsSig =
    obsArr.length > 0
      ? `o:${obsArr.length}:${obsArr[0]?.timestamp || ""}:${obsArr[obsArr.length - 1]?.timestamp || ""}`
      : "o:0";

  return [
    Number(state.occupancy_percent ?? 78),
    Number(state.patients_waiting ?? 24),
    Number(state.arrival_rate ?? 28),
    Number(state.available_beds ?? 8),
    Number(state.available_doctors ?? 5),
    Number(state.available_nurses ?? 9),
    Number(state.severity_level ?? 3.0),
    Number(state.hour_of_day ?? 18),
    Number(state.day_of_week ?? 4),
    Number(state.month ?? 7),
    histSig,
    obsSig,
  ].join("|");
}

/**
 * Validate structural integrity of prediction results object.
 */
export function isValidPredictionResults(results, expectedMode) {
  if (!results || typeof results !== "object" || Array.isArray(results)) {
    return false;
  }
  const requiredPillars = ["waiting_time", "crowding_risk", "flow_pattern", "surge_detection", "forecast"];
  for (const key of requiredPillars) {
    if (!results[key] || typeof results[key] !== "object") {
      return false;
    }
  }
  // Never allow demo-marked forecast payload inside REAL mode cache
  if (expectedMode === "REAL") {
    const fc = results.forecast;
    if (
      fc.status === "demo" ||
      fc.forecast_source === "DEMO_CONFIGURED_HISTORY" ||
      (typeof fc.data_source === "string" && fc.data_source.toUpperCase().includes("DEMO MODE"))
    ) {
      return false;
    }
  }
  // Never allow REAL backend-only predictions to masquerade as DEMO results
  if (expectedMode === "DEMO") {
    const fc = results.forecast;
    if (fc.status && fc.status !== "demo") {
      return false;
    }
  }
  return true;
}

/**
 * Build a versioned, mode-tagged prediction cache envelope.
 */
export function buildPredictionEnvelope({
  mode,
  results,
  operationalState,
  requestId,
  modelVersion,
  dataVersion,
  generatedAt,
  retrievedAt = null,
}) {
  const normalizedMode = normalizeMode(mode);
  const resolvedRetrievedAt = retrievedAt || new Date().toISOString();
  const explicitModelGeneratedAt =
    generatedAt !== undefined
      ? generatedAt
      : results?.generated_at ??
        results?.waiting_time?.generated_at ??
        results?.crowding_risk?.generated_at ??
        results?.forecast?.generated_at ??
        null;
  const nowIso = explicitModelGeneratedAt || resolvedRetrievedAt;
  const resolvedRequestId =
    requestId ||
    results?.request_id ||
    `${normalizedMode.toLowerCase()}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

  const resolvedModelVersion =
    modelVersion ||
    results?.forecast?.model_version ||
    (normalizedMode === "REAL" ? "1.0.0" : "demo-1.0.0");

  const resolvedDataVersion =
    dataVersion ||
    results?.forecast?.forecast_source ||
    (normalizedMode === "REAL" ? "HOSPITAL_STATE_TELEMETRY" : "DEMO_CONFIGURED_HISTORY");

  return {
    mode: normalizedMode,
    generated_at: nowIso,
    model_generated_at: explicitModelGeneratedAt,
    retrieved_at: resolvedRetrievedAt,
    request_id: String(resolvedRequestId),
    model_version: String(resolvedModelVersion),
    data_version: String(resolvedDataVersion),
    operational_state_version: computeOperationalStateVersion(operationalState),
    results,
  };
}

/**
 * Validate a cached envelope against active mode, schema, timestamp freshness,
 * operational-state version, and required metadata.
 */
export function validateCachedEnvelope(
  envelope,
  {
    expectedMode,
    expectedStateVersion,
    maxAgeMs,
    nowMs = Date.now(),
  } = {}
) {
  if (!envelope || typeof envelope !== "object" || Array.isArray(envelope)) {
    return { valid: false, reason: "INVALID_ENVELOPE" };
  }

  const normalizedExpected = normalizeMode(expectedMode);
  if (envelope.mode !== normalizedExpected) {
    return { valid: false, reason: "MODE_MISMATCH" };
  }

  if (
    typeof envelope.request_id !== "string" ||
    !envelope.request_id.trim() ||
    typeof envelope.model_version !== "string" ||
    !envelope.model_version.trim() ||
    typeof envelope.data_version !== "string" ||
    !envelope.data_version.trim()
  ) {
    return { valid: false, reason: "MISSING_METADATA" };
  }

  const tsMs = Date.parse(envelope.generated_at);
  if (!Number.isFinite(tsMs)) {
    return { valid: false, reason: "INVALID_TIMESTAMP" };
  }

  const ageLimit = maxAgeMs ?? DEFAULT_CACHE_MAX_AGE_MS[normalizedExpected];
  if (tsMs - nowMs > 60 * 1000) {
    return { valid: false, reason: "FUTURE_TIMESTAMP" };
  }
  if (nowMs - tsMs > ageLimit) {
    return { valid: false, reason: "STALE_TIMESTAMP" };
  }

  if (
    expectedStateVersion &&
    envelope.operational_state_version !== expectedStateVersion
  ) {
    return { valid: false, reason: "STATE_VERSION_MISMATCH" };
  }

  if (!isValidPredictionResults(envelope.results, normalizedExpected)) {
    return { valid: false, reason: "INVALID_RESULTS_SCHEMA" };
  }

  return { valid: true, reason: null };
}

/**
 * Remove legacy untagged prediction cache keys so stale data cannot bleed across modes.
 */
export function purgeLegacyPredictionCache(storage) {
  if (!storage) return;
  try {
    storage.removeItem(LEGACY_PREDICTION_CACHE_KEY);
    storage.removeItem(LEGACY_LAST_UPDATED_KEY);
  } catch {
    // Ignore storage access errors
  }
}

/**
 * Read and validate cached predictions strictly for the specified mode.
 */
export function readPredictionCache(
  storage,
  expectedMode,
  operationalState,
  options = {}
) {
  if (!storage) return null;
  const mode = normalizeMode(expectedMode);
  const key = getPredictionCacheKey(mode);
  const expectedStateVersion = computeOperationalStateVersion(operationalState);

  try {
    const raw = storage.getItem(key);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    const check = validateCachedEnvelope(parsed, {
      expectedMode: mode,
      expectedStateVersion,
      maxAgeMs: options.maxAgeMs,
      nowMs: options.nowMs,
    });
    if (!check.valid) {
      storage.removeItem(key);
      return null;
    }
    return parsed;
  } catch {
    try {
      storage.removeItem(key);
    } catch {
      // Ignore
    }
    return null;
  }
}

/**
 * Persist validated mode-isolated prediction envelope to storage.
 */
export function writePredictionCache(storage, envelope) {
  if (!storage || !envelope || !VALID_MODES.includes(envelope.mode)) return false;
  try {
    purgeLegacyPredictionCache(storage);
    const key = getPredictionCacheKey(envelope.mode);
    storage.setItem(key, JSON.stringify(envelope));
    return true;
  } catch {
    return false;
  }
}

/**
 * Clear mode-specific (or all) cached predictions.
 */
export function clearPredictionCache(storage, mode = null) {
  if (!storage) return;
  try {
    purgeLegacyPredictionCache(storage);
    if (mode) {
      storage.removeItem(getPredictionCacheKey(mode));
    } else {
      for (const m of VALID_MODES) {
        storage.removeItem(getPredictionCacheKey(m));
      }
    }
  } catch {
    // Ignore
  }
}
