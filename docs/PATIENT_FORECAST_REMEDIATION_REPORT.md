# Patient Forecast Investigation

**Status:** Root cause identified; production source integration is blocked pending the operational telemetry API contract.

## Original issue

In REAL mode, the Patient Forecast page displays an unavailable forecast instead of an arrival projection.

## Root cause

The page calls `POST /api/predict/deep-learning` with the current `operationalState`. The route is registered and accepts a `HospitalState`. The default state contains current operational values but no hourly arrival history. `HospitalHistoryProvider` resolves REAL history only from timestamped `arrival_observations`, an explicit `recent_arrival_history` sequence, or its in-memory persisted observation list. The persisted list initializes empty and is not wired to an operational data store. With no history, the service correctly returns HTTP 200 with `is_available=false`, `error_code=MISSING_HISTORY`, and no predictions.

There is no arrival-observation table in the SQLAlchemy schema and no telemetry/EHR/FHIR/HL7 adapter or ingestion route in the repository. The configured local database is intended for users, facilities, and action-queue/audit data. The packaged `ER_dataset.csv` is a model reference/training dataset with unknown or synthetic provenance and is explicitly excluded as a REAL-mode source.

## Pipeline findings

- **Frontend route and method:** `getPatientForecast` uses POST `/api/predict/deep-learning`, with horizon, mode, and coverage query parameters. The FastAPI route exists and has the expected response model.
- **Connectivity:** `.env` points to `http://localhost:8000`; no backend is listening on port 8000 in this workspace.
- **Request contents:** The page sends the current operational state. It can include manually supplied history, but the default state does not.
- **History contract:** The configured forecaster requires 168 consecutive hourly observations. Timestamped observations are checked for ordering, duplicates, gaps, finite non-negative rates, and minimum length.
- **Model:** `ml_model/deep_learning/statistical_direct_ridge.joblib` exists and is identified by the manifest as Statistical Direct Ridge Forecaster v2.0.0. Existing backend forecast tests exercise the successful path when valid history is supplied.
- **Response and UI:** Missing history is represented as `MISSING_HISTORY`; the frontend has separate request-error and unavailable-result states and a retry action.
- **REAL/DEMO isolation:** The history provider does not fall back to demonstration patterns or `ER_dataset.csv` in REAL mode. DEMO history is explicitly labeled.

## Changes made

No runtime or API changes have been made. Implementing a source adapter without the telemetry API URL, authentication method, response schema, facility mapping, and timestamp/rate semantics would require guessing and could produce invalid REAL forecasts. The user selected an operational telemetry API but has not yet supplied its endpoint or contract.

## Verification

- `npm test`: 106 passed, 0 failed.
- `npm run lint`: completed with warnings in the existing codebase.
- `npm run build`: succeeded; Vite reported the existing large JavaScript chunk warning.
- `python -m pytest backend/tests -q`: 235 passed, 45 warnings.
- `python -m pytest chatbot/tests -q`: 185 passed, 6 warnings.
- A successful REAL-mode browser forecast could not be verified: the backend is not running locally and no approved operational observations or reachable telemetry contract are configured.

## Remaining work and limitations

After receiving the telemetry API details, implement a narrowly scoped authenticated history reader, map and validate its payload to the 168-hour forecast contract, classify upstream/database/history failures distinctly, then test the real endpoint and verify rendered predictions in the browser. No synthetic or bundled training data should be used to satisfy that verification.
