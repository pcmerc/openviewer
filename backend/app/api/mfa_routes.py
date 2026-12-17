"""Second factor: set up or turn off an authenticator, enter a code, recovery codes,
and the administrators' MFA policy and authenticator reset.

Who needs a second factor follows the site policy (see ``auth.mfa_needed``). A
session that needs one and hasn't given it can reach only these endpoints,
``/api/me`` and logout. Passing the second factor issues a new session id.
Five wrong codes in a row lock the person's authenticator for 15 minutes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .. import audit
from .. import mfa as M
from ..auth import (
    MFA_DONE,
    MFA_POLICY_KEY,
    ROLE_ADMIN,
    Principal,
    aware,
    current_principal,
    mfa_mandatory,
    mfa_policy,
    require_roles,
    session_principal,
    upgrade_session,
)
from ..config import get_settings
from ..db import get_db
from ..models import KnownUser, SiteSetting, UserMfa, UserSession
from .auth_routes import _set_session_cookie

router = APIRouter()


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=32)


def _cookie_session(p: Principal) -> None:
    if p.via_bearer:
        raise HTTPException(400, "not available with a bearer token")


def _allowed(db: Session) -> None:
    if mfa_policy(db, get_settings()) == "off":
        raise HTTPException(403, "Two-factor authentication is turned off by your administrator.")


def _check_lock(row: UserMfa) -> None:
    if row.locked_until and aware(row.locked_until) > datetime.now(timezone.utc):
        mins = max(1, round((aware(row.locked_until) - datetime.now(timezone.utc)).total_seconds() / 60))
        raise HTTPException(429, f"Too many wrong codes. Try again in {mins} minute{'s' if mins != 1 else ''}.")


def _fail(db: Session, p: Principal, row: UserMfa, what: str) -> HTTPException:
    row.failed = (row.failed or 0) + 1
    locked = row.failed >= M.MAX_FAILURES
    if locked:
        row.locked_until = datetime.now(timezone.utc) + timedelta(minutes=M.LOCK_MINUTES)
        row.failed = 0
    db.commit()
    audit.record(p.sub, "auth.mfa_failed", actor_name=p.display, ip=p.ip, outcome="denied",
                 detail={"step": what, "locked": locked})
    if locked:
        return HTTPException(429, f"Too many wrong codes. Try again in {M.LOCK_MINUTES} minutes.")
    return HTTPException(400, "That code didn't match. Check the time on your phone and try the newest code.")


def _accept_step(db: Session, row: UserMfa, step: int) -> bool:
    """Record the code's time step; False if another request used it first (replay)."""
    res = db.execute(update(UserMfa).where(UserMfa.sub == row.sub, UserMfa.last_step < step)
                     .values(last_step=step, failed=0, locked_until=None))
    return res.rowcount == 1


def _finish(db: Session, p: Principal, method: str, body: dict) -> JSONResponse:
    """Mark the session's second factor done (new session id) and answer."""
    resp = JSONResponse(body)
    if p.mfa not in MFA_DONE:
        sess = db.get(UserSession, p.session_hash)
        if sess is None:
            raise HTTPException(401, "authentication required")
        _set_session_cookie(resp, upgrade_session(db, sess, method))
    else:
        db.commit()
    return resp


@router.post("/auth/mfa/setup")
def setup(p: Principal = Depends(session_principal), db: Session = Depends(get_db)):
    """Start setting up an authenticator: a new secret, shown once, until a code confirms it."""
    _cookie_session(p)
    _allowed(db)
    row = db.get(UserMfa, p.sub)
    if row is not None and row.enabled:
        raise HTTPException(409, "An authenticator is already set up. Ask an administrator to reset it if you lost it.")
    if row is not None:
        _check_lock(row)
    secret = M.new_secret()
    if row is None:
        row = UserMfa(sub=p.sub, secret_enc="", enabled=False)
        db.add(row)
    row.secret_enc = M.encrypt_secret(secret, p.sub)
    row.created_at = datetime.now(timezone.utc)
    row.last_step = 0
    db.commit()
    audit.record(p.sub, "auth.mfa_setup", actor_name=p.display, ip=p.ip)
    s = get_settings()
    return {"secret": secret, "uri": M.otpauth_uri(secret, p.display, s.totp_issuer), "issuer": s.totp_issuer}


