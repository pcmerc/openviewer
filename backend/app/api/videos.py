"""Video recorded with a study: list, stream, convert and align.

Anyone who can open a study can watch its video. Files are streamed from the
study's folder with HTTP range requests, addressed by an id: file names never
appear in URLs, responses or logs. Readers (clinicians and admins) can correct
where a file sits on the EEG timeline; the correction is shared.

Files browsers cannot play (AVI, ASF, WMV, MPEG, ...) are converted to MP4 on
request, where the server is set up for it (``video_convert``), and then
listed and streamed like the others, from the converted copy.
"""

from __future__ import annotations

import os
import re
import threading
import weakref
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, video_convert
from .. import db as dbmod
from ..auth import ROLE_ADMIN, ROLE_TRAINEE, ROLE_USER, Principal, aware, current_principal, require_roles
from ..capacity import give_back
from ..config import get_settings
from ..db import get_db
from ..locations import Location
from ..models import Study, StudyVideo
from ..safefile import open_regular
from ..video import content_type, effective_start, probe, start_from_metadata, zone
from .studies import load_study

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)
CONVERTERS = (ROLE_USER, ROLE_ADMIN, ROLE_TRAINEE)  # everyone who reads studies
CHUNK = 256 * 1024
_RANGE = re.compile(r"^bytes=(\d{0,19})-(\d{0,19})$")


def _rows(db: Session, study_id: str) -> list[StudyVideo]:
    return list(db.scalars(select(StudyVideo).where(StudyVideo.study_id == study_id)))


def _source_path(study: Study, loc: Location, v: StudyVideo) -> str:
    return os.path.join(os.path.dirname(os.path.join(loc.path, study.rel_path)), *v.name.split("/"))


def _key(study: Study, loc: Location, v: StudyVideo) -> str:
    return video_convert.cache_key(loc.id, study.id, v.id, v.size or 0, v.mtime_ns or 0)


def _listing(db: Session, study: Study, loc: Location, p: Principal) -> dict:
    rows = _rows(db, study.id) if get_settings().video_enabled else []
    converting = video_convert.enabled()
    states = {v.id: video_convert.state(_key(study, loc, v)) if converting else "none"
              for v in rows if v.status == "unsupported"}
    ok = sorted((v for v in rows if v.status == "ok" or states.get(v.id) == "ready"),
                key=lambda v: (effective_start(v) is None, effective_start(v) or 0.0, v.name))
    other = [v for v in rows if v.status == "unsupported" and states[v.id] != "ready"]
    return {
        "items": [
            {
                "id": v.id,
                "start": effective_start(v),  # seconds from the start of the recording; null = not placed yet
                "duration": v.duration,
                "camera": v.camera,
                "type": content_type(v.name) or "video/mp4",
                "codec": v.codec,
                "converted": v.status == "unsupported",  # played from a converted copy
                "source": "manual" if v.manual_start is not None else v.start_source,
                "detected_start": v.detected_start,
                "aligned_by": v.aligned_by_name or None,
                "aligned_at": aware(v.aligned_at).isoformat() if v.aligned_at else None,
            }
            for v in ok
        ],
        # Files that are there but can't be played as they are, so the UI can say why and offer to convert them.
        "unplayable": {
            "count": len(other),
            "types": sorted({os.path.splitext(v.name)[1].lower().lstrip(".") for v in other}),
            "convert": converting,  # the server can convert them
            "converting": sum(1 for v in other if states[v.id] == "converting"),
            "failed": sum(1 for v in other if states[v.id] == "failed"),
        },
        "incomplete": sum(1 for v in rows if v.status in ("incomplete", "unreadable")),
        "can_align": bool(p.roles & set(READERS)),
        "can_convert": converting and bool(p.roles & set(CONVERTERS)),
    }


