import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { APP_CONFIG } from "../src/config/appConfig.js";
import { buildPredictionEnvelope, computeOperationalStateVersion, readPredictionCache } from "../src/context/predictionCache.js";
import {
  classifyPredictionFreshness,
  formatTimestampWithTimezone,
  normalizeFreshnessThresholds,
  resolvePredictionSource,
} from "../src/dashboard/utils/predictionMetadata.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

class MemoryStorage {
  constructor() {
    this.map = new Map();
  }
  getItem(k) {
    return this.map.has(k) ? this.map.get(k) : null;
  }
  setItem(k, v) {
    this.map.set(k, String(v));
  }
  removeItem(k) {
    this.map.delete(k);
  }
}

test("Missing and invalid timestamps render explicit unavailability without fabricating dates", () => {
  for (const missing of [null, undefined, "", "   "]) {
    const res = formatTimestampWithTimezone(missing);
    assert.equal(res.isValid, false);
    assert.equal(res.isMissing, true);
    assert.equal(res.formatted, "Timestamp unavailable");
    assert.equal(res.shortTime, null);

    const fresh = classifyPredictionFreshness(missing);
    assert.equal(fresh.status, "unavailable");
    assert.equal(fresh.label, "Timestamp unavailable");
  }

  for (const invalid of ["not-a-date", "2026-99-99T12:00:00Z", "invalid/ts"]) {
    const res = formatTimestampWithTimezone(invalid);
    assert.equal(res.isValid, false);
    assert.equal(res.isMissing, false);
    assert.equal(res.formatted, "Invalid timestamp");

    const fresh = classifyPredictionFreshness(invalid);
    assert.equal(fresh.status, "unavailable");
    assert.equal(fresh.label, "Invalid timestamp");
  }

  // Future clock skew (> 60s ahead) is rejected cleanly
  const futureIso = new Date(Date.now() + 5 * 60 * 1000).toISOString();
  const skewed = classifyPredictionFreshness(futureIso);
  assert.equal(skewed.status, "unavailable");
  assert.equal(skewed.label, "Invalid timestamp");
});

test("Timezone formatting preserves underlying source timezone across UTC, +05:30, and -04:00", () => {
  const utcMeta = formatTimestampWithTimezone("2026-12-10T04:15:30Z");
  assert.equal(utcMeta.isValid, true);
  assert.equal(utcMeta.sourceTimezone, "UTC");
  assert.equal(utcMeta.formatted, "Dec 10, 2026 04:15:30 UTC");
  assert.equal(utcMeta.shortTime, "04:15 UTC");

  const istMeta = formatTimestampWithTimezone("2026-12-10T09:45:30+05:30");
  assert.equal(istMeta.isValid, true);
  assert.equal(istMeta.sourceTimezone, "UTC+05:30");
  assert.equal(istMeta.formatted, "Dec 10, 2026 09:45:30 UTC+05:30");
  assert.equal(istMeta.shortTime, "09:45 UTC+05:30");

  const estMeta = formatTimestampWithTimezone("2026-12-10T23:10:05-04:00");
  assert.equal(estMeta.isValid, true);
  assert.equal(estMeta.sourceTimezone, "UTC-04:00");
  assert.equal(estMeta.formatted, "Dec 10, 2026 23:10:05 UTC-04:00");
});

test("Freshness classification respects explicit appConfig and backend threshold overrides", () => {
  assert.ok(APP_CONFIG.freshnessThresholds.recentMaxSeconds > 0);
  assert.ok(APP_CONFIG.freshnessThresholds.staleAfterSeconds >= APP_CONFIG.freshnessThresholds.olderMaxSeconds);

  const nowMs = Date.parse("2026-12-10T10:00:00Z");
  const cfg = normalizeFreshnessThresholds({
    recent_max_seconds: 120,
    older_max_seconds: 600,
    stale_after_seconds: 600,
  });

  const recent = classifyPredictionFreshness("2026-12-10T09:59:00Z", { thresholds: cfg, nowMs });
  assert.equal(recent.status, "recent");
  assert.equal(recent.label, "Recently generated");

  const older = classifyPredictionFreshness("2026-12-10T09:55:00Z", { thresholds: cfg, nowMs });
  assert.equal(older.status, "older");
  assert.equal(older.label, "Older prediction");

  const stale = classifyPredictionFreshness("2026-12-10T09:40:00Z", { thresholds: cfg, nowMs });
  assert.equal(stale.status, "stale");
  assert.equal(stale.label, "Stale prediction");
});

