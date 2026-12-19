"""co-signature: trainee submits a report, an attending co-signs or returns it

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-19 16:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0015'
down_revision = '0014'
branch_labels = None
depends_on = None

T = 'interpretation_reports'


def upgrade() -> None:
    for name in ('author_sub', 'author_name', 'reviewer_sub', 'reviewer_name', 'returned_by_name'):
        op.add_column(T, sa.Column(name, sa.String(length=200), server_default='', nullable=False))
    op.add_column(T, sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column('returned_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column(T, sa.Column('return_note', sa.Text(), server_default='', nullable=False))
    op.add_column(T, sa.Column('attestation', sa.Text(), server_default='', nullable=False))


def downgrade() -> None:
    for name in ('attestation', 'return_note', 'returned_at', 'submitted_at',
                 'returned_by_name', 'reviewer_name', 'reviewer_sub', 'author_name', 'author_sub'):
        op.drop_column(T, name)
