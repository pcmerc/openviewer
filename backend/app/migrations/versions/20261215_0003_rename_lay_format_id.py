"""use the vendor-neutral format id lay-dat for .lay/.dat studies

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 17:20:00

Studies scanned before this release store the previous id for .lay/.dat
recordings, which ended in "-lay" (no other format id ever has). The scanner
only rewrites the id when a study file changes, and comment write-back is keyed
on it, so existing rows are renamed here.
"""

from __future__ import annotations

from alembic import op


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE studies SET format = 'lay-dat' WHERE format LIKE '%-lay'")


def downgrade() -> None:
    # Data-only and not reversed: releases before 0003 do not recognise
    # 'lay-dat' and treat such studies as read-only until the file changes.
    pass
