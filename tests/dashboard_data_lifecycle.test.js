import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  DATA_QUALITY_STATUS,
  DATA_QUALITY_UI_CONFIG,
  assessModuleDataQuality,
  assessOverviewDataQuality,
} from "../src/dashboard/utils/dataQuality.js";
import { isEngineFallbackOrFailed } from "../src/dashboard/utils/uiStates.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

function readSrc(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8");
}

const VALID_STATE = {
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
};

test("assessModuleDataQuality distinguishes PENDING and loading from backend UNAVAILABLE", () => {
  assert.ok(DATA_QUALITY_UI_CONFIG[DATA_QUALITY_STATUS.PENDING]);

  const initialPending = assessModuleDataQuality({
    moduleKey: "waiting_time",
    operationalState: VALID_STATE,
    predictionPayload: null,
    error: null,
    loading: false,
  });
  assert.equal(initialPending.status, DATA_QUALITY_STATUS.PENDING);
  assert.equal(initialPending.warnings[0]?.code, "PREDICTION_PENDING");
  assert.match(initialPending.warnings[0]?.message || "", /not completed/i);

  const inFlight = assessModuleDataQuality({
    moduleKey: "crowding_risk",
    operationalState: VALID_STATE,
    predictionPayload: null,
    error: null,
    loading: true,
  });
  assert.equal(inFlight.status, DATA_QUALITY_STATUS.PENDING);
  assert.match(inFlight.warnings[0]?.message || "", /fetching/i);

  const engineFailed = assessModuleDataQuality({
    moduleKey: "surge_detection",
    operationalState: VALID_STATE,
    predictionPayload: null,
    overviewPayload: { engine_status: { surge_detection: "failed" } },
    error: null,
    loading: false,
  });
  assert.equal(engineFailed.status, DATA_QUALITY_STATUS.UNAVAILABLE);
});

test("assessOverviewDataQuality returns PENDING when initial predictions are still null without errors", () => {
  const overviewPending = assessOverviewDataQuality({
    operationalState: VALID_STATE,
    predictions: null,
    error: null,
    loading: true,
    isDemoMode: false,
  });
  assert.equal(overviewPending.overallStatus, DATA_QUALITY_STATUS.PENDING);
  assert.equal(overviewPending.pillars.length, 5);
  assert.ok(overviewPending.pillars.every((p) => p.assessment.status === DATA_QUALITY_STATUS.PENDING));
});