@router.post("/auth/mfa/enable")
def enable(body: CodeIn, p: Principal = Depends(session_principal), db: Session = Depends(get_db)):
    """Confirm the new authenticator with its first code. Returns recovery codes, once."""
    _cookie_session(p)
    _allowed(db)
    row = db.get(UserMfa, p.sub, with_for_update=True)
    if row is None or row.enabled:
        raise HTTPException(409, "Start the set-up again.")
    _check_lock(row)
    step = M.verify_totp(M.decrypt_secret(row.secret_enc, p.sub), body.code, row.last_step or 0)
    if step is None or not _accept_step(db, row, step):
        raise _fail(db, p, row, "enable")
    codes = M.new_recovery_codes()
    db.refresh(row)
    row.enabled, row.enabled_at = True, datetime.now(timezone.utc)
    row.recovery_hashes = [M.hash_recovery(c, p.sub) for c in codes]
    resp = _finish(db, p, "totp", {"recovery_codes": codes})
    audit.record(p.sub, "auth.mfa_enroll", actor_name=p.display, ip=p.ip)
    return resp


@router.post("/auth/mfa/verify")
def verify(body: CodeIn, p: Principal = Depends(session_principal), db: Session = Depends(get_db)):
    """Enter an authenticator code, or a recovery code (each works once)."""
    _cookie_session(p)
    row = db.get(UserMfa, p.sub, with_for_update=True)
    if row is None or not row.enabled:
        raise HTTPException(409, "Set up an authenticator first.")
    _check_lock(row)
    if M.looks_like_recovery(body.code):
        h = M.hash_recovery(body.code, p.sub)
        hashes = list(row.recovery_hashes or [])
        if h not in hashes:
            raise _fail(db, p, row, "recovery")
        hashes.remove(h)
        row.recovery_hashes, row.failed, row.locked_until = hashes, 0, None
        resp = _finish(db, p, "recovery", {"ok": True, "recovery_left": len(hashes)})
        audit.record(p.sub, "auth.mfa_verify", actor_name=p.display, ip=p.ip,
                     detail={"method": "recovery", "recovery_left": len(hashes)})
        return resp
    step = M.verify_totp(M.decrypt_secret(row.secret_enc, p.sub), body.code, row.last_step or 0)
    if step is None or not _accept_step(db, row, step):
        raise _fail(db, p, row, "verify")
    left = len(row.recovery_hashes or [])
    resp = _finish(db, p, "totp", {"ok": True, "recovery_left": left})
    audit.record(p.sub, "auth.mfa_verify", actor_name=p.display, ip=p.ip, detail={"method": "totp"})
    return resp


