"""How many requests are worked on at once.

A request holds a database connection until it is answered, and needs a second
one for a moment to write its audit event. Without a limit, a burst of readers
(everyone opening the same study at a handover, say) took every connection and
every worker thread, each waiting for the other, and nothing was answered until
the waits timed out. So only as many requests start as the connections can
serve, and the others wait their turn in order, holding nothing.

Work that takes seconds and needs no database (a video or export being sent,
trends being computed) gives its place back first, with ``give_back``.
"""

from __future__ import annotations

import asyncio

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

# Connections kept out of the limit: the scanner's lock and session, detection searches, video
# conversion, and some for audit events. As a request waits for nothing while it writes one of
# those, a single free connection is enough to keep every request moving.
RESERVED_CONNECTIONS = 10
# Requests run on worker threads, of which there are 40 (the default of anyio). Leave a few for streams.
MAX_AT_ONCE = 32
WAIT_SECONDS = 30.0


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

    def release_from_thread(self) -> None:
        self._loop.call_soon_threadsafe(self.release)


class LimitRequests:
    """ASGI middleware: at most ``limit`` API and sign-in requests at once, first come first served."""

    def __init__(self, app, limit: int, wait_seconds: float = WAIT_SECONDS):
        self.app, self.wait_seconds = app, wait_seconds
        self.places = asyncio.Semaphore(limit)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(("/api/", "/auth/")):
            return await self.app(scope, receive, send)
        try:
            async with asyncio.timeout(self.wait_seconds):
                await self.places.acquire()
        except TimeoutError:
            busy = JSONResponse({"detail": "The server is busy. Try again in a moment."}, status_code=503, headers={"Retry-After": "5"})
            return await busy(scope, receive, send)
        place = scope["ov_place"] = _Place(self.places)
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
