/**
 * ERFlow Centralized API Client Service
 * Single authoritative HTTP communication layer connecting the React frontend
 * to the FastAPI ML Inference Backend and the FastAPI Chatbot Microservice.
 */

import { APP_CONFIG } from "../config/appConfig.js";
import { buildApiError, createRequestId } from "./apiError.js";

const SERVICE_BASE_URLS = {
  backend: APP_CONFIG.apiBaseUrl,
  chatbot: APP_CONFIG.chatbotApiUrl,
};

const RETRYABLE_STATUS_CODES = new Set([502, 503, 504, 530]);
const STATE_CHANGING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

let isBackendVerifiedReady = false;
let inMemoryCsrfToken = null;
let inMemoryFacilityId = null;
let refreshInFlightPromise = null;
let authExpiredListener = null;
const inFlightGetRequests = new Map();

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export function setInMemoryCsrfToken(token) {
  inMemoryCsrfToken = token || null;
}

export function setActiveFacilityHeader(facilityId) {
  inMemoryFacilityId = facilityId || null;
}

export function getInMemoryCsrfToken() {
  if (inMemoryCsrfToken) return inMemoryCsrfToken;
  if (typeof document !== "undefined" && document.cookie) {
    const match = document.cookie
      .split(";")
      .map((part) => part.trim())
      .find((part) => part.startsWith("erflow_csrf_token="));
    if (match) {
      return decodeURIComponent(match.split("=").slice(1).join("="));
    }
  }
  return null;
}

export function setAuthExpiredHandler(handler) {
  authExpiredListener = typeof handler === "function" ? handler : null;
}

export function resetApiClientState() {
  isBackendVerifiedReady = false;
  inMemoryCsrfToken = null;
  inMemoryFacilityId = null;
  refreshInFlightPromise = null;
  inFlightGetRequests.clear();
}

function readHeaderSafe(res, name) {
  try {
    return res?.headers?.get?.(name) || null;
  } catch {
    return null;
  }
}

function parseRetryAfter(res) {
  const raw = readHeaderSafe(res, "Retry-After");
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function createAbortError(message = "Request aborted by caller", requestId = null) {
  const abortErr = new Error(message);
  abortErr.name = "AbortError";
  abortErr.isAborted = true;
  if (requestId) abortErr.requestId = requestId;
  return abortErr;
}

function resolveServiceBaseUrl(service = "backend") {
  if (Object.prototype.hasOwnProperty.call(SERVICE_BASE_URLS, service)) {
    return SERVICE_BASE_URLS[service] ?? "";
  }
  return SERVICE_BASE_URLS.backend ?? "";
}

function appendQueryParams(endpoint, params) {
  if (!params || typeof params !== "object") return endpoint;
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, val]) => {
    if (val !== undefined && val !== null && val !== "") {
      search.set(key, String(val));
    }
  });
  const qs = search.toString();
  if (!qs) return endpoint;
  return endpoint.includes("?") ? `${endpoint}&${qs}` : `${endpoint}?${qs}`;
}

async function parseJsonSafe(res, fallbackRequestId) {
  if (res.status === 204) return null;
  if (typeof res.json === "function") {
    try {
      return await res.json();
    } catch {
      throw buildApiError(
        {
          success: false,
          error: {
            code: "MALFORMED_RESPONSE",
            message: "Received a malformed or unreadable response from the server.",
            request_id: fallbackRequestId,
            status: 502,
            details: [],
          },
        },
        502,
        "Bad Gateway",
        { requestId: fallbackRequestId, isMalformedResponse: true }
      );
    }
  }
  return null;
}

async function attemptCookieRefresh(requestId = null) {
  if (!refreshInFlightPromise) {
    const csrf = getInMemoryCsrfToken();
    const reqId = requestId || createRequestId("fe");
    const headers = {
      "Content-Type": "application/json",
      "X-Request-ID": reqId,
    };
    if (csrf) headers["X-CSRF-Token"] = csrf;
    if (inMemoryFacilityId) headers["X-Facility-ID"] = inMemoryFacilityId;

    const refreshController = new AbortController();
    const refreshTimer = setTimeout(() => refreshController.abort(), 10000);

    refreshInFlightPromise = fetch(`${resolveServiceBaseUrl("backend")}/api/auth/refresh`, {
      method: "POST",
      credentials: "include",
      headers,
      signal: refreshController.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          throw buildApiError(null, res.status, res.statusText || "Refresh rejected", {
            requestId: readHeaderSafe(res, "X-Request-ID") || reqId,
          });
        }
        const data = await parseJsonSafe(res, reqId);
        if (data?.csrf_token) {
          setInMemoryCsrfToken(data.csrf_token);
        }
        return data;
      })
      .finally(() => {
        clearTimeout(refreshTimer);
        refreshInFlightPromise = null;
      });
  }
  return refreshInFlightPromise;
}

