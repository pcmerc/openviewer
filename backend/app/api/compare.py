"""Earlier EEGs of the same patient, beside the study being read.

A prior is another study with the same medical record number that was
recorded earlier, in a location the person can access. In another location
the patient's name must match too, because two sites can use the same
number for different people. Each report read here is audited like any other.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import acns, audit, compare
from ..auth import Principal, aware, current_principal
from ..db import get_db
from ..models import InterpretationReport, Study
from ..reporting import SECTION_KEYS, addenda_for, stamp, structured_text
from .studies import _locations, _recorded_key, load_study, study_summary

router = APIRouter(prefix="/api")

MAX_PRIORS = 20


def same_patient(study: Study, other: Study) -> bool:
    if not study.patient_id or other.patient_id != study.patient_id or other.id == study.id:
        return False
    name = compare.name_key(study.patient_name)
    return other.location_id == study.location_id or bool(name) and compare.name_key(other.patient_name) == name


def _gap_days(study: Study, prior: Study) -> int:
    return max(0, (_recorded_key(study) - _recorded_key(prior)).days)


@router.get("/studies/{study_id}/priors")
def list_priors(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Earlier studies of this patient, most recent first (no report text)."""
    study, _ = load_study(db, request, p, study_id)
    if not study.patient_id:
        return {"items": [], "reason": "no_mrn"}
    audit.record(p.sub, "study.priors", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    allowed = {k: v for k, v in _locations(request).items() if p.can_access(v)}
    rows = db.scalars(select(Study).where(
        Study.patient_id == study.patient_id, Study.id != study.id,
        Study.location_id.in_(list(allowed)), Study.status != "missing",
    ))
    when = _recorded_key(study)
    earlier = sorted((s for s in rows if same_patient(study, s) and _recorded_key(s) < when), key=_recorded_key, reverse=True)[:MAX_PRIORS]
    reports = {
        r.study_id: r for r in db.scalars(select(InterpretationReport).where(InterpretationReport.study_id.in_([s.id for s in earlier])))
    } if earlier else {}
    items = []
    for s in earlier:
        r = reports.get(s.id)
        signed = r is not None and r.status == "signed"
        items.append({
            **study_summary(s, allowed[s.location_id]),
            "days_before": _gap_days(study, s),
            "name_differs": compare.name_key(s.patient_name) != compare.name_key(study.patient_name),
            "signed_by": (r.signed_by_name or None) if signed else None,
            "signed_at": stamp(r.signed_at) if signed and r.signed_at else None,
            "has_findings": bool(signed and not acns.is_empty(r.structured)),
        })
    return {"items": items, "reason": None}


@router.get("/studies/{study_id}/priors/{prior_id}")
def prior_report(
    study_id: str, prior_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db),
):
    """The signed report of one earlier study, and what changed in the standardized findings since."""
    study, _ = load_study(db, request, p, study_id)
    prior, ploc = load_study(db, request, p, prior_id)
    if not same_patient(study, prior):
        raise HTTPException(404, "study not found")
    r = db.get(InterpretationReport, prior.id)
    cur = db.get(InterpretationReport, study.id)
    report = None
    rows: list[dict] = []
    comparable = False
    if r is not None and r.status == "signed":
        report = {
            "sections": {k: (r.sections or {}).get(k, "") for k in SECTION_KEYS},
            "findings_text": structured_text(r.structured),
            "signed_by": r.signed_by_name or None,
            "signed_at": stamp(r.signed_at) if r.signed_at else None,
            "author": r.author_name or None,
            "addenda": [
                {"text": a.text, "author": a.author_name, "created_at": aware(a.created_at).isoformat() if a.created_at else None}
                for a in addenda_for(db, prior.id)
            ],
        }
        comparable = cur is not None and not acns.is_empty(r.structured) and not acns.is_empty(cur.structured)
        if comparable:
            rows = compare.changes(r.structured, cur.structured)
        audit.record(p.sub, "report.view", actor_name=p.display, study_id=prior.id, ip=p.ip, detail={"via": "comparison"}, coalesce=True)
    return {
        "study": {**study_summary(prior, ploc), "days_before": _gap_days(study, prior)},
        "report": report,
        "comparable": comparable,
        "changes": rows,
    }
