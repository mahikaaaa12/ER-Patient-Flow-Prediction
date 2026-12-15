"""Authentication, RBAC permission, CSRF, and facility-scope verification for the Chatbot microservice."""

from __future__ import annotations

import contextvars
import hmac
import logging
import os
import secrets
from dataclasses import dataclass, field
from typing import Callable, Optional, Tuple

import jwt
from fastapi import Depends, HTTPException, Request, status

from app.core.config import settings
from app.core.error_handling import build_error_payload
from app.ml_service.backend_client import backend_client

logger = logging.getLogger("chatbot.auth")

ACCESS_COOKIE_NAME = "erflow_access_token"
CSRF_COOKIE_NAME = "erflow_csrf_token"
JWT_ISSUER = "erflow.auth"
JWT_AUDIENCE = "erflow.services"
JWT_ALGORITHM = "HS256"
SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS"}

_ROLE_ALIASES = {
    "SUPER_ADMIN": "SUPER_ADMIN",
    "ADMINISTRATOR": "SUPER_ADMIN",
    "ADMIN": "SUPER_ADMIN",
    "HOSPITAL_ADMIN": "HOSPITAL_ADMIN",
    "HOSPITAL_ADMINISTRATOR": "HOSPITAL_ADMIN",
    "ER_MANAGER": "ER_MANAGER",
    "MANAGER": "ER_MANAGER",
    "DOCTOR": "DOCTOR",
    "PHYSICIAN": "DOCTOR",
    "NURSE": "NURSE",
    "CHARGE_NURSE": "NURSE",
    "CLINICIAN": "NURSE",
    "DATA_ANALYST": "DATA_ANALYST",
    "ANALYST": "DATA_ANALYST",
    "VIEWER": "VIEWER",
    "USER": "VIEWER",
}

# Fallback matrix mirroring backend/auth/rbac.py for standalone chatbot container runtime
_ROLE_PERMISSIONS = {
    "SUPER_ADMIN": frozenset({
        "users:manage", "roles:assign", "hospital_admins:assign",
        "facilities:read", "facilities:configure",
        "system_settings:manage", "monitoring:admin_view", "monitoring:view",
        "dashboard:view", "forecast:view", "flow_patterns:view", "simulator:use",
        "predictions:read", "surge:view", "surge:acknowledge",
        "recommendations:review", "reports:view", "action_queue:view",
        "action_queue:create", "action_queue:acknowledge", "action_queue:manage",
        "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "HOSPITAL_ADMIN": frozenset({
        "users:manage", "roles:assign",
        "dashboard:view", "forecast:view", "history:ingest", "flow_patterns:view", "simulator:use",
        "facilities:read", "facilities:configure",
        "predictions:read", "surge:view", "surge:acknowledge", "recommendations:review",
        "action_queue:view", "reports:view", "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "ER_MANAGER": frozenset({
        "dashboard:view", "forecast:view", "history:ingest", "flow_patterns:view", "simulator:use",
        "facilities:read", "predictions:read",
        "surge:view", "surge:acknowledge", "recommendations:review",
        "monitoring:view", "action_queue:view", "action_queue:create",
        "action_queue:acknowledge", "action_queue:manage", "reports:view",
        "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "DOCTOR": frozenset({
        "dashboard:view", "forecast:view", "facilities:read", "predictions:read",
        "surge:view", "surge:acknowledge", "recommendations:review",
        "action_queue:view", "action_queue:acknowledge", "reports:view",
        "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "NURSE": frozenset({
        "dashboard:view", "forecast:view", "flow_patterns:view", "facilities:read", "predictions:read",
        "surge:view", "surge:acknowledge", "recommendations:review",
        "action_queue:view", "action_queue:create", "action_queue:acknowledge",
        "action_queue:manage", "reports:view", "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "DATA_ANALYST": frozenset({
        "dashboard:view", "forecast:view", "flow_patterns:view", "simulator:use",
        "facilities:read", "predictions:read",
        "surge:view", "recommendations:review", "monitoring:view",
        "action_queue:view", "reports:view", "chatbot:access", "chatbot:use", "chatbot_session:manage",
    }),
    "VIEWER": frozenset({
        "dashboard:view", "forecast:view", "facilities:read", "predictions:read", "reports:view",
        "chatbot:access", "chatbot_session:manage",
    }),
}

_EPHEMERAL_DEV_SECRET: Optional[str] = None

# Request-scoped user auth context forwarded cleanly by BackendAPIClient to ML backend
_current_user_token_ctx: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "chatbot_current_user_token", default=None
)
_current_user_id_ctx: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "chatbot_current_user_id", default=None
)


class ChatbotAuthConfigurationError(RuntimeError):
    """Raised when required signing secrets are missing in production."""


