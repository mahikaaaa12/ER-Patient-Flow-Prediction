# ERFlow Frontend REAL / DEMO Mode Isolation

This document describes the centralized prediction lifecycle, caching contract, and cross-mode isolation guarantees implemented in the ERFlow React frontend.

## Overview

ERFlow operates in two strictly separated operational modes managed by `ModeContext` (`src/context/ModeContext.jsx`) and consumed centrally by `ERContext` (`src/context/ERContext.jsx`):

- **REAL ML MODE (`REAL`)**: Fetches live model inferences from the FastAPI backend (`erflowApi.getDashboardOverview`, `erflowApi.getPatientForecast`, `erflowApi.getOrchestratorAnalysis`).
- **DEMO MODE (`DEMO`)**: Computes explicitly labeled demonstration predictions locally using synthetic simulation helpers.

## Prediction Metadata Envelope

Every cached or in-memory prediction result is wrapped in a versioned metadata envelope produced by `buildPredictionEnvelope()` in `src/context/predictionCache.js`:

```json
{
  "mode": "REAL",
  "generated_at": "2026-12-07T06:00:00.000Z",
  "request_id": "real-req-3-1765087200000",
  "model_version": "1.0.0",
  "data_version": "HOSPITAL_OBSERVATION_HISTORY",
  "operational_state_version": "78|24|28|8|5|9|3|18|4|7|h:0|o:0",
  "results": {}
}
```

## Cache Isolation & Validation Rules

`src/context/predictionCache.js` stores envelopes in `sessionStorage` under mode-scoped keys:

- `erflow_predictions_REAL`
- `erflow_predictions_DEMO`

Any legacy untagged keys (`erflow_predictions`, `erflow_last_updated`) are removed automatically via `purgeLegacyPredictionCache()`.

Cached predictions are accepted by `readPredictionCache()` **only** when all checks pass:

1. **Mode Match**: `envelope.mode === expectedMode` (`"REAL"` or `"DEMO"`).
2. **Metadata Presence**: Non-empty `request_id`, `model_version`, and `data_version`.
3. **Timestamp Freshness**: Valid ISO `generated_at`, not older than mode TTL (`15m` REAL, `30m` DEMO), and not shifted in the future.
4. **Operational State Compatibility**: `envelope.operational_state_version` matches `computeOperationalStateVersion(operationalState)` (including supplied 168h arrival history).
5. **Payload Integrity**: `results` contains all required prediction pillars (`waiting_time`, `crowding_risk`, `flow_pattern`, `surge_detection`, `forecast`) and rejects DEMO-tagged forecast payloads inside `REAL` mode or backend payloads inside `DEMO` mode.

Invalid or mismatched entries are immediately removed from `sessionStorage`.

## Mode Switching, Cancellation & Race-Condition Guards

1. **Mode Switch Handling (`ERContext`)**:
   - Immediately aborts any in-flight `fetch` request via `AbortController`.
   - Clears the previous mode's in-memory envelope (`activeEnvelope = null`), resets error/status indicators, and evicts the previous mode's `sessionStorage` entry.
   - Issues a forced fresh prediction request in the newly selected mode and updates `loading` state cleanly.
2. **Asynchronous Race Prevention (`src/services/api.js` + `ERContext` + page modules)**:
   - `fetchWithReliability()` forwards caller `options.signal` into `fetch()` and short-circuits retries immediately when caller-aborted (`err.isAborted = true`).
   - Every async prediction request carries a monotonic `reqId` and `targetMode`; stale responses arriving after a newer request or mode switch are discarded before updating state.
   - Direct consumer calls (`PatientForecast.jsx`, `ScenarioSimulator.jsx`, `EDCommandOrchestrator.jsx`) use `AbortController` signals, clear previous-mode results on mode change, and guard responses against the active mode.
3. **Cross-Tab Synchronization**:
   - `ModeContext` listens for `window` `storage` events on `erflow_app_mode` so switching modes in one tab updates other tabs without requiring a reload.
   - `ERContext` listens for `storage` events on `erflow_operational_state` and recalculates predictions in the active mode when shared operational inputs change.
4. **Persistent UI Indicators & Fallbacks**:
   - `Header.jsx` keeps the `REAL ML MODE` / `DEMO MODE` toggle pill visible across mobile and desktop viewports (`data-testid="mode-indicator-pill"`).
   - `CentralContextBanner.jsx` displays both the active mode badge and sync metadata (`Synced <time> (<MODE>)`).
   - Consumer pages (`CrowdingRisk.jsx`, `WaitingTime.jsx`, `SurgeDetection.jsx`, `Reports.jsx`) render explicit pending/unavailable states rather than hardcoded synthetic defaults when REAL predictions are absent.
