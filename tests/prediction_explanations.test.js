import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  buildPredictionExplanation,
  extractVerifiedAttributions,
} from "../src/dashboard/utils/predictionExplanations.js";
import { DATA_QUALITY_STATUS } from "../src/dashboard/utils/dataQuality.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

const SAMPLE_STATE = {
  occupancy_percent: 78,
  patients_waiting: 24,
  arrival_rate: 28,
  available_beds: 8,
  available_doctors: 5,
  available_nurses: 9,
  severity_level: 3,
};

test("Patient Forecast explanation uses plain language, includes calibrated range, and preserves technical metrics", () => {
  const result = buildPredictionExplanation({
    moduleKey: "forecast",
    horizon: "24h",
    operationalState: SAMPLE_STATE,
    predictionPayload: {
      is_available: true,
      predicted_arrivals: 75,
      predicted_peak_rate: 34.2,
      predicted_peak_time: "7:00 PM",
      prediction_interval: {
        is_available: true,
        lower: 65,
        upper: 88,
        nominal_coverage: 0.90,
        empirical_coverage: 0.892,
        calibration_sample_count: 850,
      },
      history_window: { provided_hours: 168, required_hours: 168 },
      model_name: "Statistical Direct Ridge Forecaster",
      model_version: "2.0.0",
      forecast_source: "EXPLICIT_HOSPITAL_HISTORY",
      uncertainty_method: "normalized_split_conformal",
      validation_metrics: { ridge_baseline_1h_mae: 3.49, ridge_baseline_24h_mae: 4.12 },
    },
    isDemoMode: false,
  });

  assert.equal(result.modeLabel, "REAL OPERATING PATHWAY");
  assert.equal(result.demoDisclaimer, null);
  assert.match(result.sections.whatPredicted, /estimates approximately 75 arrivals/i);
  assert.match(result.sections.whatPredicted, /65 to 88 arrivals/);
  assert.match(result.sections.supportingInfo, /168 hours of recorded patient arrival history/);
  assert.match(result.sections.contributingConditions, /not causal|statistical patterns rather than causal/i);
  // Prescriptive clinical commands must be absent
  assert.doesNotMatch(result.sections.nextConsiderations, /\b(must initiate|fast-track ESI|order)\b/i);

  // Technical metrics retained only inside expandable section data
  assert.ok(result.technicalMetrics.some((m) => m.label.includes("Empirical Coverage") && m.value.includes("89.2%")));
  assert.ok(result.technicalMetrics.some((m) => m.label.includes("Holdout Benchmark Error") && m.value.includes("MAE 3.49")));
});

test("Missing explanation metadata and unavailable attribution never fabricate factor importances", () => {
  const noAttr = extractVerifiedAttributions({ crowding_level: "HIGH", crowding_score: 76 });
  assert.equal(noAttr.available, false);
  assert.deepEqual(noAttr.items, []);

  const crowdExpl = buildPredictionExplanation({
    moduleKey: "crowding_risk",
    operationalState: SAMPLE_STATE,
    predictionPayload: {
      crowding_level: "HIGH",
      crowding_score: 76,
      expected_window: "Next 3 Hours",
      probabilities: { High: 0.72, Moderate: 0.28 },
    },
    dataQualityAssessment: {
      status: DATA_QUALITY_STATUS.PARTIAL,
      isComplete: false,
      missingSignals: ["Occupancy information"],
    },
    isDemoMode: false,
  });

  assert.equal(crowdExpl.attributionAvailable, false);
  assert.match(crowdExpl.sections.contributingConditions, /unavailable.*no contributor rankings were fabricated/i);
  assert.match(crowdExpl.sections.uncertainties, /Occupancy information/);
  assert.equal(crowdExpl.epistemicLabels.association, "Attribution Unavailable");
});