@router.post("/auth/mfa/recovery-codes")
def regenerate_recovery(body: CodeIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """New recovery codes (the old ones stop working). Needs a current authenticator code."""
    _cookie_session(p)
    row = db.get(UserMfa, p.sub, with_for_update=True)
    if row is None or not row.enabled:
        raise HTTPException(409, "No authenticator is set up.")
    _check_lock(row)
    step = M.verify_totp(M.decrypt_secret(row.secret_enc, p.sub), body.code, row.last_step or 0)
    if step is None or not _accept_step(db, row, step):
        raise _fail(db, p, row, "recovery_codes")
    codes = M.new_recovery_codes()
    db.refresh(row)
    row.recovery_hashes = [M.hash_recovery(c, p.sub) for c in codes]
    db.commit()
    audit.record(p.sub, "auth.mfa_recovery_codes", actor_name=p.display, ip=p.ip)
    return {"recovery_codes": codes}


@router.post("/auth/mfa/disable")
def disable(body: CodeIn, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    """Turn off your own authenticator. Needs a current code (or a recovery code) and a policy that allows it."""
    _cookie_session(p)
    if mfa_mandatory(mfa_policy(db, get_settings()), p.roles):
        raise HTTPException(403, "Your organization requires two-factor authentication, so it can't be turned off.")
    row = db.get(UserMfa, p.sub, with_for_update=True)
    if row is None:
        raise HTTPException(409, "No authenticator is set up.")
    if not row.enabled:  # a set-up that was never confirmed
        db.delete(row)
        db.commit()
        return {"ok": True}
    _check_lock(row)
    if M.looks_like_recovery(body.code):
        if M.hash_recovery(body.code, p.sub) not in (row.recovery_hashes or []):
            raise _fail(db, p, row, "disable")
    else:
        step = M.verify_totp(M.decrypt_secret(row.secret_enc, p.sub), body.code, row.last_step or 0)
        if step is None or not _accept_step(db, row, step):
            raise _fail(db, p, row, "disable")
        db.refresh(row)
    db.delete(row)
    db.commit()
    audit.record(p.sub, "auth.mfa_disable", actor_name=p.display, ip=p.ip)
    return {"ok": True}


# ------------------------------------------------------------------ admin


class PolicyIn(BaseModel):
    policy: Literal["off", "optional", "admins", "required"]


def _policy_out(db: Session) -> dict:
    row = db.get(SiteSetting, MFA_POLICY_KEY)
    s = get_settings()
    return {
        "policy": mfa_policy(db, s),
        "default": s.mfa_policy,
        "updated_at": aware(row.updated_at).isoformat() if row else None,
        "updated_by": (row.value.get("by_name") or row.updated_by) if row else None,
        "without_authenticator": _count_without(db),
    }


def _count_without(db: Session) -> int:
    enabled = set(db.scalars(select(UserMfa.sub).where(UserMfa.enabled.is_(True))))
    return sum(1 for sub in db.scalars(select(KnownUser.sub)) if sub not in enabled)


@router.get("/api/admin/mfa-policy")
def get_policy(p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    return _policy_out(db)


@router.put("/api/admin/mfa-policy")
def set_policy(body: PolicyIn, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Choose who needs a second factor. Applies to open sessions on their next request."""
    before = mfa_policy(db, get_settings())
    row = db.get(SiteSetting, MFA_POLICY_KEY, with_for_update=True)
    if row is None:
        row = SiteSetting(key=MFA_POLICY_KEY)
        db.add(row)
    row.value = {"policy": body.policy, "by_name": p.display[:200]}
    row.updated_at, row.updated_by = datetime.now(timezone.utc), p.sub
    db.commit()
    audit.record(p.sub, "admin.mfa_policy", actor_name=p.display, ip=p.ip, detail={"from": before, "to": body.policy})
    return _policy_out(db)


@router.get("/api/admin/users")
def list_users(p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """People who have signed in, with how their second factor is set up."""
    mfa = {r.sub: r for r in db.scalars(select(UserMfa))}
    out = []
    for u in db.scalars(select(KnownUser).order_by(KnownUser.last_sign_in.desc())):
        r = mfa.get(u.sub)
        out.append({
            "id": u.sub, "name": u.name, "groups": list(u.groups or []),
            "last_sign_in": aware(u.last_sign_in).isoformat() if u.last_sign_in else None,
            "authenticator": "enabled" if r and r.enabled else ("pending" if r else None),
            "locked": bool(r and r.locked_until and aware(r.locked_until) > datetime.now(timezone.utc)),
            "recovery_left": len(r.recovery_hashes or []) if r and r.enabled else 0,
            "me": u.sub == p.sub,
        })
    audit.record(p.sub, "admin.users_view", actor_name=p.display, ip=p.ip, coalesce=True)
    return {"items": out}


class ResetIn(BaseModel):
    user: str = Field(min_length=1, max_length=200)


@router.post("/api/admin/mfa-reset")
def reset_mfa(body: ResetIn, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Remove someone's authenticator (lost phone) and sign them out everywhere."""
    if body.user == p.sub:
        raise HTTPException(403, "Ask another administrator to reset your own authenticator.")
    row = db.get(UserMfa, body.user)
    if row is None:
        raise HTTPException(404, "That person has no authenticator set up.")
    db.delete(row)
    ended = db.execute(delete(UserSession).where(UserSession.sub == body.user)).rowcount
    db.commit()
    known = db.get(KnownUser, body.user)
    audit.record(p.sub, "admin.mfa_reset", actor_name=p.display, ip=p.ip,
                 detail={"user": body.user, "name": known.name if known else None, "sessions_ended": ended})
    return {"ok": True}
