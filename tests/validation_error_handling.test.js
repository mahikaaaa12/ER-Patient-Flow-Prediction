import test from "node:test";
import assert from "node:assert/strict";

import {
  buildApiError,
  classifyOperationalOutcome,
  createRequestId,
  isModelUnavailablePayload,
  isPartialPredictionPayload,
  parseApiErrorResponse,
  validateHospitalOperationalInput,
} from "../src/services/apiError.js";

test("parseApiErrorResponse parses structured FastAPI 422 payload without [object Object]", () => {
  const payload = {
    error_code: "NULL_FIELD_NOT_ALLOWED",
    field: "available_beds",
    message: "Field 'available_beds' cannot be null; omit the field to use defaults.",
    detail: "Field 'available_beds' cannot be null; omit the field to use defaults.",
    http_status: 422,
    request_id: "err-abc123",
    errors: [
      {
        error_code: "NULL_FIELD_NOT_ALLOWED",
        field: "available_beds",
        message: "Field 'available_beds' cannot be null; omit the field to use defaults.",
      },
    ],
  };

  const err = buildApiError(payload, 422, "Unprocessable Entity");
  assert.equal(err.status, 422);
  assert.equal(err.isValidationError, true);
  assert.equal(err.errorCode, "NULL_FIELD_NOT_ALLOWED");
  assert.equal(err.field, "available_beds");
  assert.equal(err.requestId, "err-abc123");
  assert.equal(err.errors.length, 1);
  assert.doesNotMatch(err.message, /\[object Object\]/);
});

test("parseApiErrorResponse formats legacy FastAPI detail arrays cleanly", () => {
  const legacyPayload = {
    detail: [
      { loc: ["body", "hour_of_day"], msg: "Input should be less than or equal to 23" },
      { loc: ["body", "month"], msg: "Input should be greater than or equal to 1" },
    ],
  };

  const parsed = parseApiErrorResponse(legacyPayload, 422, "Unprocessable Entity");
  assert.equal(parsed.isValidationError, true);
  assert.match(parsed.message, /hour_of_day: Input should be less than or equal to 23/);
  assert.match(parsed.message, /month: Input should be greater than or equal to 1/);
  assert.doesNotMatch(parsed.message, /\[object Object\]/);
});

test("validateHospitalOperationalInput accepts boundary values including explicit 0", () => {
  const result = validateHospitalOperationalInput({
    hour_of_day: 0,
    day_of_week: 6,
    month: 12,
    arrival_rate: 0,
    available_beds: 0,
    available_doctors: 0,
    available_nurses: 0,
    patients_waiting: 0,
    severity_level: 1,
    occupancy_percent: 100,
  });
  assert.equal(result.valid, true);
  assert.deepEqual(result.errors, {});
});

test("validateHospitalOperationalInput rejects invalid ranges and bed/occupancy contradictions", () => {
  const result = validateHospitalOperationalInput({
    hour_of_day: 25,
    day_of_week: 0,
    month: 13,
    arrival_rate: -3,
    available_beds: 4,
    available_doctors: 2,
    available_nurses: 4,
    patients_waiting: 5,
    severity_level: 6,
    occupancy_percent: 100,
  });
  assert.equal(result.valid, false);
  assert.ok(result.errors.hour_of_day);
  assert.ok(result.errors.month);
  assert.ok(result.errors.arrival_rate);
  assert.ok(result.errors.severity_level);
  assert.ok(result.errors.available_beds);
});

