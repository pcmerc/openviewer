"""Priority and due times: routine, urgent or STAT, with an optional due time."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app import db as dbmod
from app.models import AuditEvent

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)
from .test_workflow import make_study


def _iso(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def test_priority_due_and_overdue(client, study_root):
    base = study_root / "icu"
    make_study(base, "zulu")
    make_study(base, "yankee")
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    scan(client)
    items = {s["patient_name"].split(",")[0]: s for s in client.get("/api/studies").json()["items"]}
    assert items["Zulu"]["priority"] == {"level": "routine", "due_at": None, "overdue": False, "by": None, "at": None}
    alpha, zulu, yankee = items["Alpha"]["id"], items["Zulu"]["id"], items["Yankee"]["id"]

    # Urgent and due in two hours; STAT and already an hour late; routine with a due time tomorrow.
    r = client.put(f"/api/studies/{zulu}/priority", headers=h, json={"level": "urgent", "due_at": _iso(2)})
    assert r.status_code == 200, r.text
    assert r.json()["priority"]["level"] == "urgent" and r.json()["priority"]["overdue"] is False and r.json()["priority"]["by"] == "alice"
    r = client.put(f"/api/studies/{yankee}/priority", headers=h, json={"level": "stat", "due_at": _iso(-1)})
    assert r.json()["priority"]["overdue"] is True
    assert client.put(f"/api/studies/{alpha}/priority", headers=h, json={"level": "routine", "due_at": _iso(24)}).status_code == 200

    lst = lambda **kw: client.get("/api/studies", params=kw).json()  # noqa: E731
    names = lambda **kw: [s["patient_name"].split(",")[0] for s in lst(**kw)["items"]]  # noqa: E731
    c = lst()["counts"]
    assert (c["stat"], c["expedited"], c["overdue"]) == (1, 2, 1)
    assert names()[0] == "Yankee"  # a STAT study leads the default order
    assert names(sort="priority") == ["Yankee", "Zulu", "Alpha"]
    assert names(priority="overdue") == ["Yankee"] and names(priority="stat") == ["Yankee"]
    assert sorted(names(priority="expedited")) == ["Yankee", "Zulu"] and names(priority="urgent") == ["Zulu"]
    assert client.get("/api/dashboard").json()["counts"]["overdue"] == 1
    assert client.get("/api/dashboard").json()["counts"]["stat"] == 1

    # Once it is reviewed it is no longer overdue, and no longer counted or pinned.
    assert client.put(f"/api/studies/{yankee}/review", headers=h, json={"state": "reviewed"}).status_code == 200
    c = lst()["counts"]
    assert (c["stat"], c["expedited"], c["overdue"]) == (0, 1, 0)
    assert names(sort="priority") == ["Zulu", "Alpha", "Yankee"] and names(priority="overdue") == []
    done = next(s for s in lst()["items"] if s["id"] == yankee)
    assert done["priority"]["level"] == "stat" and done["priority"]["overdue"] is False

    # Back to routine with no due time.
    r = client.put(f"/api/studies/{zulu}/priority", headers=h, json={"level": "routine", "due_at": None})
    assert r.json()["priority"]["level"] == "routine" and r.json()["priority"]["due_at"] is None

    with dbmod.session_factory()() as s:
        ev = list(s.scalars(select(AuditEvent).where(AuditEvent.action == "study.priority", AuditEvent.study_id == zulu).order_by(AuditEvent.id)))
    assert [e.detail["after"]["level"] for e in ev] == ["urgent", "routine"]
    assert ev[1].detail["before"]["level"] == "urgent" and ev[1].detail["before"]["due_at"]


def test_priority_rules(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    url = f"/api/studies/{sid}/priority"
    assert client.put(url, headers=h, json={"level": "asap"}).status_code == 422
    assert client.put(url, headers=h, json={"level": "stat", "due_at": _iso(24 * 400)}).status_code == 422
    assert client.put(url, headers=h, json={"level": "stat", "due_at": "soon"}).status_code == 422
    assert client.put(url, json={"level": "stat"}).status_code == 403  # no CSRF token
    # A study in a location the reader cannot see does not exist for them.
    dev_login(client, "eve", groups=("ov-user", "eeg-emu"))
    he = {"X-CSRF-Token": client.get("/api/me").json()["csrf_token"]}
    assert client.put(url, headers=he, json={"level": "stat"}).status_code == 404
    # Someone without a reader role cannot set it.
    hd = {"X-CSRF-Token": dev_login(client, "dev", groups=("ov-dev",))}
    assert client.put(url, headers=hd, json={"level": "stat"}).status_code == 403


def test_stat_notifies_the_assigned_reader(client):
    hb = {"X-CSRF-Token": dev_login(client, "bob")}
    bob = client.get("/api/me").json()["sub"]
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = client.get("/api/studies").json()["items"][0]["id"]
    assert client.put(f"/api/studies/{sid}/assign", headers=h, json={"reader": bob}).status_code == 200
    assert client.put(f"/api/studies/{sid}/priority", headers=h, json={"level": "stat"}).status_code == 200
    # Setting it again (a new due time) does not notify twice.
    assert client.put(f"/api/studies/{sid}/priority", headers=h, json={"level": "stat", "due_at": _iso(1)}).status_code == 200
    dev_login(client, "bob")
    kinds = [n["kind"] for n in client.get("/api/notifications").json()["items"]]
    assert kinds.count("stat") == 1 and "assigned" in kinds
