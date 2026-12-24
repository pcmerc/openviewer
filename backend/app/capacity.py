"""How many requests are worked on at once.

A request holds a database connection until it is answered, and needs a second
one for a moment to write its audit event. Without a limit, a burst of readers
(everyone opening the same study at a handover, say) took every connection and
every worker thread, each waiting for the other, and nothing was answered until
the waits timed out. So only as many requests start as the connections can
serve, and the others wait their turn in order, holding nothing.

Work that takes seconds and needs no database (a video or export being sent,
trends being computed) gives its place back first, with ``give_back``.

A request's body is read before it takes a place, with a limit on its size and
on the time it may take. Otherwise anyone, signed in or not, could hold every
place by starting uploads and never finishing them, or fill the memory with
one. Only the document upload reads its own (larger) body, after it has checked
who is asking, and without a place: see ``api/documents.py``.
"""

from __future__ import annotations

import asyncio
import re

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

# Connections kept out of the limit: the scanner's lock and session, detection searches, video
# conversion, and some for audit events. As a request waits for nothing while it writes one of
# those, a single free connection is enough to keep every request moving.
RESERVED_CONNECTIONS = 10
# Requests run on worker threads, of which there are 40 (the default of anyio). Leave a few for streams.
MAX_AT_ONCE = 32
WAIT_SECONDS = 30.0
# The largest legitimate body is a report with every section full.
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_SIGN_IN_BODY_BYTES = 64 * 1024  # these are read from people who are not signed in
BODY_SECONDS = 30.0
_READS_ITS_OWN_BODY = re.compile(r"/api/studies/[^/]+/documents")


def at_once(db_connections: int) -> int:
    return max(1, min(db_connections - RESERVED_CONNECTIONS, MAX_AT_ONCE))


class _Place:
    """One request's place; giving it back twice does nothing."""

    def __init__(self, places: asyncio.Semaphore):
        self._places: asyncio.Semaphore | None = places
        self._loop = asyncio.get_running_loop()

    def release(self) -> None:  # on the event loop
        places, self._places = self._places, None
        if places is not None:
            places.release()

    def hold(self, places: asyncio.Semaphore) -> None:  # one that has just been acquired
        self._places = places

    def release_from_thread(self) -> None:
        self._loop.call_soon_threadsafe(self.release)


class _Refused(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


async def _read_body(scope, receive, limit: int, seconds: float):
    """The whole body, as a ``receive`` that hands it over in one piece."""
    too_big = _Refused(413, "The request is too large.")
    declared = dict(scope.get("headers") or []).get(b"content-length", b"")
    if declared.isdigit() and int(declared[:20]) > limit:
        raise too_big
    chunks, size, more = [], 0, True
    try:
        async with asyncio.timeout(seconds):
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    raise _Refused(400, "The request was not finished.")
                chunks.append(message.get("body", b""))
                size += len(chunks[-1])
                if size > limit:
                    raise too_big
                more = message.get("more_body", False)
    except TimeoutError:
        raise _Refused(408, "The request took too long to arrive.") from None
    whole = [{"type": "http.request", "body": b"".join(chunks), "more_body": False}]

    async def again():
        return whole.pop() if whole else await receive()

    return again


class LimitRequests:
    """ASGI middleware: at most ``limit`` API and sign-in requests at once, first come first served."""

    def __init__(self, app, limit: int, wait_seconds: float = WAIT_SECONDS, body_seconds: float = BODY_SECONDS):
        self.app, self.wait_seconds, self.body_seconds = app, wait_seconds, body_seconds
        self.places = asyncio.Semaphore(limit)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(("/api/", "/auth/")):
            return await self.app(scope, receive, send)
        if scope.get("method", "GET") not in ("GET", "HEAD", "OPTIONS") and not _READS_ITS_OWN_BODY.fullmatch(scope["path"]):
            most = MAX_SIGN_IN_BODY_BYTES if scope["path"].startswith("/auth/") else MAX_BODY_BYTES
            try:
                receive = await _read_body(scope, receive, most, self.body_seconds)
            except _Refused as no:
                # The rest of the body is not read, so the connection can't be used again.
                refusal = JSONResponse({"detail": no.detail}, status_code=no.status, headers={"Connection": "close"})
                return await refusal(scope, receive, send)
        try:
            async with asyncio.timeout(self.wait_seconds):
                await self.places.acquire()
        except TimeoutError:
            busy = JSONResponse({"detail": "The server is busy. Try again in a moment."}, status_code=503, headers={"Retry-After": "5"})
            return await busy(scope, receive, send)
        place = scope["ov_place"] = _Place(self.places)
        scope["ov_places"] = self.places
        try:
            await self.app(scope, receive, send)
        finally:
            place.release()


def give_back(request: Request, db: Session) -> None:
    """End this request's use of the database and let the next one start. Call it from a worker thread."""
    db.close()
    place = request.scope.get("ov_place")
    if place is not None:
        place.release_from_thread()


async def take_again(request: Request) -> None:
    """Wait for a new place after ``give_back``. Released with the request, like the first one."""
    places, old = request.scope.get("ov_places"), request.scope.get("ov_place")
    if places is None or old is None:
        return
    old.release()  # in case the first one is still on its way back
    try:
        async with asyncio.timeout(WAIT_SECONDS):
            await places.acquire()
    except TimeoutError:
        raise HTTPException(503, "The server is busy. Try again in a moment.", headers={"Retry-After": "5"}) from None
    old.hold(places)
