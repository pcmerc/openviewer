"""The study list and overview as database queries: same answers as working them out study by study."""

import random
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, select, update

from .test_api import client, dev_login  # noqa: F401  (fixture)

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def session():
    from app import db as dbmod

    return dbmod.session_factory()()


def fill(n=160, seed=7):
    """Studies in every state, in two locations. Returns plain copies of them."""
    from app.models import InterpretationReport, Study

    rnd = random.Random(seed)
    rows = []
    with session() as db:
        db.query(Study).delete()
        for i in range(n):
            s = Study(
                location_id=rnd.choice(["icu", "icu", "emu"]), status=rnd.choice(["ok"] * 8 + ["error", "missing"]),
                rel_path=rnd.choice(["", "inprogress/", "Complete/2026/", "in-progress/x/done/", "other/"]) + f"s{i}.lay",
                patient_name=rnd.choice(["", f"name {i:03}", f"Name {i:03}"]), patient_id=rnd.choice(["", "M1", "M2", f"U{i}"]),
                test_date=rnd.choice(["", "not a date", "12/01/2026", "11/30/2026", "2026-10-05"]),
                test_time=rnd.choice(["", "bad", "09:15:00", "23:59:59", "9.5.1"]), duration_seconds=float(i % 13),
                review_state=rnd.choice(["new", "new", "in_review", "reviewed"]),
                assigned_sub=rnd.choice(["", "", "dev:alice", "dev:bob"]), priority=rnd.choice(["", "", "urgent", "stat"]),
                due_at=rnd.choice([None, NOW - timedelta(hours=rnd.randint(1, 90)), NOW + timedelta(hours=rnd.randint(1, 90))]),
                report_state=rnd.choice(["", "", "draft", "submitted", "signed"]),
                first_seen=NOW - timedelta(minutes=rnd.randint(1, 90_000)), updated_at=NOW - timedelta(seconds=i * 7),
            )
            s.assigned_name = s.assigned_sub.removeprefix("dev:").title()
            db.add(s)
            db.flush()
            if s.report_state == "signed":
                db.add(InterpretationReport(study_id=s.id, status="signed", signed_by_sub="dev:bob", signed_by_name="Bob",
                                            signed_at=NOW - timedelta(days=rnd.randint(0, 45), minutes=1)))
            rows.append(s)
        db.commit()
        db.expunge_all()
    return rows


def expected(rows, me, *, q="", location="", stage="", review="", sort="recent", priority="", assigned="", report="", patient="", missing=False):
    """The rules, one study at a time."""
    from app.api.studies import _recorded_key
    from app.catalog import study_stage

    to_read = lambda s: s.status == "ok" and s.review_state != "reviewed"  # noqa: E731
    overdue = lambda s: to_read(s) and s.due_at is not None and s.due_at < NOW  # noqa: E731
    far = datetime.max.replace(tzinfo=timezone.utc)
    rows = [s for s in rows if (missing or s.status != "missing") and (not location or s.location_id == location)
            and (not patient or s.patient_id == patient)
            and (not q or any(q.lower() in v.lower() for v in (s.patient_name, s.patient_id, s.test_date)))]
    rows = [s for s in rows if
            (not priority or (overdue(s) if priority == "overdue" else to_read(s) and s.priority in (("stat", "urgent") if priority == "expedited" else (priority,))))
            and (not assigned or s.assigned_sub == (me if assigned == "me" else ""))
            and (not report or (s.report_state or "none") == report)
            and (not stage or study_stage(s.rel_path) == stage)
            and (not review or (to_read(s) if review == "needs_review" else s.review_state == review))]
    rows.sort(key=lambda s: s.updated_at, reverse=True)
    key, rev = {
        "recorded_desc": (_recorded_key, True), "recorded_asc": (_recorded_key, False),
        "name": (lambda s: (s.patient_name or "\uffff").lower(), False), "duration": (lambda s: s.duration_seconds, True),
        "priority": (lambda s: (not to_read(s), {"stat": 0, "urgent": 1}.get(s.priority, 2) if to_read(s) else 2, s.due_at or far if to_read(s) else far), False),
    }.get(sort, (lambda s: not (to_read(s) and s.priority == "stat"), False))
    return [s.id for s in sorted(rows, key=key, reverse=rev)]


