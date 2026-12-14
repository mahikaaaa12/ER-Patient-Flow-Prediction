# Patient Forecast Degraded Mode Remediation

**Date:** 2026-12-12  
**Scope:** Patient Forecast REAL-mode availability, status attribution, and retry behavior.

## Original issue and root cause

Patient Forecast showed a generic degraded/partial banner and a button labeled “Retry Unavailable.” In REAL mode, the forecast endpoint returned `is_available: false` and `error_code: MISSING_HISTORY` when a request did not include at least 168 valid hourly arrival observations. This is expected backend behavior: the forecasting service refuses to substitute the bundled training dataset or demo history.

The underlying operational gap is that this repository has no live arrival-observation ingestion path. The SQLAlchemy database stores identity and action-queue data, not patient arrival observations. `HospitalHistoryProvider.set_persisted_history()` is process-memory only and is not wired to a durable store. The page supports supplying a real history in a request, but no configured hospital feed populates it automatically. Consequently an ordinary REAL-mode overview request has no history from which to make an operational forecast.

The UI compounded this with two defects:

- The shared overview can show DEGRADED because its other engines succeeded while the forecast is unavailable; Patient Forecast reused that summary instead of presenting its own result state and `MISSING_HISTORY` reason.
- The banner retry called the shared overview refresh. That did not rerun the page's selected `/api/predict/deep-learning` horizon request. The chart had a separate retry, but its component did not receive some supplied `details`/retry-state props because the component expects `detail` and different retry props.

This is a data-source integration gap plus a frontend status/retry wiring issue. It is not evidence of an unavailable model artifact or failed HTTP route.

## API, data, and model findings

- REAL Patient Forecast requests use `POST /api/predict/deep-learning?horizon=...&mode=real` through `src/services/api.js`, with `HospitalState` request and `ArrivalForecastResponse` response schemas.
- A handled missing-history case currently returns HTTP 200 with `is_available: false`, `error_code: MISSING_HISTORY`, an empty `horizons` map, and explicit history metadata. HTTP 200 means the endpoint handled the request; it does not mean inference produced a prediction.
- REAL history validation checks finite nonnegative rates, ordering, duplicates, exact hourly spacing, and required history length. The default Ridge model needs 168 consecutive observations. The legacy LSTM feature builder retains its `(1, 168, 17)` feature contract but is not the active forecaster.
- `backend/artifacts/ARTIFACT_MANIFEST.json` identifies Statistical Direct Ridge 2.0.0 (`deep_learning/statistical_direct_ridge.joblib`) as the primary production forecaster; the LSTM is a legacy comparison artifact. The Ridge artifact is present. Evaluation artifacts are based on the synthetic `ml_model/data/ER_dataset.csv`, whose provenance is documented as unknown; those scores do not validate clinical performance.
- The chatbot adapter delegates prediction to the main backend and forwards `recent_arrival_history`/`arrival_observations`; no separate chatbot history store was found.
- The health endpoint probes model artifacts and the action-queue/auth database. It does not establish that recent patient-arrival observations exist. No arrival-history database table or query path was found.

## Changes made

- `src/dashboard/components/OperationalStatusBanner.jsx`: added a module-level unavailable state so a missing forecast is not mislabeled partial merely because sibling overview engines succeeded; added retry controls for this state.
- `src/dashboard/components/OperationalStates.jsx`: made unavailable-state retry labels, disabled state, progress state, and retry limit configurable; changed the generic degraded retry label to “Retry.”
- `src/dashboard/pages/PatientForecast.jsx`: displays the backend unavailable reason and connects the banner retry to the selected forecast horizon request with progress, duplicate prevention, and the existing three-retry limit; corrected `details` to the supported `detail` prop.
- `backend/tests/test_prediction_metadata_api.py`: asserts that missing REAL history stays unavailable, is labeled `MISSING_HISTORY`, and does not contain fabricated horizon values.
- `tests/ui_operational_states.test.js`: checks that Patient Forecast prioritizes the backend unavailable result and retries its selected horizon.

No backend inference fallback, sample data, model selection, database table, or synthetic REAL history was added. Adding a database adapter without a defined source/owner/schema for actual hospital observations would still leave forecasting without real data and could misrepresent the source.

## Before and after

**Before:** Patient Forecast could display a generic “DEGRADED / PARTIAL” warning from the aggregate overview, and the banner retry refreshed the overview rather than the selected forecast request. A missing-history result was also accompanied by a chart retry with imperfect progress/details wiring.

**After:** When the selected REAL forecast returns unavailable, the page's banner reports that state with the backend's exact reason and the Retry Forecast action reissues the selected horizon request. A successful result is shown only after the API returns an available forecast. Repeated clicks are guarded while loading and capped by the existing retry limit.

## Remaining limitation / requirement to restore normal operation

The backend cannot generate a real forecast until an authorized hospital telemetry feed or a user-supplied set of at least 168 contiguous real hourly arrival observations is available. The supplied observations must correspond to the hospital/facility and be recent enough for the intended operation. Configure and validate that real source, then rerun the forecast and health checks. The service must remain UNAVAILABLE when required history is absent; the FastAPI health response alone is not forecast health.

## Tests executed

Results are recorded here after the requested backend, chatbot, frontend test, lint, build, and browser checks complete.
