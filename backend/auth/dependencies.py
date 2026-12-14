"""Reusable FastAPI authentication, RBAC permission, CSRF, and facility-isolation dependencies."""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from fastapi import Depends, HTTPException, Request, status

from ..utils.validation import build_structured_error_payload
from .config import ACCESS_COOKIE_NAME, CSRF_COOKIE_NAME, get_auth_config
from .rbac import DEFAULT_FACILITY_ID, Permission, Role, is_super_admin, normalize_role, role_has_permission
from .schemas import UserPublic
from .security import TokenExpiredError, TokenValidationError
from .service import AccountDisabledError, auth_service

logger = logging.getLogger("erflow.auth_dependencies")

SAFE_HTTP_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    """Unified security context for human users and authenticated internal microservices."""

    principal_type: str  # "user" | "internal_service"
    user: Optional[UserPublic] = None
    service_name: Optional[str] = None
    forwarded_user_id: Optional[str] = None

    @property
    def actor_label(self) -> str:
        if self.user is not None:
            return self.user.full_name or self.user.email
        return self.forwarded_user_id or self.service_name or "internal_service"

    @property
    def is_admin(self) -> bool:
        """True only for global SUPER_ADMIN accounts that span all hospitals."""
        if self.user is None:
            return False
        return is_super_admin(self.user.role)

    @property
    def is_hospital_admin(self) -> bool:
        if self.user is None:
            return False
        return normalize_role(self.user.role) == Role.HOSPITAL_ADMIN

    @property
    def authorized_facility_ids(self) -> list[str]:
        if self.user is None:
            return []
        return [f.id for f in (self.user.facilities or []) if f.is_active]


def extract_bearer_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("Authorization") or ""
    parts = auth_header.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def verify_cookie_csrf(request: Request) -> None:
    """Enforce double-submit CSRF header check for cookie-authenticated mutations."""
    if request.method.upper() in SAFE_HTTP_METHODS:
        return
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    csrf_header = request.headers.get("X-CSRF-Token")
    if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie.strip(), csrf_header.strip()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_structured_error_payload(
                error_code="CSRF_VALIDATION_FAILED",
                field="X-CSRF-Token",
                message="Invalid or missing CSRF protection token.",
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )


def _auth_http_error(http_status: int, error_code: str, message: str, field: str = "authentication") -> HTTPException:
    return HTTPException(
        status_code=http_status,
        detail=build_structured_error_payload(
            error_code=error_code,
            field=field,
            message=message,
            http_status=http_status,
        ),
        headers={"WWW-Authenticate": "Bearer"} if http_status == status.HTTP_401_UNAUTHORIZED else None,
    )


def require_authenticated_user(request: Request) -> UserPublic:
    """Verify either Bearer JWT or HttpOnly access cookie (+ CSRF for state-changing requests)."""
    bearer = extract_bearer_token(request)
    cookie_token = request.cookies.get(ACCESS_COOKIE_NAME)

    if bearer:
        raw_token = bearer
        via_cookie = False
    elif cookie_token:
        raw_token = cookie_token
        via_cookie = True
    else:
        raise _auth_http_error(
            status.HTTP_401_UNAUTHORIZED,
            "AUTHENTICATION_REQUIRED",
            "Authentication credentials are required.",
        )

    if via_cookie:
        verify_cookie_csrf(request)

    try:
        return auth_service.verify_access_token(raw_token)
    except TokenExpiredError:
        raise _auth_http_error(
            status.HTTP_401_UNAUTHORIZED,
            "TOKEN_EXPIRED",
            "Authentication session has expired. Please sign in again.",
        )
    except AccountDisabledError:
        raise _auth_http_error(
            status.HTTP_403_FORBIDDEN,
            "ACCOUNT_DISABLED",
            "This user account is disabled.",
        )
    except TokenValidationError:
        raise _auth_http_error(
            status.HTTP_401_UNAUTHORIZED,
            "INVALID_TOKEN",
            "Authentication token is invalid or revoked.",
        )


