"""Authentication and authorization.

Two sign-in methods, each enabled by configuring it; either or both may be on:

* **Cognito** (backend-for-frontend): the server runs the OAuth 2.0
  authorization-code flow with PKCE against the Cognito Hosted UI (which can
  federate to Entra ID, Okta, or any SAML/OIDC IdP) and verifies the ID token.
* **Custom JWT**: a token minted by another issuer (e.g. a token-exchange
  Lambda), verified against that issuer's public key, audience and lifetime.
  The browser hands it over once; it is single-use.

Either way the browser then holds only an opaque, HttpOnly session cookie;
tokens are not stored. API clients may instead send ``Authorization: Bearer``
with a Cognito access token or a custom JWT (``OV_ALLOW_BEARER_TOKENS``).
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
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .db import get_db
from .locations import Location
from .mfa import token_proves_mfa
from .models import KnownUser, SiteSetting, UserMfa, UserSession

ROLE_ADMIN, ROLE_DEV, ROLE_USER = "admin", "dev", "user"
# A trainee is a reader (they also get the user role) who cannot sign a report alone.
ROLE_TRAINEE = "trainee"
# The dev role alone sees system status, never patient data, whatever groups come with it.
STUDY_ROLES = {ROLE_ADMIN, ROLE_USER}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def same(a: str, b: str) -> bool:
    """Compare secrets in constant time. Any text is allowed (hmac.compare_digest refuses non-ASCII strings)."""
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


def pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def session_cookie_name(settings: Settings) -> str:
    return "__Host-ov_session" if settings.cookie_secure else "ov_session"


def state_cookie_name(settings: Settings) -> str:
    return "__Host-ov_state" if settings.cookie_secure else "ov_state"


# ------------------------------------------------------------------ tokens


class TokenError(Exception):
    pass


_jwk_clients: dict[str, jwt.PyJWKClient] = {}
# Tests may replace this with a function returning the Cognito signing key for a token.
signing_key_resolver: Callable[[str], object] | None = None


def _jwks_key(url: str, token: str):
    client = _jwk_clients.get(url)
    if client is None:
        client = _jwk_clients[url] = jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)
    return client.get_signing_key_from_jwt(token).key


def _signing_key(token: str, settings: Settings):
    if signing_key_resolver is not None:
        return signing_key_resolver(token)
    return _jwks_key(f"{settings.cognito_issuer}/.well-known/jwks.json", token)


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
    if not same(str(claims.get("nonce", "")), nonce):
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


def verify_custom_jwt(token: str, settings: Settings) -> dict:
    """Verify a token from the configured custom issuer (e.g. a token-exchange Lambda)."""
    if not settings.jwt_configured:
        raise TokenError("custom JWT issuer not configured")
    try:
        key = settings.jwt_public_key or _jwks_key(settings.jwt_jwks_url, token)
        # The algorithm allowlist is asymmetric-only (enforced in Settings), which
        # also rules out "none" and HS256-with-the-public-key confusion.
        claims = jwt.decode(
            token,
            key,
            algorithms=settings.jwt_algorithms,
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except (jwt.PyJWTError, ValueError) as exc:
        raise TokenError("invalid token") from exc
    try:
        lifetime = float(claims["exp"]) - float(claims["iat"])
    except (TypeError, ValueError) as exc:
        raise TokenError("invalid token times") from exc
    if lifetime > settings.jwt_max_lifetime_minutes * 60 or float(claims["iat"]) > utcnow().timestamp() + 30:
        raise TokenError("token lifetime not acceptable")
    if not isinstance(claims["sub"], str) or not 0 < len(claims["sub"]) <= 200:
        raise TokenError("invalid subject")
    return claims


def custom_identity(claims: dict, settings: Settings) -> tuple[str, str, list[str]]:
    """(username, email, groups) from a verified custom JWT."""
    email = claims.get(settings.jwt_email_claim)
    email = email if isinstance(email, str) else ""
    username = claims.get(settings.jwt_username_claim)
    username = username if isinstance(username, str) and username else (email or claims["sub"])
    return username[:200], email[:200], extract_groups(claims, settings.jwt_groups_claim)


def token_issuer(token: str) -> str:
    """The unverified ``iss`` claim, used only to pick which verifier to apply."""
    try:
        iss = jwt.decode(token, options={"verify_signature": False}).get("iss")
    except jwt.PyJWTError:
        return ""
    return iss if isinstance(iss, str) else ""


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
    auth_method: str = ""
    mfa: str = ""  # how the second factor was shown (idp, totp, recovery), or "" / "none"
    mfa_pending: bool = False  # signed in, but only the second-factor step is open
    extra: dict = field(default_factory=dict)

    @property
    def display(self) -> str:
        return self.username or self.email or self.sub

    def can_access(self, loc: Location) -> bool:
        """Whether they may see this location's studies: one of its groups, and a role that reads studies."""
        return bool(self.roles.intersection(STUDY_ROLES) and loc.groups.intersection(self.groups))


