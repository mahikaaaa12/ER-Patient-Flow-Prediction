"""Authentication, RBAC permissions, password hashing, token lifecycle, and authorization guards for ERFlow."""

from .config import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    AuthConfig,
    AuthConfigurationError,
    get_auth_config,
)
from .rbac import (
    DEFAULT_FACILITY_ID,
    DEFAULT_FACILITY_NAME,
    ROLE_PERMISSIONS,
    Permission,
    Role,
    get_permissions_for_role,
    normalize_role,
    role_has_permission,
)
from .service import (
    AccountDisabledError,
    DuplicateEmailError,
    ERFlowAuthService,
    InvalidCredentialsError,
    RegistrationDisabledError,
    auth_service,
)

__all__ = [
    "ACCESS_COOKIE_NAME",
    "CSRF_COOKIE_NAME",
    "DEFAULT_FACILITY_ID",
    "DEFAULT_FACILITY_NAME",
    "Permission",
    "REFRESH_COOKIE_NAME",
    "ROLE_PERMISSIONS",
    "Role",
    "AccountDisabledError",
    "AuthConfig",
    "AuthConfigurationError",
    "DuplicateEmailError",
    "ERFlowAuthService",
    "InvalidCredentialsError",
    "RegistrationDisabledError",
    "auth_service",
    "get_auth_config",
    "get_permissions_for_role",
    "normalize_role",
    "role_has_permission",
]
