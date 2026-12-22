"""Study entries whose files are gone: what they hold, removing them, and joining two entries.

A study's entry can hold work that exists nowhere else (comments, reports,
notes, documents). Nothing here deletes that work: an entry that holds any is
archived instead of deleted, and two entries are joined only when everything on
both of them fits on one.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from . import coverage
from .models import (
    Annotation, DailyReport, Detection, DetectionRun, InterpretationReport, Notification, ReportAddendum, Study,
    StudyCoverage, StudyDocument, StudyPresence, StudyVideo,
)


class EntryConflict(RuntimeError):
    """Two entries cannot be joined. The message is safe to show (no PHI)."""


# Rows that are somebody's work, besides the report itself.
_WORK = {
    "comments": (Annotation, (Annotation.origin == "app", Annotation.deleted.is_(False))),
    "addenda": (ReportAddendum, ()),
    "daily_notes": (DailyReport, ()),
    "documents": (StudyDocument, ()),
    "reviewed_events": (Detection, (Detection.status != "candidate",)),
    "aligned_videos": (StudyVideo, (StudyVideo.manual_start.is_not(None),)),
}

_TRIAGED = or_(
    Study.review_state.not_in(("", "new")), Study.assigned_sub != "", Study.priority != "", Study.due_at.is_not(None),
)


def has_work():
    """SQL condition: the study's entry holds something a person did in OpenViewer."""
    return or_(
        _TRIAGED,
        Study.id.in_(select(InterpretationReport.study_id)),
        *(Study.id.in_(select(model.study_id).where(*where)) for model, where in _WORK.values()),
    )


def saved_work(db: Session, ids: list[str]) -> dict[str, dict]:
    """What each entry holds, e.g. {"comments": 3, "report": "signed", "triage": True}. {} means nothing."""
    out: dict[str, dict] = defaultdict(dict)
    if not ids:
        return out
    for name, (model, where) in _WORK.items():
        for sid, n in db.execute(select(model.study_id, func.count()).where(model.study_id.in_(ids), *where).group_by(model.study_id)):
            out[sid][name] = n
    for sid, status in db.execute(
        select(InterpretationReport.study_id, InterpretationReport.status).where(InterpretationReport.study_id.in_(ids))
    ):
        out[sid]["report"] = status
    for sid in db.scalars(select(Study.id).where(Study.id.in_(ids), _TRIAGED)):
        out[sid]["triage"] = True
    return out


def lock_rows(db: Session, *ids: str) -> dict[str, Study]:
    """Re-read these entries and hold their rows until the transaction ends.

    On PostgreSQL this also keeps new comments, reports and documents from being
    added to them meanwhile (their foreign keys need the row), so what is checked
    here is still true when the entry is deleted.
    """
    rows = db.scalars(
        select(Study).where(Study.id.in_(ids)).order_by(Study.id).with_for_update()
        .execution_options(populate_existing=True)
    )
    return {s.id: s for s in rows}


def remove_missing(db: Session, study_id: str, by_name: str) -> str | None:
    """Take a missing entry off the lists: "deleted" if it holds no work, else "archived".

    None if it is no longer missing (or already removed). Files are never touched.
    """
    study = lock_rows(db, study_id).get(study_id)
    if study is None or study.status != "missing" or study.archived_at is not None:
        db.rollback()
        return None
    if db.scalar(select(Study.id).where(Study.id == study_id, has_work())) is None:
        db.execute(delete(Study).where(Study.id == study_id))
        db.expunge(study)
        result = "deleted"
    else:
        study.archived_at = datetime.now(timezone.utc)
        study.archived_by_name = by_name[:200]
        result = "archived"
    db.commit()
    return result


def _signed(db: Session, study_id: str) -> bool:
    return any(
        db.scalar(select(func.count()).select_from(m).where(m.study_id == study_id, m.status == "signed"))
        for m in (InterpretationReport, DailyReport)
    )


