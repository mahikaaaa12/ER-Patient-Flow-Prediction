import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  UI_OPERATIONAL_STATE,
  canTriggerManualRetry,
  describeErrorState,
  hasFiniteNumber,
  isEngineFallbackOrFailed,
  resolveModuleUiState,
  sanitizeUiErrorMessage,
  shouldPreserveStaleOnRefreshError,
} from "../src/dashboard/utils/uiStates.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

function readSrc(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8");
}

test("resolveModuleUiState covers LOADING, READY, EMPTY, UNAVAILABLE, DEGRADED, STALE, and ERROR transitions", () => {
  const loadingState = resolveModuleUiState({
    loading: true,
    hasData: false,
    isStale: false,
  });
  assert.equal(loadingState.state, UI_OPERATIONAL_STATE.LOADING);

  const errorValidation = resolveModuleUiState({
    loading: false,
    error: { status: 422, category: "validation", isValidationError: true, message: "occupancy_percent must be <= 100" },
    hasData: false,
    serviceLabel: "Patient Forecast",
  });
  assert.equal(errorValidation.state, UI_OPERATIONAL_STATE.ERROR);
  assert.equal(errorValidation.errorInfo.category, "validation");
  assert.equal(errorValidation.errorInfo.retryAllowed, false);

  const errorAuth = resolveModuleUiState({
    loading: false,
    error: { status: 401, category: "auth", isAuthError: true, message: "Unauthorized" },
    hasData: false,
  });
  assert.equal(errorAuth.state, UI_OPERATIONAL_STATE.ERROR);
  assert.equal(errorAuth.errorInfo.requiresSignIn, true);
  assert.equal(errorAuth.errorInfo.retryAllowed, false);

  const unavailableState = resolveModuleUiState({
    loading: false,
    error: { status: 503, category: "unavailable", isServiceUnavailable: true, message: "Backend down" },
    hasData: false,
    serviceLabel: "Forecasting service",
  });
  assert.equal(unavailableState.state, UI_OPERATIONAL_STATE.UNAVAILABLE);
  assert.equal(unavailableState.errorInfo.retryAllowed, true);

  const timeoutState = resolveModuleUiState({
    loading: false,
    error: { status: 504, category: "timeout", isTimeout: true, message: "Gateway timeout" },
    hasData: false,
    serviceLabel: "Surge detection service",
  });
  assert.equal(timeoutState.state, UI_OPERATIONAL_STATE.UNAVAILABLE);
  assert.equal(timeoutState.errorInfo.category, "timeout");

  const staleState = resolveModuleUiState({
    loading: false,
    error: { status: 503, category: "unavailable", isServiceUnavailable: true, message: "Offline" },
    isStale: true,
    hasData: true,
  });
  assert.equal(staleState.state, UI_OPERATIONAL_STATE.STALE);

  const degradedState = resolveModuleUiState({
    loading: false,
    error: null,
    hasData: true,
    overviewPayload: {
      crowding_risk: { crowding_level: "LOW" },
      engine_status: { crowding_risk: "ok", surge_detection: "failed" },
    },
    engineKey: "crowding_risk",
    payload: {
      crowding_level: "LOW",
      data_quality: { status: "partial", warnings: ["Optional bed telemetry omitted"] },
    },
  });
  assert.equal(degradedState.state, UI_OPERATIONAL_STATE.DEGRADED);

  const emptyState = resolveModuleUiState({
    loading: false,
    error: null,
    hasData: false,
    isEmpty: true,
  });
  assert.equal(emptyState.state, UI_OPERATIONAL_STATE.EMPTY);

  const readyState = resolveModuleUiState({
    loading: false,
    error: null,
    hasData: true,
    payload: { waiting_time_minutes: 0 },
  });
  assert.equal(readyState.state, UI_OPERATIONAL_STATE.READY);
});

test("hasFiniteNumber distinguishes explicit zero from null, undefined, empty string, boolean, and NaN", () => {
  assert.equal(hasFiniteNumber(0), true);
  assert.equal(hasFiniteNumber("0"), true);
  assert.equal(hasFiniteNumber(12.5), true);

  assert.equal(hasFiniteNumber(null), false);
  assert.equal(hasFiniteNumber(undefined), false);
  assert.equal(hasFiniteNumber(""), false);
  assert.equal(hasFiniteNumber(false), false);
  assert.equal(hasFiniteNumber(true), false);
  assert.equal(hasFiniteNumber(Number.NaN), false);
});