def test_list_matches_the_rules(client):
    dev_login(client, "alice", ["ov-user", "eeg-icu", "eeg-emu"])
    me = client.get("/api/me").json()["sub"]
    rows = fill()
    with session() as db:  # the signed-in person's own queue
        from app.models import Study
        db.execute(update(Study).where(Study.assigned_sub == "dev:alice").values(assigned_sub=me))
        db.commit()
    for s in rows:
        s.assigned_sub = me if s.assigned_sub == "dev:alice" else s.assigned_sub

    cases = [{"sort": v} for v in ("recent", "recorded_desc", "recorded_asc", "name", "duration", "priority")]
    cases += [{"review": v} for v in ("new", "in_review", "reviewed", "needs_review")]
    cases += [{"priority": v} for v in ("stat", "urgent", "expedited", "overdue")]
    cases += [{"assigned": v} for v in ("me", "unassigned")] + [{"stage": v} for v in ("in_progress", "complete")]
    cases += [{"report": v} for v in ("none", "draft", "submitted", "signed")]
    cases += [{"q": "NAME 01"}, {"q": "2026"}, {"q": "100%_"}, {"patient": "M1"}, {"location": "emu"}, {"missing": True}]
    rnd = random.Random(3)
    cases += [{**rnd.choice(cases[:6]), **rnd.choice(cases[6:10]), **rnd.choice(cases[10:14]), **rnd.choice(cases[14:22])} for _ in range(25)]
    for case in cases:
        want = expected(rows, me, **({**case, "q": case["q"].replace("%", "").replace("_", "")} if "q" in case else case))
        params = {("include_missing" if k == "missing" else k): v for k, v in case.items()}
        r = client.get("/api/studies", params={**params, "limit": 1000}).json()
        assert [i["id"] for i in r["items"]] == want and r["total"] == len(want), case
    # Pages join up into the whole list.
    whole = expected(rows, me)
    got = [i["id"] for off in range(0, 200, 30) for i in client.get("/api/studies", params={"limit": 30, "offset": off}).json()["items"]]
    assert got == whole

    r = client.get("/api/studies", params={"review": "reviewed", "limit": 1}).json()
    n = lambda **kw: len(expected(rows, me, **kw))  # noqa: E731
    assert r["counts"] == {
        "in_progress": n(stage="in_progress"), "complete": n(stage="complete"), "needs_review": n(review="needs_review"),
        "in_review": n(review="in_review"), "reviewed": n(review="reviewed"), "mine": n(assigned="me", review="needs_review"),
        "unassigned": n(assigned="unassigned", review="needs_review"), "report_draft": n(report="draft"),
        "report_submitted": n(report="submitted"), "expedited": n(priority="expedited"), "stat": n(priority="stat"), "overdue": n(priority="overdue"),
    }
    for i in client.get("/api/studies", params={"limit": 1000}).json()["items"]:
        assert i["patient_studies"] == (n(patient=i["patient_id"]) if i["patient_id"] else 1)

    # The overview, over the same studies.
    ok = [s for s in rows if s.status == "ok"]
    waiting = [s for s in ok if s.review_state != "reviewed"]
    d = client.get("/api/dashboard").json()
    assert d["counts"]["my_queue"] == r["counts"]["mine"] and d["counts"]["unassigned"] == r["counts"]["unassigned"]
    assert d["counts"]["stat"] == r["counts"]["stat"] and d["counts"]["overdue"] == r["counts"]["overdue"]
    assert d["counts"]["awaiting_signature"] == sum(s.report_state == "draft" for s in ok)
    assert d["counts"]["my_drafts"] == sum(s.report_state == "draft" and s.assigned_sub == me for s in ok)
    assert d["oldest_waiting"]["id"] in {s.id for s in waiting if s.first_seen == min(w.first_seen for w in waiting)}
    team = {w["id"]: (w["name"], w["open"]) for w in d["workload"]}
    assert team[me] == ("Alice", sum(s.assigned_sub == me for s in waiting))
    assert team["dev:bob"] == ("Bob", sum(s.assigned_sub == "dev:bob" for s in waiting))


def test_list_respects_access(client):
    """Counts, totals and the extra study never reach outside the reader's locations."""
    rows = fill()
    dev_login(client, "eve", ["ov-user", "eeg-emu"])
    mine = [s for s in rows if s.location_id == "emu" and s.status != "missing"]
    r = client.get("/api/studies", params={"limit": 1}).json()
    assert r["total"] == len(mine) and {i["location"]["id"] for i in r["items"]} == {"emu"}
    assert r["counts"]["reviewed"] == sum(s.review_state == "reviewed" for s in mine)
    shared = next((s for s in mine if s.patient_id == "M1"))
    got = client.get("/api/studies", params={"limit": 1, "also": shared.id}).json()
    row = got["also"] or got["items"][0]
    assert row["id"] == shared.id and row["patient_studies"] == sum(s.patient_id == "M1" for s in mine)
    hidden = next(s for s in rows if s.location_id == "icu")
    assert client.get("/api/studies", params={"also": hidden.id}).json()["also"] is None
    # One already on the page is not repeated.
    assert client.get("/api/studies", params={"also": r["items"][0]["id"]}).json()["also"] is None


def test_only_one_page_is_loaded(client):
    """However many studies there are, the list reads one page of them."""
    from app.models import Study

    dev_login(client, "alice", ["ov-user", "eeg-icu", "eeg-emu"])
    fill()
    loaded = []
    listen = lambda target, _: loaded.append(target.id)  # noqa: E731
    event.listen(Study, "load", listen)
    try:
        assert len(client.get("/api/studies", params={"limit": 10}).json()["items"]) == 10
        client.get("/api/dashboard")
    finally:
        event.remove(Study, "load", listen)
    assert len(loaded) == 10


@pytest.mark.parametrize("text,time,want", [
    ("12/15/2026", "09:08:07", datetime(2026, 12, 15, 9, 8, 7)), ("12/15/2026", "", datetime(2026, 12, 15)),
    ("12/15/2026", "inf:0", datetime(2026, 12, 15)), ("", "09:00:00", None), ("soon", "", None), (None, None, None),
])
def test_recorded_time(text, time, want):
    from app.catalog import recorded_time

    assert recorded_time(text, time) == (want.replace(tzinfo=timezone.utc) if want else None)


def test_columns_follow_changes_and_are_backfilled(client, study_root):
    from app import catalog
    from app.models import Study

    with session() as db:
        s = db.scalars(select(Study)).first()
        s.rel_path, s.test_date, s.test_time = "complete/x.lay", "12/02/2026", "10:00:00"
        db.commit()
        db.refresh(s)
        assert s.stage == "complete" and s.recorded_at.replace(tzinfo=None) == datetime(2026, 12, 2, 10)
        s.rel_path = "x.lay"
        db.commit()
        db.refresh(s)
        assert s.stage == ""
        # As left by the version before.
        db.execute(update(Study).values(stage=None, recorded_at=None))
        db.commit()
        total = db.query(Study).count()
        assert catalog.backfill(db, batch=1) == total and catalog.backfill(db) == 0
        db.refresh(s)
        assert s.stage == "" and s.recorded_at is not None
