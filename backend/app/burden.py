"""Seizure burden: how much of a recording was seizure, from what readers marked.

Three sources are combined, and overlapping marks are counted once:
the report's seizure log, comments in a seizure category that have a length,
and seizure candidates a reader confirmed. Nothing here detects seizures.
"""

from __future__ import annotations

import re
from bisect import bisect_right

_SEIZURE_RE = re.compile(r"\b(seizures?|status epilepticus)\b", re.I)
_UNSURE_RE = re.compile(r"possible|probable|suspect|query|\?", re.I)
BIN_CHOICES = (60, 300, 600, 1800, 3600)
MAX_BINS = 240
HOUR = 3600.0


def is_seizure_category(category: str) -> bool:
    """A comment category that states a seizure ("Seizure"), not a suspicion ("Possible seizure")."""
    return bool(_SEIZURE_RE.search(category or "")) and not _UNSURE_RE.search(category or "")


def merge(intervals: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """Sorted, non-overlapping intervals inside the recording."""
    out: list[list[float]] = []
    for s, e in sorted((max(0.0, s), min(duration, e)) for s, e in intervals):
        if e <= s:
            continue
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def _overlap(merged: list[tuple[float, float]], a: float, b: float) -> float:
    return sum(max(0.0, min(e, b) - max(s, a)) for s, e in merged)


def worst_hour(merged: list[tuple[float, float]], duration: float) -> float:
    """The most seizure seconds in any one hour of the recording."""
    if not merged:
        return 0.0
    span = min(HOUR, duration)
    # The worst window starts at a seizure's start or ends at a seizure's end.
    starts = {s for s, _ in merged} | {e - span for _, e in merged}
    ends = [e for _, e in merged]  # in order, like the starts: the stretches don't overlap
    before = [0.0]
    for s, e in merged:
        before.append(before[-1] + e - s)

    def until(t: float) -> float:  # seizure seconds before t
        i = bisect_right(ends, t)
        return before[i] + (max(0.0, t - merged[i][0]) if i < len(merged) else 0.0)

    windows = (min(max(0.0, x), max(0.0, duration - span)) for x in starts)
    return max(until(a + span) - until(a) for a in windows)


def summarize(intervals: list[tuple[float, float]], duration: float) -> dict:
    merged = merge(intervals, duration)
    total = sum(e - s for s, e in merged)
    bin_s = next((b for b in BIN_CHOICES if duration / b <= MAX_BINS), BIN_CHOICES[-1])
    n = max(1, int(-(-duration // bin_s))) if duration > 0 else 0
    series = []
    for i in range(n):
        a, b = i * bin_s, min(duration, (i + 1) * bin_s)
        series.append(round(100.0 * _overlap(merged, a, b) / (b - a), 1) if b > a else 0.0)
    return {
        "intervals": [[round(s, 2), round(e, 2)] for s, e in merged],
        "events": len(merged),
        "seconds": round(total, 1),
        "percent": round(100.0 * total / duration, 2) if duration > 0 else 0.0,
        "worst_hour_seconds": round(worst_hour(merged, duration), 1),
        "bin_seconds": bin_s,
        "burden": series,
    }
