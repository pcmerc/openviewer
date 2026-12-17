"""Custom JWT sign-in (e.g. tokens from a token-exchange Lambda), alone or alongside Cognito."""

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from .conftest import make_client, scan

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
EC_KEY = ec.generate_private_key(ec.SECP256R1())
PUB_PEM = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
ISS = "https://auth-lambda.example.org"
AUD = "openviewer"
ORIGIN = {"Origin": "https://testserver"}


def mint(nonce=None, groups=("ov-user", "eeg-icu"), key=KEY, alg="RS256", **over):
    now = int(time.time())
    claims = {"iss": ISS, "aud": AUD, "sub": "lambda-user-7", "iat": now, "exp": now + 300,
              "preferred_username": "jdoe", "email": "jdoe@example.org",
              "groups": list(groups) if groups is not None else None}
    if nonce is not None:
        claims["nonce"] = nonce
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm=alg)


def hs256_with_public_key(nonce):
    """A token HMAC-signed with the issuer's *public* key (PyJWT refuses to mint one)."""
    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=")

    now = int(time.time())
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps({"iss": ISS, "aud": AUD, "sub": "x", "iat": now, "exp": now + 60, "nonce": nonce,
                           "groups": ["ov-admin"]}).encode())
    sig = b64(hmac.new(PUB_PEM.encode(), head + b"." + body, hashlib.sha256).digest())
    return (head + b"." + body + b"." + sig).decode()


def _env(monkeypatch, **extra):
    env = {
        "OV_JWT_ISSUER": ISS, "OV_JWT_AUDIENCE": AUD,
        "OV_JWT_PUBLIC_KEY": PUB_PEM.replace("\n", "\\n"),  # as it would arrive in a one-line env var
        "OV_JWT_LOGIN_URL": "https://auth-lambda.example.org/start?app=ov",
        "OV_JWT_LOGOUT_URL": "https://auth-lambda.example.org/logout",
        "OV_ALLOW_BEARER_TOKENS": "true",
    }
    env.update(extra)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app.config import get_settings

    get_settings.cache_clear()


@pytest.fixture
def jwt_client(app_env, monkeypatch):
    _env(monkeypatch)
    with make_client() as c:
        scan(c)
        yield c


def start(c, return_to="/study/x"):
    r = c.get("/auth/jwt/login", params={"return_to": return_to}, follow_redirects=False)
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    assert url.netloc == "auth-lambda.example.org" and url.path == "/start"
    q = parse_qs(url.query)
    assert q["app"] == ["ov"] and q["redirect_uri"] == ["https://testserver/login/complete"]
    return q["state"][0], q["nonce"][0]


def exchange(c, token, state, headers=ORIGIN):
    return c.post("/auth/jwt/exchange", json={"token": token, "state": state}, headers=headers)


def test_config_lists_providers(jwt_client):
    cfg = jwt_client.get("/auth/config").json()
    assert cfg["mode"] == "sso" and [p["id"] for p in cfg["providers"]] == ["jwt"]
    assert "dev_groups" not in cfg  # group names are never disclosed before sign-in outside dev mode
    # Dev sign-in is off whenever any SSO method is configured.
    assert jwt_client.post("/auth/dev-login", json={"username": "x", "groups": ["ov-admin"]}).status_code == 404
    # Cognito is not configured, so its login is unavailable.
    assert jwt_client.get("/auth/login", follow_redirects=False).status_code == 503


def test_jwt_sign_in_and_logout(jwt_client):
    c = jwt_client
    state, nonce = start(c)
    r = exchange(c, mint(nonce, amr=["pwd", "mfa"]), state)  # the issuer did MFA
    assert r.status_code == 200 and r.json() == {"return_to": "/study/x"}
    assert "__Host-ov_session" in r.headers["set-cookie"]
    me = c.get("/api/me").json()
    assert me["name"] == "jdoe" and me["sub"] == "lambda-user-7" and me["roles"] == ["user"]
    assert me["mfa"]["required"] is False and me["mfa"]["method"] == "idp"
    assert [s["location"]["id"] for s in c.get("/api/studies").json()["items"]] == ["icu"]
    r = c.post("/auth/logout", headers={"X-CSRF-Token": me["csrf_token"]})
    assert r.json()["logout_url"] == "https://auth-lambda.example.org/logout"
    assert c.get("/api/me").status_code == 401