/**
 * Lightweight readiness probe checking /api/ready endpoint with exponential backoff.
 */
async function checkReadiness(maxProbeRetries = 2, callerSignal = null) {
  const url = `${resolveServiceBaseUrl("backend")}/api/ready`;
  let attempt = 0;

  while (attempt <= maxProbeRetries) {
    if (callerSignal?.aborted) {
      throw createAbortError();
    }
    try {
      const controller = new AbortController();
      const onAbort = () => controller.abort();
      if (callerSignal) callerSignal.addEventListener("abort", onAbort, { once: true });
      const timer = setTimeout(() => controller.abort(), 4000);
      const res = await fetch(url, { signal: controller.signal, credentials: "include" });
      clearTimeout(timer);
      if (callerSignal) callerSignal.removeEventListener("abort", onAbort);

      if (res.ok) {
        const data = await parseJsonSafe(res, null);
        if (data?.ready) {
          isBackendVerifiedReady = true;
          return data;
        }
      }
    } catch (err) {
      if (callerSignal?.aborted || err?.name === "AbortError") {
        if (callerSignal?.aborted) throw createAbortError();
      }
    }
    attempt++;
    if (attempt <= maxProbeRetries) {
      await delay(1000 * Math.pow(1.5, attempt));
    }
  }
  return { ready: false, status: "initializing" };
}

/**
 * Core transport executing a single HTTP call with timeout, caller cancellation,
 * auth refresh, retries, and standardized error normalization.
 */
