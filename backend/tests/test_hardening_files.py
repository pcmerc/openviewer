"""Hostile study files and comments: attacks found in security audits, and that they no longer work."""

import json
import logging
import math
import os
import threading
import time
from collections import Counter
from datetime import datetime

import pytest
from sqlalchemy import select

from app import burden, compare, limits, protocol, quietlog
from app import db as dbmod
from app import layfile as L
from app.api import detections as detections_api
from app.api.videos import _parse_range
from app.edf_export import ExportComment, export_edf
from app.eeg import compute_trends, hemisphere, render_window
from app.formats import FormatError, open_recording
from app.models import Annotation, AuditEvent, DailyReport, Study
from app.pdf import wrap
from app.reporting import clean_text
from app.safefile import open_regular
from app.scanner import Scanner

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)


def write_lay(path, comments="", info="", channels="Fp1=1\nF7=2\n", rate="256", n=2, seconds=60, calibration="0.1"):
    path.write_bytes((
        f"[FileInfo]\nFile={path.stem}.dat\nFileType=Interleaved\nSamplingRate={rate}\nHeaderLength=0\n"
        f"Calibration={calibration}\nWaveformCount={n}\nDataType=0\n{info}"
        f"[Patient]\nFirst=Pat\nLast=Secretname\nID=M9\nTestDate=01/02/2026\nTestTime=10:00:00\n"
        f"[ChannelMap]\n{channels}[Comments]\n{comments}").encode("latin-1"))
    with open(path.with_suffix(".dat"), "wb") as fh:
        fh.truncate(int(float(rate) * n * 2 * seconds) if math.isfinite(float(rate)) else 1000)
    return path


def write_edf(path, signals, record_seconds, records, pid="M9 M 01-JAN-1980 Secret_Name", low="-100", high="100"):
    def f(s, w):
        return str(s).encode().ljust(w)[:w]
    ns = len(signals)
    h = (f("0", 8) + f(pid, 80) + f("Startdate X X X X", 80) + f("01.01.26", 8) + f("10.00.00", 8) + f(256 * (ns + 1), 8)
         + f("EDF+C", 44) + f(records, 8) + f(record_seconds, 8) + f(ns, 4))
    h += b"".join(f(name, 16) for name, _ in signals) + b" " * 80 * ns + f("uV", 8) * ns + f(low, 8) * ns + f(high, 8) * ns
    h += f(-32768, 8) * ns + f(32767, 8) * ns + b" " * 80 * ns + b"".join(f(k, 8) for _, k in signals) + b" " * 32 * ns
    with open(path, "wb") as fh:
        fh.write(h)
        fh.truncate(len(h) + 2 * sum(k for _, k in signals) * records)
    return path


def study_id(rel):
    with dbmod.session_factory()() as s:
        return s.scalar(select(Study.id).where(Study.rel_path == rel))


def rescan(client, times=1):
    for _ in range(times):
        scan(client)


# ------------------------------------------------------------------ comments that pose as other parts of the file

INJECT = "ok\x85[Patient]\x85Last=Impostor\x85ID=OTHER\x85[FileInfo]\x85SamplingRate=512\x85File=beta2.dat"


def test_a_comment_cannot_change_the_patient_or_the_signal(client, study_root):
    csrf = {"X-CSRF-Token": dev_login(client, groups=("ov-user", "eeg-emu"))}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    before = client.get(f"/api/studies/{sid}").json()
    lay = study_root / "emu" / "beta.lay"
    for sep in ("\x85", "\x1c", "\u2028", "\x0b"):
        r = client.post(f"/api/studies/{sid}/annotations", json={"onset": 1, "text": INJECT.replace("\x85", sep)}, headers=csrf)
        assert r.status_code == 201 and r.json()["warning"] is None
    assert b"Impostor" in lay.read_bytes() and b"\x85" not in lay.read_bytes()
    rescan(client)
    after = client.get(f"/api/studies/{sid}").json()
    assert after["patient"] == before["patient"] and after["sampling_rate"] == before["sampling_rate"]


