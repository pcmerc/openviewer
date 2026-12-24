"""System status (admin, dev), problem studies and audit log (admin).

Only the problem-study lists can include PHI (file names often hold patient
names), and only for locations the admin's own groups can access. The same
goes for removing or relinking a missing study.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import audit, entries
from ..auth import ROLE_ADMIN, ROLE_DEV, TRAINEE_RULES_KEY, Principal, attending_required, aware, require_roles
from ..config import get_settings
from ..db import get_db
from ..models import AuditEvent, SiteSetting, Study
from ..scanner import PENDING_GRACE, take_over
from ..writeback import studies_awaiting_writeback
from .studies import load_study

router = APIRouter(prefix="/api/admin")


class TraineeRules(BaseModel):
    require_attending: StrictBool


def _trainee_rules(db: Session) -> dict:
    row = db.get(SiteSetting, TRAINEE_RULES_KEY)
    return {
        "require_attending": attending_required(db),
        "updated_at": aware(row.updated_at).isoformat() if row else None,
        "updated_by": (row.value.get("by_name") or row.updated_by) if row else None,
    }


@router.get("/trainee-rules")
def get_trainee_rules(p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    return _trainee_rules(db)


@router.put("/trainee-rules")
def set_trainee_rules(body: TraineeRules, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Whether only attendings add addenda and mark studies reviewed. Applies at once."""
    before = attending_required(db)
    row = db.get(SiteSetting, TRAINEE_RULES_KEY, with_for_update=True)
    if row is None:
        row = SiteSetting(key=TRAINEE_RULES_KEY)
        db.add(row)
    row.value = {"require_attending": body.require_attending, "by_name": p.display[:200]}
    row.updated_at, row.updated_by = datetime.now(timezone.utc), p.sub
    db.commit()
    audit.record(p.sub, "admin.trainee_rules", actor_name=p.display, ip=p.ip,
                 detail={"require_attending": {"from": before, "to": body.require_attending}})
    return _trainee_rules(db)


@router.get("/status")
def status(request: Request, p: Principal = Depends(require_roles(ROLE_ADMIN, ROLE_DEV)), db: Session = Depends(get_db)):
    scanner = request.app.state.scanner
    counts: dict[str, dict[str, int]] = {}
    listed = or_(Study.status != "missing", Study.archived_at.is_(None))
    for loc_id, st, n in db.execute(
        select(Study.location_id, Study.status, func.count()).where(listed).group_by(Study.location_id, Study.status)
    ):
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
    removed: bool = False,
    p: Principal = Depends(require_roles(ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """Studies that cannot be read or are no longer found, unreadable first.

    With ``removed``, the missing studies an administrator took off that list
    whose saved work was kept. The reason never contains PHI. The file path is
    returned only where the admin could open the location's studies anyway.
    """
    locs = request.app.state.locations
    here = Study.location_id.in_(list(locs))
    is_removed = (here, Study.status == "missing", Study.archived_at.is_not(None))
    if removed:
        where, order = is_removed, (Study.archived_at.desc(), Study.id)
    else:
        where = (here, or_(Study.status == "error", (Study.status == "missing") & Study.archived_at.is_(None)))
        order = (Study.status, Study.updated_at.desc(), Study.id)
    total = db.scalar(select(func.count()).select_from(Study).where(*where)) or 0
    rows = db.scalars(select(Study).where(*where).order_by(*order).limit(limit)).all()
    work = entries.saved_work(db, [s.id for s in rows if s.status == "missing" and p.can_access(locs[s.location_id])])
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
            # What OpenViewer holds for a missing study, e.g. {"comments": 2, "report": "signed"}.
            "work": work.get(s.id, {}) if visible and s.status == "missing" else None,
            "updated_at": s.updated_at.isoformat() if s.updated_at else None,
            "removed_at": s.archived_at.isoformat() if removed and s.archived_at else None,
            "removed_by": s.archived_by_name if removed and visible else None,
        })
    shown = sum(1 for i in items if i["path"] is not None)
    if shown:
        audit.record(p.sub, "admin.problems_view", actor_name=p.display, ip=p.ip,
                     detail={"count": len(items), "paths_shown": shown}, coalesce=True)
    return {
        "items": items, "total": total,
        "removed_total": total if removed else db.scalar(select(func.count()).select_from(Study).where(*is_removed)) or 0,
    }


class RemoveIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)


