"""Authentication, session management, user administration, and internal introspection routes."""

from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..auth.config import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    AuthConfigurationError,
    get_auth_config,
)
from ..auth.dependencies import (
    AuthenticatedPrincipal,
    extract_bearer_token,
    require_authenticated_user,
    require_internal_service,
    require_permission,
    verify_cookie_csrf,
)
from ..auth.rate_limiter import RateLimitExceededError
from ..auth.rbac import AccountStatus, Permission, Role
from ..auth.schemas import (
    AdminAccountReasonRequest,
    AdminSetUserFacilitiesRequest,
    AdminUpdateUserRoleRequest,
    AdminUpdateUserStatusRequest,
    AuthConfigResponse,
    AuthorizationAuditEventPublic,
    AuthSessionResponse,
    DeactivateSelfRequest,
    InternalIntrospectResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    SystemSettingsUpdateRequest,
    UserPublic,
)
from ..auth.security import MIN_PASSWORD_LENGTH, TokenExpiredError, TokenValidationError, generate_csrf_token
from ..auth.service import (
    AccountDisabledError,
    AuthorityForbiddenError,
    DuplicateEmailError,
    InvalidCredentialsError,
    IssuedSessionBundle,
    RegistrationDisabledError,
    auth_service,
)
from ..db.session import DatabaseUnavailableError
from ..utils.validation import build_structured_error_payload, sanitize_error_message

logger = logging.getLogger("erflow.auth_router")

router = APIRouter(prefix="/api", tags=["Authentication & User Management"])


class IntrospectTokenRequest(BaseModel):
    token: str


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _set_session_cookies(response: Response, bundle: IssuedSessionBundle) -> None:
    cfg = get_auth_config()
    domain_kw = {"domain": cfg.cookie_domain} if cfg.cookie_domain else {}
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=bundle.access_token,
        max_age=cfg.access_token_ttl_seconds,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        path="/",
        **domain_kw,
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=bundle.refresh_token,
        max_age=cfg.refresh_token_ttl_seconds,
        httponly=True,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        path="/api/auth",
        **domain_kw,
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=bundle.csrf_token,
        max_age=cfg.refresh_token_ttl_seconds,
        httponly=False,
        secure=cfg.cookie_secure,
        samesite=cfg.cookie_samesite,
        path="/",
        **domain_kw,
    )


def _clear_session_cookies(response: Response) -> None:
    cfg = get_auth_config()
    domain_kw = {"domain": cfg.cookie_domain} if cfg.cookie_domain else {}
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/", samesite=cfg.cookie_samesite, secure=cfg.cookie_secure, **domain_kw)
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path="/api/auth", samesite=cfg.cookie_samesite, secure=cfg.cookie_secure, **domain_kw)
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", samesite=cfg.cookie_samesite, secure=cfg.cookie_secure, **domain_kw)


def _bundle_to_response(bundle: IssuedSessionBundle) -> AuthSessionResponse:
    return AuthSessionResponse(
        authenticated=True,
        user=bundle.user,
        csrf_token=bundle.csrf_token,
        token_type="http_only_cookie",
        expires_at=bundle.access_expires_at.isoformat().replace("+00:00", "Z"),
    )


