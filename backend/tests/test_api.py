import base64
import json
import os
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import numpy as np
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from .conftest import complete_mfa, make_client, scan


def dev_login(client, user="alice", groups=("ov-user", "eeg-icu"), mfa=True):
    """Sign in with development sign-in and, unless mfa=False, pass the authenticator step."""
    r = client.post("/auth/dev-login", json={"username": user, "groups": list(groups)})
    assert r.status_code == 204, r.text
    me = client.get("/api/me")
    assert me.status_code == 200
    if not mfa or not me.json()["roles"]:
        return me.json()["csrf_token"]
    return complete_mfa(client)


@pytest.fixture
def client(app_env, monkeypatch):
    monkeypatch.setenv("OV_DEV_AUTH_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    with make_client() as c:
        scan(c)
        yield c


def first_study(client):
    items = client.get("/api/studies").json()["items"]
    assert items
    return items[0]


def test_requires_auth(client):
    assert client.get("/api/studies").status_code == 401
    assert client.get("/api/me").status_code == 401


def test_security_headers(client):
    r = client.get("/api/studies")
    assert r.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_location_access_control(client):
    dev_login(client, "alice", ["ov-user", "eeg-icu"])
    items = client.get("/api/studies").json()["items"]
    assert [i["location"]["id"] for i in items] == ["icu"]
    # A study in a location the user cannot access is indistinguishable from a missing one.
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as s:
        emu = s.query(Study).filter_by(location_id="emu").one()
    assert client.get(f"/api/studies/{emu.id}").status_code == 404
    assert client.get(f"/api/studies/{emu.id}/data").status_code == 404
    assert client.get(f"/api/studies/{emu.id}/annotations").status_code == 404


def test_no_role_rejected(client):
    client.post("/auth/dev-login", json={"username": "eve", "groups": ["eeg-icu"]})
    assert client.get("/api/studies").status_code == 403


def test_study_and_data(client):
    dev_login(client)
    st = first_study(client)
    d = client.get(f"/api/studies/{st['id']}").json()
    assert d["patient"]["name"] == "Alpha, Test" and len(d["channels"]) == 20
    r = client.get(f"/api/studies/{st['id']}/data", params={"start": 5, "duration": 10, "montage": "double_banana", "lff": 1, "hff": 70, "notch": 60})
    assert r.status_code == 200
    body = r.json()
    arr = np.frombuffer(base64.b64decode(body["data"]), dtype="<f4").reshape(len(body["labels"]), body["points"])
    assert arr.shape == (19, 2560) and body["start_sample"] == 1280
    assert client.get(f"/api/studies/{st['id']}/data", params={"duration": 9999}).status_code == 422
    assert client.get(f"/api/studies/{st['id']}/data", params={"montage": "../x"}).status_code == 422
    t = client.get(f"/api/studies/{st['id']}/trends").json()
    assert t["times"]


def test_csrf_required(client):
    csrf = dev_login(client)
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"
    assert client.post(url, json={"onset": 1, "category": "Spike"}).status_code == 403
    assert client.post(url, json={"onset": 1, "category": "Spike"}, headers={"X-CSRF-Token": "nope"}).status_code == 403
    assert client.post(url, json={"onset": 1, "category": "Spike"}, headers={"X-CSRF-Token": csrf}).status_code == 201


def test_annotation_writeback_roundtrip(client, study_root):
    csrf = dev_login(client)
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"
    anns = client.get(url).json()["items"]
    assert [a["origin"] for a in anns] == ["file"] and not anns[0]["editable"]

    r = client.post(url, json={"onset": 130.25, "duration": 30, "category": "Possible seizure", "text": "L temporal\nrhythmic"}, headers=h)
    assert r.status_code == 201 and r.json()["warning"] is None
    a = r.json()["annotation"]
    assert a["writeback_state"] == "written" and a["text"] == "L temporal rhythmic"
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"130.250,30.000,0,100,Possible seizure: L temporal rhythmic\r\n" in lay
    assert b"5.000,0.000,0,100,Recording start (synthetic)\r\n" in lay
    assert b"[FileInfo]\r\nFile=alpha.dat\r\n" in lay

    r = client.patch(f"/api/annotations/{a['id']}", json={"text": "confirmed"}, headers=h)
    assert r.status_code == 200
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"L temporal" not in lay and b"Possible seizure: confirmed" in lay

    # Rescanning must not duplicate our own comment as a file comment.
    scan(client)
    assert len(client.get(url).json()["items"]) == 2

    assert client.delete(f"/api/annotations/{a['id']}", headers=h).status_code == 200
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"confirmed" not in lay and b"Recording start" in lay
    assert len(client.get(url).json()["items"]) == 1


def test_file_comments_read_only_and_author_only(client):
    csrf = dev_login(client, "alice")
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"
    file_ann = client.get(url).json()["items"][0]
    assert client.patch(f"/api/annotations/{file_ann['id']}", json={"text": "x"}, headers={"X-CSRF-Token": csrf}).status_code == 403
    mine = client.post(url, json={"onset": 1, "text": "mine"}, headers={"X-CSRF-Token": csrf}).json()["annotation"]
    client.cookies.clear()
    csrf_b = dev_login(client, "bob")
    # Users cannot overwrite or delete other users' comments, and the UI is told so.
    assert client.patch(f"/api/annotations/{mine['id']}", json={"text": "x"}, headers={"X-CSRF-Token": csrf_b}).status_code == 403
    assert client.delete(f"/api/annotations/{mine['id']}", headers={"X-CSRF-Token": csrf_b}).status_code == 403
    theirs = next(a for a in client.get(url).json()["items"] if a["id"] == mine["id"])
    assert theirs["text"] == "mine" and theirs["editable"] is False
    assert client.post(url, json={"onset": 1, "category": "Bogus"}, headers={"X-CSRF-Token": csrf_b}).status_code == 422


def test_dev_role_cannot_annotate_or_read_audit(client):
    dev_login(client, "alice")
    st = first_study(client)
    csrf = dev_login(client, "devon", ["ov-dev", "eeg-icu"])
    assert client.get("/api/studies").json()["items"] == []  # diagnostics only, no patients
    r = client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 1, "text": "x"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 403
    status = client.get("/api/admin/status")
    assert status.status_code == 200 and status.json()["version"] == "dev"
    assert client.get("/api/admin/audit").status_code == 403


def test_admin_audit_log(client):
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    st = first_study(client)
    client.get(f"/api/studies/{st['id']}")
    items = client.get("/api/admin/audit").json()["items"]
    actions = {i["action"] for i in items}
    assert {"auth.login", "study.open", "study.list"} <= actions
    assert all("Alpha" not in json.dumps(i) for i in items)  # no PHI in audit detail


def test_audit_coalescing_on_freshly_booted_host(client, monkeypatch):
    """time.monotonic() is near zero shortly after boot; the first event must still be recorded."""
    from app import audit
    from app.models import AuditEvent

    clock = {"t": 12.0}  # 12 s after boot
    monkeypatch.setattr(audit.time, "monotonic", lambda: clock["t"])

    def count():
        from app import db as dbmod
        with dbmod.session_factory()() as s:
            return s.query(AuditEvent).filter(AuditEvent.action == "test.coalesce").count()

    audit.record("user-1", "test.coalesce", coalesce=True)
    assert count() == 1
    audit.record("user-1", "test.coalesce", coalesce=True)  # within the window: coalesced
    assert count() == 1
    clock["t"] += 301
    audit.record("user-1", "test.coalesce", coalesce=True)
    assert count() == 2


def test_idle_timeout(client):
    dev_login(client)
    from app import db as dbmod
    from app.auth import utcnow
    from app.models import UserSession

    with dbmod.session_factory()() as s:
        for sess in s.query(UserSession).all():
            sess.last_seen = utcnow() - timedelta(minutes=16)
        s.commit()
    assert client.get("/api/me").status_code == 401


def test_logout(client):
    csrf = dev_login(client)
    assert client.post("/auth/logout").status_code == 403  # CSRF
    assert client.post("/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_scanner_detects_new_growing_and_missing(client, study_root):
    import subprocess, sys

    dev_login(client, "a", ["ov-user", "eeg-icu"])
    subprocess.run([sys.executable, "tools/make_sample_study.py", str(study_root / "icu" / "sub"), "--name", "gamma", "--minutes", "1"], check=True)
    scan(client)
    items = {i["patient_name"]: i for i in client.get("/api/studies").json()["items"]}
    assert "Gamma, Test" in items and items["Gamma, Test"]["duration_seconds"] == 60
    with open(study_root / "icu" / "sub" / "gamma.dat", "ab") as fh:
        fh.write(b"\0" * 2 * 20 * 256 * 5)
    scan(client)
    items = {i["patient_name"]: i for i in client.get("/api/studies").json()["items"]}
    assert items["Gamma, Test"]["duration_seconds"] == 65
    os.remove(study_root / "icu" / "sub" / "gamma.lay")
    scan(client)
    names = {i["patient_name"] for i in client.get("/api/studies").json()["items"]}
    assert "Gamma, Test" not in names


def test_symlinked_data_outside_location_rejected(client, study_root, tmp_path):
    dev_login(client)
    outside = tmp_path / "secret.dat"
    outside.write_bytes(b"\0" * 4000)
    d = study_root / "icu"
    (d / "evil.lay").write_text((d / "alpha.lay").read_text().replace("File=alpha.dat", "File=evil.dat"))
    os.symlink(outside, d / "evil.dat")
    scan(client)
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as s:
        evil = s.query(Study).filter(Study.rel_path == "evil.lay").one()
        assert evil.status == "error"


# ------------------------------------------------------------------ Cognito OIDC flow

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISS = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TEST"


def _id_token(nonce, groups, aud="client123", token_use="id", exp_in=300):
    now = int(time.time())
    return jwt.encode(
        {"iss": ISS, "aud": aud, "sub": "user-sub-1", "token_use": token_use, "nonce": nonce, "iat": now,
         "exp": now + exp_in, "cognito:username": "okta_jdoe", "email": "j@example.org", "cognito:groups": groups},
        KEY, algorithm="RS256",
    )


@pytest.fixture
def cognito_client(app_env, monkeypatch):
    for k, v in {
        "OV_COGNITO_REGION": "us-east-1", "OV_COGNITO_USER_POOL_ID": "us-east-1_TEST",
        "OV_COGNITO_CLIENT_ID": "client123", "OV_COGNITO_DOMAIN": "auth.example.org",
        "OV_COGNITO_IDENTITY_PROVIDER": "Okta",
    }.items():
        monkeypatch.setenv(k, v)
    from app import auth
    from app.api import auth_routes
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setattr(auth, "signing_key_resolver", lambda token: KEY.public_key())
    state = {"token": None}

    def handler(request: httpx.Request):
        assert request.url.path == "/oauth2/token"
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["authorization_code"] and form["code_verifier"][0]
        return httpx.Response(200, json={"id_token": state["token"](), "access_token": "x", "token_type": "Bearer"})

    monkeypatch.setattr(auth_routes, "token_http_transport", httpx.MockTransport(handler))
    with make_client() as c:
        scan(c)
        yield c, state


def _start_login(c):
    r = c.get("/auth/login", params={"return_to": "/study/abc"}, follow_redirects=False)
    assert r.status_code == 302
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"] and q["identity_provider"] == ["Okta"]
    return q["state"][0], q["nonce"][0]


def test_oidc_login_success(cognito_client):
    c, st = cognito_client
    state, nonce = _start_login(c)
    st["token"] = lambda: _id_token(nonce, ["ov-user", "eeg-icu"])
    r = c.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/study/abc"
    assert "__Host-ov_session" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    me = c.get("/api/me").json()
    assert me["name"] == "okta_jdoe" and me["roles"] == ["user"]
    # Dev login is unavailable when Cognito is configured.
    assert c.post("/auth/dev-login", json={"username": "x", "groups": ["ov-admin"]}).status_code == 404
    # State is single-use.
    r = c.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert "login_error" in r.headers["location"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda n: _id_token("wrong-nonce", ["ov-user"]),
        lambda n: _id_token(n, ["ov-user"], aud="other-client"),
        lambda n: _id_token(n, ["ov-user"], token_use="access"),
        lambda n: _id_token(n, ["ov-user"], exp_in=-120),
        lambda n: jwt.encode({"sub": "x", "nonce": n}, "secret", algorithm="HS256"),
    ],
)
def test_oidc_rejects_bad_tokens(cognito_client, mutate):
    c, st = cognito_client
    state, nonce = _start_login(c)
    st["token"] = lambda: mutate(nonce)
    r = c.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert "login_error" in r.headers["location"]
    assert c.get("/api/me").status_code == 401


def test_oidc_state_cookie_required(cognito_client):
    c, st = cognito_client
    state, nonce = _start_login(c)
    st["token"] = lambda: _id_token(nonce, ["ov-user"])
    c.cookies.clear()
    r = c.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert "login_error" in r.headers["location"]


def test_open_redirect_blocked(cognito_client):
    c, st = cognito_client
    r = c.get("/auth/login", params={"return_to": "//evil.example"}, follow_redirects=False)
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    nonce = parse_qs(urlparse(r.headers["location"]).query)["nonce"][0]
    st["token"] = lambda: _id_token(nonce, ["ov-user"])
    r = c.get("/auth/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_production_guards(monkeypatch):
    from app.config import Settings

    with pytest.raises(ValueError):
        Settings(environment="production", dev_auth_enabled=True)
    with pytest.raises(ValueError):
        Settings(environment="production", public_base_url="http://x")


def test_audit_log_append_only_on_postgres(client):
    from sqlalchemy import text

    from app import db as dbmod

    with dbmod.session_factory()() as s:
        if s.get_bind().dialect.name != "postgresql":
            pytest.skip("postgres only")
        with pytest.raises(Exception, match="append-only"):
            s.execute(text("DELETE FROM audit_log"))
            s.commit()


# ------------------------------------------------------------------ multi-user collaboration


def test_concurrent_comments_from_many_users_all_persist(client, study_root):
    """Many clinicians commenting on the same study at once: nothing is lost."""
    import threading

    from fastapi.testclient import TestClient

    dev_login(client)
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"
    users = [f"user{i}" for i in range(8)]
    per_user = 5
    errors = []

    # Sign everyone in first (authenticator codes use one shared test clock), then comment at once.
    clients = {}
    for name in users:
        c = TestClient(client.app, base_url="https://testserver")
        clients[name] = (c, dev_login(c, name))

    def worker(name):
        try:
            c, csrf = clients[name]
            for j in range(per_user):
                r = c.post(url, json={"onset": 10 + j, "text": f"{name}-note-{j}"}, headers={"X-CSRF-Token": csrf})
                assert r.status_code == 201, r.text
        except Exception as e:  # pragma: no cover - surfaced below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(u,)) for u in users]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors

    dev_login(client)
    items = client.get(url).json()["items"]
    app_items = [a for a in items if a["origin"] == "app"]
    assert len(app_items) == len(users) * per_user
    assert all(a["writeback_state"] == "written" for a in app_items)
    lay = (study_root / "icu" / "alpha.lay").read_text("latin-1")
    for u in users:
        for j in range(per_user):
            assert lay.count(f"{u}-note-{j}") == 1
    # The original file comment survives as well.
    assert "Recording start (synthetic)" in lay


def test_live_presence_and_revision(client):
    from fastapi.testclient import TestClient

    csrf_a = dev_login(client, "alice")
    st = first_study(client)
    live = f"/api/studies/{st['id']}/live"
    rev0 = client.get(live).json()["annotations_rev"]

    bob = TestClient(client.app, base_url="https://testserver")
    dev_login(bob, "bob")
    assert bob.get(live).json()["viewers"] == ["alice"]
    assert client.get(live).json()["viewers"] == ["bob"]

    client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 3, "text": "x"}, headers={"X-CSRF-Token": csrf_a})
    assert bob.get(live).json()["annotations_rev"] == rev0 + 1


