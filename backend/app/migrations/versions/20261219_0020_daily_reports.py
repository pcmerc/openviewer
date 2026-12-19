"""daily reports: a note per day of a long recording

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-19 23:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0020'
down_revision = '0019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'daily_reports',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('start_s', sa.Float(), nullable=False),
        sa.Column('end_s', sa.Float(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('rev', sa.Integer(), nullable=False),
        sa.Column('updated_by_name', sa.String(length=200), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('signed_by_sub', sa.String(length=200), nullable=False),
        sa.Column('signed_by_name', sa.String(length=200), nullable=False),
        sa.Column('signed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('signed_hash', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('study_id', 'day'),
    )
    op.create_index('ix_daily_reports_study_id', 'daily_reports', ['study_id'])


def downgrade() -> None:
    op.drop_index('ix_daily_reports_study_id', table_name='daily_reports')
    op.drop_table('daily_reports')