def require_internal_service(request: Request) -> AuthenticatedPrincipal:
    """Verify server-to-server X-Internal-Service-Token header strictly using constant-time comparison."""
    presented = request.headers.get("X-Internal-Service-Token")
    if not presented:
        raise _auth_http_error(
            status.HTTP_401_UNAUTHORIZED,
            "INTERNAL_SERVICE_AUTH_REQUIRED",
            "Internal service authentication token is required.",
        )

    cfg = get_auth_config()
    expected = cfg.internal_service_token
    if not expected or not hmac.compare_digest(presented.strip(), expected):
        logger.warning("Rejected invalid X-Internal-Service-Token request path=%s", request.url.path)
        raise _auth_http_error(
            status.HTTP_403_FORBIDDEN,
            "INVALID_INTERNAL_SERVICE_TOKEN",
            "Invalid internal service authentication credentials.",
        )

    forwarded_user: Optional[UserPublic] = None
    forwarded_bearer = extract_bearer_token(request)
    if forwarded_bearer:
        try:
            forwarded_user = auth_service.verify_access_token(forwarded_bearer)
        except TokenExpiredError:
            raise _auth_http_error(status.HTTP_401_UNAUTHORIZED, "TOKEN_EXPIRED", "Forwarded user session expired.")
        except AccountDisabledError:
            raise _auth_http_error(status.HTTP_403_FORBIDDEN, "ACCOUNT_DISABLED", "Forwarded user account is disabled.")
        except TokenValidationError:
            raise _auth_http_error(status.HTTP_401_UNAUTHORIZED, "INVALID_TOKEN", "Forwarded user token is invalid.")

    return AuthenticatedPrincipal(
        principal_type="internal_service",
        user=forwarded_user,
        service_name="erflow-chatbot",
        forwarded_user_id=request.headers.get("X-Forwarded-User-Id"),
    )


def require_user_or_internal_service(request: Request) -> AuthenticatedPrincipal:
    """Authenticate either an external user or a trusted internal microservice."""
    if "X-Internal-Service-Token" in request.headers:
        return require_internal_service(request)

    user = require_authenticated_user(request)
    return AuthenticatedPrincipal(principal_type="user", user=user)


def _deny_with_audit(
    *,
    principal: AuthenticatedPrincipal,
    error_code: str,
    message: str,
    resource_type: str,
    resource_id: Optional[str] = None,
    facility_id: Optional[str] = None,
    required_permission: Optional[str] = None,
    path: Optional[str] = None,
) -> None:
    user = principal.user
    auth_service.record_audit_event(
        event_type="ACCESS_DENIED",
        resource_type=resource_type,
        resource_id=resource_id or path,
        facility_id=facility_id,
        outcome="DENIED",
        actor_user_id=user.id if user else None,
        actor_email=user.email if user else None,
        actor_role=user.role if user else principal.service_name,
        details=message,
        metadata={"error_code": error_code, "required_permission": required_permission, "path": path},
    )
    raise _auth_http_error(status.HTTP_403_FORBIDDEN, error_code, message, field=resource_type)


def require_permission(
    permission: Permission,
    *,
    allow_internal_service: bool = False,
) -> Callable[[Request], AuthenticatedPrincipal]:
    """Reusable FastAPI dependency enforcing fine-grained RBAC permissions."""

    def _dependency(request: Request) -> AuthenticatedPrincipal:
        if allow_internal_service and "X-Internal-Service-Token" in request.headers:
            principal = require_internal_service(request)
            if principal.user is not None and not role_has_permission(principal.user.role, permission):
                _deny_with_audit(
                    principal=principal,
                    error_code="INSUFFICIENT_PERMISSIONS",
                    message=f"Role '{principal.user.role}' lacks required permission '{permission.value}'.",
                    resource_type="endpoint",
                    required_permission=permission.value,
                    path=request.url.path,
                )
            return principal

        user = require_authenticated_user(request)
        principal = AuthenticatedPrincipal(principal_type="user", user=user)
        if not role_has_permission(user.role, permission):
            _deny_with_audit(
                principal=principal,
                error_code="INSUFFICIENT_PERMISSIONS",
                message=f"Role '{user.role}' lacks required permission '{permission.value}'.",
                resource_type="endpoint",
                required_permission=permission.value,
                path=request.url.path,
            )
        return principal

    return _dependency