def test_stale_edit_rejected(client):
    csrf = dev_login(client, "alice")
    st = first_study(client)
    a = client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 3, "text": "v1"}, headers={"X-CSRF-Token": csrf}).json()["annotation"]
    h = {"X-CSRF-Token": csrf}
    r = client.patch(f"/api/annotations/{a['id']}", json={"text": "v2", "expected_updated_at": a["updated_at"]}, headers=h)
    assert r.status_code == 200
    # A second tab still holding v1 tries to edit: conflict, not a silent overwrite.
    r = client.patch(f"/api/annotations/{a['id']}", json={"text": "v3", "expected_updated_at": a["updated_at"]}, headers=h)
    assert r.status_code == 409
    r = client.delete(f"/api/annotations/{a['id']}", params={"expected_updated_at": a["updated_at"]}, headers=h)
    assert r.status_code == 409


def test_failed_writeback_is_reported_and_retried(client, study_root, monkeypatch):
    """A comment that cannot be written to the .lay is flagged, counted for
    admins, and written by the scanner once the file is writable again."""
    from app import writeback

    csrf = dev_login(client, "alice", ["ov-user", "ov-admin", "eeg-icu"])
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"
    lay = study_root / "icu" / "alpha.lay"

    real_write = writeback._atomic_write

    def denied(*args, **kwargs):
        raise PermissionError("read-only share")

    monkeypatch.setattr(writeback, "_atomic_write", denied)
    r = client.post(url, json={"onset": 12, "text": "spike train"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201
    assert "not yet written to the study file" in r.json()["warning"] and "Retry sync" in r.json()["warning"]
    assert r.json()["annotation"]["writeback_state"] == "failed"
    assert b"spike train" not in lay.read_bytes()
    icu = {l["id"]: l for l in client.get("/api/admin/status").json()["locations"]}["icu"]
    assert icu["writeback_pending"] == 1

    scan(client)  # still not writable: stays failed
    assert client.get(url).json()["items"][-1]["writeback_state"] == "failed"

    monkeypatch.setattr(writeback, "_atomic_write", real_write)
    scan(client)
    assert b"spike train" in lay.read_bytes()
    assert {a["writeback_state"] for a in client.get(url).json()["items"] if a["origin"] == "app"} == {"written"}
    icu = {l["id"]: l for l in client.get("/api/admin/status").json()["locations"]}["icu"]
    assert icu["writeback_pending"] == 0


def test_writeback_retry_is_spaced_and_skips_saves_in_progress(client, study_root):
    from datetime import datetime, timedelta, timezone

    from app import db as dbmod
    from app.models import Annotation, Study
    from app.scanner import WRITEBACK_RETRY_SECONDS, retry_writebacks

    dev_login(client)
    st = first_study(client)
    loc = client.app.state.locations["icu"]
    with dbmod.session_factory()() as db:
        a = Annotation(study_id=st["id"], origin="app", onset=3, duration=0, category="", text="in flight",
                       created_by="alice", author_name="alice", updated_by="alice", writeback_state="pending")
        db.add(a)
        db.commit()
        tries: dict[str, float] = {}
        # A save that has only just happened is left to the request handling it.
        assert retry_writebacks(db, loc, tries, now=12.0)["writeback_retried"] == 0

        a.writeback_state = "failed"
        db.commit()
        assert retry_writebacks(db, loc, {st["id"]: 12.0}, now=12.0 + WRITEBACK_RETRY_SECONDS - 1)["writeback_retried"] == 0
        # Due again (and "never tried" is due even right after boot, when monotonic time is small).
        assert retry_writebacks(db, loc, tries, now=12.0) == {"writeback_retried": 1, "writeback_written": 1}
        assert st["id"] not in tries

        a.writeback_state = "pending"
        a.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)  # left behind by a crash
        db.commit()
        assert retry_writebacks(db, loc, tries, now=13.0)["writeback_written"] == 1
        assert db.get(Annotation, a.id).writeback_state == "written"
        assert db.get(Study, st["id"]).format == "lay-dat"
