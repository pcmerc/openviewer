"""The study list as database queries, so it stays quick with tens of thousands of studies.

Two things the list sorts and filters by come from text whose format varies:
the stage (from folder names) and the recording time (from the header). They
are worked out once, when a study is saved, and kept in ``Study.stage`` and
``Study.recorded_at``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import and_, case, event, func, or_, select, update
from sqlalchemy.orm import Session

from .formats.base import parse_date
from .models import Study

# Folder names that mark a recording's stage, e.g. client1/inprogress/... and client1/complete/...
_STAGE_DIRS = {
    "inprogress": "in_progress", "in-progress": "in_progress", "in_progress": "in_progress", "active": "in_progress",
    "complete": "complete", "completed": "complete", "done": "complete", "finished": "complete",
}


def study_stage(rel_path: str) -> str | None:
    """"in_progress" or "complete" from the study's folders (nearest folder wins), else None."""
    for part in reversed(rel_path.replace("\\", "/").split("/")[:-1]):
        if (stage := _STAGE_DIRS.get(part.lower())) is not None:
            return stage
    return None


def recorded_time(test_date: str | None, test_time: str | None) -> datetime | None:
    """The header's date and time as a sortable time, or None if the date is not one we know.

    It is the recorder's own clock labelled UTC, good for ordering only.
    """
    d = parse_date(test_date or "")
    if d is None:
        return None
    try:
        h, m, *rest = (int(float(x)) for x in (test_time or "").replace(".", ":").split(":")[:3])
        d = d.replace(hour=h % 24, minute=m % 60, second=(rest[0] % 60) if rest else 0)
    except (ValueError, TypeError, OverflowError):
        pass
    return d.replace(tzinfo=timezone.utc)


@event.listens_for(Study, "before_insert")
@event.listens_for(Study, "before_update")
def _derive(_mapper, _connection, study: Study) -> None:
    study.stage = study_stage(study.rel_path or "") or ""
    study.recorded_at = recorded_time(study.test_date, study.test_time)


def backfill(db: Session, batch: int = 5000) -> int:
    """Fill in stage and recording time for studies saved before they were kept. Returns how many."""
    done = 0
    while True:
        rows = db.execute(
            select(Study.id, Study.rel_path, Study.test_date, Study.test_time).where(Study.stage.is_(None)).limit(batch)
        ).all()
        if not rows:
            return done
        db.execute(update(Study), [
            {"id": r.id, "stage": study_stage(r.rel_path) or "", "recorded_at": recorded_time(r.test_date, r.test_time)} for r in rows
        ])
        db.commit()
        done += len(rows)


# ---- conditions ----

READABLE = Study.status == "ok"
TO_READ = and_(READABLE, Study.review_state != "reviewed")  # readable and not reviewed yet
STAT_TO_READ = and_(TO_READ, Study.priority == "stat")
EXPEDITED = and_(TO_READ, Study.priority.in_(("stat", "urgent")))
UNASSIGNED = Study.assigned_sub == ""


def overdue(now: datetime):
    return and_(TO_READ, Study.due_at.is_not(None), Study.due_at < now)


def matches(q: str):
    like = f"%{q.replace('%', '').replace('_', '')}%"
    return or_(Study.patient_name.ilike(like), Study.patient_id.ilike(like), Study.test_date.ilike(like))


def filters(*, stage: str, review: str, priority: str, assigned: str, report: str, sub: str, now: datetime) -> list:
    """Conditions for the list's filter chips ("" leaves one out)."""
    out = []
    if priority:
        out.append({"overdue": overdue(now), "expedited": EXPEDITED}.get(priority, and_(TO_READ, Study.priority == priority)))
    if assigned:
        out.append(Study.assigned_sub == sub if assigned == "me" else UNASSIGNED)
    if report:
        out.append(Study.report_state == ("" if report == "none" else report))
    if stage:
        out.append(Study.stage == stage)
    if review:
        out.append(TO_READ if review == "needs_review" else
                   Study.review_state.in_(("", "new")) if review == "new" else Study.review_state == review)
    return out


def ordering(sort: str) -> list:
    recorded = func.coalesce(Study.recorded_at, Study.first_seen)  # header formats vary: else when it was found
    first = {
        "recorded_desc": [recorded.desc()],
        "recorded_asc": [recorded.asc()],
        "name": [case((Study.patient_name == "", 1), else_=0), func.lower(Study.patient_name)],
        "duration": [Study.duration_seconds.desc()],
        # Still to read first: STAT, then urgent, then by due time (none last).
        "priority": [
            case((TO_READ, 0), else_=1),
            case((STAT_TO_READ, 0), (EXPEDITED, 1), else_=2),
            case((TO_READ, Study.due_at)).asc().nulls_last(),
        ],
        # Most recent first, but a STAT study that is still to be read is never below the fold.
    }.get(sort, [case((STAT_TO_READ, 0), else_=1)])
    return [*first, Study.updated_at.desc(), Study.id]


def counts(db: Session, scope: list, conditions: dict[str, object]) -> dict[str, int]:
    """How many studies in ``scope`` meet each condition, in one pass."""
    row = db.execute(select(*(func.count().filter(c).label(k) for k, c in conditions.items())).select_from(Study).where(*scope)).one()
    return dict(row._mapping)
