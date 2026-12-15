"""custom montages and admin-managed comment categories

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 09:00:00

Seeds the categories that were built into earlier releases, so existing
comments keep a matching category.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

DEFAULT_CATEGORIES = ["Possible seizure", "Seizure", "Spike", "Sharp wave", "Artifact", "Event", "Note"]


def upgrade() -> None:
    op.create_table(
        'montages',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('derivations', sa.JSON(), nullable=False),
        sa.Column('include_other', sa.Boolean(), nullable=False),
        sa.Column('shared', sa.Boolean(), nullable=False),
        sa.Column('owner_sub', sa.String(length=200), nullable=False),
        sa.Column('owner_name', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_montages_owner_sub'), 'montages', ['owner_sub'], unique=False)
    categories = op.create_table(
        'comment_categories',
        sa.Column('name', sa.String(length=40), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('name'),
    )
    op.bulk_insert(categories, [{"name": n, "position": i} for i, n in enumerate(DEFAULT_CATEGORIES)])


def downgrade() -> None:
    op.drop_table('comment_categories')
    op.drop_index(op.f('ix_montages_owner_sub'), table_name='montages')
    op.drop_table('montages')
