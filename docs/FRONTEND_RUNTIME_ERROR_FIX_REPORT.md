# Frontend Runtime Error Fix Report (`isServicesOnline is not defined`)

## 1. Root Cause

The `ReferenceError: isServicesOnline is not defined` crash in the ERFlow `Overview` module (`/dashboard`) was caused by an incomplete refactor in `src/dashboard/pages/Overview.jsx`:

- Previously (git `HEAD`), `Overview.jsx` computed `const isServicesOnline = !isRealMode || (isRealMode && !error);`.
- During Phase 4 prediction-transparency updates, that naive `!isRealMode || !error` declaration was replaced with `isVerifiedRealRun = Boolean(isRealMode && !error && hasRunPredictions && predictionMeta?.mode === "REAL")` so the UI would not claim REAL backend availability without confirmed metadata.
- However, five expressions inside the **Prediction Services (Engine Status Monitor)** panel (`src/dashboard/pages/Overview.jsx` lines 560, 561, 576, 582, 587 prior to the fix) still referenced the removed `isServicesOnline` identifier, throwing an uncaught `ReferenceError` on render that was caught by `<ErrorBoundary>` (`Module Component Error: isServicesOnline is not defined`).
- Two secondary root-cause defects were discovered during verification:
  - In `ERContext.jsx` / `Overview.jsx` / `serviceHealth.js`, an authorization error (`403 Forbidden`, `isPermissionError: true`) on `/api/dashboard/overview` for restricted roles (e.g. `VIEWER`) caused `modelStatus` to transition to `"error"`, which displayed `"Degraded"` in **Prediction Services** and `"Backend unavailable"` in the pathway subheader even when `/api/health` reported all five ML models `AVAILABLE`.
  - Auditing the full `src/` tree with `oxlint -A all -D eslint/no-undef src/` revealed two additional `ReferenceError` bugs in `src/dashboard/pages/ScenarioSimulator.jsx`.

---

## 2. Files Modified / Added

| File | Purpose |
| :--- | :--- |
| `src/dashboard/utils/serviceHealth.js` *(new)* | Authoritative, mode-isolated service availability evaluator (`resolvePredictionServicesSummary`, `SERVICE_AVAILABILITY_STATUS`) driven by `/api/health` (`health.model_health`, `health.artifacts_loaded`, `health.manifest_verified`, `health.database`) and runtime engine execution status. |
| `src/services/api.js` | Added `erflowApi.checkChatbotHealth()` querying chatbot `/api/health` (`service: "chatbot"`, `maxRetries: 0`, `timeoutMs: 5000`). |
| `src/context/ModelMetadataContext.jsx` | Added non-blocking independent `checkChatbotHealth` probing (`chatbotHealth`, `chatbotError`) and periodic 30-second health-registry polling in `REAL` mode (aborted/cleared on unmount or `DEMO` switch). |
| `src/context/ERContext.jsx` | Prevented `401`/`403`/`400`/`422` auth, permission, or validation failures on overview fetch from overwriting ML engine runtime status with `"error"` (resets cleanly to `IDLE_MODEL_STATUS` instead). |
| `src/dashboard/pages/Overview.jsx` | Consumes `useModelMetadata()` + `resolvePredictionServicesSummary()`, removes all five stale `isServicesOnline` references cleanly, distinguishes `Facility access restricted` / `Session sign-in required` / `Invalid operational input` from `Backend unavailable`, and renders engine, Action Queue DB, and isolated Chatbot statuses. |
| `src/dashboard/pages/ScenarioSimulator.jsx` | Fixed `ReferenceError: state is not defined` (`controls?.observation_timestamp`) inside `computeDemoPredictions(controls)` and `ReferenceError: React is not defined` (`useRef` imported directly from `"react"`). |
| `tests/service_health_status.test.js` *(new)* | Unit and static regression tests covering unknown vs verified health, backend failure/partial availability, chatbot fault isolation, `REAL`/`DEMO` mode isolation, `403` facility restriction isolation, and zero undefined references in `Overview.jsx` and `ScenarioSimulator.jsx`. |

---

## 3. Explanation of the Fix

Instead of restoring a hardcoded boolean or naive `!isRealMode || !error` assumption, service status in `Overview.jsx` is now driven by the application's single authoritative health registry (`ModelMetadataContext`) via `resolvePredictionServicesSummary`:

1. **Authoritative Health Checks:** Each of the five ML pipelines (`forecast`, `waiting_time`, `crowding_risk`, `flow_pattern`, `surge_detection`) resolves status from backend `/api/health` (`model_health[monitoringKey]`, `artifacts_loaded`, `manifest_verified`), database health (`health.database.connected`), and live inference results (`overviewPayload.engine_status`, `modelStatus`).
2. **Distinguishing `UNKNOWN` vs `OPERATIONAL` vs `UNAVAILABLE` / `DEGRADED`:** Before health checks or prediction runs confirm status, engines report `Status Unknown` (`UNKNOWN`) rather than `"Operational"`. Partial model degradation reports `Partial Availability` without crashing healthy modules; total backend failure reports `Backend Unavailable`.
3. **Chatbot Isolation:** Chatbot health is probed independently (`chatbotHealth`, `chatbotError`) and displayed as an auxiliary `Chatbot Assistant` status row; chatbot unavailability shows `"Offline (Isolated)"` without degrading ML engines or disabling dashboard routes.
4. **REAL/DEMO Isolation:** In `DEMO` mode, `ModelMetadataContext` skips backend health polling and `resolvePredictionServicesSummary` explicitly reports `DEMO (Simulated)` / `Simulated` across engines and DB, never masquerading simulated telemetry as backend health.
5. **Non-Fault Auth/RBAC Handling:** `403` facility restrictions (`isPermissionError`) preserve `/api/health`-confirmed `Operational` status in **Prediction Services** while displaying `Facility access restricted` rather than falsely claiming `Backend unavailable`.