async function executeRequest(service, fullEndpoint, options = {}, maxRetries = 2, timeoutMs = 25000) {
  const baseUrl = resolveServiceBaseUrl(service);
  const url = `${baseUrl}${fullEndpoint}`;
  const callerSignal = options.signal || null;
  const requestId = options.requestId || createRequestId("fe");
  const methodUpper = String(options.method || "GET").toUpperCase();
  const skipReadinessProbe = Boolean(options.skipReadinessProbe);
  let attempt = 0;

  if (callerSignal?.aborted) {
    throw createAbortError("Request aborted by caller", requestId);
  }

  // Probe main ML backend readiness before first inference call when cold-starting
  if (
    service === "backend" &&
    !skipReadinessProbe &&
    !isBackendVerifiedReady &&
    !fullEndpoint.startsWith("/api/ready") &&
    !fullEndpoint.startsWith("/api/health") &&
    !fullEndpoint.startsWith("/api/auth/")
  ) {
    const probe = await checkReadiness(1, callerSignal);
    if (callerSignal?.aborted) {
      throw createAbortError("Request aborted by caller", requestId);
    }
    if (probe.ready) {
      isBackendVerifiedReady = true;
    }
  }

  while (attempt <= maxRetries) {
    const controller = new AbortController();
    let timedOut = false;
    const timeoutId = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);

    const onCallerAbort = () => controller.abort();
    if (callerSignal) {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }

    const csrfToken = STATE_CHANGING_METHODS.has(methodUpper) ? getInMemoryCsrfToken() : null;
    const rawBody = options.body;
    const serializedBody =
      rawBody === undefined || rawBody === null
        ? undefined
        : typeof rawBody === "string" || (typeof FormData !== "undefined" && rawBody instanceof FormData)
          ? rawBody
          : JSON.stringify(rawBody);

    const isFormData = typeof FormData !== "undefined" && serializedBody instanceof FormData;
    const config = {
      method: methodUpper,
      credentials: "include",
      headers: {
        ...(isFormData ? {} : { "Content-Type": "application/json" }),
        "X-Request-ID": requestId,
        ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
        ...(inMemoryFacilityId ? { "X-Facility-ID": inMemoryFacilityId } : {}),
        ...options.headers,
      },
      ...(serializedBody !== undefined ? { body: serializedBody } : {}),
      signal: controller.signal,
    };

    try {
      const res = await fetch(url, config);
      clearTimeout(timeoutId);
      if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);

      if (res.ok) {
        if (service === "backend") {
          isBackendVerifiedReady = true;
        }
        const responseRequestId = readHeaderSafe(res, "X-Request-ID") || requestId;
        return await parseJsonSafe(res, responseRequestId);
      }

      if (
        res.status === 401 &&
        !fullEndpoint.startsWith("/api/auth/") &&
        !options._retriedAfterRefresh
      ) {
        try {
          await attemptCookieRefresh(requestId);
          return await executeRequest(
            service,
            fullEndpoint,
            { ...options, requestId, _retriedAfterRefresh: true },
            maxRetries,
            timeoutMs
          );
        } catch {
          setInMemoryCsrfToken(null);
          if (authExpiredListener) authExpiredListener();
        }
      }

      let errJson = null;
      if (typeof res.json === "function") {
        try {
          errJson = await res.json();
        } catch {
          // Non-JSON error body; buildApiError falls back cleanly to HTTP status
        }
      }

      const responseRequestId = readHeaderSafe(res, "X-Request-ID") || requestId;
      const retryAfterSeconds = parseRetryAfter(res);
      const error = buildApiError(errJson, res.status, res.statusText, {
        requestId: responseRequestId,
        retryAfterSeconds,
      });
      error.endpoint = url;

      if (!RETRYABLE_STATUS_CODES.has(res.status) || attempt >= maxRetries) {
        throw error;
      }

      console.warn(
        `[ERFlow API] Retrying ${methodUpper} ${fullEndpoint} (attempt ${attempt + 1}/${maxRetries}, request_id=${responseRequestId}): ${error.message}`
      );
    } catch (error) {
      clearTimeout(timeoutId);
      if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);

      if (callerSignal?.aborted || (error?.name === "AbortError" && !timedOut)) {
        throw createAbortError("Request cancelled due to newer update or mode switch", requestId);
      }

      // Deterministic HTTP errors and malformed JSON responses throw immediately without retry
      if (error?.isMalformedResponse || (error?.status && !RETRYABLE_STATUS_CODES.has(error.status))) {
        error.endpoint = error.endpoint || url;
        throw error;
      }

      const isTimeoutAbort = error?.name === "AbortError" && timedOut;
      const isNetworkErr = error?.name === "TypeError";
      const isAuthEndpoint = fullEndpoint.startsWith("/api/auth/");
      const isPredictionEndpoint =
        fullEndpoint.startsWith("/api/predict/") ||
        fullEndpoint.startsWith("/api/patterns/") ||
        fullEndpoint.startsWith("/api/surge/") ||
        fullEndpoint.startsWith("/api/forecast/") ||
        fullEndpoint.startsWith("/api/dashboard/") ||
        fullEndpoint.startsWith("/api/orchestrator/") ||
        fullEndpoint.startsWith("/api/models/");

      if (attempt >= maxRetries) {
        if (isTimeoutAbort) {
          const sec = Math.round(timeoutMs / 1000);
          const timeoutMsg =
            service === "chatbot"
              ? "Assistant request is taking longer than expected."
              : isAuthEndpoint
                ? "Authentication request timed out. Please try again."
                : isPredictionEndpoint
                  ? "Prediction request is taking longer than expected."
                  : "Backend API request is taking longer than expected.";
          const err = buildApiError(
            {
              success: false,
              error: {
                code: "GATEWAY_TIMEOUT",
                message: timeoutMsg,
                request_id: requestId,
                status: 504,
                details: [],
              },
            },
            504,
            "Gateway Timeout",
            { requestId, isTimeout: true }
          );
          err.endpoint = url;
          err.technicalMessage = `Request timed out after ${sec}s.`;
          throw err;
        }

        if (isNetworkErr) {
          const unavailableMsg =
            service === "chatbot"
              ? "ERFlow assistant service is temporarily unavailable."
              : isAuthEndpoint
                ? "Authentication service is currently unreachable. Please verify the ERFlow backend API is running and accessible."
                : isPredictionEndpoint
                  ? "Prediction services temporarily unavailable."
                  : "ERFlow backend API service is temporarily unavailable.";
          const err = buildApiError(
            {
              success: false,
              error: {
                code: isAuthEndpoint ? "AUTH_SERVICE_UNREACHABLE" : "SERVICE_UNAVAILABLE",
                message: unavailableMsg,
                request_id: requestId,
                status: 503,
                details: [],
              },
            },
            503,
            "Service Unavailable",
            { requestId, isNetworkError: true }
          );
          err.isNetworkError = true;
          err.endpoint = url;
          err.technicalMessage = `Unable to connect to ERFlow ${service} service.`;
          throw err;
        }

        error.endpoint = error.endpoint || url;
        error.requestId = error.requestId || requestId;
        throw error;
      }

      console.warn(
        `[ERFlow API] Transient error at ${fullEndpoint} (attempt ${attempt + 1}/${maxRetries}, request_id=${requestId}):`,
        error?.message
      );
    }

    attempt++;
    const backoffMs = 600 * Math.pow(1.8, attempt) + Math.random() * 300;
    await delay(backoffMs);
  }
}

