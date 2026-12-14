"""Activate legacy pending registrations with safe operational roles and facility scope.

Revision ID: 0006_immediate_operational_signup
Revises: 0005_requested_assigned_roles
"""
from alembic import op

revision = "0006_immediate_operational_signup"
down_revision = "0005_requested_assigned_roles"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.execute("""
        UPDATE users SET role = CASE WHEN UPPER(COALESCE(requested_role, 'VIEWER')) IN
            ('ER_MANAGER','DOCTOR','NURSE','DATA_ANALYST','VIEWER') THEN UPPER(requested_role) ELSE 'VIEWER' END,
            account_status = 'ACTIVE', is_active = TRUE,
            role_assigned_at = COALESCE(role_assigned_at, created_at),
            token_version = COALESCE(token_version, 1) + 1, updated_at = CURRENT_TIMESTAMP
        WHERE account_status = 'PENDING_APPROVAL'
    """)
    op.execute("""UPDATE users SET account_status='DISABLED', is_active=FALSE,
        token_version=COALESCE(token_version,1)+1, updated_at=CURRENT_TIMESTAMP
        WHERE account_status='REJECTED'""")
    op.execute("""UPDATE user_role_assignments SET role_name =
        (SELECT role FROM users WHERE users.id = user_role_assignments.user_id)
        WHERE user_id IN (SELECT id FROM users WHERE role_assigned_at IS NOT NULL)""")
    op.execute("""INSERT INTO user_facility_assignments (user_id, facility_id, is_primary, created_at)
        SELECT u.id, f.id, TRUE, COALESCE(u.created_at, CURRENT_TIMESTAMP)
        FROM users u JOIN facilities f ON f.id=u.requested_hospital_id
        WHERE u.account_status='ACTIVE' AND u.role_assigned_at IS NOT NULL AND f.is_active=TRUE
        AND NOT EXISTS (SELECT 1 FROM user_facility_assignments ufa WHERE ufa.user_id=u.id AND ufa.facility_id=f.id)""")

def downgrade() -> None:
    # Account activation and issued sessions cannot be safely reversed.
    pass
