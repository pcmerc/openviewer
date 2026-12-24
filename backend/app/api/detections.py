"""Automated spike and seizure candidates: run the search, list, confirm or dismiss.

The search runs in a background thread (at most two at a time per process) and
keeps its state in the database, so any replica can report progress. Readers'
decisions survive a re-run: candidates already confirmed or dismissed are kept,
and the new run does not add them again.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit
from .. import db as dbmod
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, aware, current_principal, require_roles
from ..db import get_db
from ..detect import VERSION, Candidate, detect
from ..formats import open_recording
from ..layfile import sanitize_comment_text
from ..models import Annotation, Detection, DetectionRun
from .montages import current_categories
from .studies import _bump_rev, _open_files, _writeback, annotation_out, load_study

log = logging.getLogger("openviewer.detect")
router = APIRouter(prefix="/api")

_slots = threading.BoundedSemaphore(2)  # CPU-bound: keep room for everyone else
# This process's searches, running or waiting for a slot: study -> who asked.
_mine: dict[str, str] = {}
_mine_lock = threading.Lock()
MAX_QUEUED, MAX_QUEUED_PER_PERSON = 40, 10
STALE_AFTER = timedelta(minutes=30)  # a run that has said nothing for this long died with its process


def run_out(r: DetectionRun | None) -> dict | None:
    if r is None:
        return None
    return {
        "status": r.status,
        "progress": round(r.progress, 3),
        "version": r.version,
        "seconds_analyzed": r.seconds_analyzed,
        "started_by": r.started_by_name,
        "started_at": aware(r.started_at).isoformat(),
        "finished_at": aware(r.finished_at).isoformat() if r.finished_at else None,
        "error": r.error or None,
    }


def detection_out(d: Detection) -> dict:
    return {
        "id": d.id,
        "kind": d.kind,
        "onset": d.onset,
        "duration": d.duration,
        "channels": d.channels,
        "score": d.score,
        "status": d.status,
        "reviewed_by": d.reviewed_by_name or None,
        "reviewed_at": aware(d.reviewed_at).isoformat() if d.reviewed_at else None,
        "annotation_id": d.annotation_id,
    }


@router.get("/studies/{study_id}/detections")
def list_detections(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    items = db.scalars(select(Detection).where(Detection.study_id == study.id).order_by(Detection.onset)).all()
    return {"run": run_out(db.get(DetectionRun, study.id)), "items": [detection_out(d) for d in items]}


@router.post("/studies/{study_id}/detections/run", status_code=202)
def start_detection(
    study_id: str, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    study, loc = load_study(db, request, p, study_id)
    _open_files(study, loc)  # fail now, in the request, if the files cannot be read
    run = db.get(DetectionRun, study.id)
    now = datetime.now(timezone.utc)
    if run is not None and run.status == "running" and now - aware(run.started_at) < STALE_AFTER:
        raise HTTPException(409, "a search is already running for this study")
    with _mine_lock:
        if study.id in _mine:  # still waiting its turn, however long ago it was asked for
            raise HTTPException(409, "a search is already running for this study")
        if len(_mine) >= MAX_QUEUED or sum(1 for who in _mine.values() if who == p.sub) >= MAX_QUEUED_PER_PERSON:
            raise HTTPException(429, "Too many searches are waiting. Try again when some have finished.")
        _mine[study.id] = p.sub
    try:
        return _start(db, study.id, run, p, os.path.join(loc.path, study.rel_path), loc.path, now)
    except BaseException:
        with _mine_lock:
            _mine.pop(study.id, None)
        raise


def _start(db: Session, study_id: str, run: DetectionRun | None, p: Principal, path: str, root: str, now: datetime) -> dict:
    if run is None:
        run = DetectionRun(study_id=study_id)
        db.add(run)
    run.status, run.progress, run.version, run.error = "running", 0.0, VERSION, ""
    run.started_by_name, run.started_at, run.finished_at = p.display, now, None
    db.commit()
    audit.record(p.sub, "study.detect", actor_name=p.display, study_id=study_id, ip=p.ip)
    threading.Thread(target=_run_and_forget, args=(study_id, path, root), name="detect", daemon=True).start()
    return run_out(run)


def _run_and_forget(study_id: str, path: str, root: str) -> None:
    try:
        _run(study_id, path, root)
    finally:
        with _mine_lock:
            _mine.pop(study_id, None)


def _run(study_id: str, path: str, root: str) -> None:
    factory = dbmod.session_factory()
    with _slots:
        last = [0.0]

        def progress(x: float) -> None:
            if x - last[0] < 0.05 and x < 1:
                return
            last[0] = x
            with factory() as db:
                r = db.get(DetectionRun, study_id)
                if r is not None:
                    r.progress = x
                    db.commit()

        try:
            rec = open_recording(path, root)
            found = detect(rec, progress)
            seconds = rec.sample_count() / rec.sampling_rate
        except Exception:  # noqa: BLE001 - report, never crash the worker
            log.exception("study %s: candidate search failed", study_id)
            with factory() as db:
                r = db.get(DetectionRun, study_id)
                if r is not None:
                    r.status, r.error, r.finished_at = "failed", "the search could not finish", datetime.now(timezone.utc)
                    db.commit()
            return
        with factory() as db:
            _store(db, study_id, found)
            r = db.get(DetectionRun, study_id)
            if r is not None:
                r.status, r.progress, r.seconds_analyzed, r.finished_at = "done", 1.0, seconds, datetime.now(timezone.utc)
            db.commit()


def _store(db: Session, study_id: str, found: list[Candidate]) -> None:
    """Replace open candidates with the new ones, keeping readers' decisions."""
    db.execute(delete(Detection).where(Detection.study_id == study_id, Detection.status == "candidate"))
    reviewed = db.scalars(select(Detection).where(Detection.study_id == study_id)).all()

    def known(c: Candidate) -> bool:
        for d in reviewed:
            if d.kind != c.kind:
                continue
            if c.kind == "spike" and abs(d.onset - c.onset) < 0.5:
                return True
            if c.kind == "seizure" and c.onset < d.onset + d.duration and d.onset < c.onset + c.duration:
                return True
        return False

    for c in found:
        if not known(c):
            db.add(Detection(study_id=study_id, kind=c.kind, onset=c.onset, duration=c.duration,
                             channels=c.channels, score=c.score))


