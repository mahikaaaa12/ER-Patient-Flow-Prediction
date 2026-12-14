# ERFlow Standardized API Error & Request Correlation Contract

## Overview

Both the **ERFlow ML Backend** (`backend/main.py`) and **ERFlow Chatbot & RAG Microservice** (`chatbot/main.py`) enforce a single canonical error response contract and propagate end-to-end `X-Request-ID` correlation identifiers across frontend, chatbot, internal proxy calls, and server logs.

## Canonical Error Response Schema

Defined in `backend/schemas/error.py` (`StandardErrorResponse`), `backend/utils/validation.py` (`build_structured_error_payload`), and `chatbot/app/core/error_handling.py` (`build_error_payload`):

```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "One or more operational input fields are invalid.",
    "details": [
      {
        "code": "INVALID_LESS_THAN_EQUAL",
        "error_code": "INVALID_LESS_THAN_EQUAL",
        "field": "occupancy_percent",
        "message": "Input should be less than or equal to 100"
      }
    ],
    "request_id": "fe-84a2c19f0e11",
    "status": 422,
    "field": "occupancy_percent"
  },
  "error_code": "VALIDATION_ERROR",
  "field": "occupancy_percent",
  "message": "One or more operational input fields are invalid.",
  "detail": "One or more operational input fields are invalid.",
  "http_status": 422,
  "request_id": "fe-84a2c19f0e11",
  "errors": [
    {
      "code": "INVALID_LESS_THAN_EQUAL",
      "error_code": "INVALID_LESS_THAN_EQUAL",
      "field": "occupancy_percent",
      "message": "Input should be less than or equal to 100"
    }
  ]
}
```

- Every error response returns the matching HTTP status code (never silently masked as HTTP `200` with placeholder values) and includes the `X-Request-ID` response header.
- Backward-compatible flat fields (`error_code`, `field`, `message`, `detail`, `http_status`, `errors`, `request_id`) are retained alongside `{success: false, error: {...}}`.

## Standardized HTTP Status Mapping

| HTTP Status | Default Error Code | Typical Cause | Headers |
| --- | --- | --- | --- |
| `400` | `BAD_REQUEST` | Malformed request body or invalid query parameter | `X-Request-ID` |
| `401` | `UNAUTHORIZED` | Missing, expired, or invalid JWT/cookie session | `X-Request-ID`, `WWW-Authenticate` |
| `403` | `FORBIDDEN` | Insufficient RBAC role permission, facility restriction, or CSRF failure | `X-Request-ID` |
| `404` | `NOT_FOUND` | Missing user, facility, action queue item, or chat session | `X-Request-ID` |
| `409` | `CONFLICT` | Duplicate facility, idempotency conflict, or optimistic lock mismatch | `X-Request-ID` |
| `422` | `VALIDATION_ERROR` | Pydantic schema or clinical domain validation failure | `X-Request-ID` |
| `429` | `RATE_LIMIT_EXCEEDED` | Login rate limit exceeded or bounded ML inference capacity saturated | `X-Request-ID`, `Retry-After` |
| `500` | `INTERNAL_SERVER_ERROR` | Unhandled internal service failure (sanitized generic message outward) | `X-Request-ID` |
| `502` | `BAD_GATEWAY` | ML model output validation failed (`ModelOutputValidationError`) | `X-Request-ID` |
| `503` | `SERVICE_UNAVAILABLE` | Database unavailable, shutdown draining, or upstream unreachable | `X-Request-ID`, `Retry-After` |
| `504` | `GATEWAY_TIMEOUT` | Inference execution exceeded timeout deadline (`InferenceTimeoutError`) | `X-Request-ID` |

## Security & Sensitive Data Redaction

Client-facing messages and detail items pass through strict server-side sanitization (`sanitize_error_message` in both services):
- Python stack traces (`Traceback (most recent call last):`, `File "...", line ...`)
- Database connection strings (`postgresql://...`, `sqlite:///...`, `mysql://...`, `redis://...`)
- Bearer tokens and JWTs (`Bearer ...`, `eyJ...`)
- Secret/environment variable values (`AUTH_JWT_SECRET`, `BACKEND_INTERNAL_AUTH_TOKEN`, `POSTGRES_PASSWORD`, `PASSWORD`, `SECRET`, `TOKEN`)
- Internal filesystem paths and model artifact filenames (`.pkl`, `.keras`, `.h5`, `.joblib`)

Full unhandled exceptions are logged securely server-side with `request_id` (`[req:<request_id>]`) while returning sanitized messages to callers.

## End-to-End Request Correlation (`X-Request-ID`)

1. **Frontend** (`src/services/api.js`, `src/services/apiError.js`): generates `fe-...` via `createRequestId()` and sends `X-Request-ID` on all REST, refresh, and chat calls.
2. **Chatbot** (`chatbot/main.py`, `chatbot/app/ml_service/backend_client.py`): `correlation_id_middleware` extracts/validates incoming `X-Request-ID` (or generates `cb-...`), binds it to `contextvars` + log records (`RequestIdLogFilter`), echoes it on `X-Request-ID` / `ChatResponse.request_id`, and forwards it to the ML backend.
3. **ML Backend** (`backend/main.py`, `backend/utils/request_context.py`): `correlation_id_middleware` binds incoming/generated `X-Request-ID`, injects it into `RequestIdLogFilter`, echoes it in response headers, and embeds it into every `StandardErrorResponse`.

## Frontend Outcome Distinction (`src/services/apiError.js`)

`classifyOperationalOutcome(payload, error)` and helper flags cleanly distinguish:
- **Invalid Request** (`400`/`422`, `isValidationError`)
- **Authentication / Permission / Rate Limit / Timeout / Unavailable** (`isAuthError`, `isPermissionError`, `isRateLimitError`, `isTimeout`, `isServiceUnavailable`, `isInternalError`)
- **Unavailable Model** (`isModelUnavailablePayload`: explicit `is_available: false` or `MISSING_HISTORY` in REAL mode when 168h observations are absent)
- **Partial Prediction** (`isPartialPredictionPayload`: overview `engine_status` contains both successful and degraded/timed-out engines)
