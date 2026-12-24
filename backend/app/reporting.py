"""Interpretation reports: sections, text cleaning, signing hash and output shape."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import acns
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

# Control characters other than tab and newline, and halves of characters, which can't be sent or stored.
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")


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


def signed_hash(
    study_id: str, sections: dict, signed_by_sub: str, signed_at: datetime, structured: dict | None = None,
    *, author_sub: str = "", submitted_at: datetime | None = None, attestation: str = "",
) -> str:
    """SHA-256 over the signed content, so later tampering with the row can be detected.

    Structured findings are included only when there are any, and the trainee
    and attestation only on a co-signed report, so reports signed before either
    existed keep their hash.
    """
    doc = {
        "study": study_id,
        "sections": {k: sections.get(k, "") for k in SECTION_KEYS},
        "signed_by": signed_by_sub,
        "signed_at": stamp(signed_at),
    }
    if not is_empty(structured):
        doc["structured"] = structured
    if author_sub:
        doc["cosign"] = {
            "author": author_sub,
            "submitted_at": stamp(submitted_at) if submitted_at else "",
            "attestation": attestation,
        }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def report_hash(r: InterpretationReport, signed_by_sub: str, signed_at: datetime, attestation: str | None = None) -> str:
    """The hash for a report row as signed by this person at this time."""
    return signed_hash(
        r.study_id, r.sections or {}, signed_by_sub, signed_at, r.structured,
        author_sub=r.author_sub or "", submitted_at=r.submitted_at,
        attestation=r.attestation or "" if attestation is None else attestation,
    )


def structured_text(structured: dict | None) -> str:
    """The standardized findings in words, one finding per line (for search and snippets)."""
    s = structured or {}
    if acns.is_empty(s):
        return ""
    lines = []
    bg = s.get("background") or {}
    for field, vocab, lbl in acns.BACKGROUND_FIELDS:
        v = acns.label(vocab, bg.get(field) or "")
        if v:
            lines.append(f"{lbl}: {v}")
    if bg.get("pdr_hz"):
        lines.append(f"Posterior dominant rhythm: {bg['pdr_hz']:g} Hz")
    if bg.get("sporadic_location"):
        lines.append(f"Sporadic epileptiform discharges: {bg['sporadic_location']}")
    for p in s.get("patterns") or []:
        parts = [acns.pattern_term(p), acns.label("extent", p.get("extent", "")), acns.label("kind", p.get("kind", "")).lower(),
                 p.get("location", ""), f"{p['frequency_hz']:g} Hz" if p.get("frequency_hz") else ""]
        parts += [acns.label(k, p.get(k, "")) for k in ("prevalence", "duration", "evolution", "sharpness")]
        lines.append(" ".join(x for x in parts if x))
    for z in s.get("seizures") or []:
        parts = [z.get("kind", ""), acns.label("seizure", z.get("kind", "")), z.get("location", ""), z.get("clinical", "")]
        lines.append(" ".join(x for x in parts if x))
    return "\n".join(lines)


def search_text(sections: dict | None, structured: dict | None) -> str:
    """What cross-study search matches for a report: its sections, then its standardized findings."""
    parts = [(sections or {}).get(k, "") for k in SECTION_KEYS] + [structured_text(structured)]
    return "\n".join(p for p in parts if p).lower()


def backfill_search_text(db: Session) -> int:
    """Fill in the search text of reports written before search existed. Safe to run on every start."""
    rows = list(db.scalars(select(InterpretationReport).where(InterpretationReport.search_text.is_(None))))
    for r in rows:
        r.search_text = search_text(r.sections, r.structured)
    if rows:
        db.commit()
    return len(rows)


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
        ok = report_hash(r, r.signed_by_sub, r.signed_at) == r.signed_hash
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
        # Co-signature. On a signed report "author" is the trainee whose report was co-signed.
        "author": r.author_name or None,
        "submitted_at": stamp(r.submitted_at) if r.author_sub and r.submitted_at else None,
        "reviewer": (r.reviewer_name or None) if r.status == "submitted" else None,
        "returned": {
            "by": r.returned_by_name, "at": stamp(r.returned_at) if r.returned_at else None, "note": r.return_note or "",
        } if r.status == "draft" and r.returned_at else None,
        "attestation": (r.attestation or None) if signed else None,
        "addenda": [
            {"id": a.id, "text": a.text, "author": a.author_name,
             "created_at": aware(a.created_at).isoformat() if a.created_at else None}
            for a in addenda
        ],
    }
