"""Review coverage: the stretches of a recording each reader has had on screen."""

import json

from sqlalchemy import select

from app import coverage
from app import db as dbmod
from app.models import AuditEvent

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def test_merge():
    assert coverage.merge([[10, 20], [0, 10], [19.8, 30], [40, 50]], 100) == [[0, 30], [40, 50]]
    assert coverage.merge([[30.3, 40], [0, 30]], 100) == [[0, 40]]  # a gap under half a second is one stretch
    assert coverage.merge([[-5, 5], [95, 500], [7, 7]], 100) == [[0, 5], [95, 100]]  # clipped to the recording
    assert coverage.seconds([[0, 30], [40, 50]]) == 40 and coverage.fraction([[0, 30], [40, 50]], 100) == 0.4
    assert coverage.fraction([], 0) == 0.0
    # Thousands of slivers are folded together rather than stored one by one.
    many = coverage.merge([[i * 2, i * 2 + 1] for i in range(5000)], 10000)
    assert len(many) <= coverage.MAX_SPANS and many[0][0] == 0 and many[-1][1] == 9999


def test_coverage_is_kept_per_reader(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = first_study(client)["id"]
    dur = client.get(f"/api/studies/{sid}").json()["duration_seconds"]
    url = f"/api/studies/{sid}/coverage"
    got = client.get(url).json()
    assert got["mine"] == {"spans": [], "seconds": 0, "fraction": 0.0} and got["readers"] == []

    r = client.post(url, headers=h, json={"spans": [[0, 10], [10, 20]]})
    assert r.status_code == 200, r.text
    assert r.json()["mine"]["spans"] == [[0, 20]] and r.json()["mine"]["seconds"] == 20
    r = client.post(url, headers=h, json={"spans": [[30, 40], [dur - 5, dur + 60]]})
    assert r.json()["mine"]["spans"] == [[0, 20], [30, 40], [round(dur - 5, 2), round(dur, 2)]]
    assert r.json()["mine"]["fraction"] == round(35 / dur, 4)

    # Another reader has their own; each sees the other's share and what anyone has read.
    hb = {"X-CSRF-Token": dev_login(client, "bob")}
    assert client.get(url).json()["mine"]["spans"] == []
    r = client.post(url, headers=hb, json={"spans": [[15, 32]]}).json()
    assert r["mine"]["spans"] == [[15, 32]]
    assert r["everyone"]["spans"][0] == [0, 40]
    assert [(x["name"], x["me"]) for x in r["readers"]] == [("alice", False), ("bob", True)]

    # Starting over removes only the caller's own, and is audited.
    r = client.delete(url, headers=hb).json()
    assert r["mine"]["spans"] == [] and [x["name"] for x in r["readers"]] == ["alice"]
    with dbmod.session_factory()() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "coverage.reset")).one()
    assert ev.detail == {"seconds": 17.0} and ev.study_id == sid


def test_coverage_rules(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/coverage"
    for spans in ([], [[5, 1]], [[0, "x"]], [[0, 1, 2]], [[0, 1]] * 501, [[0, float("inf")]]):
        body = json.dumps({"spans": spans}).replace("Infinity", "1e999")
        assert client.post(url, headers={**h, "Content-Type": "application/json"}, content=body).status_code == 422, spans
    # An infinite number is refused like any other bad value, and what was sent is not echoed back.
    r = client.post(url, headers={**h, "Content-Type": "application/json"}, content='{"spans": [[0, 1e999]]}')
    assert r.status_code == 422 and all(set(e) == {"loc", "msg", "type"} for e in r.json()["detail"])
    # The same call with a good body is accepted, so the refusals above are about the spans.
    assert client.post(url, headers={**h, "Content-Type": "application/json"}, content=json.dumps({"spans": [[0, 1]]})).status_code == 200
    assert client.delete(url, headers=h).status_code == 200
    assert client.post(url, json={"spans": [[0, 1]]}).status_code == 403  # no CSRF token
    assert client.get(url).json()["mine"]["spans"] == []
    # No access to the location: the study does not exist for this reader.
    he = {"X-CSRF-Token": dev_login(client, "eve", groups=("ov-user", "eeg-emu"))}
    assert client.get(url).status_code == 404
    assert client.post(url, headers=he, json={"spans": [[0, 1]]}).status_code == 404
    assert client.delete(url, headers=he).status_code == 404
