"""Parsing and safe editing of Persyst-layout ``.lay`` files.

A ``.lay`` file is an INI-like text file. Sections used here:

``[FileInfo]``   File, FileType, SamplingRate, HeaderLength, Calibration, WaveformCount, DataType
``[Patient]``    First, MI, Last, Sex, BirthDate, TestDate, TestTime, ID, ...
``[ChannelMap]`` ``<label>=<1-based waveform index>``
``[SampleTimes]`` ``<sample index>=<seconds since midnight>`` (clock sync points)
``[Comments]``   ``<time s>,<duration s>,<field3>,<field4>,<text>`` one per line

Section bodies we do not understand are preserved byte-for-byte when the
comments section is rewritten.
"""

from __future__ import annotations

import ntpath
import os
import re
from dataclasses import dataclass, field

# Persyst files are commonly written on Windows; latin-1 round-trips every byte.
ENCODING = "latin-1"
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class LayError(ValueError):
    pass


@dataclass
class LayComment:
    time: float
    duration: float
    text: str
    field3: str = "0"
    field4: str = "100"
    raw: str = ""  # the exact line as it appears in the file

    def serialize(self) -> str:
        return f"{self.time:.3f},{self.duration:.3f},{self.field3},{self.field4},{self.text}"


@dataclass
class LayInfo:
    dat_filename: str
    sampling_rate: float
    waveform_count: int
    calibration: float
    header_length: int
    data_type: int
    channels: list[tuple[str, int]]  # (label, 0-based waveform index)
    patient: dict[str, str]
    sample_times: list[tuple[int, float]]
    comments: list[LayComment]
    sections: dict[str, dict[str, str]] = field(default_factory=dict)


def _split_sections(text: str) -> list[tuple[str | None, list[str]]]:
    """Split into [(section_name_or_None, [lines...]), ...] keeping raw lines."""
    out: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in text.splitlines(keepends=True):
        m = _SECTION_RE.match(line.rstrip("\r\n"))
        if m:
            out.append((m.group(1).strip(), [line]))
        else:
            out[-1][1].append(line)
    return out


def _kv(lines: list[str]) -> dict[str, str]:
    d: dict[str, str] = {}
    for line in lines:
        s = line.strip()
        if not s or s.startswith((";", "#", "[")) or "=" not in s:
            continue
        k, v = s.split("=", 1)
        d[k.strip()] = v.strip()
    return d


def parse_comment_line(line: str) -> LayComment | None:
    s = line.rstrip("\r\n")
    if not s.strip() or s.lstrip().startswith("["):
        return None
    parts = s.split(",", 4)
    if len(parts) < 5:
        return None
    try:
        t = float(parts[0])
        d = float(parts[1])
    except ValueError:
        return None
    return LayComment(time=t, duration=d, field3=parts[2].strip(), field4=parts[3].strip(), text=parts[4], raw=s)


def sanitize_comment_text(text: str, max_len: int) -> str:
    """Comment text must be a single line without control characters."""
    cleaned = _CONTROL_RE.sub(" ", text).strip()
    try:
        cleaned.encode(ENCODING)
    except UnicodeEncodeError:
        cleaned = cleaned.encode(ENCODING, "replace").decode(ENCODING)
    return cleaned[:max_len]


def _num(d: dict[str, str], key: str, cast, default=None):
    v = d.get(key)
    if v is None or v == "":
        if default is None:
            raise LayError(f"[FileInfo] {key} missing")
        return default
    try:
        return cast(v)
    except ValueError as exc:
        raise LayError(f"[FileInfo] {key} invalid") from exc


