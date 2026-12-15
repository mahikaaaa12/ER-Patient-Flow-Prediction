"""Environment-driven security and cookie configuration for ERFlow authentication."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from typing import Optional

ACCESS_COOKIE_NAME = "erflow_access_token"
REFRESH_COOKIE_NAME = "erflow_refresh_token"
CSRF_COOKIE_NAME = "erflow_csrf_token"

JWT_ISSUER = "erflow.auth"
JWT_AUDIENCE = "erflow.services"
JWT_ALGORITHM = "HS256"

# Lazily generated only in explicit non-production runs when AUTH_JWT_SECRET is unset;
# never a static literal in source code.
_EPHEMERAL_DEV_SECRET: Optional[str] = None


class AuthConfigurationError(RuntimeError):
    """Raised when required production authentication secrets or configuration are missing."""


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    val = int(raw)
    return max(minimum, val)


def _current_env() -> str:
    return (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "development").strip().lower()


def resolve_jwt_secret() -> str:
    """Resolve JWT signing key strictly from environment, failing fast in production if missing."""
    global _EPHEMERAL_DEV_SECRET
    raw = (os.getenv("AUTH_JWT_SECRET") or os.getenv("ERFLOW_AUTH_SECRET_KEY") or "").strip()
    if raw:
        if len(raw) < 32 and _current_env() in ("production", "staging"):
            raise AuthConfigurationError("AUTH_JWT_SECRET must be at least 32 characters in staging/production.")
        return raw

    if _current_env() in ("production", "staging"):
        raise AuthConfigurationError(
            "AUTH_JWT_SECRET is not set. Configure a cryptographically strong signing secret via environment variables."
        )

    if _EPHEMERAL_DEV_SECRET is None:
        _EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)
    return _EPHEMERAL_DEV_SECRET


def resolve_internal_service_token() -> Optional[str]:
    """Resolve server-to-server internal service authentication token from environment."""
    raw = (os.getenv("BACKEND_INTERNAL_AUTH_TOKEN") or os.getenv("INTERNAL_SERVICE_TOKEN") or "").strip()
    return raw or None


@dataclass(frozen=True)
class AuthConfig:
    jwt_secret: str
    internal_service_token: Optional[str]
    access_token_ttl_seconds: int
    refresh_token_ttl_seconds: int
    registration_enabled: bool
    cookie_secure: bool
    cookie_samesite: str
    cookie_domain: Optional[str]
    login_rate_limit_max_attempts: int
    login_rate_limit_window_seconds: int
    environment: str


def get_auth_config() -> AuthConfig:
    """Load current authentication configuration cleanly from environment variables."""
    env = _current_env()
    is_prod_like = env in ("production", "staging")
    samesite = (os.getenv("AUTH_COOKIE_SAMESITE") or ("none" if _env_bool("AUTH_COOKIE_CROSS_SITE", False) else "lax")).strip().lower()
    if samesite not in ("lax", "strict", "none"):
        samesite = "lax"
    cookie_secure = _env_bool("AUTH_COOKIE_SECURE", is_prod_like or samesite == "none")

    return AuthConfig(
        jwt_secret=resolve_jwt_secret(),
        internal_service_token=resolve_internal_service_token(),
        access_token_ttl_seconds=_env_int("AUTH_ACCESS_TOKEN_TTL_SECONDS", 900, minimum=5),
        refresh_token_ttl_seconds=_env_int("AUTH_REFRESH_TOKEN_TTL_SECONDS", 604800, minimum=10),
        registration_enabled=_env_bool("AUTH_REGISTRATION_ENABLED", not is_prod_like),
        cookie_secure=cookie_secure,
        cookie_samesite=samesite,
        cookie_domain=(os.getenv("AUTH_COOKIE_DOMAIN") or "").strip() or None,
        login_rate_limit_max_attempts=_env_int("AUTH_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 5, minimum=1),
        login_rate_limit_window_seconds=_env_int("AUTH_LOGIN_RATE_LIMIT_WINDOW_SECONDS", 60, minimum=1),
        environment=env,
    )
