#!/usr/bin/env python3
"""Measure how many readers an OpenViewer server can serve at once.

Two steps, described under "Load test" in the README:

    python tools/load_test.py studies OUTDIR            # made-up studies for the test server
    python tools/load_test.py run http://HOST:8000      # imitate readers, more in each step

Each imitated reader sends what the browser sends. One with the study list open
refreshes the list and the overview every 15 seconds. One reading a study opens
it, turns pages (the app loads two pages ahead), adds a comment now and then,
polls for changes every 4 seconds and reports the pages seen every 10. When
someone comments, everyone with that study open loads its comments again:
--studies-open puts many readers in the same few studies. With --video, readers
play the study's video in step with the EEG and scrub: they drag along the
timeline, and both the pages and the video follow.

Only for a test server that holds nothing but made-up studies. It needs
development sign-in, which production refuses, and it stops if the server holds
any other study. Reports show no patient or study names.

"run" needs only Python 3.11 or later; "studies" also needs numpy.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import os
import random
import shutil
import ssl
import struct
import sys
import time
from collections import defaultdict
from urllib.parse import quote, urlencode, urlsplit

ID_PREFIX = "SYNTH-"  # patient IDs make_sample_study.py writes
LONG = "loadlong"  # studies for reading; the rest only fill the list
PAGE_SECONDS = 10
LIST_EVERY, UNREAD_EVERY, LIVE_EVERY, COVERAGE_EVERY = 15.0, 30.0, 4.0, 10.0  # as in the frontend
CONNECTIONS_PER_READER = 6  # what a browser opens to one server
IDLE_CONNECTION_SECONDS = 4.0  # uvicorn closes one after 5 s

VIDEO_BYTES_PER_SECOND = 187_500  # 1.5 Mbit/s, for the made-up videos
VIDEO_START = 128 * 1024  # what a player needs before it shows a picture
VIDEO_AHEAD = 5.0  # seconds it loads ahead
DRAG_STEPS, DRAG_STEP_SECONDS = 15, 0.1
PAGES_LOADING = 4  # at once, as in useChunks.ts

PAGE, OPEN, LIST, VIDEO = "Page wait", "Open study", "Study list", "Video jump"
LIMIT_LABELS = {PAGE: "page", LIST: "list", OPEN: "open", VIDEO: "video"}


class Stop(SystemExit):
    """A reason not to run, shown to the person."""


# ----- HTTP


class HttpError(Exception):
    pass


class Browser:
    """A small HTTP/1.1 client for one reader: a cookie and up to six kept-alive connections."""

    def __init__(self, base: str, record, timeout: float = 30.0):
        u = urlsplit(base)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise Stop("The address must look like http://host:8000 or https://host")
        self.host, self.tls = u.hostname, ssl.create_default_context() if u.scheme == "https" else None
        self.port = u.port or (443 if self.tls else 80)
        self.host_header = u.netloc.rpartition("@")[2]
        self.record, self.timeout = record, timeout
        self.cookie = self.csrf = ""
        self._video_sizes: dict[str, int] = {}
        self._slots = asyncio.Semaphore(CONNECTIONS_PER_READER)
        self._idle: list[tuple[float, asyncio.StreamReader, asyncio.StreamWriter]] = []

    async def _connection(self, fresh: bool):
        while self._idle and not fresh:
            since, r, w = self._idle.pop()
            if time.monotonic() - since < IDLE_CONNECTION_SECONDS and not r.at_eof() and not w.is_closing():
                return r, w, True
            w.close()
        r, w = await asyncio.open_connection(self.host, self.port, ssl=self.tls, limit=2**20)
        return r, w, False

    async def _exchange(self, r, w, raw: bytes) -> tuple[int, dict[str, str], bytes]:
        w.write(raw)
        await w.drain()
        line = await r.readline()
        if not line:
            raise ConnectionResetError("closed before the response")
        status = int(line.split(None, 2)[1])
        headers: dict[str, str] = {}
        while (h := await r.readline()) not in (b"\r\n", b"\n", b""):
            k, _, v = h.decode("latin-1").partition(":")
            k, v = k.strip().lower(), v.strip()
            if k == "set-cookie":
                self.cookie = v.partition(";")[0]
            headers[k] = v
        if status in (204, 304):
            body = b""
        elif headers.get("transfer-encoding", "").lower() == "chunked":
            parts = []
            while size := int((await r.readline()).partition(b";")[0], 16):
                parts.append(await r.readexactly(size))
                await r.readexactly(2)
            await r.readline()
            body = b"".join(parts)
        elif "content-length" in headers:
            body = await r.readexactly(int(headers["content-length"]))
        else:
            body = await r.read()
            headers["connection"] = "close"
        return status, headers, body

    async def _send(self, raw: bytes, repeatable: bool) -> tuple[int, bytes]:
        async with self._slots:
            for attempt in (0, 1):
                r, w, reused = await self._connection(fresh=attempt > 0)
                try:
                    status, headers, body = await self._exchange(r, w, raw)
                except BaseException as exc:
                    w.close()
                    # The server may close an idle connection just as it is used again; browsers retry, too.
                    if isinstance(exc, (ConnectionError, asyncio.IncompleteReadError)) and reused and repeatable:
                        continue
                    raise
                if headers.get("connection", "").lower() == "close":
                    w.close()
                else:
                    self._idle.append((time.monotonic(), r, w))
                return status, body
            raise ConnectionError("no connection")  # not reached: the second attempt is never a reused one

    async def request(self, kind: str, method: str, path: str, body=None, background: bool = False) -> bytes:
        """Send a request and note how long the reader waited for it, including for a free connection."""
        data = b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: {self.host_header}", "Accept: application/json", "User-Agent: openviewer-load-test"]
        if self.cookie:
            lines.append(f"Cookie: {self.cookie}")
        if background:
            lines.append("X-OV-Background: 1")
        if method != "GET":
            lines += [f"X-CSRF-Token: {self.csrf}", "Content-Type: application/json", f"Content-Length: {len(data)}"]
        raw = ("\r\n".join(lines) + "\r\n\r\n").encode() + data
        with self.record.timing(kind) as t:
            try:
                status, out = await asyncio.wait_for(self._send(raw, method == "GET"), self.timeout)
            except TimeoutError:
                t.failed = f"no answer in {self.timeout:.0f} s"
                raise HttpError(t.failed) from None
            except (OSError, asyncio.IncompleteReadError, ValueError) as exc:
                t.failed = f"connection failed ({type(exc).__name__})"
                raise HttpError(t.failed) from None
            t.size = len(out)
            if status >= 400:
                t.failed = f"HTTP {status}"
                raise HttpError(t.failed)
            return out

    async def play(self, path: str, at: float, seconds: float, playing: bool) -> None:
        """Stream a video from a moment on, as a player does: a start, then as fast as it plays.

        Cancelling this drops the connection, which is also what a browser does when the viewer jumps.
        """
        async with self._slots:
            w = None
            try:
                size = self._video_sizes.get(path, 0)
                first = int(size * min(1.0, at / seconds)) if size else 0
                with self.record.timing(VIDEO) as t:
                    try:
                        async with asyncio.timeout(self.timeout):
                            r, w = await asyncio.open_connection(self.host, self.port, ssl=self.tls, limit=256 * 1024)
                            w.write((f"GET {path} HTTP/1.1\r\nHost: {self.host_header}\r\nUser-Agent: openviewer-load-test\r\n"
                                     f"Cookie: {self.cookie}\r\nRange: bytes={first}-\r\nConnection: close\r\n\r\n").encode())
                            head = (await r.readuntil(b"\r\n\r\n")).decode("latin-1").lower()
                            status = int(head.split(None, 2)[1])
                            if status != 206:
                                t.failed = f"HTTP {status}"
                                raise HttpError(t.failed)
                            self._video_sizes[path] = size = int(head.partition("content-range:")[2].split("\r\n")[0].rpartition("/")[2])
                            got = len(await r.readexactly(min(VIDEO_START, size - first)))
                            t.size = got
                    except TimeoutError:
                        t.failed = f"no answer in {self.timeout:.0f} s"
                        raise HttpError(t.failed) from None
                    except (OSError, asyncio.IncompleteReadError, ValueError) as exc:
                        t.failed = f"connection failed ({type(exc).__name__})"
                        raise HttpError(t.failed) from None
                rate = size / seconds
                began = time.monotonic()  # when the first picture showed, moved on by every pause to load
                while chunk := await r.read(64 * 1024):
                    shown = (time.monotonic() - began) * rate if playing else 0.0
                    if shown > got + rate * 0.25:  # it ran out before these came
                        self.record.video_stalls += 1
                        began += (shown - got) / rate
                        shown = got
                    got += len(chunk)
                    self.record.video_bytes += len(chunk)
                    ahead = (got - shown) / rate - VIDEO_AHEAD
                    if ahead > 0:
                        if not playing:
                            await asyncio.Event().wait()  # paused with enough loaded; the connection stays open
                        await asyncio.sleep(ahead)
            except (OSError, asyncio.IncompleteReadError):
                self.record.video_stalls += 1
            finally:
                if w is not None:
                    w.transport.abort()

    async def get(self, kind: str, path: str, background: bool = False) -> bytes:
        return await self.request(kind, "GET", path, None, background)

    async def sign_in(self, name: str, groups: list[str]) -> None:
        await self.request("Sign in", "POST", "/auth/dev-login", {"username": name, "groups": groups})
        me = json.loads(await self.get("Sign in", "/api/me"))
        if me["mfa"]["required"]:
            raise Stop("The test server asks for two-factor authentication. Set OV_MFA_POLICY=off on it for the test.")
        self.csrf = me["csrf_token"]

    def close(self) -> None:
        for _, _, w in self._idle:
            w.close()
        self._idle.clear()


# ----- measuring


class Timing:
    __slots__ = ("kind", "start", "seconds", "failed", "size", "rec")

    def __init__(self, rec: "Record", kind: str):
        self.rec, self.kind, self.failed, self.size, self.seconds = rec, kind, "", 0, None

    def __enter__(self):
        self.start = time.monotonic()
        self.rec.open.add(self)
        return self

    def __exit__(self, exc_type, *_):
        self.rec.open.discard(self)
        if exc_type is not None and not self.failed:
            if issubclass(exc_type, asyncio.CancelledError):
                return  # the test ended first
            self.failed = exc_type.__name__
        self.seconds = time.monotonic() - self.start
        self.rec.done.append(self)


class Record:
    """Every request, and every wait for a page, of the current step."""

    def __init__(self):
        self.open: set[Timing] = set()
        self.reset()

    def reset(self) -> None:
        self.done = []
        self.unwritten = 0  # comments saved, but not yet in the study file
        self.video_bytes = 0
        self.video_stalls = 0

    def timing(self, kind: str) -> Timing:
        return Timing(self, kind)


def percentile(values: list[float], q: float) -> float:
    """The smallest value that at least ``q`` percent of ``values`` do not exceed."""
    if not values:
        return float("nan")
    s = sorted(values)
    return s[max(0, math.ceil(len(s) * q / 100) - 1)]


def summarize(rec: Record, since: float, until: float) -> dict:
    """Figures for what readers began between two moments.

    Something still unanswered at the end counts with the time it has taken so
    far: leaving it out would make an overloaded server look faster than it is.
    """
    waits: dict[str, list[float]] = defaultdict(list)
    failed: dict[str, int] = defaultdict(int)
    reasons: dict[str, int] = defaultdict(int)
    size = requests = 0
    for t in rec.done:
        if not since <= t.start < until:
            continue
        waits[t.kind].append(t.seconds)
        if t.failed:
            failed[t.kind] += 1
        if t.kind != PAGE:  # not a request itself
            requests += 1
            size += t.size
            if t.failed:
                reasons[t.failed] += 1
    for t in rec.open:
        if since <= t.start < until and until - t.start > 1.0:
            waits[t.kind].append(until - t.start)
    span = until - since
    return {
        "seconds": round(span, 1), "requests_per_second": round(requests / span, 1), "mb_per_second": round((size + rec.video_bytes) / span / 1e6, 1),
        "requests": requests, "failed": sum(reasons.values()), "failures": dict(reasons),
        "comments_not_yet_in_file": rec.unwritten, "video_stalls": rec.video_stalls,
        "kinds": {
            k: {"count": len(v), "failed": failed[k], "p50": round(percentile(v, 50), 3), "p95": round(percentile(v, 95), 3),
                "p99": round(percentile(v, 99), 3), "max": round(max(v), 3)}
            for k, v in sorted(waits.items())
        },
    }


def verdict(s: dict, limits: dict[str, float], max_other: float, max_failed: float) -> list[str]:
    """What was over the limits in a step; empty when it passed.

    Requests the reader doesn't wait for count, too: pages loaded ahead can hide
    for a while that the server is falling behind.
    """
    over = [
        f"{LIMIT_LABELS[k]} {s['kinds'][k]['p95']:.1f} s" for k, limit in limits.items()
        if k in s["kinds"] and s["kinds"][k]["p95"] > limit
    ]
    other = {k: v["p95"] for k, v in s["kinds"].items() if k not in limits and k != "Trends" and v["p95"] > max_other}
    if other:
        slowest = max(other, key=other.get)
        over.append(f"{slowest.lower()} {other[slowest]:.1f} s")
    if s["requests"] and 100 * s["failed"] / s["requests"] > max_failed:
        over.append(f"{100 * s['failed'] / s['requests']:.1f}% failed")
    if not s["requests"]:
        over.append("nothing answered")
    return over


# ----- readers


async def every(seconds: float, action) -> None:
    """Repeat like the browser's setInterval: on time, even while an earlier one is still waiting."""
    running: set[asyncio.Task] = set()
    due = time.monotonic()
    try:
        while True:
            due += seconds
            await asyncio.sleep(max(0.0, due - time.monotonic()))
            task = asyncio.create_task(quietly(action()))
            running.add(task)
            task.add_done_callback(running.discard)
    finally:
        for t in running:
            t.cancel()


