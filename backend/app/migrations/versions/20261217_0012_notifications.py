"""notifications: in-app notices (assigned, @mentioned, report signed)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17 18:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0012'
down_revision = '0011'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'notifications',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('user_sub', sa.String(length=200), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('annotation_id', sa.String(length=36), nullable=True),
        sa.Column('actor_name', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_notifications_user_sub'), 'notifications', ['user_sub'], unique=False)
    op.create_index(op.f('ix_notifications_study_id'), 'notifications', ['study_id'], unique=False)
    op.create_index(op.f('ix_notifications_created_at'), 'notifications', ['created_at'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_notifications_created_at'), table_name='notifications')
    op.drop_index(op.f('ix_notifications_study_id'), table_name='notifications')
    op.drop_index(op.f('ix_notifications_user_sub'), table_name='notifications')
    op.drop_table('notifications')
