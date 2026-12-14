"""Persistent authentication, RBAC role/facility assignments, settings, and authorization audit service."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError

from ..db.config import DatabaseConfig, get_database_config
from ..db.models import (
    AuthorizationAuditEventORM,
    FacilityORM,
    RefreshTokenORM,
    RevokedAccessTokenORM,
    SystemSettingORM,
    UserFacilityAssignmentORM,
    UserReferenceORM,
    UserRoleAssignmentORM,
)
from ..db.session import (
    DatabaseUnavailableError,
    build_engine,
    create_session_factory,
    init_database_schema,
    session_scope,
)
from .config import AuthConfig, get_auth_config
from .rate_limiter import login_rate_limiter
from .rbac import (
    DEFAULT_FACILITY_ID,
    DEFAULT_FACILITY_NAME,
    ROLE_HIERARCHY_RANK,
    AccountStatus,
    Role,
    get_permissions_for_role,
    is_super_admin,
    normalize_account_status,
    normalize_role,
    validate_role_management_authority,
)
from .schemas import (
    AuthorizationAuditEventPublic,
    FacilitySummary,
    PublicHospitalOption,
    UserPublic,
    normalize_email,
)
from .security import (
    TokenExpiredError,
    TokenValidationError,
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    generate_csrf_token,
    hash_password,
    hash_token_digest,
    password_needs_rehash,
    validate_password_strength,
    verify_password,
)

logger = logging.getLogger("erflow.auth_service")


class DuplicateEmailError(Exception):
    """Raised when registering an email address that already exists."""


class InvalidCredentialsError(Exception):
    """Raised on wrong email/password with a generic, non-enumerating message."""


class AccountDisabledError(Exception):
    """Raised when an account is DISABLED or SUSPENDED."""

    def __init__(self, message: str, *, error_code: str = "ACCOUNT_DISABLED", status_value: str = "DISABLED") -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_value = status_value


class AuthorityForbiddenError(Exception):
    """Raised when an actor attempts self-promotion, privilege escalation, or cross-hospital management."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


