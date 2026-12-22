"""stage and recording time kept on each study, for a fast study list

Existing rows are filled in when the app starts (see catalog.backfill).

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-22 20:30:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('studies', sa.Column('stage', sa.String(length=16), nullable=True))
    op.add_column('studies', sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_studies_patient_id', 'studies', ['patient_id'])


def downgrade() -> None:
    op.drop_index('ix_studies_patient_id', table_name='studies')
    op.drop_column('studies', 'recorded_at')
    op.drop_column('studies', 'stage')
