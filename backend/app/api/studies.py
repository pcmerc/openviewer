"""Study catalog, waveform data, trends and annotations."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import and_, func, or_, select, true, update
from sqlalchemy.orm import Session

from .. import artifact, audit, burden, catalog, daily, protocol
from ..auth import ROLE_ADMIN, ROLE_TRAINEE, ROLE_USER, Principal, aware, current_principal, needs_attending, require_roles, roles_for
from ..capacity import give_back
from ..catalog import recorded_time, study_stage
from ..config import get_settings
from ..db import get_db
from ..eeg import (
    MONTAGES, available_montages, build_custom_montage, build_montage, compute_trends, display_label, is_eeg,
    montage_as_names, normalize_label, render_extra, render_window,
)
from ..analysis import MAP_BANDS, MAX_SPECTRUM_SECONDS, scalp_map, spectrum
from ..artifact import BLOCK_SECONDS
from ..edf_export import ExportComment, export_edf
from ..formats import FormatError, Recording, open_recording
from ..layfile import MAX_SECONDS, sanitize_comment_text
from ..limits import Busy, TooMuchData, heavy
from ..locations import Location
from ..models import Annotation, Detection, InterpretationReport, KnownUser, Study, StudyPresence
from ..notify import mentioned, notify
from ..reporting import addenda_for, interpretation_out
from ..writeback import WritebackError, display_text, write_annotations
from .montages import current_categories, find_montage, montage_out, visible_montages

router = APIRouter(prefix="/api")

def _locations(request: Request) -> dict[str, Location]:
    return request.app.state.locations


def load_study(db: Session, request: Request, p: Principal, study_id: str) -> tuple[Study, Location]:
    """Fetch a study the principal may access; respond 404 otherwise (no existence leak)."""
    study = db.get(Study, study_id) if len(study_id) <= 36 else None
    loc = _locations(request).get(study.location_id) if study else None
    if study is None or loc is None or not p.can_access(loc):
        if study is not None:
            audit.record(p.sub, "study.access_denied", actor_name=p.display, study_id=study.id, outcome="denied", ip=p.ip)
        raise HTTPException(404, "study not found")
    return study, loc


def _open_files(study: Study, loc: Location) -> Recording:
    path = os.path.join(loc.path, study.rel_path)
    if not loc.contains(path) or os.path.islink(path):
        raise HTTPException(404, "study not found")
    try:
        return open_recording(path, loc.path)
    except (OSError, FormatError, UnicodeError):
        raise HTTPException(409, "study files unavailable") from None


@contextmanager
def _heavy(values: float):
    """Large pieces of work take turns; when too many are waiting, the reader is asked to try again."""
    try:
        with heavy(values):
            yield
    except Busy:
        raise HTTPException(503, "The server is busy. Try again in a moment.", headers={"Retry-After": "5"}) from None


def writeback_enabled(loc: Location, study: Study) -> bool:
    return loc.allow_comment_writeback and study.format == "lay-dat"


REVIEW_STATES = ("new", "in_review", "reviewed")


def _recorded_key(s: Study) -> datetime:
    """Recording date and time for sorting; header formats vary, so fall back to when it was found."""
    return recorded_time(s.test_date, s.test_time) or (
        aware(s.first_seen) if s.first_seen else datetime.min.replace(tzinfo=timezone.utc))


def is_overdue(s: Study, now: datetime | None = None) -> bool:
    """Past its due time and still not reviewed."""
    return bool(s.due_at) and s.status == "ok" and s.review_state != "reviewed" and aware(s.due_at) < (now or datetime.now(timezone.utc))


def study_summary(s: Study, loc: Location) -> dict:
    return {
        "id": s.id,
        "location": {"id": loc.id, "name": loc.name},
        "status": s.status,
        "patient_name": s.patient_name,
        "patient_id": s.patient_id,
        "test_date": s.test_date,
        "test_time": s.test_time,
        "duration_seconds": round(s.duration_seconds, 3),
        "sampling_rate": s.sampling_rate,
        "channel_count": s.channel_count,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "last_growth_at": s.last_growth_at.isoformat() if s.last_growth_at else None,
        "stage": study_stage(s.rel_path),
        "review": {
            "state": s.review_state or "new",
            "by": s.review_by_name or None,
            "at": s.review_at.isoformat() if s.review_at else None,
        },
        "assigned": {
            "id": s.assigned_sub,
            "name": s.assigned_name,
            "by": s.assigned_by_name or None,
            "at": s.assigned_at.isoformat() if s.assigned_at else None,
        } if s.assigned_sub else None,
        "report": s.report_state or None,  # None | draft | submitted | signed
        "priority": {
            "level": s.priority or "routine",
            "due_at": aware(s.due_at).isoformat() if s.due_at else None,
            "overdue": is_overdue(s),
            "by": s.priority_by_name or None,
            "at": aware(s.priority_at).isoformat() if s.priority_at else None,
        },
        "videos": (s.video_count or 0) if get_settings().video_enabled else 0,  # video files a browser can play
    }


class StudyQuery(BaseModel):
    q: str = Field("", max_length=100)
    location: str = Field("", max_length=64)
    stage: Literal["", "in_progress", "complete"] = ""
    review: Literal["", "new", "in_review", "reviewed", "needs_review"] = ""
    sort: Literal["recent", "recorded_desc", "recorded_asc", "name", "duration", "priority"] = "recent"
    priority: Literal["", "stat", "urgent", "expedited", "overdue"] = ""
    assigned: Literal["", "me", "unassigned"] = ""
    report: Literal["", "none", "draft", "submitted", "signed"] = ""
    patient: str = Field("", max_length=100)  # exact MRN: one patient's studies
    include_missing: bool = False
    also: str = Field("", max_length=36)  # a study to return as well when it is not on this page
    limit: int = Field(200, ge=1, le=1000)
    offset: int = Field(0, ge=0, le=1_000_000_000)


@router.get("/studies")
def list_studies_by_url(
    request: Request, f: Annotated[StudyQuery, Query()], p: Principal = Depends(current_principal), db: Session = Depends(get_db),
):
    """The study list. To look for a patient use the POST form below: an address ends up in proxy logs."""
    return _list_studies(request, f, p, db)


@router.post("/studies/list")
def list_studies(request: Request, f: StudyQuery, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return _list_studies(request, f, p, db)


def _list_studies(request: Request, f: StudyQuery, p: Principal, db: Session) -> JSONResponse:
    q, location, patient, also, include_missing = f.q, f.location, f.patient, f.also, f.include_missing
    allowed = {k: v for k, v in _locations(request).items() if p.can_access(v)}
    locs = {k: v for k, v in allowed.items() if k == location} if location else allowed
    all_locations = [{"id": l.id, "name": l.name} for l in allowed.values()]
    if not locs:
        return {"items": [], "total": 0, "also": None, "locations": all_locations, "counts": {}}
    scope = [Study.location_id.in_(list(locs))]
    # Never the missing ones an administrator removed.
    scope.append(or_(Study.status != "missing", Study.archived_at.is_(None)) if include_missing else Study.status != "missing")
    found = list(scope)
    if patient:
        found.append(Study.patient_id == patient.strip())
    if q:
        found.append(catalog.matches(q))
    now = datetime.now(timezone.utc)
    chosen = catalog.filters(stage=f.stage, review=f.review, priority=f.priority, assigned=f.assigned, report=f.report, sub=p.sub, now=now)
    # Counts for the filter chips, before the filters themselves.
    counts = catalog.counts(db, found, {
        "total": and_(true(), *chosen),
        "in_progress": Study.stage == "in_progress",
        "complete": Study.stage == "complete",
        "needs_review": catalog.TO_READ,
        "in_review": Study.review_state == "in_review",
        "reviewed": Study.review_state == "reviewed",
        # My queue: assigned to me and not yet reviewed.
        "mine": and_(catalog.TO_READ, Study.assigned_sub == p.sub),
        "unassigned": and_(catalog.TO_READ, catalog.UNASSIGNED),
        "report_draft": Study.report_state == "draft",
        "report_submitted": Study.report_state == "submitted",
        # Still to read and marked STAT or urgent; and past the due time.
        "expedited": catalog.EXPEDITED,
        "stat": catalog.STAT_TO_READ,
        "overdue": catalog.overdue(now),
    })
    total = counts.pop("total")
    page = list(db.scalars(select(Study).where(*found, *chosen).order_by(*catalog.ordering(f.sort)).offset(f.offset).limit(f.limit)))
    extra = db.scalar(select(Study).where(*scope, Study.id == also)) if also and all(s.id != also for s in page) else None
    # How many studies each patient (by MRN) has here, for the "N EEGs" link on each row.
    mrns = {s.patient_id for s in (*page, *([extra] if extra else [])) if s.patient_id}
    per_patient = {mrn: n for mrn, n in db.execute(
        select(Study.patient_id, func.count()).where(*scope, Study.patient_id.in_(mrns)).group_by(Study.patient_id)
    )} if mrns else {}
    audit.record(p.sub, "study.list", actor_name=p.display, ip=p.ip, detail={"count": total}, coalesce=True)
    out = lambda s: {**study_summary(s, locs[s.location_id]), "patient_studies": per_patient.get(s.patient_id, 1)}  # noqa: E731
    # Every open list asks for this again and again: plain values already, so skip FastAPI's re-encoding of each.
    return JSONResponse({
        "items": [out(s) for s in page],
        "total": total,
        "also": out(extra) if extra else None,
        "locations": all_locations,
        "counts": counts,
    })


class ReviewIn(BaseModel):
    state: Literal["new", "in_review", "reviewed"]


@router.put("/studies/{study_id}/review")
def set_review(
    study_id: str, body: ReviewIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Set the shared review state (start review, mark reviewed, reopen)."""
    study, loc = load_study(db, request, p, study_id)
    db.refresh(study, with_for_update=True)  # an attending may be signing at this moment
    before = study.review_state
    if "reviewed" in (body.state, before) and needs_attending(db, p):
        raise HTTPException(403, "An attending marks a study reviewed." if body.state == "reviewed" else "An attending reopens a reviewed study.")
    study.review_state = body.state
    if body.state == "new":
        study.review_by_sub, study.review_by_name, study.review_at = "", "", None
    else:
        study.review_by_sub, study.review_by_name, study.review_at = p.sub, p.display, datetime.now(timezone.utc)
    db.commit()
    audit.record(p.sub, "study.review", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"before": before, "after": body.state})
    return study_summary(study, loc)


