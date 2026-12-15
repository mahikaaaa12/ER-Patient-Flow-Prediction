"""Internal HTTP client for delegating ML inference cleanly to the authoritative ERFlow ML Backend."""

from __future__ import annotations

import logging
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.core.error_handling import get_request_id, normalize_request_id, sanitize_error_message

logger = logging.getLogger("chatbot.backend_client")

RETRYABLE_STATUS_CODES = {502, 503, 504}
NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404, 409, 422, 429}

HOSPITAL_STATE_FIELDS = {
    "hour_of_day",
    "day_of_week",
    "is_weekend",
    "month",
    "season",
    "time_period",
    "arrival_rate",
    "available_beds",
    "available_doctors",
    "available_nurses",
    "patients_waiting",
    "severity_level",
    "occupancy_percent",
    "total_beds",
    "waiting_time_minutes",
    "recent_arrival_history",
    "arrival_observations",
    "observation_timestamp",
    "forecast_mode",
    "facility_id",
}


def _sanitize_text(text: Optional[str]) -> str:
    return sanitize_error_message(text, fallback="Backend prediction service error.")


def is_timestamp_stale(iso_timestamp: Optional[str], max_age_seconds: Optional[int] = None) -> bool:
    """Return True if a prediction timestamp exists and is older than the configured staleness threshold."""
    if not iso_timestamp:
        return False
    limit = max_age_seconds if max_age_seconds is not None else settings.PREDICTION_STALE_SECONDS
    try:
        parsed = datetime.fromisoformat(str(iso_timestamp).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - parsed).total_seconds()
        return age > float(limit)
    except (ValueError, TypeError):
        return False


