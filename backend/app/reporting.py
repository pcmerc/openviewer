"""Interpretation reports: sections, text cleaning, signing hash and output shape."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .acns import is_empty
from .auth import aware
from .models import InterpretationReport, ReportAddendum, ReportTemplate

# The report's sections, in order. Templates and reports use these keys only.
SECTIONS: list[tuple[str, str]] = [
    ("history", "Clinical history"),
    ("technique", "Technique"),
    ("findings", "Findings"),
    ("impression", "Impression"),
    ("correlation", "Clinical correlation"),
]
SECTION_KEYS = [k for k, _ in SECTIONS]
MAX_SECTION_CHARS = 8000
MAX_ADDENDUM_CHARS = 4000
MAX_TEMPLATES = 30

# Control characters other than tab and newline.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_text(text: str, max_len: int) -> str:
    """Multi-line text: normalize newlines and drop control characters. Too long is an error."""
    t = _CONTROL_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    if len(t) > max_len:
        raise ValueError(f"text is longer than {max_len} characters")
    return t


def clean_sections(raw: dict[str, str]) -> dict[str, str]:
    unknown = set(raw) - set(SECTION_KEYS)
    if unknown:
        raise ValueError(f"unknown section: {sorted(unknown)[0]}")
    return {k: clean_text(raw.get(k, "") or "", MAX_SECTION_CHARS) for k in SECTION_KEYS}


def stamp(dt: datetime) -> str:
    return aware(dt).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def signed_hash(study_id: str, sections: dict, signed_by_sub: str, signed_at: datetime, structured: dict | None = None) -> str:
    """SHA-256 over the signed content, so later tampering with the row can be detected.

    Structured findings are included only when there are any, so reports signed
    before they existed keep their hash.
    """
    doc = {
        "study": study_id,
        "sections": {k: sections.get(k, "") for k in SECTION_KEYS},
        "signed_by": signed_by_sub,
        "signed_at": stamp(signed_at),
    }
    if not is_empty(structured):
        doc["structured"] = structured
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def current_templates(db: Session) -> list[ReportTemplate]:
    return list(db.scalars(select(ReportTemplate).order_by(ReportTemplate.position, ReportTemplate.name)))


def template_out(t: ReportTemplate) -> dict:
    return {"id": t.id, "name": t.name, "sections": {k: (t.sections or {}).get(k, "") for k in SECTION_KEYS}}


def addenda_for(db: Session, study_id: str) -> list[ReportAddendum]:
    return list(db.scalars(
        select(ReportAddendum).where(ReportAddendum.study_id == study_id).order_by(ReportAddendum.created_at)
    ))


def interpretation_out(r: InterpretationReport | None, addenda: list[ReportAddendum]) -> dict | None:
    if r is None:
        return None
    signed = r.status == "signed"
    integrity = None
    if signed and r.signed_at is not None:
        ok = signed_hash(r.study_id, r.sections or {}, r.signed_by_sub, r.signed_at, r.structured) == r.signed_hash
        integrity = "verified" if ok else "mismatch"
    return {
        "status": r.status,
        "template": r.template_name or None,
        "sections": {k: (r.sections or {}).get(k, "") for k in SECTION_KEYS},
        "structured": r.structured or {},
        "rev": r.rev,
        "created_by": r.created_by_name,
        "created_at": aware(r.created_at).isoformat() if r.created_at else None,
        "updated_by": r.updated_by_name,
        "updated_at": aware(r.updated_at).isoformat() if r.updated_at else None,
        "signed_by": r.signed_by_name or None,
        "signed_at": stamp(r.signed_at) if signed and r.signed_at else None,
        "hash": r.signed_hash or None,
        "integrity": integrity,
        "addenda": [
            {"id": a.id, "text": a.text, "author": a.author_name,
             "created_at": aware(a.created_at).isoformat() if a.created_at else None}
            for a in addenda
        ],
    }