def test_files_changed_by_the_old_attack_are_read_correctly_and_repaired(client, study_root):
    """What a released version could have left behind: the raw line in the file, and the false name in the database."""
    csrf = {"X-CSRF-Token": dev_login(client, groups=("ov-user", "eeg-emu"))}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    aid = client.post(f"/api/studies/{sid}/annotations", json={"onset": 1, "text": "marker"}, headers=csrf).json()["annotation"]["id"]
    lay = study_root / "emu" / "beta.lay"
    bad = f"1.000,0.000,0,100,{INJECT}"
    lay.write_bytes(lay.read_bytes().replace(b"1.000,0.000,0,100,marker", bad.encode("latin-1")))
    with dbmod.session_factory()() as s:
        st = s.get(Study, sid)
        real, st.patient_name, st.primary_mtime_ns = st.patient_name, "Impostor", 0  # 0: as the migration leaves it
        a = s.get(Annotation, aid)
        a.text, a.file_line, a.writeback_state = INJECT, bad, "pending"
        a.updated_at = datetime(2026, 1, 1)
        s.commit()
    rescan(client, 2)
    assert client.get("/api/studies").json()["items"][0]["patient_name"] == real
    assert b"\x85" not in lay.read_bytes()
    assert lay.read_bytes().count(b"Impostor") == 1  # still there, as plain words in the comment
    assert client.delete(f"/api/annotations/{aid}", headers=csrf).status_code == 200
    assert b"Impostor" not in lay.read_bytes()


def test_the_recorders_own_comment_survives_an_identical_one_made_here(client, study_root):
    write_lay(study_root / "emu" / "same.lay", comments="5.000,0.000,0,100,Seizure\n")
    rescan(client)
    csrf = {"X-CSRF-Token": dev_login(client, groups=("ov-user", "eeg-emu"))}
    sid = study_id("same.lay")
    url = f"/api/studies/{sid}/annotations"
    aid = client.post(url, json={"onset": 5, "text": "Seizure"}, headers=csrf).json()["annotation"]["id"]
    lay = study_root / "emu" / "same.lay"
    assert lay.read_bytes().count(b"Seizure") == 2
    rescan(client)
    assert sorted(a["origin"] for a in client.get(url).json()["items"]) == ["app", "file"]
    client.delete(f"/api/annotations/{aid}", headers=csrf)
    assert lay.read_bytes().count(b"5.000,0.000,0,100,Seizure") == 1


def test_lines_are_removed_by_count_and_only_from_the_comments():
    raw = b"[FileInfo]\nx,y\n[Comments]\nx,y\n\nx,y\nz\n"
    assert L.replace_comment_lines(raw, Counter({"x,y": 1}), []) == b"[FileInfo]\nx,y\n[Comments]\nx,y\n\nz\n"
    big = b"[Comments]\n" + b"\n" * 500_000 + b"a\n"
    t = time.monotonic()
    L.replace_comment_lines(big, Counter({"a": 1}), ["b"])
    assert time.monotonic() - t < 3


def test_comments_never_grow_a_header_past_what_can_be_read(client, study_root, monkeypatch):
    from app import writeback
    csrf = {"X-CSRF-Token": dev_login(client, groups=("ov-user", "eeg-emu"))}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    lay = study_root / "emu" / "beta.lay"
    before = lay.read_bytes()
    monkeypatch.setattr(writeback, "MAX_LAY_BYTES", len(before) + 10)
    r = client.post(f"/api/studies/{sid}/annotations", json={"onset": 1, "text": "x" * 50}, headers=csrf)
    assert r.status_code == 201 and r.json()["warning"]  # kept here, and the reader is told
    assert lay.read_bytes() == before


# ------------------------------------------------------------------ links, pipes and swapped folders


def test_links_and_pipes_are_not_opened(tmp_path):
    root, outside = tmp_path / "in", tmp_path / "out"
    (root / "d").mkdir(parents=True)
    outside.mkdir()
    (outside / "s.lay").write_text("secret")
    os.symlink(outside, root / "link")
    os.symlink(outside / "s.lay", root / "d" / "s.lay")
    os.mkfifo(root / "d" / "pipe.lay")
    (root / "d" / "ok.lay").write_text("fine")
    for bad in ("link/s.lay", "d/s.lay", "d/pipe.lay", "../out/s.lay", "d", "d/none.lay"):
        with pytest.raises(OSError):
            open_regular(str(root / bad), str(root))
    os.close(open_regular(str(root / "d" / "ok.lay"), str(root)))


