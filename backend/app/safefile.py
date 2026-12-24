"""Opening study files safely.

Whoever can write to a study share must not be able to point OpenViewer at
files outside that share, or make it wait forever. Checking a path and then
opening it leaves a moment in which a folder can be swapped for a link, so
every step of the path is opened relative to the one before it, refusing
links, and only a regular file is accepted (a named pipe would block).
"""

from __future__ import annotations

import os
import stat

_DIR = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW


def open_folder(root: str | None, folder: str) -> int:
    """A descriptor for ``folder``, which must be ``root`` or below it, reached without any link."""
    if root is None:
        return os.open(folder, _DIR)
    rel = os.path.relpath(folder, root)
    steps = [] if rel == "." else rel.split(os.sep)
    if ".." in steps:
        raise OSError("path outside its location")
    fd = os.open(root, _DIR)
    try:
        for step in steps:
            inner = os.open(step, _DIR, dir_fd=fd)
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_at(folder_fd: int, name: str) -> int:
    """A descriptor for reading the regular file ``name`` in an open folder."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError("not a regular file")
    return fd


def open_regular(path: str, root: str | None = None) -> int:
    """A descriptor for reading ``path``. With ``root``, no part of the path below it may be a link."""
    folder, name = os.path.split(path)
    dfd = open_folder(root, folder or ".")
    try:
        return open_at(dfd, name)
    finally:
        os.close(dfd)


class StudyFile:
    """A study file held open for reading, so that every read is of the file that was checked.

    It may still be growing. Closed when it is no longer used.
    """

    def __init__(self, path: str, root: str | None = None):
        self._fd = -1
        self._fd = open_regular(path, root)

    def size(self) -> int:
        return os.fstat(self._fd).st_size

    def mtime_ns(self) -> int:
        return os.fstat(self._fd).st_mtime_ns

    def read_at(self, offset: int, n: int) -> bytes:
        """``n`` bytes from ``offset``; fewer if the file ends first."""
        chunks = []
        while n > 0:
            chunk = os.pread(self._fd, min(n, 1 << 30), offset)
            if not chunk:
                break
            chunks.append(chunk)
            offset += len(chunk)
            n -= len(chunk)
        return chunks[0] if len(chunks) == 1 else b"".join(chunks)

    def close(self) -> None:
        fd, self._fd = self._fd, -1
        if fd >= 0:
            os.close(fd)

    __del__ = close
