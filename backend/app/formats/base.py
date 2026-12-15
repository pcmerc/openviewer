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

import numpy as np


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

    def __init__(self) -> None:
        self.sample_times = []
        self.files = []

    @property
    def waveform_count(self) -> int:
        return len(self.channels)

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
    open: callable = field(repr=False)  # (path: str, location_contains: callable) -> Recording