def require_any_permission(
    *permissions: Permission,
    allow_internal_service: bool = False,
) -> Callable[[Request], AuthenticatedPrincipal]:
    """Reusable FastAPI dependency succeeding when the authenticated user holds any listed permission."""

    def _dependency(request: Request) -> AuthenticatedPrincipal:
        if allow_internal_service and "X-Internal-Service-Token" in request.headers:
            principal = require_internal_service(request)
            if principal.user is not None and not any(role_has_permission(principal.user.role, p) for p in permissions):
                _deny_with_audit(
                    principal=principal,
                    error_code="INSUFFICIENT_PERMISSIONS",
                    message=f"Role '{principal.user.role}' lacks required permissions.",
                    resource_type="endpoint",
                    required_permission=",".join(p.value for p in permissions),
                    path=request.url.path,
                )
            return principal

        user = require_authenticated_user(request)
        principal = AuthenticatedPrincipal(principal_type="user", user=user)
        if not any(role_has_permission(user.role, p) for p in permissions):
            _deny_with_audit(
                principal=principal,
                error_code="INSUFFICIENT_PERMISSIONS",
                message=f"Role '{user.role}' lacks required permissions.",
                resource_type="endpoint",
                required_permission=",".join(p.value for p in permissions),
                path=request.url.path,
            )
        return principal

    return _dependency


def resolve_facility_id(
    request: Request,
    principal: AuthenticatedPrincipal,
    *,
    explicit_facility_id: Optional[str] = None,
) -> str:
    """Resolve target facility_id from explicit input, query param, X-Facility-ID header, or user's primary facility."""
    raw = (
        explicit_facility_id
        or request.query_params.get("facility_id")
        or request.headers.get("X-Facility-ID")
        or ""
    ).strip()
    if raw:
        return raw

    if principal.user is not None and principal.user.facilities:
        primary = next((f.id for f in principal.user.facilities if f.is_primary and f.is_active), None)
        return primary or principal.user.facilities[0].id

    return DEFAULT_FACILITY_ID


def enforce_facility_access(
    request: Request,
    principal: AuthenticatedPrincipal,
    facility_id: str,
    *,
    resource_type: str = "facility",
    resource_id: Optional[str] = None,
) -> str:
    """Enforce facility-level access control for the active user or internal forwarded user."""
    if principal.principal_type == "internal_service" and principal.user is None:
        return facility_id

    if principal.is_admin:
        return facility_id

    allowed_ids = set(principal.authorized_facility_ids)
    if facility_id not in allowed_ids:
        _deny_with_audit(
            principal=principal,
            error_code="FACILITY_ACCESS_DENIED",
            message=f"User is not authorized to access facility '{facility_id}'.",
            resource_type=resource_type,
            resource_id=resource_id or facility_id,
            facility_id=facility_id,
            path=request.url.path,
        )
    return facility_id


def require_facility_permission(
    permission: Permission,
    *,
    allow_internal_service: bool = True,
) -> Callable[[Request], Tuple[AuthenticatedPrincipal, str]]:
    """Combined dependency enforcing BOTH RBAC permission AND facility access isolation."""
    perm_dep = require_permission(permission, allow_internal_service=allow_internal_service)

    def _dependency(request: Request) -> Tuple[AuthenticatedPrincipal, str]:
        principal = perm_dep(request)
        facility_id = resolve_facility_id(request, principal)
        enforce_facility_access(request, principal, facility_id)
        return principal, facility_id

    return _dependency


def verify_body_facility_access(
    request: Request,
    principal: AuthenticatedPrincipal,
    body_facility_id: Optional[str] = None,
    *,
    resource_type: str = "facility",
    resource_id: Optional[str] = None,
) -> str:
    """Resolve and verify access to either body facility_id, query/header facility_id, or user primary facility."""
    facility_id = resolve_facility_id(request, principal, explicit_facility_id=body_facility_id)
    return enforce_facility_access(
        request,
        principal,
        facility_id,
        resource_type=resource_type,
        resource_id=resource_id,
    )


def require_admin_user(
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE, allow_internal_service=False)),
) -> UserPublic:
    """Restrict access strictly to verified ADMINISTRATOR accounts."""
    assert principal.user is not None
    return principal.user
