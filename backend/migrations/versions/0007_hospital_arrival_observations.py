"""Create hospital_arrival_observations table for persistent hourly arrival history.

Revision ID: 0007_hospital_arrival_observations
Revises: 0006_immediate_operational_signup
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_hospital_arrival_observations"
down_revision: Union[str, Sequence[str], None] = "0006_immediate_operational_signup"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hospital_arrival_observations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("facility_id", sa.String(length=64), nullable=False, server_default="default-ed"),
        sa.Column("observation_hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("arrival_rate", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False, server_default="API_INGESTION"),
        sa.Column("recorded_by", sa.String(length=128), nullable=True),
        sa.Column("recorded_by_user_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("facility_id", "observation_hour", name="uq_arrival_obs_facility_hour"),
    )
    op.create_index(
        "ix_arrival_obs_facility_hour",
        "hospital_arrival_observations",
        ["facility_id", "observation_hour"],
        unique=False,
    )
    op.create_index(
        "ix_hospital_arrival_observations_facility_id",
        "hospital_arrival_observations",
        ["facility_id"],
        unique=False,
    )
    op.create_index(
        "ix_hospital_arrival_observations_observation_hour",
        "hospital_arrival_observations",
        ["observation_hour"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_hospital_arrival_observations_observation_hour", table_name="hospital_arrival_observations")
    op.drop_index("ix_hospital_arrival_observations_facility_id", table_name="hospital_arrival_observations")
    op.drop_index("ix_arrival_obs_facility_hour", table_name="hospital_arrival_observations")
    op.drop_table("hospital_arrival_observations")
