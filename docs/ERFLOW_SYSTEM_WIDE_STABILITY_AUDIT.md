# ERFlow System-Wide Stability Audit

**Audit date:** 2026-12-14  
**Recommendation:** **NOT READY – CRITICAL ISSUES REMAIN**  
**Scope:** source, configuration, deployment, data, model artifacts, API contracts, frontend modules, authentication/RBAC, automated suites, and local runtime availability.

## Executive summary

The repository contains a broad and substantially tested React/FastAPI application, but a stable, source-backed REAL-mode deployment cannot be verified. The critical blocker is absent operational data integration: no approved telemetry endpoint/contract, hourly observation ingestion path, or database history table is configured. Patient Forecast correctly reports missing history when it cannot obtain 168 hourly observations; it cannot produce a defensible live forecast without that input.

The audit also found a common data-trust defect: the frontend had been sending a hardcoded default snapshot to aggregate REAL inference automatically and restoring REAL predictions from cache without proving that the inputs were operator-confirmed. The frontend now gates REAL aggregate inference on explicit operator confirmation, invalidates prior predictions when inputs change, discards the REAL cache when confirmation is absent, and labels values as an operator snapshot rather than live telemetry. The backend aggregate POST now requires every core operational field explicitly; its default GET no longer runs inference against schema defaults. This prevents the shared dashboard path from fabricating values, but the live source remains unconnected.

Operations Reports previously calculated an eight-hour arrival total from a single current rate and compared current values to hardcoded baselines while labeling the table as grounded telemetry. The page and CSV now report the current snapshot, mark unavailable historical baselines as unavailable, and disclose when a requested historical shift has no data. A historical shift report still requires a real history source and query path.

Frontend tests, lint, build, backend/chatbot suites, artifact checks and browser verification are reported separately below. Local backend/chatbot services were not running. Docker Compose cannot start without required secrets and PostgreSQL configuration; the audit did not create credentials to bypass that requirement. Browser E2E and real telemetry behavior therefore remain unverified.

## Overall health

**Application health: NOT READY.** Automated source-level and unit/integration coverage is strong, but its evidence does not replace functional verification against the deployed data source and live services. See [the module health matrix](ERFLOW_MODULE_HEALTH_MATRIX.md) for per-module status.

## Architecture and dependency map

```text
React/Vite dashboard
  ├─ Overview, waiting, crowding, flow, surge ── ERContext ── POST /api/dashboard/overview (requires explicit core inputs)
  ├─ Patient Forecast ── centralized API client ── POST /api/forecast/arrivals
  ├─ Scenario Simulator ── overview + /api/orchestrator/analysis
  ├─ Operations Reports ── current ERContext snapshot + available predictions (no report/history API)
  └─ Operations Assistant ── chatbot API

FastAPI backend (authoritative model inference)
  ├─ auth/facility and RBAC
  ├─ overview/orchestrator
  ├─ waiting and crowding XGBoost services
  ├─ flow K-Means/PCA and surge detection
  ├─ Statistical Direct Ridge forecast + history validation/provider
  └─ PostgreSQL/SQLite persistence for users, facilities, action queue, and audit

Chatbot FastAPI service
  ├─ chat/session/history and role checks
  ├─ RAG retrieval from its local knowledge base
  └─ backend client delegates operational ML inference to the authoritative API
```

Frontend API calls are centralized in `src/services/api.js` and configured through `src/config/appConfig.js` and Vite environment variables. Core route groups are registered from `backend/main.py`; chatbot routes are registered by `chatbot/main.py`. The backend does not have an operational telemetry reader or patient-arrival observation table. The chatbot backend client delegates model requests instead of maintaining the authoritative duplicate prediction implementation.

## Module-by-module audit

### 1. Overview

