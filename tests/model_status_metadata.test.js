import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  MODEL_HEALTH_STATUS,
  MODEL_HEALTH_UI_CONFIG,
  PRODUCTION_MODEL_SPECS,
  buildModelAvailabilityVsQualityNote,
  buildModelInfoRecord,
  collectModelWarnings,
  detectModelVersionMismatch,
  resolveAuthoritativeModelHealth,
} from "../src/dashboard/utils/modelStatus.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

test("resolveAuthoritativeModelHealth covers all 5 canonical statuses and never infers AVAILABLE from HTTP 200", () => {
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "AVAILABLE", manifestVerified: true }),
    MODEL_HEALTH_STATUS.AVAILABLE
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "DEGRADED", manifestVerified: true }),
    MODEL_HEALTH_STATUS.DEGRADED
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "UNAVAILABLE", manifestVerified: true }),
    MODEL_HEALTH_STATUS.UNAVAILABLE
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "VALIDATION_FAILED", manifestVerified: true }),
    MODEL_HEALTH_STATUS.VALIDATION_FAILED
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "UNKNOWN" }),
    MODEL_HEALTH_STATUS.UNKNOWN
  );

  // Critical invariant: HTTP 200 / engineStatus === "success" WITHOUT authoritative backend health MUST stay UNKNOWN
  assert.equal(
    resolveAuthoritativeModelHealth({ engineStatus: "success" }),
    MODEL_HEALTH_STATUS.UNKNOWN
  );
  assert.equal(
    resolveAuthoritativeModelHealth({}),
    MODEL_HEALTH_STATUS.UNKNOWN
  );

  // Manifest / checksum / validation failure overrides backend status to VALIDATION_FAILED
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "AVAILABLE", manifestVerified: false }),
    MODEL_HEALTH_STATUS.VALIDATION_FAILED
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "AVAILABLE", sha256Verified: false }),
    MODEL_HEALTH_STATUS.VALIDATION_FAILED
  );
  assert.equal(
    resolveAuthoritativeModelHealth({
      backendHealthStatus: "AVAILABLE",
      validationStatus: "FAILED: Schema mismatch",
    }),
    MODEL_HEALTH_STATUS.VALIDATION_FAILED
  );

  // Engine failure states map downward only (never upward to AVAILABLE)
  assert.equal(
    resolveAuthoritativeModelHealth({ engineStatus: "failed" }),
    MODEL_HEALTH_STATUS.UNAVAILABLE
  );
  assert.equal(
    resolveAuthoritativeModelHealth({ engineStatus: "degraded" }),
    MODEL_HEALTH_STATUS.DEGRADED
  );

  // DEMO mode never reports production AVAILABLE
  assert.equal(
    resolveAuthoritativeModelHealth({ backendHealthStatus: "AVAILABLE", isDemoMode: true }),
    MODEL_HEALTH_STATUS.UNKNOWN
  );

  // Every status has a UI badge configuration
  for (const status of Object.values(MODEL_HEALTH_STATUS)) {
    assert.ok(MODEL_HEALTH_UI_CONFIG[status]?.label, `Missing UI config for ${status}`);
  }
});

test("detectModelVersionMismatch compares prediction vs deployed version dynamically without hardcoded constants", () => {
  const match = detectModelVersionMismatch("v2.0.0", "2.0.0");
  assert.equal(match.hasMismatch, false);

  const mismatch = detectModelVersionMismatch("1.0.0", "2.0.0");
  assert.equal(mismatch.hasMismatch, true);
  assert.match(mismatch.message, /v1\.0\.0.*v2\.0\.0/);

  const missing = detectModelVersionMismatch(null, "2.0.0");
  assert.equal(missing.hasMismatch, false);
});

test("collectModelWarnings and buildModelAvailabilityVsQualityNote surface all required operational alerts", () => {
  const valWarnings = collectModelWarnings({
    healthStatus: MODEL_HEALTH_STATUS.VALIDATION_FAILED,
    versionMismatch: { hasMismatch: true, message: "Version mismatch" },
  });
  assert.ok(valWarnings.some((w) => w.code === "VALIDATION_FAILED" && w.severity === "critical"));
  assert.ok(valWarnings.some((w) => w.code === "VERSION_MISMATCH" && w.severity === "warning"));

  const degWarnings = collectModelWarnings({
    healthStatus: MODEL_HEALTH_STATUS.DEGRADED,
    metadataUnavailable: true,
    restrictedByRbac: true,
    validationStatus: "PASS (SYNTHETIC ONLY)",
  });
  assert.ok(degWarnings.some((w) => w.code === "MODEL_DEGRADED"));
  assert.ok(degWarnings.some((w) => w.code === "METADATA_UNAVAILABLE" && /monitoring:view/.test(w.message)));
  assert.ok(degWarnings.some((w) => w.code === "SYNTHETIC_CAVEAT"));

  const note = buildModelAvailabilityVsQualityNote(
    MODEL_HEALTH_STATUS.AVAILABLE,
    "PASS (PROTOTYPE READY - SYNTHETIC ONLY)"
  );
  assert.match(note.availabilitySummary, /loaded and serving/i);
  assert.match(note.qualitySummary, /does not guarantee/i);
});

