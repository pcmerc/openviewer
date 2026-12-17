"""study documents: files readers attach to a study (e.g. reports from other systems)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-17 12:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'study_documents',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('filename', sa.String(length=200), nullable=False),
        sa.Column('content_type', sa.String(length=100), nullable=False),
        sa.Column('size', sa.Integer(), nullable=False),
        sa.Column('sha256', sa.String(length=64), nullable=False),
        sa.Column('data', sa.LargeBinary(), nullable=False),
        sa.Column('uploaded_by_sub', sa.String(length=200), nullable=False),
        sa.Column('uploaded_by_name', sa.String(length=200), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_study_documents_study_id'), 'study_documents', ['study_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_study_documents_study_id'), table_name='study_documents')
    op.drop_table('study_documents')
