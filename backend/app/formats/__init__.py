"""Registry of supported recording formats."""

from __future__ import annotations

import os

from .base import Comment, FormatError, Patient, Reader, Recording
from .edf import open_edf
from .lay import open_lay

READERS: list[Reader] = [
    Reader("lay-dat", "LAY/DAT (.lay + .dat)", (".lay",), open_lay),
    Reader("edf", "EDF / EDF+ / BDF", (".edf", ".bdf"), open_edf),
]
_BY_EXT = {ext: r for r in READERS for ext in r.extensions}


def reader_for(path: str) -> Reader | None:
    return _BY_EXT.get(os.path.splitext(path)[1].lower())


def open_recording(path: str, root: str | None = None) -> Recording:
    """``root``: the location's folder. Nothing outside it is opened, also not through a link."""
    r = reader_for(path)
    if r is None:
        raise FormatError("unsupported file type")
    return r.open(path, root)


__all__ = ["Comment", "FormatError", "Patient", "READERS", "Reader", "Recording", "open_recording", "reader_for"]
