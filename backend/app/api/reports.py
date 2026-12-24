"""Interpretation reports: shared draft, sign-off, addenda and admin templates.

A draft belongs to the study, not to one reader: anyone who can review the
study can work on it, and every save names the revision it was based on, so
two readers never silently overwrite each other. Signing locks the report and
marks the study reviewed; after that only addenda can be added. Report text is
patient information: it never goes into the audit log, only which sections
changed.

Trainees cannot sign. They send the draft for co-signature ("submitted"); an
attending (any reader who is not a trainee) then co-signs it, changes it first,
or returns it with a note. The trainee can recall it until then.
"""

from __future__ import annotations

import re

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import acns, audit, daily, report_pdf
from ..documents import content_disposition
from ..auth import ROLE_ADMIN, ROLE_TRAINEE, ROLE_USER, Principal, current_principal, needs_attending, require_roles
from ..config import get_settings
from ..db import get_db
from ..layfile import sanitize_comment_text
from ..models import InterpretationReport, ReportAddendum, ReportTemplate, Study
from ..notify import notify, report_contributors, withdraw
from ..reporting import (
    MAX_ADDENDUM_CHARS, MAX_TEMPLATES, SECTION_KEYS, SECTIONS, addenda_for, clean_sections, clean_text,
    current_templates, interpretation_out, report_hash, search_text, signed_hash, template_out,
)
from .studies import _open_files, eligible_cosigners, load_study

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)


MAX_NOTE_CHARS = 1000
MAX_ADDENDA = 100
MAX_ATTESTATION_CHARS = 600


def _out(db: Session, study: Study, p: Principal) -> dict:
    r = db.get(InterpretationReport, study.id)
    reader = bool(p.roles & set(READERS))
    trainee = ROLE_TRAINEE in p.roles
    status = r.status if r is not None else None
    return {
        "report": interpretation_out(r, addenda_for(db, study.id)),
        "can_edit": reader,
        "can_add_addendum": reader and not needs_attending(db, p),
        "trainee": trainee,
        # What this person may do with the report as it is now.
        "can": {
            "write": reader and (status == "draft" or (status == "submitted" and not trainee)),
            "sign": reader and not trainee and (status == "draft" or (status == "submitted" and r.author_sub != p.sub)),
            "submit": reader and trainee and status == "draft",
            "recall": status == "submitted" and (r.author_sub == p.sub or ROLE_ADMIN in p.roles),
            "return": reader and not trainee and status == "submitted",
        },
        "attestation_default": get_settings().cosign_attestation if reader and not trainee else "",
    }


