"""channels a comment is about

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-19 23:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('annotations', sa.Column('channels', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('annotations', 'channels')
