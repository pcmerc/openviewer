"""Daily reports: cutting a long recording into days.

A day runs from one boundary hour to the next on the recording's own clock
(midnight unless the site sets another hour). The first day starts where the
recording does and the last ends where it does, so short first and last days
are normal. A recording whose start time is unknown is cut into 24-hour
blocks from its start.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import aware
from .models import DailyReport
from .reporting import stamp
from .video import Timeline

DAY = 86400.0
MAX_DAYS = 90
MIN_DAY_SECONDS = 1.0  # a sliver at either end is not a day


def plan(test_date: str, test_time: str, sample_times: list, rate: float, duration: float, boundary_hour: int = 0) -> list[dict]:
    """The days of a recording: index, start and end (seconds from its start), and local start/end times when known."""
    if duration <= 0:
        return []
    duration = float(duration)
    tl = Timeline(test_date, test_time, sample_times, rate, duration)
    cuts: list[tuple[float, float, float | None]] = []  # (start s, end s, clock at start)
    if not tl.points:
        n = min(MAX_DAYS, max(1, math.ceil(duration / DAY)))
        cuts = [(i * DAY, min(duration, (i + 1) * DAY), None) for i in range(n)]
    else:
        e0, c0 = tl.points[0]
        first_clock = c0 - e0  # the clock when the recording started
        k = math.floor((first_clock - boundary_hour * 3600) / DAY)
        start, clock = 0.0, first_clock
        while start < duration and len(cuts) < MAX_DAYS:
            k += 1
            boundary = k * DAY + boundary_hour * 3600
            end = min(duration, max(start, tl.at_clock(boundary)))
            cuts.append((start, end, clock))
            start, clock = end, boundary
        if cuts and cuts[-1][1] < duration:  # more than MAX_DAYS: the last day takes the rest
            cuts[-1] = (cuts[-1][0], duration, cuts[-1][2])
    # Fold slivers (and days swallowed by a pause) into a neighbour.
    days: list[list] = []
    for s, e, c in cuts:
        if e - s < MIN_DAY_SECONDS and days:
            days[-1][1] = e
        elif e - s < MIN_DAY_SECONDS:
            continue
        else:
            days.append([s, e, c])
    if not days:
        days = [[0.0, duration, cuts[0][2] if cuts else None]]
    days[0][0], days[-1][1] = 0.0, duration
    out = []
    for i, (s, e, c) in enumerate(days):
        at = (tl.day + timedelta(seconds=c)) if (tl.day is not None and c is not None) else None
        out.append({
            "index": i,
            "start": round(s, 3),
            "end": round(e, 3),
            # Local time of the recording, with no time zone: the files do not carry one.
            "start_at": at.strftime("%Y-%m-%dT%H:%M:%S") if at else None,
            "date": at.strftime("%Y-%m-%d") if at else None,
        })
    return out


def signed_hash(study_id: str, day: int, start: float, end: float, text: str, signed_by_sub: str, signed_at: datetime) -> str:
    """SHA-256 over the signed note, so later tampering with the row can be detected."""
    doc = {"study": study_id, "day": day, "start": round(start, 3), "end": round(end, 3), "text": text,
           "signed_by": signed_by_sub, "signed_at": stamp(signed_at)}
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def note_out(r: DailyReport | None) -> dict | None:
    """A day's note as the API gives it, with whether a signed note still matches its signature."""
    if r is None:
        return None
    integrity = None
    if r.status == "signed" and r.signed_at is not None:
        ok = signed_hash(r.study_id, r.day, r.start_s, r.end_s, r.text, r.signed_by_sub, aware(r.signed_at)) == r.signed_hash
        integrity = "ok" if ok else "mismatch"
    return {
        "text": r.text, "status": r.status, "rev": r.rev,
        "updated_by": r.updated_by_name or None, "updated_at": aware(r.updated_at).isoformat() if r.updated_at else None,
        "signed_by": r.signed_by_name or None, "signed_by_me": False,
        "signed_at": aware(r.signed_at).isoformat() if r.signed_at else None,
        "integrity": integrity,
    }


def notes_for(db: Session, study_id: str, days: list[dict] | None) -> list[dict]:
    """The days that have a note, in order, for the printed report and the PDF.

    ``days`` is the recording's plan; without it (the files cannot be read) each
    note keeps the span it was saved with and has no date.
    """
    by_day = {d["index"]: d for d in days or []}
    out = []
    for r in db.scalars(select(DailyReport).where(DailyReport.study_id == study_id).order_by(DailyReport.day)):
        if not r.text.strip():
            continue
        d = by_day.get(r.day)
        if days is not None and d is None:
            continue  # the recording no longer has this day
        n = note_out(r)
        n.pop("signed_by_me")
        out.append({"index": r.day, "start": d["start"] if d else r.start_s, "end": d["end"] if d else r.end_s,
                    "date": d["date"] if d else None, **n})
    return out
