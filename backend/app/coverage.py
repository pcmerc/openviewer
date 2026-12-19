"""Review coverage: merging the stretches of a recording a reader has had on screen."""

from __future__ import annotations

MAX_SPANS = 2000  # stored per reader and study
JOIN = 0.5  # stretches closer than this (seconds) are one


def merge(spans: list[list[float]] | list[tuple[float, float]], duration: float, join: float = JOIN) -> list[list[float]]:
    """Sorted, non-overlapping [start, end] spans inside the recording."""
    clean = sorted((max(0.0, float(a)), min(float(duration), float(b))) for a, b in spans)
    out: list[list[float]] = []
    for a, b in clean:
        if b - a <= 0:
            continue
        if out and a <= out[-1][1] + join:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    # A reader who skips around a long recording could leave thousands of slivers:
    # close the smallest gaps until the list is a reasonable size.
    while len(out) > MAX_SPANS:
        join *= 2
        out = merge(out, duration, join)
    return [[round(a, 2), round(b, 2)] for a, b in out]


def seconds(spans: list[list[float]]) -> float:
    return round(sum(b - a for a, b in spans), 2)


def fraction(spans: list[list[float]], duration: float) -> float:
    return round(min(1.0, seconds(spans) / duration), 4) if duration > 0 else 0.0
