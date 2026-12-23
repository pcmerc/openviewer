"""Many readers at once: the request limit, shared trends and shared comment writes."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app import capacity
from app import db as dbmod
from app.api import studies as studies_api
from app.models import Annotation, Study
from app.writeback import write_annotations

from .conftest import scan
from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def test_connections_leave_room_for_background_work():
    assert capacity.at_once(30) == 20
    assert capacity.at_once(12) == 2  # the smallest setting
    assert capacity.at_once(200) == capacity.MAX_AT_ONCE  # never more than there are worker threads


async def _call(limiter, path="/api/x"):
    sent = []

    async def send(m):
        sent.append(m)

    await limiter({"type": "http", "path": path}, None, send)
    return sent[0]["status"] if sent else None


def test_requests_wait_their_turn_and_nobody_is_lost():
    async def main():
        busy = most = 0

        async def app(scope, receive, send):
            nonlocal busy, most
            busy += 1
            most = max(most, busy)
            await asyncio.sleep(0.01)
            busy -= 1
            await send({"type": "http.response.start", "status": 200})

        limiter = capacity.LimitRequests(app, limit=3)
        assert await asyncio.gather(*(_call(limiter) for _ in range(20))) == [200] * 20
        assert most == 3
        # Everything has been given back, also after a failure.

        async def broken(scope, receive, send):
            raise RuntimeError

        limiter.app = broken
        for _ in range(5):
            with pytest.raises(RuntimeError):
                await _call(limiter)
        assert limiter.places._value == 3

    asyncio.run(main())


def test_a_full_server_says_so_and_still_answers_its_health_check():
    async def main():
        hold = asyncio.Event()

        async def app(scope, receive, send):
            if scope["path"].startswith("/api/"):
                await hold.wait()
            await send({"type": "http.response.start", "status": 200})

        limiter = capacity.LimitRequests(app, limit=1, wait_seconds=0.05)
        first = asyncio.create_task(_call(limiter))
        await asyncio.sleep(0)
        assert await _call(limiter) == 503
        assert await _call(limiter, "/healthz") == 200
        hold.set()
        assert await first == 200
        assert await _call(limiter) == 200

    asyncio.run(main())


def test_a_place_given_back_early_is_given_back_once():
    async def main():
        class Db:
            closed = 0

            def close(self):
                self.closed += 1

        class Request:
            scope: dict

        db = Db()

        async def app(scope, receive, send):
            r = Request()
            r.scope = scope
            await asyncio.to_thread(capacity.give_back, r, db)
            await asyncio.sleep(0)
            assert limiter.places._value == 1  # the next request can start although this one goes on

        limiter = capacity.LimitRequests(app, limit=1)
        await _call(limiter)
        await asyncio.sleep(0)
        assert limiter.places._value == 1 and db.closed == 1

    asyncio.run(main())


def test_readers_opening_one_study_share_the_trends(client, monkeypatch):  # noqa: F811
    dev_login(client, "ann", ["ov-user", "eeg-icu"])
    sid = first_study(client)["id"]
    studies_api._trend_cache.clear()
    real, calls = studies_api.compute_trends, []

    def slow(rec):
        calls.append(1)
        time.sleep(0.3)
        return real(rec)

    monkeypatch.setattr(studies_api, "compute_trends", slow)
    # More readers than there are places or connections.
    with ThreadPoolExecutor(40) as pool:
        got = list(pool.map(lambda _: client.get(f"/api/studies/{sid}/trends"), range(40)))
    assert {r.status_code for r in got} == {200} and len(calls) == 1
    assert len({r.content for r in got}) == 1 and got[0].json()["times"]
    assert client.get(f"/api/studies/{sid}/trends").content == got[0].content and len(calls) == 1
    # Still refused to someone without access, although they are ready.
    dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.get(f"/api/studies/{sid}/trends").status_code == 404


def test_failed_trends_are_tried_again(client, monkeypatch):  # noqa: F811
    dev_login(client, "ann", ["ov-user", "eeg-icu"])
    sid = first_study(client)["id"]
    studies_api._trend_cache.clear()
    real = studies_api.compute_trends

    def broken(rec):
        raise HTTPException(409, "study files unavailable")

    monkeypatch.setattr(studies_api, "compute_trends", broken)
    assert client.get(f"/api/studies/{sid}/trends").status_code == 409
    monkeypatch.setattr(studies_api, "compute_trends", real)
    assert client.get(f"/api/studies/{sid}/trends").status_code == 200


def _emu(client):  # noqa: F811
    dev_login(client, "ann", ["ov-user", "eeg-emu"])
    study = first_study(client)
    with dbmod.session_factory()() as db:
        path = db.get(Study, study["id"]).rel_path
    return study["id"], client.app.state.locations["emu"], path


def test_comments_written_together_all_reach_the_file(client, study_root):  # noqa: F811
    sid, loc, rel = _emu(client)
    csrf = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    with ThreadPoolExecutor(12) as pool:
        got = list(pool.map(
            lambda i: client.post(f"/api/studies/{sid}/annotations", json={"onset": i, "text": f"note {i:02d}"}, headers=csrf), range(24)))
    assert {r.status_code for r in got} == {201} and not any(r.json()["warning"] for r in got)
    text = (study_root / "emu" / rel).read_text()
    assert all(text.count(f"note {i:02d}") == 1 for i in range(24))


def test_a_shared_write_is_skipped_only_when_the_file_has_every_comment(client, study_root, monkeypatch):  # noqa: F811
    from app import writeback

    sid, loc, rel = _emu(client)
    csrf = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    aid = client.post(f"/api/studies/{sid}/annotations", json={"onset": 1, "text": "before"}, headers=csrf).json()["annotation"]["id"]
    writes = []
    real = writeback._atomic_write
    monkeypatch.setattr(writeback, "_atomic_write", lambda *a: (writes.append(1), real(*a)))
    with dbmod.session_factory()() as db:
        study = db.get(Study, sid)
        write_annotations(db, loc, study, shared=True)
        assert not writes
        # Changed while another writer was busy, which then marked it written with the earlier text.
        db.get(Annotation, aid).text = "after"
        db.commit()
        write_annotations(db, loc, study, shared=True)
        assert len(writes) == 1 and "after" in (study_root / "emu" / rel).read_text()
        # The same for one that was deleted.
        db.get(Annotation, aid).deleted = True
        db.commit()
        write_annotations(db, loc, study, shared=True)
        assert len(writes) == 2 and "after" not in (study_root / "emu" / rel).read_text()


def test_more_requests_at_once_than_connections(client):  # noqa: F811
    """Used to stop the server for 30 seconds: every connection was taken by a request waiting for a thread."""
    dev_login(client, "ann", ["ov-user", "eeg-icu"])
    sid = first_study(client)["id"]
    start = threading.Barrier(60)

    def ask(i):
        start.wait()
        return client.get(f"/api/studies/{sid}" + ("/live" if i % 2 else "/data?start=0&duration=10")).status_code

    t = time.monotonic()
    with ThreadPoolExecutor(60) as pool:
        assert set(pool.map(ask, range(60))) == {200}
    assert time.monotonic() - t < 20
