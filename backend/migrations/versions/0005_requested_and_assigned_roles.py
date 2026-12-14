"""Add requested_role and role_assigned_at columns to users table with safe legacy backfill.

Revision ID: 0005_requested_assigned_roles
Revises: 0004_enterprise_rbac_users
Create Date: 2026-12-11
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0005_requested_assigned_roles"
down_revision = "0004_enterprise_rbac_users"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("requested_role", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("role_assigned_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index("ix_users_requested_role", ["requested_role"])

    # Safe non-promoting backfill: record role_assigned_at timestamp for existing active users without changing any role.
    op.execute(
        """
        UPDATE users
        SET role_assigned_at = COALESCE(approved_at, created_at)
        WHERE account_status = 'ACTIVE' AND role_assigned_at IS NULL
        """
    )


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_index("ix_users_requested_role")
        batch_op.drop_column("role_assigned_at")
        batch_op.drop_column("requested_role")
