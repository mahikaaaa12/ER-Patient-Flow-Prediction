# ERFlow Frontend Standardized API Client Guide

**Primary Transport Module:** [`src/services/api.js`](file:///d:/Downloads/erflow_project/src/services/api.js)  
**Error Normalization & Validation:** [`src/services/apiError.js`](file:///d:/Downloads/erflow_project/src/services/apiError.js)  
**Environment URL Configuration:** [`src/config/appConfig.js`](file:///d:/Downloads/erflow_project/src/config/appConfig.js)  
**Unit Test Suite:** [`tests/frontend_api_client.test.js`](file:///d:/Downloads/erflow_project/tests/frontend_api_client.test.js) · [`tests/validation_error_handling.test.js`](file:///d:/Downloads/erflow_project/tests/validation_error_handling.test.js)

---

## 1. Centralized Service Architecture

All frontend modules (`AuthContext`, `ERContext`, `Header`, `ModelStatusCard`, `Overview`, `PatientForecast`, `ScenarioSimulator`, `EDCommandOrchestrator`, `ModelMonitoring`, `AIAssistant`, `AccessGovernance`) route exclusively through `erflowApi` in [`src/services/api.js`](file:///d:/Downloads/erflow_project/src/services/api.js). Direct `fetch()` calls inside UI components are prohibited.

One shared transport core (`requestService` → `executeRequest`) handles both backend services:

| Service Key | Environment Variable | Dev Default (`vite` proxy) | Render Production Fallback |
| :--- | :--- | :--- | :--- |
| **`"backend"`** | `VITE_API_BASE_URL` | `http://localhost:8000` | `https://erflow-backend.onrender.com` |
| **`"chatbot"`** | `VITE_CHATBOT_API_URL` | `http://localhost:8001` | `https://erflow-chatbot.onrender.com` |

---

## 2. Standard Request Pipeline

Every request dispatched through `erflowApi` applies a uniform contract:

1. **Authentication & Session Cookies:**
   - Sends `credentials: "include"` on every request (never stores JWT tokens in `localStorage`/`sessionStorage`).
   - Attaches `X-CSRF-Token` from in-memory cookie state automatically on state-changing HTTP verbs (`POST`, `PUT`, `PATCH`, `DELETE`).
   - Injects `X-Facility-ID` automatically whenever an active multi-facility scope is selected.
   - Intercepts `401 Unauthorized` responses (outside `/api/auth/*`), coalesces concurrent refreshes via `POST /api/auth/refresh`, replays the failed request once (`_retriedAfterRefresh: true`), or clears session CSRF state and triggers `setAuthExpiredHandler()` if refresh fails.
2. **Correlation IDs & Content Headers:**
   - Generates a unique `X-Request-ID` (`fe-...`) per operation (or reuses caller-supplied `requestId`) and preserves it across retries and auth replays.
   - Sets `Content-Type: application/json` automatically unless sending `FormData`.
3. **Timeouts & Caller Cancellation (`AbortController`):**
   - Binds an internal timeout timer (`default 25000ms`, configurable per call via `timeoutMs`) combined with the caller's `options.signal`.
   - Caller aborts reject immediately with `AbortError` (`err.isAborted = true`, checkable via [`isAbortError(err)`](file:///d:/Downloads/erflow_project/src/services/apiError.js)) with **zero** retries.
   - Timeout aborts normalize into HTTP `504` (`code: "GATEWAY_TIMEOUT"`, `isTimeout: true`).
4. **In-Flight `GET` Deduplication:**
   - Concurrent identical `GET` requests (such as `Header` and `ModelStatusCard` both invoking `erflowApi.checkHealth()` on mount) coalesce into one underlying network fetch (`dedupe: true` default for `GET`), while maintaining isolated per-caller `AbortSignal` listeners.

---

## 3. Standardized Error Handling & Retry Matrix

[`apiError.js`](file:///d:/Downloads/erflow_project/src/services/apiError.js) parses Phase 2 canonical `{success: false, error: {code, message, details, request_id, status}}` envelopes as well as legacy FastAPI `detail` payloads, strips sensitive tokens/paths via `sanitizeClientErrorText()`, and produces typed `Error` instances with boolean helpers:

| Condition / HTTP Status | `errorCode` / Category | Retried? | Distinction & UI Behavior |
| :--- | :--- | :---: | :--- |
| **`400`, `422`** | `VALIDATION_ERROR` / `validation` (`isValidationError`) | No | Shows field-level messages; never treated as service outage |
| **`401`** | `UNAUTHORIZED` / `auth` (`isAuthError`) | 1× refresh | Attempts cookie refresh; triggers session expiration handler on failure |
| **`403`** | `FORBIDDEN` / `permission` (`isPermissionError`) | No | Prompts RBAC/facility denial cleanly |
| **`404`, `409`** | `NOT_FOUND` / `CONFLICT` | No | Surface resource-specific message without retry storms |
| **`429`** | `RATE_LIMIT_EXCEEDED` / `rate_limit` (`isRateLimitError`) | No | Parses `Retry-After` seconds (`err.retryAfterSeconds`) for backoff UI |
| **`500`** | `INTERNAL_SERVER_ERROR` / `internal` (`isInternalError`) | No | Normalized safe server fault without exposing stack traces |
| **`200` Invalid JSON** | `MALFORMED_RESPONSE` / `bad_gateway` (`isMalformedResponse`) | No | Immediately rejects corrupted proxy/HTML bodies cleanly |
| **`502`, `503`, `504`** | `bad_gateway` / `unavailable` / `timeout` | Only idempotent/configured reads (`maxRetries > 0`) | Distinguishes HTTP gateway/overload failures (`isNetworkError: false`) |
| **Network Disconnect (`TypeError`)** | `SERVICE_UNAVAILABLE` / `unavailable` (`isNetworkError: true`) | Configured reads (`maxRetries > 0`) | Explicitly flags unreachable server (`isNetworkError === true`) |

> **Mutation Safety:** State-changing calls (`POST`, `PUT`, `PATCH`, `DELETE`) default to `maxRetries: 0` unless an endpoint is explicitly idempotent (`getDashboardOverview`, `getOrchestratorAnalysis`, etc.), preventing duplicate writes under transient errors.

---

## 4. REAL/DEMO Isolation & Concurrency Rules

Components dispatching async requests in `useEffect` hooks (`ERContext`, `PatientForecast`, `ScenarioSimulator`, `EDCommandOrchestrator`, `ModelMonitoring`, `AIAssistant`, `AccessGovernance`, `Header`, `ModelStatusCard`) must obey three invariants:

1. Create an `AbortController` per effect/action and call `controller.abort()` inside cleanup (`return () => controller.abort()`) and before starting replacement fetches.
2. Track the active operating mode (`activeModeRef`) and abort/discard any in-flight `REAL` response when the operator toggles between `REAL` and `DEMO` modes (`predictionCache.js` additionally isolates persisted state by mode signature).
3. Ignore aborted rejections (`if (isAbortError(err)) return;`) so cancelled requests never overwrite active UI errors or loading banners.

---

## 5. Adding New API Endpoints

Use the generic HTTP helpers exported on `erflowApi` (`get`, `post`, `put`, `patch`, `delete`, `request`) rather than calling `fetch()` in pages or components:

```js
// Example inside src/services/api.js
async getShiftSummary(facilityId, requestOptions = {}) {
  return this.get("/api/reports/shift-summary", {
    params: { facility_id: facilityId },
    signal: requestOptions?.signal,
    requestId: requestOptions?.requestId,
    timeoutMs: requestOptions?.timeoutMs ?? 15000,
    maxRetries: 1,
  });
},

// Chatbot service endpoint example
async listChatSessions(requestOptions = {}) {
  return this.get("/api/chat/sessions", {
    service: "chatbot",
    signal: requestOptions?.signal,
    timeoutMs: 10000,
  });
},
```

### Checklist for New Endpoints
- Forward `requestOptions.signal` and `requestOptions.requestId`.
- Specify `service: "chatbot"` for chatbot microservice paths; leave default `"backend"` for main FastAPI paths.
- Keep `maxRetries: 0` on non-idempotent mutations (`POST`/`PATCH`/`DELETE`).
- Never embed secrets or auth headers manually; cookie, CSRF, facility ID, and `X-Request-ID` headers are injected centrally.
- Add or update unit tests in [`tests/frontend_api_client.test.js`](file:///d:/Downloads/erflow_project/tests/frontend_api_client.test.js).
