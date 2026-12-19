"""Daily reports: a note per day of a long recording, signed day by day."""

import json

from sqlalchemy import select

from app import daily
from app import db as dbmod
from app.models import AuditEvent, DailyReport

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)
from .test_workflow import make_study


def spans(days):
    return [(d["start"], d["end"], d["start_at"]) for d in days]


def test_plan():
    # One day: the whole recording.
    assert spans(daily.plan("12/15/2026", "09:00:00", [(0, 32400.0)], 256, 600)) == [(0.0, 600.0, "2026-12-15T09:00:00")]
    # Across midnight: two days, the second dated the next day.
    two = daily.plan("12/15/2026", "23:55:00", [], 256, 600)
    assert spans(two) == [(0.0, 300.0, "2026-12-15T23:55:00"), (300.0, 600.0, "2026-12-16T00:00:00")]
    assert [d["date"] for d in two] == ["2026-12-15", "2026-12-16"] and [d["index"] for d in two] == [0, 1]
    # A site that cuts the day at 07:00 keeps that recording in one day.
    assert len(daily.plan("12/15/2026", "23:55:00", [], 256, 600, boundary_hour=7)) == 1
    assert spans(daily.plan("12/15/2026", "03:00:00", [], 256, 30 * 3600, boundary_hour=7)) == [
        (0.0, 14400.0, "2026-12-15T03:00:00"), (14400.0, 100800.0, "2026-12-15T07:00:00"), (100800.0, 108000.0, "2026-12-16T07:00:00")]
    # Three full days from 09:00 touch four calendar days.
    four = daily.plan("12/15/2026", "09:00:00", [(0, 32400.0)], 256, 3 * 86400)
    assert [d["end"] - d["start"] for d in four] == [54000.0, 86400.0, 86400.0, 32400.0]
    # No start time: 24-hour blocks with no dates.
    assert spans(daily.plan("", "", [], 256, 50 * 3600)) == [(0.0, 86400.0, None), (86400.0, 172800.0, None), (172800.0, 180000.0, None)]
    # Paused across midnight (23:30 to 01:30): the cut falls where recording resumes.
    paused = daily.plan("12/15/2026", "23:00:00", [(0, 82800.0), (1800 * 256, 5400.0)], 256, 3600)
    assert [(d["start"], d["end"]) for d in paused] == [(0.0, 1800.0), (1800.0, 3600.0)]
    # Stopped for most of a day (clock given past 24 h): the day in between is still its own day.
    gap = daily.plan("12/15/2026", "23:59:00", [(0, 86340.0), (30720, 172770.0)], 256, 180)
    assert spans(gap) == [(0.0, 60.0, "2026-12-15T23:59:00"), (60.0, 150.0, "2026-12-16T00:00:00"), (150.0, 180.0, "2026-12-17T00:00:00")]
    # Bounded, with every second in exactly one day.
    long = daily.plan("12/15/2026", "09:00:00", [], 256, 200 * 86400)
    assert len(long) == daily.MAX_DAYS and long[0]["start"] == 0 and long[-1]["end"] == 200 * 86400
    assert all(a["end"] == b["start"] for a, b in zip(long, long[1:]))
    assert daily.plan("12/15/2026", "09:00:00", [], 256, 0) == []


def overnight(study_root, name="overnight"):
    """A one-minute study that starts thirty seconds before midnight."""
    folder = study_root / "icu" / "long"
    make_study(folder, name)
    lay = folder / f"{name}.lay"
    raw = lay.read_bytes()
    assert b"TestTime=09:00:00" in raw and b"0=32400.0" in raw
    lay.write_bytes(raw.replace(b"TestTime=09:00:00", b"TestTime=23:59:30").replace(b"0=32400.0", b"0=86370.0"))


def study_id(client):
    return next(s["id"] for s in client.get("/api/studies").json()["items"] if s["test_time"] == "23:59:30")


