import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { parseOperationalReport } from "../src/dashboard/utils/reportParser.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..");

function readSrc(relPath) {
  return fs.readFileSync(path.join(REPO_ROOT, relPath), "utf8");
}

test("parseOperationalReport renders GENERAL_STATUS dynamically from backend structured report without hardcoded values", () => {
  const backendStructured = {
    operating_mode: "REAL",
    engine_status: {
      waiting_time: "available",
      crowding_risk: "available",
      flow_pattern: "available",
      surge_detection: "available",
      forecast: "insufficient_history",
    },
    report: {
      status: "partial",
      report_type: "operational_assessment",
      title: "Comprehensive Emergency Department Operational Report",
      generated_at: "2026-12-15T18:00:00Z",
      operational_mode: "REAL",
      executive_summary: "Expected waiting time is approximately 31 minutes. Crowding risk is MODERATE.",
      metrics: [
        { label: "Waiting Time", value: 31, unit: "mins", tone: "amber", icon: "Clock" },
        { label: "Crowding Risk", value: "MODERATE", unit: "(54/100)", tone: "amber", icon: "ShieldAlert" },
        { label: "Surge Status", value: "NORMAL", unit: "", tone: "green", icon: "Activity" },
      ],
      findings: ["**Capacity Observation**: Bed occupancy at 64% with 11 open beds."],
      recommendations: [
        {
          priority: "Moderate",
          urgency: "Routine",
          title: "Monitor Intake Flow",
          description: "Track incoming ambulance velocity over the next 3 hours.",
          why: "Maintains balanced triage timing.",
          role: "Charge Nurse",
        },
      ],
      data_sources: ["/api/dashboard/overview", "/api/orchestrator/analyze"],
      limitations: ["Patient Arrival Forecast unavailable (MISSING_HISTORY): 168h history required."],
    },
  };

  const report = parseOperationalReport({
    text: "### 1. Executive Summary\nExpected waiting time is approximately 31 minutes.",
    intent: "GENERAL_STATUS",
    confidence: 0.96,
    data: backendStructured,
    timestamp: "2026-12-15T18:00:00Z",
  });

  assert.equal(report.statusBadge.label, "PARTIAL REPORT");
  assert.equal(report.metrics.length, 3);
  const wtMetric = report.metrics.find((m) => m.label === "Waiting Time");
  assert.equal(wtMetric.value, 31);
  assert.ok(!JSON.stringify(report.metrics).includes('"42"'), "Must not contain hardcoded 42 mins fallback");
  assert.ok(!JSON.stringify(report.metrics).includes('"32"'), "Must not contain hardcoded 32 pts fallback");
  assert.ok(report.alertBanner && report.alertBanner.message.includes("MISSING_HISTORY"));
  assert.ok(report.limitations.note.includes("168h"));
});

test("parseOperationalReport distinguishes UNAUTHORIZED, FORBIDDEN, GATEWAY_TIMEOUT, and SERVICE_UNAVAILABLE", () => {
  const authRep = parseOperationalReport({
    text: "Session expired.",
    intent: "UNAUTHORIZED",
    data: { auth_required: true },
    isError: true,
  });
  assert.equal(authRep.statusBadge.label, "AUTH REQUIRED");
  assert.equal(authRep.metrics.length, 0);

  const rbacRep = parseOperationalReport({
    text: "Role lacks permission.",
    intent: "FORBIDDEN",
    data: { permission_denied: true },
  });
  assert.equal(rbacRep.statusBadge.label, "ACCESS DENIED");
  assert.equal(rbacRep.metrics.length, 0);

  const timeoutRep = parseOperationalReport({
    text: "Timed out.",
    intent: "GATEWAY_TIMEOUT",
    isError: true,
  });
  assert.equal(timeoutRep.statusBadge.label, "TIMED OUT");

  const backendUnavailable = parseOperationalReport({
    text: "Backend unreachable.",
    intent: "GENERAL_STATUS",
    data: { source_type: "service_unavailable", service_unavailable: true, error_code: "BACKEND_UNAVAILABLE" },
  });
  assert.equal(backendUnavailable.category, "SYSTEM STATUS");
  assert.equal(backendUnavailable.statusBadge.label, "UNAVAILABLE");
  assert.equal(backendUnavailable.metrics.length, 0);
});

test("AIAssistant removes hardcoded telemetry defaults and surfaces live service health checks", () => {
  const src = readSrc("src/dashboard/pages/AIAssistant.jsx");
  assert.ok(!src.includes("occupancy_percent ?? 78"), "Must not fallback occupancy to 78");
  assert.ok(!src.includes("patients_waiting ?? 24"), "Must not fallback waiting count to 24");
  assert.ok(!src.includes('crowding_level || "HIGH"'), "Must not fallback crowding risk to HIGH");
  assert.match(src, /useModelMetadata/);
  assert.match(src, /Chatbot Service:/);
  assert.match(src, /ML Backend:/);
  assert.match(src, /Generate a complete report on the current emergency department situation/);
});
