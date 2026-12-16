"""interpretation reports, addenda and admin-managed report templates

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-16 18:00:00

Seeds two starting templates; admins can change or remove them.
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op


revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None

DEFAULT_TEMPLATES = [
    {
        "name": "Routine EEG",
        "sections": {
            "history": "",
            "technique": "Digital EEG recorded with scalp electrodes placed according to the International 10-20 system. "
                         "Activation procedures: ",
            "findings": "Background: \nSleep: \nActivation procedures: \nEpileptiform discharges: \nEvents: ",
            "impression": "",
            "correlation": "",
        },
    },
    {
        "name": "Continuous EEG monitoring",
        "sections": {
            "history": "",
            "technique": "Continuous EEG monitoring with scalp electrodes placed according to the International 10-20 system.",
            "findings": "Background: \nReactivity: \nPeriodic or rhythmic patterns: \nSeizures: \nChanges during the recording: ",
            "impression": "",
            "correlation": "",
        },
    },
]


def upgrade() -> None:
    templates = op.create_table(
        'report_templates',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('sections', sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.bulk_insert(templates, [
        {"id": str(uuid.uuid4()), "name": t["name"], "position": i, "sections": t["sections"]}
        for i, t in enumerate(DEFAULT_TEMPLATES)
    ])
    op.create_table(
        'interpretation_reports',
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('template_name', sa.String(length=80), nullable=False),
        sa.Column('sections', sa.JSON(), nullable=False),
        sa.Column('rev', sa.Integer(), nullable=False),
        sa.Column('created_by_name', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_by_name', sa.String(length=200), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('signed_by_sub', sa.String(length=200), nullable=False),
        sa.Column('signed_by_name', sa.String(length=200), nullable=False),
        sa.Column('signed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('signed_hash', sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('study_id'),
    )
    op.create_table(
        'report_addenda',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('study_id', sa.String(length=36), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('author_sub', sa.String(length=200), nullable=False),
        sa.Column('author_name', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['study_id'], ['studies.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_report_addenda_study_id'), 'report_addenda', ['study_id'], unique=False)
    op.add_column('studies', sa.Column('report_state', sa.String(length=16), server_default='', nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('studies') as batch:
        batch.drop_column('report_state')
    op.drop_index(op.f('ix_report_addenda_study_id'), table_name='report_addenda')
    op.drop_table('report_addenda')
    op.drop_table('interpretation_reports')
    op.drop_table('report_templates')