def test_token_is_single_use(jwt_client):
    c = jwt_client
    state, nonce = start(c)
    token = mint(nonce)
    assert exchange(c, token, state).status_code == 200
    c.cookies.clear()
    state2, _ = start(c)
    assert exchange(c, token, state2).status_code == 400  # replay
    # The state is single-use too.
    c.cookies.clear()
    assert exchange(c, mint(), state).status_code == 400


def test_login_csrf_defences(jwt_client):
    c = jwt_client
    state, nonce = start(c)
    assert exchange(c, mint(nonce), state, headers={}).status_code == 403  # no Origin
    state, nonce = start(c)
    assert exchange(c, mint(nonce), state, headers={"Origin": "https://evil.example"}).status_code == 403
    # A state this browser did not start (no / different state cookie).
    state, nonce = start(c)
    c.cookies.clear()
    assert exchange(c, mint(nonce), state).status_code == 400
    assert c.get("/api/me").status_code == 401


def test_cognito_state_not_valid_for_jwt(app_env, monkeypatch):
    _env(monkeypatch, OV_COGNITO_REGION="us-east-1", OV_COGNITO_USER_POOL_ID="us-east-1_TEST",
         OV_COGNITO_CLIENT_ID="client123", OV_COGNITO_DOMAIN="auth.example.org")
    with make_client() as c:
        cfg = c.get("/auth/config").json()
        assert [p["id"] for p in cfg["providers"]] == ["cognito", "jwt"]
        r = c.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
        assert exchange(c, mint(), state).status_code == 400


@pytest.mark.parametrize(
    "make",
    [
        lambda n: mint(n, aud="someone-else"),
        lambda n: mint(n, iss="https://evil.example"),
        lambda n: mint(n, exp=int(time.time()) - 120),
        lambda n: mint(n, exp=int(time.time()) + 3 * 3600),  # lifetime above the 60 min limit
        lambda n: mint(n, iat=int(time.time()) + 3600, exp=int(time.time()) + 3700),  # issued in the future
        lambda n: mint(n, sub=None),
        lambda n: mint(n, key=OTHER_KEY),
        lambda n: mint(n, key=EC_KEY, alg="ES256"),  # allowed alg, wrong key
        lambda n: mint("wrong-nonce"),
        lambda n: hs256_with_public_key(n),  # algorithm confusion
        lambda n: jwt.encode({"iss": ISS, "aud": AUD, "sub": "x", "iat": int(time.time()), "exp": int(time.time()) + 60,
                              "nonce": n}, None, algorithm="none"),
        lambda n: "not-a-jwt",
    ],
)
def test_rejects_bad_tokens(jwt_client, make):
    c = jwt_client
    state, nonce = start(c)
    assert exchange(c, make(nonce), state).status_code == 400
    assert c.get("/api/me").status_code == 401


def test_nonce_can_be_required(app_env, monkeypatch):
    _env(monkeypatch, OV_JWT_REQUIRE_NONCE="true")
    with make_client() as c:
        state, _ = start(c)
        assert exchange(c, mint(), state).status_code == 400  # no nonce claim
        state, nonce = start(c)
        assert exchange(c, mint(nonce), state).status_code == 200


def test_no_role_is_denied(jwt_client):
    c = jwt_client
    state, nonce = start(c)
    r = exchange(c, mint(nonce, groups=["eeg-icu"]), state)
    assert r.status_code == 403 and r.json()["detail"] == "no_role"
    assert c.get("/api/me").status_code == 401


def test_groups_claim_and_jwks(app_env, monkeypatch):
    """Groups can come from another claim, and keys from a JWKS endpoint."""
    from app import auth

    _env(monkeypatch, OV_JWT_PUBLIC_KEY="", OV_JWT_JWKS_URL="https://auth-lambda.example.org/jwks.json",
         OV_JWT_GROUPS_CLAIM="custom:roles")
    calls = []

    def fake_jwks(url, token):
        calls.append(url)
        return KEY.public_key()

    monkeypatch.setattr(auth, "_jwks_key", fake_jwks)
    with make_client() as c:
        state, nonce = start(c)
        token = mint(nonce, groups=None, **{"custom:roles": "ov-admin,eeg-emu"})
        assert exchange(c, token, state).status_code == 200
        assert c.get("/api/me").json()["roles"] == ["admin"]
    assert calls == ["https://auth-lambda.example.org/jwks.json"]