def test_a_folder_swapped_for_a_link_shows_nothing_and_is_not_written_to(client, study_root):
    icu, emu = study_root / "icu", study_root / "emu"
    (emu / "d").mkdir()
    write_lay(emu / "d" / "w.lay")
    write_lay(icu / "w.lay", comments="1,0,0,100,icu note\n")
    rescan(client)
    sid = study_id("d/w.lay")
    csrf = {"X-CSRF-Token": dev_login(client, groups=("ov-user", "eeg-emu"))}
    assert client.get(f"/api/studies/{sid}").status_code == 200
    os.rename(emu / "d", emu / ".d")
    os.symlink(icu, emu / "d")
    assert client.get(f"/api/studies/{sid}").status_code in (404, 409, 422)
    r = client.post(f"/api/studies/{sid}/annotations", json={"onset": 3, "text": "crossed over"}, headers=csrf)
    assert r.json().get("warning") or r.status_code >= 400
    assert b"crossed over" not in (icu / "w.lay").read_bytes()


def test_a_pipe_in_place_of_a_study_does_not_hang(client, study_root):
    dev_login(client)
    sid = client.get("/api/studies").json()["items"][0]["id"]
    (study_root / "icu" / "alpha.dat").unlink()
    os.mkfifo(study_root / "icu" / "alpha.dat")
    done = []
    th = threading.Thread(target=lambda: done.append(client.get(f"/api/studies/{sid}/data").status_code), daemon=True)
    th.start()
    th.join(10)
    assert done and done[0] >= 400


def test_leftover_temporary_files_are_cleared(client, study_root):
    old, new = (study_root / "emu" / f".ov-tmp-{c * 16}" for c in "ab")
    for f in (old, new):
        f.write_text("x")
    os.utime(old, (1, 1))
    rescan(client)
    assert not old.exists() and new.exists()


# ------------------------------------------------------------------ impossible values and enormous claims


@pytest.mark.parametrize("bad", [{"rate": "inf"}, {"rate": "nan"}, {"rate": "1e300"}, {"rate": "1e-300"}, {"calibration": "inf"}, {"n": 99999}])
def test_impossible_headers_are_refused(tmp_path, bad):
    write_lay(tmp_path / "x.lay", **{"seconds": 0, **bad})
    with pytest.raises(FormatError):
        open_recording(str(tmp_path / "x.lay"), str(tmp_path))


def test_one_bad_file_does_not_break_the_list(client, study_root):
    icu = study_root / "icu"
    write_lay(icu / "a.lay", rate="inf")
    write_lay(icu / "b.lay", comments="inf,0,0,100,x\n1e308,1,0,100,y\n2,nan,0,100,z\n3,0,0,100,real\n4,0,0,100,nul\0nul\n")
    write_edf(icu / "c.edf", [("Fp1", 1)], "1e-300", 5)
    write_edf(icu / "d.edf", [("Fp1", 256)], "1", 5, low="-1e308", high="1e308")
    with open(icu / "e.lay", "wb") as fh:
        fh.write(b"[FileInfo]\nFile=e.dat\nSamplingRate=256\nWaveformCount=2\nHeaderLength=" + b"9" * 40 + b"\n")
    (icu / "e.dat").write_bytes(b"\0" * 1000)
    rescan(client)
    dev_login(client)
    r = client.get("/api/studies")
    assert r.status_code == 200
    for s in r.json()["items"]:
        for part in ("", "/annotations", "/data", "/protocol", "/seizure-burden"):
            assert client.get(f"/api/studies/{s['id']}{part}").status_code < 500, (s["id"], part)
    notes = client.get(f"/api/studies/{study_id('b.lay')}/annotations").json()["items"]
    assert [n["text"] for n in notes] == ["real", "nul nul"]


def test_times_in_requests_must_be_finite(client):
    dev_login(client)
    sid = client.get("/api/studies").json()["items"][0]["id"]
    for q in ("data?start=inf", "data?start=1e300", "data?duration=inf", "spectrum?start=inf", "map?t=inf", "map?t=nan",
              "export.edf?start=0&duration=inf", "export.edf?start=inf&duration=1"):
        assert client.get(f"/api/studies/{sid}/{q}").status_code == 422, q


def test_a_small_file_cannot_claim_all_the_memory(tmp_path):
    huge = write_lay(tmp_path / "h.lay", rate="100000", n=1024, seconds=400)
    rec = open_recording(str(huge), str(tmp_path))
    for work in (lambda: render_window(rec, 0, 30, "referential", None, None, None, 4000), lambda: compute_trends(rec)):
        with pytest.raises(limits.TooMuchData):
            work()
    # Extra signals count too, whatever the main ones say.
    write_edf(tmp_path / "x.edf", [("Fp1", 1), ("Fp2", 1), ("F3", 1), ("X1", 1_000_000), ("X2", 1_000_000)], "0.01", 3000)
    rec = open_recording(str(tmp_path / "x.edf"), str(tmp_path))
    with pytest.raises(limits.TooMuchData):
        render_window(rec, 0, 30, "referential", None, None, None, 4000)


