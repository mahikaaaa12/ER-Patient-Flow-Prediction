"""Shared input/output validation and structured API error utilities for ERFlow."""

from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from .request_context import generate_request_id, get_request_id

def record_validation_failure_safe(model_key: str) -> None:
    """Record validation failure in monitoring telemetry without creating circular imports."""
    try:
        from ..services.monitoring_service import monitoring_service
        monitoring_service.record_validation_failure(model_key)
    except Exception:
        pass


VALID_TRENDS = {"Increasing", "Decreasing", "Stable"}
VALID_CROWDING_LEVELS = {"LOW", "MODERATE", "HIGH", "CRITICAL"}
VALID_SURGE_SEVERITIES = {"Low", "Moderate", "High"}
VALID_HORIZONS = {"24h", "7d", "30d"}
VALID_FORECAST_MODES = {"real", "demo"}

_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s'\"]+|/(?:[\w.\-]+/)+[\w.\-]+)")
_DSN_RE = re.compile(
    r"(?:postgres(?:ql)?(?:\+\w+)?|sqlite(?:\+\w+)?|mysql(?:\+\w+)?|redis|amqps?)://[^\s'\"]+",
    re.IGNORECASE,
)
_ARTIFACT_RE = re.compile(r"\b[\w.\-/\\]+?\.(?:keras|h5|pkl|joblib|pt|pth|onnx)\b", re.IGNORECASE)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
_SECRET_KV_RE = re.compile(
    r"\b(AUTH_JWT_SECRET|BACKEND_INTERNAL_AUTH_TOKEN|POSTGRES_PASSWORD|DATABASE_URL|"
    r"SECRET_KEY|JWT_SECRET|API_KEY|PASSWORD|PASSWD|SECRET|TOKEN)\s*([=:])\s*([^\s,;'\"]+)",
    re.IGNORECASE,
)
_TRACE_LINE_RE = re.compile(r'File\s+"[^"]+",\s+line\s+\d+.*', re.IGNORECASE)

DEFAULT_HTTP_ERROR_CODES: Dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMIT_EXCEEDED",
    500: "INTERNAL_SERVER_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}


def default_error_code_for_status(http_status: int) -> str:
    """Map standardized HTTP status codes to canonical error codes."""
    return DEFAULT_HTTP_ERROR_CODES.get(int(http_status), f"HTTP_{int(http_status)}")


