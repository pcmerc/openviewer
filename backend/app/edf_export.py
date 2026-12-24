"""Write a segment of a recording as EDF+ (continuous, "EDF+C").

Specification: https://www.edfplus.info/specs/edfplus.html

The signals are exported as recorded (no montage, no filters), one signal per
channel, plus an "EDF Annotations" signal with the study's comments. With
``anonymize`` the patient and recording identification and the start date and
time are replaced with the placeholders the specification defines.

Data is read twice, a minute at a time (first for each channel's range, then
to write it), so memory use does not grow with the length of the segment.
"""

from __future__ import annotations

import math
import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .eeg import display_label, is_eeg
from .formats import Recording
from .limits import MAX_ANALYSIS_VALUES

CHUNK_SECONDS = 60.0
_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_DATE_FORMATS = ("%m/%d/%Y", "%Y-%m-%d", "%d.%m.%y", "%d.%m.%Y", "%m/%d/%y", "%Y%m%d")
_TAL_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class ExportError(ValueError):
    """The segment cannot be exported. The message contains no PHI."""


@dataclass
class ExportComment:
    onset: float  # seconds from the start of the recording
    duration: float
    text: str


def recording_start(rec: Recording) -> datetime | None:
    """Wall-clock start of the recording from its header, if the header has a usable date."""
    date = None
    for fmt in _DATE_FORMATS:
        try:
            date = datetime.strptime(rec.test_date.strip(), fmt)
            break
        except ValueError:
            continue
    if date is None:
        return None
    clock = None
    if rec.sample_times:
        sample, secs = rec.sample_times[0]
        clock = secs - sample / rec.sampling_rate
    else:
        m = re.match(r"^(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?", rec.test_time.strip())
        if m:
            clock = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0)
    return date + timedelta(seconds=clock or 0)


def _ascii(text: str, width: int) -> bytes:
    """A fixed-width header field: printable ASCII, left-aligned, space-padded."""
    s = "".join(c if 32 <= ord(c) < 127 else "_" for c in text)
    return s[:width].ljust(width).encode("ascii")


def _num(x: float, width: int = 8) -> str:
    """A number that fits a fixed-width EDF field."""
    if float(x).is_integer() and len(str(int(x))) <= width:
        return str(int(x))
    for digits in range(width, 0, -1):
        s = f"{x:.{digits}g}"
        if len(s) <= width and "e" not in s:
            return s
    raise ExportError("value does not fit the EDF header")


def _tal_time(x: float) -> str:
    s = f"{x:+.4f}".rstrip("0").rstrip(".")
    return s if s not in ("+", "-") else "+0"


def _record_seconds(fs: float) -> float:
    """A data-record length that holds a whole number of samples."""
    for d in (1.0, 2.0, 5.0, 10.0, 0.5, 0.25, 0.2, 0.1):
        if abs(fs * d - round(fs * d)) < 1e-6 and round(fs * d) >= 1:
            return d
    raise ExportError("sampling rate cannot be represented in EDF data records")


def _id_part(text: str) -> str:
    """One space-free subfield of the EDF+ patient or recording identification."""
    s = re.sub(r"\s+", "_", text.strip().replace(", ", "_").replace(",", "_"))
    return s or "X"


