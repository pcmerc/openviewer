"""System status (admin, dev), problem studies and audit log (admin).

Only the problem-study list can include PHI (file names often hold patient
names), and only for locations the admin's own groups can access.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import ROLE_ADMIN, ROLE_DEV, Principal, require_roles
from ..config import get_settings
from ..db import get_db
from ..models import AuditEvent, Study
from ..scanner import PENDING_GRACE
from ..writeback import studies_awaiting_writeback

router = APIRouter(prefix="/api/admin")


@router.get("/status")
def status(request: Request, p: Principal = Depends(require_roles(ROLE_ADMIN, ROLE_DEV)), db: Session = Depends(get_db)):
    scanner = request.app.state.scanner
    counts: dict[str, dict[str, int]] = {}
    for loc_id, st, n in db.execute(select(Study.location_id, Study.status, func.count()).group_by(Study.location_id, Study.status)):
        counts.setdefault(loc_id, {})[st] = n
    settings = get_settings()
    pending_before = datetime.now(timezone.utc) - PENDING_GRACE
    return {
        "version": settings.version,
        "revision": settings.revision[:12],
        "scanner": {
            "enabled": scanner is not None,
            "last_run": scanner.last_run.isoformat() if scanner and scanner.last_run else None,
            "last_stats": scanner.last_stats if scanner else {},
        },
        "locations": [
            {
                "id": l.id, "name": l.name, "path": l.path, "groups": sorted(l.groups),
                "allow_comment_writeback": l.allow_comment_writeback, "studies": counts.get(l.id, {}),
                # Studies whose comments are saved in OpenViewer but not yet in their .lay file.
                "writeback_pending": len(studies_awaiting_writeback(db, l.id, pending_before)),
            }
            for l in request.app.state.locations.values()
        ],
    }


@router.get("/problems")
def problem_studies(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    p: Principal = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """Studies that cannot be read or are no longer found, unreadable first.

    The reason never contains PHI. The file path is returned only where the
    admin could open the location's studies anyway.
    """
    locs = request.app.state.locations
    where = (Study.status.in_(("error", "missing")), Study.location_id.in_(list(locs)))
    total = db.scalar(select(func.count()).select_from(Study).where(*where)) or 0
    rows = db.scalars(select(Study).where(*where).order_by(Study.status, Study.updated_at.desc()).limit(limit)).all()
    items = []
    for s in rows:
        loc = locs[s.location_id]
        visible = p.can_access(loc)
        items.append({
            "id": s.id if visible else None,
            "location_id": loc.id,
            "location_name": loc.name,
            "status": s.status,
            # A missing study keeps the error from its last read; it no longer applies.
            "reason": s.error if s.status == "error" else None,
            "path": s.rel_path if visible else None,
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        })
    shown = sum(1 for i in items if i["path"] is not None)
    if shown:
        audit.record(p.sub, "admin.problems_view", actor_name=p.display, ip=p.ip,
                     detail={"count": len(items), "paths_shown": shown}, coalesce=True)
    return {"items": items, "total": total}


@router.post("/rescan", status_code=202)
def rescan(request: Request, p: Principal = Depends(require_roles(ROLE_ADMIN))):
    if request.app.state.scanner:
        request.app.state.scanner.trigger()
    audit.record(p.sub, "admin.rescan", actor_name=p.display, ip=p.ip)
    return {"ok": True}


@router.get("/audit")
def audit_log(
    actor: str = Query("", max_length=200),
    action: str = Query("", max_length=64),
    study_id: str = Query("", max_length=36),
    before_id: int | None = None,
    limit: int = Query(100, ge=1, le=500),
    p: Principal = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    stmt = select(AuditEvent)
    if actor:
        stmt = stmt.where((AuditEvent.actor == actor) | (AuditEvent.actor_name == actor))
    if action:
        stmt = stmt.where(AuditEvent.action == action)
    if study_id:
        stmt = stmt.where(AuditEvent.study_id == study_id)
    if before_id:
        stmt = stmt.where(AuditEvent.id < before_id)
    rows = db.scalars(stmt.order_by(AuditEvent.id.desc()).limit(limit)).all()
    audit.record(p.sub, "admin.audit_view", actor_name=p.display, ip=p.ip, detail={"filters": {"actor": bool(actor), "action": action}})
    return {
        "items": [
            {
                "id": e.id, "at": e.at.isoformat(), "actor": e.actor, "actor_name": e.actor_name, "action": e.action,
                "study_id": e.study_id, "outcome": e.outcome, "ip": e.ip, "detail": e.detail,
            }
            for e in rows
        ]
    }
