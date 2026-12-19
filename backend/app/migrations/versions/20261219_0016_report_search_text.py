"""search across studies: lower-cased report text to match against

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-19 18:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0016'
down_revision = '0015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Left empty here: the application fills it in for existing reports when it starts.
    op.add_column('interpretation_reports', sa.Column('search_text', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('interpretation_reports', 'search_text')