- Frontend, endpoint, response mapping, and partial-engine result handling are present. The central route is `POST /api/dashboard/overview`.
- Aggregate inference requires every core operational field explicitly. The old default values could be auto-submitted and displayed as REAL. The frontend requires operator confirmation before REAL aggregate calls, discards unconfirmed REAL cache entries, and clears previous results when inputs change. The backend POST rejects missing core fields with structured `MISSING_OPERATIONAL_INPUTS`; GET no longer runs a default-valued inference.
- Operator-entered data still is not a telemetry integration. UI text identifies it as an operator snapshot and says live telemetry is not connected.
- Local API runtime and browser rendering were unavailable for verification.

### 2. Patient Forecast

- The frontend calls the forecast endpoint, and the backend history contract validates timestamped/consecutive hourly data. REAL forecasting requires at least 168 hourly values; absence is reported as `MISSING_HISTORY`.
- `backend/services/history_provider.py` has no wired operational store/source in this configuration. No approved telemetry endpoint or response contract has been supplied. No bundled training CSV is used as REAL data.
- The Statistical Direct Ridge artifact exists and passes manifest checksum validation. Tests cover model and valid-history behavior; no live source-backed forecast has been verified.
- This module cannot be marked functional for REAL operations until the source contract and data are integrated.

### 3. Waiting Time

- The supervised prediction endpoint and frontend wiring exist; artifact and test coverage are present.
- Current estimates depend on submitted operational inputs. No authenticated real-time/historical observations source was found.
- Live API and browser output are unverified.

### 4. Crowding Risk

- The supervised endpoint, XGBoost artifact, validation and UI are present. Existing test coverage exercises request/response and inference behavior.
- Operational data is a submitted snapshot; live input connectivity is unverified.
- Live API and browser output are unverified.

### 5. Flow Patterns

- The unsupervised route uses the configured K-Means/PCA artifacts and has tests for inference outputs.
- Validity depends on operational features. No real telemetry source is configured for current values.
- Live API and browser visualization are unverified.

### 6. Scenario Simulator

- The UI submits explicit hypothetical controls through overview/orchestrator paths; tests cover scenario behavior and output contracts.
- Scenario inputs are hypothetical by design and do not establish actual historical performance or a current telemetry feed.
- Live browser interaction is unverified because services could not be started.

### 7. Operations Reports

- There is no backend report endpoint, shift history query, or configured telemetry store. The former page multiplied current arrivals by eight and used fixed baselines/status labels; those outputs did not represent measured shifts.
- The page and CSV now present a current snapshot, mark historical baselines unavailable, and disclose that historical shift selection cannot be populated from available data.
- This is an honest partial implementation, not a completed historical reporting module. A source, schema, and aggregation contract are prerequisites.

### 8. Operations Assistant

- Chat/session/history/RAG APIs and role-check logic exist. The chatbot's model adapter delegates predictions to the backend to keep one inference authority.
- The repository contains a deterministic response generator and local retrieval path. No configured external LLM provider credentials/settings were found; do not infer LLM connectivity from a healthy HTTP response.
- RAG health in source reflects component availability; ingestion and a usable runtime knowledge corpus were not confirmed in this audit.
- Chatbot is a separately hosted service. Production auth uses host-scoped cookies; because the browser client targets a sibling service hostname, verify cookie/token forwarding in deployment. Do not broaden cookie scope to a shared hosting suffix as a workaround.
- Local service and authenticated browser paths were unavailable for verification.

## Root causes and priority

