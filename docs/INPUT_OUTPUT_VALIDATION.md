# ERFlow Input & Output Validation Reference

## Overview

All ERFlow backend inference services enforce strict input schema/domain validation, facility-configurable capacity bounds, explicit distinction between omitted vs `null` vs `0` values, post-inference output contract checks, and sanitized structured JSON errors across HTTP `422` and `502` responses.

## Facility Configuration (`backend/config.py`)

Facility-specific limits are **never hardcoded** as universal hospital constants. Instead, `get_facility_config()` reads optional environment variables:

| Environment Variable | Default | Description |
| --- | --- | --- |
| `ERFLOW_TOTAL_BEDS` | `None` (unbounded) | Staffed ER bed capacity for `available_beds <= total_beds` and occupancy consistency checks |
| `ERFLOW_OCCUPANCY_TOLERANCE_PCT` | `15.0` | Maximum allowed percentage-point deviation between `occupancy_percent` and `100 * (total_beds - available_beds) / total_beds` when `total_beds` is known |
| `ERFLOW_SEVERITY_MIN` | `1.0` | Minimum allowed acuity/severity score |
| `ERFLOW_SEVERITY_MAX` | `5.0` | Maximum allowed acuity/severity score |

Requests may also specify an explicit per-request `total_beds` (`> 0`) on `HospitalState`, which overrides `ERFLOW_TOTAL_BEDS` for that request.

## Input Validation Rules

### `HospitalState` & Nested Request Schemas (`backend/schemas/`)
- **Temporal Fields:**
  - `hour_of_day`: integer `0..23`
  - `day_of_week`: integer `0..6`
  - `is_weekend`: optional integer `0..1`
  - `month`: integer `1..12`
  - `season`: optional enum (`Winter`, `Spring`, `Summer`, `Fall`)
  - `time_period`: optional enum (`Morning`, `Afternoon`, `Evening`, `Night`)
  - `observation_timestamp`: optional valid ISO-8601 timestamp string
- **Operational Counts & Rates:**
  - `arrival_rate`, `available_beds`, `available_doctors`, `available_nurses`, `patients_waiting`, `waiting_time_minutes`: finite non-negative floats (`>= 0.0`)
  - `occupancy_percent`: finite float `0.0..100.0`
  - `severity_level`: finite float within configured `[ERFLOW_SEVERITY_MIN, ERFLOW_SEVERITY_MAX]`
  - **Booleans & Non-Finite Values:** JSON booleans (`true`/`false`), `NaN`, and `Infinity` are rejected explicitly with HTTP `422`.
- **Missing vs `null` vs `0`:**
  - **Omitted fields** use documented Pydantic defaults and preserve backward compatibility with `{}` requests.
  - **Explicit `null`** on core operational fields triggers HTTP `422` (`NULL_FIELD_NOT_ALLOWED`).
  - **Explicit `0` / `0.0`** is preserved strictly through `is not None` checks in `backend/utils/feature_engineering.py` and `backend/services/orchestrator_service.py` (never overridden by truthy `or` fallbacks).
- **Cross-Field Consistency:**
  - `occupancy_percent == 100.0` with `available_beds > 0` is rejected (`422`).
  - When `total_beds` is configured (`ERFLOW_TOTAL_BEDS` or request `total_beds`), `available_beds > total_beds` and severe mismatches vs implied bed occupancy (`> ERFLOW_OCCUPANCY_TOLERANCE_PCT`) are rejected (`422`).
- **Query Parameters:**
  - `/api/forecast/arrivals` validates `horizon` (`24h`, `7d`, `30d`) and `mode` (`real`, `demo`) with HTTP `422` (`INVALID_HORIZON` / `INVALID_FORECAST_MODE`).

## Output Validation & Monitoring (`backend/utils/validation.py`)

Before returning responses, ML inference services validate model outputs rather than silently masking numerical corruption:
- **Waiting Time Regressor:** verifies finite predicted wait time within plausible bounds (`0..1440` min; rejects `NaN`, `Inf`, and negative predictions).
- **Crowding Classifier:** verifies finite probabilities, valid probability distribution (`sum ≈ 1.0`, each entry in `[0, 1]`), and known class index/label.
- **LSTM Arrival Forecaster:** verifies finite, non-negative step predictions and horizon forecasts.
- **Unsupervised Clustering & Surge Detection:** verifies finite engineered inputs and non-negative finite Euclidean centroid distances (`NaN`/`Inf` rejected).

On any failure, services call `monitoring_service.record_validation_failure(model_key)` and raise `ModelOutputValidationError`, mapped by `backend/main.py` to HTTP `502` without tracebacks or internal paths.

## Structured Error Envelope

Validation (`422`), output validation (`502`), and unhandled internal (`500`) responses return a uniform sanitized envelope:

```json
{
  "error_code": "NULL_FIELD_NOT_ALLOWED",
  "field": "available_beds",
  "message": "Field 'available_beds' cannot be null; omit the field to use defaults.",
  "detail": "Field 'available_beds' cannot be null; omit the field to use defaults.",
  "http_status": 422,
  "request_id": "err-1a2b3c4d5e",
  "errors": [
    {
      "error_code": "NULL_FIELD_NOT_ALLOWED",
      "field": "available_beds",
      "message": "Field 'available_beds' cannot be null; omit the field to use defaults."
    }
  ]
}
```

Filesystem paths and stack traceblocks are stripped by `sanitize_error_message()`.

## Frontend Validation & Error Display

- [`src/services/apiError.js`](../src/services/apiError.js) exports `parseApiErrorResponse`, `buildApiError`, and `validateHospitalOperationalInput` (shared by [`HospitalStateForm.jsx`](../src/dashboard/components/HospitalStateForm.jsx) and [`EROperationsControlPanel.jsx`](../src/dashboard/components/EROperationsControlPanel.jsx)).
- [`src/services/api.js`](../src/services/api.js) attaches structured validation fields (`errorCode`, `field`, `errors`, `requestId`, `isValidationError`) and never retries HTTP `400`/`422`.
- [`OperationalStatusBanner.jsx`](../src/dashboard/components/OperationalStatusBanner.jsx) distinguishes HTTP `400`/`422` input validation failures from backend offline/unavailable errors and displays field-level details.
