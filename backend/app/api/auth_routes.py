"""Login, logout and the current-user endpoint."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..auth import (
    MFA_DONE,
    Principal,
    TokenError,
    aware,
    client_ip,
    create_session,
    custom_identity,
    extract_groups,
    mfa_mandatory,
    mfa_policy,
    optional_principal,
    pkce_challenge,
    proves_mfa,
    roles_for,
    same,
    session_principal,
    session_cookie_name,
    sha256_hex,
    state_cookie_name,
    utcnow,
    verify_custom_jwt,
    verify_id_token,
    needs_attending,
)
from ..config import get_settings
from ..db import get_db
from ..models import ConsumedToken, LoginRequest, UserMfa, UserSession

router = APIRouter()

# Tests can swap the HTTP transport used to reach the Cognito token endpoint.
token_http_transport: httpx.BaseTransport | None = None


def _safe_return_to(value: str | None) -> str:
    """A path on this site, or "/". Only visible ASCII: browsers drop tabs and line breaks
    from an address, which would turn "/<tab>/elsewhere" into another site's."""
    if not value or len(value) > 300 or not re.fullmatch(r"/(?!/)[!-\[\]-~]*", value):
        return "/"
    return value


def _set_session_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(
        session_cookie_name(s), token, httponly=True, secure=s.cookie_secure, samesite="lax", path="/",
        max_age=s.session_absolute_timeout_hours * 3600,
    )


def _dev_login_available() -> bool:
    s = get_settings()
    return s.dev_auth_enabled and s.environment != "production" and not s.sso_configured


@router.get("/auth/config")
def auth_config(request: Request):
    s = get_settings()
    providers = []
    if s.cognito_configured:
        providers.append({"id": "cognito", "label": "Continue with single sign-on", "login_path": "/auth/login"})
    if s.jwt_configured and s.jwt_login_url:
        providers.append({"id": "jwt", "label": f"Continue with {s.jwt_display_name}", "login_path": "/auth/jwt/login"})
    mode = "sso" if providers else ("dev" if _dev_login_available() else "unconfigured")
    out = {"mode": mode, "providers": providers, "idle_timeout_minutes": s.session_idle_timeout_minutes}
    if mode == "dev":
        # Prefill development sign-in so every configured location is visible.
        # Group names are only disclosed before sign-in in development mode.
        loc_groups = sorted({g for loc in request.app.state.locations.values() for g in loc.groups})
        out["dev_groups"] = s.user_groups[:1] + loc_groups
        out["dev_admin_group"] = s.admin_groups[0] if s.admin_groups else ""
        out["dev_trainee_group"] = s.trainee_groups[0] if s.trainee_groups else ""
    return out


def _new_login_request(db: Session, method: str, return_to: str) -> tuple[str, str, str]:
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64) if method == "cognito" else ""
    now = utcnow()
    db.execute(delete(LoginRequest).where(LoginRequest.expires_at < now))
    db.add(
        LoginRequest(
            state_hash=sha256_hex(state), nonce=nonce, code_verifier=verifier, method=method,
            return_to=_safe_return_to(return_to), expires_at=now + timedelta(minutes=10),
        )
    )
    db.commit()
    return state, nonce, verifier


def _take_login_request(db: Session, state: str, method: str) -> LoginRequest | None:
    """Look up and consume (single use) a pending sign-in for this method."""
    req = db.get(LoginRequest, sha256_hex(state))
    if req is None:
        return None
    db.delete(req)
    db.commit()
    if req.method != method or aware(req.expires_at) < utcnow():
        return None
    return req


