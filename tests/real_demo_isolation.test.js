import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import {
  resolveAuthoritativeMode,
  resolveModeSwitchAction,
  resolveSafeMode,
} from "../src/context/modeHelpers.js";
import {
  buildPredictionEnvelope,
  clearPredictionCache,
  computeOperationalStateVersion,
  getPredictionCacheKey,
  LEGACY_PREDICTION_CACHE_KEY,
  purgeLegacyPredictionCache,
  readPredictionCache,
  validateCachedEnvelope,
  writePredictionCache,
} from "../src/context/predictionCache.js";

class MemoryStorage {
  constructor() {
    this.map = new Map();
  }
  getItem(key) {
    return this.map.has(key) ? this.map.get(key) : null;
  }
  setItem(key, value) {
    this.map.set(key, String(value));
  }
  removeItem(key) {
    this.map.delete(key);
  }
  clear() {
    this.map.clear();
  }
}

function makeSampleState(overrides = {}) {
  return {
    occupancy_percent: 78,
    patients_waiting: 24,
    arrival_rate: 28,
    available_beds: 8,
    available_doctors: 5,
    available_nurses: 9,
    severity_level: 3.0,
    hour_of_day: 18,
    day_of_week: 4,
    month: 7,
    ...overrides,
  };
}

function makeResults(mode, waitMinutes = 41) {
  const isDemo = mode === "DEMO";
  return {
    waiting_time: { waiting_time_minutes: waitMinutes, trend: "Increasing" },
    crowding_risk: { crowding_level: "HIGH", crowding_score: 74 },
    flow_pattern: { pattern_name: "Medium Demand", similarity_score: 0.70, centroid_distance: 0.42 },
    surge_detection: { is_surge: false, status: "NORMAL" },
    forecast: isDemo
      ? {
          status: "demo",
          model_version: "demo-1.0.0",
          forecast_source: "DEMO_CONFIGURED_HISTORY",
          data_source: "DEMO MODE (Explicitly configured demonstration history)",
        }
      : {
          status: "ready",
          is_available: true,
          model_version: "1.0.0",
          forecast_source: "HOSPITAL_OBSERVATION_HISTORY",
          data_source: "HOSPITAL OBSERVATION HISTORY",
        },
  };
}

/**
 * Mirrors ERContext prediction lifecycle controller (mode switch + AbortController + reqId guard)
 * so asynchronous race scenarios can be tested deterministically in Node without DOM bindings.
 */
