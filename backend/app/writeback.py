"""Write application annotations into the study's .lay [Comments] section.

The rewrite is done as: lock -> read -> modify only the comment lines this
app owns -> write a temporary file in the same directory -> fsync -> check
the original has not changed underneath us -> atomic rename. Comment lines
written by other software are left untouched.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .layfile import LayComment, read_lay, replace_comment_lines
from .locations import Location
from .locks import study_lock
from .models import Annotation, Study

log = logging.getLogger("openviewer.writeback")


def studies_awaiting_writeback(db: Session, location_id: str, pending_before: datetime) -> list[str]:
    """IDs of a location's .lay/.dat studies whose app comments are not in the study file yet.

    A failed write-back counts at once. A pending one counts only once it is
    older than ``pending_before``, so a save that is still in progress is not
    picked up (pending rows are otherwise left behind only by a crash).
    """
    stale = or_(
        Annotation.writeback_state == "failed",
        (Annotation.writeback_state == "pending") & (Annotation.updated_at < pending_before),
    )
    return list(db.scalars(
        select(Study.id).distinct()
        .join(Annotation, Annotation.study_id == Study.id)
        .where(Study.location_id == location_id, Study.format == "lay-dat", Study.status == "ok",
               Annotation.origin == "app", stale)
    ))


class WritebackError(RuntimeError):
    pass


def channel_suffix(channels: list | None) -> str:
    """" [F7-T3, T3-T5]": how a channel-specific mark names its channels in plain text."""
    return f" [{', '.join(channels)}]" if channels else ""


def display_text(a: Annotation) -> str:
    """The comment as one line of text, as it is written to a study file or an export.

    Study files have no field for channels, so they go at the end in brackets.
    """
    if a.category and a.text:
        base = f"{a.category}: {a.text}"
    else:
        base = a.category or a.text
    return base + channel_suffix(a.channels)


def _lay_path(loc: Location, study: Study) -> str:
    path = os.path.join(loc.path, study.rel_path)
    if not loc.contains(path) or os.path.islink(path):
        raise WritebackError("study path outside location")
    return path


def _atomic_write(path: str, data: bytes, expected_sha: str) -> None:
    directory = os.path.dirname(path)
    tmp = os.path.join(directory, f".ov-tmp-{secrets.token_hex(8)}")
    mode = os.stat(path).st_mode & 0o777
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        # Last-moment check that the producer did not rewrite the file meanwhile.
        with open(path, "rb") as fh:
            if hashlib.sha256(fh.read()).hexdigest() != expected_sha:
                raise WritebackError("lay file changed during write; retry")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass  # some network filesystems do not support directory fsync


def _load_app_annotations(db: Session, study_id: str) -> list[Annotation]:
    # populate_existing: refresh objects already in this session so we never act on stale rows.
    stmt = (
        select(Annotation)
        .where(Annotation.study_id == study_id, Annotation.origin == "app")
        .execution_options(populate_existing=True)
    )
    return list(db.scalars(stmt).all())


def write_annotations(db: Session, loc: Location, study: Study, *, shared: bool = False) -> None:
    """Serialize the study's current app comments into its .lay file.

    Safe under concurrency: the comment list is read *after* the per-study lock
    is taken (thread lock + PostgreSQL advisory lock across instances), so the
    last writer always writes the complete, current set.

    Several readers commenting at once wait here for each other. With
    ``shared``, one whose comment an earlier writer already included leaves
    the file alone, so many comments take only a few writes.
    """
    if not loc.allow_comment_writeback:
        for a in _load_app_annotations(db, study.id):
            a.writeback_state = "disabled"
        db.commit()
        return
    with study_lock(db, study.id):
        anns = _load_app_annotations(db, study.id)
        try:
            live = sorted((a for a in anns if not a.deleted), key=lambda a: (a.onset, a.created_at))
            lines = {a.id: LayComment(time=a.onset, duration=a.duration, text=display_text(a)).serialize() for a in live}
            # The line itself is compared, not only the state: a comment changed while another
            # writer was busy can be marked written although the file has its earlier text.
            if shared and all(a.writeback_state == "written" and a.file_line == lines.get(a.id) for a in anns):
                db.commit()
                return
            path = _lay_path(loc, study)
            _, raw = read_lay(path)
            sha = hashlib.sha256(raw).hexdigest()
            remove = {a.file_line for a in anns if a.file_line}
            new_raw = replace_comment_lines(raw, remove, [lines[a.id] for a in live])
            if new_raw != raw:
                _atomic_write(path, new_raw, sha)
            for a in anns:
                a.file_line = lines.get(a.id)
                a.writeback_state = "written"
            st = os.stat(path)
            study.primary_mtime_ns = st.st_mtime_ns
            study.primary_sha256 = hashlib.sha256(new_raw).hexdigest()
            db.commit()
        except Exception as exc:
            db.rollback()
            for a in _load_app_annotations(db, study.id):
                if a.writeback_state != "written" or a.deleted:
                    a.writeback_state = "failed"
            db.commit()
            log.warning("comment write-back failed for study %s: %s", study.id, type(exc).__name__)
            raise WritebackError("could not write comments to study file") from exc
