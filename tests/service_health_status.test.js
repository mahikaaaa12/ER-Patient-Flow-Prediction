import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  SERVICE_AVAILABILITY_STATUS,
  resolvePredictionServicesSummary,
} from "../src/dashboard/utils/serviceHealth.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

const HEALTHY_ALL_MODELS = {
  status: "healthy",
  ready: true,
  artifacts_loaded: true,
  manifest_verified: true,
  database: { connected: true },
  model_health: {
    patient_volume_model: "AVAILABLE",
    waiting_time_model: "AVAILABLE",
    crowding_model: "AVAILABLE",
    flow_pattern_model: "AVAILABLE",
    high_demand_model: "AVAILABLE",
  },
};

test("resolvePredictionServicesSummary requires real health verification and distinguishes UNKNOWN from OPERATIONAL", () => {
  const unknown = resolvePredictionServicesSummary({
    isRealMode: true,
    health: null,
    healthLoading: false,
    healthError: null,
    predictionsError: null,
  });
  assert.equal(unknown.overall.status, SERVICE_AVAILABILITY_STATUS.UNKNOWN);
  assert.equal(unknown.overall.label, "Status Unknown");
  for (const eng of unknown.engines) {
    assert.equal(eng.status, SERVICE_AVAILABILITY_STATUS.UNKNOWN);
  }

  const verified = resolvePredictionServicesSummary({
    isRealMode: true,
    health: HEALTHY_ALL_MODELS,
    manifestVerified: true,
    chatbotHealth: { status: "healthy" },
  });
  assert.equal(verified.overall.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  assert.equal(verified.overall.label, "All Services Operational");
  assert.equal(verified.database.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  assert.equal(verified.chatbot.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  for (const eng of verified.engines) {
    assert.ok(eng.name && !eng.name.includes("Operational"));
    assert.equal(eng.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  }
});

test("resolvePredictionServicesSummary handles backend failure and partial service degradation cleanly", () => {
  const offline = resolvePredictionServicesSummary({
    isRealMode: true,
    health: null,
    healthError: "Backend offline",
    predictionsError: { status: 503, isServiceUnavailable: true },
    chatbotError: "Chatbot offline",
  });
  assert.equal(offline.overall.status, SERVICE_AVAILABILITY_STATUS.UNKNOWN);
  assert.equal(offline.database.status, SERVICE_AVAILABILITY_STATUS.UNAVAILABLE);
  assert.equal(offline.services.mainApi.status, "UNAVAILABLE");
  assert.equal(offline.services.predictionServices.status, "UNKNOWN");

  const partial = resolvePredictionServicesSummary({
    isRealMode: true,
    health: {
      ...HEALTHY_ALL_MODELS,
      model_health: {
        ...HEALTHY_ALL_MODELS.model_health,
        waiting_time_model: "UNAVAILABLE",
      },
    },
    manifestVerified: true,
    overviewPayload: {
      engine_status: {
        forecast: "success",
        waiting_time: "failed",
        crowding_risk: "success",
        flow_pattern: "success",
        surge_detection: "success",
      },
    },
  });
  assert.equal(partial.overall.status, SERVICE_AVAILABILITY_STATUS.DEGRADED);
  assert.equal(partial.overall.label, "Partial Availability");
  const wt = partial.engines.find((e) => e.key === "waiting_time");
  const cr = partial.engines.find((e) => e.key === "crowding_risk");
  assert.equal(wt.status, SERVICE_AVAILABILITY_STATUS.UNAVAILABLE);
  assert.equal(cr.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
});

test("chatbot unavailability stays strictly isolated and never degrades ML operational status", () => {
  const isolated = resolvePredictionServicesSummary({
    isRealMode: true,
    health: HEALTHY_ALL_MODELS,
    manifestVerified: true,
    chatbotHealth: null,
    chatbotError: "Chatbot microservice connection refused",
  });
  assert.equal(isolated.chatbot.status, SERVICE_AVAILABILITY_STATUS.UNAVAILABLE);
  assert.equal(isolated.overall.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  for (const eng of isolated.engines) {
    assert.equal(eng.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  }
});

test("REAL and DEMO service health modes remain strictly isolated", () => {
  const demo = resolvePredictionServicesSummary({
    isRealMode: false,
    health: null,
    healthError: "Backend offline",
    chatbotError: "Chatbot offline",
  });
  assert.equal(demo.overall.status, SERVICE_AVAILABILITY_STATUS.DEMO);
  assert.equal(demo.overall.label, "DEMO (Simulated)");
  assert.equal(demo.database.status, SERVICE_AVAILABILITY_STATUS.DEMO);
  assert.equal(demo.chatbot.status, SERVICE_AVAILABILITY_STATUS.DEMO);
  for (const eng of demo.engines) {
    assert.equal(eng.status, SERVICE_AVAILABILITY_STATUS.DEMO);
  }
});

test("RBAC 403 facility restriction on overview does not falsely report healthy ML engines as degraded", () => {
  const rbacBlocked = resolvePredictionServicesSummary({
    isRealMode: true,
    health: HEALTHY_ALL_MODELS,
    manifestVerified: true,
    predictionsError: { status: 403, isPermissionError: true, category: "permission" },
    chatbotHealth: { status: "healthy" },
  });
  assert.equal(rbacBlocked.overall.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  assert.equal(rbacBlocked.overall.label, "All Services Operational");
});

test("Overview and ScenarioSimulator contain no leftover undefined references", () => {
  const overviewSrc = fs.readFileSync(path.join(REPO_ROOT, "src/dashboard/pages/Overview.jsx"), "utf8");
  assert.equal(/\bisServicesOnline\b/.test(overviewSrc), false, "Overview.jsx must not reference undefined isServicesOnline");
  assert.ok(overviewSrc.includes("resolvePredictionServicesSummary"), "Overview.jsx must consume resolvePredictionServicesSummary");

  const scenarioSrc = fs.readFileSync(path.join(REPO_ROOT, "src/dashboard/pages/ScenarioSimulator.jsx"), "utf8");
  assert.equal(scenarioSrc.includes("observation_timestamp: state?.observation_timestamp"), false, "ScenarioSimulator.jsx must not reference undefined state inside computeDemoPredictions");
  assert.equal(/\bReact\.useRef\b/.test(scenarioSrc), false, "ScenarioSimulator.jsx must import useRef rather than calling undeclared React.useRef");
});

test("resolvePredictionServicesSummary exposes independent Main API, Auth, Prediction, ML, DB, and Chatbot statuses", () => {
  const degradedMlWithAuthUp = resolvePredictionServicesSummary({
    isRealMode: true,
    health: {
      status: "degraded",
      ready: false,
      artifacts_loaded: false,
      manifest_verified: false,
      database: { connected: true },
      services: {
        main_api: { status: "AVAILABLE" },
        auth_service: { status: "AVAILABLE" },
        prediction_services: { status: "UNAVAILABLE" },
        ml_models: { status: "UNAVAILABLE" },
        database: { status: "AVAILABLE" },
      },
      model_health: {
        patient_volume_model: "UNAVAILABLE",
        waiting_time_model: "UNAVAILABLE",
        crowding_model: "UNAVAILABLE",
        flow_pattern_model: "UNAVAILABLE",
        high_demand_model: "UNAVAILABLE",
      },
    },
    chatbotError: "Chatbot offline",
  });

  assert.equal(degradedMlWithAuthUp.services.mainApi.status, "AVAILABLE");
  assert.equal(degradedMlWithAuthUp.services.authService.status, "AVAILABLE");
  assert.equal(degradedMlWithAuthUp.services.database.status, "AVAILABLE");
  assert.equal(degradedMlWithAuthUp.services.predictionServices.status, "UNAVAILABLE");
  assert.equal(degradedMlWithAuthUp.services.mlModels.status, "UNAVAILABLE");
  assert.equal(degradedMlWithAuthUp.services.chatbot.status, "UNAVAILABLE");
});

test("Degraded chatbot microservice status maps to DEGRADED rather than UNAVAILABLE or UNKNOWN", () => {
  const summary = resolvePredictionServicesSummary({
    isRealMode: true,
    health: HEALTHY_ALL_MODELS,
    manifestVerified: true,
    chatbotHealth: { status: "degraded", backend_available: false, rag_available: true },
  });
  assert.equal(summary.chatbot.status, SERVICE_AVAILABILITY_STATUS.DEGRADED);
  assert.equal(summary.chatbot.label, "Degraded (Backend/RAG)");
  assert.equal(summary.services.chatbot.status, SERVICE_AVAILABILITY_STATUS.DEGRADED);
  assert.equal(summary.overall.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
});