def sanitize_error_message(message: str) -> str:
    """Strip stack traces, filesystem/artifact paths, DSNs, secrets, and tokens from error text."""
    if not message:
        return "An operational inference error occurred."
    cleaned = str(message).split("Traceback (most recent call last):")[0]
    cleaned = _TRACE_LINE_RE.sub("[internal-trace]", cleaned)
    cleaned = _DSN_RE.sub("[redacted-dsn]", cleaned)
    cleaned = _BEARER_RE.sub("Bearer [redacted-token]", cleaned)
    cleaned = _JWT_RE.sub("[redacted-token]", cleaned)
    cleaned = _SECRET_KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", cleaned)
    cleaned = _PATH_RE.sub("[internal-path]", cleaned)
    cleaned = _ARTIFACT_RE.sub("[model-artifact]", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > 280:
        cleaned = cleaned[:277] + "..."
    return cleaned or "An operational inference error occurred."


class StructuredValidationError(ValueError):
    """Structured client-input validation exception mapped to HTTP 422/400."""

    def __init__(
        self,
        error_code: str,
        field: str,
        message: str,
        http_status: int = 422,
        errors: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        self.error_code = error_code
        self.field = field
        self.message = sanitize_error_message(message)
        self.http_status = http_status
        self.errors = errors or [
            {"error_code": error_code, "field": field, "message": self.message}
        ]
        super().__init__(self.message)


def require_explicit_operational_inputs(state: Any, required_fields: Sequence[str]) -> None:
    """Reject aggregate REAL inference when critical values would come from schema defaults."""
    supplied = getattr(state, "model_fields_set", set())
    missing = sorted(set(required_fields) - set(supplied))
    if not missing:
        return
    details = [
        {"error_code": "MISSING_OPERATIONAL_INPUTS", "field": field, "message": f"Supply an observed value for {field}."}
        for field in missing
    ]
    raise StructuredValidationError(
        "MISSING_OPERATIONAL_INPUTS",
        "operational_state",
        "The dashboard overview requires explicit current operational inputs; schema defaults cannot be used for REAL inference.",
        errors=details,
    )


class ModelOutputValidationError(RuntimeError):
    """Raised when an ML model returns mathematically invalid or out-of-contract output."""

    def __init__(
        self,
        model_key: str,
        error_code: str,
        field: str,
        message: str,
        http_status: int = 502,
    ) -> None:
        self.model_key = model_key
        self.error_code = error_code
        self.field = field
        self.message = sanitize_error_message(message)
        self.http_status = http_status
        super().__init__(self.message)


def build_structured_error_payload(
    *,
    error_code: str,
    field: str,
    message: str,
    http_status: int,
    errors: Optional[List[Dict[str, str]]] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build unified, backward-compatible canonical JSON error envelope without internal leaks."""
    req_id = request_id or get_request_id() or generate_request_id(prefix="req")
    safe_msg = sanitize_error_message(message)
    normalized_items: List[Dict[str, str]] = []
    for item in (errors or [{"code": error_code, "error_code": error_code, "field": field, "message": safe_msg}]):
        item_code = str(item.get("code") or item.get("error_code") or error_code)
        item_field = str(item.get("field") or field or "request")
        item_msg = sanitize_error_message(str(item.get("message") or safe_msg))
        normalized_items.append({
            "code": item_code,
            "error_code": item_code,
            "field": item_field,
            "message": item_msg,
        })

    return {
        "success": False,
        "error": {
            "code": error_code,
            "message": safe_msg,
            "details": normalized_items,
            "request_id": req_id,
            "status": int(http_status),
            "field": field,
        },
        "error_code": error_code,
        "field": field,
        "message": safe_msg,
        "detail": safe_msg,
        "http_status": int(http_status),
        "request_id": req_id,
        "errors": normalized_items,
    }


def validate_finite_number(val: Any, field_name: str, allow_none: bool = False) -> Optional[float]:
    """Validate finite numeric value, explicitly rejecting booleans, NaN, and Inf."""
    if val is None:
        if allow_none:
            return None
        raise StructuredValidationError("NULL_FIELD_NOT_ALLOWED", field_name, f"Field '{field_name}' cannot be null.")
    if isinstance(val, bool):
        raise StructuredValidationError("INVALID_TYPE", field_name, f"Field '{field_name}' must be a number, not boolean.")
    try:
        num = float(val)
    except (TypeError, ValueError):
        raise StructuredValidationError("INVALID_TYPE", field_name, f"Field '{field_name}' must be a valid number.")
    if not math.isfinite(num):
        raise StructuredValidationError("NON_FINITE_VALUE", field_name, f"Field '{field_name}' must be a finite number (no NaN or Infinity).")
    return num


def validate_iso_timestamp(ts: str, field_name: str = "observation_timestamp") -> str:
    """Validate ISO-8601 timestamp string."""
    if not isinstance(ts, str) or not ts.strip():
        raise StructuredValidationError("INVALID_TIMESTAMP", field_name, f"Field '{field_name}' must be a non-empty ISO-8601 timestamp string.")
    normalized = ts.strip().replace("Z", "+00:00")
    try:
        datetime.fromisoformat(normalized)
    except ValueError:
        raise StructuredValidationError("INVALID_TIMESTAMP", field_name, f"Field '{field_name}' is not a valid ISO-8601 timestamp.")
    return ts.strip()


def validate_horizon_param(horizon: Optional[str]) -> str:
    """Validate deep-learning query horizon parameter strictly."""
    if horizon is None or not isinstance(horizon, str) or not horizon.strip():
        raise StructuredValidationError("INVALID_HORIZON", "horizon", "Query parameter 'horizon' must be one of: 24h, 7d, 30d.")
    normalized = horizon.strip().lower()
    if normalized not in VALID_HORIZONS:
        raise StructuredValidationError("INVALID_HORIZON", "horizon", f"Unsupported horizon '{horizon}'. Expected one of: 24h, 7d, 30d.")
    return normalized


def validate_forecast_mode_param(mode: Optional[str]) -> str:
    """Validate deep-learning forecast mode strictly."""
    if mode is None or not isinstance(mode, str) or not mode.strip():
        raise StructuredValidationError("INVALID_FORECAST_MODE", "mode", "Query parameter 'mode' must be 'real' or 'demo'.")
    normalized = mode.strip().lower()
    if normalized not in VALID_FORECAST_MODES:
        raise StructuredValidationError("INVALID_FORECAST_MODE", "mode", f"Unsupported mode '{mode}'. Expected 'real' or 'demo'.")
    return normalized


def validate_waiting_time_outputs(
    pred_raw: float,
    pred_1h_raw: float,
    pred_peak_raw: float,
    offset: float = 43.35,
) -> tuple[float, float, float]:
    """Validate regressor outputs before returning; never mask NaN/Inf or severe divergence."""
    model_key = "waiting_time_model"
    for fname, raw_val in (
        ("waiting_time_minutes", pred_raw),
        ("predicted_1h", pred_1h_raw),
        ("predicted_peak", pred_peak_raw),
    ):
        if raw_val is None or not math.isfinite(float(raw_val)):
            record_validation_failure_safe(model_key)
            raise ModelOutputValidationError(
                model_key,
                "NON_FINITE_MODEL_OUTPUT",
                fname,
                f"Waiting-time model produced non-finite output for '{fname}'.",
            )

    w_cur = round(float(pred_raw) + offset, 1)
    w_1h = round(float(pred_1h_raw) + offset, 1)
    w_peak = round(float(pred_peak_raw) + offset, 1)

    if w_cur < -10.0 or w_1h < -10.0 or w_peak < -10.0:
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "IMPOSSIBLE_MODEL_OUTPUT",
            "waiting_time_minutes",
            "Waiting-time regressor produced an implausibly negative estimate.",
        )

    # Residual linear un-centering at boundary extreme empty ER states can yield small values in [-10, 0)
    if w_cur < 0.0 or w_1h < 0.0 or w_peak < 0.0:
        record_validation_failure_safe(model_key)
        w_cur = max(0.0, w_cur)
        w_1h = max(0.0, w_1h)
        w_peak = max(0.0, w_peak)

    w_peak = max(w_cur, w_peak)
    return w_cur, w_1h, w_peak


def validate_crowding_outputs(
    pred_label: str,
    classes: Sequence[str],
    probs_arr: np.ndarray,
) -> tuple[str, Dict[str, float], int]:
    """Validate XGBoost classifier class labels and normalized probability vector."""
    model_key = "crowding_model"
    display_level = str(pred_label).strip().upper()
    if display_level not in VALID_CROWDING_LEVELS:
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "INVALID_CLASS_LABEL",
            "crowding_level",
            f"Classifier returned unsupported crowding class '{pred_label}'.",
        )

    probs = np.asarray(probs_arr, dtype=np.float64)
    if probs.ndim != 1 or len(probs) != len(classes) or len(probs) == 0:
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "INVALID_OUTPUT_SHAPE",
            "probabilities",
            "Classifier probability vector shape does not match class labels.",
        )
    if not np.all(np.isfinite(probs)) or np.any(probs < 0.0) or np.any(probs > 1.0 + 1e-6):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "INVALID_PROBABILITY_VALUE",
            "probabilities",
            "Classifier probability vector contains non-finite or out-of-range values.",
        )
    prob_sum = float(np.sum(probs))
    if not (0.95 <= prob_sum <= 1.05):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "INVALID_PROBABILITY_DISTRIBUTION",
            "probabilities",
            f"Classifier probabilities do not sum to 1.0 (sum={prob_sum:.4f}).",
        )

    prob_dict = {str(cls_name): round(float(prob), 4) for cls_name, prob in zip(classes, probs)}
    weight_map = {"Low": 20, "Moderate": 50, "High": 80, "Critical": 100}
    raw_score = sum(prob_dict.get(k, 0.0) * weight_map.get(k, 50) for k in weight_map)
    if not math.isfinite(raw_score):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "NON_FINITE_MODEL_OUTPUT",
            "crowding_score",
            "Computed crowding score is non-finite.",
        )
    score = int(round(raw_score))
    if not (0 <= score <= 100):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "OUT_OF_RANGE_OUTPUT",
            "crowding_score",
            f"Computed crowding score {score} is outside [0, 100].",
        )
    return display_level, prob_dict, score


def validate_lstm_horizon_outputs(unscaled_preds: np.ndarray) -> tuple[float, float, float, float]:
    """Validate direct 4-horizon LSTM output vector without silently hiding non-finite/negative failures."""
    model_key = "patient_volume_model"
    arr = np.asarray(unscaled_preds, dtype=np.float64).reshape(-1)
    if len(arr) != 4 or not np.all(np.isfinite(arr)):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "INVALID_LSTM_OUTPUT",
            "horizons",
            "LSTM forecasting model produced missing dimensions or non-finite predictions.",
        )
    if np.any(arr < -1.0):
        record_validation_failure_safe(model_key)
        raise ModelOutputValidationError(
            model_key,
            "NEGATIVE_FORECAST_OUTPUT",
            "horizons",
            "LSTM model produced negative cumulative arrival predictions.",
        )

    p1 = round(max(0.0, float(arr[0])), 1)
    p3 = round(max(p1, float(arr[1])), 1)
    p6 = round(max(p3, float(arr[2])), 1)
    p24 = round(max(p6, float(arr[3])), 1)
    return p1, p3, p6, p24


def validate_coverage_level_param(coverage_level: Optional[float]) -> float:
    """Validate requested forecast prediction-interval coverage level (0.80, 0.90, 0.95)."""
    if coverage_level is None:
        return 0.90
    try:
        val = float(coverage_level)
    except (TypeError, ValueError) as exc:
        raise StructuredValidationError(
            "INVALID_COVERAGE_LEVEL",
            "coverage_level",
            f"Invalid coverage_level '{coverage_level}'. Supported values are 0.80, 0.90, 0.95.",
            http_status=422,
        ) from exc
    for supported in (0.80, 0.90, 0.95):
        if abs(val - supported) < 1e-6:
            return supported
    raise StructuredValidationError(
        "INVALID_COVERAGE_LEVEL",
        "coverage_level",
        f"Unsupported coverage_level '{coverage_level}'. Supported calibrated levels are 0.80, 0.90, 0.95.",
        http_status=422,
    )
