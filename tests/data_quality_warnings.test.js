import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { validateHospitalOperationalInput } from "../src/services/apiError.js";
import {
  DATA_QUALITY_STATUS,
  DATA_QUALITY_UI_CONFIG,
  assessModuleDataQuality,
  assessOverviewDataQuality,
  dedupeWarnings,
  inspectFieldValue,
} from "../src/dashboard/utils/dataQuality.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

const VALID_BASELINE_STATE = {
  hour_of_day: 18,
  day_of_week: 4,
  month: 7,
  arrival_rate: 24,
  available_beds: 8,
  available_doctors: 5,
  available_nurses: 9,
  patients_waiting: 18,
  severity_level: 3,
  occupancy_percent: 75,
};

test("inspectFieldValue strictly distinguishes explicit 0, null, omitted/empty, and invalid inputs", () => {
  const zeroCase = inspectFieldValue({ patients_waiting: 0 }, "patients_waiting", { min: 0 });
  assert.equal(zeroCase.isValid, true);
  assert.equal(zeroCase.isZero, true);
  assert.equal(zeroCase.isMissing, false);
  assert.equal(zeroCase.kind, "zero");

  const nullCase = inspectFieldValue({ occupancy_percent: null }, "occupancy_percent", { min: 0, max: 100 });
  assert.equal(nullCase.isValid, false);
  assert.equal(nullCase.isNull, true);
  assert.equal(nullCase.isMissing, true);
  assert.equal(nullCase.kind, "null");

  const omittedCase = inspectFieldValue({}, "occupancy_percent", { min: 0, max: 100 });
  assert.equal(omittedCase.isValid, false);
  assert.equal(omittedCase.isNull, false);
  assert.equal(omittedCase.isMissing, true);
  assert.equal(omittedCase.kind, "omitted");

  const blankCase = inspectFieldValue({ occupancy_percent: "" }, "occupancy_percent", { min: 0, max: 100 });
  assert.equal(blankCase.isMissing, true);
  assert.equal(blankCase.kind, "omitted");

  const nanCase = inspectFieldValue({ occupancy_percent: Number.NaN }, "occupancy_percent", { min: 0, max: 100 });
  assert.equal(nanCase.isInvalid, true);
  assert.equal(nanCase.isValid, false);

  const boolCase = inspectFieldValue({ available_beds: false }, "available_beds", { min: 0 });
  assert.equal(boolCase.isInvalid, true);

  const outOfRangeCase = inspectFieldValue({ occupancy_percent: 120 }, "occupancy_percent", { min: 0, max: 100 });
  assert.equal(outOfRangeCase.isInvalid, true);
});

test("validateHospitalOperationalInput accepts 0 while rejecting null, empty string, omitted, and boolean values", () => {
  const zeroValid = validateHospitalOperationalInput({
    ...VALID_BASELINE_STATE,
    arrival_rate: 0,
    available_beds: 0,
    available_doctors: 0,
    available_nurses: 0,
    patients_waiting: 0,
    occupancy_percent: 0,
  });
  assert.equal(zeroValid.valid, true, "Explicit 0 values must not be treated as missing");

  const nullInvalid = validateHospitalOperationalInput({
    ...VALID_BASELINE_STATE,
    occupancy_percent: null,
    patients_waiting: "",
    available_doctors: undefined,
    available_nurses: false,
  });
  assert.equal(nullInvalid.valid, false);
  assert.match(nullInvalid.errors.occupancy_percent, /null/i);
  assert.match(nullInvalid.errors.patients_waiting, /missing/i);
  assert.match(nullInvalid.errors.available_doctors, /missing/i);
  assert.match(nullInvalid.errors.available_nurses, /missing/i);
});

test("Patient Forecast data quality handles insufficient history, uncalibrated 7d intervals, and omitted optional fields", () => {
  for (const status of Object.values(DATA_QUALITY_STATUS)) {
    assert.ok(DATA_QUALITY_UI_CONFIG[status]?.label, `Missing UI config for ${status}`);
  }

  const insufficient = assessModuleDataQuality({
    moduleKey: "forecast",
    operationalState: VALID_BASELINE_STATE,
    predictionPayload: {
      is_available: false,
      error_code: "INSUFFICIENT_REAL_HISTORY",
      error: "Real-mode LSTM forecasting requires 168 hourly arrival observations; 48 provided.",
      history_window: { provided_hours: 48, required_hours: 168 },
      data_quality: {
        status: "insufficient_history",
        unavailable_signals: ["arrival_history"],
        warnings: ["Insufficient historical observations are available for this forecast horizon."],
        history_status: { provided_hours: 48, required_hours: 168 },
      },
    },
  });
  assert.equal(insufficient.status, DATA_QUALITY_STATUS.INSUFFICIENT_HISTORY);
  assert.ok(
    insufficient.warnings.some((w) => w.message.includes("Insufficient historical observations are available for this forecast horizon."))
  );
  // Deduplication prevents duplicate identical forecast warnings
  assert.equal(
    insufficient.warnings.filter((w) => w.message === "Insufficient historical observations are available for this forecast horizon.").length,
    1
  );

  const partial7d = assessModuleDataQuality({
    moduleKey: "forecast",
    horizon: "7d",
    operationalState: VALID_BASELINE_STATE,
    predictionPayload: {
      is_available: true,
      horizon: "7d",
      predicted_arrivals: 3200,
      prediction_interval: { is_available: false, unavailable_reason: "Multi-day intervals uncalibrated." },
      data_quality: { status: "partial", unavailable_signals: ["prediction_interval"] },
    },
  });
  assert.equal(partial7d.status, DATA_QUALITY_STATUS.PARTIAL);
  assert.ok(partial7d.missingSignals.includes("Calibrated prediction interval"));

  // Optional observation_timestamp & total_beds omitted MUST stay COMPLETE
  const complete24h = assessModuleDataQuality({
    moduleKey: "forecast",
    horizon: "24h",
    operationalState: VALID_BASELINE_STATE,
    predictionPayload: {
      is_available: true,
      horizon: "24h",
      prediction_interval: { is_available: true, lower: 300, upper: 420 },
      data_quality: { status: "complete" },
    },
  });
  assert.equal(complete24h.status, DATA_QUALITY_STATUS.COMPLETE);
});