@dataclass(frozen=True)
class ChatbotUserPrincipal:
    id: str
    email: str
    role: str
    full_name: str
    permissions: Tuple[str, ...] = field(default_factory=tuple)
    facilities: Tuple[str, ...] = field(default_factory=tuple)

    def has_permission(self, permission: str) -> bool:
        if permission in self.permissions:
            return True
        canon = _ROLE_ALIASES.get(self.role.upper(), "VIEWER")
        return permission in _ROLE_PERMISSIONS.get(canon, frozenset())

    def has_facility(self, facility_id: str) -> bool:
        canon = _ROLE_ALIASES.get(self.role.upper(), "VIEWER")
        if canon == "SUPER_ADMIN":
            return True
        return facility_id in self.facilities


def get_forwarded_user_context() -> tuple[Optional[str], Optional[str]]:
    """Return (raw_access_token, user_id) for the active inbound chatbot HTTP request."""
    return _current_user_token_ctx.get(), _current_user_id_ctx.get()


def resolve_internal_service_token() -> Optional[str]:
    """Resolve optional server-to-server internal token without exposing raw secrets."""
    raw = (
        os.getenv("BACKEND_INTERNAL_AUTH_TOKEN")
        or os.getenv("INTERNAL_SERVICE_TOKEN")
        or settings.BACKEND_INTERNAL_AUTH_TOKEN
        or backend_client._explicit_token
        or ""
    ).strip()
    return raw or None


def _resolve_jwt_secret() -> str:
    global _EPHEMERAL_DEV_SECRET
    env_name = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or settings.APP_ENV or "development").strip().lower()
    raw = (
        os.getenv("AUTH_JWT_SECRET")
        or os.getenv("ERFLOW_AUTH_SECRET_KEY")
        or settings.AUTH_JWT_SECRET
        or settings.ERFLOW_AUTH_SECRET_KEY
        or ""
    ).strip()
    if raw:
        if len(raw) < 32 and env_name in ("production", "staging"):
            raise ChatbotAuthConfigurationError(
                "AUTH_JWT_SECRET must be at least 32 characters in staging/production."
            )
        return raw

    if env_name in ("production", "staging"):
        raise ChatbotAuthConfigurationError(
            "AUTH_JWT_SECRET must be configured for chatbot authentication in staging/production."
        )

    if _EPHEMERAL_DEV_SECRET is None:
        logger.warning(
            "AUTH_JWT_SECRET is unset in development mode; using an ephemeral per-process secret "
            "(browser cookies from main backend will not verify unless AUTH_JWT_SECRET matches)."
        )
        _EPHEMERAL_DEV_SECRET = secrets.token_urlsafe(48)
    return _EPHEMERAL_DEV_SECRET


def validate_startup_auth_config() -> dict:
    """
    Validate shared JWT and internal service authentication settings on startup.
    Fails fast in staging/production if shared secrets are missing or too weak.
    Returns safe boolean diagnostics (never raw token or secret material).
    """
    env_name = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or settings.APP_ENV or "development").strip().lower()
    explicit_jwt = bool(
        (
            os.getenv("AUTH_JWT_SECRET")
            or os.getenv("ERFLOW_AUTH_SECRET_KEY")
            or settings.AUTH_JWT_SECRET
            or settings.ERFLOW_AUTH_SECRET_KEY
            or ""
        ).strip()
    )
    _resolve_jwt_secret()
    internal_tok = resolve_internal_service_token()

    if env_name in ("production", "staging") and not (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS):
        if not internal_tok:
            raise ChatbotAuthConfigurationError(
                "BACKEND_INTERNAL_AUTH_TOKEN must be configured for chatbot-to-backend service calls in staging/production."
            )
    elif not internal_tok:
        logger.warning(
            "BACKEND_INTERNAL_AUTH_TOKEN is unset; internal service introspection/forwarding disabled."
        )

    return {
        "environment": env_name,
        "jwt_configured": explicit_jwt,
        "internal_token_configured": bool(internal_tok),
        "strict_introspection": bool(settings.AUTH_STRICT_INTROSPECTION),
    }


