"""Converting video browsers cannot play: the cache, the queue and the API."""

import json
import os
import shutil
import stat
import subprocess
import time

import pytest

from app import video_convert as C
from app.config import Settings, get_settings

from .conftest import scan
from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")


@pytest.fixture
def cache(tmp_path, monkeypatch, app_env):
    d = tmp_path / "converted"
    d.mkdir()
    monkeypatch.setenv("OV_VIDEO_CONVERT_DIR", str(d))
    get_settings.cache_clear()
    yield d
    C.wait_idle(60)
    get_settings.cache_clear()


def make(path, fmt_args, seconds=2, size="320x240", extra=()):
    """A short test-pattern video written by ffmpeg."""
    subprocess.run(
        [FFMPEG, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=10",
         "-f", "lavfi", "-i", "sine=frequency=440", "-t", str(seconds), *fmt_args, *extra, str(path)],
        check=True, stdin=subprocess.DEVNULL)


def _age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


def test_copies_are_named_without_names_and_follow_the_source_file():
    a = C.cache_key("icu", "study-1", "video-1", 1000, 5)
    assert len(a) == 40 and int(a, 16) >= 0
    assert a == C.cache_key("icu", "study-1", "video-1", 1000, 5)
    # A changed source file, another video or another study: another copy.
    others = {C.cache_key("icu", "study-1", "video-1", 1001, 5), C.cache_key("icu", "study-1", "video-1", 1000, 6),
              C.cache_key("icu", "study-1", "video-2", 1000, 5), C.cache_key("emu", "study-1", "video-1", 1000, 5)}
    assert len(others) == 4 and a not in others


def test_off_until_a_folder_and_ffmpeg_are_there(tmp_path, monkeypatch, app_env):
    get_settings.cache_clear()
    assert C.enabled() is False  # nothing configured
    monkeypatch.setenv("OV_VIDEO_CONVERT_DIR", str(tmp_path / "missing"))
    get_settings.cache_clear()
    assert C.enabled() is False  # the folder is not there
    (tmp_path / "missing").mkdir()
    monkeypatch.setenv("OV_VIDEO_FFMPEG", "no-such-ffmpeg-program")
    get_settings.cache_clear()
    assert C.enabled() is False  # no ffmpeg
    monkeypatch.setenv("OV_VIDEO_FFMPEG", "sh")  # any program that is there
    get_settings.cache_clear()
    assert C.enabled() is True
    monkeypatch.setenv("OV_VIDEO_ENABLED", "false")
    get_settings.cache_clear()
    assert C.enabled() is False
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="OV_VIDEO_CONVERT_DIR"):
        Settings(video_convert_dir="relative/folder")
    with pytest.raises(ValueError, match="OV_VIDEO_CONVERT_CACHE_GB"):
        Settings(video_convert_cache_gb=0)


def test_state_is_read_from_the_folder(cache):
    key = "a" * 40
    assert C.state(key) == "none"
    (cache / f"{key}.queued").touch()
    assert C.state(key) == "converting"
    _age(cache / f"{key}.queued", C.STALE_S + 5)  # the server that queued it stopped
    assert C.state(key) == "none"
    (cache / f"{key}.lock").touch()
    assert C.state(key) == "converting"
    _age(cache / f"{key}.lock", C.STALE_S + 5)
    (cache / f"{key}.failed").touch()
    assert C.state(key) == "failed"
    (cache / f"{key}.mp4").write_bytes(b"x")
    assert C.state(key) == "ready"


def test_cache_is_kept_within_its_limits(cache, monkeypatch):
    mb = 1024 * 1024
    for i, days in enumerate((1, 2, 3, 40)):
        f = cache / f"{i:040d}.mp4"
        f.write_bytes(bytes(mb))
        _age(f, days * 86400)
    (cache / "old.part").touch()
    _age(cache / "old.part", 3600)
    (cache / "new.lock").touch()
    (cache / "recent.failed").touch()
    (cache / "old.failed").touch()
    _age(cache / "old.failed", 8 * 86400)
    (cache / "notes.txt").write_text("not ours")

    # Not watched for longer than the keep time: gone, with what a stopped server left behind.
    assert C.evict() == 3
    assert sorted(os.listdir(cache)) == [f"{0:040d}.mp4", f"{1:040d}.mp4", f"{2:040d}.mp4", "new.lock", "notes.txt", "recent.failed"]

    # Over the size limit: the least recently watched go first, and watching counts.
    monkeypatch.setenv("OV_VIDEO_CONVERT_CACHE_GB", str(2.5 / 1024))
    get_settings.cache_clear()
    C.touch(f"{2:040d}")
    assert C.evict() == 1
    assert sorted(n for n in os.listdir(cache) if n.endswith(".mp4")) == [f"{0:040d}.mp4", f"{2:040d}.mp4"]


