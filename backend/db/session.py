"""SQLAlchemy engine construction, connection pooling, and transactional session helpers."""

from __future__ import annotations

from contextlib import contextmanager
import logging
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from .config import DatabaseConfig, sanitize_database_url
from .models import Base

logger = logging.getLogger("erflow.db.session")


class DatabaseUnavailableError(RuntimeError):
    """Raised cleanly when the backing database cannot be reached or fails fatally."""


class OptimisticLockError(RuntimeError):
    """Raised when a concurrent update conflicts on an action item's version."""


class DuplicateActionError(RuntimeError):
    """Raised when attempting to create an action with an already existing ID."""


class IdempotencyConflictError(RuntimeError):
    """Raised when an idempotency key is reused with a different request payload."""


def build_engine(config: DatabaseConfig) -> Engine:
    """Create a configured SQLAlchemy Engine with PostgreSQL pooling or SQLite foreign-key enforcement."""
    logger.info("Initializing SQLAlchemy engine targeting %s", sanitize_database_url(config.database_url))
    if config.is_postgres:
        return create_engine(
            config.database_url,
            pool_size=config.pool_size,
            max_overflow=config.max_overflow,
            pool_timeout=config.pool_timeout,
            pool_recycle=config.pool_recycle,
            pool_pre_ping=config.pool_pre_ping,
            echo=config.echo,
            future=True,
        )

    engine = create_engine(
        config.database_url,
        connect_args={"check_same_thread": False, "timeout": 30},
        poolclass=NullPool,
        echo=config.echo,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create bound sessionmaker preserving object attributes cleanly after commit."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_database_schema(engine: Engine) -> None:
    """Create database tables if absent and apply safe additive columns for existing local DBs."""
    try:
        Base.metadata.create_all(bind=engine)
        insp = inspect(engine)
        if insp.has_table("users"):
            existing_cols = {c["name"] for c in insp.get_columns("users")}
            is_pg = engine.dialect.name == "postgresql"
            ts_type = "TIMESTAMPTZ" if is_pg else "TIMESTAMP"
            additive_cols = [
                ("requested_role", "VARCHAR(64)"),
                ("requested_hospital_name", "VARCHAR(160)"),
                ("requested_hospital_id", "VARCHAR(64)"),
                ("designation", "VARCHAR(120)"),
                ("approved_by_user_id", "VARCHAR(64)"),
                ("approved_at", ts_type),
                ("role_assigned_at", ts_type),
                ("status_reason", "VARCHAR(300)"),
                ("token_version", "INTEGER NOT NULL DEFAULT 1"),
            ]
            with engine.begin() as conn:
                for col_name, col_type in additive_cols:
                    if col_name not in existing_cols:
                        conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_type}"))
                # Convert legacy onboarding rows during startup too, because local deployments
                # may initialize schema directly without running Alembic.
                conn.execute(text("""
                    UPDATE users
                    SET role = CASE WHEN UPPER(COALESCE(requested_role, 'VIEWER')) IN
                        ('ER_MANAGER','DOCTOR','NURSE','DATA_ANALYST','VIEWER')
                        THEN UPPER(requested_role) ELSE 'VIEWER' END,
                        account_status = 'ACTIVE', is_active = TRUE,
                        role_assigned_at = COALESCE(role_assigned_at, created_at),
                        token_version = COALESCE(token_version, 1) + 1,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE account_status = 'PENDING_APPROVAL'
                """))
                conn.execute(text("""
                    UPDATE users
                    SET account_status = 'DISABLED', is_active = FALSE,
                        token_version = COALESCE(token_version, 1) + 1,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE account_status = 'REJECTED'
                """))
                if insp.has_table("user_role_assignments"):
                    conn.execute(text("""
                        UPDATE user_role_assignments SET role_name = (
                            SELECT role FROM users WHERE users.id = user_role_assignments.user_id
                        ) WHERE user_id IN (SELECT id FROM users WHERE role_assigned_at IS NOT NULL)
                    """))
                if insp.has_table("user_facility_assignments") and insp.has_table("facilities"):
                    conn.execute(text("""
                        INSERT INTO user_facility_assignments (user_id, facility_id, is_primary, created_at)
                        SELECT u.id, f.id, TRUE, COALESCE(u.created_at, CURRENT_TIMESTAMP)
                        FROM users u JOIN facilities f ON f.id = u.requested_hospital_id
                        WHERE u.account_status = 'ACTIVE' AND u.role_assigned_at IS NOT NULL
                          AND f.is_active = TRUE
                          AND NOT EXISTS (
                            SELECT 1 FROM user_facility_assignments ufa
                            WHERE ufa.user_id = u.id AND ufa.facility_id = f.id
                          )
                    """))
    except SQLAlchemyError as exc:
        logger.error("Failed to initialize database schema: %s", exc)
        raise DatabaseUnavailableError("Action queue database is unavailable.") from exc


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional session scope committing on success and rolling back on error."""
    session = factory()
    try:
        yield session
        session.commit()
    except (OptimisticLockError, DuplicateActionError, IdempotencyConflictError, KeyError, ValueError):
        session.rollback()
        raise
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Database transaction failed and was rolled back: %s", exc)
        raise DatabaseUnavailableError("Database operation failed; transaction rolled back.") from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_health(engine: Engine) -> bool:
    """Lightweight connectivity probe using SELECT 1."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError as exc:
        logger.warning("Database health check failed: %s", exc)
        return False
