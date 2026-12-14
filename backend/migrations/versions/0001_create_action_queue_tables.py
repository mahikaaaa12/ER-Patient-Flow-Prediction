"""Create normalized action queue tables (users, action_items, status_history, audit_events, idempotency).

Revision ID: 0001_action_queue
Revises:
Create Date: 2026-12-08 09:42:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_action_queue"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("username", sa.String(length=128), nullable=False, unique=True),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("role", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)

    op.create_table(
        "action_items",
        sa.Column("id", sa.String(length=128), primary_key=True),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("recommendation", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="NEW"),
        sa.Column("due_time", sa.String(length=64), nullable=False),
        sa.Column("assigned_to", sa.String(length=128), nullable=True),
        sa.Column("assigned_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("response_option", sa.String(length=128), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by", sa.String(length=128), nullable=True),
        sa.Column("acknowledged_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution_notes", sa.Text(), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.Column("resolved_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("contributing_factors", JSONType, nullable=False),
        sa.Column("contributing_signals", JSONType, nullable=False),
        sa.Column("source_prediction", sa.String(length=255), nullable=False),
        sa.Column("urgency", sa.String(length=64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("explanation_detail", JSONType, nullable=True),
        sa.Column("priority_score", sa.Float(), nullable=True),
        sa.Column("model_confidence", sa.Float(), nullable=True),
        sa.Column("issue_trend", sa.String(length=64), nullable=True),
        sa.Column("escalation_detected", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("requires_human_confirmation_to_resolve", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("historical_occurrence_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("condition_changed_since_ack", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("condition_change_summary", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_action_items_category", "action_items", ["category"])
    op.create_index("ix_action_items_priority", "action_items", ["priority"])
    op.create_index("ix_action_items_status", "action_items", ["status"])
    op.create_index("ix_action_items_assigned_to", "action_items", ["assigned_to"])
    op.create_index("ix_action_items_assigned_user_id", "action_items", ["assigned_user_id"])
    op.create_index("ix_action_items_idempotency_key", "action_items", ["idempotency_key"], unique=True)
    op.create_index("ix_action_items_created_at", "action_items", ["created_at"])
    op.create_index("ix_action_items_updated_at", "action_items", ["updated_at"])
    op.create_index("ix_action_items_status_priority_created", "action_items", ["status", "priority", "created_at"])

    op.create_table(
        "action_status_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("action_id", sa.String(length=128), sa.ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("new_status", sa.String(length=32), nullable=False),
        sa.Column("changed_by", sa.String(length=128), nullable=True),
        sa.Column("changed_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_to", sa.String(length=128), nullable=True),
        sa.Column("response_option", sa.String(length=128), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_action_status_history_action_id", "action_status_history", ["action_id"])
    op.create_index("ix_action_status_history_changed_at", "action_status_history", ["changed_at"])
    op.create_index("ix_action_status_history_action_changed", "action_status_history", ["action_id", "changed_at"])

    op.create_table(
        "action_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("action_id", sa.String(length=128), sa.ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("event_timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=True),
        sa.Column("actor_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("previous_priority", sa.String(length=32), nullable=True),
        sa.Column("new_priority", sa.String(length=32), nullable=True),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("new_status", sa.String(length=32), nullable=True),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("metadata_json", JSONType, nullable=True),
    )
    op.create_index("ix_action_audit_events_action_id", "action_audit_events", ["action_id"])
    op.create_index("ix_action_audit_events_event_type", "action_audit_events", ["event_type"])
    op.create_index("ix_action_audit_events_event_timestamp", "action_audit_events", ["event_timestamp"])
    op.create_index("ix_action_audit_events_action_ts", "action_audit_events", ["action_id", "event_timestamp"])

    op.create_table(
        "action_idempotency_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("action_id", sa.String(length=128), sa.ForeignKey("action_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", "operation", name="uq_action_idempotency_key_op"),
    )
    op.create_index("ix_action_idempotency_records_idempotency_key", "action_idempotency_records", ["idempotency_key"])
    op.create_index("ix_action_idempotency_records_action_id", "action_idempotency_records", ["action_id"])


def downgrade() -> None:
    op.drop_table("action_idempotency_records")
    op.drop_table("action_audit_events")
    op.drop_table("action_status_history")
    op.drop_table("action_items")
    op.drop_table("users")