@router.get("/studies/{study_id}/videos")
def list_videos(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, loc = load_study(db, request, p, study_id)
    return _listing(db, study, loc, p)


def _converted(study: Study, loc: Location, v: StudyVideo) -> bool:
    """The file is one browsers can't play, and its converted copy is ready."""
    return (v.status == "unsupported" and video_convert.enabled()
            and video_convert.state(_key(study, loc, v)) == "ready")


def _video(db: Session, study: Study, loc: Location, video_id: str) -> StudyVideo:
    v = db.get(StudyVideo, video_id) if len(video_id) <= 36 else None
    if v is None or v.study_id != study.id or not get_settings().video_enabled:
        raise HTTPException(404, "video not found")
    if v.status != "ok" and not _converted(study, loc, v):
        raise HTTPException(404, "video not found")
    return v


def _open(study: Study, loc: Location, v: StudyVideo):
    """The video file (or its converted copy), opened read-only, and its size.

    The original must be a regular file inside the location.
    """
    root = None
    if v.status == "unsupported":
        key = _key(study, loc, v)
        path = video_convert.output_path(key)
        video_convert.touch(key)
    else:
        path, root = _source_path(study, loc, v), loc.path
        if content_type(v.name) is None or not loc.contains(path):
            raise HTTPException(404, "video not found")
    try:
        fd = open_regular(path, root)
    except OSError:
        raise HTTPException(409, "video file unavailable") from None
    return os.fdopen(fd, "rb"), os.fstat(fd).st_size


STREAMS_PER_PERSON = 24  # several cameras, tabs and seeks at once; each holds a file open
_streams: Counter[str] = Counter()
_streams_lock = threading.Lock()


def _stream_ended(sub: str) -> None:
    with _streams_lock:
        _streams[sub] -= 1
        if _streams[sub] <= 0:
            del _streams[sub]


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
    v = _video(db, study, loc, video_id)
    ctype = content_type(v.name) or "video/mp4"
    if _streams[p.sub] >= STREAMS_PER_PERSON:
        raise HTTPException(429, "Too many videos are open. Close some and try again.", headers={"Retry-After": "5"})
    fh, size = _open(study, loc, v)
    rng = _parse_range(request.headers.get("range"), size)
    base = {"Accept-Ranges": "bytes", "Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"}
    if rng is False:
        fh.close()
        return Response(status_code=416, headers={**base, "Content-Range": f"bytes */{size}"})
    first, last = rng if rng else (0, size - 1)
    length = max(0, last - first + 1)
    audit.record(p.sub, "video.view", actor_name=p.display, study_id=study.id, ip=p.ip, coalesce=True)
    give_back(request, db)  # a stream can stay open for minutes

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

    stream = body()
    with _streams_lock:
        _streams[p.sub] += 1
    # When the stream is gone, also if nobody ever read from it.
    weakref.finalize(stream, _stream_ended, p.sub)
    headers = {**base, "Content-Length": str(length)}
    if rng:
        headers["Content-Range"] = f"bytes {first}-{last}/{size}"
    return StreamingResponse(stream, status_code=206 if rng else 200, media_type=ctype, headers=headers)


class AlignIn(BaseModel):
    # Where this file starts, in seconds from the start of the recording; null goes back to the detected start.
    start: float | None = Field(None, ge=-2 * 86400, le=62 * 86400)
    # Move the study's other placed files by the same amount (the cameras' clock was off).
    apply_to_all: bool = False


@router.put("/studies/{study_id}/videos/{video_id}/align")
def align_video(study_id: str, video_id: str, body: AlignIn, request: Request,
                p: Principal = Depends(require_roles(*READERS)), db: Session = Depends(get_db)):
    study, loc = load_study(db, request, p, study_id)
    v = _video(db, study, loc, video_id)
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
            # Files yet to be converted move too: the same cameras recorded them.
            targets = [x for x in _rows(db, study.id) if x.status in ("ok", "unsupported") and effective_start(x) is not None]
        for x in targets:
            x.manual_start = body.start if x.id == v.id else effective_start(x) + (shift or 0.0)
            x.aligned_by_name, x.aligned_at = p.display[:200], now
        if shift is None and cur is not None:
            shift = body.start - cur
    db.commit()
    audit.record(p.sub, "video.align", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"video": v.id, "files": len(targets), "reset": body.start is None,
                         "shift_s": round(shift, 2) if shift is not None else None})
    return _listing(db, study, loc, p)


# ---------------------------------------------------------------- conversion


class ConvertIn(BaseModel):
    # Convert the files nearest this moment first (seconds from the start of the recording).
    near: float | None = Field(None, ge=-2 * 86400, le=62 * 86400)


def _record_conversion(loc: Location, tz_name: str, src: video_convert.Source, ok: bool, created: datetime | None) -> None:
    """Called from the conversion worker: keep what the converted copy says about the file."""
    if not ok:
        return
    found = probe(video_convert.output_path(src.key))
    with dbmod.session_factory()() as db:
        v = db.get(StudyVideo, src.video_id)
        study = db.get(Study, src.study_id)
        if v is None or study is None or v.status != "unsupported":
            return
        v.duration, v.codec = found.duration, found.codec
        if created is not None:
            if created.tzinfo is None:  # the recorder's local time
                tz = zone(tz_name)
                created = created.replace(tzinfo=tz) if tz else created.astimezone()
            created = created.astimezone(timezone.utc)
            if created <= datetime.now(timezone.utc):
                v.meta_created = created
                if v.detected_start is None or v.start_source == "assumed":
                    start = start_from_metadata(loc, study, created, tz_name)
                    if start is not None:
                        v.detected_start, v.start_source = start, "metadata"
        db.commit()


@router.post("/studies/{study_id}/videos/convert")
def convert_videos(study_id: str, request: Request, body: ConvertIn | None = None,
                   p: Principal = Depends(require_roles(*CONVERTERS)), db: Session = Depends(get_db)):
    """Queue the study's unplayable video files for conversion. The listing says how they are getting on."""
    study, loc = load_study(db, request, p, study_id)
    if not video_convert.enabled():
        raise HTTPException(409, "video conversion is not set up on this server")
    near = body.near if body else None
    rows = [v for v in _rows(db, study.id) if v.status == "unsupported"]

    def order(v: StudyVideo):
        start = effective_start(v)
        if start is None:
            return (1, 0.0, v.name)
        if near is None:
            return (0, start, v.name)
        end = start + (v.duration or 0.0)
        return (0, 0.0 if start <= near <= end else min(abs(start - near), abs(end - near)), v.name)

    tz_name = loc.timezone or get_settings().timezone

    def done(src, ok, created):
        _record_conversion(loc, tz_name, src, ok, created)

    queued = 0
    for v in sorted(rows, key=order):
        path = _source_path(study, loc, v)
        if not loc.contains(path) or os.path.islink(path) or not os.path.isfile(path):
            continue
        if video_convert.enqueue(video_convert.Source(_key(study, loc, v), path, study.id, v.id, loc.path), done):
            queued += 1
    if queued:
        audit.record(p.sub, "video.convert", actor_name=p.display, study_id=study.id, ip=p.ip, detail={"files": queued})
    return _listing(db, study, loc, p)
