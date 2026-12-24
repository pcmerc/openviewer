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

# Coalesce high-frequency data reads to one audit row per (actor, study, action, outcome, address)
# per window: the same account reading from another address is worth its own row.
_COALESCE_SECONDS = 300
_recent: dict[tuple[str, str, str, str, str], float] = {}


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
        key = (actor, study_id or "", action, outcome, ip)
        now = time.monotonic()
        # time.monotonic() starts near zero at boot: never treat "no previous
        # event" as a recent one, or a freshly started host drops audit events.
        last = _recent.get(key)
        if last is not None and now - last < _COALESCE_SECONDS:
            return
    ev = AuditEvent(
        actor=actor[:200],
        actor_name=actor_name[:200],
        action=action,
        study_id=study_id,
        outcome=outcome,
        ip=ip[:64],
        detail=detail or {},
    )
    try:
        if db is not None:
            db.add(ev)
            db.commit()
        else:
            with session_factory()() as s:
                s.add(ev)
                s.commit()
    except Exception:
        # Keep a trace of it: what it reports has usually been done already.
        log.error("audit event not stored: actor=%r action=%s study=%s outcome=%s ip=%s", actor[:200], action, study_id, outcome, ip[:64])
        raise
    if coalesce:  # only once it is stored
        if len(_recent) > 50_000:
            _recent.clear()
        _recent[key] = now