def conflict(db: Session, a: str, b: str) -> str | None:
    """Why these two entries cannot be joined without losing something, or None."""
    both = lambda model, *where: all(  # noqa: E731
        db.scalar(select(func.count()).select_from(model).where(model.study_id == s, *where)) for s in (a, b)
    )
    if both(InterpretationReport):
        return "Both entries have a report."
    if both(DailyReport):
        return "Both entries have daily notes."
    if both(Detection, Detection.status != "candidate"):
        return "Both entries have reviewed events."
    if _signed(db, a) and _signed(db, b):
        return "Both entries have signed notes or reports."
    return None


def join(db: Session, old: Study, new: Study) -> Study:
    """Move everything onto one of two entries for the same recording and drop the other.

    The older entry normally survives, so links to it keep working. A signature
    covers the study's id, so an entry with signed work always survives instead.
    The caller holds both rows (``lock_rows``) and commits.
    """
    if (why := conflict(db, old.id, new.id)) is not None:
        raise EntryConflict(why)
    keep, drop = (new, old) if _signed(db, new.id) else (old, new)
    into = {"study_id": keep.id}
    db.execute(update(Annotation).where(Annotation.study_id == drop.id, Annotation.origin == "app").values(**into))
    db.execute(delete(Annotation).where(Annotation.study_id == drop.id))
    for model in (StudyDocument, InterpretationReport, ReportAddendum, DailyReport, Notification):
        db.execute(update(model).where(model.study_id == drop.id).values(**into))
    if drop.report_state:
        keep.report_state = drop.report_state

    # The state of the read: what the surviving entry has wins.
    for unset, fields in (
        (keep.review_state in ("", "new"), ("review_state", "review_by_sub", "review_by_name", "review_at")),
        (not keep.assigned_sub, ("assigned_sub", "assigned_name", "assigned_by_name", "assigned_at")),
        (not keep.priority and keep.due_at is None, ("priority", "due_at", "priority_by_name", "priority_at")),
    ):
        if unset:
            for f in fields:
                setattr(keep, f, getattr(drop, f))

    # One automated search per study: keep the one a reader has worked through.
    reviewed = db.scalar(select(func.count()).select_from(Detection).where(Detection.study_id == drop.id, Detection.status != "candidate"))
    if reviewed or db.get(DetectionRun, keep.id) is None:
        for model in (Detection, DetectionRun):
            db.execute(delete(model).where(model.study_id == keep.id))
            db.execute(update(model).where(model.study_id == drop.id).values(**into))

    # Video rows are rebuilt from the files; only a reader's alignment has to be carried over.
    mine = {v.name: v for v in db.scalars(select(StudyVideo).where(StudyVideo.study_id == keep.id))}
    for v in db.scalars(select(StudyVideo).where(StudyVideo.study_id == drop.id, StudyVideo.manual_start.is_not(None))).all():
        have = mine.get(v.name)
        if have is None:
            v.study_id = keep.id
        elif have.manual_start is None:
            have.manual_start, have.aligned_by_name, have.aligned_at = v.manual_start, v.aligned_by_name, v.aligned_at

    seen = {c.sub: c for c in db.scalars(select(StudyCoverage).where(StudyCoverage.study_id == keep.id))}
    for c in db.scalars(select(StudyCoverage).where(StudyCoverage.study_id == drop.id)).all():
        row = seen.get(c.sub)
        if row is None:
            db.add(StudyCoverage(study_id=keep.id, sub=c.sub, name=c.name, spans=c.spans, seconds=c.seconds, updated_at=c.updated_at))
        else:
            row.spans = coverage.merge([*(row.spans or []), *(c.spans or [])], new.duration_seconds)
            row.seconds = coverage.seconds(row.spans)
    db.flush()

    rel_path, last_growth = new.rel_path, new.last_growth_at
    drop_id = drop.id
    db.execute(delete(StudyPresence).where(StudyPresence.study_id == drop_id))
    db.execute(delete(Study).where(Study.id == drop_id))
    db.expunge(drop)
    keep.rel_path = rel_path
    keep.last_growth_at = last_growth
    keep.data_size = 0  # the new size is not growth of a live recording
    keep.video_sig = ""  # look for the video files beside the new path
    keep.archived_at, keep.archived_by_name = None, ""
    keep.annotations_rev = max(old.annotations_rev or 0, new.annotations_rev or 0) + 1
    return keep
