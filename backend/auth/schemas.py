"""Pydantic request and response schemas for ERFlow authentication, RBAC, facilities, and auditing."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from .rbac import AccountStatus, Role, normalize_account_status, normalize_role

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def normalize_email(value: str) -> str:
    cleaned = str(value or "").strip().lower()
    if not cleaned or len(cleaned) > 255 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Please provide a valid email address.")
    return cleaned


class PublicHospitalOption(BaseModel):
    id: str
    code: str
    name: str


class FacilitySummary(BaseModel):
    id: str
    code: str
    name: str
    total_beds: Optional[float] = None
    occupancy_tolerance_pct: float = 15.0
    severity_min: float = 1.0
    severity_max: float = 5.0
    is_active: bool = True
    is_primary: bool = False


class UserPublic(BaseModel):
    id: str
    full_name: str
    email: str
    role: str
    assigned_role: Optional[str] = None
    requested_role: Optional[str] = None
    designation: Optional[str] = None
    requested_hospital_name: Optional[str] = None
    requested_hospital_id: Optional[str] = None
    role_assigned_at: Optional[str] = None
    status_reason: Optional[str] = None
    token_version: int = 1
    permissions: List[str] = Field(default_factory=list)
    facilities: List[FacilitySummary] = Field(default_factory=list)
    account_status: str
    created_at: str
    updated_at: Optional[str] = None
    last_login_at: Optional[str] = None


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=160)
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=12, max_length=128)
    hospital_name: Optional[str] = Field(default=None, max_length=160)
    hospital_id: Optional[str] = Field(default=None, max_length=64)
    designation: Optional[str] = Field(default=None, max_length=120)
    requested_role: Optional[str] = Field(default=Role.VIEWER.value, max_length=64)

    @field_validator("full_name")
    @classmethod
    def _clean_full_name(cls, v: str) -> str:
        cleaned = " ".join(str(v or "").strip().split())
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return normalize_email(v)

    @field_validator("hospital_name", "hospital_id", "designation")
    @classmethod
    def _clean_optional_text(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = " ".join(str(v).strip().split())
        return cleaned or None

    @field_validator("requested_role")
    @classmethod
    def _validate_requested_role(cls, v: Optional[str]) -> str:
        if v is None or not str(v).strip():
            return Role.VIEWER.value
        role = normalize_role(v)
        if role in {Role.SUPER_ADMIN, Role.HOSPITAL_ADMIN}:
            raise ValueError("Administrative roles can only be assigned by an authorized administrator or bootstrap process.")
        return role.value


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return normalize_email(v)


class DeactivateSelfRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)


class AdminUpdateUserStatusRequest(BaseModel):
    account_status: str = Field(..., min_length=4, max_length=32)
    reason: Optional[str] = Field(default=None, max_length=300)

    @field_validator("account_status")
    @classmethod
    def _validate_status(cls, v: str) -> str:
        norm = normalize_account_status(v)
        if norm not in {
            AccountStatus.ACTIVE.value,
            AccountStatus.SUSPENDED.value,
            AccountStatus.DISABLED.value,
        }:
            raise ValueError("Administrators may only transition accounts to ACTIVE, SUSPENDED, or DISABLED.")
        return norm


class AdminAccountReasonRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=300)


class AdminUpdateUserRoleRequest(BaseModel):
    role: Optional[str] = Field(default=None, min_length=2, max_length=64)
    assigned_role: Optional[str] = Field(default=None, min_length=2, max_length=64)
    designation: Optional[str] = Field(default=None, max_length=120)
    facility_ids: Optional[List[str]] = Field(default=None)
    primary_facility_id: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _sync_assigned_role(self) -> "AdminUpdateUserRoleRequest":
        chosen = self.assigned_role or self.role
        if not chosen:
            raise ValueError("A target role or assigned_role must be provided.")
        self.role = normalize_role(chosen).value
        self.assigned_role = self.role
        return self


class AdminSetUserFacilitiesRequest(BaseModel):
    facility_ids: List[str] = Field(default_factory=list)
    primary_facility_id: Optional[str] = Field(default=None, max_length=64)


class CreateFacilityRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
    code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=160)
    total_beds: Optional[float] = Field(default=None, gt=0.0)
    occupancy_tolerance_pct: float = Field(default=15.0, ge=0.0, le=50.0)
    severity_min: float = Field(default=1.0)
    severity_max: float = Field(default=5.0)


class UpdateFacilityConfigRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=160)
    total_beds: Optional[float] = Field(default=None, gt=0.0)
    occupancy_tolerance_pct: Optional[float] = Field(default=None, ge=0.0, le=50.0)
    severity_min: Optional[float] = None
    severity_max: Optional[float] = None
    is_active: Optional[bool] = None


class SystemSettingsUpdateRequest(BaseModel):
    settings: Dict[str, Any] = Field(default_factory=dict)


class SurgeAcknowledgeRequest(BaseModel):
    facility_id: Optional[str] = Field(default=None, max_length=64)
    severity: Optional[str] = Field(default=None, max_length=32)
    notes: Optional[str] = Field(default=None, max_length=500)
    confirmed_surge: Optional[bool] = Field(
        default=None,
        description="Optional operator verification of whether the alert represented a true clinical/operational surge",
    )
    predicted_is_surge: Optional[bool] = Field(
        default=True,
        description="Whether the surge detector fired an active alert for this event",
    )
    detection_delay_hours: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=168.0,
        description="Optional observed lag (hours) between surge onset and detector alert",
    )


class AuthorizationAuditEventPublic(BaseModel):
    id: int
    actor_user_id: Optional[str] = None
    actor_email: Optional[str] = None
    actor_role: Optional[str] = None
    event_type: str
    resource_type: str
    resource_id: Optional[str] = None
    facility_id: Optional[str] = None
    outcome: str
    details: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    created_at: str


class AuthSessionResponse(BaseModel):
    authenticated: bool
    user: UserPublic
    csrf_token: str = ""
    token_type: str = "http_only_cookie"
    expires_at: str = ""
    message: Optional[str] = None


class AuthConfigResponse(BaseModel):
    registration_enabled: bool
    password_min_length: int
    session_transport: str = "http_only_cookie"
    available_roles: List[str] = Field(default_factory=lambda: [Role.ER_MANAGER.value, Role.DOCTOR.value, Role.NURSE.value, Role.DATA_ANALYST.value, Role.VIEWER.value])
    hospitals: List[PublicHospitalOption] = Field(default_factory=list)


class LogoutResponse(BaseModel):
    authenticated: bool = False
    message: str


class InternalIntrospectResponse(BaseModel):
    valid: bool
    user: Optional[UserPublic] = None
