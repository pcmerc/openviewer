"""Login, logout and the current-user endpoint."""

from __future__ import annotations

import hmac
import secrets
from datetime import timedelta
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .. import audit
from ..auth import (
    Principal,
    TokenError,
    aware,
    client_ip,
    create_session,
    current_principal,
    extract_groups,
    optional_principal,
    pkce_challenge,
    roles_for,
    session_cookie_name,
    sha256_hex,
    state_cookie_name,
    utcnow,
    verify_id_token,
)
from ..config import get_settings
from ..db import get_db
from ..models import LoginRequest, UserSession

router = APIRouter()

# Tests can swap the HTTP transport used to reach the Cognito token endpoint.
token_http_transport: httpx.BaseTransport | None = None


def _safe_return_to(value: str | None) -> str:
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value or len(value) > 300:
        return "/"
    return value


def _set_session_cookie(resp: Response, token: str) -> None:
    s = get_settings()
    resp.set_cookie(
        session_cookie_name(s), token, httponly=True, secure=s.cookie_secure, samesite="lax", path="/",
        max_age=s.session_absolute_timeout_hours * 3600,
    )


@router.get("/auth/config")
def auth_config():
    s = get_settings()
    mode = "cognito" if s.cognito_configured else ("dev" if s.dev_auth_enabled else "unconfigured")
    return {"mode": mode, "idle_timeout_minutes": s.session_idle_timeout_minutes}


@router.get("/auth/login")
def login(return_to: str = "/", db: Session = Depends(get_db)):
    s = get_settings()
    if not s.cognito_configured:
        raise HTTPException(503, "SSO is not configured")
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    now = utcnow()
    db.execute(delete(LoginRequest).where(LoginRequest.expires_at < now))
    db.add(
        LoginRequest(
            state_hash=sha256_hex(state), nonce=nonce, code_verifier=verifier,
            return_to=_safe_return_to(return_to), expires_at=now + timedelta(minutes=10),
        )
    )
    db.commit()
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
    if not cookie_state or not hmac.compare_digest(cookie_state, state):
        return fail("state_mismatch")
    req = db.get(LoginRequest, sha256_hex(state))
    if req is None:
        return fail("unknown_state")
    db.delete(req)  # single use
    db.commit()
    if aware(req.expires_at) < utcnow():
        return fail("expired")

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
    token, _ = create_session(db, s, claims["sub"], username, email, groups)
    audit.record(claims["sub"], "auth.login", actor_name=username, ip=ip)
    resp = RedirectResponse(req.return_to, status_code=302)
    resp.delete_cookie(state_cookie_name(s), path="/")
    _set_session_cookie(resp, token)
    return resp


class DevLogin(BaseModel):
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._@-]+$")
    groups: list[str] = Field(default_factory=list, max_length=20)


@router.post("/auth/dev-login")
def dev_login(body: DevLogin, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    if not s.dev_auth_enabled or s.environment == "production" or s.cognito_configured:
        raise HTTPException(404)
    sub = f"dev:{body.username}"
    token, _ = create_session(db, s, sub, body.username, "", sorted(set(body.groups)))
    audit.record(sub, "auth.login", actor_name=body.username, ip=client_ip(request), detail={"mode": "dev"})
    resp = Response(status_code=204)
    _set_session_cookie(resp, token)
    return resp


@router.post("/auth/logout")
def logout(request: Request, p: Principal | None = Depends(optional_principal), db: Session = Depends(get_db)):
    s = get_settings()
    if p is not None and not p.via_bearer:
        if not hmac.compare_digest(request.headers.get("x-csrf-token", ""), p.csrf_token):
            raise HTTPException(403, "CSRF token missing or invalid")
        sess = db.get(UserSession, p.session_hash)
        if sess:
            db.delete(sess)
            db.commit()
        audit.record(p.sub, "auth.logout", actor_name=p.display, ip=p.ip)
    logout_url = "/"
    if s.cognito_configured:
        logout_url = f"https://{s.cognito_domain}/logout?" + urlencode(
            {"client_id": s.cognito_client_id, "logout_uri": f"{s.public_base_url}/"}
        )
    resp = JSONResponse({"logout_url": logout_url})
    resp.delete_cookie(session_cookie_name(s), path="/")
    return resp


@router.get("/api/me")
def me(p: Principal = Depends(current_principal)):
    return {
        "sub": p.sub,
        "name": p.display,
        "email": p.email,
        "roles": sorted(p.roles),
        "groups": p.groups,
        "csrf_token": p.csrf_token,
        "idle_timeout_minutes": get_settings().session_idle_timeout_minutes,
    }