test("parseApiErrorResponse handles canonical {success: false, error} across all standard HTTP categories", () => {
  const cases = [
    { status: 400, code: "BAD_REQUEST", flag: "isValidationError", cat: "validation" },
    { status: 401, code: "UNAUTHORIZED", flag: "isAuthError", cat: "auth" },
    { status: 403, code: "FORBIDDEN", flag: "isPermissionError", cat: "permission" },
    { status: 404, code: "NOT_FOUND", flag: null, cat: "not_found" },
    { status: 409, code: "CONFLICT", flag: null, cat: "conflict" },
    { status: 422, code: "VALIDATION_ERROR", flag: "isValidationError", cat: "validation" },
    { status: 429, code: "RATE_LIMIT_EXCEEDED", flag: "isRateLimitError", cat: "rate_limit" },
    { status: 500, code: "INTERNAL_SERVER_ERROR", flag: "isInternalError", cat: "internal" },
    { status: 502, code: "BAD_GATEWAY", flag: "isInternalError", cat: "bad_gateway" },
    { status: 503, code: "SERVICE_UNAVAILABLE", flag: "isServiceUnavailable", cat: "unavailable" },
    { status: 504, code: "GATEWAY_TIMEOUT", flag: "isTimeout", cat: "timeout" },
  ];

  for (const tc of cases) {
    const payload = {
      success: false,
      error: {
        code: tc.code,
        message: `Simulated error for ${tc.status}`,
        details: [{ code: tc.code, field: "test_field", message: "Detailed sanitized note" }],
        request_id: `req-${tc.status}`,
        status: tc.status,
      },
    };
    const err = buildApiError(payload, tc.status, "", { retryAfterSeconds: tc.status === 429 ? 5 : null });
    assert.equal(err.status, tc.status);
    assert.equal(err.category, tc.cat);
    assert.equal(err.errorCode, tc.code);
    assert.equal(err.requestId, `req-${tc.status}`);
    if (tc.flag) {
      assert.equal(err[tc.flag], true);
    }
    if (tc.status === 429) {
      assert.equal(err.retryAfterSeconds, 5);
    }
  }
});

test("distinguishes model_unavailable, invalid_request, service_failure, and partial_prediction", () => {
  const unavailableForecast = {
    is_available: false,
    status: "unavailable",
    error_code: "MISSING_HISTORY",
  };
  assert.equal(isModelUnavailablePayload(unavailableForecast), true);
  assert.equal(classifyOperationalOutcome(unavailableForecast, null), "model_unavailable");

  const partialOverview = {
    engine_status: {
      waiting_time: "success",
      crowding_risk: "success",
      flow_pattern: "success",
      surge_detection: "failed",
      forecast: "timeout",
    },
  };
  assert.equal(isPartialPredictionPayload(partialOverview), true);
  assert.equal(classifyOperationalOutcome(partialOverview, null), "partial_prediction");

  const valErr = buildApiError({ success: false, error: { code: "VALIDATION_ERROR", message: "Bad", request_id: "r1" } }, 422);
  assert.equal(classifyOperationalOutcome(null, valErr), "invalid_request");

  const srvErr = buildApiError({ success: false, error: { code: "INTERNAL_SERVER_ERROR", message: "Down", request_id: "r2" } }, 500);
  assert.equal(classifyOperationalOutcome(null, srvErr), "service_failure");
});

test("createRequestId and erflowApi propagate X-Request-ID across backend and error handling", async () => {
  const { erflowApi } = await import("../src/services/api.js");
  const origFetch = globalThis.fetch;
  const seenHeaders = [];

  globalThis.fetch = async (url, init = {}) => {
    seenHeaders.push({ url, headers: init.headers || {} });
    if (String(url).endsWith("/api/ready")) {
      return {
        ok: true,
        status: 200,
        headers: { get: () => null },
        json: async () => ({ ready: true }),
      };
    }
    return {
      ok: false,
      status: 429,
      statusText: "Too Many Requests",
      headers: {
        get: (name) => {
          if (name === "X-Request-ID") return init.headers["X-Request-ID"];
          if (name === "Retry-After") return "3";
          return null;
        },
      },
      json: async () => ({
        success: false,
        error: {
          code: "INFERENCE_QUEUE_FULL",
          message: "Queue saturated",
          details: [],
          request_id: init.headers["X-Request-ID"],
          status: 429,
        },
      }),
    };
  };

  try {
    const rid = createRequestId("fe");
    assert.ok(rid.startsWith("fe-"));
    await assert.rejects(
      () => erflowApi.getWaitingTime({ available_beds: 10 }, { requestId: rid }),
      (err) => {
        assert.equal(err.status, 429);
        assert.equal(err.isRateLimitError, true);
        assert.equal(err.retryAfterSeconds, 3);
        assert.ok(seenHeaders.some((h) => h.headers["X-Request-ID"]));
        return true;
      }
    );
  } finally {
    globalThis.fetch = origFetch;
  }
});
