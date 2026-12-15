"""Persyst Layout: .lay text header + interleaved int16 .dat."""

from __future__ import annotations

import os

import numpy as np

from ..datfile import read_window, sample_count
from ..layfile import LayError, dat_path_for, read_lay
from .base import Comment, FormatError, Patient, Recording


class LayRecording(Recording):
    format_id = "persyst-lay"
    supports_writeback = True

    def __init__(self, lay_path: str, contains) -> None:
        super().__init__()
        try:
            info, _ = read_lay(lay_path)
        except (LayError, UnicodeError) as exc:
            raise FormatError(str(exc)) from exc
        dat = dat_path_for(lay_path, info)
        if not contains(dat) or os.path.islink(dat) or not os.path.isfile(dat):
            raise FormatError("data file missing or outside location")
        self.info = info
        self.dat_path = dat
        self.files = [lay_path, dat]
        self.sampling_rate = info.sampling_rate
        # read() returns all waveforms; channel indices refer to waveform columns.
        self.channels = list(info.channels)
        self._count = info.waveform_count
        p = info.patient
        last = p.get("Last", "").strip()
        first = " ".join(x for x in (p.get("First", "").strip(), p.get("MI", "").strip()) if x)
        self.patient = Patient(
            name=", ".join(x for x in (last, first) if x)[:200],
            id=p.get("ID", "")[:100],
            sex=p.get("Sex", "")[:16],
            birth_date=p.get("BirthDate", "")[:32],
        )
        self.test_date = p.get("TestDate", "")[:32]
        self.test_time = p.get("TestTime", "")[:32]
        self.sample_times = info.sample_times
        self.comments = [Comment(c.time, c.duration, c.text, c.raw) for c in info.comments]

    @property
    def waveform_count(self) -> int:
        return self._count

    def sample_count(self) -> int:
        return sample_count(self.dat_path, self.info)

    def read(self, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        return read_window(self.dat_path, self.info, start_sample, n_samples)


def open_lay(path: str, contains) -> LayRecording:
    return LayRecording(path, contains)