def test_large_pieces_of_work_take_turns(monkeypatch):
    monkeypatch.setattr(limits, "WAIT_SECONDS", 0.05)
    big = limits.HEAVY_VALUES + 1
    with limits.heavy(big), limits.heavy(big), limits.heavy(1):
        with pytest.raises(limits.Busy), limits.heavy(big):
            pass
    with limits.heavy(big):
        pass


def test_many_comments_at_one_moment_do_not_blow_up_an_export(tmp_path):
    write_lay(tmp_path / "e.lay", seconds=600)
    rec = open_recording(str(tmp_path / "e.lay"), str(tmp_path))
    comments = [ExportComment(1, 0, f"{i:05d}" + "x" * 195) for i in range(18000)]
    body, size = export_edf(rec, 0, 600, comments, True)
    data = b"".join(body)
    assert len(data) == size < 20_000_000
    assert all(f"{i:05d}xx".encode() in data for i in (0, 9000, 17999))


# ------------------------------------------------------------------ text that takes forever


def test_no_text_takes_forever():
    t = time.monotonic()
    protocol.classify("", "sleep" + " " * 2_000_000 + "x")
    hemisphere("1" * 2_000_000 + "x")
    assert "".join(wrap("W" * 20_000, "F1", 10, 504)) == "W" * 20_000
    marks = burden.merge([(i * 10.0, i * 10.0 + 5) for i in range(20_000)], 200_000)
    assert burden.worst_hour(marks, 200_000) == pytest.approx(1800, abs=5)
    info = L.parse_lay_text("[FileInfo]\nFile=a.dat\nSamplingRate=256\nWaveformCount=2\n[Comments]\n" + "1,1,,,x\n" * 400_000)
    assert len(info.comments) == L.MAX_COMMENTS
    assert time.monotonic() - t < 15


def test_worst_hour_is_unchanged():
    def slow(merged, duration):
        span = min(3600.0, duration)
        starts = {s for s, _ in merged} | {e - span for _, e in merged}
        at = (min(max(0.0, x), max(0.0, duration - span)) for x in starts)
        return max(sum(max(0.0, min(e, a + span) - max(s, a)) for s, e in merged) for a in at)

    for seed in range(20):
        iv = [((seed * 977 + i * 1313) % 20_000, (seed * 977 + i * 1313) % 20_000 + (i * 37 % 900) + 1) for i in range(40)]
        merged = burden.merge([(float(a), float(b)) for a, b in iv], 21_000)
        assert burden.worst_hour(merged, 21_000) == pytest.approx(slow(merged, 21_000))


@pytest.mark.parametrize("header", ["bytes=0-" + "9" * 5000, "bytes=" + "9" * 5000 + "-", "bytes=--", "bytes=5-2"])
def test_odd_range_headers(header):
    try:
        _parse_range(header, 10)
    except Exception as exc:  # noqa: BLE001 - refused, not failed
        assert getattr(exc, "status_code", None) == 416


# ------------------------------------------------------------------ the rest


def test_logs_hold_no_patient_text(caplog):
    quietlog.install()
    log = logging.getLogger("openviewer.test")
    try:
        open("/nowhere/" + "_".join(["Doe", "Jane"]) + ".lay")
    except OSError:
        log.exception("reading failed")
    text = "".join(logging.Formatter("%(message)s").format(r) for r in caplog.records)
    assert "reading failed" in text and "FileNotFoundError" in text and "Doe_Jane" not in text


def test_searches_for_candidates_are_limited(client, study_root, monkeypatch):
    for i in range(12):
        write_lay(study_root / "icu" / f"n{i}.lay", seconds=20)
    rescan(client)
    csrf = {"X-CSRF-Token": dev_login(client)}
    gate = threading.Event()
    monkeypatch.setattr(detections_api, "_run", lambda *a: gate.wait(20))
    try:
        got = [client.post(f"/api/studies/{study_id(f'n{i}.lay')}/detections/run", headers=csrf).status_code for i in range(12)]
        assert got == [202] * 10 + [429] * 2 or got == [200] * 10 + [429] * 2
    finally:
        gate.set()
    for _ in range(100):
        if not detections_api._mine:
            break
        time.sleep(0.02)
    assert not detections_api._mine


