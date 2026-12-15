"""Audit logging of access to PHI and security-relevant events.

Detail payloads must not contain PHI (patient names, IDs, file paths).
"""

from __future__ import annotations

import logging
import time

from sqlalchemy.orm import Session

from .db import session_factory
from .models import AuditEvent

log = logging.getLogger("openviewer.audit")

# Coalesce high-frequency data reads to one audit row per (actor, study, action) per window.
_COALESCE_SECONDS = 300
_recent: dict[tuple[str, str, str], float] = {}


def record(
    actor: str,
    action: str,
    *,
    actor_name: str = "",
    study_id: str | None = None,
    outcome: str = "success",
    ip: str = "",
    detail: dict | None = None,
    db: Session | None = None,
    coalesce: bool = False,
) -> None:
    if coalesce:
        key = (actor, study_id or "", action)
        now = time.monotonic()
        # time.monotonic() starts near zero at boot: never treat "no previous
        # event" as a recent one, or a freshly started host drops audit events.
        last = _recent.get(key)
        if last is not None and now - last < _COALESCE_SECONDS:
            return
        _recent[key] = now
        if len(_recent) > 50_000:
            _recent.clear()
    ev = AuditEvent(
        actor=actor[:200],
        actor_name=actor_name[:200],
        action=action,
        study_id=study_id,
        outcome=outcome,
        ip=ip[:64],
        detail=detail or {},
    )
    if db is not None:
        db.add(ev)
        db.commit()
        return
    with session_factory()() as s:
        s.add(ev)
        s.commit()