def roles_for(groups: list[str], settings: Settings) -> set[str]:
    g = set(groups)
    roles = set()
    if g & set(settings.admin_groups):
        roles.add(ROLE_ADMIN)
    if g & set(settings.dev_groups):
        roles.add(ROLE_DEV)
    if g & set(settings.user_groups):
        roles.add(ROLE_USER)
    if g & set(settings.trainee_groups):
        roles.update((ROLE_USER, ROLE_TRAINEE))
    return roles


def client_ip(request: Request) -> str:
    # Behind an ALB, uvicorn's --proxy-headers / --forwarded-allow-ips sets client.host.
    return request.client.host if request.client else ""


# ------------------------------------------------------------------ MFA policy

MFA_POLICY_KEY = "mfa_policy"
MFA_DONE = frozenset({"idp", "totp", "recovery"})


def mfa_policy(db: Session, settings: Settings) -> str:
    """The site's MFA policy: an administrator's choice, else OV_MFA_POLICY."""
    row = db.get(SiteSetting, MFA_POLICY_KEY)
    value = row.value.get("policy") if row is not None and isinstance(row.value, dict) else None
    return value if value in ("off", "optional", "admins", "required") else settings.mfa_policy


TRAINEE_RULES_KEY = "trainee_rules"


def attending_required(db: Session) -> bool:
    """An administrator's choice: whether addenda and marking a study reviewed are left to attendings. Off by default."""
    row = db.get(SiteSetting, TRAINEE_RULES_KEY)
    return row is not None and isinstance(row.value, dict) and row.value.get("require_attending") is True


def needs_attending(db: Session, p: Principal) -> bool:
    """Whether this person is a trainee whom that choice applies to."""
    return ROLE_TRAINEE in p.roles and attending_required(db)


def mfa_mandatory(policy: str, roles: set[str]) -> bool:
    """Whether the policy itself requires a second factor of someone with these roles."""
    return policy == "required" or (policy == "admins" and ROLE_ADMIN in roles)


def has_authenticator(db: Session, sub: str) -> bool:
    return bool(db.scalar(select(UserMfa.enabled).where(UserMfa.sub == sub)))


def mfa_needed(db: Session, settings: Settings, sub: str, roles: set[str]) -> bool:
    """Whether this person must show a second factor to use the app."""
    policy = mfa_policy(db, settings)
    if policy == "off":
        return False
    return mfa_mandatory(policy, roles) or has_authenticator(db, sub)


# ------------------------------------------------------------------ sessions


def proves_mfa(claims: dict, settings: Settings) -> bool:
    return token_proves_mfa(claims, settings.mfa_amr_values, settings.mfa_acr_values)


