"""The signed-in person's notifications.

Only notices for studies in locations the person can access now are returned
or counted, so a notice never reveals a study after access is removed.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import audit
from ..auth import Principal, current_principal
from ..db import get_db
from ..models import Annotation, Notification, Study
from ..notify import prune
from .studies import _locations

router = APIRouter(prefix="/api/notifications")

PAGE = 50


def _visible(request: Request, p: Principal):
    locs = [k for k, v in _locations(request).items() if p.can_access(v)]
    return (
        select(Notification, Study)
        .join(Study, Study.id == Notification.study_id)
        .where(Notification.user_sub == p.sub, Study.location_id.in_(locs))
    )


def _unread(db: Session, request: Request, p: Principal) -> int:
    q = _visible(request, p).where(Notification.read_at.is_(None)).with_only_columns(func.count())
    return db.scalar(q) or 0


@router.get("")
def list_notifications(request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    prune(db, p.sub)
    db.commit()
    locs = _locations(request)
    rows = db.execute(_visible(request, p).order_by(Notification.created_at.desc()).limit(PAGE)).all()
    ann_ids = [n.annotation_id for n, _ in rows if n.annotation_id]
    onsets = dict(db.execute(
        select(Annotation.id, Annotation.onset).where(Annotation.id.in_(ann_ids), Annotation.deleted.is_(False))
    ).all()) if ann_ids else {}
    items = []
    for n, s in rows:
        loc = locs.get(s.location_id)
        items.append({
            "id": n.id,
            "kind": n.kind,
            "at": n.created_at.isoformat(),
            "read": n.read_at is not None,
            "actor": n.actor_name,
            "onset": onsets.get(n.annotation_id) if n.annotation_id else None,
            "study": {
                "id": s.id,
                "patient_name": s.patient_name,
                "patient_id": s.patient_id,
                "test_date": s.test_date,
                "location": loc.name if loc else "",
            },
        })
    if items:  # they name patients
        audit.record(p.sub, "notification.list", actor_name=p.display, ip=p.ip, coalesce=True)
    return {"items": items, "unread": _unread(db, request, p)}


@router.get("/unread")
def unread_count(request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return {"unread": _unread(db, request, p)}


class ReadIn(BaseModel):
    ids: list[str] | None = Field(None, max_length=200)  # null marks all read


@router.post("/read")
def mark_read(body: ReadIn, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    q = update(Notification).where(Notification.user_sub == p.sub, Notification.read_at.is_(None))
    if body.ids is not None:
        q = q.where(Notification.id.in_([i for i in body.ids if len(i) <= 36]))
    db.execute(q.values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"unread": _unread(db, request, p)}
