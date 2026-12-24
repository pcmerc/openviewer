"""EDF, EDF+ (incl. annotations) and BDF / BDF+ (24-bit EDF).

Specification: https://www.edfplus.info/specs/ (EDF+ is a superset of EDF;
BDF is the same layout with 24-bit samples).

The most common sampling rate is taken as the EEG. Signals sampled at
another rate (e.g. SpO2 at 1 Hz, respiration at 32 Hz) are "extra" signals:
read on their own, in the unit the header gives, and shown under the EEG.
"""

from __future__ import annotations

import re
from collections import Counter

import numpy as np

from ..layfile import MAX_COMMENTS, MAX_RATE, MAX_SECONDS, MIN_RATE
from ..limits import check_read
from ..safefile import StudyFile
from .base import Comment, ExtraSignal, FormatError, Patient, Recording

MAX_SIGNALS = 1024
MAX_ANNOTATION_RECORDS = 500_000
MAX_ANNOTATION_BYTES = 256 * 1024 * 1024
MAX_PHYSICAL = 1e9
MAX_EXTRA_SIGNALS = 32
_UNITS = {"uv": 1.0, "µv": 1.0, "μv": 1.0, "mv": 1e3, "v": 1e6, "nv": 1e-3}


def _ascii(b: bytes) -> str:
    return b.decode("ascii", "replace").replace("\0", " ").strip()


def _num(b: bytes, cast, what: str):
    try:
        return cast(_ascii(b))
    except (ValueError, OverflowError):
        raise FormatError(f"invalid header field: {what}") from None


def _parse_tals(raw: bytes) -> list[tuple[float, float, str]]:
    """Time-stamped annotation lists: +onset[\\x15duration]\\x14text\\x14...\\x00"""
    out = []
    raw = raw.strip(b"\0")  # most of it is padding
    for tal in raw.split(b"\x00"):
        if not tal or tal[:1] not in (b"+", b"-"):
            continue
        parts = tal.split(b"\x14")
        head = parts[0].split(b"\x15")
        try:
            onset = float(head[0])
            dur = float(head[1]) if len(head) > 1 and head[1] else 0.0
        except ValueError:
            continue
        if not (abs(onset) <= MAX_SECONDS and abs(dur) <= MAX_SECONDS):
            continue
        for text in parts[1:]:
            t = text.decode("utf-8", "replace").strip()
            if t:
                out.append((onset, dur, t))
    return out


