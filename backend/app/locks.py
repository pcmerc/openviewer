"""Per-study locking across threads and, on PostgreSQL, across app instances."""

from __future__ import annotations

import hashlib
import threading
from collections import defaultdict
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session

_thread_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
_guard = threading.Lock()

SCANNER_LOCK_KEY = 0x0E_E6_5CA9


def _key(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


@contextmanager
def study_lock(db: Session, study_id: str):
    """Hold an exclusive lock on a study for the current DB transaction."""
    with _guard:
        lock = _thread_locks[study_id]
    with lock:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _key("study:" + study_id)})
        yield


def try_scanner_leadership(db: Session) -> bool:
    """Only one instance scans at a time (transaction-scoped advisory lock)."""
    if db.get_bind().dialect.name != "postgresql":
        return True
    return bool(db.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": SCANNER_LOCK_KEY}).scalar())
