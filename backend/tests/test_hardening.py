"""Attacks found in security audits, and that they no longer work."""

import asyncio

import pytest

from app import audit, capacity
from app import db as dbmod
from app import mfa as M
from app.api import documents as documents_api
from app.api.auth_routes import _safe_return_to
from app.models import AuditEvent

from .conftest import scan
from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

PDF = b"%PDF-1.4\n%%EOF\n"


# ------------------------------------------------------------------ request bodies


async def _post(limiter, receive, path="/api/x", headers=()):
    sent = []

    async def send(m):
        sent.append(m)

    await limiter({"type": "http", "method": "POST", "path": path, "headers": list(headers)}, receive, send)
    return sent[0]["status"]


def _limiter(**kw):
    seen = []

    async def app(scope, receive, send):
        seen.append((await receive())["body"])
        await send({"type": "http.response.start", "status": 200})

    return capacity.LimitRequests(app, **{"limit": 1, "wait_seconds": 0.5, **kw}), seen


def test_unfinished_uploads_hold_no_place():
    async def main():
        limiter, seen = _limiter()

        async def never():
            await asyncio.sleep(60)

        async def whole():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        stuck = [asyncio.create_task(_post(limiter, never)) for _ in range(20)]
        await asyncio.sleep(0)
        assert await _post(limiter, whole) == 200
        assert seen == [b"{}"]
        for t in stuck:
            t.cancel()

    asyncio.run(main())


def test_a_body_that_takes_too_long_is_given_up():
    async def main():
        limiter, _ = _limiter(body_seconds=0.02)

        async def drip():
            await asyncio.sleep(0.005)
            return {"type": "http.request", "body": b" ", "more_body": True}

        assert await _post(limiter, drip) == 408

    asyncio.run(main())


def test_huge_bodies_are_refused_before_they_are_read(client):
    for path, size in (("/auth/dev-login", capacity.MAX_SIGN_IN_BODY_BYTES), ("/api/report-phrases", capacity.MAX_BODY_BYTES)):
        assert client.post(path, content=b" " * (size + 1)).status_code == 413

    async def main():  # without a Content-Length, as soon as it has gone past the limit
        limiter, seen = _limiter()
        pieces = 0

        async def endless():
            nonlocal pieces
            pieces += 1
            return {"type": "http.request", "body": b" " * 65536, "more_body": True}

        assert await _post(limiter, endless) == 413
        assert pieces <= capacity.MAX_BODY_BYTES // 65536 + 1 and not seen

    asyncio.run(main())


def test_document_uploads_still_work_and_are_limited_per_person(client):
    csrf = {"X-CSRF-Token": dev_login(client)}
    scan(client)
    url = f"/api/studies/{first_study(client)['id']}/documents"
    headers = {**csrf, "X-Filename": "a.pdf"}
    big = PDF + b" " * (capacity.MAX_BODY_BYTES + 1)  # more than any other request may send
    assert client.post(url, content=big, headers=headers).status_code == 201
    me = client.get("/api/me").json()["sub"]
    documents_api._uploading[me] = documents_api.UPLOADS_PER_PERSON
    try:
        assert client.post(url, content=PDF, headers=headers).status_code == 429
    finally:
        documents_api._uploading.clear()
    assert client.post(url, content=PDF, headers=headers).status_code == 201
    assert not documents_api._uploading


# ------------------------------------------------------------------ roles


def test_the_dev_role_alone_never_reaches_patient_data(client):
    dev_login(client)
    scan(client)
    sid = first_study(client)["id"]
    dev_login(client, "dev1", ["ov-dev", "eeg-icu"])
    assert client.get("/api/me").json()["roles"] == ["dev"]
    listed = client.get("/api/studies").json()
    assert listed["items"] == [] and listed["total"] == 0 and listed["locations"] == []
    for path in ("", "/data", "/annotations", "/report", "/documents", "/videos", "/trends"):
        assert client.get(f"/api/studies/{sid}{path}").status_code in (403, 404), path


# ------------------------------------------------------------------ sign-in


@pytest.mark.parametrize("bad", ["", "x", "//evil.example", "/\\evil.example", "/\t/evil.example", "/\n/evil.example",
                                 "/a\r\nb", "/a b", "/\u00e9", "https://evil.example", "/" + "a" * 300])
def test_return_address_stays_on_this_site(bad):
    assert _safe_return_to(bad) == "/"


@pytest.mark.parametrize("good", ["/", "/review/0b1c-2d?t=10&q=a%20b", "/patients?mrn=x#top"])
def test_ordinary_return_addresses_are_kept(good):
    assert _safe_return_to(good) == good


def test_non_ascii_secrets_are_refused_not_an_error(client):
    dev_login(client)
    assert client.post("/auth/logout", headers={"X-CSRF-Token": b"\xe9"}).status_code == 403
    assert client.put("/api/report-phrases", headers={"X-CSRF-Token": b"\xe9"}, json={}).status_code == 403
    assert M.verify_totp(M.new_secret(), "\u0661" * 6, 0) is None  # digits, but not ASCII ones


# ------------------------------------------------------------------ audit log


def test_reads_from_another_address_get_their_own_audit_row(client):
    dev_login(client)
    for ip in ("10.0.0.1", "10.0.0.1", "10.0.0.2"):
        audit.record("alice", "study.view_data", study_id=None, ip=ip, coalesce=True)
    with dbmod.session_factory()() as db:
        rows = [e.ip for e in db.query(AuditEvent).filter_by(actor="alice", action="study.view_data")]
    assert sorted(rows) == ["10.0.0.1", "10.0.0.2"]