class EdfRecording(Recording):
    def __init__(self, path: str, root: str | None = None) -> None:
        super().__init__()
        self.path = path
        self.files = [path]
        self._file = StudyFile(path, root)
        self.sources = [self._file]
        h = self._file.read_at(0, 256)
        if len(h) < 256:
            raise FormatError("file too short")
        # BDF files are identified by this fixed signature in the version field.
        self.bdf = h[0] == 0xFF and h[1:8] == b"BIOSEMI"
        if not self.bdf and h[0:8].strip() != b"0":
            raise FormatError("not an EDF/BDF file")
        self.format_id = "bdf" if self.bdf else "edf"
        self.bps = 3 if self.bdf else 2
        ns = _num(h[252:256], int, "signal count")
        if not 0 < ns <= MAX_SIGNALS:
            raise FormatError("signal count out of range")
        self.header_bytes = _num(h[184:192], int, "header size")
        if self.header_bytes != 256 * (ns + 1):
            raise FormatError("header size mismatch")
        sh = self._file.read_at(256, 256 * ns)
        if len(sh) < 256 * ns:
            raise FormatError("truncated header")
        self.reserved = _ascii(h[192:236])
        self.n_records_header = _num(h[236:244], int, "record count")
        self.record_duration = _num(h[244:252], float, "record duration")
        if not 0 < self.record_duration <= 3600:
            raise FormatError("record duration out of range")

        def field(offset: int, width: int) -> list[bytes]:
            base = offset * ns
            return [sh[base + i * width: base + (i + 1) * width] for i in range(ns)]

        labels = [_ascii(x) for x in field(0, 16)]
        units = [_ascii(x) for x in field(16 + 80, 8)]
        pmin = [_num(x, float, "physical min") for x in field(16 + 80 + 8, 8)]
        pmax = [_num(x, float, "physical max") for x in field(16 + 80 + 16, 8)]
        dmin = [_num(x, int, "digital min") for x in field(16 + 80 + 24, 8)]
        dmax = [_num(x, int, "digital max") for x in field(16 + 80 + 32, 8)]
        spr = [_num(x, int, "samples per record") for x in field(16 + 80 + 40 + 80, 8)]
        if any(not 0 < n <= 1_000_000 for n in spr):
            raise FormatError("samples per record out of range")
        self.spr = spr
        self.record_samples = sum(spr)
        self.record_bytes = self.record_samples * self.bps
        if self.record_bytes > 64 * 1024 * 1024:  # untrusted header: bound memory per read
            raise FormatError("data record too large")
        offsets = np.concatenate([[0], np.cumsum(spr)[:-1]]).astype(int)

        ann_name = "BDF Annotations" if self.bdf else "EDF Annotations"
        self.annotation_signals = [i for i, l in enumerate(labels) if l == ann_name]
        data_sigs = [i for i in range(ns) if i not in self.annotation_signals]
        if not data_sigs:
            raise FormatError("no data signals")
        rate_n = Counter(spr[i] for i in data_sigs).most_common(1)[0][0]
        self.sel = [i for i in data_sigs if spr[i] == rate_n]
        self.n_per_record = rate_n
        self.sampling_rate = rate_n / self.record_duration
        if not MIN_RATE <= self.sampling_rate <= MAX_RATE:
            raise FormatError("sampling rate out of range")

        def calibrated(i: int) -> bool:  # false too for a "nan" in the header
            return dmax[i] > dmin[i] and pmax[i] != pmin[i] and abs(pmin[i]) <= MAX_PHYSICAL and abs(pmax[i]) <= MAX_PHYSICAL

        self.sel_offsets = [int(offsets[i]) for i in self.sel]
        self.ann_offsets = [(int(offsets[i]), spr[i]) for i in self.annotation_signals]
        gains, offs = [], []
        for i in self.sel:
            if not calibrated(i):
                raise FormatError("invalid signal calibration")
            unit = _UNITS.get(units[i].lower(), 1.0)
            g = (pmax[i] - pmin[i]) / (dmax[i] - dmin[i])
            gains.append(g * unit)
            offs.append((pmin[i] - dmin[i] * g) * unit)
        self.gain = np.array(gains, dtype=np.float64)[:, None]
        self.offset = np.array(offs, dtype=np.float64)[:, None]
        self.channels = [(labels[i] or f"Ch{k + 1}", k) for k, i in enumerate(self.sel)]

        # Signals at another rate, kept in their own unit. One with a calibration
        # that makes no sense is left out; it does not make the EEG unreadable.
        self._extra: list[tuple[int, int, float, float]] = []  # (offset in record, samples per record, gain, offset)
        for i in data_sigs:
            if spr[i] == rate_n or len(self.extra) >= MAX_EXTRA_SIGNALS:
                continue
            if not calibrated(i) or not MIN_RATE <= spr[i] / self.record_duration <= MAX_RATE:
                continue
            g = (pmax[i] - pmin[i]) / (dmax[i] - dmin[i])
            self._extra.append((int(offsets[i]), spr[i], g, pmin[i] - dmin[i] * g))
            self.extra.append(ExtraSignal(labels[i] or f"Signal {i + 1}", units[i][:8], spr[i] / self.record_duration))

        self._parse_ids(_ascii(h[8:88]), _ascii(h[168:176]), _ascii(h[176:184]))
        self._comments: list[Comment] | None = None

    @property
    def comments(self) -> list[Comment]:  # type: ignore[override]
        # Lazy: annotations live in every data record, so only the scanner pays this cost.
        if self._comments is None:
            self._comments = self._read_annotations() if self.annotation_signals else []
        return self._comments

    # ------------------------------------------------------------ header details

    def _parse_ids(self, pid: str, date: str, time: str) -> None:
        self.patient = Patient()
        parts = pid.split(" ")
        if self.reserved.startswith(("EDF+", "BDF+")) and len(parts) >= 4:
            # EDF+: "<code> <sex> <dd-MMM-yyyy> <name>" with X for unknown
            code, sex, birth, name = parts[0], parts[1], parts[2], " ".join(parts[3:])
            clean = lambda s: "" if s == "X" else s  # noqa: E731
            self.patient = Patient(
                name=clean(name).replace("_", " ")[:200],
                id=clean(code)[:100],
                sex=clean(sex)[:16],
                birth_date=clean(birth)[:32],
            )
        else:
            self.patient = Patient(name=pid.replace("_", " ")[:200])
        m = re.match(r"^(\d\d)\.(\d\d)\.(\d\d)$", date)
        if m:
            yy = int(m.group(3))
            year = 2000 + yy if yy < 85 else 1900 + yy  # EDF spec clipping date
            self.test_date = f"{m.group(2)}/{m.group(1)}/{year}"
        if re.match(r"^\d\d\.\d\d\.\d\d$", time):
            self.test_time = time.replace(".", ":")
        try:
            hh, mm, ss = (int(x) for x in time.split("."))
            self.sample_times = [(0, float(hh * 3600 + mm * 60 + ss))]
        except ValueError:
            pass

    def n_records(self) -> int:
        by_size = max(0, (self._file.size() - self.header_bytes) // self.record_bytes)
        return by_size if self.n_records_header <= 0 else min(by_size, self.n_records_header)

    def _read_annotations(self) -> list[Comment]:
        per_record = sum(count for _, count in self.ann_offsets) * self.bps
        n = min(self.n_records(), MAX_ANNOTATION_RECORDS, MAX_ANNOTATION_BYTES // per_record)
        out: list[Comment] = []
        seen: Counter = Counter()
        for r in range(n):
            base = self.header_bytes + r * self.record_bytes
            for off, count in self.ann_offsets:
                for onset, dur, text in _parse_tals(self._file.read_at(base + off * self.bps, count * self.bps)):
                    if len(out) >= MAX_COMMENTS:
                        return out
                    key = f"{onset:.4f}|{dur:.4f}|{text}"
                    seen[key] += 1
                    out.append(Comment(onset, dur, text[:500], f"{key}#{seen[key]}"))
        return out

    # ------------------------------------------------------------ data

    @property
    def values_per_second(self) -> float:
        return self.record_samples / self.record_duration  # whole records are read, extra signals included

    def sample_count(self) -> int:
        return self.n_records() * self.n_per_record

    def read(self, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        total = self.sample_count()
        start = max(0, min(int(start_sample), total))
        stop = max(start, min(start + int(n_samples), total))
        if stop == start:
            return np.zeros((len(self.sel), 0), dtype=np.float32), start
        r0 = start // self.n_per_record
        r1 = (stop - 1) // self.n_per_record + 1
        recs = self._records(r0, r1)
        cols = np.stack([recs[:, o: o + self.n_per_record].reshape(-1) for o in self.sel_offsets])
        data = (cols * self.gain + self.offset).astype(np.float32)
        lead = start - r0 * self.n_per_record
        return data[:, lead: lead + (stop - start)], start

    def _records(self, r0: int, r1: int) -> np.ndarray:
        """Data records r0..r1 as integers, one row per record (fewer rows if the file ends first)."""
        check_read((r1 - r0) * self.record_samples)
        buf = self._file.read_at(self.header_bytes + r0 * self.record_bytes, (r1 - r0) * self.record_bytes)
        nrec = len(buf) // self.record_bytes
        if self.bdf:
            b = np.frombuffer(buf[: nrec * self.record_bytes], dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            ints = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            ints = np.where(ints >= 1 << 23, ints - (1 << 24), ints)
        else:
            ints = np.frombuffer(buf[: nrec * self.record_bytes], dtype="<i2")
        return ints.reshape(nrec, self.record_samples)

    def read_extra(self, index: int, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        off, per_record, gain, offset = self._extra[index]
        total = self.n_records() * per_record
        start = max(0, min(int(start_sample), total))
        stop = max(start, min(start + int(n_samples), total))
        if stop == start:
            return np.zeros(0, dtype=np.float32), start
        r0 = start // per_record
        recs = self._records(r0, (stop - 1) // per_record + 1)
        values = (recs[:, off: off + per_record].reshape(-1) * gain + offset).astype(np.float32)
        lead = start - r0 * per_record
        return values[lead: lead + (stop - start)], start


def open_edf(path: str, root: str | None) -> EdfRecording:
    return EdfRecording(path, root)
