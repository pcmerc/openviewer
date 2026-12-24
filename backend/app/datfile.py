"""Windowed reads from interleaved int16 ``.dat`` files.

The file may still be growing (live recording), so the sample count is
derived from the current file size on each read.
"""

from __future__ import annotations

import numpy as np

from .layfile import LayInfo
from .limits import check_read
from .safefile import StudyFile

BYTES_PER_SAMPLE = 2  # int16


def sample_count(dat: StudyFile, info: LayInfo) -> int:
    size = dat.size() - info.header_length
    frame = BYTES_PER_SAMPLE * info.waveform_count
    return max(0, size // frame)


def read_window(dat: StudyFile, info: LayInfo, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
    """Read ``n_samples`` frames starting at ``start_sample``.

    Returns ``(data, first_sample)`` where data is float32 µV with shape
    (waveform_count, n). Reads are clipped to the available data.
    """
    total = sample_count(dat, info)
    start = max(0, min(int(start_sample), total))
    stop = max(start, min(start + int(n_samples), total))
    n = stop - start
    if n == 0:
        return np.zeros((info.waveform_count, 0), dtype=np.float32), start
    frame = BYTES_PER_SAMPLE * info.waveform_count
    check_read(n * info.waveform_count)
    buf = dat.read_at(info.header_length + start * frame, n * frame)
    n = len(buf) // frame
    arr = np.frombuffer(buf[: n * frame], dtype="<i2").reshape(n, info.waveform_count)
    data = arr.T.astype(np.float32) * np.float32(info.calibration)
    return data, start
