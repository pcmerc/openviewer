"""report phrases: personal and shared pieces of report text

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-19 20:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'report_phrases',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('owner_sub', sa.String(length=200), nullable=False),
        sa.Column('code', sa.String(length=24), nullable=False),
        sa.Column('title', sa.String(length=80), nullable=False),
        sa.Column('section', sa.String(length=16), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_sub', 'code'),
    )
    op.create_index('ix_report_phrases_owner_sub', 'report_phrases', ['owner_sub'])


def downgrade() -> None:
    op.drop_index('ix_report_phrases_owner_sub', table_name='report_phrases')
    op.drop_table('report_phrases')
