"""Video recorded with a study: list, stream and align.

Anyone who can open a study can watch its video. Files are streamed from the
study's folder with HTTP range requests, addressed by an id: file names never
appear in URLs, responses or logs. Readers (clinicians and admins) can correct
where a file sits on the EEG timeline; the correction is shared.
"""

from __future__ import annotations

import os
import re
import stat
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, aware, current_principal, require_roles
from ..config import get_settings
from ..db import get_db
from ..locations import Location
from ..models import Study, StudyVideo
from ..video import content_type, effective_start
from .studies import load_study

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)
CHUNK = 256 * 1024
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _rows(db: Session, study_id: str) -> list[StudyVideo]:
    return list(db.scalars(select(StudyVideo).where(StudyVideo.study_id == study_id)))


def _listing(db: Session, study: Study, p: Principal) -> dict:
    rows = _rows(db, study.id) if get_settings().video_enabled else []
    ok = sorted((v for v in rows if v.status == "ok"),
                key=lambda v: (effective_start(v) is None, effective_start(v) or 0.0, v.name))
    other = [v for v in rows if v.status == "unsupported"]
    return {
        "items": [
            {
                "id": v.id,
                "start": effective_start(v),  # seconds from the start of the recording; null = not placed yet
                "duration": v.duration,
                "camera": v.camera,
                "type": content_type(v.name),
                "codec": v.codec,
                "source": "manual" if v.manual_start is not None else v.start_source,
                "detected_start": v.detected_start,
                "aligned_by": v.aligned_by_name or None,
                "aligned_at": aware(v.aligned_at).isoformat() if v.aligned_at else None,
            }
            for v in ok
        ],
        # Files that are there but can't be offered, so the UI can say why.
        "unplayable": {
            "count": len(other),
            "types": sorted({os.path.splitext(v.name)[1].lower().lstrip(".") for v in other}),
        },
        "incomplete": sum(1 for v in rows if v.status in ("incomplete", "unreadable")),
        "can_align": bool(p.roles & set(READERS)),
    }


@router.get("/studies/{study_id}/videos")
def list_videos(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    return _listing(db, study, p)


def _video(db: Session, study: Study, video_id: str) -> StudyVideo:
    v = db.get(StudyVideo, video_id) if len(video_id) <= 36 else None
    if v is None or v.study_id != study.id or v.status != "ok" or not get_settings().video_enabled:
        raise HTTPException(404, "video not found")
    return v


def _open(study: Study, loc: Location, v: StudyVideo):
    """The video file, opened read-only, and its size. It must be a regular file inside the location."""
    path = os.path.join(os.path.dirname(os.path.join(loc.path, study.rel_path)), *v.name.split("/"))
    if content_type(v.name) is None or not loc.contains(path):
        raise HTTPException(404, "video not found")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise HTTPException(409, "video file unavailable") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise HTTPException(404, "video not found")
    return os.fdopen(fd, "rb"), st.st_size


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """(first, last) byte to send; None for the whole file; False if it can't be satisfied."""
    m = _RANGE.match((header or "").strip())
    if not m or (not m[1] and not m[2]):
        return None  # absent, malformed or multi-part: send everything
    if not m[1]:  # the last N bytes
        n = int(m[2])
        return (max(0, size - n), size - 1) if n and size else False
    first = int(m[1])
    last = min(int(m[2]), size - 1) if m[2] else size - 1
    return (first, last) if first <= last and first < size else False


@router.get("/studies/{study_id}/videos/{video_id}/stream")
def stream_video(study_id: str, video_id: str, request: Request, p: Principal = Depends(current_principal),
                 db: Session = Depends(get_db)):
    study, loc = load_study(db, request, p, study_id)
    v = _video(db, study, video_id)
    ctype = content_type(v.name)
    fh, size = _open(study, loc, v)
    rng = _parse_range(request.headers.get("range"), size)
    base = {"Accept-Ranges": "bytes", "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"}
    if rng is False:
        fh.close()
        return Response(status_code=416, headers={**base, "Content-Range": f"bytes */{size}"})
    first, last = rng if rng else (0, size - 1)
    length = max(0, last - first + 1)
    audit.record(p.sub, "video.view", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    # A stream can stay open for minutes: give the database connection back first.
    db.close()

    def body():
        try:
            fh.seek(first)
            left = length
            while left > 0:
                chunk = fh.read(min(CHUNK, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk
        finally:
            fh.close()

    headers = {**base, "Content-Length": str(length)}
    if rng:
        headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    return StreamingResponse(body(), status_code=206 if rng else 200, media_type=ctype, headers=headers)


class AlignIn(BaseModel):
    # Where this file starts, in seconds from the start of the recording; null goes back to the detected start.
    start: float | None = Field(None, ge=-2 * 86400, le=62 * 86400)
    # Move the study's other placed files by the same amount (the cameras' clock was off).
    apply_to_all: bool = False


@router.put("/studies/{study_id}/videos/{video_id}/align")
def align_video(study_id: str, video_id: str, body: AlignIn, request: Request,
                p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    v = _video(db, study, video_id)
    now = datetime.now(timezone.utc)
    cur = effective_start(v)
    shift = None
    if body.start is None:
        targets = [x for x in _rows(db, study.id) if x.manual_start is not None] if body.apply_to_all else [v]
        for x in targets:
            x.manual_start, x.aligned_by_name, x.aligned_at = None, "", None
    else:
        targets = [v]
        if body.apply_to_all and cur is not None:
            shift = body.start - cur
            targets = [x for x in _rows(db, study.id) if x.status == "ok" and effective_start(x) is not None]
        for x in targets:
            x.manual_start = body.start if x.id == v.id else effective_start(x) + (shift or 0.0)
            x.aligned_by_name, x.aligned_at = p.display[:200], now
        if shift is None and cur is not None:
            shift = body.start - cur
    db.commit()
    audit.record(p.sub, "video.align", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"video": v.id, "files": len(targets), "reset": body.start is None,
                         "shift_s": round(shift, 2) if shift is not None else None})
    return _listing(db, study, p)
