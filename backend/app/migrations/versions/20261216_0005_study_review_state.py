"""study review workflow state

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16 10:00:00

Existing studies start as "new" (not yet reviewed).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('studies', sa.Column('review_state', sa.String(length=16), server_default='new', nullable=False))
    op.add_column('studies', sa.Column('review_by_sub', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('review_by_name', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('review_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_studies_review_state'), 'studies', ['review_state'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_studies_review_state'), table_name='studies')
    with op.batch_alter_table('studies') as batch:
        batch.drop_column('review_at')
        batch.drop_column('review_by_name')
        batch.drop_column('review_by_sub')
        batch.drop_column('review_state')