def build_hospital_state_payload(
    features: Optional[Dict[str, Any]] = None,
    *,
    day_of_week: Optional[Any] = None,
    historical_patient_count: Optional[int] = None,
    triage_level: Optional[str] = None,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Map chatbot features/context into a valid backend HospitalState dictionary without inventing thresholds."""
    raw = dict(features or {})
    payload: Dict[str, Any] = {}

    for key in HOSPITAL_STATE_FIELDS:
        if key in raw and raw[key] is not None:
            payload[key] = raw[key]

    if "day_of_week" not in payload and day_of_week is not None:
        if isinstance(day_of_week, int) and 0 <= day_of_week <= 6:
            payload["day_of_week"] = day_of_week
        elif isinstance(day_of_week, str):
            day_map = {
                "monday": 0, "mon": 0, "tuesday": 1, "tue": 1,
                "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
                "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
                "sunday": 6, "sun": 6,
            }
            low = day_of_week.strip().lower()
            if low in day_map:
                payload["day_of_week"] = day_map[low]
            elif low.isdigit() and 0 <= int(low) <= 6:
                payload["day_of_week"] = int(low)

    if "arrival_rate" not in payload and historical_patient_count is not None:
        payload["arrival_rate"] = float(historical_patient_count)

    if "severity_level" not in payload and triage_level is not None:
        triage_map = {
            "resuscitation": 5.0,
            "critical": 5.0,
            "emergent": 4.0,
            "urgent": 3.0,
            "standard": 3.0,
            "less urgent": 2.0,
            "non-urgent": 1.0,
        }
        low_t = str(triage_level).strip().lower()
        if low_t in triage_map:
            payload["severity_level"] = triage_map[low_t]
        else:
            try:
                payload["severity_level"] = float(low_t)
            except ValueError:
                pass

    if mode is not None and "forecast_mode" not in payload:
        payload["forecast_mode"] = str(mode).strip().lower()

    return payload


@dataclass
class BackendCallResult:
    """Normalized internal HTTP response wrapper from the authoritative ML backend."""

    ok: bool
    status_code: Optional[int]
    request_id: str
    data: Optional[Dict[str, Any]] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    validation_failed: bool = False
    is_auth_error: bool = False
    is_permission_error: bool = False
    is_timeout: bool = False
    is_unavailable: bool = False
    latency_ms: float = 0.0


class BackendAPIClient:
    """Resilient HTTP client consuming ERFlow ML Backend endpoints with timeouts, correlation IDs, and error normalization."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        connect_timeout: Optional[float] = None,
        read_timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        internal_token: Optional[str] = None,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._explicit_base_url = base_url.rstrip("/") if base_url else None
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._max_retries = max_retries
        self._explicit_token = internal_token
        self._transport = transport
        self._sleep_fn = sleep_fn or time.sleep
        self._loopback_base_cache: Dict[str, str] = {}

    def _candidate_base_urls(self) -> List[str]:
        configured = self.base_url
        if self._transport is not None or not configured:
            return [configured]

        try:
            parsed = urlparse(configured)
        except Exception:
            return [configured]

        if parsed.scheme != "http" or (parsed.hostname or "").lower() != "localhost":
            return [configured]

        ipv4_base = configured.replace("://localhost", "://127.0.0.1", 1)
        if ipv4_base == configured:
            return [configured]

        preferred = self._loopback_base_cache.get(configured)
        if preferred == ipv4_base:
            return [ipv4_base, configured]
        if preferred == configured:
            return [configured, ipv4_base]
        # On Windows, socket.getaddrinfo("localhost") orders IPv6 ::1 before IPv4 127.0.0.1,
        # adding ~2s SYN-refused latency per connection when Uvicorn binds IPv4 only.
        return [ipv4_base, configured] if os.name == "nt" else [configured, ipv4_base]

    @property
    def base_url(self) -> str:
        return (self._explicit_base_url or settings.effective_backend_url).rstrip("/")

    @property
    def connect_timeout(self) -> float:
        return self._connect_timeout if self._connect_timeout is not None else settings.BACKEND_CONNECT_TIMEOUT_SECONDS

    @property
    def read_timeout(self) -> float:
        return self._read_timeout if self._read_timeout is not None else settings.BACKEND_READ_TIMEOUT_SECONDS

    @property
    def max_retries(self) -> int:
        return self._max_retries if self._max_retries is not None else settings.BACKEND_MAX_RETRIES

    def set_transport(self, transport: Optional[httpx.BaseTransport]) -> None:
        """Override httpx transport (primarily for isolated integration testing without network sockets)."""
        self._transport = transport

    def set_base_url(self, base_url: Optional[str]) -> None:
        """Override configured backend base URL."""
        self._explicit_base_url = base_url.rstrip("/") if base_url else None

    def _build_headers(self, request_id: str) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-Request-ID": request_id,
        }
        token = self._explicit_token or settings.BACKEND_INTERNAL_AUTH_TOKEN
        if token:
            headers["X-Internal-Service-Token"] = token

        try:
            from app.core.auth import get_forwarded_user_context
            user_token, user_id = get_forwarded_user_context()
            if user_id:
                headers["X-Forwarded-User-Id"] = user_id
            if user_token:
                headers["Authorization"] = f"Bearer {user_token}"
        except Exception:
            pass

        return headers

    @staticmethod
    def _is_loopback_url(url: str) -> bool:
        try:
            host = (urlparse(url).hostname or "").strip().lower()
            return host in {"localhost", "127.0.0.1", "::1"}
        except Exception:
            return False

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        correlation_id: Optional[str] = None,
        allow_retry: bool = True,
    ) -> BackendCallResult:
        req_id = normalize_request_id(correlation_id or get_request_id(), prefix="cb")
        timeout = httpx.Timeout(
            timeout=self.read_timeout,
            connect=self.connect_timeout,
            read=self.read_timeout,
            write=self.read_timeout,
        )
        attempts = (self.max_retries + 1) if allow_retry else 1
        started = time.perf_counter()
        last_error: Optional[BackendCallResult] = None

        for attempt in range(attempts):
            candidate_urls = self._candidate_base_urls()
            response = None
            last_exc: Optional[Exception] = None
            used_base_url = candidate_urls[0]

            for candidate_base in candidate_urls:
                client_kwargs: Dict[str, Any] = {
                    "base_url": candidate_base,
                    "timeout": timeout,
                }
                if self._transport is not None:
                    client_kwargs["transport"] = self._transport
                elif self._is_loopback_url(candidate_base):
                    # Never route local loopback service-to-service traffic through HTTP(S)_PROXY
                    client_kwargs["trust_env"] = False

                try:
                    with httpx.Client(**client_kwargs) as client:
                        response = client.request(
                            method=method,
                            url=path,
                            json=json_body,
                            params=params,
                            headers=self._build_headers(req_id),
                        )
                    used_base_url = candidate_base
                    if len(candidate_urls) > 1:
                        self._loopback_base_cache[self.base_url] = candidate_base
                    last_exc = None
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout) as conn_exc:
                    last_exc = conn_exc
                    if self._loopback_base_cache.get(self.base_url) == candidate_base:
                        self._loopback_base_cache.pop(self.base_url, None)
                    continue
                except httpx.TimeoutException as timeout_exc:
                    last_exc = timeout_exc
                    break
                except httpx.HTTPError as http_exc:
                    last_exc = http_exc
                    break

            if response is not None:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

                if 200 <= response.status_code < 300:
                    try:
                        payload = response.json()
                    except ValueError:
                        return BackendCallResult(
                            ok=False,
                            status_code=response.status_code,
                            request_id=req_id,
                            error_code="BACKEND_INVALID_RESPONSE",
                            error_message="Backend returned non-JSON response payload.",
                            is_unavailable=True,
                            latency_ms=elapsed_ms,
                        )
                    logger.info(
                        "[BackendClient] %s %s status=%s request_id=%s latency_ms=%.2f target=%s",
                        method,
                        path,
                        response.status_code,
                        req_id,
                        elapsed_ms,
                        used_base_url,
                    )
                    return BackendCallResult(
                        ok=True,
                        status_code=response.status_code,
                        request_id=req_id,
                        data=payload if isinstance(payload, dict) else {"result": payload},
                        latency_ms=elapsed_ms,
                    )

                err_data: Dict[str, Any] = {}
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        err_data = parsed
                except ValueError:
                    pass

                nested_err = err_data.get("error") if isinstance(err_data.get("error"), dict) else {}
                err_code = str(
                    nested_err.get("code")
                    or err_data.get("error_code")
                    or f"BACKEND_HTTP_{response.status_code}"
                )
                err_msg = _sanitize_text(
                    nested_err.get("message")
                    or err_data.get("message")
                    or err_data.get("detail")
                    or response.reason_phrase
                )
                resp_req_id = str(
                    nested_err.get("request_id")
                    or err_data.get("request_id")
                    or response.headers.get("X-Request-ID")
                    or req_id
                )
                is_val_err = response.status_code in (400, 422)
                is_auth_err = response.status_code == 401
                is_perm_err = response.status_code == 403

                result = BackendCallResult(
                    ok=False,
                    status_code=response.status_code,
                    request_id=resp_req_id,
                    data=err_data or None,
                    error_code=err_code,
                    error_message=err_msg,
                    validation_failed=is_val_err,
                    is_auth_error=is_auth_err,
                    is_permission_error=is_perm_err,
                    is_unavailable=not (is_val_err or is_auth_err or is_perm_err),
                    latency_ms=elapsed_ms,
                )

                if response.status_code in NON_RETRYABLE_STATUS_CODES or response.status_code not in RETRYABLE_STATUS_CODES:
                    logger.warning(
                        "[BackendClient] Non-retryable error %s %s status=%s code=%s request_id=%s",
                        method,
                        path,
                        response.status_code,
                        err_code,
                        req_id,
                    )
                    return result

                last_error = result
            elif isinstance(last_exc, httpx.TimeoutException):
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                logger.warning(
                    "[BackendClient] Timeout %s %s attempt=%d/%d request_id=%s",
                    method,
                    path,
                    attempt + 1,
                    attempts,
                    req_id,
                )
                last_error = BackendCallResult(
                    ok=False,
                    status_code=504,
                    request_id=req_id,
                    error_code="BACKEND_TIMEOUT",
                    error_message="ML prediction backend request timed out.",
                    is_timeout=True,
                    is_unavailable=True,
                    latency_ms=elapsed_ms,
                )
            else:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                logger.warning(
                    "[BackendClient] Transport error %s %s attempt=%d/%d request_id=%s",
                    method,
                    path,
                    attempt + 1,
                    attempts,
                    req_id,
                )
                last_error = BackendCallResult(
                    ok=False,
                    status_code=503,
                    request_id=req_id,
                    error_code="BACKEND_UNAVAILABLE",
                    error_message="Unable to reach the ML prediction backend service.",
                    is_unavailable=True,
                    latency_ms=elapsed_ms,
                )

            if attempt < attempts - 1:
                self._sleep_fn(min(0.25 * (2 ** attempt), 1.0))

        return last_error or BackendCallResult(
            ok=False,
            status_code=503,
            request_id=req_id,
            error_code="BACKEND_UNAVAILABLE",
            error_message="ML prediction backend service is unavailable.",
            is_unavailable=True,
        )

    def check_health(self, correlation_id: Optional[str] = None) -> BackendCallResult:
        return self._request("GET", "/api/health", correlation_id=correlation_id, allow_retry=False)

    def introspect_access_token(
        self,
        token: str,
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request(
            "POST",
            "/api/internal/auth/introspect",
            json_body={"token": token},
            correlation_id=correlation_id,
            allow_retry=False,
        )

    def predict_waiting_time(
        self,
        hospital_state: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request("POST", "/api/predict/waiting-time", json_body=hospital_state, correlation_id=correlation_id)

    def predict_crowding_risk(
        self,
        hospital_state: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request("POST", "/api/predict/crowding-risk", json_body=hospital_state, correlation_id=correlation_id)

    def predict_flow_pattern(
        self,
        hospital_state: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request("POST", "/api/patterns/flow", json_body=hospital_state, correlation_id=correlation_id)

    def detect_surge(
        self,
        hospital_state: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request("POST", "/api/surge/detect", json_body=hospital_state, correlation_id=correlation_id)

    def forecast_arrivals(
        self,
        hospital_state: Dict[str, Any],
        *,
        horizon: str = "24h",
        mode: str = "real",
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request(
            "POST",
            "/api/forecast/arrivals",
            json_body=hospital_state,
            params={"horizon": horizon, "mode": mode},
            correlation_id=correlation_id,
        )

    def get_dashboard_overview(
        self,
        hospital_state: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        return self._request("POST", "/api/dashboard/overview", json_body=hospital_state, correlation_id=correlation_id)

    def analyze_operations(
        self,
        hospital_state: Dict[str, Any],
        overview_predictions: Optional[Dict[str, Any]] = None,
        correlation_id: Optional[str] = None,
    ) -> BackendCallResult:
        if overview_predictions is not None:
            body: Dict[str, Any] = {
                "hospital_state": hospital_state,
                "predictions": overview_predictions,
            }
        else:
            body = hospital_state
        return self._request("POST", "/api/orchestrator/analyze", json_body=body, correlation_id=correlation_id)


# Shared internal backend client singleton
backend_client = BackendAPIClient()