test("shouldPreserveStaleOnRefreshError enforces REAL/DEMO and input-signature isolation", () => {
  const realEnv = {
    mode: "real",
    operational_state_version: "78|24|28|8|5|9|3",
    results: { waiting_time: { waiting_time_minutes: 32 } },
  };

  assert.equal(
    shouldPreserveStaleOnRefreshError({
      previousEnvelope: realEnv,
      currentMode: "real",
      currentInputSignature: "78|24|28|8|5|9|3",
    }),
    true
  );

  // Switching REAL -> DEMO must never carry over previous-mode results as stale
  assert.equal(
    shouldPreserveStaleOnRefreshError({
      previousEnvelope: realEnv,
      currentMode: "demo",
      currentInputSignature: "78|24|28|8|5|9|3",
    }),
    false
  );

  // Changing operational parameters must never keep old predictions labeled for new inputs
  assert.equal(
    shouldPreserveStaleOnRefreshError({
      previousEnvelope: realEnv,
      currentMode: "real",
      currentInputSignature: "92|40|35|2|3|5|4",
    }),
    false
  );
});

test("canTriggerManualRetry blocks duplicate clicks while in-flight and prevents infinite retry loops", () => {
  assert.equal(canTriggerManualRetry({ loading: true, consecutiveRetries: 0 }), false);
  assert.equal(canTriggerManualRetry({ retrying: true, consecutiveRetries: 0 }), false);
  assert.equal(canTriggerManualRetry({ inFlight: true, consecutiveRetries: 0 }), false);
  assert.equal(canTriggerManualRetry({ loading: false, consecutiveRetries: 0, maxConsecutiveRetries: 3 }), true);
  assert.equal(canTriggerManualRetry({ loading: false, consecutiveRetries: 2, maxConsecutiveRetries: 3 }), true);
  assert.equal(canTriggerManualRetry({ loading: false, consecutiveRetries: 3, maxConsecutiveRetries: 3 }), false);
});