function createPredictionController({ storage, initialMode = "REAL", initialState = makeSampleState(), fetchRealOverview }) {
  let activeMode = initialMode;
  let operationalState = initialState;
  purgeLegacyPredictionCache(storage);
  let activeEnvelope = readPredictionCache(storage, activeMode, operationalState);
  let activeReqId = 0;
  let lastSig = activeEnvelope ? `${activeEnvelope.operational_state_version}|${activeEnvelope.mode}` : "";
  let abortController = null;
  let loading = false;
  let error = null;

  function getState() {
    const predictions = activeEnvelope && activeEnvelope.mode === activeMode ? activeEnvelope.results : null;
    return {
      activeMode,
      operationalState,
      activeEnvelope,
      predictions,
      loading,
      error,
      reqId: activeReqId,
    };
  }

  async function updatePredictions(customState = null, force = false, modeOverride = null) {
    const stateToUse = customState || operationalState;
    const targetMode = modeOverride || activeMode;
    const currentSig = `${computeOperationalStateVersion(stateToUse)}|${targetMode}`;

    if (
      !force &&
      currentSig === lastSig &&
      activeEnvelope &&
      activeEnvelope.mode === targetMode &&
      !error
    ) {
      return activeEnvelope.results;
    }

    if (!force) {
      const cached = readPredictionCache(storage, targetMode, stateToUse);
      if (cached) {
        if (targetMode !== activeMode) return null;
        activeEnvelope = cached;
        error = null;
        lastSig = currentSig;
        return cached.results;
      }
    }

    if (abortController) {
      abortController.abort();
    }
    const controller = new AbortController();
    abortController = controller;
    const reqId = ++activeReqId;
    lastSig = currentSig;
    loading = true;
    error = null;

    try {
      const res =
        targetMode === "REAL"
          ? await fetchRealOverview(stateToUse, { signal: controller.signal })
          : makeResults("DEMO", 35);

      if (controller.signal.aborted || reqId !== activeReqId || targetMode !== activeMode) {
        return null;
      }

      const envelope = buildPredictionEnvelope({
        mode: targetMode,
        results: res,
        operationalState: stateToUse,
        requestId: `${targetMode.toLowerCase()}-req-${reqId}`,
      });
      activeEnvelope = envelope;
      writePredictionCache(storage, envelope);
      error = null;
      return res;
    } catch (err) {
      if (err?.isAborted || err?.name === "AbortError" || controller.signal.aborted || targetMode !== activeMode) {
        return null;
      }
      if (reqId === activeReqId) {
        error = err;
      }
      return null;
    } finally {
      if (reqId === activeReqId) {
        loading = false;
        if (abortController === controller) {
          abortController = null;
        }
      }
    }
  }

  async function switchMode(nextMode) {
    if (nextMode === activeMode) return;
    const prevMode = activeMode;
    activeMode = nextMode;
    if (abortController) {
      abortController.abort();
      abortController = null;
    }
    activeEnvelope = null;
    error = null;
    lastSig = "";
    clearPredictionCache(storage, prevMode);
    await updatePredictions(operationalState, true, nextMode);
  }

  function setOperationalState(nextState) {
    operationalState = nextState;
  }

  return { getState, updatePredictions, switchMode, setOperationalState };
}

test("a. DEMO -> REAL switching invalidates DEMO predictions, clears DEMO cache, and fetches REAL", async () => {
  const storage = new MemoryStorage();
  const state = makeSampleState();
  let realFetchCount = 0;

  const ctrl = createPredictionController({
    storage,
    initialMode: "DEMO",
    initialState: state,
    fetchRealOverview: async () => {
      realFetchCount += 1;
      return makeResults("REAL", 53);
    },
  });

  await ctrl.updatePredictions(state, false);
  assert.equal(ctrl.getState().activeEnvelope.mode, "DEMO");
  assert.ok(storage.getItem(getPredictionCacheKey("DEMO")));
  assert.equal(realFetchCount, 0);

  await ctrl.switchMode("REAL");
  assert.equal(realFetchCount, 1);
  assert.equal(ctrl.getState().activeEnvelope.mode, "REAL");
  assert.equal(ctrl.getState().predictions.waiting_time.waiting_time_minutes, 53);
  assert.equal(storage.getItem(getPredictionCacheKey("DEMO")), null);
  assert.ok(storage.getItem(getPredictionCacheKey("REAL")));
});

test("b. REAL -> DEMO switching invalidates REAL predictions, clears REAL cache, and produces DEMO", async () => {
  const storage = new MemoryStorage();
  const state = makeSampleState();
  const ctrl = createPredictionController({
    storage,
    initialMode: "REAL",
    initialState: state,
    fetchRealOverview: async () => makeResults("REAL", 61),
  });

  await ctrl.updatePredictions(state, false);
  assert.equal(ctrl.getState().activeEnvelope.mode, "REAL");
  assert.ok(storage.getItem(getPredictionCacheKey("REAL")));

  await ctrl.switchMode("DEMO");
  assert.equal(ctrl.getState().activeEnvelope.mode, "DEMO");
  assert.equal(ctrl.getState().predictions.forecast.status, "demo");
  assert.equal(storage.getItem(getPredictionCacheKey("REAL")), null);
  assert.ok(storage.getItem(getPredictionCacheKey("DEMO")));
});