class RegistrationDisabledError(Exception):
    """Raised when public self-registration is disabled by deployment configuration."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _facility_to_summary(row: FacilityORM, *, is_primary: bool = False) -> FacilitySummary:
    return FacilitySummary(
        id=row.id,
        code=row.code,
        name=row.name,
        total_beds=row.total_beds,
        occupancy_tolerance_pct=float(row.occupancy_tolerance_pct),
        severity_min=float(row.severity_min),
        severity_max=float(row.severity_max),
        is_active=bool(row.is_active),
        is_primary=is_primary,
    )


def _orm_to_user_public(session, row: UserReferenceORM) -> UserPublic:
    full_name = (row.full_name or row.display_name or row.username or "").strip()
    canon_role = normalize_role(row.role or Role.VIEWER.value).value
    status_val = (row.account_status or ("ACTIVE" if row.is_active else "DISABLED")).upper()
    perms = get_permissions_for_role(canon_role, account_status=status_val)

    assignments = session.execute(
        select(UserFacilityAssignmentORM, FacilityORM)
        .join(FacilityORM, FacilityORM.id == UserFacilityAssignmentORM.facility_id)
        .where(UserFacilityAssignmentORM.user_id == row.id)
        .order_by(UserFacilityAssignmentORM.is_primary.desc(), FacilityORM.id.asc())
    ).all()
    facilities = (
        [
            _facility_to_summary(fac, is_primary=bool(assign.is_primary))
            for assign, fac in assignments
        ]
        if status_val == AccountStatus.ACTIVE.value
        else []
    )

    return UserPublic(
        id=row.id,
        full_name=full_name,
        email=row.email or row.username,
        role=canon_role,
        assigned_role=canon_role,
        requested_role=normalize_role(row.requested_role).value if row.requested_role else None,
        designation=row.designation,
        requested_hospital_name=row.requested_hospital_name,
        requested_hospital_id=row.requested_hospital_id,
        role_assigned_at=_format_iso(row.role_assigned_at),
        status_reason=row.status_reason,
        token_version=int(row.token_version or 1),
        permissions=perms,
        facilities=facilities,
        account_status=status_val,
        created_at=_format_iso(row.created_at) or _format_iso(_utc_now()),
        updated_at=_format_iso(row.updated_at),
        last_login_at=_format_iso(row.last_login_at),
    )


def _inactive_account_exception(status_val: str) -> AccountDisabledError:
    upper = str(status_val or "DISABLED").strip().upper()
    if upper == AccountStatus.SUSPENDED.value:
        return AccountDisabledError(
            "This account has been suspended. Please contact your hospital administrator.",
            error_code="ACCOUNT_SUSPENDED",
            status_value=upper,
        )
    return AccountDisabledError(
        "This account is disabled. Please contact an administrator.",
        error_code="ACCOUNT_DISABLED",
        status_value=upper,
    )


@dataclass
class IssuedSessionBundle:
    user: UserPublic
    access_token: str
    access_jti: str
    access_expires_at: datetime
    refresh_token: str
    refresh_jti: str
    refresh_expires_at: datetime
    csrf_token: str


class ERFlowAuthService:
    """Authoritative database-backed authentication, RBAC, facility config, and audit service."""

    def __init__(
        self,
        database_url: Optional[str] = None,
        auto_create_tables: bool = True,
    ) -> None:
        self._explicit_db_url = database_url
        self._db_config: DatabaseConfig = get_database_config(explicit_url=database_url)
        self._engine = build_engine(self._db_config)
        self._session_factory = create_session_factory(self._engine)
        if auto_create_tables:
            try:
                init_database_schema(self._engine)
                self._ensure_default_facility()
            except DatabaseUnavailableError:
                logger.warning("Auth database unavailable during startup init; will retry on request.")

    def reconfigure_database(self, database_url: str, *, auto_create_tables: bool = True) -> None:
        """Rebind engine and session factory (used for isolated tests)."""
        try:
            self._engine.dispose()
        except Exception:
            pass
        self._explicit_db_url = database_url
        self._db_config = get_database_config(explicit_url=database_url)
        self._engine = build_engine(self._db_config)
        self._session_factory = create_session_factory(self._engine)
        if auto_create_tables:
            init_database_schema(self._engine)
            self._ensure_default_facility()

    def check_health(self) -> Dict[str, Any]:
        """Verify authentication database connectivity independently from ML inference state."""
        try:
            with session_scope(self._session_factory) as session:
                session.execute(text("SELECT 1"))
            return {"available": True}
        except Exception as exc:
            return {"available": False, "error": str(exc)}

    def _ensure_default_facility_in_tx(self, session) -> FacilityORM:
        existing = session.get(FacilityORM, DEFAULT_FACILITY_ID)
        if existing is None:
            now = _utc_now()
            existing = FacilityORM(
                id=DEFAULT_FACILITY_ID,
                code="MAIN-ED",
                name=DEFAULT_FACILITY_NAME,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(existing)
            session.flush()
        return existing

    def _ensure_default_facility(self) -> None:
        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)

    def _issue_session_in_tx(
        self,
        session,
        user_row: UserReferenceORM,
        *,
        family_id: Optional[str] = None,
        cfg: Optional[AuthConfig] = None,
    ) -> IssuedSessionBundle:
        auth_cfg = cfg or get_auth_config()
        now = _utc_now()
        user_public = _orm_to_user_public(session, user_row)
        access_info = create_access_token(
            user_id=user_public.id,
            email=user_public.email,
            role=user_public.role,
            full_name=user_public.full_name,
            permissions=user_public.permissions,
            facility_ids=[f.id for f in user_public.facilities],
            ttl_seconds=auth_cfg.access_token_ttl_seconds,
        )
        refresh_info = create_refresh_token(
            user_id=user_public.id,
            family_id=family_id,
            ttl_seconds=auth_cfg.refresh_token_ttl_seconds,
        )
        session.add(
            RefreshTokenORM(
                id=refresh_info["jti"],
                user_id=user_public.id,
                family_id=refresh_info["family_id"],
                token_hash=hash_token_digest(refresh_info["token"]),
                expires_at=refresh_info["expires_at"],
                revoked_at=None,
                replaced_by_id=None,
                created_at=now,
            )
        )
        session.flush()
        return IssuedSessionBundle(
            user=user_public,
            access_token=access_info["token"],
            access_jti=access_info["jti"],
            access_expires_at=access_info["expires_at"],
            refresh_token=refresh_info["token"],
            refresh_jti=refresh_info["jti"],
            refresh_expires_at=refresh_info["expires_at"],
            csrf_token=generate_csrf_token(),
        )

    def record_audit_event(
        self,
        *,
        event_type: str,
        resource_type: str,
        outcome: str = "ALLOWED",
        actor_user_id: Optional[str] = None,
        actor_email: Optional[str] = None,
        actor_role: Optional[str] = None,
        resource_id: Optional[str] = None,
        facility_id: Optional[str] = None,
        details: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Persist an immutable authorization/audit event safely without failing if caller raises after."""
        try:
            with session_scope(self._session_factory) as session:
                safe_actor_uid = actor_user_id
                if safe_actor_uid and session.get(UserReferenceORM, safe_actor_uid) is None:
                    safe_actor_uid = None
                session.add(
                    AuthorizationAuditEventORM(
                        actor_user_id=safe_actor_uid,
                        actor_email=actor_email,
                        actor_role=actor_role,
                        event_type=event_type,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        facility_id=facility_id,
                        outcome=outcome,
                        details=details,
                        metadata_json=metadata,
                        created_at=_utc_now(),
                    )
                )
        except Exception as exc:
            logger.warning("Failed to persist authorization audit event %s: %s", event_type, exc)

    def create_user(
        self,
        *,
        full_name: str,
        email: str,
        password: str,
        role: str = Role.VIEWER.value,
        requested_role: Optional[str] = None,
        facility_ids: Optional[List[str]] = None,
        primary_facility_id: Optional[str] = None,
        hospital_name: Optional[str] = None,
        hospital_id: Optional[str] = None,
        designation: Optional[str] = None,
        account_status: Optional[str] = None,
        allow_disabled_registration_override: bool = False,
    ) -> UserPublic:
        """Create a persistent user with Argon2id hash, normalized RBAC role, onboarding fields, and optional facility grants."""
        cfg = get_auth_config()
        if not allow_disabled_registration_override and not cfg.registration_enabled:
            raise RegistrationDisabledError("Public user registration is disabled for this deployment.")

        clean_email = normalize_email(email)
        clean_name = " ".join(str(full_name or "").strip().split())
        if len(clean_name) < 2:
            raise ValueError("Full name must be at least 2 characters.")

        clean_designation = " ".join(str(designation or "").strip().split()) or None
        clean_hosp_name = " ".join(str(hospital_name or "").strip().split()) or None
        clean_hosp_id = str(hospital_id or "").strip() or None

        canon_role = normalize_role(role).value if allow_disabled_registration_override else normalize_role(requested_role or Role.VIEWER.value).value
        if not allow_disabled_registration_override and canon_role in {Role.SUPER_ADMIN.value, Role.HOSPITAL_ADMIN.value}:
            raise ValueError("Administrative roles cannot be assigned through public registration.")
        req_role_val = (
            normalize_role(requested_role).value
            if requested_role is not None and str(requested_role).strip()
            else canon_role
        )
        if account_status is not None:
            resolved_status = normalize_account_status(account_status)
        else:
            resolved_status = AccountStatus.ACTIVE.value

        is_active_flag = resolved_status == AccountStatus.ACTIVE.value

        validate_password_strength(password, email=clean_email, full_name=clean_name)
        pw_hash = hash_password(password)
        now = _utc_now()
        user_id = f"usr-{uuid.uuid4().hex[:16]}"

        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            existing = session.scalar(
                select(UserReferenceORM).where(func.lower(UserReferenceORM.email) == clean_email)
            )
            if existing is not None:
                raise DuplicateEmailError("An account with this email address already exists.")

            # Resolve the requested hospital against the active facility directory.
            matched_fac = None
            if clean_hosp_id:
                matched_fac = session.get(FacilityORM, clean_hosp_id) or session.scalar(
                    select(FacilityORM).where(func.upper(FacilityORM.code) == clean_hosp_id.upper())
                )
            elif clean_hosp_name:
                matched_fac = session.get(FacilityORM, clean_hosp_name) or session.scalar(
                    select(FacilityORM).where(
                        or_(
                            func.lower(FacilityORM.name) == clean_hosp_name.lower(),
                            func.upper(FacilityORM.code) == clean_hosp_name.upper(),
                        )
                    )
                )

            if not allow_disabled_registration_override and (matched_fac is None or not matched_fac.is_active):
                raise ValueError("Select a hospital from the active hospital directory.")
            resolved_req_id = matched_fac.id if matched_fac is not None else clean_hosp_id
            resolved_req_name = clean_hosp_name or (matched_fac.name if matched_fac is not None else None)

            row = UserReferenceORM(
                id=user_id,
                username=clean_email,
                full_name=clean_name,
                display_name=clean_name,
                email=clean_email,
                hashed_password=pw_hash,
                role=canon_role,
                requested_role=req_role_val,
                account_status=resolved_status,
                is_active=is_active_flag,
                requested_hospital_name=resolved_req_name,
                requested_hospital_id=resolved_req_id,
                designation=clean_designation,
                role_assigned_at=now if is_active_flag else None,
                status_reason=None,
                token_version=1,
                created_at=now,
                updated_at=now,
                last_login_at=None,
            )
            session.add(row)
            try:
                session.flush()
            except IntegrityError as exc:
                raise DuplicateEmailError("An account with this email address already exists.") from exc

            session.add(
                UserRoleAssignmentORM(
                    user_id=user_id,
                    role_name=canon_role,
                    granted_by_user_id=None,
                    created_at=now,
                )
            )

            supplied_facility_ids = facility_ids if allow_disabled_registration_override else [matched_fac.id]
            clean_fac_ids = list(dict.fromkeys([fid.strip() for fid in (supplied_facility_ids or []) if fid and fid.strip()]))
            primary_id = primary_facility_id or (clean_fac_ids[0] if clean_fac_ids else None)
            for idx, fid in enumerate(clean_fac_ids):
                fac = session.get(FacilityORM, fid)
                if fac is None:
                    raise KeyError(f"Facility '{fid}' does not exist.")
                session.add(
                    UserFacilityAssignmentORM(
                        user_id=user_id,
                        facility_id=fid,
                        is_primary=(fid == primary_id) if primary_id else (idx == 0),
                        granted_by_user_id=None,
                        created_at=now,
                    )
                )

            session.flush()
            logger.info("Registered ERFlow user id=%s role=%s status=%s", user_id, canon_role, resolved_status)
            created_public = _orm_to_user_public(session, row)

        self.record_audit_event(
            event_type="USER_REGISTERED",
            resource_type="user",
            resource_id=user_id,
            facility_id=resolved_req_id,
            actor_user_id=user_id,
            actor_email=clean_email,
            actor_role=canon_role,
            details=f"Registered account with status '{resolved_status}'.",
            metadata={
                "account_status": resolved_status,
                "requested_role": req_role_val,
                "assigned_role": canon_role,
                "requested_hospital_id": resolved_req_id,
                "requested_hospital_name": resolved_req_name,
            },
        )
        return created_public

    def authenticate_user(
        self,
        *,
        email: str,
        password: str,
        client_ip: str = "unknown",
    ) -> IssuedSessionBundle:
        """Authenticate credentials with rate limiting, timing-safe Argon2id, and status enforcement."""
        clean_email = normalize_email(email)
        login_rate_limiter.check_allowed(client_ip, clean_email)

        with session_scope(self._session_factory) as session:
            user_row = session.scalar(
                select(UserReferenceORM).where(func.lower(UserReferenceORM.email) == clean_email)
            )
            stored_hash = user_row.hashed_password if user_row is not None else None
            password_ok = verify_password(stored_hash, password)

            if user_row is None or not stored_hash or not password_ok:
                login_rate_limiter.record_failure(client_ip, clean_email)
                logger.warning("Failed authentication attempt ip=%s", client_ip)
                raise InvalidCredentialsError("Invalid email or password.")

            status_val = (user_row.account_status or ("ACTIVE" if user_row.is_active else "DISABLED")).upper()
            if status_val != "ACTIVE" or not user_row.is_active:
                login_rate_limiter.record_failure(client_ip, clean_email)
                logger.warning("Blocked login for inactive account user_id=%s status=%s", user_row.id, status_val)
                raise _inactive_account_exception(status_val)

            now = _utc_now()
            user_row.last_login_at = now
            user_row.updated_at = now
            if password_needs_rehash(stored_hash):
                user_row.hashed_password = hash_password(password)

            login_rate_limiter.reset(client_ip, clean_email)
            bundle = self._issue_session_in_tx(session, user_row)
            logger.info("Authenticated user id=%s role=%s", user_row.id, bundle.user.role)
            return bundle

    def verify_access_token(self, raw_access_token: str) -> UserPublic:
        """Validate access JWT signature/expiry, revocation blacklist, and active user status + fresh RBAC grants."""
        claims = decode_jwt_token(raw_access_token, expected_type="access")
        user_id = claims["sub"]
        jti = claims["jti"]

        with session_scope(self._session_factory) as session:
            revoked = session.get(RevokedAccessTokenORM, jti)
            if revoked is not None:
                raise TokenValidationError("Session has been logged out or revoked.")

            user_row = session.get(UserReferenceORM, user_id)
            if user_row is None:
                raise TokenValidationError("Authenticated account no longer exists.")

            status_val = (user_row.account_status or ("ACTIVE" if user_row.is_active else "DISABLED")).upper()
            if status_val != "ACTIVE" or not user_row.is_active:
                raise _inactive_account_exception(status_val)

            return _orm_to_user_public(session, user_row)

    def refresh_session(self, raw_refresh_token: str) -> IssuedSessionBundle:
        """Validate and rotate a refresh token, revoking the family on replay detection."""
        decode_jwt_token(raw_refresh_token, expected_type="refresh")
        token_hash = hash_token_digest(raw_refresh_token)
        now = _utc_now()

        with session_scope(self._session_factory) as session:
            stored = session.scalar(
                select(RefreshTokenORM).where(RefreshTokenORM.token_hash == token_hash)
            )
            if stored is None:
                raise TokenValidationError("Refresh token not recognized.")

            if stored.revoked_at is not None:
                session.execute(
                    update(RefreshTokenORM)
                    .where(
                        RefreshTokenORM.family_id == stored.family_id,
                        RefreshTokenORM.revoked_at.is_(None),
                    )
                    .values(revoked_at=now)
                )
                session.commit()
                logger.warning("Refresh token replay detected for user_id=%s; family revoked.", stored.user_id)
                raise TokenValidationError("Refresh token has already been rotated or revoked.")

            expires_utc = _to_utc(stored.expires_at)
            if expires_utc is None or expires_utc <= now:
                stored.revoked_at = now
                session.commit()
                raise TokenExpiredError("Refresh session has expired. Please sign in again.")

            user_row = session.get(UserReferenceORM, stored.user_id)
            if user_row is None:
                stored.revoked_at = now
                session.commit()
                raise TokenValidationError("Account no longer exists.")

            status_val = (user_row.account_status or ("ACTIVE" if user_row.is_active else "DISABLED")).upper()
            if status_val != "ACTIVE" or not user_row.is_active:
                stored.revoked_at = now
                session.commit()
                raise _inactive_account_exception(status_val)

            new_bundle = self._issue_session_in_tx(session, user_row, family_id=stored.family_id)
            stored.revoked_at = now
            stored.replaced_by_id = new_bundle.refresh_jti
            logger.info("Rotated refresh session for user id=%s", user_row.id)
            return new_bundle

    def logout(
        self,
        *,
        raw_access_token: Optional[str] = None,
        raw_refresh_token: Optional[str] = None,
    ) -> None:
        """Revoke presented refresh token family and blacklist active access token JTI."""
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            expired_jtis = session.scalars(
                select(RevokedAccessTokenORM).where(RevokedAccessTokenORM.expires_at <= now)
            ).all()
            for item in expired_jtis:
                session.delete(item)

            if raw_access_token:
                try:
                    claims = decode_jwt_token(raw_access_token, expected_type="access")
                    jti = claims["jti"]
                    user_id = claims["sub"]
                    exp_dt = datetime.fromtimestamp(int(claims["exp"]), tz=timezone.utc)
                    if session.get(RevokedAccessTokenORM, jti) is None:
                        if session.get(UserReferenceORM, user_id) is not None:
                            session.add(
                                RevokedAccessTokenORM(
                                    jti=jti,
                                    user_id=user_id,
                                    expires_at=exp_dt,
                                    revoked_at=now,
                                )
                            )
                except TokenValidationError:
                    pass

            if raw_refresh_token:
                try:
                    claims = decode_jwt_token(raw_refresh_token, expected_type="refresh")
                    family_id = claims.get("fam")
                    if family_id:
                        session.execute(
                            update(RefreshTokenORM)
                            .where(
                                RefreshTokenORM.family_id == family_id,
                                RefreshTokenORM.revoked_at.is_(None),
                            )
                            .values(revoked_at=now)
                        )
                except TokenValidationError:
                    token_hash = hash_token_digest(raw_refresh_token)
                    stored = session.scalar(
                        select(RefreshTokenORM).where(RefreshTokenORM.token_hash == token_hash)
                    )
                    if stored is not None and stored.revoked_at is None:
                        stored.revoked_at = now

    def _revoke_all_user_refresh_tokens(self, session, user_id: str, now: datetime) -> None:
        session.execute(
            update(RefreshTokenORM)
            .where(
                RefreshTokenORM.user_id == user_id,
                RefreshTokenORM.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )

    def _audit_denied(
        self,
        *,
        actor: Optional[UserPublic],
        error_code: str,
        message: str,
        resource_type: str,
        resource_id: str,
        facility_id: Optional[str] = None,
    ) -> None:
        self.record_audit_event(
            event_type="ACCESS_DENIED",
            resource_type=resource_type,
            resource_id=resource_id,
            facility_id=facility_id,
            outcome="DENIED",
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            details=message,
            metadata={"error_code": error_code},
        )

    def _target_in_hospital_admin_scope(
        self,
        session,
        actor: UserPublic,
        target_row: UserReferenceORM,
        target_fac_ids: List[str],
    ) -> Tuple[bool, str]:
        actor_fac_ids = {f.id for f in (actor.facilities or []) if f.is_active}
        if not actor_fac_ids:
            return False, "Hospital Administrator has no authorized hospital assignments."

        if target_fac_ids:
            if not set(target_fac_ids).intersection(actor_fac_ids):
                return False, "Cannot manage a user outside your authorized hospital(s)."
            return True, ""

        # User has no active facility grants yet (e.g. users without active grants)
        if target_row.requested_hospital_id:
            if target_row.requested_hospital_id not in actor_fac_ids:
                return False, "User requested a different hospital outside your authorized scope."
            return True, ""

        if target_row.requested_hospital_name:
            matched_other = session.scalar(
                select(FacilityORM).where(
                    or_(
                        func.lower(FacilityORM.name) == target_row.requested_hospital_name.lower(),
                        func.upper(FacilityORM.code) == target_row.requested_hospital_name.upper(),
                    )
                )
            )
            if matched_other is not None and matched_other.id not in actor_fac_ids:
                return False, "User requested a different hospital outside your authorized scope."

        return True, ""

    def _enforce_admin_target_authority(
        self,
        session,
        *,
        actor: Optional[UserPublic],
        target_row: UserReferenceORM,
        new_role: Optional[str] = None,
        requested_facility_ids: Optional[List[str]] = None,
        resource_type: str = "user",
        allow_self: bool = False,
    ) -> None:
        if actor is None:
            return

        if not (allow_self and actor.id == target_row.id):
            allowed, err_code, err_msg = validate_role_management_authority(
                actor_user_id=actor.id,
                actor_role=actor.role,
                target_user_id=target_row.id,
                target_current_role=target_row.role or Role.VIEWER.value,
                target_new_role=new_role,
            )
            if not allowed:
                self._audit_denied(
                    actor=actor,
                    error_code=err_code,
                    message=err_msg,
                    resource_type=resource_type,
                    resource_id=target_row.id,
                )
                raise AuthorityForbiddenError(err_code, err_msg)

        if not is_super_admin(actor.role) and not (allow_self and actor.id == target_row.id):
            existing_assigns = session.scalars(
                select(UserFacilityAssignmentORM.facility_id).where(UserFacilityAssignmentORM.user_id == target_row.id)
            ).all()
            in_scope, reason = self._target_in_hospital_admin_scope(session, actor, target_row, list(existing_assigns))
            if not in_scope:
                self._audit_denied(
                    actor=actor,
                    error_code="CROSS_HOSPITAL_ACCESS_DENIED",
                    message=reason,
                    resource_type=resource_type,
                    resource_id=target_row.id,
                )
                raise AuthorityForbiddenError("CROSS_HOSPITAL_ACCESS_DENIED", reason)

            actor_fac_ids = {f.id for f in (actor.facilities or []) if f.is_active}
            if requested_facility_ids is not None:
                outside = [fid for fid in requested_facility_ids if fid not in actor_fac_ids]
                if outside:
                    msg = f"Hospital Administrators cannot grant unauthorized facility access: {outside}."
                    self._audit_denied(
                        actor=actor,
                        error_code="CROSS_HOSPITAL_ACCESS_DENIED",
                        message=msg,
                        resource_type=resource_type,
                        resource_id=target_row.id,
                        facility_id=outside[0],
                    )
                    raise AuthorityForbiddenError("CROSS_HOSPITAL_ACCESS_DENIED", msg)

    def set_account_status(
        self,
        user_id: str,
        account_status: str,
        *,
        reason: Optional[str] = None,
        actor: Optional[UserPublic] = None,
        allow_self: bool = False,
    ) -> UserPublic:
        """Transition user status (ACTIVE/SUSPENDED/DISABLED), revoke refresh tokens when inactive, and audit."""
        normalized = normalize_account_status(account_status)
        if normalized not in {AccountStatus.ACTIVE.value, AccountStatus.SUSPENDED.value, AccountStatus.DISABLED.value}:
            raise ValueError("Account status must be ACTIVE, SUSPENDED, or DISABLED.")
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            row = session.get(UserReferenceORM, user_id)
            if row is None:
                raise KeyError(f"User '{user_id}' not found.")

            self._enforce_admin_target_authority(
                session,
                actor=actor,
                target_row=row,
                resource_type="user_status",
                allow_self=allow_self,
            )

            prev_status = row.account_status
            row.account_status = normalized
            row.is_active = normalized == AccountStatus.ACTIVE.value
            if reason is not None:
                row.status_reason = reason.strip() or None
            row.token_version = int(row.token_version or 1) + 1
            row.updated_at = now
            if normalized != AccountStatus.ACTIVE.value:
                self._revoke_all_user_refresh_tokens(session, user_id, now)
            session.flush()
            result = _orm_to_user_public(session, row)

        self.record_audit_event(
            event_type="USER_STATUS_CHANGED",
            resource_type="user",
            resource_id=user_id,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else "CLI",
            details=f"Account status changed '{prev_status}' -> '{normalized}'.",
            metadata={"previous_status": prev_status, "new_status": normalized, "reason": reason},
        )
        return result

    def deactivate_own_account(
        self,
        user_id: str,
        current_password: str,
        raw_access_token: Optional[str] = None,
    ) -> UserPublic:
        with session_scope(self._session_factory) as session:
            row = session.get(UserReferenceORM, user_id)
            if row is None:
                raise KeyError(f"User '{user_id}' not found.")
            if not verify_password(row.hashed_password, current_password):
                raise InvalidCredentialsError("Invalid password confirmation.")
            actor_pub = _orm_to_user_public(session, row)
        updated = self.set_account_status(user_id, AccountStatus.DISABLED.value, actor=actor_pub, allow_self=True)
        if raw_access_token:
            self.logout(raw_access_token=raw_access_token)
        return updated

    def update_user_role(
        self,
        user_id: str,
        role: str,
        *,
        designation: Optional[str] = None,
        facility_ids: Optional[List[str]] = None,
        primary_facility_id: Optional[str] = None,
        actor: Optional[UserPublic] = None,
    ) -> UserPublic:
        """Assign an RBAC role to a user with hierarchical privilege checks, token synchronization, and audit trail."""
        canon_role = normalize_role(role).value
        now = _utc_now()
        clean_facs: Optional[List[str]] = (
            list(dict.fromkeys([f.strip() for f in facility_ids if f and f.strip()]))
            if facility_ids is not None
            else None
        )
        with session_scope(self._session_factory) as session:
            row = session.get(UserReferenceORM, user_id)
            if row is None:
                raise KeyError(f"User '{user_id}' not found.")

            self._enforce_admin_target_authority(
                session,
                actor=actor,
                target_row=row,
                new_role=canon_role,
                requested_facility_ids=clean_facs,
                resource_type="user_role",
            )

            prev_role = normalize_role(row.role or Role.VIEWER.value).value
            row.role = canon_role
            row.role_assigned_at = now
            if designation is not None:
                row.designation = designation.strip() or None
            row.token_version = int(row.token_version or 1) + 1
            row.updated_at = now

            existing_assignments = session.scalars(
                select(UserRoleAssignmentORM).where(UserRoleAssignmentORM.user_id == user_id)
            ).all()
            for item in existing_assignments:
                session.delete(item)
            session.flush()
            session.add(
                UserRoleAssignmentORM(
                    user_id=user_id,
                    role_name=canon_role,
                    granted_by_user_id=actor.id if actor else None,
                    created_at=now,
                )
            )

            if clean_facs is not None:
                for fid in clean_facs:
                    if session.get(FacilityORM, fid) is None:
                        raise KeyError(f"Facility '{fid}' not found.")
                for assign in session.scalars(select(UserFacilityAssignmentORM).where(UserFacilityAssignmentORM.user_id == user_id)).all():
                    session.delete(assign)
                session.flush()
                eff_primary = primary_facility_id if primary_facility_id in clean_facs else (clean_facs[0] if clean_facs else None)
                for fid in clean_facs:
                    session.add(
                        UserFacilityAssignmentORM(
                            user_id=user_id,
                            facility_id=fid,
                            is_primary=(fid == eff_primary),
                            granted_by_user_id=actor.id if actor else None,
                            created_at=now,
                        )
                    )

            # Revoke active refresh tokens on role change so subsequent sessions always mint updated claims
            if ROLE_HIERARCHY_RANK.get(Role(canon_role), 0) < ROLE_HIERARCHY_RANK.get(Role(prev_role), 0):
                self._revoke_all_user_refresh_tokens(session, user_id, now)

            session.flush()
            result = _orm_to_user_public(session, row)

        self.record_audit_event(
            event_type="ROLE_ASSIGNED",
            resource_type="user_role",
            resource_id=user_id,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else "CLI",
            details=f"Role updated '{prev_role}' -> '{canon_role}' for user '{user_id}'.",
            metadata={"previous_role": prev_role, "new_role": canon_role, "facility_ids": clean_facs},
        )
        return result

    def set_user_facilities(
        self,
        user_id: str,
        facility_ids: List[str],
        *,
        primary_facility_id: Optional[str] = None,
        actor: Optional[UserPublic] = None,
    ) -> UserPublic:
        """Replace user's authorized facilities with actor authority & hospital scope checks."""
        clean_ids = list(dict.fromkeys([f.strip() for f in facility_ids if f and f.strip()]))
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            row = session.get(UserReferenceORM, user_id)
            if row is None:
                raise KeyError(f"User '{user_id}' not found.")

            self._enforce_admin_target_authority(
                session,
                actor=actor,
                target_row=row,
                requested_facility_ids=clean_ids,
                resource_type="user_facilities",
            )

            for fid in clean_ids:
                if session.get(FacilityORM, fid) is None:
                    raise KeyError(f"Facility '{fid}' not found.")

            existing_assigns = session.scalars(
                select(UserFacilityAssignmentORM).where(UserFacilityAssignmentORM.user_id == user_id)
            ).all()
            previous_ids = [a.facility_id for a in existing_assigns]

            # Hospital Admins cannot silently strip assignments to other hospitals they don't manage
            if actor is not None and not is_super_admin(actor.role):
                actor_fac_ids = {f.id for f in (actor.facilities or []) if f.is_active}
                preserved_other = [fid for fid in previous_ids if fid not in actor_fac_ids]
                final_ids = list(dict.fromkeys(clean_ids + preserved_other))
            else:
                final_ids = clean_ids

            for assign in existing_assigns:
                session.delete(assign)
            session.flush()

            effective_primary = primary_facility_id if primary_facility_id in final_ids else (final_ids[0] if final_ids else None)
            for fid in final_ids:
                session.add(
                    UserFacilityAssignmentORM(
                        user_id=user_id,
                        facility_id=fid,
                        is_primary=(fid == effective_primary),
                        granted_by_user_id=actor.id if actor else None,
                        created_at=now,
                    )
                )
            row.token_version = int(row.token_version or 1) + 1
            row.updated_at = now
            session.flush()
            result = _orm_to_user_public(session, row)

        self.record_audit_event(
            event_type="FACILITY_ACCESS_UPDATED",
            resource_type="user_facilities",
            resource_id=user_id,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            details=f"Authorized facilities updated {previous_ids} -> {result.facilities and [f.id for f in result.facilities]}.",
            metadata={"previous_facilities": previous_ids, "new_facilities": [f.id for f in result.facilities]},
        )
        return result

    def list_users(
        self,
        *,
        actor: Optional[UserPublic] = None,
        search: Optional[str] = None,
        role: Optional[str] = None,
        assigned_role: Optional[str] = None,
        requested_role: Optional[str] = None,
        account_status: Optional[str] = None,
        facility_id: Optional[str] = None,
    ) -> List[UserPublic]:
        """List registered users, enforcing hospital-level isolation for HOSPITAL_ADMIN and filtering."""
        effective_assigned = assigned_role or role
        norm_role_filter = (
            normalize_role(effective_assigned).value
            if effective_assigned and effective_assigned.strip() and effective_assigned.strip().upper() != "ALL"
            else None
        )
        norm_req_role_filter = (
            normalize_role(requested_role).value
            if requested_role and requested_role.strip() and requested_role.strip().upper() != "ALL"
            else None
        )
        norm_status_filter = normalize_account_status(account_status) if account_status and account_status.strip() and account_status.strip().upper() != "ALL" else None
        clean_search = str(search or "").strip().lower()
        clean_fac_filter = str(facility_id or "").strip()

        with session_scope(self._session_factory) as session:
            rows = session.scalars(
                select(UserReferenceORM)
                .where(UserReferenceORM.email.is_not(None))
                .order_by(UserReferenceORM.created_at.desc())
            ).all()

            results: List[UserPublic] = []
            actor_is_super = actor is None or is_super_admin(actor.role)
            for row in rows:
                if not actor_is_super and actor is not None:
                    assign_ids = list(
                        session.scalars(
                            select(UserFacilityAssignmentORM.facility_id).where(UserFacilityAssignmentORM.user_id == row.id)
                        ).all()
                    )
                    in_scope, _ = self._target_in_hospital_admin_scope(session, actor, row, assign_ids)
                    if not in_scope:
                        continue

                pub = _orm_to_user_public(session, row)
                if norm_role_filter and (pub.assigned_role or pub.role) != norm_role_filter:
                    continue
                if norm_req_role_filter and pub.requested_role != norm_req_role_filter:
                    continue
                if norm_status_filter and pub.account_status != norm_status_filter:
                    continue
                if clean_fac_filter:
                    fac_match = any(f.id == clean_fac_filter for f in pub.facilities) or (pub.requested_hospital_id == clean_fac_filter)
                    if not fac_match:
                        continue
                if clean_search:
                    haystack = " ".join(
                        [
                            pub.full_name or "",
                            pub.email or "",
                            pub.designation or "",
                            pub.requested_hospital_name or "",
                            pub.requested_hospital_id or "",
                        ]
                    ).lower()
                    if clean_search not in haystack:
                        continue
                results.append(pub)
            return results

    def list_public_hospitals(self) -> List[PublicHospitalOption]:
        """Expose non-sensitive hospital directory (id, code, name) for signup onboarding selection."""
        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            rows = session.scalars(
                select(FacilityORM)
                .where(FacilityORM.is_active.is_(True))
                .order_by(FacilityORM.name.asc())
            ).all()
            return [PublicHospitalOption(id=r.id, code=r.code, name=r.name) for r in rows]

    def bootstrap_super_admin_from_env(
        self,
        *,
        email_env: str = "ERFLOW_BOOTSTRAP_SUPER_ADMIN_EMAIL",
        password_env: str = "ERFLOW_BOOTSTRAP_SUPER_ADMIN_PASSWORD",
        name_env: str = "ERFLOW_BOOTSTRAP_SUPER_ADMIN_NAME",
    ) -> Tuple[Optional[UserPublic], bool]:
        """Provision initial SUPER_ADMIN from environment variables without hardcoded secrets."""
        import os

        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            existing_super = session.scalars(
                select(UserReferenceORM).where(
                    UserReferenceORM.role.in_([Role.SUPER_ADMIN.value, "ADMINISTRATOR"])
                )
            ).first()
            if existing_super is not None:
                return _orm_to_user_public(session, existing_super), False

        raw_email = (os.getenv(email_env) or "").strip()
        raw_pw = os.getenv(password_env) or ""
        if not raw_email or not raw_pw:
            return None, False

        full_name = (os.getenv(name_env) or "ERFlow Super Administrator").strip()
        with session_scope(self._session_factory) as session:
            all_facs = [r.id for r in session.scalars(select(FacilityORM)).all()]
        created = self.create_user(
            full_name=full_name,
            email=raw_email,
            password=raw_pw,
            role=Role.SUPER_ADMIN.value,
            requested_role=Role.SUPER_ADMIN.value,
            designation="Platform Super Administrator",
            facility_ids=all_facs or [DEFAULT_FACILITY_ID],
            primary_facility_id=DEFAULT_FACILITY_ID if DEFAULT_FACILITY_ID in all_facs else None,
            account_status=AccountStatus.ACTIVE.value,
            allow_disabled_registration_override=True,
        )
        self.record_audit_event(
            event_type="SUPER_ADMIN_BOOTSTRAPPED",
            resource_type="user",
            resource_id=created.id,
            actor_user_id=created.id,
            actor_email=created.email,
            actor_role=created.role,
            details="Bootstrapped initial SUPER_ADMIN from environment configuration.",
        )
        return created, True

    def list_facilities(self, *, user: Optional[UserPublic] = None) -> List[FacilitySummary]:
        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            if user is not None and not is_super_admin(user.role):
                return list(user.facilities)
            rows = session.scalars(select(FacilityORM).order_by(FacilityORM.id.asc())).all()
            return [_facility_to_summary(r) for r in rows]

    def get_facility(self, facility_id: str) -> FacilitySummary:
        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            row = session.get(FacilityORM, facility_id)
            if row is None:
                raise KeyError(f"Facility '{facility_id}' not found.")
            return _facility_to_summary(row)

    def create_facility(
        self,
        *,
        facility_id: str,
        code: str,
        name: str,
        total_beds: Optional[float] = None,
        occupancy_tolerance_pct: float = 15.0,
        severity_min: float = 1.0,
        severity_max: float = 5.0,
        actor: Optional[UserPublic] = None,
    ) -> FacilitySummary:
        if severity_min >= severity_max:
            raise ValueError("severity_min must be strictly less than severity_max.")
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            if session.get(FacilityORM, facility_id) is not None:
                raise ValueError(f"Facility '{facility_id}' already exists.")
            row = FacilityORM(
                id=facility_id.strip(),
                code=code.strip().upper(),
                name=name.strip(),
                total_beds=total_beds,
                occupancy_tolerance_pct=occupancy_tolerance_pct,
                severity_min=severity_min,
                severity_max=severity_max,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            summary = _facility_to_summary(row)

        self.record_audit_event(
            event_type="FACILITY_CREATED",
            resource_type="facility",
            resource_id=summary.id,
            facility_id=summary.id,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            details=f"Created facility '{summary.id}' ({summary.name}).",
        )
        return summary

    def update_facility_config(
        self,
        facility_id: str,
        *,
        updates: Dict[str, Any],
        actor: Optional[UserPublic] = None,
    ) -> FacilitySummary:
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            self._ensure_default_facility_in_tx(session)
            row = session.get(FacilityORM, facility_id)
            if row is None:
                raise KeyError(f"Facility '{facility_id}' not found.")

            new_sev_min = updates.get("severity_min", row.severity_min)
            new_sev_max = updates.get("severity_max", row.severity_max)
            if new_sev_min >= new_sev_max:
                raise ValueError("severity_min must be strictly less than severity_max.")

            for field_name in ("name", "total_beds", "occupancy_tolerance_pct", "severity_min", "severity_max", "is_active"):
                if field_name in updates and updates[field_name] is not None:
                    setattr(row, field_name, updates[field_name])
            row.updated_at = now
            session.flush()
            summary = _facility_to_summary(row)

        self.record_audit_event(
            event_type="FACILITY_CONFIG_UPDATED",
            resource_type="facility",
            resource_id=facility_id,
            facility_id=facility_id,
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            details=f"Updated configuration for facility '{facility_id}'.",
            metadata={"updated_fields": sorted(k for k, v in updates.items() if v is not None)},
        )
        return summary

    def get_system_settings(self) -> Dict[str, Any]:
        with session_scope(self._session_factory) as session:
            rows = session.scalars(select(SystemSettingORM).order_by(SystemSettingORM.key.asc())).all()
            return {r.key: r.value_json.get("value") if isinstance(r.value_json, dict) and "value" in r.value_json else r.value_json for r in rows}

    def update_system_settings(
        self,
        settings_map: Dict[str, Any],
        *,
        actor: Optional[UserPublic] = None,
    ) -> Dict[str, Any]:
        now = _utc_now()
        with session_scope(self._session_factory) as session:
            for key, value in settings_map.items():
                clean_key = str(key).strip()
                if not clean_key:
                    continue
                existing = session.get(SystemSettingORM, clean_key)
                wrapped = {"value": value}
                if existing is None:
                    session.add(
                        SystemSettingORM(
                            key=clean_key,
                            value_json=wrapped,
                            updated_by_user_id=actor.id if actor else None,
                            updated_at=now,
                        )
                    )
                else:
                    existing.value_json = wrapped
                    existing.updated_by_user_id = actor.id if actor else None
                    existing.updated_at = now
            session.flush()
        result = self.get_system_settings()
        self.record_audit_event(
            event_type="SYSTEM_SETTINGS_UPDATED",
            resource_type="system_settings",
            actor_user_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            actor_role=actor.role if actor else None,
            details=f"Updated system settings keys: {sorted(settings_map.keys())}",
        )
        return result

    def list_audit_events(
        self,
        *,
        limit: int = 100,
        event_type: Optional[str] = None,
        facility_id: Optional[str] = None,
    ) -> List[AuthorizationAuditEventPublic]:
        with session_scope(self._session_factory) as session:
            stmt = select(AuthorizationAuditEventORM).order_by(AuthorizationAuditEventORM.id.desc())
            if event_type:
                stmt = stmt.where(AuthorizationAuditEventORM.event_type == event_type)
            if facility_id:
                stmt = stmt.where(AuthorizationAuditEventORM.facility_id == facility_id)
            rows = session.scalars(stmt.limit(max(1, min(500, limit)))).all()
            return [
                AuthorizationAuditEventPublic(
                    id=r.id,
                    actor_user_id=r.actor_user_id,
                    actor_email=r.actor_email,
                    actor_role=r.actor_role,
                    event_type=r.event_type,
                    resource_type=r.resource_type,
                    resource_id=r.resource_id,
                    facility_id=r.facility_id,
                    outcome=r.outcome,
                    details=r.details,
                    metadata=r.metadata_json,
                    created_at=_format_iso(r.created_at) or _format_iso(_utc_now()),
                )
                for r in rows
            ]


auth_service = ERFlowAuthService()