def _extract_bearer(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or ""
    parts = auth_header.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def _verify_cookie_csrf(request: Request) -> None:
    if request.method.upper() in SAFE_HTTP_METHODS:
        return
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    csrf_header = request.headers.get("X-CSRF-Token")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie.strip(), csrf_header.strip()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_error_payload(
                error_code="CSRF_VALIDATION_FAILED",
                field="X-CSRF-Token",
                message="Invalid or missing CSRF protection token.",
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )


def _auth_error(code_http: int, error_code: str, message: str, field_name: str = "authentication") -> HTTPException:
    return HTTPException(
        status_code=code_http,
        detail=build_error_payload(
            error_code=error_code,
            field=field_name,
            message=message,
            http_status=code_http,
        ),
        headers={"WWW-Authenticate": "Bearer"} if code_http == status.HTTP_401_UNAUTHORIZED else None,
    )


async def require_chatbot_user(request: Request):
    """
    FastAPI dependency authenticating chatbot users via Bearer JWT or HttpOnly cookie (+ CSRF),
    synchronizing active role/permissions/facility grants from the authoritative backend.
    """
    bearer = _extract_bearer(request)
    cookie_token = request.cookies.get(ACCESS_COOKIE_NAME)

    if bearer:
        raw_token = bearer
        via_cookie = False
    elif cookie_token:
        raw_token = cookie_token
        via_cookie = True
    else:
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "AUTHENTICATION_REQUIRED",
            "Authentication credentials are required.",
        )

    if via_cookie:
        _verify_cookie_csrf(request)

    secret = _resolve_jwt_secret()
    try:
        claims = jwt.decode(
            raw_token,
            secret,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["sub", "exp", "iat", "jti", "type", "iss", "aud"]},
        )
    except jwt.ExpiredSignatureError:
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "TOKEN_EXPIRED",
            "Authentication session has expired. Please sign in again.",
        )
    except jwt.InvalidTokenError:
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Authentication token is invalid.",
        )

    if claims.get("type") != "access":
        raise _auth_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Invalid authentication token type.",
        )

    user_id = str(claims["sub"])
    role = _ROLE_ALIASES.get(str(claims.get("role") or "VIEWER").upper(), "VIEWER")
    email = str(claims.get("email") or "")
    full_name = str(claims.get("name") or email or user_id)
    permissions = tuple(str(p) for p in (claims.get("permissions") or _ROLE_PERMISSIONS.get(role, ())))
    facilities = tuple(str(f) for f in (claims.get("facilities") or ()))

    # When internal backend token or test transport is active in non-mock mode, verify revocation/status/grants
    internal_tok = (
        os.getenv("BACKEND_INTERNAL_AUTH_TOKEN")
        or os.getenv("INTERNAL_SERVICE_TOKEN")
        or settings.BACKEND_INTERNAL_AUTH_TOKEN
        or backend_client._explicit_token
    )
    if internal_tok and not (settings.USE_MOCK_MODE or settings.USE_MOCK_MODELS):
        introspect = backend_client.introspect_access_token(raw_token)
        if introspect.ok and isinstance(introspect.data, dict):
            if not introspect.data.get("valid", False):
                raise _auth_error(
                    status.HTTP_401_UNAUTHORIZED,
                    "TOKEN_REVOKED_OR_DISABLED",
                    "Authentication session is revoked or account is disabled.",
                )
            u_data = introspect.data.get("user")
            if isinstance(u_data, dict):
                role = _ROLE_ALIASES.get(str(u_data.get("role") or role).upper(), role)
                if isinstance(u_data.get("permissions"), list):
                    permissions = tuple(str(p) for p in u_data["permissions"])
                if isinstance(u_data.get("facilities"), list):
                    facilities = tuple(
                        str(item["id"])
                        for item in u_data["facilities"]
                        if isinstance(item, dict) and item.get("id") and item.get("is_active", True)
                    )
        elif introspect.status_code in (401, 403):
            logger.error("Chatbot failed internal introspection check: status=%s", introspect.status_code)
            raise _auth_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "SERVICE_AUTH_MISCONFIGURED",
                "Internal service authentication rejected by backend.",
            )
        elif settings.AUTH_STRICT_INTROSPECTION and introspect.is_unavailable:
            raise _auth_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "AUTH_BACKEND_UNAVAILABLE",
                "Unable to verify active authentication state with backend.",
            )

    principal = ChatbotUserPrincipal(
        id=user_id,
        email=email,
        role=role,
        full_name=full_name,
        permissions=permissions,
        facilities=facilities,
    )
    tok_reset = _current_user_token_ctx.set(raw_token)
    uid_reset = _current_user_id_ctx.set(user_id)
    try:
        yield principal
    finally:
        _current_user_token_ctx.reset(tok_reset)
        _current_user_id_ctx.reset(uid_reset)


def require_chatbot_permission(permission: str) -> Callable:
    """Reusable dependency enforcing a specific RBAC permission on chatbot/RAG endpoints."""

    def _check_perm(principal: ChatbotUserPrincipal = Depends(require_chatbot_user)) -> ChatbotUserPrincipal:
        if not principal.has_permission(permission):
            raise _auth_error(
                status.HTTP_403_FORBIDDEN,
                "INSUFFICIENT_PERMISSIONS",
                f"Role '{principal.role}' lacks required permission '{permission}'.",
                field_name="permissions",
            )
        return principal

    return _check_perm


def enforce_chatbot_facility_access(principal: ChatbotUserPrincipal, facility_id: Optional[str]) -> None:
    """Enforce facility authorization when a chat/context request targets a specific facility_id."""
    if not facility_id or not str(facility_id).strip():
        return
    clean_fac = str(facility_id).strip()
    if not principal.has_facility(clean_fac):
        raise _auth_error(
            status.HTTP_403_FORBIDDEN,
            "FACILITY_ACCESS_DENIED",
            f"User is not authorized to access facility '{clean_fac}'.",
            field_name="facility_id",
        )