test("Crowd Risk and Surge Detection flag missing occupancy, zero vs null, and missing detection signals", () => {
  const missingOccupancy = assessModuleDataQuality({
    moduleKey: "crowding_risk",
    operationalState: { ...VALID_BASELINE_STATE, occupancy_percent: null },
    predictionPayload: { crowding_level: "HIGH", probabilities: { High: 0.8 } },
  });
  assert.equal(missingOccupancy.status, DATA_QUALITY_STATUS.MISSING_REQUIRED);
  assert.ok(
    missingOccupancy.warnings.some((w) =>
      w.message.includes("Occupancy information is unavailable. This assessment may be incomplete.")
    )
  );

  // Explicit 0% occupancy and 0 waiting patients MUST remain COMPLETE
  const zeroOccupancy = assessModuleDataQuality({
    moduleKey: "crowding_risk",
    operationalState: { ...VALID_BASELINE_STATE, occupancy_percent: 0, patients_waiting: 0 },
    predictionPayload: {
      crowding_level: "LOW",
      probabilities: { Low: 0.9, Moderate: 0.1 },
      data_quality: { status: "complete" },
    },
  });
  assert.equal(zeroOccupancy.status, DATA_QUALITY_STATUS.COMPLETE);
  assert.ok(zeroOccupancy.zeroFields.includes("occupancy_percent"));
  assert.ok(zeroOccupancy.zeroFields.includes("patients_waiting"));

  // Missing surge signal object in backend response triggers PARTIAL + specific warning
  const missingSurgeSignal = assessModuleDataQuality({
    moduleKey: "surge_detection",
    operationalState: VALID_BASELINE_STATE,
    predictionPayload: {
      is_surge: false,
      signals: {
        cluster_anomaly: { triggered: false },
        statistical_anomaly: null,
        operational_threshold: { triggered: false },
      },
    },
  });
  assert.equal(missingSurgeSignal.status, DATA_QUALITY_STATUS.PARTIAL);
  assert.ok(
    missingSurgeSignal.warnings.some((w) =>
      w.message.includes("One or more required detection signals are unavailable.")
    )
  );
  assert.ok(missingSurgeSignal.missingSignals.includes("Statistical arrival Z-score signal"));
});

test("Overview consolidated assessment deduplicates repeated warnings across pillars", () => {
  const deduped = dedupeWarnings([
    { code: "A", message: "Occupancy information is unavailable. This assessment may be incomplete." },
    { code: "A", message: "Occupancy information is unavailable. This assessment may be incomplete." },
    "Patient arrival history unavailable.",
    "Patient arrival history unavailable.",
  ]);
  assert.equal(deduped.length, 2);

  const summary = assessOverviewDataQuality({
    operationalState: VALID_BASELINE_STATE,
    predictions: {
      engine_status: {
        forecast: "unavailable",
        waiting_time: "success",
        crowding_risk: "success",
        flow_pattern: "success",
        surge_detection: "success",
      },
      forecast: {
        is_available: false,
        error_code: "MISSING_HISTORY",
        history_window: { provided_hours: 0, required_hours: 168 },
      },
      waiting_time: { waiting_time_minutes: 25, data_quality: { status: "complete" } },
      crowding_risk: { crowding_level: "MODERATE", probabilities: { Moderate: 0.7 }, data_quality: { status: "complete" } },
      flow_pattern: { pattern_name: "Medium Demand", centroid_distance: 1.1, similarity_score: 0.47 },
      surge_detection: {
        is_surge: false,
        signals: { cluster_anomaly: {}, statistical_anomaly: {}, operational_threshold: {} },
      },
    },
  });

  assert.equal(summary.overallStatus, DATA_QUALITY_STATUS.PARTIAL);
  assert.equal(summary.pillars.length, 5);
  assert.ok(summary.missingSignals.includes("Patient arrival history") || summary.warnings.length > 0);
});

test("Frontend modules integrate DataQualitySummary and DataQualityWarning cleanly", () => {
  const overviewSrc = fs.readFileSync(path.join(REPO_ROOT, "src/dashboard/pages/Overview.jsx"), "utf8");
  assert.match(overviewSrc, /DataQualitySummary/);

  for (const rel of [
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/WaitingTime.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
    "src/dashboard/pages/ScenarioSimulator.jsx",
  ]) {
    const src = fs.readFileSync(path.join(REPO_ROOT, rel), "utf8");
    assert.match(src, /DataQualityWarning/, `${rel} must display contextual DataQualityWarning`);
  }
});
