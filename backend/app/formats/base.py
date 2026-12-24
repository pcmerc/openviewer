"""Common interface for EEG file-format readers.

Everything above this layer (scanner, API, montages, filters, trends) works
with a :class:`Recording`; adding a vendor format means adding one reader
module and registering it in ``formats/__init__.py``.

Readers must treat files as untrusted input: validate header fields, bound
sizes, and never open paths outside the study's location.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

from ..safefile import StudyFile


# Test dates as the supported headers write them.
DATE_FORMATS = ("%m/%d/%Y", "%Y-%m-%d", "%d.%m.%y", "%d.%m.%Y", "%m/%d/%y", "%Y%m%d")


def parse_date(text: str) -> datetime | None:
    """Midnight of a header's test date, or None if it is not a date we know."""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime((text or "").strip(), fmt)
        except ValueError:
            continue
    return None


class FormatError(ValueError):
    """The file is not a valid/supported recording. Message must not contain PHI."""


@dataclass
class Comment:
    time: float  # seconds from start of recording
    duration: float
    text: str
    raw: str  # stable identity of the comment within the file


@dataclass
class Patient:
    name: str = ""  # "Last, First"
    id: str = ""
    sex: str = ""
    birth_date: str = ""


@dataclass
class ExtraSignal:
    """A signal recorded at another rate than the EEG (SpO2, respiration, ...).

    Shown under the EEG in its own unit; not part of montages, filters, trends or detection.
    """

    label: str
    unit: str  # as the file gives it, e.g. "%"; "" if unknown
    rate: float  # samples per second


class Recording(ABC):
    """An opened recording. Cheap to create; data is read on demand."""

    format_id: str
    sampling_rate: float
    channels: list[tuple[str, int]]  # (label, column index into read() output)
    patient: Patient
    test_date: str = ""  # display string, e.g. MM/DD/YYYY
    test_time: str = ""  # HH:MM:SS
    comments: list[Comment]
    sample_times: list[tuple[int, float]]  # (sample index, seconds since midnight)
    supports_writeback: bool = False
    # Files that make up the recording (for change detection), primary file first.
    files: list[str]
    sources: list[StudyFile]  # the same files, open

    def __init__(self) -> None:
        self.sample_times = []
        self.files = []
        self.sources = []
        self.extra: list[ExtraSignal] = []

    def read_extra(self, index: int, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        """(float32 values of extra signal ``index`` in its own unit, first sample), clipped to available data."""
        return np.zeros(0, dtype=np.float32), max(0, int(start_sample))

    @property
    def waveform_count(self) -> int:
        return len(self.channels)

    @property
    def values_per_second(self) -> float:
        """How many values reading one second takes, for judging what a request would cost."""
        return self.sampling_rate * max(1, self.waveform_count)

    @abstractmethod
    def sample_count(self) -> int:
        """Samples per channel currently available (may grow during recording)."""

    @abstractmethod
    def read(self, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        """Return (float32 µV array shaped (waveform_count, n), first sample), clipped to available data."""


@dataclass
class Reader:
    id: str
    name: str
    extensions: tuple[str, ...]  # lower-case, with dot
    open: callable = field(repr=False)  # (path: str, location folder: str | None) -> Recording
