"""Polling scanner for watched study locations.

Change notifications (inotify) are unreliable on SMB, NFS and EFS mounts,
so each location is walked on an interval and studies are re-read when the
.lay modification time or the .dat size changes.

Log messages never include file paths: study file names often contain
patient names.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from .formats import FormatError, open_recording, reader_for
from .layfile import LayError, read_lay
from .locations import Location
from .locks import SCANNER_LOCK_KEY, study_lock
from .config import get_settings
from .models import Annotation, Study, StudyPresence
from . import catalog, entries, video_convert  # noqa: F401  (catalog keeps the list columns)
from .safefile import StudyFile
from .video import MANIFEST_SUFFIX, DirListing, is_video, sync_videos
from .writeback import TMP_PREFIX, WritebackError, studies_awaiting_writeback, write_annotations

log = logging.getLogger("openviewer.scanner")

MAX_DEPTH = 8
MAX_ENTRIES = 1_000_000  # files and folders looked at in one location
# A temporary file of a comment write that was cut off (it holds a copy of the study's header).
_LEFTOVER = re.compile(re.escape(TMP_PREFIX) + "[0-9a-f]{16}")
LEFTOVER_SECONDS = 3600
# A study whose comments could not be written to its .lay file is retried at
# most this often, so a lasting problem (such as file permissions) does not
# flood the log.
WRITEBACK_RETRY_SECONDS = 300.0
# A comment still "pending" this long after its last change was left behind
# by an interrupted save.
PENDING_GRACE = timedelta(seconds=60)


def _walk(loc: Location, media: bool = True) -> tuple[list[str], dict[str, DirListing]]:
    """Study files under the location, and what each folder holds (for a study's video files).

    ``media=False`` leaves video files out, saving a stat call for each.
    """
    studies: list[str] = []
    dirs: dict[str, DirListing] = {}
    stack = [(loc.path, 0)]
    looked_at = 0
    while stack:
        d, depth = stack.pop()
        here = dirs[d] = DirListing()
        try:
            with os.scandir(d) as it:
                for entry in it:
                    looked_at += 1
                    if looked_at > MAX_ENTRIES:
                        log.warning("location %s: more than %d files and folders; the rest are ignored", loc.id, MAX_ENTRIES)
                        return studies, dirs
                    if entry.name.startswith("."):
                        if loc.allow_comment_writeback and _LEFTOVER.fullmatch(entry.name):
                            _remove_leftover(entry)
                        continue
                    try:
                        # Never follow symlinks: they could point outside the location.
                        if entry.is_dir(follow_symlinks=False):
                            if depth < MAX_DEPTH:
                                stack.append((entry.path, depth + 1))
                                here.subdirs.append(entry.name)
                        elif not entry.is_file(follow_symlinks=False):
                            continue
                        elif reader_for(entry.name) is not None:
                            studies.append(entry.path)
                            here.studies.append(entry.name)
                        elif media and (is_video(entry.name) or entry.name.lower().endswith(MANIFEST_SUFFIX)):
                            st = entry.stat(follow_symlinks=False)
                            kind = here.videos if is_video(entry.name) else here.manifests
                            kind[entry.name] = (st.st_size, st.st_mtime_ns)
                    except OSError:
                        continue
        except OSError:
            log.warning("location %s: directory unreadable", loc.id)
    return studies, dirs


def _remove_leftover(entry: os.DirEntry) -> None:
    try:
        if entry.is_file(follow_symlinks=False) and time.time() - entry.stat(follow_symlinks=False).st_mtime > LEFTOVER_SECONDS:
            os.unlink(entry.path)
    except OSError:
        pass


def _fingerprint(f: StudyFile) -> str:
    """Content hash for small header files; size+mtime for large data files."""
    size = f.size()
    if size <= 4 * 1024 * 1024:
        return hashlib.sha256(f.read_at(0, size)).hexdigest()
    return hashlib.sha256(f"{size}:{f.mtime_ns()}".encode()).hexdigest()


def _data_size(primary: str, aux: list[str]) -> int:
    d = os.path.dirname(primary)
    return sum(os.stat(p, follow_symlinks=False).st_size for p in (primary, *(os.path.join(d, a) for a in aux)))


def sync_file_comments(db: Session, study: Study, comments) -> None:
    """Mirror [Comments] lines not written by this app as read-only annotations."""
    existing = db.scalars(select(Annotation).where(Annotation.study_id == study.id)).all()
    # Counted: a line there more often than this app wrote it is the recorder's own as well.
    app_lines = Counter(a.file_line for a in existing if a.origin == "app" and a.file_line)
    in_file = Counter(c.raw for c in comments)
    file_rows = {a.file_line: a for a in existing if a.origin == "file"}
    seen: set[str] = set()
    changed = False
    for c in comments:
        if in_file[c.raw] <= app_lines[c.raw] or c.raw in seen:
            continue
        seen.add(c.raw)
        if c.raw not in file_rows:
            changed = True
            db.add(
                Annotation(
                    study_id=study.id, origin="file", onset=c.time, duration=c.duration,
                    text=c.text, file_line=c.raw, writeback_state="written", created_by="file",
                )
            )
    for line, a in file_rows.items():
        if line not in seen:
            changed = True
            db.delete(a)
    if changed:
        study.annotations_rev = (study.annotations_rev or 0) + 1


def scan_study(db: Session, loc: Location, path: str, study: Study | None) -> Study:
    rel = os.path.relpath(path, loc.path)
    if study is None:
        study = Study(location_id=loc.id, rel_path=rel)
        db.add(study)
        db.flush()
    with study_lock(db, study.id):
        st = os.stat(path, follow_symlinks=False)
        try:
            rec = open_recording(path, loc.path)
            aux = [os.path.basename(f) for f in rec.files[1:]]
            data_size = sum(f.size() for f in rec.sources)
            n = rec.sample_count()
        except (FormatError, OSError, UnicodeError) as exc:
            study.status = "error"
            if not math.isfinite((study.sampling_rate or 0) + (study.duration_seconds or 0)):
                study.sampling_rate, study.duration_seconds = 0.0, 0.0
            study.error = (str(exc) if isinstance(exc, FormatError) else type(exc).__name__)[:200]
            study.archived_at, study.archived_by_name = None, ""
            study.primary_mtime_ns = st.st_mtime_ns
            study.updated_at = datetime.now(timezone.utc)
            db.commit()
            return study
        p = rec.patient
        study.status = "ok"
        study.error = None
        study.archived_at, study.archived_by_name = None, ""
        study.format = rec.format_id
        study.patient_name = p.name[:200]
        study.patient_id = p.id[:100]
        study.patient_sex = p.sex[:16]
        study.birth_date = p.birth_date[:32]
        study.test_date = rec.test_date[:32]
        study.test_time = rec.test_time[:32]
        study.sampling_rate = rec.sampling_rate
        study.channel_count = len(rec.channels)
        study.duration_seconds = n / rec.sampling_rate
        study.primary_mtime_ns = st.st_mtime_ns
        study.primary_sha256 = _fingerprint(rec.sources[0])
        if study.data_size and data_size > study.data_size:
            study.last_growth_at = datetime.now(timezone.utc)
        study.data_size = data_size
        study.aux_files = aux
        study.updated_at = datetime.now(timezone.utc)
        sync_file_comments(db, study, rec.comments)
        db.commit()
    return study


def scan_location(db: Session, loc: Location) -> dict[str, int]:
    stats = {"seen": 0, "updated": 0, "errors": 0, "missing": 0}
    known = {s.rel_path: s for s in db.scalars(select(Study).where(Study.location_id == loc.id)).all()}
    found: set[str] = set()
    arrived = False  # a study was added or became readable during this scan
    settings = get_settings()
    tz_name = loc.timezone or settings.timezone
    paths, dirs = _walk(loc, settings.video_enabled)
    for path in paths:
        rel = os.path.relpath(path, loc.path)
        found.add(rel)
        stats["seen"] += 1
        study = known.get(rel)
        try:
            was_ok = study is not None and study.status == "ok"
            st = os.stat(path, follow_symlinks=False)
            unchanged = False
            # (No stage: saved by an older version during an upgrade. Read it again, once.)
            if was_ok and study.stage is not None and study.primary_mtime_ns == st.st_mtime_ns:
                # Header unchanged: only a data file may have grown (live recording).
                try:
                    data_size = _data_size(path, list(study.aux_files or []))
                except OSError:
                    data_size = -1
                unchanged = data_size == study.data_size
            if not unchanged:
                study = scan_study(db, loc, path, study)
                stats["updated"] += 1
                if study.status == "error":
                    stats["errors"] += 1
                elif not was_ok:
                    arrived = True
            if settings.video_enabled and study.status == "ok" and sync_videos(db, loc, study, path, dirs, tz_name):
                stats["videos"] = stats.get("videos", 0) + 1
        except Exception:  # keep scanning other studies
            db.rollback()
            stats["errors"] += 1
            log.exception("location %s: failed to index a study", loc.id)
    for rel, study in known.items():
        if rel in found or study.status == "missing":
            continue
        # Checked again in the database: an administrator may have relinked or
        # removed the entry since this scan read it.
        stats["missing"] += db.execute(
            update(Study).where(Study.id == study.id, Study.rel_path == rel, Study.status != "missing")
            .values(status="missing", updated_at=datetime.now(timezone.utc), archived_at=None, archived_by_name="")
        ).rowcount
    db.commit()
    # Matching is only needed when a study appeared or disappeared.
    if arrived or stats["missing"]:
        try:
            stats["moved"] = relink_moved_studies(db, loc)
        except Exception:
            db.rollback()
            log.exception("location %s: failed to match moved studies", loc.id)
    return stats


def _header_key(s: Study) -> tuple[str, ...] | None:
    """Identity of a recording from its header, or None if the header is too sparse."""
    key = (s.format, s.patient_id.strip(), s.test_date.strip(), s.test_time.strip())
    return key if all(key) else None


def _other_patient(a: Study, b: Study) -> bool:
    """Whether both headers carry a patient ID and the IDs differ."""
    x, y = a.patient_id.strip().casefold(), b.patient_id.strip().casefold()
    return bool(x and y and x != y)


def relink_moved_studies(db: Session, loc: Location) -> int:
    """Reconnect studies that were moved or renamed within a location.

    A study is identified by its path, so a move (for example from an
    in-progress folder to a completed folder once processing is done) makes
    the old entry "missing" and a new one appear. When a missing study that
    holds work done in this app (comments, a report, documents and so on, also
    after an administrator removed it from the lists) matches exactly one
    present study, the two entries are joined so the work, its authors and its
    history carry over.

    A match is the same patient ID, test date and test time in the header
    or, failing that, a comment line this app wrote into the original file.
    The same line can be in two patients' files, so it never joins studies
    whose patient IDs differ: an administrator relinks those by hand.
    Anything ambiguous is left alone.
    """
    gone = db.scalars(
        select(Study).where(Study.location_id == loc.id, Study.status == "missing", entries.has_work())
    ).all()
    if not gone:
        return 0
    present = {s.id: s for s in db.scalars(select(Study).where(Study.location_id == loc.id, Study.status == "ok"))}
    by_header: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for s in present.values():
        if (k := _header_key(s)) is not None:
            by_header[k].append(s.id)
    by_line: dict[str, set[str]] = defaultdict(set)
    for line, sid in db.execute(
        select(Annotation.file_line, Annotation.study_id)
        .join(Study, Study.id == Annotation.study_id)
        .where(Study.location_id == loc.id, Study.status == "ok", Annotation.origin == "file")
    ):
        by_line[line].add(sid)
    written: dict[str, set[str]] = defaultdict(set)
    for sid, line in db.execute(
        select(Annotation.study_id, Annotation.file_line)
        .where(Annotation.study_id.in_([g.id for g in gone]), Annotation.origin == "app",
               Annotation.deleted.is_(False), Annotation.file_line.is_not(None))
    ):
        written[sid].add(line)

    # old study id -> (new study id, matched by header)
    choice: dict[str, tuple[str, bool]] = {}
    for old in gone:
        k = _header_key(old)
        cands = by_header.get(k, []) if k is not None else []
        if len(cands) == 1:
            choice[old.id] = (cands[0], True)
        elif not cands:
            hits = set().union(*(by_line.get(line, set()) for line in written[old.id]))
            if len(hits) == 1 and not _other_patient(old, present[hit := hits.pop()]):
                choice[old.id] = (hit, False)
    claims: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    for old_id, (new_id, by_hdr) in choice.items():
        claims[new_id].append((old_id, by_hdr))
    gone_by_id = {g.id: g for g in gone}
    moved = 0
    for new_id, olds in claims.items():
        if len(olds) > 1:
            # Several old entries point at one study (for example sessions joined
            # into one recording): only an exact header match can claim it.
            olds = [o for o in olds if o[1]]
            if len(olds) != 1:
                continue
        old = gone_by_id[olds[0][0]]
        old_id = old.id
        try:
            kept = take_over(db, loc, old_id, new_id)
        except entries.EntryConflict as exc:
            log.info("location %s: study %s not matched with entry %s: %s", loc.id, old_id, new_id, exc)
            continue
        moved += 1
        log.info("location %s: study %s moved; entries %s and %s joined", loc.id, kept.id, old_id, new_id)
    return moved


def take_over(db: Session, loc: Location, old_id: str, new_id: str) -> Study:
    """Join a missing entry with the present entry for the same recording (see entries.join).

    Raises EntryConflict, changing nothing, if either has changed since it was
    chosen or if joining them would lose work.
    """
    first, second = sorted((old_id, new_id))
    with study_lock(db, first), study_lock(db, second):
        try:
            rows = entries.lock_rows(db, old_id, new_id)
            old, new = rows.get(old_id), rows.get(new_id)
            if (old is None or new is None or old.location_id != loc.id or new.location_id != loc.id
                    or old.status != "missing" or new.status != "ok"):
                raise entries.EntryConflict("One of the entries has changed. Reload and try again.")
            kept = entries.join(db, old, new)
        except Exception:
            db.rollback()
            raise
        db.commit()
    path = os.path.join(loc.path, kept.rel_path)
    try:
        scan_study(db, loc, path, kept)
    except OSError:  # gone again already; the next scan sorts it out
        db.rollback()
        return kept
    if kept.status != "ok" or kept.format != "lay-dat" or not loc.allow_comment_writeback:
        return kept
    # Processing may have rewritten the comments section: comments missing from
    # the new file are written again by the regular write-back retry.
    try:
        lines = {c.raw for c in read_lay(path, loc.path)[0].comments}
    except (LayError, OSError, UnicodeError):
        return kept
    with study_lock(db, kept.id):
        for a in db.scalars(select(Annotation).where(Annotation.study_id == kept.id, Annotation.origin == "app")):
            in_file = a.file_line is not None and a.file_line in lines
            if in_file == a.deleted:  # a kept comment is absent, or a deleted one is still there
                a.writeback_state = "pending"
        db.commit()
    return kept


def retry_writebacks(db: Session, loc: Location, last_try: dict[str, float], now: float,
                     every: float = WRITEBACK_RETRY_SECONDS) -> dict[str, int]:
    """Write comments that are not yet in their study files, retrying failures.

    ``last_try`` maps study id to the monotonic time of its last attempt.
    """
    stats = {"writeback_retried": 0, "writeback_written": 0}
    if not loc.allow_comment_writeback:
        return stats
    pending_before = datetime.now(timezone.utc) - PENDING_GRACE
    for study_id in studies_awaiting_writeback(db, loc.id, pending_before):
        # time.monotonic() starts near zero at boot: treat "never tried" as due.
        prev = last_try.get(study_id)
        if prev is not None and now - prev < every:
            continue
        last_try[study_id] = now
        study = db.get(Study, study_id)
        if study is None:
            continue
        stats["writeback_retried"] += 1
        try:
            write_annotations(db, loc, study)
        except WritebackError:
            continue  # logged by write_annotations; tried again after `every`
        stats["writeback_written"] += 1
        last_try.pop(study_id, None)
    return stats


class Scanner:
    def __init__(self, session_factory, locations: dict[str, Location], interval: float):
        self._sf = session_factory
        self._locations = locations
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_run: datetime | None = None
        self.last_stats: dict[str, dict[str, int]] = {}
        self._wake = threading.Event()
        self._writeback_tries: dict[str, float] = {}
        self._cache_swept: float | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="study-scanner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def trigger(self) -> None:
        self._wake.set()

    def run_once(self) -> None:
        with self._sf()() as db:  # expire stale presence heartbeats
            cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
            db.execute(delete(StudyPresence).where(StudyPresence.last_seen < cutoff))
            db.commit()
        stats = {}
        for loc in self._locations.values():
            with self._sf()() as db:
                try:
                    stats[loc.id] = scan_location(db, loc)
                except Exception:  # one location's trouble must not keep the others from being scanned
                    db.rollback()
                    log.exception("location %s: scan failed", loc.id)
                    stats[loc.id] = {"errors": 1}
            with self._sf()() as db:
                try:
                    stats[loc.id].update(retry_writebacks(db, loc, self._writeback_tries, time.monotonic()))
                except Exception:  # never let a retry stop the scan of other locations
                    db.rollback()
                    log.exception("location %s: comment write-back retry failed", loc.id)
        self.last_stats = stats
        self.last_run = datetime.now(timezone.utc)
        # Converted video nobody has watched for a while is removed, conversions or not.
        now = time.monotonic()
        if video_convert.enabled() and (self._cache_swept is None or now - self._cache_swept > 3600):
            self._cache_swept = now
            video_convert.evict()

    def _run(self) -> None:
        engine = self._sf().kw["bind"]
        leader_conn = None
        is_leader = False
        while not self._stop.is_set():
            try:
                if engine.dialect.name == "postgresql":
                    # Hold a session-level advisory lock on a dedicated connection so
                    # only one app instance scans; it is released if the instance dies.
                    if leader_conn is None:
                        leader_conn = engine.connect()
                        is_leader = False
                    if not is_leader:
                        is_leader = bool(
                            leader_conn.execute(
                                text("SELECT pg_try_advisory_lock(:k)"), {"k": SCANNER_LOCK_KEY}
                            ).scalar()
                        )
                        leader_conn.commit()
                    if is_leader:
                        self.run_once()
                else:
                    self.run_once()
            except Exception:
                log.exception("scan cycle failed")
                if leader_conn is not None:
                    leader_conn.close()
                    leader_conn = None
                    is_leader = False
            self._wake.wait(self._interval)
            self._wake.clear()
