"""Converting video that browsers cannot play (AVI, ASF, WMV, MPEG, ...) to MP4.

Conversion is off until ``OV_VIDEO_CONVERT_DIR`` names a writable folder and
ffmpeg is installed. A reader asks for a study's files to be converted; they
are converted one at a time in the background, and each copy is kept in that
folder and played from there. The original files are never changed.

The converted copies are patient video, so the folder needs the protection
the study folders have (see the README). Nothing in it is named after a
patient or a file: a copy is named by a hash of the study, the video and the
source file's size and time, so a changed source file gets a new copy.

What state a file is in (``ready``, ``converting``, ``failed``, ``none``) is
read from the folder, so several servers sharing it agree: a ``.queued`` or
``.lock`` marker kept fresh by the server doing the work means converting.

Source files are untrusted input for a large parser. ffmpeg is run without a
shell, with nothing but local files allowed as input, only the container
formats listed here, a time limit, a size limit and a minimal environment.
It is handed the source as an open file, not a path, so the file's name (often
the patient's) never appears in a process list or in ffmpeg's messages, and a
link put in the file's place is not followed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import resource
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import get_settings
from .safefile import open_regular

log = logging.getLogger("openviewer.video.convert")

VERSION = 1  # bump to convert every file again (e.g. after changing the ffmpeg settings)
# Containers ffmpeg may read. Their demuxers are the only ones a source file can reach.
INPUT_FORMATS = "avi,asf,mpeg,mpegts,mpegvideo,mov,matroska"
MAX_HEIGHT = 720
BEAT_S = 10.0  # how often the markers of work in hand are refreshed
STALE_S = 90.0  # a marker older than this was left by a server that stopped
FAILED_KEEP_S = 7 * 86400
FFMPEG_MEMORY = 4 * 1024 ** 3
MAX_QUEUE = 2000


@dataclass(frozen=True)
class Source:
    """One file to convert. ``key`` names its copy in the cache; nothing in it identifies a patient."""

    key: str
    path: str  # absolute, already checked to be inside its location
    study_id: str
    video_id: str
    root: str | None = None  # the location's folder, which the file must be in


def cache_key(location_id: str, study_id: str, video_id: str, size: int, mtime_ns: int) -> str:
    doc = json.dumps([VERSION, location_id, study_id, video_id, size, mtime_ns], separators=(",", ":"))
    return hashlib.sha256(doc.encode()).hexdigest()[:40]


def ffmpeg_path() -> str | None:
    return shutil.which(get_settings().video_ffmpeg)


def enabled() -> bool:
    """Conversion is set up: a cache folder that can be written to, and ffmpeg."""
    s = get_settings()
    if not (s.video_enabled and s.video_convert_dir):
        return False
    return os.path.isdir(s.video_convert_dir) and os.access(s.video_convert_dir, os.W_OK | os.X_OK) and ffmpeg_path() is not None


def _file(key: str, suffix: str) -> str:
    return os.path.join(get_settings().video_convert_dir, key + suffix)


def output_path(key: str) -> str:
    return _file(key, ".mp4")


def _fresh(path: str) -> bool:
    try:
        return time.time() - os.stat(path).st_mtime < STALE_S
    except OSError:
        return False


def _mark(path: str) -> None:
    """Create or refresh a marker file."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        os.utime(path)
    except OSError:
        pass


def _remove(*paths: str) -> None:
    for path in paths:
        try:
            os.unlink(path)
        except OSError:
            pass


def state(key: str) -> str:
    """ready | converting | failed | none"""
    if os.path.isfile(output_path(key)):
        return "ready"
    if _fresh(_file(key, ".lock")) or _fresh(_file(key, ".queued")):
        return "converting"
    return "failed" if os.path.isfile(_file(key, ".failed")) else "none"


def touch(key: str) -> None:
    """Note that a copy was watched, so the least recently watched ones are the first to go."""
    try:
        os.utime(output_path(key))
    except OSError:
        pass


# ---------------------------------------------------------------- the conversion itself


def _env() -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "LC_ALL": "C"}


def _command(ffmpeg: str, src: str, dst: str) -> list[str]:
    s = get_settings()
    nice = shutil.which("nice")
    return [
        *([nice, "-n", "10"] if nice else []),
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-protocol_whitelist", "file", "-format_whitelist", INPUT_FORMATS,
        "-i", src,
        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
        "-map_metadata", "-1", "-map_chapters", "-1",  # titles and comments can name the patient
        "-t", str(int(s.video_convert_max_hours * 3600)),
        "-vf", f"scale=-2:'2*trunc(min({MAX_HEIGHT},ih)/2)'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p", "-g", "60",
        "-c:a", "aac", "-b:a", "64k", "-ac", "1",
        "-threads", str(s.video_convert_threads),
        "-movflags", "+faststart", "-fs", str(int(s.video_convert_max_file_gb * 1024 ** 3)),
        "-f", "mp4", dst,
    ]


def _limit_memory(proc: subprocess.Popen) -> None:
    """A crafted file must cost its own conversion, not the server's memory."""
    try:
        resource.prlimit(proc.pid, resource.RLIMIT_AS, (FFMPEG_MEMORY, FFMPEG_MEMORY))
    except (AttributeError, OSError, ValueError):
        pass  # not available here, or it has already ended


