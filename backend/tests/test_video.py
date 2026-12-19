"""Video recorded with a study: finding the files, timing them, streaming and alignment."""

import json
import os
import struct
from datetime import datetime, timezone

from app import video as V

from .conftest import scan
from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

MP4_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)


def box(kind: bytes, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def mp4(seconds: float = 60.0, created: datetime | None = None, codec: bytes = b"avc1", pad: int = 2000, moov: bool = True) -> bytes:
    """The smallest file probe_mp4 accepts: headers only, with ``pad`` bytes standing in for the pictures."""
    made = int((created - MP4_EPOCH).total_seconds()) if created else 0
    mvhd = box(b"mvhd", struct.pack(">IIIII", 0, made, made, 1000, int(seconds * 1000)), bytes(80))
    hdlr = box(b"hdlr", struct.pack(">II4s", 0, 0, b"vide"), bytes(13))
    stsd = box(b"stsd", struct.pack(">II", 0, 1), struct.pack(">I4s", 86, codec), bytes(78))
    trak = box(b"trak", box(b"mdia", hdlr, box(b"minf", box(b"stbl", stsd))))
    out = box(b"ftyp", b"isom", bytes(4), b"isomavc1")
    if moov:
        out += box(b"moov", mvhd, trak)
    return out + box(b"mdat", bytes(range(256)) * (pad // 256 + 1))


def el(eid: int, payload: bytes) -> bytes:
    n = len(payload)
    size = bytes([0x80 | n]) if n < 127 else b"\x01" + n.to_bytes(7, "big")
    return eid.to_bytes((eid.bit_length() + 7) // 8, "big") + size + payload


def webm(seconds: float = 30.0, created: datetime | None = None) -> bytes:
    info = el(0x2AD7B1, (1_000_000).to_bytes(3, "big")) + el(0x4489, struct.pack(">d", seconds * 1000))
    if created:
        ns = int((created - datetime(2001, 1, 1, tzinfo=timezone.utc)).total_seconds() * 1e9)
        info += el(0x4461, ns.to_bytes(8, "big", signed=True))
    tracks = el(0xAE, el(0x83, b"\x01") + el(0x86, b"V_VP9"))
    seg = el(0xEC, bytes(20)) + el(0x1549A966, info) + el(0x1654AE6B, tracks) + el(0x1F43B675, bytes(500))
    return el(0x1A45DFA3, el(0x4282, b"webm")) + el(0x18538067, seg)


def test_probe_reads_headers_and_survives_bad_files(tmp_path):
    made = datetime(2026, 12, 15, 15, 0, 30, tzinfo=timezone.utc)
    f = tmp_path / "a.mp4"
    f.write_bytes(mp4(75.5, made))
    p = V.probe(str(f))
    assert (p.status, p.duration, p.created, p.codec) == ("ok", 75.5, made, "avc1")

    f.write_bytes(mp4(10, moov=False))  # still being written: no index yet
    assert V.probe(str(f)).status == "incomplete"

    w = tmp_path / "b.webm"
    w.write_bytes(webm(30, made))
    p = V.probe(str(w))
    assert (p.status, round(p.duration, 3), p.created, p.codec) == ("ok", 30.0, made, "vp9")

    # Truncated, random and hostile headers are refused, never raised on.
    good = mp4(10, made)
    for i, junk in enumerate([b"", b"\x00" * 64, good[:40], good[:120], os.urandom(4096),
                              struct.pack(">I4s", 1, b"ftyp") + b"\xff" * 8, struct.pack(">I4s", 0, b"ftyp"),
                              b"\x1a\x45\xdf\xa3" + b"\xff" * 64, webm(5)[:50]]):
        for ext in (".mp4", ".webm"):
            g = tmp_path / f"junk{i}{ext}"
            g.write_bytes(junk)
            assert V.probe(str(g)).status in ("unreadable", "incomplete")
    assert V.probe(str(tmp_path / "missing.mp4")).status == "unreadable"


def test_time_from_file_name():
    t = V.time_from_name
    assert t("cam1_2026-12-15_09-01-30.mp4", "") == datetime(2026, 12, 15, 9, 1, 30)
    assert t("20261215_090130.webm", "") == datetime(2026, 12, 15, 9, 1, 30)
    assert t("room 2026.12.15 09h01m30.250.mp4", "") == datetime(2026, 12, 15, 9, 1, 30, 250000)
    # A date in the study's own name is the study's, not the file's.
    assert t("EEG_20261215_090000.mp4", "EEG_20261215_090000") is None
    assert t("EEG_20261215_090000_20261215_091500.mp4", "EEG_20261215_090000") == datetime(2026, 12, 15, 9, 15)
    assert t("clip_0001.mp4", "") is None and t("2026-13-45_99-99-99.mp4", "") is None
    assert t("mrn123456789012345.mp4", "") is None  # a long number is not a time


def test_timeline_follows_sync_points_pauses_and_midnight():
    day = "12/15/2026"
    tl = V.Timeline(day, "", [(0, 32400.0)], 256, 600)
    assert tl.elapsed(datetime(2026, 12, 15, 9, 1, 0)) == 60
    assert tl.elapsed(datetime(2026, 12, 15, 8, 59, 0)) == -60  # camera started first
    assert tl.elapsed(datetime(2026, 12, 20, 9, 0, 0)) is None  # another day's file is not this recording's

    # Paused for 10 minutes after the first 5: clock jumps, samples don't.
    tl = V.Timeline(day, "", [(0, 32400.0), (256 * 300, 32400.0 + 900)], 256, 1200)
    assert tl.elapsed(datetime(2026, 12, 15, 9, 4, 0)) == 240
    assert tl.elapsed(datetime(2026, 12, 15, 9, 10, 0)) == 300  # inside the pause
    assert tl.elapsed(datetime(2026, 12, 15, 9, 16, 0)) == 360

    # Overnight: sync points wrap at midnight, the video's date does not.
    tl = V.Timeline(day, "", [(0, 85000.0), (256 * 2000, 600.0)], 256, 4000)
    assert tl.elapsed(datetime(2026, 12, 16, 0, 20, 0)) == 2600
    # No date in the header: go by the time of day.
    tl = V.Timeline("", "23:00:00", [], 256, 7200)
    assert tl.elapsed(datetime(2026, 1, 1, 0, 30, 0)) == 5400
    assert V.Timeline("", "", [], 256, 100).elapsed(datetime(2026, 1, 1)) is None


def test_index_file_is_not_trusted(tmp_path):
    f = tmp_path / "s.video.json"
    f.write_text(json.dumps({"videos": [
        {"file": "ok.mp4", "start": "2026-12-15T09:02:00", "camera": "Bed <b>1</b>"},
        {"file": "sub/two.mp4", "offset": 12.5},
        {"file": "../other/x.mp4", "offset": 1}, {"file": "/etc/passwd", "offset": 1},
        {"file": ".hidden/x.mp4", "offset": 1}, {"file": 7}, "nonsense",
        {"file": "utc.mp4", "start": "2026-12-15T15:00:00Z"},
    ]}))
    m = V.read_manifest(str(f), V.zone("America/Chicago"))
    assert set(m) == {"ok.mp4", "sub/two.mp4", "utc.mp4"}
    assert m["ok.mp4"].start == datetime(2026, 12, 15, 9, 2) and m["ok.mp4"].camera == "Bed b1b"
    assert m["sub/two.mp4"].offset == 12.5
    assert m["utc.mp4"].start == datetime(2026, 12, 15, 9, 0)  # shown in the recorders' zone
    f.write_text("{not json")
    assert V.read_manifest(str(f), None) == {}


def test_which_files_belong_to_a_study():
    L = V.DirListing
    vids = {n: (1, 1) for n in ("s1.mp4", "s1_cam2.webm", "s10_x.mp4", "S1-b.MP4", "loose.mp4")}
    dirs = {
        "/r": L(studies=["s1.lay", "s10.lay"], videos=vids, manifests={"s1.video.json": (2, 2)}, subdirs=["s1_video", "video", "s10"]),
        "/r/s1_video": L(videos={"a.mp4": (3, 3)}),
        "/r/video": L(videos={"shared.mp4": (4, 4)}),
        "/r/s10": L(videos={"b.mp4": (5, 5)}),
        "/solo": L(studies=["rec.edf"], videos={"anything.mp4": (6, 6)}, subdirs=["Videos"]),
        "/solo/Videos": L(videos={"c.webm": (7, 7)}),
    }
    files, manifest = V.files_for("/r/s1.lay", dirs)
    # Two studies share the folder: only files named after this one, and its own sub-folder.
    assert set(files) == {"s1.mp4", "s1_cam2.webm", "S1-b.MP4", "s1_video/a.mp4"} and manifest == ("s1.video.json", (2, 2))
    assert set(V.files_for("/r/s10.lay", dirs)[0]) == {"s10_x.mp4", "s10/b.mp4"}
    # A folder with one study: everything in it, and its "videos" sub-folder.
    assert set(V.files_for("/solo/rec.edf", dirs)[0]) == {"anything.mp4", "Videos/c.webm"}
    assert V.files_for("/gone/x.lay", dirs) == ({}, None)


def _folder(client, loc="icu"):
    return client.app.state.locations[loc].path


def test_videos_found_timed_streamed_and_aligned(client, monkeypatch):
    d = _folder(client)
    # The sample recording starts 12/15/2026 09:00:00 and runs three minutes.
    clip = mp4(60)
    with open(os.path.join(d, "alpha_2026-12-15_09-00-30.mp4"), "wb") as fh:
        fh.write(clip)
    with open(os.path.join(d, "alpha_2026-12-15_09-01-30.mp4"), "wb") as fh:
        fh.write(mp4(45))
    with open(os.path.join(d, "alpha_cam.avi"), "wb") as fh:
        fh.write(b"RIFF" + bytes(100))
    with open(os.path.join(d, "alpha_part.mp4"), "wb") as fh:
        fh.write(mp4(10, moov=False))
    os.symlink("/etc/hostname", os.path.join(d, "alpha_link.mp4"))
    scan(client)

    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    assert st["videos"] == 2
    url = f"/api/studies/{st['id']}/videos"
    r = client.get(url).json()
    a, b = r["items"]
    assert [(v["start"], v["duration"], v["source"], v["type"], v["codec"]) for v in (a, b)] == [
        (30.0, 60.0, "name", "video/mp4", "avc1"), (90.0, 45.0, "name", "video/mp4", "avc1")]
    assert r["unplayable"] == {"count": 1, "types": ["avi"], "convert": False, "converting": 0, "failed": 0}
    assert r["incomplete"] == 1 and r["can_align"] and r["can_convert"] is False
    assert "alpha" not in json.dumps(r)  # no file names leave the server

    # Whole file, a range, the tail, and a range past the end.
    s = f"{url}/{a['id']}/stream"
    whole = client.get(s)
    assert whole.status_code == 200 and whole.content == clip
    assert whole.headers["accept-ranges"] == "bytes" and whole.headers["content-type"] == "video/mp4"
    assert whole.headers["cache-control"] == "no-store" and whole.headers["x-content-type-options"] == "nosniff"
    part = client.get(s, headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == clip[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(clip)}" and part.headers["content-length"] == "100"
    assert client.get(s, headers={"Range": "bytes=-50"}).content == clip[-50:]
    assert client.get(s, headers={"Range": f"bytes={len(clip) - 10}-"}).content == clip[-10:]
    over = client.get(s, headers={"Range": f"bytes={len(clip)}-"})
    assert over.status_code == 416 and over.headers["content-range"] == f"bytes */{len(clip)}"
    assert client.get(s, headers={"Range": "bytes=0-9,20-29"}).status_code == 200  # multi-part: everything
    assert client.get(f"{url}/nope/stream").status_code == 404

    # The camera clock was 2.5 s fast: move this file, and the other one with it.
    r = client.put(f"{url}/{a['id']}/align", json={"start": 27.5, "apply_to_all": True}, headers=h)
    assert r.status_code == 200, r.text
    assert [(v["start"], v["source"], v["aligned_by"]) for v in r.json()["items"]] == [(27.5, "manual", "alice"), (87.5, "manual", "alice")]
    # A new scan keeps the correction, even when a file changes.
    with open(os.path.join(d, "alpha_2026-12-15_09-01-30.mp4"), "wb") as fh:
        fh.write(mp4(50))
    scan(client)
    items = client.get(url).json()["items"]
    assert [(v["start"], v["duration"]) for v in items] == [(27.5, 60.0), (87.5, 50.0)]
    # One file on its own, then back to what was detected.
    r = client.put(f"{url}/{b['id']}/align", json={"start": 100}, headers=h).json()
    assert [v["start"] for v in r["items"]] == [27.5, 100.0]
    r = client.put(f"{url}/{a['id']}/align", json={"start": None, "apply_to_all": True}, headers=h).json()
    assert [(v["start"], v["source"], v["aligned_by"]) for v in r["items"]] == [(30.0, "name", None), (90.0, "name", None)]
    assert client.put(f"{url}/{a['id']}/align", json={"start": 1e9}, headers=h).status_code == 422
    assert client.put(f"{url}/{a['id']}/align", json={"start": 1}).status_code == 403  # no CSRF token

    # Audited without file names; streaming is recorded once, not per range request.
    admin = {"X-CSRF-Token": dev_login(client, "root", ["ov-admin"])}
    ev = client.get("/api/admin/audit?limit=200", headers=admin).json()["items"]
    views = [e for e in ev if e["action"] == "video.view"]
    aligns = [e for e in ev if e["action"] == "video.align"]
    assert len(views) == 1 and len(aligns) == 3
    assert {"files": 2, "reset": False, "shift_s": -2.5, "video": a["id"]} in [e["detail"] for e in aligns]
    assert "alpha" not in json.dumps(views + aligns)

    # Someone without the location sees nothing; a read-only role can watch but not align.
    dev_login(client, "bob", ["ov-user", "eeg-emu"])
    assert client.get(url).status_code == 404 and client.get(s).status_code == 404
    hd = {"X-CSRF-Token": dev_login(client, "dana", ["ov-dev", "eeg-icu"])}
    assert client.get(s, headers={"Range": "bytes=0-9"}).status_code == 206
    assert client.get(url).json()["can_align"] is False
    assert client.put(f"{url}/{a['id']}/align", json={"start": 1}, headers=hd).status_code == 403

    # A file that vanished is no longer offered.
    os.remove(os.path.join(d, "alpha_2026-12-15_09-00-30.mp4"))
    assert client.get(s).status_code == 409
    scan(client)
    dev_login(client, "alice")
    assert [v["start"] for v in client.get(url).json()["items"]] == [90.0]
    assert first_study(client)["videos"] == 1

    # Switched off: nothing is listed or served.
    from app.config import get_settings

    monkeypatch.setenv("OV_VIDEO_ENABLED", "false")
    get_settings.cache_clear()
    assert client.get(url).json()["items"] == []
    assert client.get(f"{url}/{b['id']}/stream").status_code == 404


def test_video_sources_index_metadata_folders_and_single_file(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("OV_TIMEZONE", "America/Chicago")
    get_settings.cache_clear()
    d = _folder(client)
    os.makedirs(os.path.join(d, "alpha_video"))
    os.makedirs(os.path.join(d, "elsewhere"))
    # Recorded 15:01:00 UTC = 09:01:00 in Chicago: one minute into the recording.
    with open(os.path.join(d, "alpha_video", "clip.mp4"), "wb") as fh:
        fh.write(mp4(20, datetime(2026, 12, 15, 15, 1, 0, tzinfo=timezone.utc)))
    with open(os.path.join(d, "elsewhere", "room.webm"), "wb") as fh:
        fh.write(webm(30))
    with open(os.path.join(d, "elsewhere", "skip.mp4"), "wb") as fh:
        fh.write(mp4(5))
    with open(os.path.join(d, "alpha.video.json"), "w") as fh:
        json.dump({"videos": [{"file": "elsewhere/room.webm", "start": "2026-12-15T09:02:00", "camera": "Room"},
                              {"file": "../../etc/passwd.mp4", "offset": 0}]}, fh)
    scan(client)
    dev_login(client, "alice")
    st = first_study(client)
    url = f"/api/studies/{st['id']}/videos"
    got = {(v["start"], v["source"], v["camera"], v["type"]) for v in client.get(url).json()["items"]}
    assert got == {(60.0, "metadata", "", "video/mp4"), (120.0, "index", "Room", "video/webm")}

    # The other location's single study takes every video in its folder; an only video with no
    # time of its own is taken to start with the recording.
    e = _folder(client, "emu")
    with open(os.path.join(e, "anything.mp4"), "wb") as fh:
        fh.write(mp4(15))
    scan(client)
    dev_login(client, "bob", ["ov-user", "eeg-emu"])
    st = first_study(client)
    items = client.get(f"/api/studies/{st['id']}/videos").json()["items"]
    assert [(v["start"], v["source"]) for v in items] == [(0.0, "assumed")]
    # With a second undated file, neither can be placed until a reader does it.
    with open(os.path.join(e, "another.mp4"), "wb") as fh:
        fh.write(mp4(15))
    scan(client)
    items = client.get(f"/api/studies/{st['id']}/videos").json()["items"]
    assert [v["start"] for v in items] == [None, None]


def test_time_zone_settings_are_checked(monkeypatch):
    import pytest

    from app.config import Settings
    from app.locations import LocationError, parse_locations

    loc = {"id": "a", "path": "/x", "groups": ["g"]}
    assert parse_locations({"locations": [{**loc, "timezone": "Europe/Paris"}]})["a"].timezone == "Europe/Paris"
    assert parse_locations({"locations": [loc]})["a"].timezone == ""
    for bad in ("Mars/Olympus", "../../etc/passwd", 5):
        with pytest.raises(LocationError):
            parse_locations({"locations": [{**loc, "timezone": bad}]})
    with pytest.raises(ValueError):
        Settings(environment="test", timezone="Nowhere/City")
    assert Settings(environment="test", timezone="America/Chicago").timezone == "America/Chicago"


def test_video_alignment_follows_a_moved_study(client, study_root):
    from .test_moves import comment, make_study, move, studies

    base = study_root / "icu" / "client1"
    make_study(base / "inprogress", "kappa")
    (base / "inprogress" / "kappa_2026-12-15_09-00-10.mp4").write_bytes(mp4(30))
    csrf = dev_login(client)
    scan(client)
    [st] = studies(client, "Kappa")
    comment(client, csrf, st["id"], "seen on video")
    url = f"/api/studies/{st['id']}/videos"
    [v] = client.get(url).json()["items"]
    assert client.put(f"{url}/{v['id']}/align", json={"start": 12.0}, headers={"X-CSRF-Token": csrf}).status_code == 200

    move(base / "inprogress", base / "complete", "kappa")
    os.rename(base / "inprogress" / "kappa_2026-12-15_09-00-10.mp4", base / "complete" / "kappa_2026-12-15_09-00-10.mp4")
    scan(client)
    scan(client)
    [after] = studies(client, "Kappa")
    assert after["id"] == st["id"] and after["videos"] == 1
    [w] = client.get(url).json()["items"]
    assert (w["id"], w["start"], w["source"]) == (v["id"], 12.0, "manual")
    assert client.get(f"{url}/{w['id']}/stream", headers={"Range": "bytes=0-3"}).status_code == 206