class ReviewIn(BaseModel):
    status: Literal["confirmed", "dismissed", "candidate"]


def _category_for(db: Session, kind: str) -> str:
    cats = current_categories(db)
    wanted = ("Spike", "Sharp wave") if kind == "spike" else ("Possible seizure", "Seizure")
    return next((c for c in wanted if c in cats), "")


@router.put("/detections/{detection_id}")
def review_detection(
    detection_id: str, body: ReviewIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Confirm (adds a comment), dismiss, or return a dismissed candidate to the list."""
    d = db.get(Detection, detection_id) if len(detection_id) <= 36 else None
    if d is None:
        raise HTTPException(404, "candidate not found")
    try:
        study, loc = load_study(db, request, p, d.study_id)
    except HTTPException:  # the same answer as for one that doesn't exist
        raise HTTPException(404, "candidate not found") from None
    if d.status == "confirmed":
        raise HTTPException(409, "already confirmed; edit or delete its comment instead")
    before = d.status
    d.status, d.reviewed_by_name, d.reviewed_at = body.status, p.display, datetime.now(timezone.utc)
    warning = None
    if body.status == "confirmed":
        category = _category_for(db, d.kind)
        what = "" if category else ("Spike, " if d.kind == "spike" else "Possible seizure, ")
        chans = ", ".join(d.channels[:6]) + ("..." if len(d.channels) > 6 else "")
        a = Annotation(
            study_id=d.study_id, origin="app", onset=round(d.onset, 3), duration=round(d.duration, 3),
            category=category, text=sanitize_comment_text(f"{what}automated candidate confirmed{f': {chans}' if chans else ''}", 500),
            created_by=p.sub, author_name=p.display, updated_by=p.sub,
        )
        db.add(a)
        db.flush()
        d.annotation_id = a.id
    if body.status == "candidate":
        d.reviewed_by_name, d.reviewed_at = "", None
    db.commit()
    audit.record(p.sub, "study.detection_review", actor_name=p.display, study_id=d.study_id, ip=p.ip,
                 detail={"detection_id": d.id, "kind": d.kind, "before": before, "after": body.status})
    out = {"detection": detection_out(d), "annotation": None, "warning": None}
    if d.annotation_id and body.status == "confirmed":
        _bump_rev(db, study.id)
        audit.record(p.sub, "annotation.create", actor_name=p.display, study_id=study.id, ip=p.ip,
                     detail={"annotation_id": d.annotation_id, "from_detection": d.id})
        warning = _writeback(db, loc, study)
        a = db.get(Annotation, d.annotation_id)
        out["annotation"], out["warning"] = (annotation_out(a, p) if a else None), warning
    return out