/**
 * Request entry point with optional in-flight GET deduplication across concurrent subscribers.
 */
async function requestService(service, endpoint, options = {}) {
  const methodUpper = String(options.method || "GET").toUpperCase();
  const fullEndpoint = appendQueryParams(endpoint, options.params);
  const timeoutMs = options.timeoutMs ?? 25000;
  const maxRetries = options.maxRetries ?? (STATE_CHANGING_METHODS.has(methodUpper) ? 0 : 2);
  const shouldDedupe = methodUpper === "GET" && options.dedupe !== false;

  if (!shouldDedupe) {
    return executeRequest(service, fullEndpoint, options, maxRetries, timeoutMs);
  }

  const callerSignal = options.signal || null;
  const dedupeKey = `${service}:${methodUpper}:${fullEndpoint}`;
  let entry = inFlightGetRequests.get(dedupeKey);

  if (!entry) {
    const sharedController = new AbortController();
    const sharedOpts = {
      ...options,
      signal: sharedController.signal,
    };
    const promise = executeRequest(service, fullEndpoint, sharedOpts, maxRetries, timeoutMs).finally(() => {
      if (inFlightGetRequests.get(dedupeKey) === entry) {
        inFlightGetRequests.delete(dedupeKey);
      }
    });
    entry = { promise, controller: sharedController, activeWaiters: 0 };
    inFlightGetRequests.set(dedupeKey, entry);
  }

  if (callerSignal?.aborted) {
    throw createAbortError("Request aborted by caller", options.requestId || null);
  }

  entry.activeWaiters += 1;
  return new Promise((resolve, reject) => {
    let settled = false;
    const onCallerAbort = () => {
      if (settled) return;
      settled = true;
      entry.activeWaiters = Math.max(0, entry.activeWaiters - 1);
      if (entry.activeWaiters === 0) {
        entry.controller.abort();
      }
      reject(createAbortError("Request cancelled by caller", options.requestId || null));
    };

    if (callerSignal) {
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }

    entry.promise.then(
      (data) => {
        if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);
        if (!settled) {
          settled = true;
          entry.activeWaiters = Math.max(0, entry.activeWaiters - 1);
          resolve(data);
        }
      },
      (err) => {
        if (callerSignal) callerSignal.removeEventListener("abort", onCallerAbort);
        if (!settled) {
          settled = true;
          entry.activeWaiters = Math.max(0, entry.activeWaiters - 1);
          reject(err);
        }
      }
    );
  });
}

function buildOpts(requestOptions = {}, overrides = {}) {
  return {
    ...(requestOptions?.signal ? { signal: requestOptions.signal } : {}),
    ...(requestOptions?.requestId ? { requestId: requestOptions.requestId } : {}),
    ...(requestOptions?.timeoutMs ? { timeoutMs: requestOptions.timeoutMs } : {}),
    ...(requestOptions?.headers ? { headers: requestOptions.headers } : {}),
    ...overrides,
  };
}

