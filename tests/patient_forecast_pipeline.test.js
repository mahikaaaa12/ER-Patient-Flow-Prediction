import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  SERVICE_AVAILABILITY_STATUS,
  resolvePredictionServicesSummary,
} from "../src/dashboard/utils/serviceHealth.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

function readRel(rel) {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}

const HEALTHY_MODELS = {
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

test("MISSING_HISTORY does not falsely flag a healthy ML forecast model as offline/UNAVAILABLE", () => {
  const summary = resolvePredictionServicesSummary({
    isRealMode: true,
    health: HEALTHY_MODELS,
    manifestVerified: true,
    overviewPayload: {
      engine_status: {
        forecast: "unavailable",
        waiting_time: "success",
        crowding_risk: "success",
        flow_pattern: "success",
        surge_detection: "success",
      },
      forecast: {
        is_available: false,
        status: "unavailable",
        error_code: "MISSING_HISTORY",
        forecast_source: "UNAVAILABLE",
      },
    },
  });

  const fcEngine = summary.engines.find((e) => e.key === "forecast");
  assert.equal(fcEngine.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
  assert.equal(fcEngine.statusLabel, "Awaiting History");
  assert.equal(summary.overall.status, SERVICE_AVAILABILITY_STATUS.OPERATIONAL);
});

test("Actual forecast model failure still reports UNAVAILABLE", () => {
  const summary = resolvePredictionServicesSummary({
    isRealMode: true,
    health: {
      ...HEALTHY_MODELS,
      model_health: {
        ...HEALTHY_MODELS.model_health,
        patient_volume_model: "UNAVAILABLE",
      },
    },
    manifestVerified: true,
    overviewPayload: {
      engine_status: {
        forecast: "failed",
        waiting_time: "success",
        crowding_risk: "success",
        flow_pattern: "success",
        surge_detection: "success",
      },
      forecast: {
        is_available: false,
        status: "unavailable",
        error_code: "ENGINE_FAILURE",
      },
    },
  });

  const fcEngine = summary.engines.find((e) => e.key === "forecast");
  assert.equal(fcEngine.status, SERVICE_AVAILABILITY_STATUS.UNAVAILABLE);
});

test("ERContext initializes REAL overview automatically when authenticated and inputs are valid, and frontend handles history vs failure cleanly", () => {
  const erCtx = readRel("src/context/ERContext.jsx");
  assert.match(erCtx, /validateHospitalOperationalInput/);
  assert.match(erCtx, /awaiting_history/);
  assert.ok(
    !erCtx.includes("if (targetMode === \"REAL\" && !operationalStateConfirmedRef.current) {\n      return null;\n    }"),
    "ERContext.updatePredictions must not silently suppress valid initial REAL prediction requests"
  );

  const apiSrc = readRel("src/services/api.js");
  assert.match(apiSrc, /getArrivalHistoryCoverage/);
  assert.match(apiSrc, /ingestArrivalHistory/);
  assert.match(apiSrc, /validateArrivalHistory/);
  assert.match(apiSrc, /\/api\/history\/arrivals/);

  const pfSrc = readRel("src/dashboard/pages/PatientForecast.jsx");
  assert.match(pfSrc, /Awaiting historical arrival data/);
  assert.match(pfSrc, /Historical data coverage insufficient/);
  assert.match(pfSrc, /Forecasting service temporarily unavailable/);
  assert.match(pfSrc, /getArrivalHistoryCoverage/);
  assert.match(pfSrc, /ingestArrivalHistory/);
  assert.match(pfSrc, /is_available === false/);

  const ovSrc = readRel("src/dashboard/pages/Overview.jsx");
  assert.match(ovSrc, /Awaiting historical arrival data/);
  assert.match(ovSrc, /Historical data coverage insufficient/);
});