test("Cached envelope keeps model generation time separate from client retrieval time", () => {
  const storage = new MemoryStorage();
  const opState = { occupancy_percent: 78, patients_waiting: 24, arrival_rate: 28 };
  const sampleResults = {
    waiting_time: { waiting_time_minutes: 34 },
    crowding_risk: { crowding_level: "HIGH", crowding_score: 71 },
    flow_pattern: { pattern_name: "Medium Demand" },
    surge_detection: { is_surge: false },
    forecast: { status: "available", is_available: true, forecast_source: "EXPLICIT_TIMESTAMPED_OBSERVATIONS" },
    // Notice backend omitted generated_at
  };

  const envWithoutBackendGen = buildPredictionEnvelope({
    mode: "REAL",
    results: sampleResults,
    operationalState: opState,
    requestId: "req-no-gen",
    generatedAt: null,
    retrievedAt: "2026-12-10T10:00:00Z",
  });

  // Model generation time must remain null rather than masquerading as client retrieval time
  assert.equal(envWithoutBackendGen.model_generated_at, null);
  assert.equal(envWithoutBackendGen.retrieved_at, "2026-12-10T10:00:00Z");

  const modelTs = new Date(Date.now() - 4 * 60 * 1000).toISOString();
  const envWithBackendGen = buildPredictionEnvelope({
    mode: "REAL",
    results: { ...sampleResults, generated_at: modelTs },
    operationalState: opState,
    requestId: "req-with-gen",
    retrievedAt: new Date().toISOString(),
  });
  storage.setItem("erflow_predictions_REAL", JSON.stringify(envWithBackendGen));
  const restored = readPredictionCache(storage, "REAL", opState);
  assert.ok(restored);
  assert.equal(restored.model_generated_at, modelTs);
  assert.equal(restored.operational_state_version, computeOperationalStateVersion(opState));
});

test("Prediction sources never fabricate model names and modules mount PredictionMetadata", () => {
  assert.deepEqual(resolvePredictionSource(null), { label: "Unknown source", isKnown: false });
  assert.deepEqual(resolvePredictionSource(""), { label: "Unknown source", isKnown: false });
  assert.deepEqual(resolvePredictionSource("   "), { label: "Unknown source", isKnown: false });
  assert.deepEqual(resolvePredictionSource("Statistical Direct Ridge Forecaster"), {
    label: "Statistical Direct Ridge Forecaster",
    isKnown: true,
  });

  const requiredPages = [
    "src/dashboard/pages/Overview.jsx",
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/WaitingTime.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/ScenarioSimulator.jsx",
  ];
  for (const rel of requiredPages) {
    const src = fs.readFileSync(path.join(ROOT, rel), "utf8");
    assert.match(src, /<PredictionMetadata\b/, `${rel} must mount PredictionMetadata component`);
  }

  // Ensure hardcoded unverified fallback names were removed in REAL-mode paths
  const wtSrc = fs.readFileSync(path.join(ROOT, "src/dashboard/pages/WaitingTime.jsx"), "utf8");
  assert.doesNotMatch(wtSrc, /XGBoost Regressor v2/);

  const crSrc = fs.readFileSync(path.join(ROOT, "src/dashboard/pages/CrowdingRisk.jsx"), "utf8");
  assert.doesNotMatch(crSrc, /isRealMode\s*\?\s*data\?\.model_name\s*\|\|\s*"XGBoost Classifier"/);
});