def create_session(
    db: Session, settings: Settings, sub: str, username: str, email: str, groups: list[str], auth_method: str = "cognito",
    mfa: str = "",
) -> tuple[str, UserSession]:
    """A new browser session. Without ``mfa`` it can only complete the second factor, if one is needed."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    if mfa not in MFA_DONE:
        mfa = "" if mfa_needed(db, settings, sub, roles_for(groups, settings)) else "none"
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
        auth_method=auth_method,
        mfa=mfa,
    )
    db.add(sess)
    # Remember who signed in (and with which groups) so studies can be assigned to them.
    known = db.get(KnownUser, sub)
    if known is None:
        known = KnownUser(sub=sub)
        db.add(known)
    known.name, known.groups, known.last_sign_in = (username or email or sub)[:200], list(groups), now
    # Opportunistic cleanup of expired sessions.
    db.execute(delete(UserSession).where(UserSession.expires_at < now))
    db.commit()
    return token, sess


def upgrade_session(db: Session, sess: UserSession, mfa: str) -> str:
    """Mark the second factor done and issue a new session id (no session fixation)."""
    token = secrets.token_urlsafe(32)
    fresh = UserSession(
        id_hash=sha256_hex(token), csrf_token=secrets.token_urlsafe(32), sub=sess.sub, username=sess.username,
        email=sess.email, groups=list(sess.groups or []), created_at=sess.created_at, last_seen=utcnow(),
        expires_at=sess.expires_at, auth_method=sess.auth_method, mfa=mfa,
    )
    db.delete(sess)
    db.add(fresh)
    db.commit()
    return token


def _principal_from_session(sess: UserSession, settings: Settings, ip: str, pending: bool) -> Principal:
    return Principal(
        sub=sess.sub,
        username=sess.username,
        email=sess.email,
        groups=list(sess.groups or []),
        roles=roles_for(list(sess.groups or []), settings),
        csrf_token=sess.csrf_token,
        session_hash=sess.id_hash,
        ip=ip,
        auth_method=sess.auth_method,
        mfa=sess.mfa or "",
        mfa_pending=pending,
    )


def optional_principal(request: Request, db: Session = Depends(get_db)) -> Principal | None:
    settings = get_settings()
    ip = client_ip(request)
    authz = request.headers.get("authorization", "")
    if authz.lower().startswith("bearer "):
        if not settings.allow_bearer_tokens or not settings.sso_configured:
            raise HTTPException(401, "bearer tokens not accepted")
        bearer = authz[7:].strip()
        if len(bearer) > 16384:
            raise HTTPException(401, "invalid token")
        iss = token_issuer(bearer)
        try:
            if settings.jwt_configured and iss == settings.jwt_issuer:
                claims = verify_custom_jwt(bearer, settings)
                username, email, groups = custom_identity(claims, settings)
                method = "jwt"
            elif settings.cognito_configured and iss == settings.cognito_issuer:
                claims = verify_access_token(bearer, settings)
                username, email = str(claims.get("username", "")), ""
                groups = extract_groups(claims, settings.groups_claim)
                method = "cognito"
            else:
                raise TokenError("unknown issuer")
        except TokenError:
            raise HTTPException(401, "invalid token") from None
        roles = roles_for(groups, settings)
        proven = proves_mfa(claims, settings)
        if not proven and roles and mfa_needed(db, settings, claims["sub"], roles):
            # A token can't carry an OpenViewer code, so where a second factor is
            # needed it must show a multi-factor sign-in, or it keeps only the dev
            # role (system status, no patient data).
            roles &= {ROLE_DEV}
            if not roles:
                raise HTTPException(401, "token does not show a multi-factor sign-in")
            groups = []
        return Principal(
            sub=claims["sub"], username=username, email=email, groups=groups,
            roles=roles, via_bearer=True, ip=ip, auth_method=method, mfa="idp" if proven else "none",
        )
    token = request.cookies.get(session_cookie_name(settings))
    if not token or len(token) > 200:
        return None
    sess = db.get(UserSession, sha256_hex(token))
    if sess is None:
        return None
    now = utcnow()
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    # Checked on every request, so a stricter policy, or an authenticator turned
    # on elsewhere, applies to sessions that are already open.
    pending = sess.mfa not in MFA_DONE and mfa_needed(db, settings, sess.sub, roles_for(list(sess.groups or []), settings))
    # A sign-in that stopped at the second factor is good for a few minutes only.
    abandoned = pending and not sess.mfa and aware(sess.created_at) + timedelta(minutes=settings.mfa_pending_minutes) <= now
    if aware(sess.expires_at) <= now or aware(sess.last_seen) + idle <= now or abandoned:
        db.delete(sess)
        db.commit()
        return None
    # Background polling must not keep a session alive: the client marks those requests.
    if request.headers.get("x-ov-background") != "1" and now - aware(sess.last_seen) > timedelta(seconds=15):
        sess.last_seen = now
        db.commit()
    return _principal_from_session(sess, settings, ip, pending)


def session_principal(request: Request, principal: Principal | None = Depends(optional_principal)) -> Principal:
    """Signed in, possibly still waiting for the second factor. Only for /api/me and the MFA steps."""
    if principal is None:
        raise HTTPException(401, "authentication required")
    if request.method not in SAFE_METHODS and not principal.via_bearer:
        sent = request.headers.get("x-csrf-token", "")
        if not sent or not same(sent, principal.csrf_token):
            raise HTTPException(403, "CSRF token missing or invalid")
    if not principal.roles:
        raise HTTPException(403, "no application role assigned")
    return principal


def current_principal(principal: Principal = Depends(session_principal)) -> Principal:
    if principal.mfa_pending:
        raise HTTPException(403, "mfa_required")
    return principal


def require_roles(*roles: str):
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if not p.roles.intersection(roles):
            raise HTTPException(403, "insufficient role")
        return p

    return dep
