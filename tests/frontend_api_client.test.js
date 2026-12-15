import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  erflowApi,
  resetApiClientState,
  setActiveFacilityHeader,
  setAuthExpiredHandler,
  setInMemoryCsrfToken,
} from "../src/services/api.js";
import { isAbortError } from "../src/services/apiError.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function makeJsonResponse(payload, { ok = true, status = 200, statusText = "OK", headers = {} } = {}) {
  return {
    ok,
    status,
    statusText,
    headers: {
      get: (name) => {
        const match = Object.keys(headers).find((k) => k.toLowerCase() === String(name).toLowerCase());
        return match ? headers[match] : null;
      },
    },
    json: async () => payload,
  };
}

test("erflowApi executes GET/POST/PUT/PATCH/DELETE across backend and chatbot with standard headers", async () => {
  resetApiClientState();
  const origFetch = globalThis.fetch;
  const recorded = [];

  globalThis.fetch = async (url, init = {}) => {
    recorded.push({ url: String(url), method: init.method || "GET", init });
    if (String(url).endsWith("/api/ready")) {
      return makeJsonResponse({ ready: true });
    }
    return makeJsonResponse({ ok: true, echo: url }, { headers: { "X-Request-ID": init.headers?.["X-Request-ID"] } });
  };

  try {
    setInMemoryCsrfToken("csrf-test-123");
    setActiveFacilityHeader("fac-main");

    await erflowApi.get("/api/test-get", { params: { page: 2, active: true }, maxRetries: 0 });
    await erflowApi.post("/api/test-post", { count: 4 }, { maxRetries: 0 });
    await erflowApi.put("/api/test-put", { ids: ["a"] }, { maxRetries: 0 });
    await erflowApi.patch("/api/test-patch", { status: "OK" }, { maxRetries: 0 });
    await erflowApi.delete("/api/test-del", { maxRetries: 0 });
    await erflowApi.sendChatMessage("Status check", "sess-1", { mode: "real" });

    // Exclude /api/ready probe call from method assertions
    const appCalls = recorded.filter((c) => !c.url.endsWith("/api/ready"));
    assert.equal(appCalls.length, 6);
    assert.match(appCalls[0].url, /\/api\/test-get\?page=2&active=true$/);
    assert.equal(appCalls[0].init.headers["X-CSRF-Token"], undefined); // GET must not inject CSRF

    for (const mut of appCalls.slice(1, 5)) {
      assert.equal(mut.init.credentials, "include");
      assert.equal(mut.init.headers["Content-Type"], "application/json");
      assert.equal(mut.init.headers["X-CSRF-Token"], "csrf-test-123");
      assert.equal(mut.init.headers["X-Facility-ID"], "fac-main");
      assert.ok(mut.init.headers["X-Request-ID"]?.startsWith("fe-"));
    }

    const chatCall = appCalls[5];
    assert.match(chatCall.url, /\/api\/chat$/);
    assert.equal(chatCall.method, "POST");
    assert.equal(chatCall.init.credentials, "include");
    assert.equal(chatCall.init.headers["X-CSRF-Token"], "csrf-test-123");
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("erflowApi normalizes 403, 422, 429, 500, 502, 503, 504 HTTP errors without retrying deterministic failures", async () => {
  const origFetch = globalThis.fetch;
  const statuses = [
    { status: 403, code: "FORBIDDEN", flag: "isPermissionError", expectedCalls: 1 },
    { status: 422, code: "VALIDATION_ERROR", flag: "isValidationError", expectedCalls: 1 },
    { status: 429, code: "RATE_LIMIT_EXCEEDED", flag: "isRateLimitError", expectedCalls: 1 },
    { status: 500, code: "INTERNAL_SERVER_ERROR", flag: "isInternalError", expectedCalls: 1 },
    { status: 502, code: "BAD_GATEWAY", flag: "isInternalError", expectedCalls: 2 },
    { status: 503, code: "SERVICE_UNAVAILABLE", flag: "isServiceUnavailable", expectedCalls: 2 },
    { status: 504, code: "GATEWAY_TIMEOUT", flag: "isTimeout", expectedCalls: 2 },
  ];

  try {
    for (const tc of statuses) {
      resetApiClientState();
      let calls = 0;
      globalThis.fetch = async (url) => {
        if (String(url).endsWith("/api/ready")) {
          return makeJsonResponse({ ready: true });
        }
        calls += 1;
        return makeJsonResponse(
          {
            success: false,
            error: { code: tc.code, message: `Error ${tc.status}`, request_id: `req-${tc.status}`, details: [] },
          },
          {
            ok: false,
            status: tc.status,
            statusText: tc.code,
            headers: tc.status === 429 ? { "Retry-After": "4" } : {},
          }
        );
      };

      await assert.rejects(
        () => erflowApi.get("/api/test-err", { maxRetries: tc.expectedCalls - 1, dedupe: false }),
        (err) => {
          assert.equal(err.status, tc.status);
          assert.equal(err.errorCode, tc.code);
          assert.equal(err[tc.flag], true);
          assert.equal(err.isNetworkError, false);
          return true;
        }
      );
      assert.equal(calls, tc.expectedCalls);
    }
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("erflowApi distinguishes network failures from HTTP errors and respects timeouts", async () => {
  resetApiClientState();
  const origFetch = globalThis.fetch;

  // Network disconnect (Safari/Chrome/Node TypeError)
  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/api/ready")) {
      return makeJsonResponse({ ready: true });
    }
    throw new TypeError("Load failed");
  };

  try {
    await assert.rejects(
      () => erflowApi.post("/api/predict/waiting-time", { arrival_rate: 12 }, { maxRetries: 0 }),
      (err) => {
        assert.equal(err.status, 503);
        assert.equal(err.isNetworkError, true);
        assert.equal(err.isServiceUnavailable, true);
        assert.equal(err.errorCode, "SERVICE_UNAVAILABLE");
        return true;
      }
    );

    // Timeout enforcement
    globalThis.fetch = async (url, init = {}) => {
      if (String(url).endsWith("/api/ready")) {
        return makeJsonResponse({ ready: true });
      }
      return new Promise((_, reject) => {
        init.signal?.addEventListener("abort", () => {
          const abortErr = new Error("Aborted");
          abortErr.name = "AbortError";
          reject(abortErr);
        });
      });
    };

    await assert.rejects(
      () => erflowApi.sendChatMessage("slow question", null, {}, { timeoutMs: 35 }),
      (err) => {
        assert.equal(err.status, 504);
        assert.equal(err.isTimeout, true);
        assert.equal(err.errorCode, "GATEWAY_TIMEOUT");
        return true;
      }
    );
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("erflowApi handles malformed 200 OK JSON responses cleanly without blind retries", async () => {
  resetApiClientState();
  const origFetch = globalThis.fetch;
  let calls = 0;

  globalThis.fetch = async (url) => {
    if (String(url).endsWith("/api/ready")) {
      return makeJsonResponse({ ready: true });
    }
    calls += 1;
    return {
      ok: true,
      status: 200,
      statusText: "OK",
      headers: { get: () => "req-malformed-1" },
      json: async () => {
        throw new SyntaxError("Unexpected token < in JSON");
      },
    };
  };

  try {
    await assert.rejects(
      () => erflowApi.get("/api/monitoring", { maxRetries: 2, dedupe: false }),
      (err) => {
        assert.equal(err.status, 502);
        assert.equal(err.errorCode, "MALFORMED_RESPONSE");
        assert.equal(err.isMalformedResponse, true);
        assert.equal(err.requestId, "req-malformed-1");
        return true;
      }
    );
    assert.equal(calls, 1, "Malformed JSON response must fail immediately without retrying");
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("erflowApi refreshes cookie once on 401 and invokes authExpiredHandler if refresh fails", async () => {
  resetApiClientState();
  const origFetch = globalThis.fetch;
  let chatAttempts = 0;
  let refreshAttempts = 0;
  let authExpiredFired = 0;

  setAuthExpiredHandler(() => {
    authExpiredFired += 1;
  });

  try {
    // 1. Successful refresh and replay
    globalThis.fetch = async (url, init = {}) => {
      if (String(url).endsWith("/api/auth/refresh")) {
        refreshAttempts += 1;
        return makeJsonResponse({ ok: true, csrf_token: "fresh-csrf-token" });
      }
      if (String(url).endsWith("/api/chat")) {
        chatAttempts += 1;
        if (chatAttempts === 1) {
          return makeJsonResponse(
            { success: false, error: { code: "UNAUTHORIZED", message: "Expired cookie" } },
            { ok: false, status: 401, statusText: "Unauthorized" }
          );
        }
        assert.equal(init.headers["X-CSRF-Token"], "fresh-csrf-token");
        return makeJsonResponse({ response: "Recovered reply", intent: "GREETING" });
      }
      return makeJsonResponse({ ready: true });
    };

    const recovered = await erflowApi.sendChatMessage("hello", null, {});
    assert.equal(recovered.response, "Recovered reply");
    assert.equal(refreshAttempts, 1);
    assert.equal(chatAttempts, 2);
    assert.equal(authExpiredFired, 0);

    // 2. Rejected refresh triggers authExpiredHandler and rejects with 401
    globalThis.fetch = async (url) => {
      if (String(url).endsWith("/api/auth/refresh")) {
        return makeJsonResponse({ detail: "Refresh expired" }, { ok: false, status: 401, statusText: "Unauthorized" });
      }
      return makeJsonResponse(
        { success: false, error: { code: "UNAUTHORIZED", message: "Session expired" } },
        { ok: false, status: 401, statusText: "Unauthorized" }
      );
    };

    await assert.rejects(
      () => erflowApi.getFacilities({ skipReadinessProbe: true }),
      (err) => {
        assert.equal(err.status, 401);
        assert.equal(err.isAuthError, true);
        return true;
      }
    );
    assert.equal(authExpiredFired, 1);
  } finally {
    setAuthExpiredHandler(null);
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("erflowApi deduplicates concurrent GETs and isolates caller cancellation across subscribers", async () => {
  resetApiClientState();
  const origFetch = globalThis.fetch;
  let healthCalls = 0;

  globalThis.fetch = async (url, init = {}) => {
    if (String(url).endsWith("/api/health")) {
      healthCalls += 1;
      return new Promise((resolve, reject) => {
        const t = setTimeout(() => resolve(makeJsonResponse({ status: "healthy", artifacts_loaded: true })), 30);
        init.signal?.addEventListener("abort", () => {
          clearTimeout(t);
          const err = new Error("Aborted");
          err.name = "AbortError";
          reject(err);
        });
      });
    }
    return makeJsonResponse({ ready: true });
  };

  try {
    const c1 = new AbortController();
    const c2 = new AbortController();

    const p1 = erflowApi.checkHealth({ signal: c1.signal });
    const p2 = erflowApi.checkHealth({ signal: c2.signal });

    // Cancel first subscriber; second subscriber must still receive the shared response cleanly
    c1.abort();

    await assert.rejects(() => p1, (err) => isAbortError(err) === true);
    const res2 = await p2;
    assert.equal(res2.status, "healthy");
    assert.equal(healthCalls, 1, "Concurrent checkHealth calls must coalesce into one HTTP GET");
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});

test("Frontend dashboard modules enforce AbortController cancellation and REAL/DEMO mode guards", () => {
  const modules = [
    "src/context/ModelMetadataContext.jsx",
    "src/dashboard/pages/ModelMonitoring.jsx",
    "src/dashboard/pages/AccessGovernance.jsx",
    "src/dashboard/pages/AIAssistant.jsx",
    "src/dashboard/pages/EDCommandOrchestrator.jsx",
    "src/dashboard/pages/PatientForecast.jsx",
    "src/dashboard/pages/ScenarioSimulator.jsx",
  ];

  for (const rel of modules) {
    const content = fs.readFileSync(path.join(ROOT, rel), "utf8");
    assert.match(content, /AbortController/, `${rel} must cancel in-flight requests with AbortController`);
    assert.doesNotMatch(content, /\bfetch\s*\(/, `${rel} must route API requests exclusively through erflowApi`);
  }

  for (const consumerRel of ["src/dashboard/Header.jsx", "src/dashboard/components/ModelStatusCard.jsx"]) {
    const content = fs.readFileSync(path.join(ROOT, consumerRel), "utf8");
    assert.match(content, /useModelMetadata/, `${consumerRel} must consume shared ModelMetadataContext`);
    assert.doesNotMatch(content, /\bfetch\s*\(/, `${consumerRel} must not call fetch() directly`);
  }

  const aiAssistantSrc = fs.readFileSync(path.join(ROOT, "src/dashboard/pages/AIAssistant.jsx"), "utf8");
  assert.match(aiAssistantSrc, /useMode/, "AIAssistant must isolate REAL vs DEMO requests on mode toggle");
  assert.match(aiAssistantSrc, /activeModeRef/, "AIAssistant must discard stale responses after mode switch");
});

test("Environment, Nginx reverse proxy, and chatbot health path routing are aligned", async () => {
  const localEnv = fs.readFileSync(path.join(ROOT, ".env"), "utf8");
  assert.match(localEnv, /VITE_API_BASE_URL=http:\/\/localhost:8000/);
  assert.match(localEnv, /VITE_CHATBOT_API_URL=http:\/\/localhost:8001/);

  const prodEnv = fs.readFileSync(path.join(ROOT, ".env.production"), "utf8");
  assert.match(prodEnv, /VITE_API_BASE_URL=https:\/\/erflow-backend\.onrender\.com/);
  assert.match(prodEnv, /VITE_CHATBOT_API_URL=https:\/\/erflow-chatbot\.onrender\.com/);

  const nginxConf = fs.readFileSync(path.join(ROOT, "nginx.conf"), "utf8");
  assert.match(nginxConf, /location = \/api\/chatbot\/health/);
  assert.match(nginxConf, /proxy_set_header Cookie \$http_cookie;/);
  assert.match(nginxConf, /proxy_pass_header Set-Cookie;/);
  assert.match(nginxConf, /http:\/\/chatbot:8001/);
  assert.match(nginxConf, /http:\/\/ml-backend:8000/);

  resetApiClientState();
  const origFetch = globalThis.fetch;
  let capturedHealthUrl = null;
  globalThis.fetch = async (url) => {
    capturedHealthUrl = String(url);
    return makeJsonResponse({ status: "healthy" });
  };
  try {
    const res = await erflowApi.checkChatbotHealth();
    assert.equal(res.status, "healthy");
    assert.ok(
      capturedHealthUrl.endsWith("/api/health") || capturedHealthUrl.endsWith("/api/chatbot/health"),
      `Unexpected chatbot health URL: ${capturedHealthUrl}`
    );
  } finally {
    globalThis.fetch = origFetch;
    resetApiClientState();
  }
});
