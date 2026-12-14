# ERFlow Module Health Matrix

**Audit date:** 2026-12-14  
**Assessment basis:** source inspection, automated suites listed in the system audit, artifact-manifest verification, and local service availability checks. `PASS` means the required end-to-end function was verified. Tests or a successful build alone do not establish live health.

| Module | API Status | Data Status | ML Status | Frontend Status | Overall Status |
|---|---|---|---|---|---|
| Overview | PARTIAL — aggregate API contract tests pass, including missing-field rejection; live API not verified | FAIL — no live telemetry feed; explicit operator inputs are required and labeled as snapshots | PARTIAL — artifact/inference tests pass; serving inference not browser-verified | PASS — Overview shell and honest no-prediction/data-unavailable states rendered in browser | PARTIAL |
| Patient Forecast | PARTIAL — forecast route and contract tested; local service unavailable | FAIL — REAL requires 168 hourly observations; telemetry endpoint/contract has not been provided | PARTIAL — Statistical Direct Ridge artifact and manifest verified; live source-backed inference not verified | PARTIAL — missing-history and retry states covered by source/tests; browser not verified | FAIL |
| Waiting Time | PARTIAL — endpoint and tests present; local service unavailable | PARTIAL — uses submitted snapshot; no historical observations feed | PARTIAL — XGBoost artifact exists and tested; live inference not verified | PARTIAL — React/API tests pass; browser not verified | PARTIAL |
| Crowding Risk | PARTIAL — endpoint and tests present; local service unavailable | PARTIAL — uses submitted snapshot; no live telemetry connection | PARTIAL — XGBoost artifact exists and tested; live inference not verified | PARTIAL — React/API tests pass; browser not verified | PARTIAL |
| Flow Patterns | PARTIAL — endpoint and tests present; local service unavailable | PARTIAL — no confirmed operational data source at runtime | PARTIAL — K-Means/PCA artifacts exist and tests cover inference; live inference not verified | PARTIAL — React/API tests pass; browser not verified | PARTIAL |
| Scenario Simulator | PARTIAL — orchestrator routes tested; local API unavailable | PARTIAL — user-provided hypothetical scenarios; no connection to historical operations | PARTIAL — simulation integration tested; live browser path not verified | PARTIAL — scenario behavior covered by tests; browser not verified | PARTIAL |
| Operations Reports | NOT VERIFIED — no report/history endpoint | FAIL — historical shift series and baselines do not exist in the configured schema/source. UI now identifies snapshot-only data and removes fabricated baselines | PARTIAL — includes available shared predictions only | PARTIAL — snapshot export and rendering available; browser not verified | PARTIAL |
| Operations Assistant | PARTIAL — chatbot API and RBAC tests present; local chatbot unavailable | PARTIAL — local RAG retrieval depends on an ingested knowledge base; live corpus availability not verified | PARTIAL — delegates prediction inference to backend; no external LLM provider/configuration found | PARTIAL — client integration/tests present; browser not verified | PARTIAL |

## Shared infrastructure

| Area | Status | Evidence |
|---|---|---|
| Frontend API client | PASS (automated) | Central client handles base URLs, credentials, request IDs, cancellation, refresh, response parsing, and normalized errors; tests pass. Live CORS/connectivity not verified. |
| Authentication and RBAC | PARTIAL | Backend and chatbot tests cover supported roles and facility access. Local production-like stack cannot start without explicit secrets; production sibling-host cookie behavior needs deployment verification. |
| Database | PARTIAL | SQLAlchemy models and migrations cover users, facilities, auth, action queue, and audit. No arrival-observation/history table exists. No local PostgreSQL credentials/process are available. |
| Model artifacts | PASS (artifact integrity) | `scripts/validate_manifest.py` validates 6 models, 9 components, and 24 checksums. This does not prove deployed process readiness. |
| Chatbot/RAG | NOT VERIFIED | Source/tests exist, but runtime health and the ingested corpus were not established in this environment. No LLM provider credentials/config were found. |
| Local deployment | FAIL | Compose requires `POSTGRES_PASSWORD`, `AUTH_JWT_SECRET`, and `BACKEND_INTERNAL_AUTH_TOKEN`; no backend/chatbot service is listening locally. No credentials were invented or persisted. |