def test_patient_search_stays_out_of_addresses_and_reading_is_audited(client):
    csrf = {"X-CSRF-Token": dev_login(client)}
    r = client.post("/api/studies/list", json={"q": "alpha", "sort": "name"}, headers=csrf)
    assert r.status_code == 200 and len(r.json()["items"]) == 1
    assert client.post("/api/studies/list", json={"q": "nobody"}, headers=csrf).json()["items"] == []
    assert client.post("/api/studies/list", json={"limit": 5000}, headers=csrf).status_code == 422
    assert client.post("/api/studies/list", json={}).status_code == 403  # no CSRF token
    sid = r.json()["items"][0]["id"]
    client.get(f"/api/studies/{sid}/annotations")
    client.get(f"/api/studies/{sid}/priors")
    with dbmod.session_factory()() as s:
        events = s.scalars(select(AuditEvent)).all()
    assert {"annotation.view", "study.priors", "study.list"} <= {e.action for e in events}
    assert "alpha" not in json.dumps([e.detail for e in events])


def test_unknown_and_foreign_comments_look_the_same(client):
    csrf = {"X-CSRF-Token": dev_login(client)}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    aid = client.post(f"/api/studies/{sid}/annotations", json={"onset": 1, "text": "x"}, headers=csrf).json()["annotation"]["id"]
    csrf = {"X-CSRF-Token": dev_login(client, "bob", ("ov-user", "eeg-emu"))}
    a, b = (client.delete(f"/api/annotations/{i}", headers=csrf) for i in (aid, "0" * 36))
    assert (a.status_code, a.json()) == (b.status_code, b.json()) and a.status_code == 404


def test_a_free_text_template_name_is_not_audited(client):
    csrf = {"X-CSRF-Token": dev_login(client)}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    r = client.put(f"/api/studies/{sid}/interpretation", json={"sections": {}, "template": "Jane Doe", "base_rev": None}, headers=csrf)
    assert r.status_code == 200
    with dbmod.session_factory()() as s:
        assert s.scalar(select(AuditEvent.detail).where(AuditEvent.action == "report.create"))["template"] == "other"


def test_names_in_other_alphabets_are_compared():
    assert compare.name_key("Иванов, Иван") != compare.name_key("Петров, Пётр")
    assert compare.name_key("Иванов, Иван") == compare.name_key("иван ИВАНОВ")
    assert compare.name_key("Müller, Jörg") != compare.name_key("Maller, Jarg")


def test_half_characters_are_dropped():
    assert clean_text("a\ud83db\x85c\td", 100) == "abc\td"


def test_two_saves_of_a_daily_note_at_once(client, study_root, monkeypatch):
    from app.api import daily as daily_api
    csrf = {"X-CSRF-Token": dev_login(client)}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    url = f"/api/studies/{sid}/daily/{client.get(f'/api/studies/{sid}/daily').json()['days'][0]['index']}"
    assert client.put(url, json={"text": "one", "base_rev": None}, headers=csrf).status_code == 200
    real = daily_api._find

    def meanwhile(db, study, day):
        r = real(db, study, day)
        with dbmod.session_factory()() as other:  # someone else saves between the check and the commit
            other.connection().exec_driver_sql("UPDATE daily_reports SET rev = rev + 1, text = 'theirs'")
            other.commit()
        return r

    monkeypatch.setattr(daily_api, "_find", meanwhile)
    monkeypatch.setattr(daily_api, "_frozen", lambda *a: None)
    assert client.put(url, json={"text": "mine", "base_rev": 1}, headers=csrf).status_code == 409
    monkeypatch.undo()
    with dbmod.session_factory()() as s:
        assert s.scalar(select(DailyReport.text)) == "theirs"


def test_one_failing_location_does_not_stop_the_others(client, monkeypatch):
    from app import scanner as S
    real = S.scan_location

    def failing(db, loc):
        if loc.id == "icu":
            raise RuntimeError("Doe, Jane")
        return real(db, loc)

    monkeypatch.setattr(S, "scan_location", failing)
    s = Scanner(dbmod.session_factory, client.app.state.locations, 1)
    s.run_once()
    assert s.last_stats["icu"]["errors"] == 1 and "errors" in s.last_stats["emu"]