def test_api_says_when_conversion_is_not_set_up(client):
    d = client.app.state.locations["icu"].path
    with open(os.path.join(d, "alpha_cam.avi"), "wb") as fh:
        fh.write(b"RIFF" + bytes(100))
    scan(client)
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    url = f"/api/studies/{first_study(client)['id']}/videos"
    r = client.get(url).json()
    assert r["unplayable"]["count"] == 1 and r["unplayable"]["convert"] is False and r["can_convert"] is False
    assert client.post(f"{url}/convert", headers=h).status_code == 409


@needs_ffmpeg
def test_convert_watch_and_align(client, cache):
    d = client.app.state.locations["icu"].path
    # The sample recording starts 12/15/2026 09:00:00 and runs three minutes.
    make(os.path.join(d, "alpha_2026-12-15_09-00-30.avi"), ["-c:v", "mpeg4", "-c:a", "mp3"], size="321x241")
    make(os.path.join(d, "alpha_2026-12-15_09-01-30.wmv"), ["-c:v", "wmv2", "-c:a", "wmav2"])
    make(os.path.join(d, "alpha_2026-12-15_09-02-00.mpg"), ["-c:v", "mpeg2video", "-c:a", "mp2", "-f", "mpeg"], size="1920x1080", seconds=1)
    with open(os.path.join(d, "alpha_2026-12-15_09-02-30.avi"), "wb") as fh:
        fh.write(b"RIFF" + bytes(4000))  # not a video at all
    with open(os.path.join(d, "alpha_list.avi"), "w") as fh:
        fh.write("ffconcat version 1.0\nfile /etc/hostname\n")  # a script that points elsewhere
    scan(client)

    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/videos"
    r = client.get(url).json()
    assert r["items"] == [] and r["can_convert"]
    assert r["unplayable"] == {"count": 5, "types": ["avi", "mpg", "wmv"], "convert": True, "converting": 0, "failed": 0}

    assert client.post(f"{url}/convert").status_code == 403  # no CSRF token
    r = client.post(f"{url}/convert", json={"near": 95}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["unplayable"]["converting"] + len(r.json()["items"]) + r.json()["unplayable"]["failed"] == 5
    assert C.wait_idle(120)

    r = client.get(url).json()
    assert r["unplayable"] == {"count": 2, "types": ["avi"], "convert": True, "converting": 0, "failed": 2}
    a, b, c = r["items"]
    assert [(v["start"], v["source"], v["type"], v["codec"], v["converted"]) for v in (a, b, c)] == [
        (30.0, "name", "video/mp4", "avc1", True), (90.0, "name", "video/mp4", "avc1", True), (120.0, "name", "video/mp4", "avc1", True)]
    assert all(0.9 < v["duration"] < 2.5 for v in (a, b, c))
    assert "alpha" not in json.dumps(r)

    # The copies: private files named by a hash, nothing else left behind.
    names = sorted(os.listdir(cache))
    assert [n.rsplit(".", 1)[1] for n in names].count("mp4") == 3 and not [n for n in names if n.endswith((".part", ".lock", ".queued"))]
    assert all(len(n.split(".")[0]) == 40 and stat.S_IMODE(os.stat(cache / n).st_mode) == 0o600 for n in names)
    # The originals are untouched.
    assert sorted(n for n in os.listdir(d) if n.startswith("alpha_2026")) == [
        "alpha_2026-12-15_09-00-30.avi", "alpha_2026-12-15_09-01-30.wmv", "alpha_2026-12-15_09-02-00.mpg", "alpha_2026-12-15_09-02-30.avi"]

    # Played from the copy, with ranges, as H.264 no larger than 720 lines and with nothing carried over about the file.
    s = f"{url}/{c['id']}/stream"
    whole = client.get(s)
    assert whole.status_code == 200 and whole.headers["content-type"] == "video/mp4" and whole.content[4:8] == b"ftyp"
    assert whole.headers["cache-control"] == "no-store"
    part = client.get(s, headers={"Range": "bytes=10-19"})
    assert part.status_code == 206 and part.content == whole.content[10:20]
    copy = next(cache / n for n in names if os.path.getsize(cache / n) == len(whole.content))
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height:format_tags", "-of", "json", str(copy)],
        capture_output=True, check=True).stdout)
    assert [(x["codec_name"], x.get("width"), x.get("height")) for x in info["streams"]] == [("h264", 1280, 720), ("aac", None, None)]
    assert set(info["format"]["tags"]) <= {"major_brand", "minor_version", "compatible_brands", "encoder"}

    # Aligned like any other file; the files that would not convert move with the rest.
    r = client.put(f"{url}/{a['id']}/align", json={"start": 28, "apply_to_all": True}, headers=h)
    assert r.status_code == 200, r.text
    assert [(v["start"], v["source"]) for v in r.json()["items"]] == [(28.0, "manual"), (88.0, "manual"), (118.0, "manual")]

    # Asking again tries the failed ones again, and only those.
    r = client.post(f"{url}/convert", headers=h)
    assert r.status_code == 200 and C.wait_idle(60)
    assert client.get(url).json()["unplayable"]["failed"] == 2
    assert sum(n.endswith(".mp4") for n in os.listdir(cache)) == 3

    # A new scan changes nothing; a replaced source file is converted afresh.
    scan(client)
    assert [v["start"] for v in client.get(url).json()["items"]] == [28.0, 88.0, 118.0]
    make(os.path.join(d, "alpha_2026-12-15_09-00-30.avi"), ["-c:v", "mpeg4", "-c:a", "mp3"], seconds=3)
    scan(client)
    r = client.get(url).json()
    assert len(r["items"]) == 2 and r["unplayable"]["count"] == 3 and r["unplayable"]["failed"] == 2
    assert client.get(f"{url}/{a['id']}/stream").status_code == 404  # the old copy is not the new file
    client.post(f"{url}/convert", headers=h)
    assert C.wait_idle(60)
    r = client.get(url).json()
    assert len(r["items"]) == 3 and 2.5 < r["items"][0]["duration"] < 3.5 and r["items"][0]["start"] == 28.0

    # Audited without file names: one entry per request that queued something.
    admin = {"X-CSRF-Token": dev_login(client, "root", ["ov-admin"])}
    ev = [e for e in client.get("/api/admin/audit?limit=200", headers=admin).json()["items"] if e["action"] == "video.convert"]
    assert sorted(e["detail"]["files"] for e in ev) == [2, 3, 5] and "alpha" not in json.dumps(ev)

    # Trainees read studies, so they can ask; a read-only role and another location's reader cannot.
    ht = {"X-CSRF-Token": dev_login(client, "tina", ["ov-trainee", "eeg-icu"])}
    assert client.get(url).json()["can_convert"] is True
    assert client.post(f"{url}/convert", headers=ht).status_code == 200
    assert C.wait_idle(60)
    hd = {"X-CSRF-Token": dev_login(client, "dana", ["ov-dev", "eeg-icu"])}
    assert client.get(url).json()["can_convert"] is False
    assert client.post(f"{url}/convert", headers=hd).status_code == 403
    assert client.get(s, headers={"Range": "bytes=0-9"}).status_code == 206  # but can watch
    hb = {"X-CSRF-Token": dev_login(client, "bob", ["ov-user", "eeg-emu"])}
    assert client.post(f"{url}/convert", headers=hb).status_code == 404 and client.get(s).status_code == 404

    # A copy removed from the cache: the file is offered for conversion again, not as a broken video.
    dev_login(client, "alice")
    os.remove(copy)
    r = client.get(url).json()
    assert len(r["items"]) == 2 and r["unplayable"]["count"] == 3
    assert client.get(s).status_code == 404