| Priority | Finding | Effect / disposition |
|---|---|---|
| P0 | No real hourly-arrivals source contract, connection, or observation history table | REAL patient forecasting cannot produce a source-backed forecast. Await the requested endpoint, auth method, redacted sample response, timestamp/rate semantics, and facility mapping. |
| P0 | Default operational snapshot was automatically sent in REAL mode and could restore from cache | Fixed on the aggregate dashboard path: frontend confirmation/cache gating, stale-result invalidation, backend explicit-field validation, and removal of default GET inference. Operator input is identified as such and is not claimed as live. |
| P1 | Operations Reports generated shift totals/baselines/statuses from single-point values and constants | Fixed misleading calculations/labels; historical reports remain unavailable pending telemetry history and API/database support. |
| P1 | Local production-like stack lacks required database/secrets and processes | Not changed by fabricating credentials. Compose requires `POSTGRES_PASSWORD`, `AUTH_JWT_SECRET`, and `BACKEND_INTERNAL_AUTH_TOKEN`; backend/chatbot were not listening. |
| P1 | Cross-host browser authentication between backend and chatbot may fail due to host-only cookies | Needs deployment verification and likely same-origin proxy or explicit secure token exchange. No unsafe cookie-domain expansion was made. |
| P2 | Current telemetry and history availability cannot be independently assessed at runtime | Show missing/unverified inputs as limitations; add source-level health once the telemetry contract exists. |
| P2 | Historical shift selector cannot query actual shift history | Page warns that historical data is unavailable; selection does not create historical evidence. |

## Shared infrastructure findings

### API client and configuration

`src/services/api.js` is the centralized frontend client and includes credentials, request IDs, cancellation, refresh handling, response parsing, error normalization, and bounded retry behavior. Frontend tests cover the client contract. `.env` points to `http://localhost:8000`; no service was listening there during this audit. Production configuration points to the backend deployment, while chatbot configuration can point to a separate host. Live CORS and browser auth behavior are not established by source tests.

### Backend startup and service health

FastAPI routers are registered, with separate health/readiness paths and model/service-specific statuses. A local process could not be assessed because required compose variables and PostgreSQL credentials are absent. Avoid treating successful public health HTTP responses as proof of model/data functionality. Individual module status should remain distinct from unrelated chatbot or database status where the module does not depend on them.

### Database and migrations

The schema covers user/session, facility/role, action queue, and audit functionality. It does not contain an hourly arrival-observation table or historical shift reporting dataset. SQLite files in `backend/data` are action queue stores, not arrival telemetry. PostgreSQL connection and migrations could not be verified against a live database.

### Environment and credentials

The local frontend env file provides Vite API/mode settings but not backend deployment secrets. Compose fails configuration when its required secrets are absent. Secrets were not printed, invented, or committed. Chatbot example config does not establish an external LLM connection.

### Cache and REAL/DEMO isolation

The frontend maintains mode-scoped session prediction caches and aborts superseded requests. REAL cache hydration is now additionally contingent on an explicit operator-confirmation marker scoped to the browser tab session. Changing the operational snapshot clears that marker and prior results; DEMO remains able to refresh from its configured demo behavior. This does not turn manually entered input into live telemetry.

## ML models and data

- Manifest verification reported **6 models, 9 components, 24 checksums** valid (`scripts/validate_manifest.py`). This is artifact-integrity evidence, not a live serving check.
- Statistical Direct Ridge is the configured arrival forecast artifact. REAL inference still requires valid 168-hour history.
- Waiting/crowding XGBoost and flow K-Means/PCA artifacts are present and covered by existing test files.
- The backend is the authoritative inference service; chatbot adapters delegate prediction calls to it.
- Model data provenance and clinical/operational validation are documented separately in `docs/DATASET_PROVENANCE.md` and `ml_model/`. No model test establishes clinical safety or current hospital-data quality.

## Authentication and RBAC

The repository includes login/registration, JWT/cookie auth, route guards, backend authorization dependencies, facility scoping, and chatbot role tests for the supported seven roles. These controls were not weakened. Automated tests provide contract-level evidence, but local authenticated browser verification for each role could not be performed without a running stack and valid accounts. Verify sibling-host chatbot authentication in the deployed browser before release.

## Implemented fixes