async def quietly(work) -> None:
    try:
        await work
    except HttpError:
        pass  # already noted


async def together(*work) -> None:
    await asyncio.gather(*(quietly(w) for w in work))


async def alongside(work, *repeating) -> None:
    """Do ``work`` while the repeating tasks run."""
    tasks = [asyncio.create_task(r) for r in repeating]
    try:
        await work
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def watch_list(b: Browser) -> None:
    """The study list left open."""

    async def refresh(background: bool = True):
        await together(b.get(LIST, "/api/studies?limit=200", background), b.get("Overview", "/api/dashboard", background))

    await refresh(False)
    await alongside(asyncio.Event().wait(), every(LIST_EVERY, refresh))


async def read_study(b: Browser, sid: str, rng: random.Random, a: argparse.Namespace, video: bool) -> None:
    """Open a study, page through it and comment on it; with ``video``, play and scrub that, too."""
    base = f"/api/studies/{quote(sid, safe='')}"
    seen: list[list[float]] = []

    revision = None
    at = 0  # the page on screen

    async def live():
        nonlocal revision
        now = json.loads(await b.get("Live poll", f"{base}/live", True))["annotations_rev"]
        if revision is not None and now != revision:
            revision = now
            # Activation marks are comments, so the page asks for those again as well.
            await together(b.get("Comments", f"{base}/annotations", True), b.get("Activation", f"{base}/protocol", True))
        revision = now

    async def comment():
        if not a.comment_every:
            return
        while True:
            await asyncio.sleep(rng.expovariate(1 / a.comment_every))
            try:
                body = {"onset": round(at * PAGE_SECONDS + rng.uniform(0, PAGE_SECONDS), 3), "text": "Load test comment"}
                out = json.loads(await b.request("Add comment", "POST", f"{base}/annotations", body))
                b.record.unwritten += bool(out.get("warning"))
            except HttpError:
                pass  # already noted

    async def report_seen():
        if seen:
            spans = seen[:]
            seen.clear()
            await b.request("Pages seen", "POST", f"{base}/coverage", {"spans": spans}, True)

    first = asyncio.create_task(together(
        b.get("Comments", f"{base}/annotations"), b.get("Candidates", f"{base}/detections"),
        live(), b.get("Pages seen", f"{base}/coverage", True)))
    side: list[asyncio.Task] = [first]
    try:
        study = json.loads(await b.get(OPEN, base))
        side.append(asyncio.create_task(together(
            b.get("Trends", f"{base}/trends"), b.get("Seizure burden", f"{base}/seizure-burden", True),
            b.get("Activation", f"{base}/protocol"))))
        videos = []
        try:
            videos = json.loads(await b.get("Videos", f"{base}/videos"))["items"]
        except HttpError:
            pass
        clip = next((v for v in videos if v["start"] is not None and v["duration"]), None) if video else None
        last = max(0, int(study["duration_seconds"] // PAGE_SECONDS) - 1)
        montages = [m["id"] for m in study["montages"]] or ["referential"]
        view = urlencode({"duration": PAGE_SECONDS, "montage": montages[0], "lff": 1, "hff": 70, "notch": 60, "max_points": 2560})
        loaded: dict[int, asyncio.Task] = {}

        def load(k: int) -> asyncio.Task | None:
            if not 0 <= k <= last:
                return None
            t = loaded.get(k)
            if t is None or (t.done() and t.exception()):
                t = loaded[k] = asyncio.create_task(b.get("Page data", f"{base}/data?start={k * PAGE_SECONDS}&{view}"))
                t.add_done_callback(lambda t: t.cancelled() or t.exception())  # noted already
                side.append(t)
            return t

        film: asyncio.Task | None = None

        def show(k: int, playing: bool = True) -> None:
            """Move the video to page ``k``."""
            nonlocal film
            if film:
                film.cancel()
            film = None
            t = k * PAGE_SECONDS - clip["start"] if clip else -1
            if 0 <= t < (clip["duration"] if clip else 0):
                url = f"{base}/videos/{quote(clip['id'], safe='')}/stream"
                film = asyncio.create_task(quietly(b.play(url, t, clip["duration"], playing)))
                side.append(film)

        async def drag() -> int:
            """Drag along the timeline to another page: pages and pictures follow on the way."""
            a0, a1 = at, rng.randint(0, last)
            for i in range(1, DRAG_STEPS):
                k = a0 + (a1 - a0) * i // DRAG_STEPS
                for near in (k, k + 1):
                    if sum(not t.done() for t in loaded.values()) < PAGES_LOADING:
                        load(near)
                if i % 3 == 0:  # a player shows one picture before it jumps to the next
                    show(k, playing=False)
                await asyncio.sleep(DRAG_STEP_SECONDS)
            return a1

        async def turn_pages():
            nonlocal at
            k = rng.randint(0, max(0, last - a.pages))
            show(k)
            for _ in range(a.pages):
                at = k
                with b.record.timing(PAGE) as wait:
                    # The page on screen, then two ahead and one back, as the review screen does.
                    now = load(k)
                    for near in (k + 1, k + 2, k - 1):
                        load(near)
                    try:
                        await now
                    except HttpError as exc:
                        wait.failed = str(exc)
                if not wait.failed:
                    seen.append([k * PAGE_SECONDS, (k + 1) * PAGE_SECONDS])
                await asyncio.sleep(a.page_every if clip else a.page_every * rng.uniform(0.5, 1.5))
                if clip and rng.random() < a.page_every / a.scrub_every:
                    k = await drag()
                    show(k)
                elif k >= last:
                    break
                else:
                    k += 1

        await alongside(turn_pages(), every(LIVE_EVERY, live), every(COVERAGE_EVERY, report_seen), comment())
        await quietly(report_seen())
    finally:
        for t in side:
            t.cancel()
        await asyncio.gather(*side, return_exceptions=True)


async def reader(n: int, a: argparse.Namespace, rec: Record, plan: "Plan", delay: float) -> None:
    rng = random.Random(f"{a.first_reader}/{n}")
    await asyncio.sleep(delay)
    b = Browser(a.url, rec)
    reads = int((n + 1) * a.reading / 100) > int(n * a.reading / 100)
    watches = rng.random() * 100 < a.video
    try:
        while True:
            try:
                await b.sign_in(f"loadtest-{a.first_reader + n:05d}", plan.groups)
                break
            except HttpError:
                await asyncio.sleep(5)
        unread = lambda: b.get("Notifications", "/api/notifications/unread", True)  # noqa: E731

        async def work():
            if not reads:
                return await watch_list(b)
            while True:
                try:
                    await read_study(b, rng.choice(plan.studies), rng, a, watches)
                except HttpError:
                    await asyncio.sleep(2)  # the study did not open; the reader tries another

        await alongside(work(), every(UNREAD_EVERY, unread))
    finally:
        b.close()


# ----- the test


class Plan:
    def __init__(self, groups: list[str], studies: list[str], total: int):
        self.groups, self.studies, self.total = groups, studies, total


async def prepare(a: argparse.Namespace) -> Plan:
    """Check that this is a test server with only made-up studies, and choose the ones to read."""
    b = Browser(a.url, Record())
    try:
        cfg = json.loads(await b.get("", "/auth/config"))
        if cfg.get("mode") != "dev":
            raise Stop("This server does not use development sign-in, so it is not a test server. "
                       "Set one up as described under \"Load test\" in the README.")
        groups = list(cfg.get("dev_groups") or [])
        await b.sign_in("loadtest-setup", groups[:20])
        total, others, longest = json.loads(await b.get("", "/api/studies?limit=1"))["total"], 0, []
        for offset in range(0, total, 1000):
            page = json.loads(await b.get("", f"/api/studies?limit=1000&offset={offset}&sort=duration"))["items"]
            others += sum(not s["patient_id"].upper().startswith(ID_PREFIX) for s in page)
            longest += [s for s in page if s["status"] == "ok" and (s["duration_seconds"] or 0) >= 6 * PAGE_SECONDS]
        if others:
            raise Stop(f"This server also holds {others} studies that this tool did not make (their patient ID does not start "
                       f"with {ID_PREFIX}). Use a test server that holds only made-up studies.")
        marked = [s for s in longest if s["patient_id"].upper().startswith(ID_PREFIX + LONG.upper())]
        chosen = marked or longest
        if a.video:
            chosen.sort(key=lambda s: not s.get("videos"))  # stable: those with video first
            if chosen and not chosen[0].get("videos"):
                raise Stop("--video: none of the studies to read has video. Make some with: load_test.py studies OUTDIR")
        studies = [s["id"] for s in chosen]
        if a.reading and not studies:
            raise Stop("No made-up study of a minute or longer was found to read. Make some with: load_test.py studies OUTDIR")
        if a.studies_open:
            if a.studies_open > len(studies):
                raise Stop(f"--studies-open {a.studies_open}: only {len(studies)} studies to read were found.")
            studies = studies[: a.studies_open]
        return Plan(groups[:20], studies, total)
    except HttpError as exc:
        raise Stop(f"The server could not be used: {exc}") from None
    finally:
        b.close()


async def lag_meter(out: list[float]) -> None:
    """How late this program itself runs. When it is late, the computer it runs on is the limit."""
    while True:
        t = time.monotonic()
        await asyncio.sleep(0.05)
        out.append(time.monotonic() - t - 0.05)


def row(cells) -> str:
    return "  ".join(str(c).rjust(w) for c, w in zip(cells, (7, 10, 7, 13, 13, 13, 13, 7))) + "  "


async def run(a: argparse.Namespace) -> dict:
    plan = await prepare(a)
    limits = {PAGE: a.max_page, LIST: a.max_list, OPEN: a.max_open, VIDEO: a.max_video}
    print(f"{plan.total} made-up studies, {len(plan.studies)} of them to read. {a.reading}% of readers read, the others have the list open.")
    print(f"Passes when 95% of page turns take at most {a.max_page:g} s, lists {a.max_list:g} s, opening a study {a.max_open:g} s, "
          f"video jumps {a.max_video:g} s, other requests {a.max_other:g} s, "
          f"and at most {a.max_failed:g}% of requests fail.\n")
    print(row(["Readers", "Requests/s", "MB/s", "Page 50%/95%", "List 50%/95%", "Open 50%/95%", "Video 50%/95%", "Failed"]) + "Result", flush=True)
    rec, tasks, steps = Record(), [], []
    lags: list[float] = []
    meter = asyncio.create_task(lag_meter(lags))
    try:
        for want in a.readers:
            new = want - len(tasks)
            ramp = max(new / a.sign_ins, a.settle)
            tasks += [asyncio.create_task(reader(len(tasks) + i, a, rec, plan, ramp * i / max(1, new))) for i in range(new)]
            await asyncio.sleep(ramp + a.settle)
            for t in tasks:
                if t.done():
                    t.result()  # raises what stopped the reader
            rec.reset()
            lags.clear()
            since = time.monotonic()
            await asyncio.sleep(a.seconds)
            s = {"readers": want, **summarize(rec, since, time.monotonic())}
            s["generator_lag_p95"] = round(percentile(lags, 95), 3)
            s["over"] = verdict(s, limits, a.max_other, a.max_failed)
            steps.append(s)
            pair = lambda k: "{p50:.2f}/{p95:.2f}".format(**s["kinds"][k]) if k in s["kinds"] else "-"  # noqa: E731
            print(row([want, s["requests_per_second"], s["mb_per_second"], pair(PAGE), pair(LIST), pair(OPEN), pair(VIDEO), s["failed"]])
                  + ("OVER: " + ", ".join(s["over"]) if s["over"] else "ok"), flush=True)
            if s["generator_lag_p95"] > 0.1:
                print("         This computer can't keep up with imitating so many readers, so the figures are too pessimistic. "
                      "Run it on another machine, or split it with --first-reader.")
            if s["over"] and not a.keep_going:
                break
    finally:
        for t in (meter, *tasks):
            t.cancel()
        await asyncio.gather(meter, *tasks, return_exceptions=True)
    return {"studies": plan.total, "studies_read": len(plan.studies), "reading_percent": a.reading, "page_every": a.page_every, "comment_every": a.comment_every, "video_percent": a.video, "scrub_every": a.scrub_every,
            "limits": {**{LIMIT_LABELS[k]: v for k, v in limits.items()}, "other": a.max_other, "failed_percent": a.max_failed}, "steps": steps}


def details(s: dict) -> str:
    out = [f"\nEvery kind of request with {s['readers']} readers (seconds):",
           f"  {'':<16}{'count':>7}{'50%':>8}{'95%':>8}{'99%':>8}{'longest':>9}{'failed':>8}"]
    for k, v in s["kinds"].items():
        out.append(f"  {k:<16}{v['count']:>7}{v['p50']:>8.2f}{v['p95']:>8.2f}{v['p99']:>8.2f}{v['max']:>9.2f}{v['failed']:>8}")
    out += [f"  {n} x {why}" for why, n in s["failures"].items()]
    if s["comments_not_yet_in_file"]:
        out.append(f"  {s['comments_not_yet_in_file']} comments were saved but not yet written to the study file (retried by the server)")
    if s["video_stalls"]:
        out.append(f"  Video paused to load {s['video_stalls']} times")
    return "\n".join(out)


# ----- made-up studies


def video_header(seconds: int) -> bytes:
    """An MP4 header the server can read. No pictures follow, only bytes of the right number."""
    def box(kind: bytes, *parts: bytes) -> bytes:
        body = b"".join(parts)
        return struct.pack(">I4s", 8 + len(body), kind) + body

    codec = box(b"stsd", struct.pack(">II", 0, 1), struct.pack(">I4s", 86, b"avc1"), bytes(78))
    track = box(b"trak", box(b"mdia", box(b"hdlr", struct.pack(">II4s", 0, 0, b"vide"), bytes(13)), box(b"minf", box(b"stbl", codec))))
    film = box(b"mvhd", struct.pack(">IIIII", 0, 0, 0, 1000, seconds * 1000), bytes(80))
    return (box(b"ftyp", b"isom", bytes(4), b"isomavc1") + box(b"moov", film, track)
            + struct.pack(">I4sQ", 1, b"mdat", 16 + seconds * VIDEO_BYTES_PER_SECOND))


def make_studies(a: argparse.Namespace) -> None:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import make_sample_study as sample
    import numpy as np

    if os.path.isdir(a.outdir) and os.listdir(a.outdir):
        raise Stop(f"{a.outdir} is not empty. Choose a new folder, so that nothing in it is mixed with made-up studies.")
    fs = 256
    each = int(a.minutes * 60) * fs * len(sample.CHANNELS) * 2
    small = 10 * fs * len(sample.CHANNELS) * 2
    films = min(a.videos, a.long)
    seconds = a.minutes * 60
    need = a.long * each + a.short * small + films * seconds * VIDEO_BYTES_PER_SECOND
    os.makedirs(a.outdir, exist_ok=True)
    free = shutil.disk_usage(a.outdir).free
    print(f"{a.long} studies of {a.minutes:g} minutes and {a.short} short ones, {films} with video: {need / 1e9:.1f} GB")
    if need > free * 0.9:
        raise Stop(f"Only {free / 1e9:.1f} GB is free there.")
    rng = np.random.default_rng(1)

    def write(name: str, block, times: int) -> None:
        folder = os.path.join(a.outdir, name[:-2])  # a hundred to a folder
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{name}.dat"), "wb") as fh:
            for _ in range(times):
                sample.write_block(fh, block)
        with open(os.path.join(folder, f"{name}.lay"), "w", newline="\r\n") as fh:
            fh.write(sample.lay_text(f"{name}.dat", fs, name))

    minute = sample.synth(fs, 0.0, 60.0, (20.0, 40.0), rng)
    for i in range(a.long):
        write(f"{LONG}-{i:05d}", np.roll(minute, i * 977, axis=1), max(1, int(a.minutes)))
    second = rng.integers(0, 256, VIDEO_BYTES_PER_SECOND, dtype=np.uint8).tobytes()
    for i in range(films):
        name = f"{LONG}-{i:05d}"
        with open(os.path.join(a.outdir, name[:-2], f"{name}.mp4"), "wb") as fh:
            fh.write(video_header(seconds))
            for n in range(seconds):
                fh.write(n.to_bytes(4, "big") + second[4:])
    for i in range(a.short):
        write(f"loadlist-{i:05d}", minute[:, : 10 * fs], 1)
    print("Done. Add the folder as a location of the test server; it lists the studies after its next scan.")


# ----- command line


def positive(kind):
    def parse(v: str):
        n = kind(v)
        if not 0 < n < float("inf"):
            raise argparse.ArgumentTypeError("must be more than 0")
        return n
    return parse


def reader_steps(v: str) -> list[int]:
    try:
        steps = [int(x) for x in v.split(",")]
    except ValueError:
        raise argparse.ArgumentTypeError("give numbers separated by commas, like 50,100,200") from None
    if steps[0] < 1 or any(b <= a for a, b in itertools.pairwise(steps)):
        raise argparse.ArgumentTypeError("each step needs more readers than the one before")
    return steps


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    m = sub.add_parser("studies", help="make up studies for the test server")
    m.add_argument("outdir")
    m.add_argument("--long", type=positive(int), default=40, help="studies to read (default 40)")
    m.add_argument("--minutes", type=positive(int), default=60, help="length of each of those (default 60, about 37 MB)")
    m.add_argument("--short", type=int, default=2000, help="10-second studies that fill the list (default 2000)")
    m.add_argument("--videos", type=int, default=2, help="how many of the studies to read have video, 675 MB an hour each (default 2)")
    r = sub.add_parser("run", help="imitate readers and report how long they wait")
    r.add_argument("url", help="the test server, like http://127.0.0.1:8000")
    r.add_argument("--readers", type=reader_steps, default=[25, 50, 100, 200, 400], help="readers in each step (default 25,50,100,200,400)")
    r.add_argument("--seconds", type=positive(float), default=60, help="how long each step is measured (default 60)")
    r.add_argument("--settle", type=positive(float), default=10, help="seconds to wait before measuring a step (default 10)")
    r.add_argument("--sign-ins", type=positive(float), default=10, help="new readers a second (default 10)")
    r.add_argument("--reading", type=int, choices=range(101), metavar="0-100", default=50, help="percent of readers with a study open (default 50)")
    r.add_argument("--page-every", type=positive(float), default=5, help="seconds a reader looks at a page, on average (default 5)")
    r.add_argument("--pages", type=positive(int), default=40, help="pages read before opening the next study (default 40)")
    r.add_argument("--studies-open", type=positive(int), metavar="N", help="readers share only N studies, to test many in the same one (default: all)")
    r.add_argument("--video", type=int, choices=range(101), metavar="0-100", default=0,
                   help="percent of those reading who play the study's video and scrub, where it has one (default 0)")
    r.add_argument("--scrub-every", type=positive(float), default=30, help="seconds between scrubs of someone playing video, on average (default 30)")
    r.add_argument("--comment-every", type=float, default=120, help="seconds between one reader's comments, on average; 0 for none (default 120)")
    r.add_argument("--first-reader", type=int, default=1, help="number of the first reader, when several machines run the test (default 1)")
    r.add_argument("--max-page", type=positive(float), default=1.0, help="longest wait for a page turn that passes (default 1)")
    r.add_argument("--max-list", type=positive(float), default=2.0, help="longest wait for the study list that passes (default 2)")
    r.add_argument("--max-open", type=positive(float), default=3.0, help="longest wait to open a study that passes (default 3)")
    r.add_argument("--max-video", type=positive(float), default=2.0, help="longest wait for the picture after a jump that passes (default 2)")
    r.add_argument("--max-other", type=positive(float), default=3.0, help="longest any other request may take, except trends (default 3)")
    r.add_argument("--max-failed", type=float, default=0.5, help="percent of requests that may fail (default 0.5)")
    r.add_argument("--keep-going", action="store_true", help="go on after a step that is over the limits")
    r.add_argument("--json", metavar="FILE", help="also write every figure to a file")
    return ap


def raise_file_limit() -> None:
    try:
        import resource
    except ImportError:  # Windows
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = 65536 if hard == resource.RLIM_INFINITY else min(65536, hard)
    if soft != resource.RLIM_INFINITY and soft < want:
        resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    if a.command == "studies":
        make_studies(a)
        return 0
    raise_file_limit()
    try:
        result = asyncio.run(run(a))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    passed = [s["readers"] for s in result["steps"] if not s["over"]]
    print(details(result["steps"][-1]))
    if not passed:
        print("\nNo step passed. Start with fewer readers.")
    elif len(passed) == len(result["steps"]):
        print(f"\nEvery step passed: at least {max(passed)} readers. Add larger steps to find the limit.")
    else:
        print(f"\nMost readers in a step that passed: {max(passed)}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