def test_daily_notes(client, study_root):
    overnight(study_root)
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    scan(client)
    sid = study_id(client)
    url = f"/api/studies/{sid}/daily"
    got = client.get(url).json()
    assert [(d["start"], d["end"], d["date"]) for d in got["days"]] == [(0.0, 30.0, "2026-12-15"), (30.0, 60.0, "2026-12-16")]
    assert all(d["note"] is None and d["can"] == {"write": True, "sign": False, "reopen": False} for d in got["days"])
    assert got["frozen"] is False and got["boundary_hour"] == 0
    total = len(client.get(f"/api/studies/{sid}/annotations").json()["items"])
    assert sum(d["comments"] for d in got["days"]) == total

    # Seizure marks are counted in the day they start in.
    for onset, dur in ((5, 10), (40, 6), (50, 4)):
        r = client.post(f"/api/studies/{sid}/annotations", headers=h, json={"onset": onset, "duration": dur, "text": "", "category": "Seizure"})
        assert r.status_code in (200, 201), r.text
    got = client.get(url).json()
    assert [d["seizures"] for d in got["days"]] == [{"events": 1, "seconds": 10.0}, {"events": 2, "seconds": 10.0}]

    # Save, with the revision the edit started from.
    r = client.put(url + "/1", headers=h, json={"text": "Two brief seizures after midnight.\x00", "base_rev": None})
    assert r.status_code == 200, r.text
    note = r.json()["days"][1]["note"]
    assert note["text"] == "Two brief seizures after midnight." and note["rev"] == 1 and note["status"] == "draft" and note["updated_by"] == "alice"
    assert r.json()["days"][1]["can"] == {"write": True, "sign": True, "reopen": False}
    assert client.put(url + "/1", headers=h, json={"text": "stale", "base_rev": None}).status_code == 409
    assert client.put(url + "/1", headers=h, json={"text": "Two brief seizures.", "base_rev": 1}).json()["days"][1]["note"]["rev"] == 2
    assert client.put(url + "/2", headers=h, json={"text": "x", "base_rev": None}).status_code == 404
    assert client.put(url + "/-1", headers=h, json={"text": "x", "base_rev": None}).status_code == 404
    assert client.put(url + "/0", json={"text": "x", "base_rev": None}).status_code == 403  # no CSRF token
    assert client.put(url + "/0", headers=h, json={"text": "x" * 20000, "base_rev": None}).status_code == 422

    # An empty note cannot be signed; a stale revision cannot either.
    assert client.post(url + "/0/sign", headers=h, json={"rev": 0}).status_code == 409
    assert client.post(url + "/1/sign", headers=h, json={"rev": 1}).status_code == 409
    r = client.post(url + "/1/sign", headers=h, json={"rev": 2})
    assert r.status_code == 200, r.text
    day = r.json()["days"][1]
    assert day["note"]["status"] == "signed" and day["note"]["signed_by"] == "alice" and day["note"]["signed_by_me"] and day["note"]["integrity"] == "ok"
    assert day["can"] == {"write": False, "sign": False, "reopen": True}
    assert client.put(url + "/1", headers=h, json={"text": "changed", "base_rev": 3}).status_code == 409

    # Another reader cannot reopen it; an administrator can.
    hb = {"X-CSRF-Token": dev_login(client, "bob")}
    assert client.get(url).json()["days"][1]["can"]["reopen"] is False
    assert client.post(url + "/1/reopen", headers=hb, json={"rev": 3}).status_code == 403
    ha = {"X-CSRF-Token": dev_login(client, "root", groups=("ov-admin", "eeg-icu"))}
    r = client.post(url + "/1/reopen", headers=ha, json={"rev": 3})
    assert r.status_code == 200 and r.json()["days"][1]["note"]["status"] == "draft" and r.json()["days"][1]["note"]["signed_by"] is None

    # Tampering with a signed row shows.
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    assert client.post(url + "/1/sign", headers=h, json={"rev": 4}).status_code == 200
    with dbmod.session_factory()() as db:
        row = db.scalars(select(DailyReport).where(DailyReport.study_id == sid, DailyReport.day == 1)).one()
        row.text = "No seizures."
        db.commit()
    assert client.get(url).json()["days"][1]["note"]["integrity"] == "mismatch"

    # The audit log has what happened and never the words.
    with dbmod.session_factory()() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.study_id == sid, AuditEvent.action.like("daily.%"))).all()
        assert {"daily.view", "daily.update", "daily.sign", "daily.reopen"} <= {e.action for e in events}
        assert "seizures" not in json.dumps([e.detail for e in events])


