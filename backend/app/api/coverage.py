"""Review coverage: which stretches of a recording each reader has had on screen.

The review screen reports the pages it has shown; this keeps them per reader
and study, so a reader can see what is left and jump to it. It records what
was displayed, not that anyone looked at it, and it is never a substitute for
the review state or a signed report. Readers of the same study see each
other's share; the list only names people who opened the study.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, coverage
from ..auth import Principal, aware, current_principal
from ..db import get_db
from ..models import Study, StudyCoverage
from .studies import load_study

router = APIRouter(prefix="/api")

MAX_SPANS_PER_CALL = 500


def _out(db: Session, study: Study, p: Principal) -> dict:
    dur = study.duration_seconds
    rows = list(db.scalars(select(StudyCoverage).where(StudyCoverage.study_id == study.id)))
    mine = next((r for r in rows if r.sub == p.sub), None)
    spans = list(mine.spans) if mine else []
    everyone = coverage.merge([s for r in rows for s in r.spans], dur) if rows else []
    return {
        "duration": round(dur, 3),
        "mine": {"spans": spans, "seconds": coverage.seconds(spans), "fraction": coverage.fraction(spans, dur)},
        "everyone": {"spans": everyone, "fraction": coverage.fraction(everyone, dur)},
        "readers": sorted(
            ({"name": r.name, "me": r.sub == p.sub, "fraction": coverage.fraction(r.spans, dur),
              "at": aware(r.updated_at).isoformat() if r.updated_at else None}
             for r in rows if r.spans),
            key=lambda r: (-r["fraction"], (r["name"] or "").lower()),
        ),
    }


@router.get("/studies/{study_id}/coverage")
def get_coverage(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    return _out(db, study, p)


class CoverageIn(BaseModel):
    spans: list[tuple[float, float]] = Field(min_length=1, max_length=MAX_SPANS_PER_CALL)

    @field_validator("spans")
    @classmethod
    def _finite(cls, v: list[tuple[float, float]]) -> list[tuple[float, float]]:
        for a, b in v:
            if not (math.isfinite(a) and math.isfinite(b)) or b < a:
                raise ValueError("each span is [start, end] in seconds, with end after start")
        return v


@router.post("/studies/{study_id}/coverage")
def add_coverage(
    study_id: str, body: CoverageIn, request: Request,
    p: Principal = Depends(current_principal), db: Session = Depends(get_db),
):
    """Add the pages this reader's screen has shown. Anyone who can open the study may report their own."""
    study, _ = load_study(db, request, p, study_id)
    row = db.get(StudyCoverage, (study.id, p.sub))
    if row is None:
        row = StudyCoverage(study_id=study.id, sub=p.sub, spans=[])
        db.add(row)
    row.spans = coverage.merge([*(row.spans or []), *body.spans], study.duration_seconds)
    row.seconds = coverage.seconds(row.spans)
    row.name, row.updated_at = p.display, datetime.now(timezone.utc)
    db.commit()
    return _out(db, study, p)


@router.delete("/studies/{study_id}/coverage")
def reset_coverage(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Forget what this reader has seen of the study, to read it again from the start."""
    study, _ = load_study(db, request, p, study_id)
    row = db.get(StudyCoverage, (study.id, p.sub))
    if row is not None:
        had = row.seconds
        db.delete(row)
        db.commit()
        audit.record(p.sub, "coverage.reset", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"seconds": had})
    return _out(db, study, p)
