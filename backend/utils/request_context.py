"""Request correlation ID context propagation and structured logging filter for ERFlow."""

from __future__ import annotations

import contextvars
import logging
import re
import uuid
from typing import Optional

_REQUEST_ID_VAR: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "erflow_request_id",
    default=None,
)

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{4,64}$")


def generate_request_id(prefix: str = "req") -> str:
    """Generate a compact unique correlation ID."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def normalize_request_id(candidate: Optional[str], *, prefix: str = "req") -> str:
    """Validate an incoming X-Request-ID header value or generate a safe fallback."""
    if candidate:
        trimmed = str(candidate).strip()
        if _SAFE_REQ_ID_RE.match(trimmed):
            return trimmed
    return generate_request_id(prefix=prefix)


def get_request_id() -> Optional[str]:
    """Return the active request correlation ID for the current execution context."""
    return _REQUEST_ID_VAR.get()


def set_request_id(request_id: Optional[str]) -> contextvars.Token:
    """Bind request_id to the current asyncio/thread context."""
    return _REQUEST_ID_VAR.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    """Restore previous request correlation ID."""
    _REQUEST_ID_VAR.reset(token)


class RequestIdLogFilter(logging.Filter):
    """Inject current correlation request_id onto every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True
