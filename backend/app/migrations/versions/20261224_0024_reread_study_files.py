"""read every .lay file again, and drop impossible times

Earlier versions broke a comment's text at characters such as \\x85, so a
comment could change what was read as the patient or the signal. The scanner
now reads those files correctly, but only looks at files that have changed:
forget the times it saved, so that each is read once more. Comments that hold
such a character are written to their file again without it.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-24 05:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None

MAX_SECONDS = 10_000_000.0


def upgrade() -> None:
    db = op.get_bind()
    studies = sa.table('studies', sa.column('format'), sa.column('primary_mtime_ns'), sa.column('sampling_rate', sa.Float),
                       sa.column('duration_seconds', sa.Float))
    notes = sa.table('annotations', sa.column('origin'), sa.column('onset', sa.Float), sa.column('duration', sa.Float),
                     sa.column('file_line'), sa.column('writeback_state'))
    db.execute(studies.update().where(studies.c.format == 'lay-dat').values(primary_mtime_ns=0))
    # Infinite values, which made the whole study list fail.
    db.execute(studies.update().where(sa.or_(studies.c.duration_seconds > 1e12, studies.c.sampling_rate > 1e12))
               .values(sampling_rate=0.0, duration_seconds=0.0))
    db.execute(notes.delete().where(notes.c.origin == 'file', sa.or_(
        sa.func.abs(notes.c.onset) > MAX_SECONDS, sa.func.abs(notes.c.duration) > MAX_SECONDS)))
    db.execute(notes.update().where(notes.c.origin == 'app', notes.c.file_line.like('%\x85%'))
               .values(writeback_state='pending'))


def downgrade() -> None:
    pass