test("c. Page refresh in DEMO mode restores only valid DEMO cache", () => {
  const storage = new MemoryStorage();
  const state = makeSampleState({ occupancy_percent: 82 });
  const demoEnv = buildPredictionEnvelope({
    mode: "DEMO",
    results: makeResults("DEMO", 38),
    operationalState: state,
    requestId: "demo-refresh-1",
  });
  const realEnv = buildPredictionEnvelope({
    mode: "REAL",
    results: makeResults("REAL", 67),
    operationalState: state,
    requestId: "real-should-not-leak",
  });

  writePredictionCache(storage, demoEnv);
  writePredictionCache(storage, realEnv);

  const hydratedDemo = readPredictionCache(storage, "DEMO", state);
  assert.ok(hydratedDemo);
  assert.equal(hydratedDemo.mode, "DEMO");
  assert.equal(hydratedDemo.request_id, "demo-refresh-1");
  assert.equal(hydratedDemo.results.waiting_time.waiting_time_minutes, 38);
});

test("d. Page refresh in REAL mode restores only valid REAL cache and purges legacy key", () => {
  const storage = new MemoryStorage();
  const state = makeSampleState({ patients_waiting: 31 });

  // Simulate legacy untagged sessionStorage contamination from older app version
  storage.setItem(LEGACY_PREDICTION_CACHE_KEY, JSON.stringify(makeResults("DEMO", 99)));

  const realEnv = buildPredictionEnvelope({
    mode: "REAL",
    results: makeResults("REAL", 49),
    operationalState: state,
    requestId: "real-refresh-1",
  });
  writePredictionCache(storage, realEnv);

  purgeLegacyPredictionCache(storage);
  assert.equal(storage.getItem(LEGACY_PREDICTION_CACHE_KEY), null);

  const hydratedReal = readPredictionCache(storage, "REAL", state);
  assert.ok(hydratedReal);
  assert.equal(hydratedReal.mode, "REAL");
  assert.equal(hydratedReal.request_id, "real-refresh-1");
  assert.equal(hydratedReal.results.waiting_time.waiting_time_minutes, 49);
});

test("e. Stale, tampered, cross-mode, or state-mismatched cached predictions are rejected", () => {
  const storage = new MemoryStorage();
  const state = makeSampleState();
  const nowMs = Date.now();

  // 1. Expired timestamp
  const expiredEnv = buildPredictionEnvelope({
    mode: "REAL",
    results: makeResults("REAL", 40),
    operationalState: state,
    requestId: "expired-1",
    generatedAt: new Date(nowMs - 20 * 60 * 1000).toISOString(),
  });
  assert.deepEqual(
    validateCachedEnvelope(expiredEnv, {
      expectedMode: "REAL",
      expectedStateVersion: computeOperationalStateVersion(state),
      nowMs,
    }),
    { valid: false, reason: "STALE_TIMESTAMP" }
  );

  // 2. Operational-state version mismatch
  const modifiedState = makeSampleState({ occupancy_percent: 93 });
  const mismatchedEnv = buildPredictionEnvelope({
    mode: "REAL",
    results: makeResults("REAL", 40),
    operationalState: state,
    requestId: "mismatch-1",
  });
  storage.setItem(getPredictionCacheKey("REAL"), JSON.stringify(mismatchedEnv));
  assert.equal(readPredictionCache(storage, "REAL", modifiedState), null);
  assert.equal(storage.getItem(getPredictionCacheKey("REAL")), null);

  // 3. DEMO payload placed inside REAL storage key must be rejected
  const disguisedDemo = buildPredictionEnvelope({
    mode: "REAL",
    results: makeResults("DEMO", 29),
    operationalState: state,
    requestId: "sneaky-demo-1",
  });
  storage.setItem(getPredictionCacheKey("REAL"), JSON.stringify(disguisedDemo));
  assert.equal(readPredictionCache(storage, "REAL", state), null);

  // 4. REAL payload checked as DEMO must fail
  assert.deepEqual(
    validateCachedEnvelope(
      buildPredictionEnvelope({
        mode: "REAL",
        results: makeResults("REAL", 44),
        operationalState: state,
        requestId: "real-in-demo",
      }),
      {
        expectedMode: "DEMO",
        expectedStateVersion: computeOperationalStateVersion(state),
        nowMs,
      }
    ),
    { valid: false, reason: "MODE_MISMATCH" }
  );

  // 5. Missing metadata must fail
  const missingMeta = {
    mode: "REAL",
    generated_at: new Date(nowMs).toISOString(),
    request_id: "",
    model_version: "1.0.0",
    data_version: "HOSPITAL",
    operational_state_version: computeOperationalStateVersion(state),
    results: makeResults("REAL", 44),
  };
  assert.deepEqual(
    validateCachedEnvelope(missingMeta, {
      expectedMode: "REAL",
      expectedStateVersion: computeOperationalStateVersion(state),
      nowMs,
    }),
    { valid: false, reason: "MISSING_METADATA" }
  );
});

