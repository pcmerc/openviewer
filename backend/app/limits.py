"""How much one read may take, and how many expensive ones run at once.

A few kilobytes on disk can pose as a recording with a thousand channels at
100 kHz: without a limit, showing ten seconds of it takes all the memory.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

MAX_READ_VALUES = 60_000_000  # one read of a file
MAX_ANALYSIS_VALUES = 20_000_000  # a spectrum or map, which needs several copies
MAX_TREND_VALUES = 5_000_000_000  # a whole recording, a few seconds at a time
MAX_DETECTION_VALUES = 200_000_000_000

HEAVY_VALUES = 8_000_000  # an ordinary window is a tenth of this
_slots = threading.BoundedSemaphore(2)
_waiting = 0
_guard = threading.Lock()
MAX_WAITING = 4
WAIT_SECONDS = 20.0


class TooMuchData(ValueError):
    """More than one step may take. The message contains no PHI."""


class Busy(Exception):
    pass


def check_read(values: float) -> None:
    if values > MAX_READ_VALUES:
        raise TooMuchData("too much data for one step at this recording's channel count and sampling rate")


@contextmanager
def heavy(values: float):
    """Work on ``values`` samples: at most two large pieces at a time, so that memory can't run out."""
    global _waiting
    if values <= HEAVY_VALUES:
        yield
        return
    with _guard:
        if _waiting >= MAX_WAITING:
            raise Busy
        _waiting += 1
    try:
        got = _slots.acquire(timeout=WAIT_SECONDS)
    finally:
        with _guard:
            _waiting -= 1
    if not got:
        raise Busy
    try:
        yield
    finally:
        _slots.release()