def test_daily_access_and_freeze(client, study_root):
    overnight(study_root)
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    scan(client)
    sid = study_id(client)
    url = f"/api/studies/{sid}/daily"

    # A trainee writes but does not sign.
    ht = {"X-CSRF-Token": dev_login(client, "tina", groups=("ov-trainee", "eeg-icu"))}
    r = client.put(url + "/0", headers=ht, json={"text": "Quiet first night.", "base_rev": None})
    assert r.status_code == 200 and r.json()["days"][0]["can"]["sign"] is False and r.json()["trainee"] is True
    assert client.post(url + "/0/sign", headers=ht, json={"rev": 1}).status_code == 403

    # Another location's reader cannot see the study or its notes; a developer has no patient data.
    dev_login(client, "eve", groups=("ov-user", "eeg-emu"))
    assert client.get(url).status_code == 404
    he = {"X-CSRF-Token": dev_login(client, "eve", groups=("ov-user", "eeg-emu"))}
    assert client.put(url + "/0", headers=he, json={"text": "x", "base_rev": 1}).status_code == 404
    hd = {"X-CSRF-Token": dev_login(client, "dana", groups=("ov-dev",))}
    assert client.get(url).status_code in (403, 404)
    assert client.put(url + "/0", headers=hd, json={"text": "x", "base_rev": 1}).status_code in (403, 404)

    # Once the final report is signed the daily notes are frozen.
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    assert client.post(url + "/0/sign", headers=h, json={"rev": 1}).status_code == 200
    rep = f"/api/studies/{sid}/interpretation"
    r = client.put(rep, headers=h, json={"sections": {"impression": "Normal."}, "base_rev": None})
    assert r.status_code == 200, r.text
    r = client.post(rep + "/sign", headers=h, json={"rev": r.json()["report"]["rev"]})
    assert r.status_code == 200, r.text
    got = client.get(url).json()
    assert got["frozen"] is True and all(not any(d["can"].values()) for d in got["days"])
    assert client.put(url + "/1", headers=h, json={"text": "late", "base_rev": None}).status_code == 409
    assert client.post(url + "/0/reopen", headers=h, json={"rev": 2}).status_code == 409


def test_single_day_study(client):
    dev_login(client, "alice")
    sid = client.get("/api/studies").json()["items"][0]["id"]
    got = client.get(f"/api/studies/{sid}/daily").json()
    assert len(got["days"]) == 1 and got["days"][0]["start"] == 0


def test_daily_notes_in_report_pdf_and_search(client, study_root):
    from .test_structured_reports import _pdf_text

    overnight(study_root)
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    scan(client)
    sid = study_id(client)
    url = f"/api/studies/{sid}/daily"
    # Nothing written yet: the printed report has no daily notes and the search finds none.
    assert client.get(f"/api/studies/{sid}/report").json()["daily"] == []
    find = lambda q, **kw: client.post("/api/search", headers=h, json={"q": q, **kw}).json()  # noqa: E731
    assert find("zebrafish")["total"] == 0

    assert client.put(url + "/0", headers=h, json={"text": "Quiet night. No zebrafish events.", "base_rev": None}).status_code == 200
    assert client.put(url + "/1", headers=h, json={"text": "Frequent left temporal sharp waves.", "base_rev": None}).status_code == 200
    assert client.post(url + "/1/sign", headers=h, json={"rev": 1}).status_code == 200

    # The printable report lists the days that have a note, with who signed.
    got = client.get(f"/api/studies/{sid}/report").json()["daily"]
    assert [(d["index"], d["date"], d["status"], d["signed_by"]) for d in got] == [(0, "2026-12-15", "draft", None), (1, "2026-12-16", "signed", "alice")]
    assert got[1]["text"].startswith("Frequent") and got[1]["integrity"] == "ok" and "signed_by_me" not in got[1]

    # The PDF has them too, each with its own signature line.
    rep = f"/api/studies/{sid}/interpretation"
    assert client.put(rep, headers=h, json={"sections": {"impression": "Abnormal."}, "base_rev": None}).status_code == 200
    text = _pdf_text(client.get(rep + "/pdf").content)
    assert "Daily reports" in text and "Quiet night. No zebrafish events." in text and "Frequent left temporal sharp waves." in text
    assert "Day 1  |  2026-12-15  |  30 s  |  not signed" in text and "Day 2  |  2026-12-16  |  30 s  |  signed by alice on" in text

    # Search finds a daily note, and says which day; the comments-only scope does not.
    r = find("zebrafish")
    assert r["total"] == 1 and r["items"][0]["count"] == 1
    hit = r["items"][0]["hits"][0]
    assert hit["kind"] == "daily" and hit["day"] == 0 and hit["start"] == 0 and hit["status"] == "draft" and "zebrafish" in hit["text"]
    assert find("temporal sharp")["items"][0]["hits"][0] == {
        "kind": "daily", "day": 1, "start": 30.0, "status": "signed", "by": "alice", "text": "Frequent left temporal sharp waves."}
    assert find("zebrafish", scope=["comments"])["total"] == 0
    # Not across locations.
    he = {"X-CSRF-Token": dev_login(client, "eve", groups=("ov-user", "eeg-emu"))}
    assert client.post("/api/search", headers=he, json={"q": "zebrafish"}).json()["total"] == 0
    # And the words searched for are not in the audit log.
    with dbmod.session_factory()() as db:
        assert "zebrafish" not in json.dumps([e.detail for e in db.scalars(select(AuditEvent))])
