"""site settings: administrator-controlled options such as the MFA policy

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17 10:00:00

Until an administrator chooses an MFA policy, OV_MFA_POLICY applies
(default "optional"): people who set up an authenticator keep using it,
nobody else is asked for one.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0010'
down_revision = '0009'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'site_settings',
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_by', sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint('key'),
    )


def downgrade() -> None:
    op.drop_table('site_settings')