@router.get("/auth/config", response_model=AuthConfigResponse, summary="Public authentication policy and hospital directory")
async def get_auth_policy_config():
    """Return non-sensitive auth configuration (signup policy, min password length, and active hospital names)."""
    try:
        cfg = get_auth_config()
        hospitals = auth_service.list_public_hospitals()
        return AuthConfigResponse(
            registration_enabled=cfg.registration_enabled,
            password_min_length=MIN_PASSWORD_LENGTH,
            session_transport="http_only_cookie",
            hospitals=hospitals,
        )
    except AuthConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="AUTH_CONFIGURATION_ERROR",
                field="auth",
                message=str(exc),
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.post(
    "/auth/register",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register an active ERFlow user account with an operational role",
)
async def register(payload: RegisterRequest, request: Request, response: Response):
    client_ip = _client_ip(request)
    try:
        created_user = auth_service.create_user(
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password,
            hospital_name=payload.hospital_name,
            hospital_id=payload.hospital_id,
            designation=payload.designation,
            requested_role=payload.requested_role,
            role=payload.requested_role or Role.VIEWER.value,
            facility_ids=None,
        )
        bundle = auth_service.authenticate_user(
            email=created_user.email,
            password=payload.password,
            client_ip=client_ip,
        )
        _set_session_cookies(response, bundle)
        return _bundle_to_response(bundle)
    except RegistrationDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_structured_error_payload(
                error_code="REGISTRATION_DISABLED",
                field="registration",
                message=str(exc),
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=build_structured_error_payload(
                error_code="DUPLICATE_EMAIL",
                field="email",
                message=str(exc),
                http_status=status.HTTP_409_CONFLICT,
            ),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=build_structured_error_payload(
                error_code="PASSWORD_POLICY_VIOLATION",
                field="password",
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ),
        )
    except DatabaseUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message="Authentication database is temporarily unavailable.",
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.post(
    "/auth/login",
    response_model=AuthSessionResponse,
    summary="Authenticate credentials and issue HttpOnly session cookies",
)
async def login(payload: LoginRequest, request: Request, response: Response):
    client_ip = _client_ip(request)
    try:
        bundle = auth_service.authenticate_user(
            email=payload.email,
            password=payload.password,
            client_ip=client_ip,
        )
        _set_session_cookies(response, bundle)
        return _bundle_to_response(bundle)
    except RateLimitExceededError as exc:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content={
                "detail": build_structured_error_payload(
                    error_code="RATE_LIMIT_EXCEEDED",
                    field="authentication",
                    message=str(exc),
                    http_status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            },
        )
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=build_structured_error_payload(
                error_code="INVALID_CREDENTIALS",
                field="authentication",
                message="Invalid email or password.",
                http_status=status.HTTP_401_UNAUTHORIZED,
            ),
        )
    except AccountDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_structured_error_payload(
                error_code=getattr(exc, "error_code", "ACCOUNT_DISABLED"),
                field="account_status",
                message=str(exc),
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )
    except DatabaseUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=build_structured_error_payload(
                error_code="DATABASE_UNAVAILABLE",
                field="database",
                message="Authentication database is temporarily unavailable.",
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            ),
        )


@router.post(
    "/auth/refresh",
    response_model=AuthSessionResponse,
    summary="Rotate refresh token cookie and issue fresh access token cookie",
)
async def refresh_session(request: Request, response: Response):
    refresh_cookie = request.cookies.get(REFRESH_COOKIE_NAME)
    if not refresh_cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=build_structured_error_payload(
                error_code="REFRESH_TOKEN_MISSING",
                field="refresh_token",
                message="Refresh session not found. Please sign in again.",
                http_status=status.HTTP_401_UNAUTHORIZED,
            ),
        )
    verify_cookie_csrf(request)
    try:
        bundle = auth_service.refresh_session(refresh_cookie)
        _set_session_cookies(response, bundle)
        return _bundle_to_response(bundle)
    except TokenExpiredError:
        _clear_session_cookies(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=build_structured_error_payload(
                error_code="REFRESH_TOKEN_EXPIRED",
                field="refresh_token",
                message="Your session has expired. Please sign in again.",
                http_status=status.HTTP_401_UNAUTHORIZED,
            ),
        )
    except AccountDisabledError:
        _clear_session_cookies(response)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_structured_error_payload(
                error_code="ACCOUNT_DISABLED",
                field="account_status",
                message="This user account is disabled.",
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )
    except TokenValidationError:
        _clear_session_cookies(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=build_structured_error_payload(
                error_code="INVALID_REFRESH_TOKEN",
                field="refresh_token",
                message="Refresh session is invalid or revoked.",
                http_status=status.HTTP_401_UNAUTHORIZED,
            ),
        )


@router.post(
    "/auth/logout",
    response_model=LogoutResponse,
    summary="Revoke access/refresh tokens and clear authentication cookies",
)
async def logout(request: Request, response: Response):
    bearer = extract_bearer_token(request)
    cookie_access = request.cookies.get(ACCESS_COOKIE_NAME)
    cookie_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if (cookie_access or cookie_refresh) and not bearer:
        verify_cookie_csrf(request)

    auth_service.logout(
        raw_access_token=bearer or cookie_access,
        raw_refresh_token=cookie_refresh,
    )
    _clear_session_cookies(response)
    return LogoutResponse(authenticated=False, message="Signed out successfully.")


