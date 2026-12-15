"""Windowed reads from interleaved int16 ``.dat`` files.

The file may still be growing (live recording), so the sample count is
derived from the current file size on each read.
"""

from __future__ import annotations

import os

import numpy as np

from .layfile import LayInfo

BYTES_PER_SAMPLE = 2  # int16


def sample_count(dat_path: str, info: LayInfo) -> int:
    size = os.path.getsize(dat_path) - info.header_length
    frame = BYTES_PER_SAMPLE * info.waveform_count
    return max(0, size // frame)


def read_window(dat_path: str, info: LayInfo, start_sample: int, n_samples: int) -> tuple[np.ndarray, int]:
    """Read ``n_samples`` frames starting at ``start_sample``.

    Returns ``(data, first_sample)`` where data is float32 µV with shape
    (waveform_count, n). Reads are clipped to the available data.
    """
    total = sample_count(dat_path, info)
    start = max(0, min(int(start_sample), total))
    stop = max(start, min(start + int(n_samples), total))
    n = stop - start
    if n == 0:
        return np.zeros((info.waveform_count, 0), dtype=np.float32), start
    frame = BYTES_PER_SAMPLE * info.waveform_count
    with open(dat_path, "rb") as fh:
        fh.seek(info.header_length + start * frame)
        buf = fh.read(n * frame)
    n = len(buf) // frame
    arr = np.frombuffer(buf[: n * frame], dtype="<i2").reshape(n, info.waveform_count)
    data = arr.T.astype(np.float32) * np.float32(info.calibration)
    return data, start
