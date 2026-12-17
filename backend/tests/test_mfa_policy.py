"""MFA policies: off, optional (the default), admins, required; turning your own authenticator on and off."""

from datetime import timedelta

from fastapi.testclient import TestClient

from app.models import UserSession

from .conftest import complete_mfa, totp_now
from .test_api import client, dev_login  # noqa: F401  (fixture)

COOKIE = "__Host-ov_session"
ALICE = ["ov-user", "eeg-icu"]
ROOT = ["ov-admin", "eeg-icu"]


def other_client(client):
    return TestClient(client.app, base_url="https://testserver")


def sign_in(c, user, groups=ALICE):
    """Sign in without completing any second factor; returns the CSRF header."""
    assert c.post("/auth/dev-login", json={"username": user, "groups": groups}).status_code == 204
    return {"X-CSRF-Token": c.get("/api/me").json()["csrf_token"]}


def turn_on(c, sub, h):
    assert c.post("/auth/mfa/setup", headers=h).status_code == 200
    r = c.post("/auth/mfa/enable", json={"code": totp_now(sub)}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["recovery_codes"]


def set_policy(c, policy):
    h = {"X-CSRF-Token": c.get("/api/me").json()["csrf_token"]}
    return c.put("/api/admin/mfa-policy", json={"policy": policy}, headers=h)


def test_optional_turn_on_and_off(client):
    h = sign_in(client, "alice")
    me = client.get("/api/me").json()
    assert me["mfa"] == {"required": False, "method": None, "enrolled": False, "recovery_left": 0,
                         "policy": "optional", "mandatory": False}
    assert client.get("/api/studies").status_code == 200
    assert client.post("/auth/mfa/disable", json={"code": "123456"}, headers=h).status_code == 409

    # Alice is also signed in on another computer.
    laptop = other_client(client)
    sign_in(laptop, "alice")
    assert laptop.get("/api/studies").status_code == 200

    # Turning it on in Settings: this session counts as verified (with a new id)...
    old = client.cookies.get(COOKIE)
    codes = turn_on(client, "dev:alice", h)
    assert client.cookies.get(COOKIE) != old
    me = client.get("/api/me").json()
    assert me["mfa"]["method"] == "totp" and me["mfa"]["enrolled"] and not me["mfa"]["required"]
    assert client.get("/api/studies").status_code == 200
    # ...and the other open session now asks for a code (without signing her out).
    r = laptop.get("/api/studies")
    assert r.status_code == 403 and r.json()["detail"] == "mfa_required"
    complete_mfa(laptop)
    assert laptop.get("/api/studies").status_code == 200

    # The next sign-in asks for it.
    h = sign_in(client, "alice")
    assert client.get("/api/me").json()["mfa"]["required"] is True
    h = {"X-CSRF-Token": complete_mfa(client)}

    # Turning it off needs a current code (or a recovery code).
    r = client.post("/auth/mfa/disable", json={"code": "000000"}, headers=h)
    assert r.status_code == 400
    assert client.post("/auth/mfa/disable", json={"code": codes[0]}, headers=h).status_code == 200
    me = client.get("/api/me").json()
    assert me["mfa"]["enrolled"] is False and me["mfa"]["required"] is False
    sign_in(client, "alice")
    assert client.get("/api/me").json()["mfa"]["required"] is False
    assert client.get("/api/studies").status_code == 200

    dev_login(client, "root", ROOT)
    acts = [e["action"] for e in client.get("/api/admin/audit", params={"actor": "dev:alice"}).json()["items"]]
    assert "auth.mfa_disable" in acts and "auth.mfa_enroll" in acts


def test_admin_sets_policy(client):
    import app.db as dbmod

    # Only administrators see or change the policy.
    h = sign_in(client, "alice")
    assert client.get("/api/admin/mfa-policy").status_code == 403
    assert client.put("/api/admin/mfa-policy", json={"policy": "off"}, headers=h).status_code == 403

    bob = other_client(client)
    sign_in(bob, "bob")
    # Bob's session is old: under "required" it must ask for a code, not sign him out.
    with dbmod.session_factory()() as s:
        sess = s.query(UserSession).filter_by(sub="dev:bob").one()
        sess.created_at -= timedelta(hours=1)
        s.commit()

    sign_in(client, "root", ROOT)
    got = client.get("/api/admin/mfa-policy").json()
    assert got["policy"] == "optional" and got["default"] == "optional" and got["updated_by"] is None
    assert got["without_authenticator"] == 3  # alice, bob, root
    assert set_policy(client, "sometimes").status_code == 422

    r = set_policy(client, "required")
    assert r.status_code == 200 and r.json()["policy"] == "required" and r.json()["updated_by"] == "root"
    # Everyone without a second factor, the administrator included, is asked for one.
    for c in (client, bob):
        r = c.get("/api/studies")
        assert r.status_code == 403 and r.json()["detail"] == "mfa_required"
        assert c.get("/api/me").json()["mfa"]["required"] is True
    complete_mfa(bob)
    complete_mfa(client)
    h_bob = {"X-CSRF-Token": bob.get("/api/me").json()["csrf_token"]}
    r = bob.post("/auth/mfa/disable", json={"code": totp_now("dev:bob")}, headers=h_bob)
    assert r.status_code == 403 and "requires" in r.json()["detail"]
    assert client.get("/api/admin/mfa-policy").json()["without_authenticator"] == 1  # alice

    # "admins": administrators must keep theirs; others may turn it off.
    assert set_policy(client, "admins").status_code == 200
    assert bob.get("/api/me").json()["mfa"]["mandatory"] is False
    assert client.get("/api/me").json()["mfa"]["mandatory"] is True
    h_root = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    assert client.post("/auth/mfa/disable", json={"code": totp_now("dev:root")}, headers=h_root).status_code == 403
    assert bob.post("/auth/mfa/disable", json={"code": totp_now("dev:bob")}, headers=h_bob).status_code == 200
    # An administrator with no authenticator is asked to set one up.
    carol = other_client(client)
    sign_in(carol, "carol", ROOT)
    assert carol.get("/api/me").json()["mfa"]["required"] is True
    assert sign_in(bob, "bob") and bob.get("/api/me").json()["mfa"]["required"] is False

    # "off": nobody is asked, even with an authenticator, and none can be set up.
    assert set_policy(client, "off").status_code == 200
    assert carol.get("/api/studies").status_code == 200
    sign_in(client, "root", ROOT)
    me = client.get("/api/me").json()
    assert me["mfa"]["required"] is False and me["mfa"]["policy"] == "off" and me["mfa"]["enrolled"] is True
    h = {"X-CSRF-Token": me["csrf_token"]}
    h_bob = {"X-CSRF-Token": bob.get("/api/me").json()["csrf_token"]}
    r = bob.post("/auth/mfa/setup", headers=h_bob)
    assert r.status_code == 403 and "turned off" in r.json()["detail"]

    ev = client.get("/api/admin/audit", params={"action": "admin.mfa_policy"}).json()["items"]
    assert [(e["detail"]["from"], e["detail"]["to"]) for e in ev] == [
        ("admins", "off"), ("required", "admins"), ("optional", "required")]
    assert all(e["actor"] == "dev:root" for e in ev)
    assert client.put("/api/admin/mfa-policy", json={"policy": "optional"}, headers=h).status_code == 200


def test_abandoned_sign_in_still_expires(client):
    """Under "optional", a sign-in that stopped at the code step is good for a few minutes only."""
    import app.db as dbmod

    dev_login(client, "erin")
    h = sign_in(client, "erin")
    turn_on(client, "dev:erin", h)
    sign_in(client, "erin")
    assert client.get("/api/me").json()["mfa"]["required"] is True
    with dbmod.session_factory()() as s:
        sess = s.query(UserSession).filter_by(sub="dev:erin", mfa="").one()
        sess.created_at -= timedelta(minutes=11)
        s.commit()
    assert client.get("/api/me").status_code == 401