@router.get("/studies/{study_id}/interpretation")
def get_interpretation(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    audit.record(p.sub, "report.view", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    return _out(db, study, p)


class InterpretationIn(BaseModel):
    sections: dict[str, str] = Field(default_factory=dict)
    template: str = Field("", max_length=80)
    base_rev: int | None = None  # the revision this edit started from; null to start a new report
    structured: dict | None = None  # standardized findings and seizure log; null keeps what is saved

    @field_validator("sections")
    @classmethod
    def _clean(cls, v: dict[str, str]) -> dict[str, str]:
        return clean_sections(v)

    @field_validator("structured")
    @classmethod
    def _structured(cls, v: dict | None) -> dict | None:
        return None if v is None else acns.normalize(v)


def _conflict(r: InterpretationReport) -> HTTPException:
    if r.status == "signed":
        return HTTPException(409, f"The report was signed by {r.signed_by_name}. Changes now go in an addendum.")
    if r.status == "submitted":
        return HTTPException(409, "The report changed and is waiting for co-signature. Reload to see the latest version.")
    return HTTPException(409, f"{r.updated_by_name or 'Someone'} changed the report. Reload to see the latest version.")


@router.put("/studies/{study_id}/interpretation")
def save_interpretation(
    study_id: str, body: InterpretationIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Create the draft, or save it on top of the revision the editor started from."""
    study, _ = load_study(db, request, p, study_id)
    now = datetime.now(timezone.utc)
    template = sanitize_comment_text(body.template, 80)
    r = db.get(InterpretationReport, study.id)
    if r is None:
        if body.base_rev not in (None, 0):
            raise HTTPException(409, "The report was discarded. Reload to start again.")
        db.add(InterpretationReport(
            study_id=study.id, status="draft", template_name=template, sections=body.sections, rev=1,
            structured=body.structured or {}, search_text=search_text(body.sections, body.structured),
            created_by_name=p.display, created_at=now, updated_by_name=p.display, updated_at=now,
        ))
        study.report_state = "draft"
        try:
            db.commit()
        except IntegrityError:  # someone else started it at the same moment
            db.rollback()
            raise HTTPException(409, "Someone else started this report. Reload to see it.") from None
        changed = [k for k in SECTION_KEYS if body.sections.get(k)] + (["structured"] if body.structured else [])
        # Only a name from the list: anything else is free text, which must not enter the audit log.
        known = template if template in {t.name for t in current_templates(db)} else ("other" if template else None)
        audit.record(p.sub, "report.create", actor_name=p.display, study_id=study.id, ip=p.ip,
                     detail={"template": known, "sections": changed})
        return _out(db, study, p)

    if r.status == "submitted" and ROLE_TRAINEE in p.roles:
        raise HTTPException(409, "The report is waiting for co-signature. Recall it to change it.")
    if body.base_rev is None or r.status not in ("draft", "submitted") or r.rev != body.base_rev:
        raise _conflict(r)
    status = r.status  # an attending's changes to a submitted report leave it submitted
    before = dict(r.sections or {})
    before_structured = r.structured or {}
    extra = {} if body.structured is None else {"structured": body.structured}
    # Compare-and-set on the revision: safe with several app instances.
    res = db.execute(
        update(InterpretationReport)
        .where(InterpretationReport.study_id == study.id, InterpretationReport.rev == body.base_rev,
               InterpretationReport.status == status)
        .values(sections=body.sections, rev=body.base_rev + 1, updated_by_name=p.display, updated_at=now,
                template_name=template or r.template_name,
                search_text=search_text(body.sections, before_structured if body.structured is None else body.structured),
                **extra)
    )
    if res.rowcount != 1:
        db.rollback()
        db.refresh(r)
        raise _conflict(r)
    db.commit()
    changed = [k for k in SECTION_KEYS if before.get(k, "") != body.sections.get(k, "")]
    if body.structured is not None and body.structured != before_structured:
        changed.append("structured")
    # Autosave sends many small edits: one audit row per reader and study every few minutes.
    audit.record(p.sub, "report.update", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"sections": changed}, coalesce=True)
    db.expire_all()
    return _out(db, study, p)


@router.delete("/studies/{study_id}/interpretation")
def discard_interpretation(
    study_id: str, request: Request, base_rev: int = Query(...),
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Throw away a draft. Signed reports cannot be removed."""
    study, _ = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status == "submitted" and r.rev == base_rev:
        raise HTTPException(409, "The report is waiting for co-signature. Recall or return it before discarding it.")
    if r.status != "draft" or r.rev != base_rev:
        raise _conflict(r)
    res = db.execute(delete(InterpretationReport).where(
        InterpretationReport.study_id == study.id, InterpretationReport.rev == base_rev,
        InterpretationReport.status == "draft",
    ))
    if res.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "The report changed. Reload to see the latest version.")
    study.report_state = ""
    db.commit()
    audit.record(p.sub, "report.discard", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"rev": base_rev})
    return _out(db, study, p)


@router.get("/studies/{study_id}/interpretation/pdf")
def interpretation_pdf(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """The report as a PDF download. A draft is marked as not signed on every page."""
    study, loc = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    try:
        rec = _open_files(study, loc)
        clock = report_pdf.Clock(study.test_time, rec.sample_times, rec.sampling_rate)
        days = daily.plan(rec.test_date, rec.test_time, rec.sample_times, rec.sampling_rate,
                          rec.sample_count() / rec.sampling_rate, get_settings().daily_report_hour)
    except HTTPException:  # files unavailable: times from the start time in the database
        clock = report_pdf.Clock(study.test_time, [], study.sampling_rate)
        days = None
    rep = interpretation_out(r, addenda_for(db, study.id))
    notes = daily.notes_for(db, study.id, days)
    data = report_pdf.build(study, loc.name, rep, clock, p.display, notes)
    audit.record(p.sub, "report.pdf", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"status": r.status, "rev": r.rev, "size": len(data), "daily_notes": len(notes)})
    date = re.sub(r"[^0-9A-Za-z-]+", "-", study.test_date).strip("-")
    name = f"EEG report {date}{' DRAFT' if r.status != 'signed' else ''}.pdf".replace("  ", " ")
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": content_disposition(name),
        "X-Content-Type-Options": "nosniff",
    })