test("ERContext exposes initializationStatus and single-module refreshModulePrediction", () => {
  const src = readSrc("src/context/ERContext.jsx");
  assert.match(src, /initializationStatus/);
  assert.match(src, /async function refreshModulePrediction\(/);
  assert.match(src, /erflowApi\.getWaitingTime/);
  assert.match(src, /erflowApi\.getCrowdingRisk/);
  assert.match(src, /erflowApi\.getFlowPatterns/);
  assert.match(src, /erflowApi\.getSurgeDetection/);
  assert.match(src, /erflowApi\.getPatientForecast/);
  assert.match(src, /moduleRefreshAbortRef/);
});

test("PatientFlowJourney removes hardcoded mock strings and consumes live operationalState + loading/history states", () => {
  const src = readSrc("src/dashboard/components/PatientFlowJourney.jsx");
  assert.ok(!src.includes('"24 Patients"'), "Must not hardcode 24 Patients in triage stage");
  assert.ok(!src.includes("+33.3%"), "Must not hardcode +33.3% deviation in surge stage");
  assert.match(src, /operationalState\?\.patients_waiting/);
  assert.match(src, /operationalState\?\.severity_level/);
  assert.match(src, /Awaiting 168h history/);
  assert.match(src, /isLoading|Loading\.\.\./);
});

test("Overview passes loading to assessOverviewDataQuality and PatientFlowJourney with pending state handling", () => {
  const src = readSrc("src/dashboard/pages/Overview.jsx");
  assert.match(src, /assessOverviewDataQuality\(\{\s*operationalState,\s*predictions:\s*data,\s*error,\s*loading,\s*isDemoMode/s);
  assert.match(src, /<PatientFlowJourney[\s\S]*operationalState=\{operationalState\}[\s\S]*loading=\{loading\}[\s\S]*hasRunPredictions=\{hasRunPredictions\}/);
  assert.match(src, /wtPending/);
  assert.match(src, /crPending/);
  assert.match(src, /sgPending/);
});

test("WaitingTime and CrowdingRisk remove hardcoded defaults and latencies and support case-insensitive probabilities", () => {
  const wtSrc = readSrc("src/dashboard/pages/WaitingTime.jsx");
  assert.ok(!wtSrc.includes("patients_waiting || 24"), "WaitingTime must not fallback 0 || 24");
  assert.ok(!wtSrc.includes("18.5 ms"), "WaitingTime must not hardcode 18.5 ms latency");
  assert.match(wtSrc, /refreshModulePrediction\("waiting_time"\)/);

  const crSrc = readSrc("src/dashboard/pages/CrowdingRisk.jsx");
  assert.ok(!crSrc.includes("occupancy_percent || 78"), "CrowdingRisk must not fallback 0 || 78");
  assert.ok(!crSrc.includes("19.1 ms"), "CrowdingRisk must not hardcode 19.1 ms latency");
  assert.match(crSrc, /function readProb\(/);
  assert.match(crSrc, /refreshModulePrediction\("crowding_risk"\)/);
});

test("FlowPatterns and SurgeDetection respect REAL mode isolation and module-specific refresh", () => {
  const fpSrc = readSrc("src/dashboard/pages/FlowPatterns.jsx");
  assert.match(fpSrc, /nearest_centroid_distances/);
  assert.match(fpSrc, /isDemoMode \? MOCK_POINTS : \[\]/);
  assert.match(fpSrc, /refreshModulePrediction\("flow_pattern"\)/);

  const sgSrc = readSrc("src/dashboard/pages/SurgeDetection.jsx");
  assert.match(sgSrc, /refreshModulePrediction\("surge_detection"\)/);
  assert.match(sgSrc, /!surgeStatus\.isAvailable[\s\S]*?"Pending"[\s\S]*?"Unavailable"/);
});

test("Reports fetches PostgreSQL arrival history baseline cleanly and separates uncollected telemetry from service outages", () => {
  const src = readSrc("src/dashboard/pages/Reports.jsx");
  assert.match(src, /erflowApi\.getArrivalHistory/);
  assert.match(src, /Not yet collected/);
  assert.match(src, /Service unavailable/);
  assert.match(src, /ErrorState/);
});

test("ModelMonitoring enforces RBAC access checks, stores normalized error objects, and suppresses false healthy banners", () => {
  const src = readSrc("src/dashboard/pages/ModelMonitoring.jsx");
  assert.match(src, /monitoring:view/);
  assert.match(src, /monitoring:admin_view/);
  assert.match(src, /data-testid="monitoring-rbac-restricted"/);
  assert.match(src, /setError\(err\)/);
  assert.match(src, /<ErrorState/);
  assert.match(src, /showTelemetryContent/);
  assert.ok(!src.includes('title="Authoritative Model Health"'), "MetricCard expects label prop, not title");
});

test("ScenarioSimulator invokes isEngineFallbackOrFailed with object argument and passes affectedItems", () => {
  const src = readSrc("src/dashboard/pages/ScenarioSimulator.jsx");
  assert.match(src, /isEngineFallbackOrFailed\(\{\s*overviewPayload:\s*scenarioData,\s*engineKey:\s*k,\s*modelPayload:\s*scenarioData\?\.\[k\]/s);
  assert.match(src, /affectedItems=\{partialSimulationEngines\}/);
  assert.ok(!src.includes("affectedSignals={partialSimulationEngines}"));

  // Confirm helper actually blocks failed/fallback object inputs properly
  assert.equal(
    isEngineFallbackOrFailed({
      overviewPayload: { engine_status: { crowding_risk: "failed" } },
      engineKey: "crowding_risk",
      modelPayload: null,
    }).blocked,
    true
  );
  assert.equal(
    isEngineFallbackOrFailed({
      overviewPayload: { engine_status: { crowding_risk: "success" } },
      engineKey: "crowding_risk",
      modelPayload: { crowding_level: "HIGH", crowding_score: 72 },
    }).blocked,
    false
  );
});
