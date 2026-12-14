"""Database configuration, ORM models, and session management for ERFlow."""

from .config import DatabaseConfig, get_database_config
from .models import (
    ActionAuditEventORM,
    ActionIdempotencyRecordORM,
    ActionItemORM,
    ActionStatusHistoryORM,
    AuthorizationAuditEventORM,
    Base,
    FacilityORM,
    RefreshTokenORM,
    RevokedAccessTokenORM,
    SystemSettingORM,
    UserFacilityAssignmentORM,
    UserReferenceORM,
    UserRoleAssignmentORM,
)
from .session import (
    DatabaseUnavailableError,
    DuplicateActionError,
    IdempotencyConflictError,
    OptimisticLockError,
    build_engine,
    create_session_factory,
    init_database_schema,
)

__all__ = [
    "ActionAuditEventORM",
    "ActionIdempotencyRecordORM",
    "ActionItemORM",
    "ActionStatusHistoryORM",
    "AuthorizationAuditEventORM",
    "Base",
    "DatabaseConfig",
    "DatabaseUnavailableError",
    "DuplicateActionError",
    "FacilityORM",
    "IdempotencyConflictError",
    "OptimisticLockError",
    "RefreshTokenORM",
    "RevokedAccessTokenORM",
    "SystemSettingORM",
    "UserFacilityAssignmentORM",
    "UserReferenceORM",
    "UserRoleAssignmentORM",
    "build_engine",
    "create_session_factory",
    "get_database_config",
    "init_database_schema",
]