def parse_lay_text(text: str) -> LayInfo:
    sections_raw = _split_sections(text)
    sections: dict[str, dict[str, str]] = {}
    comments: list[LayComment] = []
    channels: list[tuple[str, int]] = []
    sample_times: list[tuple[int, float]] = []
    for name, lines in sections_raw:
        if name is None:
            continue
        key = name.lower()
        body = lines[1:]
        if key == "comments":
            comments.extend(c for c in (parse_comment_line(ln) for ln in body) if c)
        elif key == "channelmap":
            for k, v in _kv(body).items():
                try:
                    channels.append((k, int(v) - 1))
                except ValueError:
                    continue
        elif key == "sampletimes":
            for k, v in _kv(body).items():
                try:
                    sample_times.append((int(float(k)), float(v)))
                except ValueError:
                    continue
        sections.setdefault(key, {}).update(_kv(body) if key != "comments" else {})

    fi = sections.get("fileinfo")
    if fi is None:
        raise LayError("[FileInfo] section missing")
    dat = fi.get("File", "")
    # The File= value may be a full Windows or POSIX path; only the base name is
    # trusted and the .dat is always looked up next to the .lay file.
    dat_name = ntpath.basename(dat.replace("/", "\\"))
    if not dat_name or dat_name in (".", ".."):
        raise LayError("[FileInfo] File missing")

    rate = _num(fi, "SamplingRate", float)
    count = _num(fi, "WaveformCount", int)
    if not (0 < rate <= 100_000):
        raise LayError("SamplingRate out of range")
    if not (0 < count <= 1024):
        raise LayError("WaveformCount out of range")
    data_type = _num(fi, "DataType", int, 0)
    if data_type != 0:
        raise LayError("only DataType=0 (int16) is supported")
    file_type = fi.get("FileType", "Interleaved")
    if file_type.lower() != "interleaved":
        raise LayError("only interleaved data files are supported")

    channels = [(lbl, idx) for lbl, idx in channels if 0 <= idx < count]
    if not channels:
        channels = [(f"Ch{i + 1}", i) for i in range(count)]
    channels.sort(key=lambda c: c[1])

    patient = {k: v for k, v in sections.get("patient", {}).items()}
    return LayInfo(
        dat_filename=dat_name,
        sampling_rate=rate,
        waveform_count=count,
        calibration=_num(fi, "Calibration", float, 1.0),
        header_length=max(0, _num(fi, "HeaderLength", int, 0)),
        data_type=data_type,
        channels=channels,
        patient=patient,
        sample_times=sorted(sample_times),
        comments=comments,
        sections=sections,
    )


def read_lay(path: str) -> tuple[LayInfo, bytes]:
    with open(path, "rb") as fh:
        raw = fh.read(4 * 1024 * 1024 + 1)
    if len(raw) > 4 * 1024 * 1024:
        raise LayError(".lay file too large")
    return parse_lay_text(raw.decode(ENCODING)), raw


def dat_path_for(lay_path: str, info: LayInfo) -> str:
    return os.path.join(os.path.dirname(lay_path), info.dat_filename)


def replace_comment_lines(raw: bytes, remove: set[str], add: list[str]) -> bytes:
    """Return *raw* with comment lines in *remove* dropped and *add* appended.

    Every other byte of the file is preserved, including line endings. If no
    ``[Comments]`` section exists, one is appended.
    """
    text = raw.decode(ENCODING)
    newline = "\r\n" if "\r\n" in text else "\n"
    parts = _split_sections(text)
    out: list[str] = []
    done = False
    for name, lines in parts:
        if name is not None and name.lower() == "comments" and not done:
            header, body = lines[0], lines[1:]
            kept = [ln for ln in body if ln.rstrip("\r\n") not in remove]
            # Separate trailing blank lines so new comments go right after existing ones.
            trailing: list[str] = []
            while kept and not kept[-1].strip():
                trailing.insert(0, kept.pop())
            if kept and not kept[-1].endswith(("\n", "\r")):
                kept[-1] += newline
            out.append(header)
            out.extend(kept)
            out.extend(a + newline for a in add)
            out.extend(trailing)
            done = True
        else:
            out.extend(lines)
    if not done:
        if out and out[-1] and not out[-1].endswith(("\n", "\r")):
            out.append(newline)
        out.append("[Comments]" + newline)
        out.extend(a + newline for a in add)
    return "".join(out).encode(ENCODING)