test("Verified model attribution preserves statistical association framing rather than causal claims", () => {
  const wtExpl = buildPredictionExplanation({
    moduleKey: "waiting_time",
    operationalState: SAMPLE_STATE,
    predictionPayload: {
      waiting_time_minutes: 42,
      predicted_1h: 47,
      predicted_peak: 58,
      trend: "Increasing",
      explanation: {
        top_contributing_features: [
          { feature: "Patients Waiting", contribution: 14.2, direction: "increases_wait" },
          { feature: "Staff Total", contribution: -3.1, direction: "decreases_wait" },
        ],
      },
    },
    isDemoMode: false,
  });

  assert.equal(wtExpl.attributionAvailable, true);
  assert.match(wtExpl.sections.contributingConditions, /statistical associations \(not causal proof\)/i);
  assert.match(wtExpl.sections.contributingConditions, /Patients Waiting is associated with higher predicted strain/);
  assert.match(wtExpl.sections.nextConsiderations, /may consider/i);
});

test("Flow Patterns, Surge Detection, Scenario Simulator, and DEMO mode preserve clear epistemic boundaries", () => {
  const flowExpl = buildPredictionExplanation({
    moduleKey: "flow_pattern",
    operationalState: SAMPLE_STATE,
    predictionPayload: {
      pattern_name: "High Demand",
      cluster_id: 0,
      similarity_score: 0.52,
      centroid_distance: 0.92,
      distance_margin: 0.1,
    },
    isDemoMode: true,
  });
  assert.equal(flowExpl.modeLabel, "DEMO SIMULATION");
  assert.ok(flowExpl.demoDisclaimer);
  assert.match(flowExpl.sections.uncertainties, /descriptive similarity match, not a calibrated risk probability/i);
  assert.match(flowExpl.sections.uncertainties, /boundary between two demand patterns/i);

  const surgeExpl = buildPredictionExplanation({
    moduleKey: "surge_detection",
    operationalState: SAMPLE_STATE,
    predictionPayload: {
      is_surge: true,
      alert_state: "SURGE_DETECTED",
      current_arrival_rate: 44,
      normal_arrival_rate: "24-34",
      triggered_signals: ["statistical_anomaly", "operational_threshold"],
      signals: { statistical_anomaly: {}, operational_threshold: {} },
    },
    dataQualityAssessment: {
      status: DATA_QUALITY_STATUS.PARTIAL,
      isComplete: false,
      missingSignals: ["K-Means cluster anomaly signal"],
    },
    isDemoMode: false,
  });
  assert.match(surgeExpl.sections.whatPredicted, /surge activity/i);
  assert.match(surgeExpl.sections.contributingConditions, /arrival pace unusually above/i);
  assert.match(surgeExpl.sections.uncertainties, /K-Means cluster anomaly signal/);

  const simExpl = buildPredictionExplanation({
    moduleKey: "scenario_simulator",
    operationalState: { ...SAMPLE_STATE, available_nurses: 12 },
    baselineState: SAMPLE_STATE,
    baselinePayload: { waiting_time: { waiting_time_minutes: 45 } },
    predictionPayload: {
      waiting_time: { waiting_time_minutes: 34 },
      crowding_risk: { crowding_level: "MODERATE", crowding_score: 54 },
    },
    isDemoMode: false,
  });
  assert.match(simExpl.sections.whatPredicted, /Simulated What-If Result \(not a real hospital observation\)/i);
  assert.match(simExpl.sections.uncertainties, /hypothetical 'what-if' model projections/i);
});

test("Dashboard pages mount PredictionExplanation and Overview removes fabricated fallback attributions", () => {
  const overviewSrc = fs.readFileSync(path.join(REPO_ROOT, "src/dashboard/pages/Overview.jsx"), "utf8");
  assert.doesNotMatch(overviewSrc, /contribution:\s*18\.4/, "Overview modal must not fabricate TreeSHAP numbers");
  assert.match(overviewSrc, /extractVerifiedAttributions/);

  for (const rel of [
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/WaitingTime.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
    "src/dashboard/pages/ScenarioSimulator.jsx",
  ]) {
    const src = fs.readFileSync(path.join(REPO_ROOT, rel), "utf8");
    assert.match(src, /PredictionExplanation/, `${rel} must mount PredictionExplanation`);
  }
});
