"""Video recorded with a study: finding the files and placing them on the EEG timeline.

Which files belong to a study (all inside the study's own folder, never
followed through symlinks):

* ``<study>.video.json`` next to the study file lists them explicitly;
* files in the study's folder whose name starts with the study's name, or
  every video there when the folder holds a single study;
* files in a sub-folder named after the study (``<study>``, ``<study>_video``)
  or, for a single-study folder, ``video`` / ``videos``.

When each file starts, first match wins: the index file, a date and time in
the file name, the recording time stored inside the file. A reader's saved
alignment overrides all of them.

MP4 and WebM are served as they are: browsers play them. Other video types
are placed on the timeline the same way, and can be converted to MP4 on
request where that is set up (``video_convert``); otherwise they are counted
so the UI can say why they are not offered.

Video files are untrusted input: headers are parsed with bounds on every
size, and nothing here logs a file name (they often contain patient names).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import struct
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from .formats import FormatError, open_recording
from .formats.base import parse_date
from .locations import Location
from .models import Study, StudyVideo
from .safefile import open_regular

log = logging.getLogger("openviewer.video")

PLAYABLE = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm"}
# Recognised as video, but browsers cannot play them; these need converting.
OTHER = frozenset({".avi", ".asf", ".wmv", ".mpg", ".mpeg", ".mov", ".mkv", ".m2t", ".m2ts"})
MANIFEST_SUFFIX = ".video.json"
MANIFEST_MAX_BYTES = 1024 * 1024
MAX_VIDEOS = 5000  # per study
INDEX_VERSION = 2  # bump to make every study's videos be read again

_MP4_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)
_WEBM_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
_BOX_LIMIT = 4096
_WEBM_HEAD = 256 * 1024


def is_video(name: str) -> bool:
    ext = os.path.splitext(name)[1].lower()
    return ext in PLAYABLE or ext in OTHER


def content_type(name: str) -> str | None:
    return PLAYABLE.get(os.path.splitext(name)[1].lower())


def zone(name: str) -> ZoneInfo | None:
    """The named time zone; None for "" (the server's own zone). Raises ValueError if unknown."""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise ValueError(f"unknown time zone {name!r}") from exc


# ---------------------------------------------------------------- file headers


@dataclass
class Probe:
    status: str = "unreadable"  # ok | incomplete | unreadable
    duration: float | None = None
    created: datetime | None = None  # UTC, from the file's own metadata
    codec: str = ""


def _plausible(d: datetime) -> datetime | None:
    return d if 1990 <= d.year and d <= datetime.now(timezone.utc) + timedelta(days=2) else None


def _boxes(fh, start: int, end: int):
    """(type, payload start, payload end) of each MP4 box in [start, end)."""
    pos = start
    for _ in range(_BOX_LIMIT):
        if pos + 8 > end:
            return
        fh.seek(pos)
        head = fh.read(8)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head)
        hlen = 8
        if size == 1:
            big = fh.read(8)
            if len(big) < 8:
                return
            size, hlen = struct.unpack(">Q", big)[0], 16
        elif size == 0:
            size = end - pos
        if size < hlen or pos + size > end:
            return
        yield kind, pos + hlen, pos + size
        pos += size


def _find(fh, start: int, end: int, kind: bytes) -> tuple[int, int] | None:
    return next(((a, b) for k, a, b in _boxes(fh, start, end) if k == kind), None)


def _read(fh, pos: int, n: int) -> bytes:
    fh.seek(pos)
    return fh.read(n)


def _video_codec(fh, a: int, b: int) -> str:
    """Sample format of a ``trak`` box if it is a video track, else ""."""
    mdia = _find(fh, a, b, b"mdia")
    if not mdia:
        return ""
    hdlr = _find(fh, *mdia, b"hdlr")
    if not hdlr or _read(fh, hdlr[0] + 8, 4) != b"vide":
        return ""
    minf = _find(fh, *mdia, b"minf")
    stbl = _find(fh, *minf, b"stbl") if minf else None
    stsd = _find(fh, *stbl, b"stsd") if stbl else None
    if not stsd:
        return "?"
    fourcc = _read(fh, stsd[0] + 12, 4)
    return "".join(chr(c) for c in fourcc if 48 <= c < 123).lower()[:8] or "?"