class SignIn(BaseModel):
    rev: int
    attestation: str = Field("", max_length=MAX_ATTESTATION_CHARS * 2)  # co-signature only

    @field_validator("attestation")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v, MAX_ATTESTATION_CHARS).strip()


def _has_impression(r: InterpretationReport) -> bool:
    return bool((r.sections or {}).get("impression", "").strip())


@router.post("/studies/{study_id}/interpretation/sign")
def sign_interpretation(
    study_id: str, body: SignIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Sign the revision the reader saw. Locks the report and marks the study reviewed.

    Signing a report a trainee submitted is a co-signature: the trainee stays
    on the report as its author, with the attending's statement.
    """
    study, _ = load_study(db, request, p, study_id)
    if ROLE_TRAINEE in p.roles:
        raise HTTPException(403, "Trainees send the report for co-signature instead of signing it.")
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status not in ("draft", "submitted") or r.rev != body.rev:
        raise _conflict(r)
    cosign = r.status == "submitted"
    if cosign and r.author_sub == p.sub:
        raise HTTPException(403, "You can't co-sign your own report.")
    if not _has_impression(r):
        raise HTTPException(422, "Write an impression before signing.")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if cosign:
        digest = report_hash(r, p.sub, now, body.attestation)
        extra = {"attestation": body.attestation}
    else:
        # Signed as the reader's own report: nothing is left of an earlier submission.
        digest = signed_hash(study.id, r.sections or {}, p.sub, now, r.structured)
        extra = {"author_sub": "", "author_name": "", "submitted_at": None, "attestation": ""}
    author_sub, author_name = (r.author_sub, r.author_name) if cosign else ("", "")
    res = db.execute(
        update(InterpretationReport)
        .where(InterpretationReport.study_id == study.id, InterpretationReport.rev == body.rev,
               InterpretationReport.status == r.status)
        .values(status="signed", signed_by_sub=p.sub, signed_by_name=p.display, signed_at=now,
                signed_hash=digest, rev=body.rev + 1, reviewer_sub="", reviewer_name="",
                returned_by_name="", returned_at=None, return_note="", **extra)
    )
    if res.rowcount != 1:
        db.rollback()
        db.refresh(r)
        raise _conflict(r)
    review_before = study.review_state
    # Tell the assigned reader and everyone who wrote the report (the trainee included).
    notify(db, report_contributors(db, study.id) | {study.assigned_sub, author_sub}, "signed", study.id,
           actor_sub=p.sub, actor_name=p.display)
    withdraw(db, ("cosign", "returned"), study.id)
    study.report_state = "signed"
    study.review_state, study.review_by_sub, study.review_by_name, study.review_at = "reviewed", p.sub, p.display, now
    db.commit()
    audit.record(p.sub, "report.sign", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"rev": body.rev, "sha256": digest, **({"cosign": True, "author": author_name} if cosign else {})})
    if review_before != "reviewed":
        audit.record(p.sub, "study.review", actor_name=p.display, study_id=study.id, ip=p.ip,
                     detail={"before": review_before, "after": "reviewed", "by": "report.sign"})
    db.expire_all()
    return _out(db, study, p)


# ---------------------------------------------------------------- co-signature


def _move(db: Session, r: InterpretationReport, rev: int, **values) -> None:
    """Change the report's state on top of the revision the person saw (compare-and-set)."""
    res = db.execute(
        update(InterpretationReport)
        .where(InterpretationReport.study_id == r.study_id, InterpretationReport.rev == rev,
               InterpretationReport.status == r.status)
        .values(rev=rev + 1, **values)
    )
    if res.rowcount != 1:
        db.rollback()
        db.refresh(r)
        raise _conflict(r)


class SubmitIn(BaseModel):
    rev: int
    reviewer: str | None = Field(None, max_length=200)  # the attending to ask, or null for any attending


@router.post("/studies/{study_id}/interpretation/submit")
def submit_interpretation(
    study_id: str, body: SubmitIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """A trainee sends the draft for co-signature. It stays readable; the trainee can recall it."""
    study, loc = load_study(db, request, p, study_id)
    if ROLE_TRAINEE not in p.roles:
        raise HTTPException(403, "Only trainees send a report for co-signature. You can sign it yourself.")
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status != "draft" or r.rev != body.rev:
        raise _conflict(r)
    if not _has_impression(r):
        raise HTTPException(422, "Write an impression before sending the report for co-signature.")
    attendings = {u.sub: u for u in eligible_cosigners(db, loc)}
    reviewer = None
    if body.reviewer:
        reviewer = attendings.get(body.reviewer)
        if reviewer is None or reviewer.sub == p.sub:
            raise HTTPException(422, "That person can't co-sign this study.")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _move(db, r, body.rev, status="submitted", author_sub=p.sub, author_name=p.display, submitted_at=now,
          reviewer_sub=reviewer.sub if reviewer else "", reviewer_name=reviewer.name if reviewer else "",
          returned_by_name="", returned_at=None, return_note="")
    # Tell the attending who was asked; with nobody named, the assigned reader if they can co-sign.
    target = reviewer.sub if reviewer else (study.assigned_sub if study.assigned_sub in attendings else "")
    withdraw(db, ("returned",), study.id)
    notify(db, [target], "cosign", study.id, actor_sub=p.sub, actor_name=p.display)
    study.report_state = "submitted"
    db.commit()
    audit.record(p.sub, "report.submit", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"rev": body.rev, "reviewer": reviewer.name if reviewer else None})
    db.expire_all()
    return _out(db, study, p)


class RevIn(BaseModel):
    rev: int


@router.post("/studies/{study_id}/interpretation/recall")
def recall_interpretation(
    study_id: str, body: RevIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """The trainee takes a submitted report back to keep working on it."""
    study, _ = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status != "submitted" or r.rev != body.rev:
        raise _conflict(r)
    if r.author_sub != p.sub and ROLE_ADMIN not in p.roles:
        raise HTTPException(403, "Only the person who sent the report, or an administrator, can recall it.")
    _move(db, r, body.rev, status="draft", author_sub="", author_name="", submitted_at=None,
          reviewer_sub="", reviewer_name="")
    withdraw(db, ("cosign",), study.id)
    study.report_state = "draft"
    db.commit()
    audit.record(p.sub, "report.recall", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"rev": body.rev})
    db.expire_all()
    return _out(db, study, p)


class ReturnIn(BaseModel):
    rev: int
    note: str = Field("", max_length=MAX_NOTE_CHARS * 2)

    @field_validator("note")
    @classmethod
    def _clean(cls, v: str) -> str:
        return clean_text(v, MAX_NOTE_CHARS).strip()


@router.post("/studies/{study_id}/interpretation/return")
def return_interpretation(
    study_id: str, body: ReturnIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """An attending sends a submitted report back to the trainee, with a note on what to change."""
    study, _ = load_study(db, request, p, study_id)
    if ROLE_TRAINEE in p.roles:
        raise HTTPException(403, "Only an attending can return a report.")
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status != "submitted" or r.rev != body.rev:
        raise _conflict(r)
    author = r.author_sub
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _move(db, r, body.rev, status="draft", reviewer_sub="", reviewer_name="",
          returned_by_name=p.display, returned_at=now, return_note=body.note)
    withdraw(db, ("cosign",), study.id)
    notify(db, [author], "returned", study.id, actor_sub=p.sub, actor_name=p.display)
    study.report_state = "draft"
    db.commit()
    # The note can describe the patient: only its length is audited.
    audit.record(p.sub, "report.return", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"rev": body.rev, "note_length": len(body.note)})
    db.expire_all()
    return _out(db, study, p)


class AddendumIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_ADDENDUM_CHARS * 2)

    @field_validator("text")
    @classmethod
    def _clean(cls, v: str) -> str:
        t = clean_text(v, MAX_ADDENDUM_CHARS).strip()
        if not t:
            raise ValueError("the addendum is empty")
        return t


