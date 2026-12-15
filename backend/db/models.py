"""Normalized SQLAlchemy ORM schema for ERFlow Action Queue persistence."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """Shared declarative base for ERFlow relational models."""


class UserReferenceORM(Base):
    """Persistent ERFlow user account model supporting Argon2id auth, RBAC, and action queue FKs."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    display_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True, index=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="VIEWER")
    requested_role: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    account_status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    requested_hospital_name: Mapped[Optional[str]] = mapped_column(String(160), nullable=True)
    requested_hospital_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    designation: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    approved_by_user_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    role_assigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    refresh_tokens: Mapped[List["RefreshTokenORM"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class RefreshTokenORM(Base):
    """Hashed refresh token store supporting token rotation, family revocation, and logout."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_family", "user_id", "family_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)

    user: Mapped["UserReferenceORM"] = relationship(back_populates="refresh_tokens")


class RevokedAccessTokenORM(Base):
    """Short-lived access-token JTI blacklist populated on explicit logout or account deactivation."""

    __tablename__ = "revoked_access_tokens"

    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class ActionItemORM(Base):
    """Persistent operational action item with optimistic locking version and user FKs."""

    __tablename__ = "action_items"
    __table_args__ = (
        Index("ix_action_items_status_priority_created", "status", "priority", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    recommendation: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="NEW", index=True)
    due_time: Mapped[str] = mapped_column(String(64), nullable=False)

    # Assignment & lifecycle actors (always derived from authenticated user on mutations)
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default-ed", index=True)
    assigned_to: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    assigned_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    updated_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    response_option: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    acknowledged_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    resolved_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    # Recommendation attribution & ML telemetry
    contributing_factors: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    contributing_signals: Mapped[List[str]] = mapped_column(JSONType, nullable=False, default=list)
    source_prediction: Mapped[str] = mapped_column(String(255), nullable=False)
    urgency: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default="WITHIN 30 MIN")
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    explanation_detail: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    priority_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    model_confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    issue_trend: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default="NEW")
    escalation_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    requires_human_confirmation_to_resolve: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    historical_occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    condition_changed_since_ack: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    condition_change_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Idempotency, concurrency version, and timestamps
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now, index=True
    )

    status_history_entries: Mapped[List["ActionStatusHistoryORM"]] = relationship(
        back_populates="action_item",
        cascade="all, delete-orphan",
        order_by="ActionStatusHistoryORM.id",
    )
    audit_events: Mapped[List["ActionAuditEventORM"]] = relationship(
        back_populates="action_item",
        cascade="all, delete-orphan",
        order_by="ActionAuditEventORM.id",
    )


class ActionStatusHistoryORM(Base):
    """Normalized state transition log for every action status change."""

    __tablename__ = "action_status_history"
    __table_args__ = (
        Index("ix_action_status_history_action_changed", "action_id", "changed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    previous_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    changed_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_to: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    response_option: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now, index=True)

    action_item: Mapped["ActionItemORM"] = relationship(back_populates="status_history_entries")


class ActionAuditEventORM(Base):
    """Immutable audit log of operational detections, user acknowledgements, resolutions, and escalations."""

    __tablename__ = "action_audit_events"
    __table_args__ = (
        Index("ix_action_audit_events_action_ts", "action_id", "event_timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    action_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now, index=True)
    actor: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    actor_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    previous_priority: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_priority: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    previous_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)

    action_item: Mapped["ActionItemORM"] = relationship(back_populates="audit_events")


class ActionIdempotencyRecordORM(Base):
    """Idempotency store preventing duplicate writes across retried requests."""

    __tablename__ = "action_idempotency_records"
    __table_args__ = (
        UniqueConstraint("idempotency_key", "operation", name="uq_action_idempotency_key_op"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    action_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class FacilityORM(Base):
    """Facility registry and per-facility operational configuration."""

    __tablename__ = "facilities"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    total_beds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    occupancy_tolerance_pct: Mapped[float] = mapped_column(Float, nullable=False, default=15.0)
    severity_min: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    severity_max: Mapped[float] = mapped_column(Float, nullable=False, default=5.0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class UserRoleAssignmentORM(Base):
    """Normalized record of user role assignments and provenance."""

    __tablename__ = "user_role_assignments"
    __table_args__ = (
        UniqueConstraint("user_id", "role_name", name="uq_user_role_assignment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    granted_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class UserFacilityAssignmentORM(Base):
    """Explicit facility authorization mapping restricting operational access per facility."""

    __tablename__ = "user_facility_assignments"
    __table_args__ = (
        UniqueConstraint("user_id", "facility_id", name="uq_user_facility_assignment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    facility_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("facilities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    granted_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class SystemSettingORM(Base):
    """Administrator-managed platform operational settings."""

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[Dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    updated_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )


class AuthorizationAuditEventORM(Base):
    """Immutable audit log of RBAC decisions, role changes, facility access grants, and denied requests."""

    __tablename__ = "authorization_audit_events"
    __table_args__ = (
        Index("ix_authz_audit_actor_ts", "actor_user_id", "created_at"),
        Index("ix_authz_audit_event_ts", "event_type", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[Optional[str]] = mapped_column(
        String(64), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    actor_role: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    facility_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="ALLOWED")
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now, index=True)


class HospitalArrivalObservationORM(Base):
    """Persistent hourly patient arrival observations partitioned by facility and exact UTC hour."""

    __tablename__ = "hospital_arrival_observations"
    __table_args__ = (
        UniqueConstraint("facility_id", "observation_hour", name="uq_arrival_obs_facility_hour"),
        Index("ix_arrival_obs_facility_hour", "facility_id", "observation_hour"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False, default="default-ed", index=True)
    observation_hour: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    arrival_rate: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="API_INGESTION")
    recorded_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    recorded_by_user_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )
