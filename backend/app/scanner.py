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
import os
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from .datfile import sample_count
from .layfile import LayError, dat_path_for, read_lay
from .locations import Location
from .locks import SCANNER_LOCK_KEY, study_lock
from .models import Annotation, Study, StudyPresence

log = logging.getLogger("openviewer.scanner")

MAX_DEPTH = 8


def _iter_lay_files(loc: Location):
    stack = [(loc.path, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            with os.scandir(d) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    try:
                        # Never follow symlinks: they could point outside the location.
                        if entry.is_dir(follow_symlinks=False):
                            if depth < MAX_DEPTH:
                                stack.append((entry.path, depth + 1))
                        elif entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(".lay"):
                            yield entry.path
                    except OSError:
                        continue
        except OSError:
            log.warning("location %s: directory unreadable", loc.id)


def _patient_name(p: dict[str, str]) -> str:
    last = p.get("Last", "").strip()
    first = " ".join(x for x in (p.get("First", "").strip(), p.get("MI", "").strip()) if x)
    return ", ".join(x for x in (last, first) if x)


def sync_file_comments(db: Session, study: Study, comments) -> None:
    """Mirror [Comments] lines not written by this app as read-only annotations."""
    existing = db.scalars(select(Annotation).where(Annotation.study_id == study.id)).all()
    app_lines = {a.file_line for a in existing if a.origin == "app" and a.file_line}
    file_rows = {a.file_line: a for a in existing if a.origin == "file"}
    seen: set[str] = set()
    changed = False
    for c in comments:
        if c.raw in app_lines or c.raw in seen:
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


def scan_study(db: Session, loc: Location, lay_path: str, study: Study | None) -> Study:
    rel = os.path.relpath(lay_path, loc.path)
    if study is None:
        study = Study(location_id=loc.id, rel_path=rel)
        db.add(study)
        db.flush()
    with study_lock(db, study.id):
        st = os.stat(lay_path)
        try:
            info, raw = read_lay(lay_path)
            dat = dat_path_for(lay_path, info)
            if not loc.contains(dat) or os.path.islink(dat):
                raise LayError("data file outside location")
            dat_size = os.path.getsize(dat)
            n = sample_count(dat, info)
        except (LayError, OSError, UnicodeError) as exc:
            study.status = "error"
            study.error = (str(exc) if isinstance(exc, LayError) else type(exc).__name__)[:200]
            study.lay_mtime_ns = st.st_mtime_ns
            study.updated_at = datetime.now(timezone.utc)
            db.commit()
            return study
        p = info.patient
        study.status = "ok"
        study.error = None
        study.patient_name = _patient_name(p)[:200]
        study.patient_id = p.get("ID", "")[:100]
        study.patient_sex = p.get("Sex", "")[:16]
        study.birth_date = p.get("BirthDate", "")[:32]
        study.test_date = p.get("TestDate", "")[:32]
        study.test_time = p.get("TestTime", "")[:32]
        study.sampling_rate = info.sampling_rate
        study.channel_count = info.waveform_count
        study.duration_seconds = n / info.sampling_rate
        study.lay_mtime_ns = st.st_mtime_ns
        study.lay_sha256 = hashlib.sha256(raw).hexdigest()
        if study.dat_size and dat_size > study.dat_size:
            study.last_growth_at = datetime.now(timezone.utc)
        study.dat_size = dat_size
        study.dat_filename = info.dat_filename
        study.updated_at = datetime.now(timezone.utc)
        sync_file_comments(db, study, info.comments)
        db.commit()
    return study


def scan_location(db: Session, loc: Location) -> dict[str, int]:
    stats = {"seen": 0, "updated": 0, "errors": 0, "missing": 0}
    known = {s.rel_path: s for s in db.scalars(select(Study).where(Study.location_id == loc.id)).all()}
    found: set[str] = set()
    for lay_path in _iter_lay_files(loc):
        rel = os.path.relpath(lay_path, loc.path)
        found.add(rel)
        stats["seen"] += 1
        study = known.get(rel)
        try:
            st = os.stat(lay_path)
            if study is not None and study.status == "ok" and study.lay_mtime_ns == st.st_mtime_ns:
                # .lay unchanged: only the data file may have grown (live recording).
                try:
                    dat_size = os.path.getsize(os.path.join(os.path.dirname(lay_path), study.dat_filename))
                except OSError:
                    dat_size = -1
                if dat_size == study.dat_size:
                    continue
            study = scan_study(db, loc, lay_path, study)
            stats["updated"] += 1
            if study.status == "error":
                stats["errors"] += 1
        except Exception:  # keep scanning other studies
            db.rollback()
            stats["errors"] += 1
            log.exception("location %s: failed to index a study", loc.id)
    for rel, study in known.items():
        if rel not in found and study.status != "missing":
            study.status = "missing"
            study.updated_at = datetime.now(timezone.utc)
            stats["missing"] += 1
    db.commit()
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
                stats[loc.id] = scan_location(db, loc)
        self.last_stats = stats
        self.last_run = datetime.now(timezone.utc)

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
