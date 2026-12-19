"""Reading-room overview and bulk assignment.

The dashboard counts only studies in locations the person can access. It holds
no patient details: just counts, durations and reader names, plus the id of
the study that has waited longest so the list can open it.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import ROLE_ADMIN, ROLE_TRAINEE, ROLE_USER, Principal, aware, current_principal, require_roles
from ..db import get_db
from ..models import InterpretationReport, Study
from ..notify import notify
from .studies import _locations, eligible_readers, is_overdue, load_study, study_summary

router = APIRouter(prefix="/api")

MAX_BULK = 200


@router.get("/dashboard")
def dashboard(request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    locs = [k for k, v in _locations(request).items() if p.can_access(v)]
    now = datetime.now(timezone.utc)
    if not locs:
        return {"counts": {}, "turnaround_hours": None, "turnaround_n": 0, "oldest_waiting": None, "workload": [],
                "trainee": ROLE_TRAINEE in p.roles}
    rows = db.execute(
        select(Study, InterpretationReport.signed_at, InterpretationReport.signed_by_name, InterpretationReport.signed_by_sub)
        .outerjoin(InterpretationReport, InterpretationReport.study_id == Study.id)
        .where(Study.location_id.in_(locs), Study.status == "ok")
    ).all()
    # Reports in the co-signature loop: waiting for an attending, or returned to the trainee.
    loop = db.execute(
        select(InterpretationReport.status, InterpretationReport.author_sub, InterpretationReport.reviewer_sub,
               InterpretationReport.returned_at)
        .join(Study, Study.id == InterpretationReport.study_id)
        .where(Study.location_id.in_(locs), Study.status == "ok", InterpretationReport.author_sub != "",
               InterpretationReport.status.in_(("submitted", "draft")))
    ).all()
    submitted = [(author, reviewer) for status, author, reviewer, _ in loop if status == "submitted"]
    # Waiting matches the study list's "Needs review": readable and not reviewed yet.
    waiting = [s for s, *_ in rows if s.review_state != "reviewed"]
    week, month = now - timedelta(days=7), now - timedelta(days=30)
    signed = [(s, aware(at), by, sub) for s, at, by, sub in rows if at is not None]
    # Turnaround: from the study's arrival in OpenViewer to its signed report.
    hours = [(at - aware(s.first_seen)).total_seconds() / 3600 for s, at, _, _ in signed if at >= month and s.first_seen]
    oldest = min(waiting, key=lambda s: aware(s.first_seen), default=None)

    workload: dict[str, dict] = {}
    for s in waiting:
        if s.assigned_sub:
            w = workload.setdefault(s.assigned_sub, {"name": s.assigned_name, "open": 0, "signed_30d": 0})
            w["open"] += 1
    for _, at, by, sub in signed:
        if at >= month and sub:
            w = workload.setdefault(sub, {"name": by, "open": 0, "signed_30d": 0})
            w["signed_30d"] += 1
    return {
        "counts": {
            "my_queue": sum(1 for s in waiting if s.assigned_sub == p.sub),
            "unassigned": sum(1 for s in waiting if not s.assigned_sub),
            "my_drafts": sum(1 for s, *_ in rows if s.report_state == "draft" and s.assigned_sub == p.sub),
            "awaiting_signature": sum(1 for s, *_ in rows if s.report_state == "draft"),
            # Co-signature: everything waiting, what was asked of me, and (for a trainee) my own.
            "awaiting_cosign": len(submitted),
            "cosign_for_me": sum(1 for _, reviewer in submitted if reviewer == p.sub),
            "my_submitted": sum(1 for author, _ in submitted if author == p.sub),
            "returned_to_me": sum(1 for status, author, _, at in loop if status == "draft" and at and author == p.sub),
            "in_review": sum(1 for s, *_ in rows if s.review_state == "in_review"),
            # Still to read: marked STAT, and past the due time.
            "stat": sum(1 for s in waiting if s.priority == "stat"),
            "overdue": sum(1 for s in waiting if is_overdue(s, now)),
            "signed_7d": sum(1 for _, at, _, _ in signed if at >= week),
        },
        "trainee": ROLE_TRAINEE in p.roles,
        "turnaround_hours": round(statistics.median(hours), 1) if hours else None,
        "turnaround_n": len(hours),
        "oldest_waiting": {"id": oldest.id, "hours": round((now - aware(oldest.first_seen)).total_seconds() / 3600, 1)}
        if oldest is not None and oldest.first_seen else None,
        "workload": sorted(
            ({"id": k, "me": k == p.sub, **v} for k, v in workload.items()),
            key=lambda w: (-w["open"], -w["signed_30d"], (w["name"] or "").lower()),
        ),
    }


@router.get("/readers")
def readers(request: Request, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Readers who can see at least one of the locations you can see (for assigning several studies at once)."""
    out: dict[str, dict] = {}
    for loc in _locations(request).values():
        if p.can_access(loc):
            for u in eligible_readers(db, loc):
                out.setdefault(u.sub, {"id": u.sub, "name": u.name, "me": u.sub == p.sub})
    return {"items": sorted(out.values(), key=lambda r: (r["name"] or "").lower())}


class BulkAssignIn(BaseModel):
    studies: list[str] = Field(min_length=1, max_length=MAX_BULK)
    reader: str | None = Field(None, max_length=200)  # a reader's id, or null to unassign


@router.post("/studies/bulk-assign")
def bulk_assign(body: BulkAssignIn, request: Request, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)),
                db: Session = Depends(get_db)):
    """Assign several studies to one reader (or unassign them). Studies that reader can't see are skipped."""
    done, skipped, changes = [], [], []
    now = datetime.now(timezone.utc)
    # Check access to every study first (a refusal is audited on its own connection),
    # then change them all in one transaction.
    found = []
    for sid in dict.fromkeys(body.studies):
        try:
            found.append(load_study(db, request, p, sid))
        except HTTPException:
            skipped.append({"id": sid, "reason": "not found"})
    readers: dict[str, dict] = {}
    for study, loc in found:
        if body.reader:
            if loc.id not in readers:
                readers[loc.id] = {u.sub: u for u in eligible_readers(db, loc)}
            target = readers[loc.id].get(body.reader)
            if target is None:
                skipped.append({"id": study.id, "reason": "that reader can't see this study"})
                continue
        before = study.assigned_name or None
        if body.reader:
            if target.sub != study.assigned_sub:
                notify(db, [target.sub], "assigned", study.id, actor_sub=p.sub, actor_name=p.display)
            study.assigned_sub, study.assigned_name = target.sub, target.name
            study.assigned_by_name, study.assigned_at = p.display, now
        else:
            study.assigned_sub, study.assigned_name, study.assigned_by_name, study.assigned_at = "", "", "", None
        done.append(study_summary(study, loc))
        changes.append((study.id, before, study.assigned_name or None))
    db.commit()
    for sid, before, after in changes:
        audit.record(p.sub, "study.assign", actor_name=p.display, study_id=sid, ip=p.ip,
                     detail={"before": before, "after": after, "bulk": True})
    return {"updated": done, "skipped": skipped}
