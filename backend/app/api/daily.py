"""Daily reports: a reader's note on each day of a long recording.

The recording is cut into days on its own clock (see daily.py). Each day has
one note, a shared draft saved against a revision like the report's draft.
An attending signs a day's note, which locks it; the signer or an
administrator can reopen it until the final report is signed, after which the
daily notes are frozen. Note text is patient information: only its length is
audited.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, burden, daily
from ..auth import ROLE_ADMIN, ROLE_TRAINEE, ROLE_USER, Principal, aware, current_principal, require_roles
from ..config import get_settings
from ..db import get_db
from ..locations import Location
from ..models import Annotation, DailyReport, InterpretationReport, Study
from ..reporting import clean_text
from .studies import _open_files, load_study, seizure_marks

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)
MAX_NOTE_CHARS = 8000


def _plan(study: Study, loc: Location) -> list[dict]:
    rec = _open_files(study, loc)
    return daily.plan(rec.test_date, rec.test_time, rec.sample_times, rec.sampling_rate,
                      rec.sample_count() / rec.sampling_rate, get_settings().daily_report_hour)


def _note_out(r: DailyReport | None) -> dict | None:
    if r is None:
        return None
    integrity = None
    if r.status == "signed" and r.signed_at is not None:
        ok = daily.signed_hash(r.study_id, r.day, r.start_s, r.end_s, r.text, r.signed_by_sub, aware(r.signed_at)) == r.signed_hash
        integrity = "ok" if ok else "mismatch"
    return {
        "text": r.text, "status": r.status, "rev": r.rev,
        "updated_by": r.updated_by_name or None, "updated_at": aware(r.updated_at).isoformat() if r.updated_at else None,
        "signed_by": r.signed_by_name or None, "signed_by_me": False,
        "signed_at": aware(r.signed_at).isoformat() if r.signed_at else None,
        "integrity": integrity,
    }


def _out(db: Session, study: Study, loc: Location, p: Principal) -> dict:
    days = _plan(study, loc)
    notes = {r.day: r for r in db.scalars(select(DailyReport).where(DailyReport.study_id == study.id))}
    marks, _ = seizure_marks(db, study)
    merged = burden.merge(marks, study.duration_seconds or (days[-1]["end"] if days else 0))
    onsets = list(db.scalars(select(Annotation.onset).where(Annotation.study_id == study.id, Annotation.deleted.is_(False))))
    final = db.get(InterpretationReport, study.id)
    frozen = final is not None and final.status == "signed"
    reader = bool(p.roles & set(READERS))
    trainee = ROLE_TRAINEE in p.roles
    out = []
    for d in days:
        a, b = d["start"], d["end"]
        last = d["index"] == len(days) - 1
        note = _note_out(notes.get(d["index"]))
        r = notes.get(d["index"])
        if note is not None:
            note["signed_by_me"] = r.status == "signed" and r.signed_by_sub == p.sub
        out.append({
            **d,
            # A seizure belongs to the day it started in; its length is counted where it falls.
            "seizures": {
                "events": sum(1 for s, _ in merged if a <= s < b or (last and s == b)),
                "seconds": round(sum(max(0.0, min(e, b) - max(s, a)) for s, e in merged), 1),
            },
            "comments": sum(1 for t in onsets if a <= t < b or (last and t >= b)),
            "note": note,
            "can": {
                "write": reader and not frozen and (r is None or r.status == "draft"),
                "sign": reader and not trainee and not frozen and r is not None and r.status == "draft" and bool(r.text.strip()),
                "reopen": not frozen and r is not None and r.status == "signed" and (r.signed_by_sub == p.sub or ROLE_ADMIN in p.roles),
            },
        })
    return {"days": out, "boundary_hour": get_settings().daily_report_hour, "frozen": frozen, "can_edit": reader, "trainee": trainee}


@router.get("/studies/{study_id}/daily")
def get_daily(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, loc = load_study(db, request, p, study_id)
    out = _out(db, study, loc, p)
    if any(d["note"] for d in out["days"]):  # reading the notes is reading the report
        audit.record(p.sub, "daily.view", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    return out


def _day(study: Study, loc: Location, day: int) -> dict:
    d = next((x for x in _plan(study, loc) if x["index"] == day), None)
    if d is None:
        raise HTTPException(404, "This recording has no such day.")
    return d


def _frozen(db: Session, study: Study) -> None:
    final = db.get(InterpretationReport, study.id)
    if final is not None and final.status == "signed":
        raise HTTPException(409, "The final report is signed, so the daily notes can no longer change. Add an addendum to the report instead.")


def _find(db: Session, study: Study, day: int) -> DailyReport | None:
    return db.scalars(select(DailyReport).where(DailyReport.study_id == study.id, DailyReport.day == day)).first()


class NoteIn(BaseModel):
    text: str = Field(max_length=MAX_NOTE_CHARS * 2)
    base_rev: int | None = None  # the revision this edit started from; null to start the note

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v, MAX_NOTE_CHARS)


@router.put("/studies/{study_id}/daily/{day}")
def save_note(
    study_id: str, day: int, body: NoteIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Start a day's note, or save it on top of the revision the editor started from."""
    study, loc = load_study(db, request, p, study_id)
    d = _day(study, loc, day)
    _frozen(db, study)
    now = datetime.now(timezone.utc)
    r = _find(db, study, day)
    if r is None:
        if body.base_rev not in (None, 0):
            raise HTTPException(409, "This day's note was removed. Reload to start again.")
        r = DailyReport(study_id=study.id, day=day, text=body.text, rev=1)
        db.add(r)
    else:
        if r.status == "signed":
            raise HTTPException(409, f"{r.signed_by_name} signed this day's note. Reopen it to change it.")
        if body.base_rev != r.rev:
            raise HTTPException(409, f"{r.updated_by_name or 'Someone'} changed this day's note. Reload to see the latest version.")
        r.text, r.rev = body.text, r.rev + 1
    r.start_s, r.end_s = d["start"], d["end"]
    r.updated_by_name, r.updated_at = p.display, now
    db.commit()
    audit.record(p.sub, "daily.update", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"day": day, "rev": r.rev, "length": len(body.text)})
    return _out(db, study, loc, p)