class PriorityIn(BaseModel):
    level: Literal["routine", "urgent", "stat"]
    due_at: datetime | None = None  # when it should be read by; null for no due time

    @field_validator("due_at")
    @classmethod
    def _due(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        v = aware(v).astimezone(timezone.utc).replace(microsecond=0)
        if abs(v - datetime.now(timezone.utc)) > timedelta(days=366):
            raise ValueError("the due time is more than a year away")
        return v


@router.put("/studies/{study_id}/priority")
def set_priority(
    study_id: str, body: PriorityIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Mark a study routine, urgent or STAT, with an optional due time."""
    study, loc = load_study(db, request, p, study_id)
    level = "" if body.level == "routine" else body.level
    before = {"level": study.priority or "routine", "due_at": aware(study.due_at).isoformat() if study.due_at else None}
    # The assigned reader hears about a study that becomes STAT.
    if level == "stat" and study.priority != "stat" and study.assigned_sub:
        notify(db, [study.assigned_sub], "stat", study.id, actor_sub=p.sub, actor_name=p.display)
    study.priority, study.due_at = level, body.due_at
    study.priority_by_name, study.priority_at = p.display, datetime.now(timezone.utc)
    db.commit()
    audit.record(p.sub, "study.priority", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"before": before, "after": {"level": body.level, "due_at": body.due_at.isoformat() if body.due_at else None}})
    return study_summary(study, loc)


def eligible_readers(db: Session, loc: Location) -> list[KnownUser]:
    """People who have signed in as a reader (user or admin role) and can see the location."""
    settings = get_settings()
    out = []
    for u in db.scalars(select(KnownUser).order_by(KnownUser.name)):
        groups = list(u.groups or [])
        if loc.groups.intersection(groups) and roles_for(groups, settings) & {ROLE_USER, ROLE_ADMIN}:
            out.append(u)
    return out


def _is_trainee(u: KnownUser) -> bool:
    return ROLE_TRAINEE in roles_for(list(u.groups or []), get_settings())


def eligible_cosigners(db: Session, loc: Location) -> list[KnownUser]:
    """Readers who can see the location and may sign a report (not trainees)."""
    return [u for u in eligible_readers(db, loc) if not _is_trainee(u)]


@router.get("/studies/{study_id}/readers")
def list_readers(
    study_id: str, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Who the study can be assigned to: readers who can see its location (as of their last sign-in)."""
    study, loc = load_study(db, request, p, study_id)
    return {"items": [{"id": u.sub, "name": u.name, "me": u.sub == p.sub, "trainee": _is_trainee(u)}
                      for u in eligible_readers(db, loc)]}


class AssignIn(BaseModel):
    reader: str | None = Field(None, max_length=200)  # a reader's id, or null to unassign


@router.put("/studies/{study_id}/assign")
def assign_study(
    study_id: str, body: AssignIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    """Assign the study to a reader who can see it, or unassign it."""
    study, loc = load_study(db, request, p, study_id)
    before = study.assigned_name or None
    if body.reader:
        target = next((u for u in eligible_readers(db, loc) if u.sub == body.reader), None)
        if target is None:
            raise HTTPException(422, "that reader cannot see this study")
        if target.sub != study.assigned_sub:
            notify(db, [target.sub], "assigned", study.id, actor_sub=p.sub, actor_name=p.display)
        study.assigned_sub, study.assigned_name = target.sub, target.name
        study.assigned_by_name, study.assigned_at = p.display, datetime.now(timezone.utc)
    else:
        study.assigned_sub, study.assigned_name, study.assigned_by_name, study.assigned_at = "", "", "", None
    db.commit()
    audit.record(p.sub, "study.assign", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"before": before, "after": study.assigned_name or None})
    return study_summary(study, loc)


@router.get("/studies/{study_id}")
def get_study(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    n = rec.sample_count()
    audit.record(p.sub, "study.open", actor_name=p.display, study_id=study.id, ip=p.ip)
    pt = rec.patient
    return {
        **study_summary(study, loc),
        "duration_seconds": n / rec.sampling_rate,
        "total_samples": n,
        "format": rec.format_id,
        "patient": {"name": study.patient_name, "id": pt.id, "sex": pt.sex, "birth_date": pt.birth_date},
        "channels": [lbl for lbl, _ in rec.channels],
        # Recorded at another rate than the EEG and shown under it, in their own unit.
        "extra_signals": [{"label": e.label, "unit": e.unit, "rate": e.rate} for e in rec.extra],
        "artifact_reduction": {
            "available": artifact.available(rec), "ecg": artifact.ecg_column(rec) is not None,
            "min_channels": artifact.MIN_CHANNELS,
        },
        "montages": [{"id": k, "name": MONTAGES[k], "custom": False} for k in available_montages(rec)] + [
            {"id": m["id"], "name": m["name"], "custom": True, "shared": m["shared"], "editable": m["editable"]}
            for m in (montage_out(cm, p) for cm in visible_montages(db, p))
            # Offer a saved montage only if some of its EEG derivations exist in this recording.
            if build_custom_montage(rec, m["derivations"], include_other=False)
        ],
        # Channels by the names the montage editor uses (e.g. "FP1", "T3", "ECG").
        "electrodes": [{"name": normalize_label(lbl), "label": display_label(lbl), "eeg": is_eeg(lbl)} for lbl, _ in rec.channels],
        "sample_times": [[s, t] for s, t in rec.sample_times[:10000]],
        "writeback_enabled": writeback_enabled(loc, study),
        "categories": current_categories(db),
        "can_annotate": bool(p.roles & {ROLE_USER, ROLE_ADMIN}),
        "needs_attending": needs_attending(db, p),
        "export_max_seconds": get_settings().max_export_seconds,
    }


@router.get("/studies/{study_id}/data")
def get_data(
    study_id: str,
    request: Request,
    start: float = Query(0.0, ge=0, le=MAX_SECONDS),
    duration: float = Query(10.0, gt=0),
    montage: str = Query("referential", max_length=48),
    lff: float | None = Query(None, gt=0, le=100),
    hff: float | None = Query(None, gt=0, le=1000),
    notch: int | None = Query(None),
    max_points: int = Query(4000, ge=16),
    ar: bool = False,
    p: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
):
    s = get_settings()
    if notch not in (None, 50, 60):
        raise HTTPException(422, "notch must be 50 or 60")
    if duration > s.max_window_seconds:
        raise HTTPException(422, f"duration must be <= {s.max_window_seconds}")
    max_points = min(max_points, s.max_points_per_channel)
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    # Bound work per request regardless of what the file header claims.
    cost = duration * rec.values_per_second
    if cost > 50_000_000:
        raise HTTPException(422, "requested window too large for this recording; use a shorter timebase")
    derivations = _resolve_montage(db, p, rec, montage)
    if ar:  # reads whole blocks around the window
        cost += 2 * BLOCK_SECONDS * rec.values_per_second
    try:
        with _heavy(cost):
            w = render_window(rec, start, duration, derivations, lff, hff, notch, max_points, ar)
            extra = render_extra(rec, start, duration, max_points) if rec.extra else []
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    for e in extra:
        e["data"] = base64.b64encode(e["data"].tobytes()).decode()
    audit.record(p.sub, "study.view_data", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    return JSONResponse({
        "extra": extra,  # signals at another rate (SpO2, respiration...), each in its own unit
        # Artifact reduction, when asked for: whether it could be applied, and the kinds removed in this window.
        "ar": {"applied": w.ar is not None, "kinds": w.ar or []} if ar else None,
        "labels": w.labels,
        "start_sample": w.first_sample,
        "n_samples": w.n_samples,
        "sampling_rate": rec.sampling_rate,
        "total_samples": w.total_samples,
        "decimated": w.decimated,
        "points": int(w.data.shape[1]),
        "encoding": "float32-le-base64",
        "data": base64.b64encode(w.data.astype("<f4").tobytes()).decode(),
    })


def _resolve_montage(db: Session, p: Principal, rec: Recording, montage: str):
    if montage in MONTAGES:
        return montage
    m = find_montage(db, p, montage)
    if m is None:
        raise HTTPException(422, "unknown montage")
    return build_custom_montage(rec, m.derivations, m.include_other)


@router.get("/studies/{study_id}/spectrum")
def get_spectrum(
    study_id: str,
    request: Request,
    start: float = Query(..., ge=0, le=MAX_SECONDS),
    duration: float = Query(..., ge=1, le=MAX_SPECTRUM_SECONDS),
    montage: str = Query("double_banana", max_length=80),
    notch: float | None = Query(None, gt=0, le=1000),
    p: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
):
    """Power spectrum of each channel over a stretch of the recording."""
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    derivations = _resolve_montage(db, p, rec, montage)
    try:
        with _heavy(duration * rec.values_per_second):
            out = spectrum(rec, start, duration, derivations, notch)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    audit.record(p.sub, "study.analysis", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    return out


@router.get("/studies/{study_id}/map")
def get_map(
    study_id: str,
    request: Request,
    mode: Literal["voltage", "power"] = "voltage",
    t: float = Query(0.0, ge=0, le=MAX_SECONDS),
    start: float = Query(0.0, ge=0, le=MAX_SECONDS),
    duration: float = Query(10.0, ge=1, le=MAX_SPECTRUM_SECONDS),
    band: str = Query("alpha", pattern="^(" + "|".join(MAP_BANDS) + ")$"),
    lff: float | None = Query(None, gt=0, le=100),
    hff: float | None = Query(None, gt=0, le=1000),
    notch: float | None = Query(None, gt=0, le=1000),
    p: Principal = Depends(current_principal),
    db: Session = Depends(get_db),
):
    """Values per scalp electrode (common average reference) for a topographic map."""
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    try:
        with _heavy(duration * rec.values_per_second if mode == "power" else 0):
            out = scalp_map(rec, mode, t, start, duration, band, lff, hff, notch)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    audit.record(p.sub, "study.analysis", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    return out


@router.get("/studies/{study_id}/montages/{montage_id}")
def montage_derivations(study_id: str, montage_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """A montage's derivations by channel name, as a starting point in the montage editor."""
    study, loc = load_study(db, request, p, study_id)
    if montage_id in MONTAGES:
        rec = _open_files(study, loc)
        try:
            derivs = build_montage(rec, montage_id)
        except ValueError:
            raise HTTPException(422, "unknown montage") from None
        # Non-EEG channels are added by "include other channels", not listed.
        return {"derivations": [d for d in montage_as_names(rec, derivs) if is_eeg(d["plus"])], "include_other": True}
    m = find_montage(db, p, montage_id)
    if m is None:
        raise HTTPException(404, "montage not found")
    return {"derivations": m.derivations, "include_other": m.include_other}


def _live_annotations(db: Session, study_id: str) -> list[Annotation]:
    return list(db.scalars(
        select(Annotation).where(Annotation.study_id == study_id, Annotation.deleted.is_(False)).order_by(Annotation.onset)
    ))


@router.get("/studies/{study_id}/export.edf")
def export_segment(
    study_id: str,
    request: Request,
    start: float = Query(0.0, ge=0, le=MAX_SECONDS),
    duration: float = Query(..., gt=0),
    anonymize: bool = True,
    comments: bool = True,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)),
    db: Session = Depends(get_db),
):
    """A segment as EDF+, as recorded (no montage or filters), for teaching or sharing.

    Anonymized by default. Comment text is exported as written, so it is
    optional: free text can identify a patient.
    """
    if duration > get_settings().max_export_seconds:
        raise HTTPException(422, f"export at most {get_settings().max_export_seconds:g} seconds at a time")
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    notes = [ExportComment(a.onset, a.duration, display_text(a)) for a in _live_annotations(db, study.id)] if comments else []
    try:
        chunks, size = export_edf(rec, start, duration, notes, anonymize)
    except ValueError as exc:  # ExportError, or too much data at once
        raise HTTPException(422, str(exc)) from None
    audit.record(p.sub, "study.export", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"format": "edf", "start": start, "duration": duration, "anonymized": anonymize, "comments": comments})
    give_back(request, db)  # a long segment takes a while to send
    # The file name never contains the patient's name.
    name = f"openviewer-{study.id[:8]}-{int(start)}s.edf"
    return StreamingResponse(chunks, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{name}"',
        "Content-Length": str(size),
        "Cache-Control": "no-store",
    })


class SnapshotIn(BaseModel):
    action: Literal["download", "print"]
    identified: bool  # patient name and MRN drawn on the picture


@router.post("/studies/{study_id}/snapshot", status_code=204)
def record_snapshot(
    study_id: str, body: SnapshotIn, request: Request,
    p: Principal = Depends(current_principal), db: Session = Depends(get_db),
):
    """Snapshots are drawn in the browser; this records that one left the screen."""
    study, _ = load_study(db, request, p, study_id)
    audit.record(p.sub, "study.snapshot", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"action": body.action, "identified": body.identified})


@router.get("/studies/{study_id}/report")
def study_report(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Everything the printable study report shows, in one audited request."""
    study, loc = load_study(db, request, p, study_id)
    rec = _open_files(study, loc)
    pt = rec.patient
    audit.record(p.sub, "study.report", actor_name=p.display, study_id=study.id, ip=p.ip)
    return {
        **study_summary(study, loc),
        "duration_seconds": rec.sample_count() / rec.sampling_rate,
        "format": rec.format_id,
        "patient": {"name": study.patient_name, "id": pt.id, "sex": pt.sex, "birth_date": pt.birth_date},
        "channels": [display_label(lbl) for lbl, _ in rec.channels],
        "sample_times": [[s, t] for s, t in rec.sample_times[:10000]],
        "annotations": [annotation_out(a, p) for a in _live_annotations(db, study.id)],
        "interpretation": interpretation_out(db.get(InterpretationReport, study.id), addenda_for(db, study.id)),
        "daily": daily.notes_for(db, study.id, daily.plan(
            rec.test_date, rec.test_time, rec.sample_times, rec.sampling_rate,
            rec.sample_count() / rec.sampling_rate, get_settings().daily_report_hour)),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": p.display,
    }


_trend_cache: OrderedDict[tuple, bytes] = OrderedDict()
_trend_jobs: dict[tuple, Future] = {}
_trend_lock = threading.Lock()
# They take seconds of computing: one at a time, so that turning pages stays quick meanwhile.
_trend_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trends")


def _trends(key: tuple, rec: Recording) -> Future:
    """The trends as JSON. Everyone who asks for the same ones shares one computation."""
    def compute() -> bytes:
        try:
            out = json.dumps(compute_trends(rec), allow_nan=False, separators=(",", ":")).encode()
            with _trend_lock:
                _trend_cache[key] = out
                while len(_trend_cache) > 32:
                    _trend_cache.popitem(last=False)
            return out
        finally:
            with _trend_lock:
                _trend_jobs.pop(key, None)

    with _trend_lock:
        job = _trend_jobs.get(key)
        if job is None:
            if key in _trend_cache:
                _trend_cache.move_to_end(key)
                job = Future()
                job.set_result(_trend_cache[key])
            else:
                job = _trend_jobs[key] = _trend_worker.submit(compute)
        return job


@router.get("/studies/{study_id}/trends")
async def get_trends(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    def start() -> Future:
        study, loc = load_study(db, request, p, study_id)
        rec = _open_files(study, loc)
        audit.record(p.sub, "study.view_trends", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
        job = _trends((study.id, rec.sample_count(), study.primary_sha256), rec)
        give_back(request, db)
        return job

    job = await run_in_threadpool(start)
    # Waiting here takes no thread. Shielded: one reader leaving must not cancel it for the others.
    try:
        return Response(await asyncio.shield(asyncio.wrap_future(job)), media_type="application/json")
    except ValueError as exc:
        raise HTTPException(422, str(exc) if isinstance(exc, (TooMuchData, FormatError)) else "no trends for this recording") from None


@router.get("/studies/{study_id}/seizure-burden")
def seizure_burden(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """How much of the recording readers marked as seizure (times only, no text).

    Combines the report's seizure log, comments in a seizure category that
    have a length, and confirmed seizure candidates; overlaps count once.
    """
    study, _ = load_study(db, request, p, study_id)
    _viewed_comments(p, study)
    marks, sources = seizure_marks(db, study)
    return {**burden.summarize(marks, study.duration_seconds), "sources": sources}


def seizure_marks(db: Session, study: Study) -> tuple[list[tuple[float, float]], dict[str, int]]:
    """The stretches readers marked as seizure, and how many came from each source."""
    marks: list[tuple[float, float]] = []
    sources = {"log": 0, "comments": 0, "candidates": 0}
    rep = db.get(InterpretationReport, study.id)
    for z in ((rep.structured or {}).get("seizures") or []) if rep is not None else []:
        if z.get("end") is not None and z["end"] > z["start"]:
            marks.append((float(z["start"]), float(z["end"])))
            sources["log"] += 1
    for a in db.scalars(select(Annotation).where(
        Annotation.study_id == study.id, Annotation.deleted.is_(False), Annotation.duration > 0,
    )):
        if burden.is_seizure_category(a.category):
            marks.append((a.onset, a.onset + a.duration))
            sources["comments"] += 1
    for d in db.scalars(select(Detection).where(
        Detection.study_id == study.id, Detection.kind == "seizure", Detection.status == "confirmed", Detection.duration > 0,
    )):
        marks.append((d.onset, d.onset + d.duration))
        sources["candidates"] += 1
    return marks, sources


def _viewed_comments(p: Principal, study: Study) -> None:
    audit.record(p.sub, "annotation.view", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)


@router.get("/studies/{study_id}/protocol")
def study_protocol(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Activation procedures and sleep stages worked out from the study's comments."""
    study, _ = load_study(db, request, p, study_id)
    _viewed_comments(p, study)
    rows = db.execute(
        select(Annotation.onset, Annotation.duration, Annotation.category, Annotation.text)
        .where(Annotation.study_id == study.id, Annotation.deleted.is_(False))
        .order_by(Annotation.onset)
    ).all()
    out = protocol.summarize([(r.onset, r.duration, r.category, r.text) for r in rows], study.duration_seconds)
    return {**out, "categories": list(protocol.CATEGORIES), "stage_names": list(protocol.STAGES)}


# ------------------------------------------------------------------ annotations


def annotation_out(a: Annotation, p: Principal) -> dict:
    editable = a.origin == "app" and (a.created_by == p.sub or ROLE_ADMIN in p.roles) and bool(p.roles & {ROLE_USER, ROLE_ADMIN})
    return {
        "id": a.id,
        "origin": a.origin,
        "onset": a.onset,
        "duration": a.duration,
        "category": a.category,
        "text": a.text,
        "channels": list(a.channels or []),
        "author": "Study file" if a.origin == "file" else (a.author_name or "Unknown"),
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
        "writeback_state": a.writeback_state,
        "editable": editable,
    }


MAX_MARK_CHANNELS = 64
MAX_APP_COMMENTS = 5000  # per study, made here
ChannelLabel = Annotated[str, StringConstraints(max_length=40)]


class AnnotationIn(BaseModel):
    onset: float = Field(ge=0, le=10_000_000)
    duration: float = Field(0.0, ge=0, le=86_400)
    category: str = Field("", max_length=40)
    text: str = Field("", max_length=2000)
    channels: list[ChannelLabel] = Field(default_factory=list, max_length=MAX_MARK_CHANNELS)


class AnnotationPatch(BaseModel):
    expected_updated_at: str | None = Field(None, max_length=64)
    onset: float | None = Field(None, ge=0, le=10_000_000)
    duration: float | None = Field(None, ge=0, le=86_400)
    category: str | None = Field(None, max_length=40)
    text: str | None = Field(None, max_length=2000)
    channels: list[ChannelLabel] | None = Field(None, max_length=MAX_MARK_CHANNELS)  # None: unchanged; []: all channels


def _clean_channels(labels: list[str]) -> list[str] | None:
    """Channel labels as they go into the study file: one line each, no brackets or commas, no repeats."""
    out: list[str] = []
    for raw in labels:
        label = re.sub(r"[\[\],]", " ", sanitize_comment_text(raw, 40))
        label = " ".join(label.split())
        if label and label not in out:
            out.append(label)
    return out or None


def _check_category(db: Session, category: str | None, current: str = "") -> None:
    # A comment may keep a category that has since been removed from the list.
    # Activation and sleep marks use reserved categories that are always accepted.
    if category and category != current and category not in protocol.CATEGORIES and category not in current_categories(db):
        raise HTTPException(422, "unknown category")


def _bump_rev(db: Session, study_id: str) -> None:
    # Atomic increment: safe with many app instances writing at once.
    db.execute(update(Study).where(Study.id == study_id).values(annotations_rev=Study.annotations_rev + 1))
    db.commit()


def _check_version(a: Annotation, expected: str | None) -> None:
    """Optimistic concurrency: reject changes made against a stale copy."""
    if expected is None:
        return
    cur = a.updated_at
    if cur is not None and cur.tzinfo is None:
        cur = cur.replace(tzinfo=timezone.utc)
    try:
        exp = datetime.fromisoformat(expected)
    except ValueError:
        raise HTTPException(422, "invalid expected_updated_at") from None
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if cur is None or abs((cur - exp).total_seconds()) > 0.0005:
        raise HTTPException(409, "This comment was changed by someone else. Reload to see the latest version.")


PRESENCE_WINDOW = timedelta(seconds=30)


@router.get("/studies/{study_id}/live")
def live_state(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Lightweight poll: comment revision, recording length and who else is viewing."""
    study, _ = load_study(db, request, p, study_id)
    now = datetime.now(timezone.utc)
    row = db.get(StudyPresence, (study.id, p.sub))
    if row is None:
        db.add(StudyPresence(study_id=study.id, sub=p.sub, name=p.display, last_seen=now))
    else:
        row.last_seen = now
        row.name = p.display
    try:
        db.commit()
    except Exception:  # concurrent first heartbeat from two tabs
        db.rollback()
    viewers = db.scalars(
        select(StudyPresence).where(StudyPresence.study_id == study.id, StudyPresence.last_seen > now - PRESENCE_WINDOW)
    ).all()
    return JSONResponse({
        "annotations_rev": study.annotations_rev or 0,
        "duration_seconds": study.duration_seconds,
        "viewers": sorted({v.name for v in viewers if v.sub != p.sub}),
    })


def _writeback(db: Session, loc: Location, study: Study, *, shared: bool = True) -> str | None:
    if study.format != "lay-dat":
        # Formats such as EDF are not rewritten; comments live in the database
        # (and can be exported) so the original recording stays untouched.
        db.execute(
            update(Annotation)
            .where(Annotation.study_id == study.id, Annotation.origin == "app")
            .values(writeback_state="disabled")
        )
        db.commit()
        return None
    try:
        write_annotations(db, loc, study, shared=shared)
        return None
    except WritebackError:
        return ("Saved in OpenViewer, but not yet written to the study file. "
                "OpenViewer retries every few minutes; use Retry sync to try now.")


@router.get("/studies/{study_id}/annotations")
def list_annotations(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    _viewed_comments(p, study)
    rows = db.scalars(
        select(Annotation).where(Annotation.study_id == study.id, Annotation.deleted.is_(False)).order_by(Annotation.onset)
    ).all()
    # Everyone with the study open asks again whenever anyone comments: skip FastAPI's re-encoding of each.
    return JSONResponse({"items": [annotation_out(a, p) for a in rows]})


@router.post("/studies/{study_id}/annotations", status_code=201)
def create_annotation(
    study_id: str, body: AnnotationIn, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    study, loc = load_study(db, request, p, study_id)
    _check_category(db, body.category)
    s = get_settings()
    text = sanitize_comment_text(body.text, s.annotation_text_max)
    if not text and not body.category:
        raise HTTPException(422, "category or text is required")
    if (db.scalar(select(func.count()).where(
            Annotation.study_id == study.id, Annotation.origin == "app", Annotation.deleted.is_(False))) or 0) >= MAX_APP_COMMENTS:
        raise HTTPException(409, f"A study can have at most {MAX_APP_COMMENTS} comments.")
    a = Annotation(
        study_id=study.id, origin="app", onset=round(body.onset, 3), duration=round(body.duration, 3),
        category=body.category, text=text, channels=_clean_channels(body.channels),
        created_by=p.sub, author_name=p.display, updated_by=p.sub,
    )
    db.add(a)
    db.flush()
    if "@" in text:
        notify(db, mentioned(text, eligible_readers(db, loc)), "mention", study.id,
               actor_sub=p.sub, actor_name=p.display, annotation_id=a.id)
    db.commit()
    _bump_rev(db, study.id)
    audit.record(p.sub, "annotation.create", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"annotation_id": a.id})
    warning = _writeback(db, loc, study)
    db.refresh(a)
    return {"annotation": annotation_out(a, p), "warning": warning}


def _load_annotation(db: Session, request: Request, p: Principal, annotation_id: str) -> tuple[Annotation, Study, Location]:
    # Locked until the change is saved, so that two at once can't both pass the version check.
    a = db.get(Annotation, annotation_id, with_for_update=True) if len(annotation_id) <= 36 else None
    if a is None or a.deleted:
        raise HTTPException(404, "annotation not found")
    try:
        study, loc = load_study(db, request, p, a.study_id)
    except HTTPException:  # the same answer as for one that doesn't exist
        raise HTTPException(404, "annotation not found") from None
    if a.origin != "app":
        raise HTTPException(403, "comments from the study file are read-only")
    if a.created_by != p.sub and ROLE_ADMIN not in p.roles:
        raise HTTPException(403, "only the author or an admin can change this comment")
    return a, study, loc


@router.patch("/annotations/{annotation_id}")
def update_annotation(
    annotation_id: str, body: AnnotationPatch, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    a, study, loc = _load_annotation(db, request, p, annotation_id)
    _check_version(a, body.expected_updated_at)
    _check_category(db, body.category, a.category)
    before = {"onset": a.onset, "duration": a.duration, "category": a.category, "channels": len(a.channels or [])}
    if body.onset is not None:
        a.onset = round(body.onset, 3)
    if body.duration is not None:
        a.duration = round(body.duration, 3)
    if body.category is not None:
        a.category = body.category
    if body.channels is not None:
        a.channels = _clean_channels(body.channels)
    old_text = a.text
    if body.text is not None:
        a.text = sanitize_comment_text(body.text, get_settings().annotation_text_max)
    if not a.text and not a.category:
        raise HTTPException(422, "category or text is required")
    if "@" in a.text and a.text != old_text:
        readers = eligible_readers(db, loc)
        # Only people newly named in this edit.
        notify(db, mentioned(a.text, readers) - mentioned(old_text, readers), "mention", study.id,
               actor_sub=p.sub, actor_name=p.display, annotation_id=a.id)
    a.updated_by = p.sub
    a.updated_at = datetime.now(timezone.utc)
    a.writeback_state = "pending"
    db.commit()
    _bump_rev(db, study.id)
    audit.record(p.sub, "annotation.update", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"annotation_id": a.id, "before": before})
    warning = _writeback(db, loc, study)
    db.refresh(a)
    return {"annotation": annotation_out(a, p), "warning": warning}


@router.delete("/annotations/{annotation_id}")
def delete_annotation(
    annotation_id: str, request: Request, expected_updated_at: str | None = Query(None, max_length=64),
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    a, study, loc = _load_annotation(db, request, p, annotation_id)
    _check_version(a, expected_updated_at)
    a.deleted = True  # soft delete: history is kept for audit
    a.updated_by = p.sub
    a.updated_at = datetime.now(timezone.utc)
    a.writeback_state = "pending"
    db.commit()
    _bump_rev(db, study.id)
    audit.record(p.sub, "annotation.delete", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"annotation_id": a.id})
    return {"warning": _writeback(db, loc, study)}


@router.post("/studies/{study_id}/annotations/sync")
def retry_writeback(
    study_id: str, request: Request,
    p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db),
):
    study, loc = load_study(db, request, p, study_id)
    warning = _writeback(db, loc, study, shared=False)  # asked for: look at the file itself
    audit.record(p.sub, "annotation.sync", actor_name=p.display, study_id=study.id, ip=p.ip,
                 outcome="failure" if warning else "success")
    return {"warning": warning}
