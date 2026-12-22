"""missing studies an administrator removed from the lists

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-22 12:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('studies', sa.Column('archived_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('studies', sa.Column('archived_by_name', sa.String(length=200), server_default='', nullable=False))


def downgrade() -> None:
    op.drop_column('studies', 'archived_by_name')
    op.drop_column('studies', 'archived_at')