@router.post("/problems/remove")
def remove_problems(
    body: RemoveIn, request: Request, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Take missing studies off the lists. Study files are never touched.

    An entry that holds saved work is archived and can be restored; one that
    holds none is deleted. Anything that is not missing any more is skipped.
    """
    done = {"deleted": 0, "archived": 0, "skipped": 0}
    for study_id in dict.fromkeys(body.ids):
        try:
            study, loc = load_study(db, request, p, study_id)
        except HTTPException:  # unknown, or in a location this admin cannot open
            done["skipped"] += 1
            continue
        result = entries.remove_missing(db, study.id, p.display)
        done[result or "skipped"] += 1
        if result:
            audit.record(p.sub, "admin.study_remove", actor_name=p.display, study_id=study_id, ip=p.ip,
                         detail={"result": result, "location": loc.id})
    return done


def _missing(db: Session, request: Request, p: Principal, study_id: str):
    study, loc = load_study(db, request, p, study_id)
    if study.status != "missing":
        raise HTTPException(409, "This study is not missing any more. Reload the list.")
    return study, loc


@router.post("/problems/{study_id}/restore")
def restore_problem(
    study_id: str, request: Request, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Put a removed study back on the list of missing studies."""
    study, loc = _missing(db, request, p, study_id)
    if study.archived_at is not None:
        study.archived_at, study.archived_by_name = None, ""
        db.commit()
        audit.record(p.sub, "admin.study_restore", actor_name=p.display, study_id=study_id, ip=p.ip, detail={"location": loc.id})
    return {"ok": True}


def _facts(s: Study) -> dict:
    return {
        "id": s.id, "path": s.rel_path, "patient_name": s.patient_name, "patient_id": s.patient_id,
        "test_date": s.test_date, "test_time": s.test_time, "duration_seconds": s.duration_seconds,
    }


_IDENTITY = (("patient_id", "MRN"), ("test_date", "recording date"), ("test_time", "start time"))


def _differences(a, b) -> list[str]:
    """What does not show these to be the same recording. A blank value never counts as a match."""
    norm = lambda v: (v or "").strip().casefold()  # noqa: E731
    return [label for field, label in _IDENTITY if not norm(getattr(a, field)) or norm(getattr(a, field)) != norm(getattr(b, field))]


class CandidatesIn(BaseModel):
    q: str = Field("", max_length=100)


@router.post("/problems/{study_id}/candidates")
def relink_candidates(
    study_id: str, body: CandidatesIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Studies in the same location a missing one may have become, best match first.

    A POST so that a searched name stays out of URLs and server logs.
    """
    study, loc = _missing(db, request, p, study_id)
    cols = (Study.id, Study.rel_path, Study.patient_name, Study.patient_id, Study.test_date, Study.test_time, Study.duration_seconds)
    rows = db.execute(select(*cols).where(Study.location_id == loc.id, Study.status == "ok")).all()
    if q := body.q.strip().casefold():
        rows = [r for r in rows if any(q in (v or "").casefold() for v in (r.rel_path, r.patient_name, r.patient_id, r.test_date))]
    base = study.rel_path.rsplit("/", 1)[-1].casefold()
    name = study.patient_name.strip().casefold()
    ranked = sorted(
        ((_differences(study, r), r) for r in rows),
        key=lambda x: (len(x[0]), not name or x[1].patient_name.strip().casefold() != name, "MRN" in x[0],
                       x[1].rel_path.rsplit("/", 1)[-1].casefold() != base, x[1].rel_path),
    )
    audit.record(p.sub, "admin.relink_view", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"count": len(ranked)}, coalesce=True)
    return {
        "study": _facts(study), "total": len(ranked),
        "items": [{**_facts(r), "differs": differs, "conflict": entries.conflict(db, study.id, r.id)} for differs, r in ranked[:25]],
    }


class RelinkIn(BaseModel):
    target_id: str = Field(min_length=1, max_length=36)
    confirm_differences: bool = False


@router.post("/problems/{study_id}/relink")
def relink_problem(
    study_id: str, body: RelinkIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Join a missing study with the study its files became, in the same location.

    Saved work ends up on another recording, so unless the MRN, date and start
    time all match the caller has to say the difference was checked.
    """
    study, loc = _missing(db, request, p, study_id)
    target, target_loc = load_study(db, request, p, body.target_id)
    if target_loc.id != loc.id:
        raise HTTPException(422, "A study can only be relinked within its own location.")
    differs = _differences(study, target)
    if differs and not body.confirm_differences:
        raise HTTPException(409, f"Not shown to be the same recording: check the {', '.join(differs)}.")
    try:
        kept = take_over(db, loc, study_id, body.target_id)
    except entries.EntryConflict as exc:
        raise HTTPException(409, str(exc)) from None
    audit.record(p.sub, "admin.study_relink", actor_name=p.display, study_id=kept.id, ip=p.ip,
                 detail={"missing": study_id, "target": body.target_id, "location": loc.id, "differs": differs})
    return {"id": kept.id}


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
