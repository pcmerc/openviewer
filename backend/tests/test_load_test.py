"""The load test tool: its figures, and that it refuses a server that is not for testing."""

import argparse
import asyncio
import json
import os
import socket
import sys
import threading
import time

import pytest
import uvicorn

from app import video as V

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools"))
import load_test as L  # noqa: E402

from .conftest import server_policy  # noqa: E402
from .conftest import scan as scan_client  # noqa: E402


def scan(app):
    scan_client(argparse.Namespace(app=app))


def test_percentiles_and_unanswered_requests():
    assert [L.percentile([3.0, 1.0, 2.0, 4.0], q) for q in (50, 95, 100)] == [2.0, 4.0, 4.0]
    rec = L.Record()
    for start, seconds, failed in ((10, 0.1, ""), (11, 0.2, "HTTP 500"), (5, 9.0, "")):
        t = L.Timing(rec, L.LIST)
        t.start, t.seconds, t.failed = start, seconds, failed
        rec.done.append(t)
    stuck = L.Timing(rec, L.LIST)
    stuck.start = 12
    rec.open.add(stuck)
    s = L.summarize(rec, 10, 20)
    # The one from before the step is left out; the one never answered counts with its 8 seconds so far.
    assert s["kinds"][L.LIST] == {"count": 3, "failed": 1, "p50": 0.2, "p95": 8, "p99": 8, "max": 8}
    assert s["failures"] == {"HTTP 500": 1}
    assert L.verdict(s, {L.LIST: 2.0}, 3.0, 0.5) == ["list 8.0 s", "50.0% failed"]
    assert L.verdict(s, {}, 3.0, 60) == ["study list 8.0 s"]
    assert L.verdict(L.summarize(L.Record(), 0, 10), {L.LIST: 2.0}, 3.0, 0.5) == ["nothing answered"]


def test_arguments():
    p = L.parser()
    assert p.parse_args(["run", "http://x", "--readers", "5,10"]).readers == [5, 10]
    for bad in ("0", "10,5", "a"):
        with pytest.raises(SystemExit):
            p.parse_args(["run", "http://x", "--readers", bad])


@pytest.fixture
def server(app_env, monkeypatch):
    """The app on a real port, as the tool speaks HTTP itself."""
    from app.main import create_app

    server_policy(monkeypatch, "off")

    app = create_app(start_scanner=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", app
    srv.should_exit = True
    thread.join(10)


def _args(url, *more) -> argparse.Namespace:
    return L.parser().parse_args(["run", url, "--readers", "4", "--seconds", "3", "--settle", "0.5", "--page-every", "0.3", *more])


def test_refuses_servers_that_are_not_for_testing(server, monkeypatch):
    from app.config import get_settings

    url, app = server
    with pytest.raises(L.Stop, match="not a test server"):  # no development sign-in
        asyncio.run(L.prepare(_args(url)))
    monkeypatch.setenv("OV_DEV_AUTH_ENABLED", "true")
    get_settings.cache_clear()
    scan(app)
    assert asyncio.run(L.prepare(_args(url))).total == 2
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as db:
        db.query(Study).first().patient_id = "12345"
        db.commit()
    with pytest.raises(L.Stop, match="also holds 1 studies") as e:
        asyncio.run(L.prepare(_args(url)))
    assert "12345" not in str(e.value)


def test_run_with_video_and_comments(tmp_path, study_root, server, monkeypatch, capsys):
    from app.config import get_settings

    url, app = server
    monkeypatch.setenv("OV_DEV_AUTH_ENABLED", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(L, "VIDEO_BYTES_PER_SECOND", 20_000)
    films = tmp_path / "films"
    L.make_studies(argparse.Namespace(outdir=str(films), long=1, minutes=2, short=2, videos=1))
    with pytest.raises(L.Stop, match="not empty"):
        L.make_studies(argparse.Namespace(outdir=str(films), long=1, minutes=2, short=2, videos=1))
    made = films / "loadlong-000"
    p = V.probe(str(made / "loadlong-00000.mp4"))
    assert (p.status, p.duration) == ("ok", 120.0)
    made.rename(study_root / "emu" / "load")
    scan(app)
    out = tmp_path / "out.json"
    assert L.main(["run", url, "--readers", "4", "--seconds", "4", "--settle", "0.5", "--reading", "75", "--page-every", "0.3",
                   "--studies-open", "1", "--video", "100", "--scrub-every", "2", "--comment-every", "1", "--json", str(out)]) == 0
    step = json.loads(out.read_text())["steps"][0]
    assert step["failed"] == 0 and step["comments_not_yet_in_file"] == 0
    assert {L.PAGE, L.VIDEO, "Page data", "Add comment", "Comments", "Live poll"} <= step["kinds"].keys()
    assert "Load test comment" in (study_root / "emu" / "load" / "loadlong-00000.lay").read_text()
    shown = capsys.readouterr().out.lower()
    assert "readers" in shown and "synth" not in shown and "loadlong" not in shown  # no patient or study names
