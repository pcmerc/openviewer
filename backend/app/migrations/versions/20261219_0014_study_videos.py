"""video recorded with a study

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-19 10:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0014'
down_revision = '0013'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('studies', sa.Column('video_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('studies', sa.Column('video_sig', sa.String(length=64), server_default='', nullable=False))
    op.create_table(
        'study_videos',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=400), nullable=False),
        sa.Column('size', sa.BigInteger(), nullable=False),
        sa.Column('mtime_ns', sa.BigInteger(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('codec', sa.String(length=8), nullable=False),
        sa.Column('camera', sa.String(length=40), nullable=False),
        sa.Column('duration', sa.Float(), nullable=True),
        sa.Column('meta_created', sa.DateTime(timezone=True), nullable=True),
        sa.Column('detected_start', sa.Float(), nullable=True),
        sa.Column('start_source', sa.String(length=16), nullable=False),
        sa.Column('manual_start', sa.Float(), nullable=True),
        sa.Column('aligned_by_name', sa.String(length=200), nullable=False),
        sa.Column('aligned_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('study_id', 'name'),
    )
    op.create_index(op.f('ix_study_videos_study_id'), 'study_videos', ['study_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_study_videos_study_id'), table_name='study_videos')
    op.drop_table('study_videos')
    op.drop_column('studies', 'video_sig')
    op.drop_column('studies', 'video_count')
