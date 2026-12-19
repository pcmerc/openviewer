"""review coverage: the stretches of a recording each reader has had on screen

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-19 22:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'study_coverage',
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('sub', sa.String(length=200), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('spans', sa.JSON(), nullable=False),
        sa.Column('seconds', sa.Float(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('study_id', 'sub'),
    )


def downgrade() -> None:
    op.drop_table('study_coverage')
