"""In-app notifications: assigned, @mentioned, report signed; access and read state."""

from fastapi.testclient import TestClient

from .test_api import client, dev_login  # noqa: F401  (fixture)

BOTH = ["ov-user", "eeg-icu", "eeg-emu"]


def _ids():
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as s:
        return {st.location_id: st.id for st in s.query(Study).all()}


def _other(client, user, groups):
    c = TestClient(client.app, base_url="https://testserver")
    return c, {"X-CSRF-Token": dev_login(c, user, groups)}


def test_mentioned_names():
    from app.models import KnownUser
    from app.notify import mentioned

    users = [KnownUser(sub="a", name="Ann"), KnownUser(sub="b", name="Ann Lee"), KnownUser(sub="c", name="dr.kim")]
    assert mentioned("@ann lee please look", users) == {"b"}
    assert mentioned("ask @Ann, then @dr.kim.", users) == {"a", "c"}
    assert mentioned("mail ann@ann.org or @annette", users) == set()


def test_assignment_and_mentions(client):
    ids = _ids()
    bob, hb = _other(client, "bob", BOTH)
    carol, hc = _other(client, "carol", ["ov-user", "eeg-emu"])  # can't see the ICU
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}

    # Assigning tells the reader; assigning yourself tells nobody.
    assert client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": "dev:bob"}, headers=h).status_code == 200
    assert client.put(f"/api/studies/{ids['emu']}/assign", json={"reader": "dev:alice"}, headers=h).status_code == 200
    assert client.get("/api/notifications/unread").json()["unread"] == 0
    r = bob.get("/api/notifications").json()
    assert r["unread"] == 1
    n = r["items"][0]
    assert n["kind"] == "assigned" and n["actor"] == "alice" and n["study"]["id"] == ids["icu"] and not n["read"]
    # Assigning again while unread refreshes the notice instead of adding one.
    client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": None}, headers=h)
    client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": "dev:bob"}, headers=h)
    assert bob.get("/api/notifications/unread").json()["unread"] == 1
    # Bulk assignment notifies too.
    assert client.post("/api/studies/bulk-assign", json={"studies": [ids["emu"]], "reader": "dev:carol"}, headers=h).status_code == 200
    assert [i["kind"] for i in carol.get("/api/notifications").json()["items"]] == ["assigned"]

    # @mentions: only readers who can see the study; not yourself.
    url = f"/api/studies/{ids['icu']}/annotations"
    r = client.post(url, json={"onset": 12.5, "text": "@bob @carol @alice look here"}, headers=h)
    assert r.status_code == 201
    ann = r.json()["annotation"]
    items = bob.get("/api/notifications").json()["items"]
    m = next(i for i in items if i["kind"] == "mention")
    assert m["onset"] == 12.5 and m["study"]["id"] == ids["icu"]
    assert all(i["kind"] != "mention" for i in carol.get("/api/notifications").json()["items"])
    assert client.get("/api/notifications/unread").json()["unread"] == 0
    # Editing tells only people newly named.
    bob.post("/api/notifications/read", json={"ids": None}, headers=hb)
    r = client.patch(f"/api/annotations/{ann['id']}", json={"text": "@bob still, plus @bob", "expected_updated_at": ann["updated_at"]}, headers=h)
    assert r.status_code == 200, r.text
    assert bob.get("/api/notifications/unread").json()["unread"] == 0

    # Mark read: one, then all. Someone else's ids are ignored.
    client.put(f"/api/studies/{ids['emu']}/assign", json={"reader": "dev:bob"}, headers=h)
    items = bob.get("/api/notifications").json()["items"]
    unread = [i["id"] for i in items if not i["read"]]
    assert len(unread) == 1
    assert carol.post("/api/notifications/read", json={"ids": unread}, headers=hc).status_code == 200
    assert bob.get("/api/notifications/unread").json()["unread"] == 1
    assert bob.post("/api/notifications/read", json={"ids": unread}, headers=hb).json()["unread"] == 0
    # Writing needs the CSRF token.
    assert bob.post("/api/notifications/read", json={"ids": None}).status_code == 403


def test_signed_report_notifies_contributors(client):
    ids = _ids()
    bob, hb = _other(client, "bob", BOTH)
    dave, _ = _other(client, "dave", BOTH)
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": "dev:dave"}, headers=h)
    dave.post("/api/notifications/read", json={"ids": None}, headers={"X-CSRF-Token": dev_login(dave, "dave", BOTH)})
    url = f"/api/studies/{ids['icu']}/interpretation"
    assert bob.put(url, json={"sections": {"impression": "Normal EEG."}, "base_rev": None}, headers=hb).status_code == 200
    rep = client.get(url).json()["report"]
    assert client.post(url + "/sign", json={"rev": rep["rev"]}, headers=h).status_code == 200
    # bob wrote it, dave is assigned; alice signed it herself.
    assert [i["kind"] for i in bob.get("/api/notifications").json()["items"]] == ["signed"]
    assert [i["kind"] for i in dave.get("/api/notifications").json()["items"] if not i["read"]] == ["signed"]
    assert client.get("/api/notifications/unread").json()["unread"] == 0


def test_no_notices_after_access_removed(client):
    ids = _ids()
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    bob, _ = _other(client, "bob", BOTH)
    client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": "dev:bob"}, headers=h)
    assert bob.get("/api/notifications/unread").json()["unread"] == 1
    # bob signs in again without the ICU group: the notice is hidden, not shown.
    bob2, _ = _other(client, "bob", ["ov-user", "eeg-emu"])
    assert bob2.get("/api/notifications").json() == {"items": [], "unread": 0}
    # People without a reader role get an empty list too.
    dev, _ = _other(client, "devon", ["ov-dev", "eeg-icu"])
    assert dev.get("/api/notifications").json()["items"] == []