def _probe_created(fd: int) -> datetime | None:
    """When the source file says it was recorded, if it says.

    With a zone where the file gives one (ASF and QuickTime times are UTC);
    without, it is the recorder's local time (AVI).
    """
    ffprobe = shutil.which("ffprobe", path=os.path.dirname(ffmpeg_path() or "") or None) or shutil.which("ffprobe")
    if ffprobe is None:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", INPUT_FORMATS,
             "-show_entries", "format_tags=creation_time", "-of", "json", f"/dev/fd/{fd}"],
            capture_output=True, timeout=60, env=_env(), stdin=subprocess.DEVNULL, check=False, pass_fds=(fd,),
        ).stdout
        tags = {str(k).lower(): v for k, v in (json.loads(out).get("format", {}).get("tags", {}) or {}).items()}
        text = str(tags.get("creation_time") or "").strip()
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return None
    return when if 1990 <= when.year <= datetime.now(timezone.utc).year + 1 else None


def _beat(lock: str) -> None:
    _mark(lock)
    for key in list(_queued):
        _mark(_file(key, ".queued"))


def convert(src: Source) -> tuple[bool, datetime | None]:
    """Convert one file now. Returns (it worked, the recording time found in the source).

    Safe with several servers sharing the cache folder: only one of them
    converts a given file, and a copy appears in the cache complete or not at
    all.
    """
    s = get_settings()
    ffmpeg = ffmpeg_path()
    out, part, lock, failed = output_path(src.key), _file(src.key, ".part"), _file(src.key, ".lock"), _file(src.key, ".failed")
    if ffmpeg is None or os.path.isfile(out):
        return os.path.isfile(out), None
    if os.path.exists(lock):
        if _fresh(lock):
            return False, None  # another server is converting it
        _remove(lock)
    try:
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError:
        return False, None
    ok, created, proc, fd = False, None, None, -1
    started = time.monotonic()
    try:
        _remove(part, failed)
        fd = open_regular(src.path, src.root)
        created = _probe_created(fd)
        # The copy is patient video: readable by this service only.
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        proc = subprocess.Popen(_command(ffmpeg, f"/dev/fd/{fd}", part), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=_env(), cwd=s.video_convert_dir, pass_fds=(fd,))
        _limit_memory(proc)
        code = None
        while code is None:
            try:
                code = proc.wait(timeout=BEAT_S)
            except subprocess.TimeoutExpired:
                if time.monotonic() - started > s.video_convert_timeout_seconds:
                    proc.kill()
                    proc.wait()
                    log.warning("video %s of study %s: conversion stopped at the time limit", src.video_id, src.study_id)
                    break
                _beat(lock)
        ok = code == 0 and os.path.getsize(part) > 1024
        if ok:
            os.replace(part, out)
        if code is not None:
            log.info("video %s of study %s: conversion %s in %.0f s", src.video_id, src.study_id,
                     "finished" if ok else f"failed (ffmpeg exit {code})", time.monotonic() - started)
    except OSError as exc:
        log.warning("video %s of study %s: conversion failed: %s", src.video_id, src.study_id, type(exc).__name__)
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        if fd >= 0:
            os.close(fd)
        if not ok:
            _remove(part)
            _mark(failed)
        _remove(lock)
    if ok:
        evict()
    return ok, created


def evict() -> int:
    """Keep the cache within its size and age limits; the least recently watched copies go first. Returns files removed."""
    s = get_settings()
    now = time.time()
    copies, removed = [], 0
    try:
        entries = list(os.scandir(s.video_convert_dir))
    except OSError:
        return 0
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        age = now - st.st_mtime
        if e.name.endswith(".mp4"):
            copies.append((st.st_mtime, st.st_size, e.path))
        elif (e.name.endswith((".part", ".lock", ".queued")) and age > 10 * STALE_S) or (e.name.endswith(".failed") and age > FAILED_KEEP_S):
            # Left behind by a server that stopped; a failure is remembered for a week.
            _remove(e.path)
            removed += 1
    copies.sort()
    total = sum(size for _, size, _ in copies)
    limit = s.video_convert_cache_gb * 1024 ** 3
    oldest = now - s.video_convert_keep_days * 86400
    for mtime, size, path in copies:
        if total <= limit and mtime >= oldest:
            break
        try:
            os.unlink(path)
            removed += 1
            total -= size
        except OSError:
            pass
    return removed


# ---------------------------------------------------------------- the queue

_jobs: queue.Queue = queue.Queue()
_queued: set[str] = set()  # keys this server has yet to finish
_worker: threading.Thread | None = None
_lock = threading.Lock()


def enqueue(src: Source, done=None) -> bool:
    """Queue a file for conversion. ``done(src, ok, created)`` is called from the worker thread afterwards.

    False if it is already converted, being converted or queued, or the queue is full.
    """
    global _worker
    with _lock:
        if src.key in _queued or len(_queued) >= MAX_QUEUE or state(src.key) in ("ready", "converting"):
            return False
        _remove(_file(src.key, ".failed"))  # asked for again: try again
        _mark(_file(src.key, ".queued"))
        _queued.add(src.key)
        _jobs.put((src, done))
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name="video-convert", daemon=True)
            _worker.start()
    return True


def _run() -> None:
    global _worker
    while True:
        with _lock:
            try:
                src, done = _jobs.get_nowait()
            except queue.Empty:
                _worker = None
                return
        ok, created = False, None
        try:
            _beat(_file(src.key, ".queued"))
            ok, created = convert(src)
        except Exception:  # the worker must outlive any one file
            log.exception("video %s of study %s: conversion failed", src.video_id, src.study_id)
        try:
            if done is not None:
                done(src, ok, created)
        except Exception:
            log.exception("video %s of study %s: could not record the conversion", src.video_id, src.study_id)
        finally:
            _queued.discard(src.key)
            _remove(_file(src.key, ".queued"))


def wait_idle(timeout: float = 120.0) -> bool:
    """For tests: wait until this server has nothing queued or being converted."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not _queued:
            return True
        time.sleep(0.05)
    return False