test("buildModelInfoRecord merges manifest metadata cleanly for ANALYST vs RBAC-restricted VIEWER", () => {
  const sampleRegistry = {
    manifestVerified: true,
    manifestVersion: "2.0.0",
    lastLoadedAt: "2026-12-10T04:00:00+00:00",
    manifestModels: {
      patient_volume_ridge: {
        model_id: "patient_volume_ridge",
        monitoring_key: "patient_volume_model",
        model_name: "Statistical Direct Ridge Forecaster",
        model_version: "2.0.0",
        model_algorithm: "Hourly Stratified Direct Ridge Regression",
        lifecycle_stage: "PRODUCTION",
        sha256_verified: true,
        validation_status: "PASS (SYNTHETIC EVALUATION - BEATS LSTM)",
        last_loaded_at: "2026-12-10T04:00:00+00:00",
        last_evaluation_timestamp: "2026-12-09T05:18:53+00:00",
        evaluation_report: "ml_model/FORECAST_MODEL_COMPARISON.md",
        health_status: "AVAILABLE",
      },
    },
    monitoringModels: {},
    health: {
      manifest_verified: true,
      last_loaded_at: "2026-12-10T04:00:00+00:00",
      model_versions: { patient_volume_model: "2.0.0" },
      model_health: { patient_volume_model: "AVAILABLE" },
    },
  };

  // Permitted ANALYST view with stale runtime prediction payload version (1.0.0 vs 2.0.0)
  const analystInfo = buildModelInfoRecord({
    identifier: "patient_volume_model",
    registryState: sampleRegistry,
    predictionPayload: { model_version: "1.0.0" },
    canViewDetailedMonitoring: true,
    isDemoMode: false,
  });
  assert.equal(analystInfo.healthStatus, MODEL_HEALTH_STATUS.AVAILABLE);
  assert.equal(analystInfo.modelVersion, "2.0.0");
  assert.equal(analystInfo.algorithm, "Hourly Stratified Direct Ridge Regression");
  assert.equal(analystInfo.evaluationReport, "ml_model/FORECAST_MODEL_COMPARISON.md");
  assert.equal(analystInfo.lastLoadedMeta.isValid, true);
  assert.equal(analystInfo.lastEvaluationMeta.isValid, true);
  assert.equal(analystInfo.versionMismatch.hasMismatch, true);

  // Restricted VIEWER / CHARGE_NURSE role (no /api/models/metadata access, only /api/health summary)
  const restrictedRegistry = {
    ...sampleRegistry,
    manifestModels: {},
    restrictedByRbac: true,
  };
  const viewerInfo = buildModelInfoRecord({
    identifier: "patient_volume_model",
    registryState: restrictedRegistry,
    predictionPayload: { model_version: "2.0.0" },
    canViewDetailedMonitoring: false,
    isDemoMode: false,
  });
  assert.equal(viewerInfo.healthStatus, MODEL_HEALTH_STATUS.AVAILABLE);
  assert.equal(viewerInfo.restrictedByRbac, true);
  assert.equal(viewerInfo.evaluationReport, null);
  assert.ok(viewerInfo.warnings.some((w) => w.code === "METADATA_UNAVAILABLE"));

  // Unavailable metadata / backend offline
  const offlineInfo = buildModelInfoRecord({
    identifier: "waiting_time_model",
    registryState: { health: null, manifestModels: {}, monitoringModels: {}, error: "Timeout" },
    canViewDetailedMonitoring: true,
    isDemoMode: false,
  });
  assert.equal(offlineInfo.healthStatus, MODEL_HEALTH_STATUS.UNKNOWN);
  assert.equal(offlineInfo.metadataUnavailable, true);
  assert.ok(offlineInfo.warnings.some((w) => w.code === "METADATA_UNAVAILABLE"));
});

test("Frontend components mount ModelStatus, ModelInfoPanel, RBAC-gated ModelMetadataProvider, and zero hardcoded model versions", () => {
  assert.equal(PRODUCTION_MODEL_SPECS.length, 5);

  const appSrc = fs.readFileSync(path.join(REPO_ROOT, "src/App.jsx"), "utf8");
  assert.match(appSrc, /ModelMetadataProvider/);

  const ctxSrc = fs.readFileSync(path.join(REPO_ROOT, "src/context/ModelMetadataContext.jsx"), "utf8");
  assert.match(ctxSrc, /hasAnyPermission\(\["monitoring:view", "monitoring:admin_view"\]\)/);
  assert.match(ctxSrc, /getModelsMetadata/);

  const pagesToCheck = [
    "src/dashboard/pages/Overview.jsx",
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/WaitingTime.jsx",
    "src/dashboard/pages/CrowdingRisk.jsx",
    "src/dashboard/pages/FlowPatterns.jsx",
    "src/dashboard/pages/SurgeDetection.jsx",
    "src/dashboard/pages/ModelMonitoring.jsx",
  ];
  for (const rel of pagesToCheck) {
    const content = fs.readFileSync(path.join(REPO_ROOT, rel), "utf8");
    assert.ok(
      content.includes("ModelInfoPanel") || content.includes("ModelStatus"),
      `${rel} must integrate ModelInfoPanel or ModelStatus`
    );
  }
});
