"""Multi-factor authentication with the "required" policy: the gate, authenticator set-up,
codes, lockout, recovery, admin reset. The other policies are in test_mfa_policy.py."""

import json
from datetime import timedelta

import pytest

from app import mfa
from app.models import UserMfa, UserSession

from .conftest import server_policy, totp_now, totp_secret
from .test_api import client, dev_login  # noqa: F401  (fixture)

COOKIE = "__Host-ov_session"


@pytest.fixture(autouse=True)
def required(monkeypatch):
    server_policy(monkeypatch, "required")


def test_rfc6238_vectors(monkeypatch):
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890"
    for t, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
        assert mfa.code_at(secret, t // 30) == code
    monkeypatch.setattr(mfa, "_now", lambda: 59.0)
    assert mfa.verify_totp(secret, "287 082", 0) == 1
    assert mfa.verify_totp(secret, "287082", 1) is None  # that step was already used
    assert mfa.verify_totp(secret, "28708", 0) is None and mfa.verify_totp(secret, "abcdef", 0) is None


def test_token_proof():
    amr, acr = ["mfa", "hwk", "otp"], ["urn:example:mfa"]
    assert mfa.token_proves_mfa({"amr": ["pwd", "MFA"]}, amr, acr)
    assert mfa.token_proves_mfa({"amr": "otp"}, amr, acr)
    assert mfa.token_proves_mfa({"acr": "urn:example:mfa"}, amr, acr)
    assert not mfa.token_proves_mfa({"amr": ["pwd"]}, amr, acr)
    assert not mfa.token_proves_mfa({"amr": [1, None], "acr": ""}, amr, acr)
    assert not mfa.token_proves_mfa({}, amr, [])


def test_enrol_then_sign_in_again(client):
    import app.db as dbmod

    assert client.post("/auth/dev-login", json={"username": "alice", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    me = client.get("/api/me").json()
    assert me["mfa"] == {"required": True, "method": None, "enrolled": False, "recovery_left": 0,
                         "policy": "required", "mandatory": True}
    h = {"X-CSRF-Token": me["csrf_token"]}
    # Nothing but the second factor is open yet.
    for url in ("/api/studies", "/api/montages", "/api/categories"):
        r = client.get(url)
        assert r.status_code == 403 and r.json()["detail"] == "mfa_required", url
    assert client.post("/auth/mfa/verify", json={"code": "123456"}, headers=h).status_code == 409  # nothing set up
    assert client.post("/auth/mfa/setup").status_code == 403  # CSRF still applies

    r = client.post("/auth/mfa/setup", headers=h)
    assert r.status_code == 200
    secret = r.json()["secret"]
    assert r.json()["uri"].startswith("otpauth://totp/OpenViewer%3Aalice?secret=" + secret)
    with dbmod.session_factory()() as s:
        row = s.get(UserMfa, "dev:alice")
        assert secret not in row.secret_enc and row.secret_enc.startswith("v1:") and not row.enabled
    assert totp_secret("dev:alice") == secret

    assert client.post("/auth/mfa/enable", json={"code": "000000"}, headers=h).status_code == 400
    old_cookie = client.cookies.get(COOKIE)
    r = client.post("/auth/mfa/enable", json={"code": totp_now("dev:alice")}, headers=h)
    assert r.status_code == 200
    codes = r.json()["recovery_codes"]
    assert len(codes) == 10 and len(set(codes)) == 10
    # A new session id is issued; the pre-MFA one is gone.
    assert client.cookies.get(COOKIE) != old_cookie
    me = client.get("/api/me").json()
    assert me["mfa"] == {"required": False, "method": "totp", "enrolled": True, "recovery_left": 10,
                         "policy": "required", "mandatory": True}
    assert client.get("/api/studies").status_code == 200
    assert client.post("/auth/mfa/setup", headers={"X-CSRF-Token": me["csrf_token"]}).status_code == 409
    from fastapi.testclient import TestClient

    stale = TestClient(client.app, base_url="https://testserver")
    stale.cookies.set(COOKIE, old_cookie)
    assert stale.get("/api/me").status_code == 401

    # Next sign-in: a code from the same 30 seconds is a replay; a fresh one works.
    assert client.post("/auth/dev-login", json={"username": "alice", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    h = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    used = mfa.code_at(secret, mfa.current_step())
    assert client.post("/auth/mfa/verify", json={"code": used}, headers=h).status_code == 400
    assert client.post("/auth/mfa/verify", json={"code": totp_now("dev:alice")}, headers=h).status_code == 200

    # A recovery code works once, in any case and spacing.
    assert client.post("/auth/dev-login", json={"username": "alice", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    h = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    r = client.post("/auth/mfa/verify", json={"code": " " + codes[0].upper().replace("-", " ") + " "}, headers=h)
    assert r.status_code == 200 and r.json()["recovery_left"] == 9
    assert client.get("/api/me").json()["mfa"]["method"] == "recovery"
    assert client.post("/auth/dev-login", json={"username": "alice", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    h = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    assert client.post("/auth/mfa/verify", json={"code": codes[0]}, headers=h).status_code == 400

    # New recovery codes need a current authenticator code and replace the old ones.
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    assert client.post("/auth/mfa/recovery-codes", json={"code": "999999"}, headers=h).status_code == 400
    r = client.post("/auth/mfa/recovery-codes", json={"code": totp_now("dev:alice")}, headers=h)
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10
    assert client.post("/auth/dev-login", json={"username": "alice", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    h = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    assert client.post("/auth/mfa/verify", json={"code": codes[1]}, headers=h).status_code == 400

    # Audit: every step recorded, no secrets or codes.
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    events = client.get("/api/admin/audit", params={"actor": "dev:alice"}).json()["items"]
    acts = [e["action"] for e in events]
    for a in ("auth.mfa_setup", "auth.mfa_enroll", "auth.mfa_verify", "auth.mfa_failed", "auth.mfa_recovery_codes"):
        assert a in acts, a
    blob = json.dumps(events)
    assert secret not in blob and codes[0] not in blob and codes[2] not in blob


def test_lockout(client):
    import app.db as dbmod

    dev_login(client, "bob")
    assert client.post("/auth/dev-login", json={"username": "bob", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    h = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    for i in range(4):
        assert client.post("/auth/mfa/verify", json={"code": "000000"}, headers=h).status_code == 400
    r = client.post("/auth/mfa/verify", json={"code": "000000"}, headers=h)
    assert r.status_code == 429 and "15 minutes" in r.json()["detail"]
    # Locked: even the right code is refused until the lock ends.
    assert client.post("/auth/mfa/verify", json={"code": totp_now("dev:bob")}, headers=h).status_code == 429
    with dbmod.session_factory()() as s:
        row = s.get(UserMfa, "dev:bob")
        row.locked_until = row.locked_until - timedelta(minutes=16)
        s.commit()
    assert client.post("/auth/mfa/verify", json={"code": totp_now("dev:bob")}, headers=h).status_code == 200


def test_pending_session_expires(client):
    import app.db as dbmod

    assert client.post("/auth/dev-login", json={"username": "carol", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    assert client.get("/api/me").status_code == 200
    with dbmod.session_factory()() as s:
        sess = s.query(UserSession).filter_by(sub="dev:carol").one()
        sess.created_at = sess.created_at - timedelta(minutes=11)
        s.commit()
    assert client.get("/api/me").status_code == 401


def test_admin_reset(client):
    from fastapi.testclient import TestClient

    other = TestClient(client.app, base_url="https://testserver")
    dev_login(other, "dave")
    assert other.get("/api/studies").status_code == 200

    h = {"X-CSRF-Token": dev_login(client, "alice")}
    assert client.post("/api/admin/mfa-reset", json={"user": "dev:dave"}, headers=h).status_code == 403
    assert client.get("/api/admin/users").status_code == 403

    h = {"X-CSRF-Token": dev_login(client, "root", ["ov-admin", "eeg-icu"])}
    users = {u["id"]: u for u in client.get("/api/admin/users").json()["items"]}
    assert users["dev:dave"]["authenticator"] == "enabled" and users["dev:dave"]["recovery_left"] == 10
    assert users["dev:root"]["me"] is True
    r = client.post("/api/admin/mfa-reset", json={"user": "dev:root"}, headers=h)
    assert r.status_code == 403 and "another administrator" in r.json()["detail"]
    assert client.post("/api/admin/mfa-reset", json={"user": "dev:nobody"}, headers=h).status_code == 404
    assert client.post("/api/admin/mfa-reset", json={"user": "dev:dave"}, headers=h).status_code == 200
    # Dave is signed out everywhere and sets up a new authenticator next time.
    assert other.get("/api/studies").status_code == 401
    assert other.post("/auth/dev-login", json={"username": "dave", "groups": ["ov-user", "eeg-icu"]}).status_code == 204
    assert other.get("/api/me").json()["mfa"]["enrolled"] is False
    ev = client.get("/api/admin/audit", params={"action": "admin.mfa_reset"}).json()["items"]
    assert ev[0]["detail"]["user"] == "dev:dave" and ev[0]["detail"]["sessions_ended"] == 1