@router.post("/studies/{study_id}/interpretation/addenda", status_code=201)
def add_addendum(
    study_id: str, body: AddendumIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Add to a signed report. An administrator can leave this to attendings, as an addendum has no co-signature."""
    if needs_attending(db, p):
        raise HTTPException(403, "An addendum is added by an attending.")
    study, _ = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None or r.status != "signed":
        raise HTTPException(409, "Addenda can only be added to a signed report.")
    if (db.scalar(select(func.count()).where(ReportAddendum.study_id == study.id)) or 0) >= MAX_ADDENDA:
        raise HTTPException(409, f"A report can have at most {MAX_ADDENDA} addenda.")
    a = ReportAddendum(study_id=study.id, text=body.text, author_sub=p.sub, author_name=p.display)
    db.add(a)
    db.commit()
    audit.record(p.sub, "report.addendum", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"addendum_id": a.id, "length": len(body.text)})
    return _out(db, study, p)


# ---------------------------------------------------------------- templates


@router.get("/report-templates")
def list_templates(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return {
        "sections": [{"key": k, "label": label} for k, label in SECTIONS],
        "items": [template_out(t) for t in current_templates(db)],
        "acns": acns.vocab_out(),
    }


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    sections: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        n = sanitize_comment_text(v, 80)
        if not n:
            raise ValueError("a template needs a name")
        return n

    @field_validator("sections")
    @classmethod
    def _sections(cls, v: dict[str, str]) -> dict[str, str]:
        return clean_sections(v)


class TemplatesIn(BaseModel):
    items: list[TemplateIn] = Field(max_length=MAX_TEMPLATES)

    @field_validator("items")
    @classmethod
    def _unique(cls, v: list[TemplateIn]) -> list[TemplateIn]:
        seen: set[str] = set()
        for t in v:
            if t.name.lower() in seen:
                raise ValueError(f"duplicate template: {t.name}")
            seen.add(t.name.lower())
        return v


@router.put("/admin/report-templates")
def replace_templates(body: TemplatesIn, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Replace the template list. Reports already started keep their text."""
    before = [t.name for t in current_templates(db)]
    db.execute(delete(ReportTemplate))
    db.add_all(ReportTemplate(name=t.name, position=i, sections=t.sections) for i, t in enumerate(body.items))
    db.commit()
    after = [t.name for t in body.items]
    audit.record(p.sub, "admin.report_templates_update", actor_name=p.display, ip=p.ip,
                 detail={"before": before, "after": after})
    return list_templates(p, db)
