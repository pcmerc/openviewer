"""study priority and due time

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-19 21:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0018'
down_revision = '0017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('studies', sa.Column('priority', sa.String(length=8), server_default='', nullable=False))
    op.add_column('studies', sa.Column('due_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('studies', sa.Column('priority_by_name', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('priority_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_studies_priority', 'studies', ['priority'])


def downgrade() -> None:
    op.drop_index('ix_studies_priority', table_name='studies')
    for name in ('priority_at', 'priority_by_name', 'due_at', 'priority'):
        op.drop_column('studies', name)
