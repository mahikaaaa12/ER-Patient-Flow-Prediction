"""Shared request correlation IDs, sanitization, and canonical error envelopes for ERFlow Chatbot."""

from __future__ import annotations

import contextvars
import logging
import re
import uuid
from typing import Any, Dict, List, Optional

_REQUEST_ID_VAR: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "erflow_chatbot_request_id",
    default=None,
)

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")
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


def generate_request_id(prefix: str = "cb") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def normalize_request_id(candidate: Optional[str], *, prefix: str = "cb") -> str:
    if candidate:
        trimmed = str(candidate).strip()
        if _SAFE_REQ_ID_RE.match(trimmed):
            return trimmed
    return generate_request_id(prefix=prefix)


def get_request_id() -> Optional[str]:
    return _REQUEST_ID_VAR.get()


def set_request_id(request_id: Optional[str]) -> contextvars.Token:
    return _REQUEST_ID_VAR.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _REQUEST_ID_VAR.reset(token)


class RequestIdLogFilter(logging.Filter):
    """Inject active correlation request_id onto every chatbot log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


def default_error_code_for_status(http_status: int) -> str:
    return DEFAULT_HTTP_ERROR_CODES.get(int(http_status), f"HTTP_{int(http_status)}")


def sanitize_error_message(message: Optional[str], fallback: str = "An unexpected error occurred.") -> str:
    """Strip stack traces, filesystem/artifact paths, DSNs, secrets, and tokens from client messages."""
    if not message:
        return fallback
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
    return cleaned or fallback


def build_error_payload(
    *,
    error_code: str,
    field: str,
    message: str,
    http_status: int,
    errors: Optional[List[Dict[str, str]]] = None,
    request_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build canonical `{success: false, error: {...}}` + legacy flat aliases."""
    req_id = request_id or get_request_id() or generate_request_id(prefix="cb")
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