---

## 4. Tests Executed

1. **Static Undefined Variable Audit (`oxlint`):**
   `npx oxlint -A all -D eslint/no-undef src/` (and hook/duplicate-key/unreachable check `npx oxlint -A all -D react-hooks/rules-of-hooks -D eslint/no-dupe-keys -D eslint/no-unreachable src/`).
2. **Project Lint:**
   `npm run lint` (`oxlint`).
3. **Production Build:**
   `npm run build` (`vite build`).
4. **Frontend Automated Test Suite:**
   `npm test` (`node --test "tests/*.test.js"`).
5. **Live Browser Verification (`http://localhost:5173/dashboard`):**
   Verified end-to-end in headless Chromium via `webview_browser` with live FastAPI backend (`:8000`) and Vite (`:5173`):
   - Login redirect -> operator registration (`/register`) -> authenticated `/dashboard` Overview render as `UI Verifier (VIEWER)` -> re-login verification.
   - Inspected `REAL` mode Overview Prediction Services & pathway indicators, clicked through `/dashboard/forecast`, `/dashboard/waiting-time`, `/dashboard/crowding-risk`, `/dashboard/flow-patterns`, `/dashboard/scenario-simulator`, `/dashboard/reports`, and navigated directly to `/dashboard/surge-detection`.
   - Switched `REAL -> DEMO` via confirmation dialog, ran `Surge Scenario` in `/dashboard/scenario-simulator`, and toggled back to `REAL` mode cleanly.

---

## 5. Test Results

| Check | Result | Details |
| :--- | :--- | :--- |
| `npx oxlint -A all -D eslint/no-undef src/` | **0 non-global undefined variables** | Remaining flagged identifiers after fixes were strictly browser/node globals (`window`, `document`, `console`, `localStorage`, `sessionStorage`, `fetch`, `AbortController`, etc.). |
| `npm run lint` (`oxlint`) | **Passed (0 errors)** | `Found 132 warnings and 0 errors` across `103` files (warnings are pre-existing style/hook/unused-var items outside error scope). |
| `npm run build` (`vite build`) | **Passed (exit code 0)** | `2147 modules transformed`, built production bundle cleanly in `802ms`. |
| `npm test` (`node --test "tests/*.test.js"`) | **Passed (104/104)** | `104` passed, `0` failed, `0` skipped across `27` suites (`5367.44ms`), including `tests/service_health_status.test.js` (`6/6` tests passing). |
| Live Browser (`http://localhost:5173/dashboard`) | **Passed (0 runtime/console errors)** | Overview loaded with zero `Module Component Error` and zero `isServicesOnline` / `ReferenceError` console errors. In `REAL` mode (for `VIEWER` without `default-ed` facility access), header displayed `REAL · Backend & Models Verified`, subheader displayed `Facility access restricted`, and **Prediction Services** displayed `All Services Operational` (`Forecast`, `Wait Time`, `Crowding`, `Flow Patterns`, `Surge` = `Operational`; `Action Queue DB` = `Connected`; `Chatbot Assistant` = `Online`). Switching to `DEMO` updated Prediction Services to `DEMO (Simulated)` and executed Scenario Simulator `Surge Scenario` (`95 min -> 304 min`, `HIGH -> CRITICAL`) without errors before returning cleanly to `REAL`. |

---

## 6. Other Related Issues Discovered

1. **`ScenarioSimulator.jsx` Undefined `state` Reference (Fixed):**
   `computeDemoPredictions(controls)` referenced `state?.observation_timestamp` (`src/dashboard/pages/ScenarioSimulator.jsx:136`) instead of the function parameter `controls`, which would throw `ReferenceError: state is not defined` during `DEMO` simulation. Replaced with `controls?.observation_timestamp || null`.
2. **`ScenarioSimulator.jsx` Missing `React` Import on `React.useRef` (Fixed):**
   Lines 230–232 called `React.useRef(...)` without a default `React` import in scope (`src/dashboard/pages/ScenarioSimulator.jsx:1` only imported `{ useEffect, useState }`), risking `ReferenceError: React is not defined` depending on build transform globals. Imported `useRef` from `"react"` and updated all three refs cleanly.
3. **RBAC `403` Status Mislabeling on Overview (Fixed):**
   When an authenticated `VIEWER` user lacked access to facility `'default-ed'`, `ERContext` set `modelStatus` to `"error"` and `Overview.jsx` displayed `"Backend unavailable"` + `"Degraded"` in Prediction Services despite `/api/health` confirming backend availability. Updated `ERContext.jsx`, `Overview.jsx`, and `serviceHealth.js` so `401`/`403`/`400`/`422` responses surface authorization/validation banners without misreporting backend health.
4. **Sidebar Route Note (Pre-existing Role/Nav Behavior, Unmodified):**
   `Surge Detection` (`/dashboard/surge-detection`) is not included in the primary `Sidebar.jsx` navigation links and enforces `surge:view` (`Access Restricted` for `VIEWER`), which rendered cleanly when visited directly. *(Observed as intentional RBAC gating; left unchanged.)*