@needs_ffmpeg
def test_a_single_converted_file_is_placed(client, cache, monkeypatch):
    monkeypatch.setenv("OV_TIMEZONE", "America/Chicago")
    get_settings.cache_clear()
    d = client.app.state.locations["icu"].path
    # QuickTime keeps its recording time in UTC: 15:01:00Z is 09:01:00 in Chicago, a minute into the recording.
    make(os.path.join(d, "alpha_cam.mov"), ["-c:v", "mpeg4", "-c:a", "aac"], extra=["-metadata", "creation_time=2026-12-15T15:01:00Z"])
    scan(client)
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    url = f"/api/studies/{first_study(client)['id']}/videos"
    assert client.post(f"{url}/convert", headers=h).status_code == 200
    assert C.wait_idle(60)
    (v,) = client.get(url).json()["items"]
    assert (v["start"], v["source"], v["converted"]) == (60.0, "metadata", True)
    scan(client)  # and it stays there
    (v,) = client.get(url).json()["items"]
    assert (v["start"], v["source"]) == (60.0, "metadata")


@needs_ffmpeg
def test_time_limit_and_links(cache, tmp_path, monkeypatch):
    src = tmp_path / "long.avi"
    make(src, ["-c:v", "mpeg4", "-c:a", "mp3"], seconds=60, size="1280x720")
    key = C.cache_key("icu", "s", "v", 1, 1)
    monkeypatch.setattr(C, "BEAT_S", 0.05)
    monkeypatch.setenv("OV_VIDEO_CONVERT_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("OV_VIDEO_FFMPEG", "sleep-forever")
    get_settings.cache_clear()
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "sleep-forever").write_text("#!/bin/sh\nexec sleep 600\n")
    os.chmod(fake / "sleep-forever", 0o755)
    monkeypatch.setenv("PATH", f"{fake}{os.pathsep}{os.environ['PATH']}")
    started = time.monotonic()
    assert C.convert(C.Source(key, str(src), "s", "v")) == (False, None)
    assert time.monotonic() - started < 20
    assert C.state(key) == "failed" and sorted(os.listdir(cache)) == [f"{key}.failed"]

    # A link in the file's place is not followed.
    monkeypatch.setenv("OV_VIDEO_FFMPEG", "ffmpeg")
    get_settings.cache_clear()
    link = tmp_path / "link.avi"
    os.symlink(src, link)
    key2 = C.cache_key("icu", "s", "w", 1, 1)
    assert C.convert(C.Source(key2, str(link), "s", "w")) == (False, None) and C.state(key2) == "failed"
