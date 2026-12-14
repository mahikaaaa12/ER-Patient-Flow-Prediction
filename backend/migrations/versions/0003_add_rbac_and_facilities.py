"""Add normalized RBAC role/facility assignments, authorization audit events, and action item facility/actor fields.

Revision ID: 0003_rbac_facilities
Revises: 0002_auth_tables
Create Date: 2026-12-08
"""

from __future__ import annotations

from datetime import datetime, timezone
from alembic import op
import sqlalchemy as sa


revision = "0003_rbac_facilities"
down_revision = "0002_auth_tables"
branch_labels = None
depends_on = None


def _json_type():
    return sa.JSON()


def upgrade() -> None:
    op.create_table(
        "facilities",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("total_beds", sa.Float(), nullable=True),
        sa.Column("occupancy_tolerance_pct", sa.Float(), nullable=False, server_default="15.0"),
        sa.Column("severity_min", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("severity_max", sa.Float(), nullable=False, server_default="5.0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_facilities_code", "facilities", ["code"], unique=True)

    facilities_tbl = sa.table(
        "facilities",
        sa.column("id", sa.String),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("is_active", sa.Boolean),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(
        facilities_tbl,
        [
            {
                "id": "default-ed",
                "code": "MAIN-ED",
                "name": "Main Emergency Department",
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        ],
    )

    op.create_table(
        "user_role_assignments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_name", sa.String(length=64), nullable=False),
        sa.Column("granted_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "role_name", name="uq_user_role_assignment"),
    )
    op.create_index("ix_user_role_assignments_user_id", "user_role_assignments", ["user_id"])
    op.create_index("ix_user_role_assignments_role_name", "user_role_assignments", ["role_name"])

    op.create_table(
        "user_facility_assignments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("facility_id", sa.String(length=64), sa.ForeignKey("facilities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("granted_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "facility_id", name="uq_user_facility_assignment"),
    )
    op.create_index("ix_user_facility_assignments_user_id", "user_facility_assignments", ["user_id"])
    op.create_index("ix_user_facility_assignments_facility_id", "user_facility_assignments", ["facility_id"])

    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("value_json", _json_type(), nullable=False),
        sa.Column("updated_by_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "authorization_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("actor_user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("actor_email", sa.String(length=255), nullable=True),
        sa.Column("actor_role", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("facility_id", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=False, server_default="ALLOWED"),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("metadata_json", _json_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_authz_audit_actor_ts", "authorization_audit_events", ["actor_user_id", "created_at"])
    op.create_index("ix_authz_audit_event_ts", "authorization_audit_events", ["event_type", "created_at"])
    op.create_index("ix_authorization_audit_events_facility_id", "authorization_audit_events", ["facility_id"])

    with op.batch_alter_table("action_items", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("facility_id", sa.String(length=64), nullable=False, server_default="default-ed")
        )
        batch_op.add_column(sa.Column("created_by", sa.String(length=128), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_by_user_id",
                sa.String(length=64),
                sa.ForeignKey("users.id", name="fk_action_items_created_by_user_id", ondelete="SET NULL"),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("updated_by", sa.String(length=128), nullable=True))
        batch_op.add_column(
            sa.Column(
                "updated_by_user_id",
                sa.String(length=64),
                sa.ForeignKey("users.id", name="fk_action_items_updated_by_user_id", ondelete="SET NULL"),
                nullable=True,
            )
        )
        batch_op.create_index("ix_action_items_facility_id", ["facility_id"])


def downgrade() -> None:
    with op.batch_alter_table("action_items", schema=None) as batch_op:
        batch_op.drop_index("ix_action_items_facility_id")
        batch_op.drop_column("updated_by_user_id")
        batch_op.drop_column("updated_by")
        batch_op.drop_column("created_by_user_id")
        batch_op.drop_column("created_by")
        batch_op.drop_column("facility_id")

    op.drop_index("ix_authorization_audit_events_facility_id", table_name="authorization_audit_events")
    op.drop_index("ix_authz_audit_event_ts", table_name="authorization_audit_events")
    op.drop_index("ix_authz_audit_actor_ts", table_name="authorization_audit_events")
    op.drop_table("authorization_audit_events")

    op.drop_table("system_settings")

    op.drop_index("ix_user_facility_assignments_facility_id", table_name="user_facility_assignments")
    op.drop_index("ix_user_facility_assignments_user_id", table_name="user_facility_assignments")
    op.drop_table("user_facility_assignments")

    op.drop_index("ix_user_role_assignments_role_name", table_name="user_role_assignments")
    op.drop_index("ix_user_role_assignments_user_id", table_name="user_role_assignments")
    op.drop_table("user_role_assignments")

    op.drop_index("ix_facilities_code", table_name="facilities")
    op.drop_table("facilities")
