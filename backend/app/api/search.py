"""Search across studies: comments, report text, standardized findings, addenda and daily notes.

Only studies in locations the person can access are searched. The search text
can name a patient or a finding, so it travels in the request body (never in a
URL) and is never logged or audited: the audit row records how many words were
searched and how many studies matched.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import Principal, aware, current_principal
from ..db import get_db
from ..models import Annotation, DailyReport, InterpretationReport, ReportAddendum, Study
from ..reporting import SECTIONS, structured_text
from .studies import _locations, _recorded_key, study_summary

router = APIRouter(prefix="/api")

MAX_QUERY_CHARS = 200
MAX_TERMS = 8
MIN_TERM_CHARS = 2
HITS_PER_STUDY = 6
SNIPPET_CHARS = 180
_TERM_RE = re.compile(r'"([^"]*)"|(\S+)')
_SPACE_RE = re.compile(r"\s+")

Scope = Literal["comments", "reports"]


def parse_terms(q: str) -> list[str]:
    """Words and "quoted phrases", lower-cased, without repeats. Every one must match."""
    terms: list[str] = []
    for phrase, word in _TERM_RE.findall(q):
        t = _SPACE_RE.sub(" ", (phrase or word).strip().strip('"')).lower()
        if t and t not in terms:
            terms.append(t)
    return terms


class SearchIn(BaseModel):
    q: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    scope: list[Scope] = Field(default_factory=lambda: ["comments", "reports"], min_length=1, max_length=2)
    location: str = Field("", max_length=64)
    offset: int = Field(0, ge=0, le=100_000)
    limit: int = Field(20, ge=1, le=50)

    @field_validator("q")
    @classmethod
    def _terms(cls, v: str) -> str:
        terms = parse_terms(v)
        if not terms:
            raise ValueError("type something to search for")
        if len(terms) > MAX_TERMS:
            raise ValueError(f"search for at most {MAX_TERMS} words or phrases at a time")
        if any(len(t) < MIN_TERM_CHARS for t in terms):
            raise ValueError(f"each word needs at least {MIN_TERM_CHARS} characters")
        return v


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _all(col, terms: list[str]):
    """Every term appears in the (lower-cased) column."""
    return and_(*[col.like(_like(t), escape="\\") for t in terms])


def snippet(text: str, terms: list[str], width: int = SNIPPET_CHARS) -> str:
    """The text around the first place a term appears, cut at word boundaries."""
    flat = _SPACE_RE.sub(" ", text).strip()
    low = flat.lower()
    at = min((i for i in (low.find(t) for t in terms) if i >= 0), default=0)
    start = max(0, at - width // 3)
    if start:  # begin at a word, but never after the match
        sp = flat.find(" ", start, at)
        start = sp + 1 if sp >= 0 else start
    end = min(len(flat), start + width)
    if end < len(flat):
        cut = flat.rfind(" ", start + width // 2, end)
        end = cut if cut > 0 else end
    return ("… " if start else "") + flat[start:end].strip() + (" …" if end < len(flat) else "")


def _report_hits(r: InterpretationReport, terms: list[str]) -> list[dict]:
    """One hit for each part of the report that contains a searched word."""
    parts = [(label, (r.sections or {}).get(key, "")) for key, label in SECTIONS]
    parts.append(("Standardized findings", structured_text(r.structured)))
    out = []
    for label, text in parts:
        if text and any(t in text.lower() for t in terms):
            out.append({"kind": "report", "section": label, "text": snippet(text, terms),
                        "status": r.status, "by": r.signed_by_name or r.author_name or r.updated_by_name})
    return out


@router.post("/search")
def search(body: SearchIn, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Studies whose comments or report contain every searched word, newest recording first."""
    terms = parse_terms(body.q)
    allowed = {k: v for k, v in _locations(request).items() if p.can_access(v)}
    locs = {k: v for k, v in allowed.items() if k == body.location} if body.location else allowed
    out = {"terms": terms, "items": [], "total": 0,
           "locations": [{"id": l.id, "name": l.name} for l in allowed.values()]}
    if not locs:
        audit.record(p.sub, "search.run", actor_name=p.display, ip=p.ip,
                     detail={"terms": len(terms), "scope": sorted(body.scope), "studies": 0})
        return out
    in_scope = (Study.location_id.in_(list(locs)), Study.status == "ok")
    key_cols = (Study.id, Study.test_date, Study.test_time, Study.first_seen)
    comment_match = and_(Annotation.deleted.is_(False),
                         _all(func.lower(Annotation.category + " " + Annotation.text), terms))
    addendum_match = _all(func.lower(ReportAddendum.text), terms)
    report_match = _all(InterpretationReport.search_text, terms)
    daily_match = _all(func.lower(DailyReport.text), terms)

    # Pass 1: which studies match, and how often (ids and dates only).
    found: dict[str, dict] = {}

    def count(rows, what: str) -> None:
        for sid, date, time, seen, n in rows:
            f = found.setdefault(sid, {"key": SimpleNamespace(test_date=date, test_time=time, first_seen=seen),
                                       "comments": 0, "report": 0, "addenda": 0, "daily": 0})
            f[what] += n

    if "comments" in body.scope:
        count(db.execute(select(*key_cols, func.count()).join(Annotation, Annotation.study_id == Study.id)
                         .where(*in_scope, comment_match).group_by(*key_cols)).all(), "comments")
    if "reports" in body.scope:
        count(db.execute(select(*key_cols, func.count()).join(InterpretationReport, InterpretationReport.study_id == Study.id)
                         .where(*in_scope, report_match).group_by(*key_cols)).all(), "report")
        count(db.execute(select(*key_cols, func.count()).join(ReportAddendum, ReportAddendum.study_id == Study.id)
                         .where(*in_scope, addendum_match).group_by(*key_cols)).all(), "addenda")
        count(db.execute(select(*key_cols, func.count()).join(DailyReport, DailyReport.study_id == Study.id)
                         .where(*in_scope, daily_match).group_by(*key_cols)).all(), "daily")
    order = sorted(found, key=lambda sid: (_recorded_key(found[sid]["key"]), sid), reverse=True)
    page = order[body.offset: body.offset + body.limit]

    # Pass 2: the matching text, for the studies on this page only.
    studies = {s.id: s for s in db.scalars(select(Study).where(Study.id.in_(page)))} if page else {}
    for sid in page:
        s, f = studies.get(sid), found[sid]
        if s is None or s.location_id not in locs:
            continue
        hits: list[dict] = []
        total = f["comments"] + f["addenda"] + f["daily"]
        if f["report"]:
            r = db.get(InterpretationReport, sid)
            rh = _report_hits(r, terms) if r is not None else []
            total += len(rh)
            hits += rh
        if f["addenda"]:
            for a in db.scalars(select(ReportAddendum).where(ReportAddendum.study_id == sid, addendum_match)
                                .order_by(ReportAddendum.created_at).limit(HITS_PER_STUDY)):
                hits.append({"kind": "addendum", "text": snippet(a.text, terms), "by": a.author_name,
                             "at": aware(a.created_at).isoformat() if a.created_at else None})
        if f["daily"]:
            for d in db.scalars(select(DailyReport).where(DailyReport.study_id == sid, daily_match)
                                .order_by(DailyReport.day).limit(HITS_PER_STUDY)):
                hits.append({"kind": "daily", "day": d.day, "start": d.start_s, "text": snippet(d.text, terms),
                             "status": d.status, "by": d.signed_by_name or d.updated_by_name})
        if f["comments"]:
            for a in db.scalars(select(Annotation).where(Annotation.study_id == sid, comment_match)
                                .order_by(Annotation.onset).limit(HITS_PER_STUDY)):
                hits.append({"kind": "comment", "id": a.id, "onset": a.onset, "category": a.category,
                             "text": snippet(a.text, terms), "channels": list(a.channels or []),
                             "by": a.author_name, "origin": a.origin})
        out["items"].append({"study": study_summary(s, locs[s.location_id]), "hits": hits[:HITS_PER_STUDY], "count": total})
    out["total"] = len(order)
    # The words searched for can identify a patient: only the numbers are audited.
    audit.record(p.sub, "search.run", actor_name=p.display, ip=p.ip,
                 detail={"terms": len(terms), "scope": sorted(body.scope), "studies": len(order), "offset": body.offset})
    return out