- REAL aggregate inference now requires an explicit operator confirmation. A default value or legacy stored state is not enough.
- Backend `/api/dashboard/overview` POST rejects requests missing any core operational field, and the default GET route cannot infer from schema defaults.
- Unconfirmed REAL session cache is cleared instead of displayed as current output. Confirmation is scoped to the browser tab session.
- Editing the stored operational state clears the confirmation marker and prior predictions; a deliberate “Update All Predictions” action marks the values as an operator snapshot.
- REAL UI text explicitly says that live telemetry is not connected.
- Reports no longer derive an eight-hour shift total from a single arrival-rate value or compare against invented baselines. CSV labels historical comparisons unavailable; historical shift selection explains that only a current snapshot exists.

## Files changed in this audit

- `src/context/ERContext.jsx`
- `src/dashboard/components/EROperationsControlPanel.jsx`
- `src/dashboard/pages/Reports.jsx`
- `tests/real_demo_isolation.test.js`
- `docs/ERFLOW_SYSTEM_WIDE_STABILITY_AUDIT.md`
- `docs/ERFLOW_MODULE_HEALTH_MATRIX.md`

The worktree contains many pre-existing modified/untracked files from earlier phases; those were preserved and are not attributed to this audit. Build output may update `dist/` as part of `npm run build`.

## Tests and execution evidence

| Check | Result |
|---|---|
| `npm test` | **106 passed, 0 failed** (final run includes the new confirmation/report source-contract assertions). |
| `npm run lint` | **Exit 0**; emits existing warnings including unused imports/variables, hook dependencies, and React effect warnings. |
| `npm run build` | **Passed**; Vite built 2,149 modules. Output JS bundle is about 980 kB (about 258 kB gzip), a performance warning to monitor. |
| `python -m pytest backend/tests -q` | **235 passed, 45 warnings** in 255.02 seconds. |
| `PYTHONPATH=. python -m pytest chatbot/tests -q` | **185 passed, 6 warnings** in 210.93 seconds. |
| `python scripts/validate_manifest.py` | **Passed:** 6 models, 9 components, 24 checksums. |
| Local deployment check | Docker Compose requires `POSTGRES_PASSWORD`, `AUTH_JWT_SECRET`, and `BACKEND_INTERNAL_AUTH_TOKEN`; this stack was not started. |

### Browser verification evidence

The Overview shell was opened in Chrome. The visible page showed “No predictions generated yet,” a data-unavailable summary, and a forecast-unavailable state rather than a fabricated forecast. The browser also showed service-health labels, but no network response was inspected to validate those claims. No other module was reliably navigated, and authenticated per-role workflows, console/network logs, chart data, and REAL/DEMO requests were not verified. Local frontend/browser access does not establish a live API or source-backed data path. Therefore only the Overview shell/empty-state rendering is marked PASS; module API and data status remain unverified or failed as shown in the matrix.

## Remaining limitations and next steps

1. Provide the telemetry API base URL, hourly-arrivals path, authentication method (redacted), sample response, timestamp timezone/semantics, arrival-rate definition, and facility mapping. Implement the adapter and validate the required 168 hourly observations.
2. Decide whether current operational snapshots and historical report queries should be sourced from that API or a persisted observation table. Add migrations only after the source contract is known.
3. Configure the existing required secrets and PostgreSQL in the approved deployment environment, then run services and browser E2E against that environment.
4. Verify chatbot auth across the production host boundary; implement an authenticated same-origin proxy or token exchange if host-only cookies do not reach the chatbot.
5. Run the complete browser workflow for all modules in REAL and DEMO, including one account for each relevant role, then update the health matrix with observed live evidence.
6. Confirm the knowledge-base ingestion process and corpus, and decide whether an external LLM provider is intended. Current source does not establish LLM connectivity.

## Final recommendation

**NOT READY – CRITICAL ISSUES REMAIN.** The default-input hazard and fabricated report baselines were corrected. Live operational data, a functioning configured deployment, production chatbot authentication verification, and browser-based end-to-end evidence remain necessary before claiming that every module is operationally stable.