class RevIn(BaseModel):
    rev: int


@router.post("/studies/{study_id}/daily/{day}/sign")
def sign_note(
    study_id: str, day: int, body: RevIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Sign and lock a day's note. Trainees cannot sign."""
    if ROLE_TRAINEE in p.roles:
        raise HTTPException(403, "A trainee's daily note is signed by an attending.")
    study, loc = load_study(db, request, p, study_id)
    d = _day(study, loc, day)
    _frozen(db, study)
    r = _find(db, study, day)
    if r is None or not r.text.strip():
        raise HTTPException(409, "Write the day's note before signing it.")
    if r.status != "draft" or r.rev != body.rev:
        raise HTTPException(409, "This day's note changed. Reload to see the latest version.")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    r.start_s, r.end_s = d["start"], d["end"]
    r.status, r.rev = "signed", r.rev + 1
    r.signed_by_sub, r.signed_by_name, r.signed_at = p.sub, p.display, now
    r.signed_hash = daily.signed_hash(study.id, day, r.start_s, r.end_s, r.text, p.sub, now)
    db.commit()
    audit.record(p.sub, "daily.sign", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"day": day, "rev": r.rev})
    return _out(db, study, loc, p)


@router.post("/studies/{study_id}/daily/{day}/reopen")
def reopen_note(
    study_id: str, day: int, body: RevIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Make a signed day's note a draft again: its signer or an administrator, until the final report is signed."""
    study, loc = load_study(db, request, p, study_id)
    _day(study, loc, day)
    _frozen(db, study)
    r = _find(db, study, day)
    if r is None or r.status != "signed" or r.rev != body.rev:
        raise HTTPException(409, "This day's note changed. Reload to see the latest version.")
    if r.signed_by_sub != p.sub and ROLE_ADMIN not in p.roles:
        raise HTTPException(403, f"Only {r.signed_by_name} or an administrator can reopen this note.")
    was = r.signed_by_name
    r.status, r.rev = "draft", r.rev + 1
    r.signed_by_sub, r.signed_by_name, r.signed_at, r.signed_hash = "", "", None, ""
    r.updated_by_name, r.updated_at = p.display, datetime.now(timezone.utc)
    db.commit()
    audit.record(p.sub, "daily.reopen", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"day": day, "rev": r.rev, "signed_by": was})
    return _out(db, study, loc, p)