test("f. Slow REAL API response arriving after switching to DEMO is aborted and discarded", async () => {
  const storage = new MemoryStorage();
  const state = makeSampleState();
  let resolveSlowReal;
  let abortedObserved = false;

  const ctrl = createPredictionController({
    storage,
    initialMode: "REAL",
    initialState: state,
    fetchRealOverview: (_state, { signal }) =>
      new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => {
          abortedObserved = true;
          const err = new Error("Aborted");
          err.isAborted = true;
          err.name = "AbortError";
          reject(err);
        });
        resolveSlowReal = () => resolve(makeResults("REAL", 88));
      }),
  });

  const realPromise = ctrl.updatePredictions(state, true);
  await ctrl.switchMode("DEMO");
  if (resolveSlowReal) resolveSlowReal();
  await realPromise;

  assert.equal(abortedObserved, true);
  assert.equal(ctrl.getState().activeEnvelope.mode, "DEMO");
  assert.notEqual(ctrl.getState().predictions.waiting_time.waiting_time_minutes, 88);
  assert.equal(storage.getItem(getPredictionCacheKey("REAL")), null);
});

test("g. Operational-state changes during inference abort older request and commit only latest state", async () => {
  const storage = new MemoryStorage();
  const initialState = makeSampleState({ occupancy_percent: 65 });
  const updatedState = makeSampleState({ occupancy_percent: 96 });
  const abortedSignals = [];

  const ctrl = createPredictionController({
    storage,
    initialMode: "REAL",
    initialState,
    fetchRealOverview: (s, { signal }) =>
      new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => {
          abortedSignals.push(s.occupancy_percent);
          const err = new Error("Aborted");
          err.isAborted = true;
          reject(err);
        });
        setTimeout(() => {
          resolve(makeResults("REAL", s.occupancy_percent === 96 ? 77 : 22));
        }, s.occupancy_percent === 65 ? 40 : 10);
      }),
  });

  const p1 = ctrl.updatePredictions(initialState, true);
  ctrl.setOperationalState(updatedState);
  const p2 = ctrl.updatePredictions(updatedState, true);

  await Promise.all([p1, p2]);

  assert.deepEqual(abortedSignals, [65]);
  assert.equal(ctrl.getState().predictions.waiting_time.waiting_time_minutes, 77);
  assert.equal(
    ctrl.getState().activeEnvelope.operational_state_version,
    computeOperationalStateVersion(updatedState)
  );
});

test("h. Multiple concurrent prediction requests preserve deduplication and commit only latest forced call", async () => {
  const storage = new MemoryStorage();
  const state = makeSampleState();
  let callCount = 0;

  const ctrl = createPredictionController({
    storage,
    initialMode: "REAL",
    initialState: state,
    fetchRealOverview: async () => {
      callCount += 1;
      const myCall = callCount;
      await new Promise((r) => setTimeout(r, myCall === 1 ? 30 : 5));
      return makeResults("REAL", 40 + myCall);
    },
  });

  // Two rapid forced calls: first should be aborted/superseded by second
  const p1 = ctrl.updatePredictions(state, true);
  const p2 = ctrl.updatePredictions(state, true);
  await Promise.all([p1, p2]);
  assert.equal(ctrl.getState().predictions.waiting_time.waiting_time_minutes, 42);

  // Subsequent non-forced call with identical state and mode must deduplicate without extra network fetch
  const prevCalls = callCount;
  await ctrl.updatePredictions(state, false);
  assert.equal(callCount, prevCalls);
});