@router.get(
    "/auth/me",
    response_model=AuthSessionResponse,
    summary="Return currently authenticated user profile and synchronized CSRF token",
)
async def get_current_user(
    request: Request,
    response: Response,
    user: UserPublic = Depends(require_authenticated_user),
):
    cfg = get_auth_config()
    csrf_val = request.cookies.get(CSRF_COOKIE_NAME) or generate_csrf_token()
    if CSRF_COOKIE_NAME not in request.cookies:
        response.set_cookie(
            key=CSRF_COOKIE_NAME,
            value=csrf_val,
            max_age=cfg.refresh_token_ttl_seconds,
            httponly=False,
            secure=cfg.cookie_secure,
            samesite=cfg.cookie_samesite,
            path="/",
        )
    return AuthSessionResponse(
        authenticated=True,
        user=user,
        csrf_token=csrf_val,
        token_type="http_only_cookie" if ACCESS_COOKIE_NAME in request.cookies else "bearer",
        expires_at="",
    )


@router.post(
    "/auth/deactivate",
    response_model=UserPublic,
    summary="Allow authenticated user to deactivate their own account",
)
async def deactivate_self(
    payload: DeactivateSelfRequest,
    request: Request,
    response: Response,
    user: UserPublic = Depends(require_authenticated_user),
):
    raw_access = extract_bearer_token(request) or request.cookies.get(ACCESS_COOKIE_NAME)
    try:
        updated = auth_service.deactivate_own_account(user.id, payload.password, raw_access_token=raw_access)
        _clear_session_cookies(response)
        return updated
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=build_structured_error_payload(
                error_code="INVALID_CREDENTIALS",
                field="password",
                message="Invalid password confirmation.",
                http_status=status.HTTP_401_UNAUTHORIZED,
            ),
        )


# ==============================================================================
# ADMINISTRATIVE & AUDIT ENDPOINTS (RBAC ENFORCED)
# ==============================================================================


def _map_admin_mutation_error(exc: Exception, field: str = "user") -> HTTPException:
    if isinstance(exc, AuthorityForbiddenError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=build_structured_error_payload(
                error_code=exc.error_code,
                field=field,
                message=sanitize_error_message(exc.message),
                http_status=status.HTTP_403_FORBIDDEN,
            ),
        )
    if isinstance(exc, KeyError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=build_structured_error_payload(
                error_code="USER_NOT_FOUND" if field in ("user", "user_id") else "NOT_FOUND",
                field=field,
                message=sanitize_error_message(str(exc)),
                http_status=status.HTTP_404_NOT_FOUND,
            ),
        )
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=build_structured_error_payload(
            error_code="VALIDATION_ERROR",
            field=field,
            message=sanitize_error_message(str(exc)),
            http_status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        ),
    )


@router.get("/admin/users", response_model=List[UserPublic], summary="List and filter users (scoped by hospital for Hospital Admins)")
async def admin_list_users(
    search: Optional[str] = None,
    role: Optional[str] = None,
    assigned_role: Optional[str] = None,
    requested_role: Optional[str] = None,
    account_status: Optional[str] = None,
    facility_id: Optional[str] = None,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.list_users(
            actor=principal.user,
            search=search,
            role=role,
            assigned_role=assigned_role,
            requested_role=requested_role,
            account_status=account_status,
            facility_id=facility_id,
        )
    except ValueError as exc:
        raise _map_admin_mutation_error(exc, field="filter")


@router.post(
    "/admin/users/{user_id}/suspend",
    response_model=UserPublic,
    summary="Suspend an active user account",
)
async def admin_suspend_user(
    user_id: str,
    payload: Optional[AdminAccountReasonRequest] = None,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.set_account_status(
            user_id,
            AccountStatus.SUSPENDED.value,
            reason=payload.reason if payload else None,
            actor=principal.user,
        )
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.post(
    "/admin/users/{user_id}/reactivate",
    response_model=UserPublic,
    summary="Reactivate a suspended or disabled user account",
)
async def admin_reactivate_user(
    user_id: str,
    payload: Optional[AdminAccountReasonRequest] = None,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.set_account_status(
            user_id,
            AccountStatus.ACTIVE.value,
            reason=payload.reason if payload else None,
            actor=principal.user,
        )
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.post(
    "/admin/users/{user_id}/deactivate",
    response_model=UserPublic,
    summary="Deactivate a user account (Administrator only)",
)
async def admin_deactivate_user(
    user_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.set_account_status(user_id, AccountStatus.DISABLED.value, actor=principal.user)
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.post(
    "/admin/users/{user_id}/activate",
    response_model=UserPublic,
    summary="Reactivate a disabled or suspended user account (Administrator only)",
)
async def admin_activate_user(
    user_id: str,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.set_account_status(user_id, AccountStatus.ACTIVE.value, actor=principal.user)
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.patch(
    "/admin/users/{user_id}/status",
    response_model=UserPublic,
    summary="Update user account status (Administrator only)",
)
async def admin_update_status(
    user_id: str,
    payload: AdminUpdateUserStatusRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.USERS_MANAGE)),
):
    try:
        return auth_service.set_account_status(
            user_id,
            payload.account_status,
            reason=payload.reason,
            actor=principal.user,
        )
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.patch(
    "/admin/users/{user_id}/role",
    response_model=UserPublic,
    summary="Assign user RBAC role (hierarchical checks enforced)",
)
async def admin_update_role(
    user_id: str,
    payload: AdminUpdateUserRoleRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ROLES_ASSIGN)),
):
    try:
        return auth_service.update_user_role(
            user_id,
            payload.role,
            designation=payload.designation,
            facility_ids=payload.facility_ids,
            primary_facility_id=payload.primary_facility_id,
            actor=principal.user,
        )
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.put(
    "/admin/users/{user_id}/facilities",
    response_model=UserPublic,
    summary="Assign authorized facilities to a user account (hospital-scoped)",
)
async def admin_set_user_facilities(
    user_id: str,
    payload: AdminSetUserFacilitiesRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.ROLES_ASSIGN)),
):
    try:
        return auth_service.set_user_facilities(
            user_id,
            payload.facility_ids,
            primary_facility_id=payload.primary_facility_id,
            actor=principal.user,
        )
    except (AuthorityForbiddenError, KeyError, ValueError) as exc:
        raise _map_admin_mutation_error(exc, field="user_id")


