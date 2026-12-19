"""Report phrases: reusable text a reader inserts into a report section.

Everyone who writes reports has a personal list; administrators manage a
shared list offered to all. A phrase is typed text like any other part of a
report, so its content never goes into the audit log: only how many there are
(and, for the shared list, their codes).
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, current_principal, require_roles
from ..db import get_db
from ..layfile import sanitize_comment_text
from ..models import ReportPhrase
from ..reporting import SECTION_KEYS, clean_text

router = APIRouter(prefix="/api")

MAX_PHRASES = 100
MAX_PHRASE_CHARS = 4000
SHARED = ""  # owner of the shared list
_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$")


class PhraseIn(BaseModel):
    code: str = Field(min_length=1, max_length=24)
    title: str = Field("", max_length=80)
    section: str = Field("", max_length=16)
    text: str = Field(min_length=1, max_length=MAX_PHRASE_CHARS * 2)

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        c = v.strip().lower()
        if not _CODE_RE.match(c):
            raise ValueError("a code is 1 to 24 letters, digits, - or _, starting with a letter or digit")
        return c

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        return sanitize_comment_text(v, 80)

    @field_validator("section")
    @classmethod
    def _section(cls, v: str) -> str:
        if v and v not in SECTION_KEYS:
            raise ValueError(f"unknown section: {v}")
        return v

    @field_validator("text")
    @classmethod
    def _text(cls, v: str) -> str:
        t = clean_text(v, MAX_PHRASE_CHARS).strip("\n")
        if not t.strip():
            raise ValueError("a phrase needs some text")
        return t


class PhrasesIn(BaseModel):
    items: list[PhraseIn] = Field(max_length=MAX_PHRASES)

    @field_validator("items")
    @classmethod
    def _unique(cls, v: list[PhraseIn]) -> list[PhraseIn]:
        seen: set[str] = set()
        for x in v:
            if x.code in seen:
                raise ValueError(f"duplicate code: {x.code}")
            seen.add(x.code)
        return v


def _list(db: Session, owner: str) -> list[dict]:
    rows = db.scalars(select(ReportPhrase).where(ReportPhrase.owner_sub == owner).order_by(ReportPhrase.position, ReportPhrase.code))
    return [{"code": r.code, "title": r.title or r.code, "section": r.section, "text": r.text} for r in rows]


def _out(db: Session, p: Principal) -> dict:
    return {"shared": _list(db, SHARED), "mine": _list(db, p.sub), "max": MAX_PHRASES, "max_chars": MAX_PHRASE_CHARS}


def _replace(db: Session, owner: str, items: list[PhraseIn]) -> None:
    db.execute(delete(ReportPhrase).where(ReportPhrase.owner_sub == owner))
    db.add_all(
        ReportPhrase(owner_sub=owner, code=x.code, title=x.title, section=x.section, text=x.text, position=i)
        for i, x in enumerate(items)
    )
    db.commit()


@router.get("/report-phrases")
def list_phrases(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return _out(db, p)


@router.put("/report-phrases")
def replace_mine(body: PhrasesIn, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Replace the caller's own list. Nobody else can read or change it."""
    _replace(db, p.sub, body.items)
    audit.record(p.sub, "report_phrases.update", actor_name=p.display, ip=p.ip, detail={"count": len(body.items)})
    return _out(db, p)


@router.put("/admin/report-phrases")
def replace_shared(body: PhrasesIn, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Replace the shared list every reader is offered."""
    before = [x["code"] for x in _list(db, SHARED)]
    _replace(db, SHARED, body.items)
    audit.record(p.sub, "admin.report_phrases_update", actor_name=p.display, ip=p.ip,
                 detail={"before": before, "after": [x.code for x in body.items]})
    return _out(db, p)