def _edf_date(d: datetime) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def _spread(tals: list[list[bytes]]) -> list[list[bytes]]:
    """The same annotations with none of the data records much fuller than the others.

    Every record is as large as the fullest, so many comments at one moment
    would make the whole file huge. Each annotation carries its own time and
    may be stored in any record.
    """
    room = max(4096, 2 * sum(len(t) for items in tals for t in items) // max(1, len(tals)) + 1024)
    out: list[list[bytes]] = [[] for _ in tals]
    free = [room] * len(tals)
    late: deque[bytes] = deque()
    for r, items in enumerate(tals):
        late.extend(items)
        while late and len(late[0]) <= free[r]:
            free[r] -= len(late[0])
            out[r].append(late.popleft())
    for r in reversed(range(len(tals))):
        while late and len(late[0]) <= free[r]:
            free[r] -= len(late[0])
            out[r].append(late.popleft())
    out[-1].extend(late)
    return out


def export_edf(
    rec: Recording,
    start_s: float,
    duration_s: float,
    comments: list[ExportComment],
    anonymize: bool,
) -> tuple[Iterator[bytes], int]:
    """Return (chunks of the EDF+ file, its size in bytes) for [start, start + duration)."""
    fs = rec.sampling_rate
    rec_s = _record_seconds(fs)
    spr = round(fs * rec_s)  # samples per data record and signal
    total = rec.sample_count()
    first = int(round(start_s * fs))
    n = min(int(round(duration_s * fs)), total - first)
    if first < 0 or n <= 0:
        raise ExportError("the segment is outside the recording")
    n_records = math.ceil(n / spr)
    chans = rec.channels
    # A minute at a time, or less for a recording with very many values per second.
    chunk_s = min(CHUNK_SECONDS, MAX_ANALYSIS_VALUES / rec.values_per_second)
    chunk = max(1, int(chunk_s / rec_s)) * spr

    # Pass 1: each channel's range, for the physical minimum and maximum.
    lo = np.full(len(chans), np.inf)
    hi = np.full(len(chans), -np.inf)
    for off in range(0, n, chunk):
        data, _ = rec.read(first + off, min(chunk, n - off))
        rows = data[[idx for _, idx in chans]]
        if rows.size:
            lo = np.minimum(lo, rows.min(axis=1))
            hi = np.maximum(hi, rows.max(axis=1))
    lo = np.where(np.isfinite(lo), np.floor(lo), -1.0)
    hi = np.where(np.isfinite(hi), np.ceil(hi), 1.0)
    hi = np.where(hi - lo < 2, lo + 2, hi)  # a flat channel still needs a range
    gain = (hi - lo) / 65535.0

    # Annotations: one TAL list per data record, the first entry keeping time.
    end_s = n / fs
    tals: list[list[bytes]] = [[] for _ in range(n_records)]
    for c in comments:
        onset = c.onset - start_s
        dur = c.duration
        if onset < 0:
            if onset + dur <= 0:
                continue
            dur += onset
            onset = 0.0
        if onset >= end_s:
            continue
        text = _TAL_UNSAFE.sub(" ", c.text).strip()[:200]
        if not text:
            continue
        head = _tal_time(onset) + (f"\x15{dur:.4f}".rstrip("0").rstrip(".") if dur > 0 else "")
        tals[min(n_records - 1, int(onset // rec_s))].append(f"{head}\x14{text}\x14\x00".encode())
    tal_bytes = [f"{_tal_time(r * rec_s)}\x14\x14\x00".encode() + b"".join(items) for r, items in enumerate(_spread(tals))]
    ann_samples = max(1, math.ceil(max(len(b) for b in tal_bytes) / 2))

    # Header.
    start = recording_start(rec)
    if start is not None:
        start += timedelta(seconds=first / fs)
    p = rec.patient
    if anonymize:
        patient_id, recording_id = "X X X X", "Startdate X X X X"
        start_date, start_time = "01.01.85", "00.00.00"
    else:
        sex = {"m": "M", "male": "M", "f": "F", "female": "F"}.get(p.sex.strip().lower(), "X")
        birth = "X"
        for fmt in _DATE_FORMATS:
            try:
                birth = _edf_date(datetime.strptime(p.birth_date.strip(), fmt))
                break
            except ValueError:
                continue
        patient_id = f"{_id_part(p.id)} {sex} {birth} {_id_part(p.name)}"
        recording_id = f"Startdate {_edf_date(start) if start else 'X'} X X OpenViewer"
        start_date = start.strftime("%d.%m.%y") if start else "01.01.85"
        start_time = start.strftime("%H.%M.%S") if start else "00.00.00"
    ns = len(chans) + 1
    labels = [(f"EEG {display_label(lbl)}" if is_eeg(lbl) else display_label(lbl)) for lbl, _ in chans] + ["EDF Annotations"]
    header = b"".join([
        _ascii("0", 8), _ascii(patient_id, 80), _ascii(recording_id, 80), _ascii(start_date, 8), _ascii(start_time, 8),
        _ascii(str(256 * (ns + 1)), 8), _ascii("EDF+C", 44), _ascii(str(n_records), 8), _ascii(_num(rec_s), 8),
        _ascii(str(ns), 4),
        *(_ascii(lbl, 16) for lbl in labels),
        *(_ascii("AgAgCl electrode" if i < len(chans) and is_eeg(chans[i][0]) else "", 80) for i in range(ns)),
        *(_ascii("uV", 8) for _ in chans), _ascii("", 8),
        *(_ascii(_num(v), 8) for v in lo), _ascii("-1", 8),
        *(_ascii(_num(v), 8) for v in hi), _ascii("1", 8),
        *(_ascii("-32768", 8) for _ in range(ns)),
        *(_ascii("32767", 8) for _ in range(ns)),
        *(_ascii("", 80) for _ in range(ns)),
        *(_ascii(str(spr), 8) for _ in chans), _ascii(str(ann_samples), 8),
        *(_ascii("", 32) for _ in range(ns)),
    ])
    assert len(header) == 256 * (ns + 1)
    size = len(header) + n_records * 2 * (spr * len(chans) + ann_samples)

    def body() -> Iterator[bytes]:
        yield header
        rec_no = 0
        for off in range(0, n_records * spr, chunk):
            want = min(chunk, n_records * spr - off)
            data, _ = rec.read(first + off, max(0, min(want, n - off)))
            rows = data[[idx for _, idx in chans]] if data.size else np.zeros((len(chans), 0), np.float32)
            if rows.shape[1] < want:  # the last record is padded with the last value
                pad = rows[:, -1:] if rows.shape[1] else np.zeros((len(chans), 1), np.float32)
                rows = np.concatenate([rows, np.repeat(pad, want - rows.shape[1], axis=1)], axis=1)
            dig = np.clip(np.round((rows - lo[:, None]) / gain[:, None]) - 32768, -32768, 32767).astype("<i2")
            out = bytearray()
            for k in range(want // spr):
                out += dig[:, k * spr:(k + 1) * spr].tobytes()
                out += tal_bytes[rec_no].ljust(ann_samples * 2, b"\x00")
                rec_no += 1
            yield bytes(out)

    return body(), size
