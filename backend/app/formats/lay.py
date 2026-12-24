"""LAY/DAT: .lay text header + interleaved int16 .dat."""

from __future__ import annotations

import numpy as np

from ..datfile import read_window, sample_count
from ..layfile import LayError, dat_path_for, read_lay_file
from ..safefile import StudyFile
from .base import Comment, FormatError, Patient, Recording


class LayRecording(Recording):
    format_id = "lay-dat"
    supports_writeback = True

    def __init__(self, lay_path: str, root: str | None = None) -> None:
        super().__init__()
        lay = StudyFile(lay_path, root)
        try:
            info, _ = read_lay_file(lay)
        except (LayError, UnicodeError) as exc:
            raise FormatError(str(exc)) from exc
        dat = dat_path_for(lay_path, info)
        try:
            self._dat = StudyFile(dat, root)
        except (OSError, ValueError):  # ValueError: a name that can't be one, with a NUL in it
            raise FormatError("data file missing or outside location") from None
        self.info = info
        self.files = [lay_path, dat]
        self.sources = [lay, self._dat]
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
        return sample_count(self._dat, self.info)

    def read(self, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
        return read_window(self._dat, self.info, start_sample, n_samples)


def open_lay(path: str, root: str | None) -> LayRecording:
    return LayRecording(path, root)