@router.get("/auth/login")
def login(return_to: str = "/", db: Session = Depends(get_db)):
    s = get_settings()
    if not s.cognito_configured:
        raise HTTPException(503, "SSO is not configured")
    state, nonce, verifier = _new_login_request(db, "cognito", return_to)
    params = {
        "response_type": "code",
        "client_id": s.cognito_client_id,
        "redirect_uri": f"{s.public_base_url}/auth/callback",
        "scope": s.oidc_scopes,
        "state": state,
        "nonce": nonce,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    if s.cognito_identity_provider:
        params["identity_provider"] = s.cognito_identity_provider
    resp = RedirectResponse(f"https://{s.cognito_domain}/oauth2/authorize?{urlencode(params)}", status_code=302)
    resp.set_cookie(state_cookie_name(s), state, httponly=True, secure=s.cookie_secure, samesite="lax", path="/", max_age=600)
    return resp


@router.get("/auth/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request)

    def fail(reason: str):
        audit.record("anonymous", "auth.login", outcome="failure", ip=ip, detail={"reason": reason})
        resp = RedirectResponse("/?login_error=1", status_code=302)
        resp.delete_cookie(state_cookie_name(s), path="/")
        return resp

    if error or not code or not state or len(code) > 2048 or len(state) > 200:
        return fail("idp_error" if error else "bad_request")
    cookie_state = request.cookies.get(state_cookie_name(s), "")
    if not cookie_state or not same(cookie_state, state):
        return fail("state_mismatch")
    req = _take_login_request(db, state, "cognito")
    if req is None:
        return fail("unknown_state")

    data = {
        "grant_type": "authorization_code",
        "client_id": s.cognito_client_id,
        "code": code,
        "redirect_uri": f"{s.public_base_url}/auth/callback",
        "code_verifier": req.code_verifier,
    }
    auth = (s.cognito_client_id, s.cognito_client_secret) if s.cognito_client_secret else None
    try:
        with httpx.Client(timeout=10, transport=token_http_transport) as http:
            r = http.post(f"https://{s.cognito_domain}/oauth2/token", data=data, auth=auth)
        r.raise_for_status()
        claims = verify_id_token(r.json()["id_token"], s, req.nonce)
    except (httpx.HTTPError, KeyError, ValueError, TokenError):
        return fail("token_exchange")

    groups = extract_groups(claims, s.groups_claim)
    username = str(claims.get("cognito:username") or claims.get("preferred_username") or "")
    email = str(claims.get("email") or "")
    if not roles_for(groups, s):
        audit.record(claims["sub"], "auth.login", actor_name=username, outcome="denied", ip=ip, detail={"reason": "no_role"})
        resp = RedirectResponse("/?login_error=no_role", status_code=302)
        resp.delete_cookie(state_cookie_name(s), path="/")
        return resp
    mfa = "idp" if proves_mfa(claims, s) else ""
    token, sess = create_session(db, s, claims["sub"], username, email, groups, mfa=mfa)
    audit.record(claims["sub"], "auth.login", actor_name=username, ip=ip, detail={"mfa": _mfa_state(sess.mfa)})
    resp = RedirectResponse(req.return_to, status_code=302)
    resp.delete_cookie(state_cookie_name(s), path="/")
    _set_session_cookie(resp, token)
    return resp


# ------------------------------------------------------------------ custom JWT


@router.get("/auth/jwt/login")
def jwt_login(return_to: str = "/", db: Session = Depends(get_db)):
    """Send the browser to the custom issuer, which returns it to
    /login/complete#token=<jwt>&state=<state>; the page then POSTs both to
    /auth/jwt/exchange. The token travels in the URL fragment, which browsers
    never send to servers or put in Referer headers."""
    s = get_settings()
    if not (s.jwt_configured and s.jwt_login_url):
        raise HTTPException(503, "custom JWT sign-in is not configured")
    state, nonce, _ = _new_login_request(db, "jwt", return_to)
    params = urlencode({"redirect_uri": f"{s.public_base_url}/login/complete", "state": state, "nonce": nonce})
    sep = "&" if urlsplit(s.jwt_login_url).query else "?"
    resp = RedirectResponse(f"{s.jwt_login_url}{sep}{params}", status_code=302)
    resp.set_cookie(state_cookie_name(s), state, httponly=True, secure=s.cookie_secure, samesite="lax", path="/", max_age=600)
    return resp


class JwtExchange(BaseModel):
    token: str = Field(min_length=1, max_length=16384)
    state: str = Field(min_length=1, max_length=200)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin", "")
    base = urlsplit(get_settings().public_base_url)
    return bool(origin) and origin == f"{base.scheme}://{base.netloc}"


@router.post("/auth/jwt/exchange")
def jwt_exchange(body: JwtExchange, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request)
    if not s.jwt_configured:
        raise HTTPException(404)

    def fail(reason: str, status: int = 400, sub: str = "anonymous", detail: str = "sign-in failed"):
        audit.record(sub, "auth.login", outcome="denied" if reason == "no_role" else "failure", ip=ip,
                     detail={"reason": reason, "method": "jwt"})
        resp = JSONResponse({"detail": detail}, status_code=status)
        resp.delete_cookie(state_cookie_name(s), path="/")
        return resp

    # Login CSRF: only our own page may hand over a token, and only for a
    # sign-in this browser started (state cookie + single-use server record).
    if not _same_origin(request):
        return fail("bad_origin", 403)
    cookie_state = request.cookies.get(state_cookie_name(s), "")
    if not cookie_state or not same(cookie_state, body.state):
        return fail("state_mismatch")
    req = _take_login_request(db, body.state, "jwt")
    if req is None:
        return fail("unknown_state")
    try:
        claims = verify_custom_jwt(body.token, s)
    except TokenError:
        return fail("invalid_token")
    nonce = claims.get("nonce")
    if (s.jwt_require_nonce or nonce is not None) and not same(str(nonce or ""), req.nonce):
        return fail("nonce_mismatch")
    # Each token may be exchanged once, so one lifted from browser history is useless.
    now = utcnow()
    db.execute(delete(ConsumedToken).where(ConsumedToken.expires_at < now))
    db.add(ConsumedToken(
        token_hash=sha256_hex(body.token),
        expires_at=datetime.fromtimestamp(float(claims["exp"]), timezone.utc) + timedelta(minutes=5),
    ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return fail("replay")
    username, email, groups = custom_identity(claims, s)
    if not roles_for(groups, s):
        return fail("no_role", 403, sub=claims["sub"], detail="no_role")
    mfa = "idp" if proves_mfa(claims, s) else ""
    token, sess = create_session(db, s, claims["sub"], username, email, groups, auth_method="jwt", mfa=mfa)
    audit.record(claims["sub"], "auth.login", actor_name=username, ip=ip, detail={"method": "jwt", "mfa": _mfa_state(sess.mfa)})
    resp = JSONResponse({"return_to": req.return_to})
    resp.delete_cookie(state_cookie_name(s), path="/")
    _set_session_cookie(resp, token)
    return resp


def _mfa_state(mfa: str) -> str:
    """For the audit log: how the session's second factor stands at sign-in."""
    return {"": "pending", "none": "not_needed"}.get(mfa, mfa)


class DevLogin(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._@-]+$")
    groups: list[str] = Field(default_factory=list, max_length=20)


@router.post("/auth/dev-login")
def dev_login(body: DevLogin, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    if not _dev_login_available():
        raise HTTPException(404)
    sub = f"dev:{body.username}"
    # Development sign-in proves nothing: where a second factor is needed, OpenViewer's authenticator code follows.
    token, sess = create_session(db, s, sub, body.username, "", sorted(set(body.groups)), auth_method="dev")
    audit.record(sub, "auth.login", actor_name=body.username, ip=client_ip(request),
                 detail={"mode": "dev", "mfa": _mfa_state(sess.mfa)})
    resp = Response(status_code=204)
    _set_session_cookie(resp, token)
    return resp


@router.post("/auth/logout")
def logout(request: Request, p: Principal | None = Depends(optional_principal), db: Session = Depends(get_db)):
    s = get_settings()
    if p is not None and not p.via_bearer:
        if not same(request.headers.get("x-csrf-token", ""), p.csrf_token):
            raise HTTPException(403, "CSRF token missing or invalid")
        sess = db.get(UserSession, p.session_hash)
        if sess:
            db.delete(sess)
            db.commit()
        audit.record(p.sub, "auth.logout", actor_name=p.display, ip=p.ip)
    logout_url = "/"
    method = p.auth_method if p is not None else ""
    if method == "jwt" and s.jwt_logout_url:
        logout_url = s.jwt_logout_url
    elif method == "cognito" and s.cognito_configured:
        logout_url = f"https://{s.cognito_domain}/logout?" + urlencode(
            {"client_id": s.cognito_client_id, "logout_uri": f"{s.public_base_url}/"}
        )
    resp = JSONResponse({"logout_url": logout_url})
    resp.delete_cookie(session_cookie_name(s), path="/")
    return resp


@router.get("/api/me")
def me(p: Principal = Depends(session_principal), db: Session = Depends(get_db)):
    """Who is signed in. ``mfa.required`` means only the second-factor step is open yet;
    ``mfa.mandatory`` that the site policy doesn't let this person turn it off."""
    row = None if p.via_bearer else db.get(UserMfa, p.sub)
    policy = mfa_policy(db, get_settings())
    return {
        "sub": p.sub,
        "name": p.display,
        "email": p.email,
        "roles": sorted(p.roles),
        "groups": p.groups,
        "needs_attending": needs_attending(db, p),  # a trainee who can't mark studies reviewed or add addenda
        "csrf_token": p.csrf_token,
        "idle_timeout_minutes": get_settings().session_idle_timeout_minutes,
        "mfa": {
            "required": p.mfa_pending,
            "method": p.mfa if p.mfa in MFA_DONE else None,  # idp | totp | recovery
            "policy": policy,  # off | optional | admins | required
            "mandatory": mfa_mandatory(policy, p.roles),
            "enrolled": bool(row and row.enabled),
            "recovery_left": len(row.recovery_hashes or []) if row and row.enabled else 0,
        },
    }