@router.get(
    "/admin/settings",
    summary="Read platform system settings (Administrator only)",
)
async def admin_get_settings(
    _principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SYSTEM_SETTINGS_MANAGE)),
):
    return {"settings": auth_service.get_system_settings()}


@router.patch(
    "/admin/settings",
    summary="Update platform system settings (Administrator only)",
)
async def admin_update_settings(
    payload: SystemSettingsUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(require_permission(Permission.SYSTEM_SETTINGS_MANAGE)),
):
    updated = auth_service.update_system_settings(payload.settings, actor=principal.user)
    return {"settings": updated}


@router.get(
    "/admin/monitoring",
    summary="Administrative system telemetry, audit summary, and active facility overview",
)
async def admin_monitoring(
    _principal: AuthenticatedPrincipal = Depends(require_permission(Permission.MONITORING_ADMIN_VIEW)),
):
    from ..services.inference_executor import inference_executor
    from ..services.monitoring_service import monitoring_service

    return {
        "models": monitoring_service.get_monitoring_report(),
        "alerts": monitoring_service.get_system_alerts(),
        "concurrency": inference_executor.get_concurrency_metrics(),
        "recent_audit_events": auth_service.list_audit_events(limit=25),
        "facilities_count": len(auth_service.list_facilities()),
    }


@router.get(
    "/admin/audit-events",
    response_model=List[AuthorizationAuditEventPublic],
    summary="Inspect immutable authorization audit log (Administrator only)",
)
async def admin_list_audit_events(
    limit: int = 100,
    event_type: Optional[str] = None,
    facility_id: Optional[str] = None,
    _principal: AuthenticatedPrincipal = Depends(require_permission(Permission.MONITORING_ADMIN_VIEW)),
):
    return auth_service.list_audit_events(limit=limit, event_type=event_type, facility_id=facility_id)


# ==============================================================================
# INTERNAL SERVICE INTROSPECTION ENDPOINT (SERVICE-TO-SERVICE ONLY)
# ==============================================================================


@router.post(
    "/internal/auth/introspect",
    response_model=InternalIntrospectResponse,
    include_in_schema=False,
)
async def internal_introspect_token(
    payload: IntrospectTokenRequest,
    _svc: AuthenticatedPrincipal = Depends(require_internal_service),
):
    """Verify active/non-revoked/non-disabled status for an access token on behalf of chatbot microservice."""
    try:
        user = auth_service.verify_access_token(payload.token)
        return InternalIntrospectResponse(valid=True, user=user)
    except (TokenValidationError, AccountDisabledError):
        return InternalIntrospectResponse(valid=False, user=None)