def probe_mp4(path: str, root: str | None = None) -> Probe:
    out = Probe()
    with os.fdopen(open_regular(path, root), "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        top = list(_boxes(fh, 0, size))
        if not top or top[0][0] not in (b"ftyp", b"styp"):
            return out
        moov = next(((a, b) for k, a, b in top if k == b"moov"), None)
        if moov is None:
            out.status = "incomplete"  # still being recorded, or cut short
            return out
        mvhd = _find(fh, *moov, b"mvhd")
        if not mvhd:
            return out
        body = _read(fh, mvhd[0], 32)
        if len(body) < 20:
            return out
        if body[0] == 1:
            if len(body) < 32:
                return out
            created, _mod, scale, dur = struct.unpack(">QQIQ", body[4:32])
            unset = 0xFFFFFFFFFFFFFFFF
        else:
            created, _mod, scale, dur = struct.unpack(">IIII", body[4:20])
            unset = 0xFFFFFFFF
        if scale and 0 < dur < unset:
            out.duration = dur / scale
        elif scale and (mvex := _find(fh, *moov, b"mvex")) and (mehd := _find(fh, *mvex, b"mehd")):
            m = _read(fh, mehd[0], 12)  # fragmented file: the length is here, if anywhere
            frag = struct.unpack(">Q", m[4:12])[0] if m[:1] == b"\x01" and len(m) >= 12 else (
                struct.unpack(">I", m[4:8])[0] if len(m) >= 8 else 0)
            if frag:
                out.duration = frag / scale
        if out.duration is not None and not 0 < out.duration < 30 * 86400:
            out.duration = None
        if created and created < 2**36:
            out.created = _plausible(_MP4_EPOCH + timedelta(seconds=created))
        for kind, a, b in _boxes(fh, *moov):
            if kind == b"trak" and (codec := _video_codec(fh, a, b)):
                out.codec = codec
                out.status = "ok"
                break
    return out


def _vint(buf: bytes, pos: int, strip: bool) -> tuple[int, int] | None:
    """An EBML variable-length integer at ``pos``: (value, length). Sizes drop the length marker."""
    if pos >= len(buf) or buf[pos] == 0:
        return None
    n = 9 - buf[pos].bit_length()
    if pos + n > len(buf):
        return None
    v = int.from_bytes(buf[pos:pos + n], "big")
    if strip:
        v &= (1 << (7 * n)) - 1
        if v == (1 << (7 * n)) - 1:
            v = -1  # unknown size
    return v, n


def _ebml(buf: bytes, start: int, end: int):
    """(id, payload start, payload end, complete) of each element in buf[start:end]."""
    pos = start
    for _ in range(_BOX_LIMIT):
        eid = _vint(buf, pos, False)
        if eid is None:
            return
        size = _vint(buf, pos + eid[1], True)
        if size is None:
            return
        a = pos + eid[1] + size[1]
        b = end if size[0] < 0 else a + size[0]
        yield eid[0], a, min(b, end), b <= end
        if b > end:
            return
        pos = b


def probe_webm(path: str, root: str | None = None) -> Probe:
    out = Probe()
    with os.fdopen(open_regular(path, root), "rb") as fh:
        buf = fh.read(_WEBM_HEAD)
    if buf[:4] != b"\x1a\x45\xdf\xa3":
        return out
    seg = next(((a, b) for eid, a, b, _ in _ebml(buf, 0, len(buf)) if eid == 0x18538067), None)
    if seg is None:
        return out
    scale, dur = 1_000_000, None
    for eid, a, b, whole in _ebml(buf, *seg):
        if eid == 0x1F43B675:  # first cluster: the headers are over
            break
        if not whole:
            break
        if eid == 0x1549A966:  # Info
            for cid, ca, cb, ok in _ebml(buf, a, b):
                if not ok:
                    break
                if cid == 0x2AD7B1 and 0 < cb - ca <= 8:
                    scale = int.from_bytes(buf[ca:cb], "big") or scale
                elif cid == 0x4489 and cb - ca in (4, 8):
                    dur = struct.unpack(">f" if cb - ca == 4 else ">d", buf[ca:cb])[0]
                elif cid == 0x4461 and cb - ca == 8:
                    ns = int.from_bytes(buf[ca:cb], "big", signed=True)
                    if abs(ns) < 2**62:
                        out.created = _plausible(_WEBM_EPOCH + timedelta(microseconds=ns // 1000))
        elif eid == 0x1654AE6B:  # Tracks
            for cid, ca, cb, ok in _ebml(buf, a, b):
                if cid != 0xAE or not ok:
                    continue
                kind, codec = 0, ""
                for tid, ta, tb, tok in _ebml(buf, ca, cb):
                    if tid == 0x83 and tok and tb - ta == 1:
                        kind = buf[ta]
                    elif tid == 0x86 and tok:
                        codec = buf[ta:tb].decode("ascii", "replace")
                if kind == 1 and not out.codec:
                    out.codec = re.sub(r"[^a-z0-9]", "", codec.lower().removeprefix("v_"))[:8] or "?"
                    out.status = "ok"
    if dur is not None and dur == dur and 0 < dur * scale / 1e9 < 30 * 86400:
        out.duration = dur * scale / 1e9
    return out


def probe(path: str, root: str | None = None) -> Probe:
    """What the file's own header says. Never raises for a bad file, or one outside ``root``."""
    try:
        return probe_webm(path, root) if path.lower().endswith(".webm") else probe_mp4(path, root)
    except (OSError, struct.error, ValueError, OverflowError):
        return Probe()


# ------------------------------------------------------------------ start times

_STAMP = re.compile(
    r"(?<!\d)(\d{4})[-_.]?(\d{2})[-_.]?(\d{2})[ T_.-]?(\d{2})[-_.:h]?(\d{2})[-_.:m]?(\d{2})(?:[.,](\d{1,3}))?(?!\d)"
)


def time_from_name(name: str, stem: str) -> datetime | None:
    """A local date and time written in a video's file name, e.g. ``2026-12-15_14-30-00``.

    The study's own name is skipped first: a date in it is the study's, not this file's.
    """
    base = os.path.splitext(os.path.basename(name))[0]
    if stem and base.lower().startswith(stem.lower()):
        base = base[len(stem):]
    for m in _STAMP.finditer(base):
        y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
        try:
            dt = datetime(y, mo, d, h, mi, s, int((m[7] or "0").ljust(3, "0")) * 1000)
        except ValueError:
            continue
        if 1990 <= y <= 2100:
            return dt
    return None


@dataclass
class ManifestEntry:
    start: datetime | None = None  # local time
    offset: float | None = None  # seconds from the start of the recording
    camera: str = ""


def _clean_label(v) -> str:
    return re.sub(r"[^\w .#()+-]", "", str(v or ""))[:40].strip()


def read_manifest(path: str, tz: ZoneInfo | None, root: str | None = None) -> dict[str, ManifestEntry]:
    """Entries of a ``<study>.video.json`` index, by file path relative to the study's folder.

    Anything malformed is skipped rather than trusted.
    """
    try:
        with os.fdopen(open_regular(path, root), "rb") as fh:
            raw = fh.read(MANIFEST_MAX_BYTES + 1)
        if len(raw) > MANIFEST_MAX_BYTES:
            return {}
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return {}
    items = data.get("videos") if isinstance(data, dict) else data
    out: dict[str, ManifestEntry] = {}
    if not isinstance(items, list):
        return out
    for it in items[:MAX_VIDEOS]:
        if not isinstance(it, dict) or not isinstance(it.get("file"), str):
            continue
        name = it["file"].replace("\\", "/").strip()
        parts = name.split("/")
        if not name or len(name) > 300 or name.startswith("/") or any(p in ("", ".", "..") or p.startswith(".") for p in parts):
            continue
        e = ManifestEntry(camera=_clean_label(it.get("camera")))
        start, offset = it.get("start"), it.get("offset")
        if isinstance(start, str):
            try:
                dt = datetime.fromisoformat(start.strip().replace("Z", "+00:00"))
            except ValueError:
                dt = None
            if dt is not None and dt.tzinfo is not None:
                try:
                    dt = dt.astimezone(tz).replace(tzinfo=None)
                except (OverflowError, ValueError):  # at the very ends of the calendar
                    dt = None
            e.start = dt
        if isinstance(offset, (int, float)) and not isinstance(offset, bool) and abs(offset) < 60 * 86400:
            e.offset = float(offset)
        out[name] = e
    return out


class Timeline:
    """Local date and time -> seconds from the start of the recording.

    Built from the recording's clock sync points ([SampleTimes]) or its start
    time. Clock times are seconds since midnight of the test date and may run
    past 24 h; a recording paused and resumed has a jump in them.
    """

    def __init__(self, test_date: str, test_time: str, sample_times: list, rate: float, duration: float):
        self.day = parse_date(test_date)
        self.duration = max(0.0, duration)
        self.points: list[tuple[float, float]] = []  # (elapsed s, clock s)
        if sample_times and rate:
            for sample, clock in sample_times:
                e = sample / rate
                if self.points:
                    pe, pc = self.points[-1]
                    expected = pc + (e - pe)
                    if clock < expected:  # a time of day that has passed midnight; ahead of it is a pause, however long
                        clock += 86400 * round((expected - clock) / 86400)
                    if clock < pc or e <= pe:
                        continue
                self.points.append((e, float(clock)))
        else:
            m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?", test_time or "")
            if m:
                self.points.append((0.0, int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3] or 0)))
        self._clocks = [c for _, c in self.points]  # never falls, so it can be searched

    def elapsed(self, when: datetime) -> float | None:
        if not self.points:
            return None
        e0, c0 = self.points[0]
        if self.day is not None:
            w = (when - self.day).total_seconds()
        else:  # no usable test date: go by the time of day
            w = when.hour * 3600 + when.minute * 60 + when.second + when.microsecond / 1e6
            while w < c0 - 3600:
                w += 86400
        out = self.at_clock(w)
        # A file dated a day or more away from the recording is not part of it.
        return out if -86400 < out < self.duration + 86400 else None

    def at_clock(self, w: float) -> float:
        """Seconds from the start of the recording at a clock time (seconds since midnight of the test date)."""
        e0, c0 = self.points[0]
        i = bisect_right(self._clocks, w) - 1
        if i < 0:
            return e0 + (w - c0)
        out = self.points[i][0] + (w - self.points[i][1])
        if i + 1 < len(self.points):
            out = min(out, self.points[i + 1][0])  # inside a pause
        return out


# ------------------------------------------------------------------- discovery


@dataclass
class DirListing:
    """What one folder holds, as seen by the scanner's walk (no symlinks)."""

    studies: list[str] = field(default_factory=list)  # study file names
    videos: dict[str, tuple[int, int]] = field(default_factory=dict)  # name -> (size, mtime ns)
    manifests: dict[str, tuple[int, int]] = field(default_factory=dict)
    subdirs: list[str] = field(default_factory=list)


def _own_prefix(name: str, stem: str) -> bool:
    """``name`` starts with the study's name and the next character does not continue it."""
    n, s = name.lower(), stem.lower()
    return n.startswith(s) and not n[len(s):len(s) + 1].isalnum()


def files_for(study_path: str, dirs: dict[str, DirListing]) -> tuple[dict[str, tuple[int, int]], tuple[str, tuple[int, int]] | None]:
    """A study's video files as {path relative to its folder: (size, mtime ns)}, and its index file."""
    d, base = os.path.split(study_path)
    stem = os.path.splitext(base)[0]
    here = dirs.get(d)
    if here is None:
        return {}, None
    alone = len({os.path.splitext(s)[0].lower() for s in here.studies}) <= 1
    found: dict[str, tuple[int, int]] = {n: v for n, v in here.videos.items() if alone or _own_prefix(n, stem)}
    wanted = {stem.lower(), f"{stem}_video".lower(), f"{stem}-video".lower(), f"{stem}.video".lower(),
              f"{stem}_videos".lower(), f"{stem} video".lower()}
    if alone:
        wanted |= {"video", "videos"}
    for sub in here.subdirs:
        if sub.lower() in wanted and (inner := dirs.get(os.path.join(d, sub))):
            found.update({f"{sub}/{n}": v for n, v in inner.videos.items()})
    mname = next((m for m in here.manifests if m.lower() == (stem + MANIFEST_SUFFIX).lower()), None)
    return found, ((mname, here.manifests[mname]) if mname else None)


def _lookup(d: str, rel: str, dirs: dict[str, DirListing]) -> tuple[int, int] | None:
    """A file named by an index file, if the walk saw it under the study's folder."""
    *folders, name = rel.split("/")
    listing = dirs.get(os.path.join(d, *folders) if folders else d)
    return listing.videos.get(name) if listing else None


def signature(files: dict, manifest, study: Study, tz_name: str) -> str:
    doc = [INDEX_VERSION, sorted((n, *v) for n, v in files.items()), manifest, study.primary_sha256, tz_name]
    return hashlib.sha256(json.dumps(doc, separators=(",", ":")).encode()).hexdigest()


def sync_videos(db: Session, loc: Location, study: Study, study_path: str, dirs: dict[str, DirListing], tz_name: str) -> bool:
    """Bring the study's video rows in line with the files on disk. True if anything was re-read."""
    files, manifest = files_for(study_path, dirs)
    d = os.path.dirname(study_path)
    tz = zone(tz_name)
    entries: dict[str, ManifestEntry] = {}
    if manifest is not None:
        entries = read_manifest(os.path.join(d, manifest[0]), tz, loc.path)
        for rel in entries:  # an index may name files outside the naming rules
            if rel not in files and is_video(rel) and (st := _lookup(d, rel, dirs)) is not None:
                files[rel] = st
    sig = signature(files, manifest, study, tz_name)
    if sig == (study.video_sig or ""):
        return False
    rows = {v.name: v for v in db.scalars(select(StudyVideo).where(StudyVideo.study_id == study.id))}
    if not files and not rows:
        study.video_sig, study.video_count = sig, 0
        db.commit()
        return False

    timeline = None
    try:
        rec = open_recording(study_path, loc.path)
        timeline = Timeline(rec.test_date, rec.test_time, rec.sample_times, rec.sampling_rate, study.duration_seconds or 0)
    except (FormatError, OSError, UnicodeError):
        pass
    stem = os.path.splitext(os.path.basename(study_path))[0]
    names = sorted(files)[:MAX_VIDEOS]
    if len(files) > MAX_VIDEOS:
        log.warning("study %s: more than %d video files; the rest are ignored", study.id, MAX_VIDEOS)
    for name, row in rows.items():
        if name not in files:
            db.delete(row)
    playable = [n for n in names if content_type(n)]
    for name in names:
        size, mtime = files[name]
        row = rows.get(name)
        if row is None:
            row = rows[name] = StudyVideo(study_id=study.id, name=name)
            db.add(row)
        if content_type(name) is None:
            if row.size != size or row.mtime_ns != mtime or row.status != "unsupported":
                # A new file: what a conversion of the old one found no longer holds.
                row.duration, row.codec, row.meta_created = None, "", None
            row.status, row.size, row.mtime_ns = "unsupported", size, mtime
        elif row.size != size or row.mtime_ns != mtime or row.status in (None, "", "unsupported"):
            path = os.path.join(d, *name.split("/"))
            p = probe(path, loc.path)
            row.status, row.duration, row.codec, row.meta_created = p.status, p.duration, p.codec, p.created
            row.size, row.mtime_ns = size, mtime
        entry = entries.get(name)
        row.camera = entry.camera if entry else ""
        start, source = None, ""
        if entry is not None and entry.offset is not None:
            start, source = entry.offset, "index"
        elif entry is not None and entry.start is not None and timeline is not None:
            start, source = timeline.elapsed(entry.start), "index"
        if start is None and timeline is not None and (named := time_from_name(name, stem)) is not None:
            start, source = timeline.elapsed(named), "name"
        if start is None and timeline is not None and row.meta_created is not None:
            created = row.meta_created if row.meta_created.tzinfo else row.meta_created.replace(tzinfo=timezone.utc)
            start, source = timeline.elapsed(created.astimezone(tz).replace(tzinfo=None)), "metadata"
        if start is None and (len(playable) == 1 if content_type(name) else len(names) == 1):
            start, source = 0.0, "assumed"  # a study's only video: taken to start with the recording
        row.detected_start = start
        row.start_source = source if start is not None else ""
    study.video_count = sum(1 for n in playable if rows[n].status == "ok")
    study.video_sig = sig
    db.commit()
    return True


def effective_start(v: StudyVideo) -> float | None:
    return v.manual_start if v.manual_start is not None else v.detected_start


def start_from_metadata(loc: Location, study: Study, created: datetime, tz_name: str) -> float | None:
    """Where a file recorded at ``created`` (UTC) starts, in seconds from the start of the recording."""
    path = os.path.join(loc.path, study.rel_path)
    try:
        rec = open_recording(path, loc.path)
        timeline = Timeline(rec.test_date, rec.test_time, rec.sample_times, rec.sampling_rate, study.duration_seconds or 0)
        created = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
        return timeline.elapsed(created.astimezone(zone(tz_name)).replace(tzinfo=None))
    except (FormatError, OSError, UnicodeError, ValueError):
        return None