test("Static contract check: source modules enforce mode isolation, AbortSignal forwarding, and no hardcoded REAL fallbacks", () => {
  const root = path.resolve(process.cwd());

  const erCtx = fs.readFileSync(path.join(root, "src/context/ERContext.jsx"), "utf8");
  assert.ok(!erCtx.includes('sessionStorage.setItem("erflow_predictions"'), "ERContext must not write legacy erflow_predictions key");
  assert.ok(erCtx.includes("purgeLegacyPredictionCache"), "ERContext must purge legacy cache keys");
  assert.ok(erCtx.includes("AbortController"), "ERContext must abort superseded requests");
  assert.ok(erCtx.includes("operationalStateConfirmedRef.current"), "REAL aggregate inference must require operator-confirmed inputs");
  assert.ok(erCtx.includes('sessionStorage.getItem(OPERATIONAL_INPUT_CONFIRMATION_KEY) !== "operator-entered"'), "unconfirmed REAL cache entries must not hydrate");

  const controlPanelSrc = fs.readFileSync(path.join(root, "src/dashboard/components/EROperationsControlPanel.jsx"), "utf8");
  assert.ok(controlPanelSrc.includes("confirmOperationalState()"), "operator confirmation must be explicit");
  assert.ok(controlPanelSrc.includes("Live telemetry is not connected"), "REAL inputs must not be represented as live telemetry");

  const apiSrc = fs.readFileSync(path.join(root, "src/services/api.js"), "utf8");
  assert.ok(apiSrc.includes("callerSignal"), "api.js must forward caller AbortSignal");
  assert.ok(apiSrc.includes("isAborted = true"), "api.js must tag caller-aborted requests");

  const headerSrc = fs.readFileSync(path.join(root, "src/dashboard/Header.jsx"), "utf8");
  assert.ok(headerSrc.includes('data-testid="mode-indicator-pill"'), "Header must expose persistent mode indicator pill");
  assert.ok(!headerSrc.includes('<div className="hidden sm:flex items-center gap-2">\n      <button'), "Mode toggle pill must remain visible across viewports");

  const bannerSrc = fs.readFileSync(path.join(root, "src/dashboard/components/CentralContextBanner.jsx"), "utf8");
  assert.ok(bannerSrc.includes("useMode"), "CentralContextBanner must consume centralized ModeContext");

  const crowdingSrc = fs.readFileSync(path.join(root, "src/dashboard/pages/CrowdingRisk.jsx"), "utf8");
  assert.ok(!crowdingSrc.includes("score: data.crowding_score || 72"), "CrowdingRisk must not substitute fake score 72");

  const reportsSrc = fs.readFileSync(path.join(root, "src/dashboard/pages/Reports.jsx"), "utf8");
  assert.ok(!reportsSrc.includes("waiting_time_minutes || 42"), "Reports CSV export must not fall back to fake 42 min");
  assert.ok(reportsSrc.toLowerCase().includes("historical baseline"), "Reports must identify unavailable historical data rather than invent baselines");
  assert.ok(reportsSrc.includes("Historical telemetry unavailable"), "Reports must disclose missing historical telemetry");
});

