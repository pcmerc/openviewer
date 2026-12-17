"""Interpretation reports: shared draft, sign-off, addenda and admin templates.

A draft belongs to the study, not to one reader: anyone who can review the
study can work on it, and every save names the revision it was based on, so
two readers never silently overwrite each other. Signing locks the report and
marks the study reviewed; after that only addenda can be added. Report text is
patient information: it never goes into the audit log, only which sections
changed.
"""

from __future__ import annotations

import re

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import acns, audit, report_pdf
from ..documents import content_disposition
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, current_principal, require_roles
from ..db import get_db
from ..layfile import sanitize_comment_text
from ..models import InterpretationReport, ReportAddendum, ReportTemplate, Study
from ..notify import notify, report_contributors
from ..reporting import (
    MAX_ADDENDUM_CHARS, MAX_TEMPLATES, SECTION_KEYS, SECTIONS, addenda_for, clean_sections, clean_text,
    current_templates, interpretation_out, signed_hash, template_out,
)
from .studies import _open_files, load_study

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)


def _out(db: Session, study: Study, p: Principal) -> dict:
    r = db.get(InterpretationReport, study.id)
    return {
        "report": interpretation_out(r, addenda_for(db, study.id)),
        "can_edit": bool(p.roles & set(READERS)),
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
            structured=body.structured or {},
            created_by_name=p.display, created_at=now, updated_by_name=p.display, updated_at=now,
        ))
        study.report_state = "draft"
        try:
            db.commit()
        except IntegrityError:  # someone else started it at the same moment
            db.rollback()
            raise HTTPException(409, "Someone else started this report. Reload to see it.") from None
        changed = [k for k in SECTION_KEYS if body.sections.get(k)] + (["structured"] if body.structured else [])
        audit.record(p.sub, "report.create", actor_name=p.display, study_id=study.id, ip=p.ip,
                     detail={"template": template or None, "sections": changed})
        return _out(db, study, p)

    if body.base_rev is None or r.status != "draft" or r.rev != body.base_rev:
        raise _conflict(r)
    before = dict(r.sections or {})
    before_structured = r.structured or {}
    extra = {} if body.structured is None else {"structured": body.structured}
    # Compare-and-set on the revision: safe with several app instances.
    res = db.execute(
        update(InterpretationReport)
        .where(InterpretationReport.study_id == study.id, InterpretationReport.rev == body.base_rev,
               InterpretationReport.status == "draft")
        .values(sections=body.sections, rev=body.base_rev + 1, updated_by_name=p.display, updated_at=now,
                template_name=template or r.template_name, **extra)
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
    except HTTPException:  # files unavailable: times from the start time in the database
        clock = report_pdf.Clock(study.test_time, [], study.sampling_rate)
    rep = interpretation_out(r, addenda_for(db, study.id))
    data = report_pdf.build(study, loc.name, rep, clock, p.display)
    audit.record(p.sub, "report.pdf", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"status": r.status, "rev": r.rev, "size": len(data)})
    date = re.sub(r"[^0-9A-Za-z-]+", "-", study.test_date).strip("-")
    name = f"EEG report {date}{' DRAFT' if r.status != 'signed' else ''}.pdf".replace("  ", " ")
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": content_disposition(name),
        "X-Content-Type-Options": "nosniff",
    })


class SignIn(BaseModel):
    rev: int


@router.post("/studies/{study_id}/interpretation/sign")
def sign_interpretation(
    study_id: str, body: SignIn, request: Request,
    p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db),
):
    """Sign the revision the reader saw. Locks the report and marks the study reviewed."""
    study, _ = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None:
        raise HTTPException(404, "no report")
    if r.status != "draft" or r.rev != body.rev:
        raise _conflict(r)
    if not (r.sections or {}).get("impression", "").strip():
        raise HTTPException(422, "Write an impression before signing.")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    digest = signed_hash(study.id, r.sections or {}, p.sub, now, r.structured)
    res = db.execute(
        update(InterpretationReport)
        .where(InterpretationReport.study_id == study.id, InterpretationReport.rev == body.rev,
               InterpretationReport.status == "draft")
        .values(status="signed", signed_by_sub=p.sub, signed_by_name=p.display, signed_at=now,
                signed_hash=digest, rev=body.rev + 1)
    )
    if res.rowcount != 1:
        db.rollback()
        db.refresh(r)
        raise _conflict(r)
    review_before = study.review_state
    # Tell the assigned reader and everyone who wrote the report.
    notify(db, report_contributors(db, study.id) | {study.assigned_sub}, "signed", study.id,
           actor_sub=p.sub, actor_name=p.display)
    study.report_state = "signed"
    study.review_state, study.review_by_sub, study.review_by_name, study.review_at = "reviewed", p.sub, p.display, now
    db.commit()
    audit.record(p.sub, "report.sign", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"rev": body.rev, "sha256": digest})
    if review_before != "reviewed":
        audit.record(p.sub, "study.review", actor_name=p.display, study_id=study.id, ip=p.ip,
                     detail={"before": review_before, "after": "reviewed", "by": "report.sign"})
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
    study, _ = load_study(db, request, p, study_id)
    r = db.get(InterpretationReport, study.id)
    if r is None or r.status != "signed":
        raise HTTPException(409, "Addenda can only be added to a signed report.")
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
