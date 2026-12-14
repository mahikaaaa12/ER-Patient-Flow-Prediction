"""Add enterprise RBAC onboarding, approval provenance, designation, and token_version columns on users.

Revision ID: 0004_enterprise_rbac_users
Revises: 0003_rbac_facilities
Create Date: 2026-12-10
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_enterprise_rbac_users"
down_revision = "0003_rbac_facilities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("requested_hospital_name", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("requested_hospital_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("designation", sa.String(length=120), nullable=True))
        batch_op.add_column(
            sa.Column(
                "approved_by_user_id",
                sa.String(length=64),
                sa.ForeignKey("users.id", name="fk_users_approved_by_user_id", ondelete="SET NULL"),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("status_reason", sa.String(length=300), nullable=True))
        batch_op.add_column(
            sa.Column("token_version", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.create_index("ix_users_requested_hospital_id", ["requested_hospital_id"])


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index("ix_users_requested_hospital_id")
        batch_op.drop_column("token_version")
        batch_op.drop_column("status_reason")
        batch_op.drop_column("approved_at")
        batch_op.drop_column("approved_by_user_id")
        batch_op.drop_column("designation")
        batch_op.drop_column("requested_hospital_id")
        batch_op.drop_column("requested_hospital_name")
