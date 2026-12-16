"""study assignment and known users

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 12:00:00

Studies can be assigned to a reader. known_users remembers who has signed
in (refreshed at each sign-in) so a study can be offered to the readers
who can see its location.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'known_users',
        sa.Column('sub', sa.String(length=200), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('groups', sa.JSON(), nullable=False),
        sa.Column('last_sign_in', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('sub'),
    )
    op.create_index(op.f('ix_known_users_last_sign_in'), 'known_users', ['last_sign_in'], unique=False)
    op.add_column('studies', sa.Column('assigned_sub', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('assigned_name', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('assigned_by_name', sa.String(length=200), server_default='', nullable=False))
    op.add_column('studies', sa.Column('assigned_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index(op.f('ix_studies_assigned_sub'), 'studies', ['assigned_sub'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_studies_assigned_sub'), table_name='studies')
    with op.batch_alter_table('studies') as batch:
        batch.drop_column('assigned_at')
        batch.drop_column('assigned_by_name')
        batch.drop_column('assigned_name')
        batch.drop_column('assigned_sub')
    op.drop_index(op.f('ix_known_users_last_sign_in'), table_name='known_users')
    op.drop_table('known_users')