export const erflowApi = {
  /**
   * Reusable HTTP verbs for adding new endpoints consistently.
   */
  request(endpoint, options = {}) {
    const service = options.service || "backend";
    return requestService(service, endpoint, options);
  },

  get(endpoint, options = {}) {
    return requestService(options.service || "backend", endpoint, { ...options, method: "GET" });
  },

  post(endpoint, body, options = {}) {
    return requestService(options.service || "backend", endpoint, { ...options, method: "POST", body });
  },

  put(endpoint, body, options = {}) {
    return requestService(options.service || "backend", endpoint, { ...options, method: "PUT", body });
  },

  patch(endpoint, body, options = {}) {
    return requestService(options.service || "backend", endpoint, { ...options, method: "PATCH", body });
  },

  delete(endpoint, options = {}) {
    return requestService(options.service || "backend", endpoint, { ...options, method: "DELETE" });
  },

  /**
   * Authentication & Session Management APIs
   */
  async getAuthConfig(requestOptions = {}) {
    return this.get("/api/auth/config", buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 8000 }));
  },

  async login(email, password, requestOptions = {}) {
    const data = await this.post(
      "/api/auth/login",
      { email, password },
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 15000 })
    );
    if (data?.csrf_token) setInMemoryCsrfToken(data.csrf_token);
    return data;
  },

  async register(fullName, email, password, onboardingOrOpts = {}, maybeOpts = {}) {
    const isOnboardingObj =
      onboardingOrOpts &&
      typeof onboardingOrOpts === "object" &&
      ("hospital_name" in onboardingOrOpts ||
        "hospital_id" in onboardingOrOpts ||
        "designation" in onboardingOrOpts ||
        "requested_role" in onboardingOrOpts);
    const onboarding = isOnboardingObj ? onboardingOrOpts : {};
    const requestOptions = isOnboardingObj ? maybeOpts : onboardingOrOpts || {};

    const body = {
      full_name: fullName,
      email,
      password,
    };
    if (onboarding.hospital_name) body.hospital_name = onboarding.hospital_name;
    if (onboarding.hospital_id) body.hospital_id = onboarding.hospital_id;
    if (onboarding.designation) body.designation = onboarding.designation;
    if (onboarding.requested_role) body.requested_role = onboarding.requested_role;

    const data = await this.post(
      "/api/auth/register",
      body,
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 15000 })
    );
    if (data?.authenticated && data?.csrf_token) {
      setInMemoryCsrfToken(data.csrf_token);
    }
    return data;
  },

  async getCurrentUser(requestOptions = {}) {
    const data = await this.get(
      "/api/auth/me",
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
    if (data?.csrf_token) setInMemoryCsrfToken(data.csrf_token);
    return data;
  },

  async refreshSession() {
    return attemptCookieRefresh();
  },

  async logout(requestOptions = {}) {
    try {
      return await this.post(
        "/api/auth/logout",
        undefined,
        buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 8000 })
      );
    } finally {
      setInMemoryCsrfToken(null);
      setActiveFacilityHeader(null);
    }
  },

  /**
   * RBAC Facilities, Administration, and Audit APIs
   */
  async getFacilities(requestOptions = {}) {
    return this.get("/api/facilities", buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 10000 }));
  },

  async createFacility(payload, requestOptions = {}) {
    return this.post("/api/facilities", payload, buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 }));
  },

  async updateFacilityConfig(facilityId, payload, requestOptions = {}) {
    return this.patch(
      `/api/facilities/${encodeURIComponent(facilityId)}/config`,
      payload,
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async acknowledgeSurgeAlert(payload, requestOptions = {}) {
    return this.post(
      "/api/surge/acknowledge",
      payload || {},
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminListUsers(filtersOrOptions = {}, maybeOptions = {}) {
    const hasFilterKeys =
      filtersOrOptions &&
      typeof filtersOrOptions === "object" &&
      ("search" in filtersOrOptions ||
        "role" in filtersOrOptions ||
        "assigned_role" in filtersOrOptions ||
        "requested_role" in filtersOrOptions ||
        "account_status" in filtersOrOptions ||
        "facility_id" in filtersOrOptions);
    const filters = hasFilterKeys ? filtersOrOptions : {};
    const requestOptions = hasFilterKeys ? maybeOptions : filtersOrOptions || {};
    const params = {};
    if (filters.search) params.search = filters.search;
    if (filters.role && filters.role !== "ALL") params.role = filters.role;
    if (filters.assigned_role && filters.assigned_role !== "ALL") params.assigned_role = filters.assigned_role;
    if (filters.requested_role && filters.requested_role !== "ALL") params.requested_role = filters.requested_role;
    if (filters.account_status && filters.account_status !== "ALL") params.account_status = filters.account_status;
    if (filters.facility_id && filters.facility_id !== "ALL") params.facility_id = filters.facility_id;
    return this.get("/api/admin/users", buildOpts(requestOptions, { params, maxRetries: 0, timeoutMs: 10000 }));
  },

  async adminSuspendUser(userId, reason = null, requestOptions = {}) {
    return this.post(
      `/api/admin/users/${encodeURIComponent(userId)}/suspend`,
      reason ? { reason } : {},
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminReactivateUser(userId, reason = null, requestOptions = {}) {
    return this.post(
      `/api/admin/users/${encodeURIComponent(userId)}/reactivate`,
      reason ? { reason } : {},
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminUpdateUserRole(userId, roleOrPayload, requestOptions = {}) {
    const body = typeof roleOrPayload === "string" ? { role: roleOrPayload } : roleOrPayload;
    return this.patch(
      `/api/admin/users/${encodeURIComponent(userId)}/role`,
      body,
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminSetUserFacilities(userId, facilityIds, primaryFacilityId = null, requestOptions = {}) {
    return this.put(
      `/api/admin/users/${encodeURIComponent(userId)}/facilities`,
      { facility_ids: facilityIds, primary_facility_id: primaryFacilityId },
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminUpdateUserStatus(userId, accountStatus, reasonOrOptions = null, maybeOptions = {}) {
    const reason = typeof reasonOrOptions === "string" ? reasonOrOptions : null;
    const requestOptions = typeof reasonOrOptions === "object" && reasonOrOptions !== null ? reasonOrOptions : maybeOptions;
    const body = reason ? { account_status: accountStatus, reason } : { account_status: accountStatus };
    return this.patch(
      `/api/admin/users/${encodeURIComponent(userId)}/status`,
      body,
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async adminListAuditEvents(limit = 50, requestOptions = {}) {
    return this.get(
      "/api/admin/audit-events",
      buildOpts(requestOptions, { params: { limit }, maxRetries: 0, timeoutMs: 10000 })
    );
  },

  async deactivateSelf(password, requestOptions = {}) {
    try {
      return await this.post(
        "/api/auth/deactivate",
        { password },
        buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 10000 })
      );
    } finally {
      setInMemoryCsrfToken(null);
      setActiveFacilityHeader(null);
    }
  },

  /**
   * System health & readiness probes
   */
  async checkHealth(requestOptions = {}) {
    return this.get("/api/health", buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 8000 }));
  },

  async checkReadiness(requestOptions = {}) {
    return checkReadiness(2, requestOptions?.signal || null);
  },

  async checkChatbotHealth(requestOptions = {}) {
    const usesSameOriginProxy =
      !SERVICE_BASE_URLS.chatbot ||
      SERVICE_BASE_URLS.chatbot === SERVICE_BASE_URLS.backend;
    const healthPath = usesSameOriginProxy ? "/api/chatbot/health" : "/api/health";
    return this.get(
      healthPath,
      buildOpts(requestOptions, { service: "chatbot", maxRetries: 0, timeoutMs: 5000 })
    );
  },

  /**
   * Combined Overview Dashboard payload
   */
  async getDashboardOverview(hospitalState, requestOptions = {}) {
    if (hospitalState) {
      return this.post(
        "/api/dashboard/overview",
        hospitalState,
        buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 30000 })
      );
    }
    return this.get(
      "/api/dashboard/overview",
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 30000 })
    );
  },

  /**
   * ED Command & Workload Orchestrator Analysis
   */
  async getOrchestratorAnalysis(hospitalState, requestOptions = {}) {
    if (hospitalState) {
      return this.post(
        "/api/orchestrator/analyze",
        hospitalState,
        buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 30000 })
      );
    }
    return this.get(
      "/api/orchestrator/analyze",
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 30000 })
    );
  },

  /**
   * ED Command Action Queue Operations
   */
  async getActionQueue(hospitalState, filterStatus = "ALL", requestOptions = {}) {
    const params = filterStatus ? { filter_status: filterStatus } : undefined;
    if (hospitalState) {
      return this.post(
        "/api/orchestrator/action-queue",
        hospitalState,
        buildOpts(requestOptions, { params, maxRetries: 2, timeoutMs: 30000 })
      );
    }
    return this.get(
      "/api/orchestrator/action-queue",
      buildOpts(requestOptions, { params, maxRetries: 2, timeoutMs: 30000 })
    );
  },

  async updateActionStatus(actionId, status, extraData = {}, requestOptions = {}) {
    const payload = typeof status === "object" ? status : { status, ...extraData };
    return this.patch(
      `/api/orchestrator/action-queue/${encodeURIComponent(actionId)}/status`,
      payload,
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 15000 })
    );
  },

  /**
   * Patient Arrival Forecast (Statistical Direct Ridge Forecaster)
   */
  async getPatientForecast(hospitalState, horizon = "24h", mode = "real", requestOptions = {}) {
    const params = {};
    if (horizon) params.horizon = horizon;
    if (mode) params.mode = mode;
    if (requestOptions?.coverageLevel != null) {
      params.coverage_level = String(requestOptions.coverageLevel);
    }
    return this.post(
      "/api/predict/deep-learning",
      hospitalState || {},
      buildOpts(requestOptions, { params, maxRetries: 2, timeoutMs: 20000 })
    );
  },

  /**
   * Persistent Hourly Arrival History Pipeline (PostgreSQL/SQLAlchemy)
   */
  async getArrivalHistoryCoverage(params = {}, requestOptions = {}) {
    return this.get(
      "/api/history/arrivals/coverage",
      buildOpts(requestOptions, { params, maxRetries: 1, timeoutMs: 10000 })
    );
  },

  async getArrivalHistory(params = {}, requestOptions = {}) {
    return this.get(
      "/api/history/arrivals",
      buildOpts(requestOptions, { params, maxRetries: 1, timeoutMs: 12000 })
    );
  },

  async ingestArrivalHistory(payload, requestOptions = {}) {
    return this.post(
      "/api/history/arrivals",
      payload,
      buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 20000 })
    );
  },

  async validateArrivalHistory(payload = null, requestOptions = {}) {
    if (payload) {
      return this.post(
        "/api/history/arrivals/validate",
        payload,
        buildOpts(requestOptions, { maxRetries: 0, timeoutMs: 12000 })
      );
    }
    return this.get(
      "/api/history/arrivals/validate",
      buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 10000 })
    );
  },

  /**
   * Waiting Time Prediction (Supervised XGBoost Regressor)
   */
  async getWaitingTime(hospitalState, requestOptions = {}) {
    return this.post(
      "/api/predict/waiting-time",
      hospitalState || {},
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 20000 })
    );
  },

  /**
   * Crowding Risk Prediction (Supervised XGBoost Classifier)
   */
  async getCrowdingRisk(hospitalState, requestOptions = {}) {
    return this.post(
      "/api/predict/crowding-risk",
      hospitalState || {},
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 20000 })
    );
  },

  /**
   * Flow Pattern Discovery (Unsupervised K-Means + PCA)
   */
  async getFlowPatterns(hospitalState, requestOptions = {}) {
    return this.post(
      "/api/patterns/flow",
      hospitalState || {},
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 20000 })
    );
  },

  /**
   * Surge Anomaly Detection (Hybrid K-Means and Statistical Surge Detector)
   */
  async getSurgeDetection(hospitalState, requestOptions = {}) {
    return this.post(
      "/api/surge/detect",
      hospitalState || {},
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 20000 })
    );
  },

  async detectSurge(hospitalState, requestOptions = {}) {
    return this.getSurgeDetection(hospitalState, requestOptions);
  },

  /**
   * AI Assistant Query Handler (Main Backend)
   */
  async queryAIAssistant(question, hospitalState, requestOptions = {}) {
    return this.post(
      "/api/ai-assistant/query",
      { question, hospital_state: hospitalState || null },
      buildOpts(requestOptions, { maxRetries: 2, timeoutMs: 25000 })
    );
  },

  /**
   * Chatbot Microservice API Handler (Separate FastAPI Service)
   */
  async sendChatMessage(message, sessionId, context, requestOptions = {}) {
    return this.post(
      "/api/chat",
      {
        message,
        session_id: sessionId || null,
        context: context || {},
      },
      buildOpts(requestOptions, {
        service: "chatbot",
        maxRetries: 0,
        timeoutMs: requestOptions?.timeoutMs ?? 35000,
      })
    );
  },

  /**
   * Model Monitoring & Telemetry Report
   */
  async getMonitoringReport(requestOptions = {}) {
    return this.get("/api/monitoring", buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 10000 }));
  },

  /**
   * Authorized Model Artifact Manifest & Provenance Metadata
   */
  async getModelsMetadata(requestOptions = {}) {
    return this.get("/api/models/metadata", buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 10000 }));
  },

  async getModelMetadata(modelIdentifier, requestOptions = {}) {
    return this.get(
      `/api/models/${encodeURIComponent(modelIdentifier)}/metadata`,
      buildOpts(requestOptions, { maxRetries: 1, timeoutMs: 10000 })
    );
  },
};
