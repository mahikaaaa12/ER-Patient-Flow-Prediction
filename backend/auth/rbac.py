"""Centralized Role-Based Access Control (RBAC) roles, hierarchy, permissions, and facility defaults for ERFlow."""

from __future__ import annotations

from enum import Enum
from typing import Dict, FrozenSet, List, Optional, Tuple, Union

DEFAULT_FACILITY_ID = "default-ed"
DEFAULT_FACILITY_NAME = "Main Emergency Department"


class Role(str, Enum):
    SUPER_ADMIN = "SUPER_ADMIN"
    HOSPITAL_ADMIN = "HOSPITAL_ADMIN"
    ER_MANAGER = "ER_MANAGER"
    DOCTOR = "DOCTOR"
    NURSE = "NURSE"
    DATA_ANALYST = "DATA_ANALYST"
    VIEWER = "VIEWER"


class AccountStatus(str, Enum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DISABLED = "DISABLED"


class Permission(str, Enum):
    USERS_MANAGE = "users:manage"
    ROLES_ASSIGN = "roles:assign"
    HOSPITAL_ADMINS_ASSIGN = "hospital_admins:assign"
    FACILITIES_READ = "facilities:read"
    FACILITIES_CONFIGURE = "facilities:configure"
    SYSTEM_SETTINGS_MANAGE = "system_settings:manage"
    MONITORING_ADMIN_VIEW = "monitoring:admin_view"
    MONITORING_VIEW = "monitoring:view"
    DASHBOARD_VIEW = "dashboard:view"
    FORECAST_VIEW = "forecast:view"
    HISTORY_INGEST = "history:ingest"
    PREDICTIONS_READ = "predictions:read"
    FLOW_PATTERNS_VIEW = "flow_patterns:view"
    SIMULATOR_USE = "simulator:use"
    SURGE_VIEW = "surge:view"
    SURGE_ACKNOWLEDGE = "surge:acknowledge"
    RECOMMENDATIONS_REVIEW = "recommendations:review"
    REPORTS_VIEW = "reports:view"
    ACTION_QUEUE_VIEW = "action_queue:view"
    ACTION_QUEUE_CREATE = "action_queue:create"
    ACTION_QUEUE_ACKNOWLEDGE = "action_queue:acknowledge"
    ACTION_QUEUE_MANAGE = "action_queue:manage"
    CHATBOT_ACCESS = "chatbot:access"
    CHATBOT_USE = "chatbot:use"
    CHATBOT_SESSION_MANAGE = "chatbot_session:manage"


_ROLE_ALIASES: Dict[str, Role] = {
    "SUPER_ADMIN": Role.SUPER_ADMIN,
    "ADMINISTRATOR": Role.SUPER_ADMIN,
    "ADMIN": Role.SUPER_ADMIN,
    "HOSPITAL_ADMIN": Role.HOSPITAL_ADMIN,
    "HOSPITAL_ADMINISTRATOR": Role.HOSPITAL_ADMIN,
    "ER_MANAGER": Role.ER_MANAGER,
    "MANAGER": Role.ER_MANAGER,
    "DOCTOR": Role.DOCTOR,
    "PHYSICIAN": Role.DOCTOR,
    "NURSE": Role.NURSE,
    "CHARGE_NURSE": Role.NURSE,
    "CLINICIAN": Role.NURSE,
    "DATA_ANALYST": Role.DATA_ANALYST,
    "ANALYST": Role.DATA_ANALYST,
    "VIEWER": Role.VIEWER,
    "USER": Role.VIEWER,
}

# Hospital-level roles that a HOSPITAL_ADMIN is permitted to assign within their authorized hospitals
HOSPITAL_ASSIGNABLE_ROLES: FrozenSet[Role] = frozenset({
    Role.ER_MANAGER,
    Role.DOCTOR,
    Role.NURSE,
    Role.DATA_ANALYST,
    Role.VIEWER,
})

# Elevated administrative roles manageable strictly by SUPER_ADMIN
SUPER_ADMIN_ONLY_ROLES: FrozenSet[Role] = frozenset({
    Role.SUPER_ADMIN,
    Role.HOSPITAL_ADMIN,
})

ROLE_HIERARCHY_RANK: Dict[Role, int] = {
    Role.SUPER_ADMIN: 70,
    Role.HOSPITAL_ADMIN: 60,
    Role.ER_MANAGER: 50,
    Role.DOCTOR: 40,
    Role.NURSE: 40,
    Role.DATA_ANALYST: 30,
    Role.VIEWER: 10,
}


def normalize_role(raw_role: Union[str, Role, None]) -> Role:
    """Normalize a canonical role name or legacy alias into a canonical Role enum value."""
    if isinstance(raw_role, Role):
        return raw_role
    cleaned = str(raw_role or "").strip().upper()
    if cleaned in _ROLE_ALIASES:
        return _ROLE_ALIASES[cleaned]
    raise ValueError(f"Unsupported role '{raw_role}'. Valid roles: {[r.value for r in Role]}")


def normalize_account_status(raw_status: Union[str, AccountStatus, None]) -> str:
    """Normalize a user account lifecycle status."""
    if isinstance(raw_status, AccountStatus):
        return raw_status.value
    cleaned = str(raw_status or "").strip().upper()
    valid = {s.value for s in AccountStatus}
    if cleaned in valid:
        return cleaned
    raise ValueError(f"Unsupported account_status '{raw_status}'. Valid statuses: {sorted(valid)}")


ROLE_PERMISSIONS: Dict[Role, FrozenSet[Permission]] = {
    Role.SUPER_ADMIN: frozenset(Permission),
    Role.HOSPITAL_ADMIN: frozenset({
        Permission.USERS_MANAGE,
        Permission.ROLES_ASSIGN,
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.HISTORY_INGEST,
        Permission.FLOW_PATTERNS_VIEW,
        Permission.SIMULATOR_USE,
        Permission.FACILITIES_READ,
        Permission.FACILITIES_CONFIGURE,
        Permission.PREDICTIONS_READ,
        Permission.SURGE_VIEW,
        Permission.SURGE_ACKNOWLEDGE,
        Permission.RECOMMENDATIONS_REVIEW,
        Permission.ACTION_QUEUE_VIEW,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_USE,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
    Role.ER_MANAGER: frozenset({
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.HISTORY_INGEST,
        Permission.FLOW_PATTERNS_VIEW,
        Permission.SIMULATOR_USE,
        Permission.FACILITIES_READ,
        Permission.PREDICTIONS_READ,
        Permission.SURGE_VIEW,
        Permission.SURGE_ACKNOWLEDGE,
        Permission.RECOMMENDATIONS_REVIEW,
        Permission.MONITORING_VIEW,
        Permission.ACTION_QUEUE_VIEW,
        Permission.ACTION_QUEUE_CREATE,
        Permission.ACTION_QUEUE_ACKNOWLEDGE,
        Permission.ACTION_QUEUE_MANAGE,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_USE,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
    Role.DOCTOR: frozenset({
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.FACILITIES_READ,
        Permission.PREDICTIONS_READ,
        Permission.SURGE_VIEW,
        Permission.SURGE_ACKNOWLEDGE,
        Permission.RECOMMENDATIONS_REVIEW,
        Permission.ACTION_QUEUE_VIEW,
        Permission.ACTION_QUEUE_ACKNOWLEDGE,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_USE,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
    Role.NURSE: frozenset({
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.FLOW_PATTERNS_VIEW,
        Permission.FACILITIES_READ,
        Permission.PREDICTIONS_READ,
        Permission.SURGE_VIEW,
        Permission.SURGE_ACKNOWLEDGE,
        Permission.RECOMMENDATIONS_REVIEW,
        Permission.ACTION_QUEUE_VIEW,
        Permission.ACTION_QUEUE_CREATE,
        Permission.ACTION_QUEUE_ACKNOWLEDGE,
        Permission.ACTION_QUEUE_MANAGE,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_USE,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
    Role.DATA_ANALYST: frozenset({
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.FLOW_PATTERNS_VIEW,
        Permission.SIMULATOR_USE,
        Permission.FACILITIES_READ,
        Permission.PREDICTIONS_READ,
        Permission.SURGE_VIEW,
        Permission.RECOMMENDATIONS_REVIEW,
        Permission.MONITORING_VIEW,
        Permission.ACTION_QUEUE_VIEW,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_USE,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
    Role.VIEWER: frozenset({
        Permission.DASHBOARD_VIEW,
        Permission.FORECAST_VIEW,
        Permission.FACILITIES_READ,
        Permission.PREDICTIONS_READ,
        Permission.REPORTS_VIEW,
        Permission.CHATBOT_ACCESS,
        Permission.CHATBOT_SESSION_MANAGE,
    }),
}


def get_permissions_for_role(raw_role: Union[str, Role, None], *, account_status: Optional[str] = None) -> List[str]:
    """Return sorted permission strings assigned to an active role; pending/inactive accounts receive none."""
    if account_status is not None and str(account_status).strip().upper() != AccountStatus.ACTIVE.value:
        return []
    role = normalize_role(raw_role)
    return sorted(p.value for p in ROLE_PERMISSIONS[role])


def role_has_permission(raw_role: Union[str, Role, None], permission: Union[str, Permission]) -> bool:
    """Return True if the canonical role grants the specified permission."""
    try:
        role = normalize_role(raw_role)
        perm = permission if isinstance(permission, Permission) else Permission(str(permission))
    except ValueError:
        return False
    return perm in ROLE_PERMISSIONS[role]


def is_super_admin(raw_role: Union[str, Role, None]) -> bool:
    try:
        return normalize_role(raw_role) == Role.SUPER_ADMIN
    except ValueError:
        return False


def get_assignable_roles_for_actor(raw_actor_role: Union[str, Role, None]) -> List[str]:
    """Return roles that an actor is authorized to assign to non-self users."""
    try:
        actor = normalize_role(raw_actor_role)
    except ValueError:
        return []
    if actor == Role.SUPER_ADMIN:
        return [r.value for r in Role]
    if actor == Role.HOSPITAL_ADMIN:
        return [r.value for r in Role if r in HOSPITAL_ASSIGNABLE_ROLES]
    return []


def validate_role_management_authority(
    *,
    actor_user_id: Optional[str],
    actor_role: Union[str, Role, None],
    target_user_id: str,
    target_current_role: Union[str, Role, None],
    target_new_role: Optional[Union[str, Role]] = None,
) -> Tuple[bool, str, str]:
    """
    Validate administrative authority to manage/assign roles for target_user_id.
    Returns (allowed, error_code, error_message).
    """
    try:
        actor = normalize_role(actor_role)
    except ValueError:
        return False, "INSUFFICIENT_PERMISSIONS", "Actor role is invalid for user management."

    if actor not in (Role.SUPER_ADMIN, Role.HOSPITAL_ADMIN):
        return False, "INSUFFICIENT_PERMISSIONS", f"Role '{actor.value}' cannot manage user roles or accounts."

    if actor_user_id and actor_user_id == target_user_id:
        return False, "SELF_MODIFICATION_FORBIDDEN", "Administrators cannot promote, demote, or modify their own role/status via admin endpoints."

    curr_role = normalize_role(target_current_role)
    new_role = normalize_role(target_new_role) if target_new_role is not None else None

    if actor == Role.HOSPITAL_ADMIN:
        if curr_role in SUPER_ADMIN_ONLY_ROLES:
            return (
                False,
                "PRIVILEGE_ESCALATION_DENIED",
                f"Hospital Administrators cannot modify accounts with role '{curr_role.value}'. Super Admin authority is required.",
            )
        if new_role is not None and new_role not in HOSPITAL_ASSIGNABLE_ROLES:
            return (
                False,
                "PRIVILEGE_ESCALATION_DENIED",
                f"Hospital Administrators cannot assign privileged administrative role '{new_role.value}'.",
            )

    return True, "", ""