test("sanitizeUiErrorMessage redacts stack traces, filesystem paths, DSNs, and model filenames", () => {
  const raw =
    "Failed reading D:\\secret\\ml_model\\models\\crowding_model.joblib on postgresql://admin:pw@db:5432/erflow Traceback (most recent call last): File /app/main.py";
  const safe = sanitizeUiErrorMessage(raw);
  assert.doesNotMatch(safe, /crowding_model\.joblib/);
  assert.doesNotMatch(safe, /postgresql:\/\//);
  assert.doesNotMatch(safe, /D:\\secret/);
  assert.doesNotMatch(safe, /Traceback/);
  assert.doesNotMatch(safe, /\/app\/main\.py/);
});

test("describeErrorState covers permission, rate-limit, network, and internal error categories cleanly", () => {
  const perm = describeErrorState({ status: 403, isPermissionError: true });
  assert.equal(perm.category, "permission");
  assert.equal(perm.retryAllowed, false);

  const rl = describeErrorState({ status: 429, isRateLimitError: true, retryAfterSeconds: 30 });
  assert.equal(rl.category, "rate_limit");
  assert.match(rl.message, /30s/);
  assert.equal(rl.retryAllowed, true);

  const net = describeErrorState({ isNetworkError: true }, { serviceLabel: "Action Queue service" });
  assert.equal(net.category, "network");
  assert.match(net.message, /action queue service/i);
});

test("isEngineFallbackOrFailed isolates partial backend failures per engine without breaking healthy engines", () => {
  const overviewPayload = {
    engine_status: {
      waiting_time: "failed",
      crowding_risk: "ok",
      surge_detection: "timeout",
      flow_pattern: "ok",
    },
    waiting_time: { waiting_time_minutes: 0, model_name: "Wait Time (Fallback)" },
    crowding_risk: { crowding_level: "LOW", crowding_score: 25 },
  };

  const waitRes = isEngineFallbackOrFailed({
    overviewPayload,
    engineKey: "waiting_time",
    modelPayload: overviewPayload.waiting_time,
  });
  assert.equal(waitRes.blocked, true);

  const crowdRes = isEngineFallbackOrFailed({
    overviewPayload,
    engineKey: "crowding_risk",
    modelPayload: overviewPayload.crowding_risk,
  });
  assert.equal(crowdRes.blocked, false);
});

test("shared OperationalStates primitives export required components and accessible ARIA announcements", () => {
  const statesSrc = readSrc("src/dashboard/components/OperationalStates.jsx");
  for (const symbol of [
    "export function RetryButton",
    "export function SkeletonLoader",
    "export function LoadingState",
    "export function EmptyState",
    "export function UnavailableState",
    "export function DegradedState",
    "export function ErrorState",
  ]) {
    assert.ok(statesSrc.includes(symbol), `OperationalStates.jsx must export ${symbol}`);
  }
  assert.ok(statesSrc.includes('role="status"'), "Loading/Empty/Degraded states must announce via role=status");
  assert.ok(statesSrc.includes('aria-live="polite"'), "Non-blocking state updates must use aria-live=polite");
  assert.ok(statesSrc.includes('role="alert"'), "Errors/Unavailable states must announce via role=alert");
  assert.ok(statesSrc.includes('aria-live="assertive"'), "Critical error alerts must use aria-live=assertive");
});

test("Patient Forecast exposes backend unavailability and retries its selected horizon", () => {
  const bannerSrc = readSrc("src/dashboard/components/OperationalStatusBanner.jsx");
  const pageSrc = readSrc("src/dashboard/pages/PatientForecast.jsx");
  const unavailableBranch = bannerSrc.indexOf("if (unavailableReason)");
  const partialBranch = bannerSrc.indexOf("if (isPartialFailure && !error)");

  assert.ok(unavailableBranch >= 0 && unavailableBranch < partialBranch);
  assert.ok(bannerSrc.includes("message={unavailableReason}"));
  assert.ok(pageSrc.includes('retryLabel="Retry Forecast"'));
  assert.ok(pageSrc.includes("onRetry={handleRetryHorizon}"));
  assert.ok(pageSrc.includes("unavailableReason={isForecastUnavailable ? horizonData.error : null}"));
  assert.ok(pageSrc.includes("detail={"), "Unavailable details must use the component's supported detail prop");
});

test("dashboard modules avoid hardcoded fallback predictions and wire shared operational state UI", () => {
  const bannerSrc = readSrc("src/dashboard/components/OperationalStatusBanner.jsx");
  assert.ok(!bannerSrc.includes("Math.random"), "OperationalStatusBanner must not generate fake request IDs");
  assert.ok(bannerSrc.includes("ErrorState") && bannerSrc.includes("UnavailableState") && bannerSrc.includes("DegradedState"));

  const overviewSrc = readSrc("src/dashboard/pages/Overview.jsx");
  assert.ok(!overviewSrc.includes('"42 min"'), "Overview must not fall back to hardcoded 42 min");
  assert.ok(!overviewSrc.includes('"72 / 100"'), "Overview must not fall back to hardcoded 72 / 100");
  assert.ok(overviewSrc.includes("LoadingState") && overviewSrc.includes("UnavailableState"));

  const waitSrc = readSrc("src/dashboard/pages/WaitingTime.jsx");
  assert.ok(!waitSrc.includes("? 48 : 62"), "WaitingTime must not substitute hardcoded 48/62 REAL fallback wait times");
  assert.ok(waitSrc.includes("isEngineFallbackOrFailed") && waitSrc.includes("UnavailableState"));

  const crowdSrc = readSrc("src/dashboard/pages/CrowdingRisk.jsx");
  assert.ok(!crowdSrc.includes('?? "Moderate"'), "CrowdingRisk must not substitute hardcoded Moderate risk level");
  assert.ok(crowdSrc.includes("isEngineFallbackOrFailed") && crowdSrc.includes("UnavailableState"));

  const surgeSrc = readSrc("src/dashboard/pages/SurgeDetection.jsx");
  assert.ok(!surgeSrc.includes("|| 28") && !surgeSrc.includes("|| 24"), "SurgeDetection must preserve 0 and not substitute || 28 or || 24");
  assert.ok(surgeSrc.includes("isEngineFallbackOrFailed") && surgeSrc.includes("UnavailableState"));

  const flowSrc = readSrc("src/dashboard/pages/FlowPatterns.jsx");
  assert.ok(flowSrc.includes("LoadingState") && flowSrc.includes("UnavailableState") && flowSrc.includes("EmptyState"));

  const forecastSrc = readSrc("src/dashboard/pages/PatientForecast.jsx");
  assert.ok(forecastSrc.includes("LoadingState") && forecastSrc.includes("ErrorState") && forecastSrc.includes("UnavailableState"));

  const scenarioSrc = readSrc("src/dashboard/pages/ScenarioSimulator.jsx");
  assert.ok(!scenarioSrc.includes("?? 68.5") && !scenarioSrc.includes("?? 54.0"), "ScenarioSimulator must not hardcode pressure scores");
  assert.ok(scenarioSrc.includes("LoadingState") && scenarioSrc.includes("ErrorState") && scenarioSrc.includes("EmptyState"));

  const orchSrc = readSrc("src/dashboard/pages/EDCommandOrchestrator.jsx");
  assert.ok(!orchSrc.includes("?? 68.5"), "EDCommandOrchestrator must not hardcode 68.5 pressure score");
  assert.ok(orchSrc.includes("LoadingState") && orchSrc.includes("EmptyState") && orchSrc.includes("ErrorState"));

  const chatSrc = readSrc("src/dashboard/pages/AIAssistant.jsx");
  assert.ok(chatSrc.includes("LoadingState") && chatSrc.includes("ErrorState") && chatSrc.includes("sanitizeUiErrorMessage"));

  const govSrc = readSrc("src/dashboard/pages/AccessGovernance.jsx");
  assert.ok(govSrc.includes("LoadingState") && govSrc.includes("EmptyState") && govSrc.includes("ErrorState"));
});
