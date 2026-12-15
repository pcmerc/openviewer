"""Authentication (AWS Cognito OIDC) and authorization.

Browser flow (backend-for-frontend): the server runs the OAuth 2.0
authorization-code flow with PKCE against the Cognito Hosted UI (which can
federate to Entra ID, Okta, or any SAML/OIDC IdP), verifies the ID token,
and issues an opaque, HttpOnly session cookie. Tokens are never exposed to
browser JavaScript and are not stored.

API clients may optionally send ``Authorization: Bearer <access token>``
issued by the same user pool (``OV_ALLOW_BEARER_TOKENS``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .locations import Location
from .models import UserSession

ROLE_ADMIN, ROLE_DEV, ROLE_USER = "admin", "dev", "user"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def session_cookie_name(settings: Settings) -> str:
    return "__Host-ov_session" if settings.cookie_secure else "ov_session"


def state_cookie_name(settings: Settings) -> str:
    return "__Host-ov_state" if settings.cookie_secure else "ov_state"


# ------------------------------------------------------------------ tokens


class TokenError(Exception):
    pass


_jwk_client: jwt.PyJWKClient | None = None
# Tests may replace this with a function returning the signing key for a token.
signing_key_resolver: Callable[[str], object] | None = None


def _signing_key(token: str, settings: Settings):
    global _jwk_client
    if signing_key_resolver is not None:
        return signing_key_resolver(token)
    if _jwk_client is None:
        _jwk_client = jwt.PyJWKClient(f"{settings.cognito_issuer}/.well-known/jwks.json", cache_keys=True, lifespan=3600)
    return _jwk_client.get_signing_key_from_jwt(token).key


def verify_id_token(token: str, settings: Settings, nonce: str) -> dict:
    try:
        claims = jwt.decode(
            token,
            _signing_key(token, settings),
            algorithms=["RS256"],
            audience=settings.cognito_client_id,
            issuer=settings.cognito_issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except jwt.PyJWTError as exc:
        raise TokenError("invalid id token") from exc
    if claims.get("token_use") != "id":
        raise TokenError("not an id token")
    if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise TokenError("nonce mismatch")
    return claims


def verify_access_token(token: str, settings: Settings) -> dict:
    try:
        claims = jwt.decode(
            token,
            _signing_key(token, settings),
            algorithms=["RS256"],
            issuer=settings.cognito_issuer,
            options={"require": ["exp", "iat", "iss", "sub"], "verify_aud": False},
            leeway=30,
        )
    except jwt.PyJWTError as exc:
        raise TokenError("invalid access token") from exc
    if claims.get("token_use") != "access" or claims.get("client_id") != settings.cognito_client_id:
        raise TokenError("token not issued for this client")
    return claims


def extract_groups(claims: dict, claim_name: str) -> list[str]:
    raw = claims.get(claim_name)
    if raw is None:
        return []
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except ValueError:
                raw = []
        else:
            raw = [g for g in s.replace(",", " ").split() if g]
    if not isinstance(raw, list):
        return []
    return sorted({str(g)[:200] for g in raw if g})[:500]


# ------------------------------------------------------------------ principal


@dataclass
class Principal:
    sub: str
    username: str
    email: str
    groups: list[str]
    roles: set[str]
    csrf_token: str = ""
    via_bearer: bool = False
    session_hash: str = ""
    ip: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def display(self) -> str:
        return self.username or self.email or self.sub

    def can_access(self, loc: Location) -> bool:
        return bool(loc.groups.intersection(self.groups))


def roles_for(groups: list[str], settings: Settings) -> set[str]:
    g = set(groups)
    roles = set()
    if g & set(settings.admin_groups):
        roles.add(ROLE_ADMIN)
    if g & set(settings.dev_groups):
        roles.add(ROLE_DEV)
    if g & set(settings.user_groups):
        roles.add(ROLE_USER)
    return roles


def client_ip(request: Request) -> str:
    # Behind an ALB, uvicorn's --proxy-headers / --forwarded-allow-ips sets client.host.
    return request.client.host if request.client else ""


# ------------------------------------------------------------------ sessions


def create_session(db: Session, settings: Settings, sub: str, username: str, email: str, groups: list[str]) -> tuple[str, UserSession]:
    token = secrets.token_urlsafe(32)
    now = utcnow()
    sess = UserSession(
        id_hash=sha256_hex(token),
        csrf_token=secrets.token_urlsafe(32),
        sub=sub,
        username=username[:200],
        email=email[:200],
        groups=groups,
        created_at=now,
        last_seen=now,
        expires_at=now + timedelta(hours=settings.session_absolute_timeout_hours),
    )
    db.add(sess)
    # Opportunistic cleanup of expired sessions.
    db.execute(delete(UserSession).where(UserSession.expires_at < now))
    db.commit()
    return token, sess


def _principal_from_session(sess: UserSession, settings: Settings, ip: str) -> Principal:
    return Principal(
        sub=sess.sub,
        username=sess.username,
        email=sess.email,
        groups=list(sess.groups or []),
        roles=roles_for(list(sess.groups or []), settings),
        csrf_token=sess.csrf_token,
        session_hash=sess.id_hash,
        ip=ip,
    )


def optional_principal(request: Request, db: Session = Depends(get_db)) -> Principal | None:
    settings = get_settings()
    ip = client_ip(request)
    authz = request.headers.get("authorization", "")
    if authz.lower().startswith("bearer "):
        if not settings.allow_bearer_tokens or not settings.cognito_configured:
            raise HTTPException(401, "bearer tokens not accepted")
        try:
            claims = verify_access_token(authz[7:].strip(), settings)
        except TokenError:
            raise HTTPException(401, "invalid token") from None
        groups = extract_groups(claims, settings.groups_claim)
        return Principal(
            sub=claims["sub"], username=str(claims.get("username", "")), email="",
            groups=groups, roles=roles_for(groups, settings), via_bearer=True, ip=ip,
        )
    token = request.cookies.get(session_cookie_name(settings))
    if not token or len(token) > 200:
        return None
    sess = db.get(UserSession, sha256_hex(token))
    if sess is None:
        return None
    now = utcnow()
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    if aware(sess.expires_at) <= now or aware(sess.last_seen) + idle <= now:
        db.delete(sess)
        db.commit()
        return None
    # Background polling must not keep a session alive: the client marks those requests.
    if request.headers.get("x-ov-background") != "1" and now - aware(sess.last_seen) > timedelta(seconds=15):
        sess.last_seen = now
        db.commit()
    return _principal_from_session(sess, settings, ip)


def current_principal(request: Request, principal: Principal | None = Depends(optional_principal)) -> Principal:
    if principal is None:
        raise HTTPException(401, "authentication required")
    if request.method not in SAFE_METHODS and not principal.via_bearer:
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not hmac.compare_digest(sent, principal.csrf_token):
            raise HTTPException(403, "CSRF token missing or invalid")
    if not principal.roles:
        raise HTTPException(403, "no application role assigned")
    return principal


def require_roles(*roles: str):
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if not p.roles.intersection(roles):
            raise HTTPException(403, "insufficient role")
        return p

    return dep
