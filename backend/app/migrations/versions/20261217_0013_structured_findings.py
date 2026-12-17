"""structured findings: standardized terminology and seizure log on the report

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17 20:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0013'
down_revision = '0012'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('interpretation_reports',
                  sa.Column('structured', sa.JSON(), server_default=sa.text("'{}'"), nullable=False))


def downgrade() -> None:
    op.drop_column('interpretation_reports', 'structured')