def test_jwt_without_mfa_optional_policy(jwt_client):
    c = jwt_client
    state, nonce = start(c)
    assert exchange(c, mint(nonce, amr=["pwd"]), state).status_code == 200
    me = c.get("/api/me").json()
    assert me["mfa"]["required"] is False and me["mfa"]["policy"] == "optional" and me["mfa"]["method"] is None
    assert c.get("/api/studies").status_code == 200


def test_jwt_without_mfa_needs_authenticator(jwt_client, monkeypatch):
    from .conftest import complete_mfa, server_policy

    server_policy(monkeypatch, "required")
    c = jwt_client
    state, nonce = start(c)
    assert exchange(c, mint(nonce, amr=["pwd"]), state).status_code == 200
    me = c.get("/api/me").json()
    assert me["mfa"] == {"required": True, "method": None, "enrolled": False, "recovery_left": 0,
                         "policy": "required", "mandatory": True}
    r = c.get("/api/studies")
    assert r.status_code == 403 and r.json()["detail"] == "mfa_required"
    complete_mfa(c)
    assert c.get("/api/studies").status_code == 200


def test_bearer_custom_jwt(jwt_client, monkeypatch):
    from .conftest import server_policy

    c = jwt_client
    c.cookies.clear()
    r = c.get("/api/studies", headers={"Authorization": f"Bearer {mint(amr=['mfa'])}"})
    assert r.status_code == 200 and [s["location"]["id"] for s in r.json()["items"]] == ["icu"]
    # Optional policy: a token without MFA works for someone with no authenticator...
    assert c.get("/api/studies", headers={"Authorization": f"Bearer {mint()}"}).status_code == 200
    # ...but not for someone who turned one on (a token can't carry OpenViewer's code).
    import app.db as dbmod
    from app.models import UserMfa

    with dbmod.session_factory()() as s:
        s.add(UserMfa(sub="lambda-user-9", secret_enc="v1:x", enabled=True, recovery_hashes=[]))
        s.commit()
    r = c.get("/api/studies", headers={"Authorization": f"Bearer {mint(sub='lambda-user-9')}"})
    assert r.status_code == 401 and "multi-factor" in r.json()["detail"]
    assert c.get("/api/studies", headers={"Authorization": f"Bearer {mint(sub='lambda-user-9', amr=['mfa'])}"}).status_code == 200
    # ...but where a second factor is required it is refused for readers, and keeps only the dev role.
    server_policy(monkeypatch, "required")
    r = c.get("/api/studies", headers={"Authorization": f"Bearer {mint()}"})
    assert r.status_code == 401 and "multi-factor" in r.json()["detail"]
    r = c.get("/api/me", headers={"Authorization": f"Bearer {mint(groups=('ov-dev', 'ov-user', 'eeg-icu'))}"})
    assert r.status_code == 200 and r.json()["roles"] == ["dev"]
    for bad in (mint(aud="x"), mint(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TEST"), "x" * 20000):
        assert c.get("/api/studies", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


@pytest.mark.parametrize(
    "env, msg",
    [
        ({"OV_JWT_ALGORITHMS": '["HS256"]'}, "OV_JWT_ALGORITHMS"),
        ({"OV_JWT_ALGORITHMS": '["none"]'}, "OV_JWT_ALGORITHMS"),
        ({"OV_JWT_JWKS_URL": "https://x/jwks", "OV_JWT_PUBLIC_KEY": "pem"}, "only one"),
        ({"OV_ENVIRONMENT": "production", "OV_JWT_JWKS_URL": "http://x/jwks", "OV_PUBLIC_BASE_URL": "https://a"}, "https"),
        ({"OV_ENVIRONMENT": "production", "OV_PUBLIC_BASE_URL": "https://a", "OV_MFA_SECRET_KEY": ""}, "OV_MFA_SECRET_KEY must be set"),
        ({"OV_MFA_SECRET_KEY": "dG9vIHNob3J0"}, "exactly 32 bytes"),
        ({"OV_MFA_SECRET_KEY": "!!!"}, "32 bytes|base64"),
        ({"OV_MFA_POLICY": "sometimes"}, "OV_MFA_POLICY"),
    ],
)
def test_config_guards(monkeypatch, env, msg):
    from app.config import Settings

    monkeypatch.setenv("OV_MFA_SECRET_KEY", base64.b64encode(b"k" * 32).decode())
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError, match=msg):
        Settings()