test("j. Initial mode, confirmation gating on REAL -> DEMO, and authoritative response mode helpers", () => {
  // Initial safe mode resolution never trusts arbitrary strings
  assert.equal(resolveSafeMode(null), "REAL");
  assert.equal(resolveSafeMode("invalid"), "REAL");
  assert.equal(resolveSafeMode("DEMO"), "DEMO");
  assert.equal(resolveSafeMode("REAL"), "REAL");

  // Switching REAL -> DEMO requires explicit confirmation; DEMO -> REAL returns directly
  assert.equal(resolveModeSwitchAction("REAL"), "confirm_demo");
  assert.equal(resolveModeSwitchAction("DEMO"), "switch_to_real");

  // Authoritative mode must never infer REAL solely because a response arrived when payload/mode signals DEMO
  const verifiedReal = resolveAuthoritativeMode({ appMode: "REAL", responseMode: "REAL" });
  assert.equal(verifiedReal.displayMode, "REAL");
  assert.equal(verifiedReal.isMismatch, false);
  assert.match(verifiedReal.pathwayLabel, /Verified/);

  const unverifiedReal = resolveAuthoritativeMode({ appMode: "REAL", responseMode: null });
  assert.equal(unverifiedReal.displayMode, "REAL");
  assert.doesNotMatch(unverifiedReal.pathwayLabel, /Verified/);

  const demoContaminationInReal = resolveAuthoritativeMode({ appMode: "REAL", responseMode: "DEMO" });
  assert.equal(demoContaminationInReal.isMismatch, true);
  assert.equal(demoContaminationInReal.displayMode, "DEMO");

  const payloadContamination = resolveAuthoritativeMode({ appMode: "REAL", isDemoPayload: true });
  assert.equal(payloadContamination.isMismatch, true);
  assert.equal(payloadContamination.displayMode, "DEMO");

  const demoContext = resolveAuthoritativeMode({ appMode: "DEMO", responseMode: "DEMO" });
  assert.equal(demoContext.displayMode, "DEMO");
  assert.equal(demoContext.isMismatch, false);
});

test("k. Global mode banner, confirmation modal, route headers, modules, and chatbot mode isolation", () => {
  const root = path.resolve(process.cwd());

  const layoutSrc = fs.readFileSync(path.join(root, "src/dashboard/DashboardLayout.jsx"), "utf8");
  assert.match(layoutSrc, /<GlobalOperatingModeBanner\s*\/>/, "DashboardLayout must render GlobalOperatingModeBanner across all routes");
  assert.match(layoutSrc, /<DemoModeConfirmModal\s*\/>/, "DashboardLayout must mount explicit DEMO switch confirmation modal");
  assert.match(layoutSrc, /"\/dashboard\/orchestrator"/);
  assert.match(layoutSrc, /"\/dashboard\/scenario-simulator"/);

  const headerSrc = fs.readFileSync(path.join(root, "src/dashboard/Header.jsx"), "utf8");
  assert.match(headerSrc, /onClick=\{requestToggleMode\}/, "Header toggle pill must confirm before entering DEMO");
  assert.match(headerSrc, /border-border-strong bg-bg text-navy/, "REAL indicator pill must use neutral professional styling");
  assert.match(headerSrc, /border-amber\/60 bg-amber-tint text-amber-dark/, "DEMO indicator pill must use warning styling");

  const requiredModulePaths = [
    "src/dashboard/pages/Overview.jsx",
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
    "src/dashboard/pages/ScenarioSimulator.jsx",
    "src/dashboard/pages/AIAssistant.jsx",
  ];
  for (const rel of requiredModulePaths) {
    const src = fs.readFileSync(path.join(root, rel), "utf8");
    assert.match(src, /OperatingModePill/, `${rel} must display OperatingModePill indicator`);
  }

  const aiSrc = fs.readFileSync(path.join(root, "src/dashboard/pages/AIAssistant.jsx"), "utf8");
  assert.match(aiSrc, /messagesByMode/, "AIAssistant must isolate chat transcripts by mode");
  assert.match(aiSrc, /sessionByMode/, "AIAssistant must isolate session IDs by mode");
  assert.match(aiSrc, /res\?\.mode/, "AIAssistant must consume authoritative response mode metadata");

  const reportSrc = fs.readFileSync(path.join(root, "src/dashboard/components/OperationalReport.jsx"), "utf8");
  assert.match(reportSrc, /OperatingModePill/, "Chatbot reports must render authoritative OperatingModePill");
  assert.match(reportSrc, /DEMO MODE RESPONSE/, "Chatbot DEMO reports must show explicit simulated data notice");
});
