"""In-app notifications: who to tell, and adding the rows.

Callers add notifications in the same transaction as the change they report.
Nobody is notified about their own action. Rows hold ids and the actor's name
only; never comment text or patient details.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import AuditEvent, KnownUser, Notification

KINDS = ("assigned", "mention", "signed", "cosign", "returned", "stat")
READ_KEEP = timedelta(days=30)  # read notices are removed after this
KEEP = timedelta(days=90)  # and unread ones after this


def mentioned(text: str, readers: Iterable[KnownUser]) -> set[str]:
    """Readers named in the text as @name (case-insensitive; names may contain spaces).

    Where names overlap ("@Ann Lee" also starts with "@Ann"), the longest name
    at a position wins.
    """
    low = text.lower()
    best: dict[int, tuple[int, str]] = {}
    for u in readers:
        name = (u.name or "").strip().lower()
        if not name:
            continue
        for m in re.finditer(re.escape("@" + name) + r"(?![\w@-]|\.\w)", low):
            if m.start() == 0 or not (low[m.start() - 1].isalnum() or low[m.start() - 1] in "._-"):
                if len(name) > best.get(m.start(), (0, ""))[0]:
                    best[m.start()] = (len(name), u.sub)
    return {sub for _, sub in best.values()}


def report_contributors(db: Session, study_id: str) -> set[str]:
    """Everyone who started or edited the study's report (from the audit log)."""
    return set(db.scalars(
        select(AuditEvent.actor).where(
            AuditEvent.study_id == study_id,
            AuditEvent.action.in_(("report.create", "report.update")),
            AuditEvent.outcome == "success",
        ).distinct()
    ))


def notify(
    db: Session, subs: Iterable[str], kind: str, study_id: str, *, actor_sub: str, actor_name: str,
    annotation_id: str | None = None,
) -> int:
    """Add a notification for each person (not the actor). An unread notice of the
    same kind for the same study (and comment) is refreshed instead of repeated."""
    assert kind in KINDS
    now = datetime.now(timezone.utc)
    n = 0
    for sub in {s for s in subs if s and s != actor_sub}:
        existing = db.scalars(
            select(Notification).where(
                Notification.user_sub == sub, Notification.kind == kind, Notification.study_id == study_id,
                Notification.read_at.is_(None),
                Notification.annotation_id.is_(None) if annotation_id is None else Notification.annotation_id == annotation_id,
            )
        ).first()
        if existing is not None:
            existing.created_at, existing.actor_name = now, actor_name[:200]
        else:
            db.add(Notification(user_sub=sub, kind=kind, study_id=study_id, annotation_id=annotation_id,
                                actor_name=actor_name[:200], created_at=now))
        n += 1
    return n


def withdraw(db: Session, kinds: Iterable[str], study_id: str) -> None:
    """Remove unread notices that no longer apply (for example a request to
    co-sign a report that was recalled or has been signed)."""
    db.execute(delete(Notification).where(
        Notification.study_id == study_id, Notification.kind.in_(tuple(kinds)), Notification.read_at.is_(None),
    ))


def prune(db: Session, sub: str) -> None:
    """Drop old notices for one person (called when they read their list)."""
    now = datetime.now(timezone.utc)
    db.execute(delete(Notification).where(
        Notification.user_sub == sub,
        (Notification.created_at < now - KEEP)
        | (Notification.read_at.is_not(None) & (Notification.read_at < now - READ_KEEP)),
    ))
