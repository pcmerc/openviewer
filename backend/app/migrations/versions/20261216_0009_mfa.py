"""multi-factor authentication: per-session second-factor state and authenticators

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16 20:00:00

Existing sessions start without a second factor, so everyone signed in when
this runs is asked for one on their next request.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('sessions', sa.Column('mfa', sa.String(length=16), server_default='', nullable=False))
    op.create_table(
        'user_mfa',
        sa.Column('sub', sa.String(length=200), nullable=False),
        sa.Column('secret_enc', sa.Text(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('enabled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_step', sa.BigInteger(), nullable=False),
        sa.Column('failed', sa.Integer(), nullable=False),
        sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
        sa.Column('recovery_hashes', sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint('sub'),
    )


def downgrade() -> None:
    op.drop_table('user_mfa')
    with op.batch_alter_table('sessions') as batch:
        batch.drop_column('mfa')
