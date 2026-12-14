"""Thread-safe sliding-window rate limiter protecting authentication endpoints."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

from .config import get_auth_config


class RateLimitExceededError(Exception):
    """Raised when too many authentication attempts occur within the configured window."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"Too many authentication attempts. Please retry in {self.retry_after_seconds} seconds."
        )


class SlidingWindowRateLimiter:
    """In-memory per-process sliding-window rate limiter keyed by client IP and identifier."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: Dict[Tuple[str, str], Deque[float]] = {}

    def _prune_old(self, bucket: Deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_allowed(self, client_ip: str, identifier: Optional[str] = None) -> None:
        """Raise RateLimitExceededError if current attempt budget is exhausted."""
        cfg = get_auth_config()
        window = float(cfg.login_rate_limit_window_seconds)
        limit = int(cfg.login_rate_limit_max_attempts)
        now = time.monotonic()
        cutoff = now - window

        keys = [("ip", client_ip or "unknown")]
        if identifier:
            keys.append(("principal", f"{client_ip or 'unknown'}::{identifier.strip().lower()}"))

        with self._lock:
            for key in keys:
                bucket = self._attempts.get(key)
                if not bucket:
                    continue
                self._prune_old(bucket, cutoff)
                if len(bucket) >= limit:
                    retry_after = math.ceil((bucket[0] + window) - now)
                    raise RateLimitExceededError(max(1, retry_after))

    def record_failure(self, client_ip: str, identifier: Optional[str] = None) -> None:
        """Record a failed authentication attempt inside the sliding window."""
        cfg = get_auth_config()
        window = float(cfg.login_rate_limit_window_seconds)
        now = time.monotonic()
        cutoff = now - window

        keys = [("ip", client_ip or "unknown")]
        if identifier:
            keys.append(("principal", f"{client_ip or 'unknown'}::{identifier.strip().lower()}"))

        with self._lock:
            for key in keys:
                bucket = self._attempts.setdefault(key, deque())
                self._prune_old(bucket, cutoff)
                bucket.append(now)

    def reset(self, client_ip: Optional[str] = None, identifier: Optional[str] = None) -> None:
        """Clear recorded failures for an IP/principal after valid login or during test setup."""
        with self._lock:
            if client_ip is None and identifier is None:
                self._attempts.clear()
                return
            if identifier and client_ip:
                self._attempts.pop(("principal", f"{client_ip}::{identifier.strip().lower()}"), None)
            if client_ip:
                self._attempts.pop(("ip", client_ip), None)


login_rate_limiter = SlidingWindowRateLimiter()
