"""Study list workflow: stage from folders, shared review state, filters and sorting."""

import subprocess
import sys

from app.api.studies import study_stage

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)


def make_study(folder, name, test_date=None):
    subprocess.run([sys.executable, "tools/make_sample_study.py", str(folder), "--name", name, "--minutes", "1"],
                   check=True, capture_output=True)
    if test_date:
        lay = folder / f"{name}.lay"
        lay.write_bytes(lay.read_bytes().replace(b"TestDate=12/15/2026", f"TestDate={test_date}".encode()))


def test_stage_from_folders():
    assert study_stage("client1/inprogress/a.lay") == "in_progress"
    assert study_stage("client1/Complete/2026/a.lay") == "complete"
    assert study_stage("In-Progress/x/complete/a.lay") == "complete"  # nearest folder wins
    assert study_stage("client1\\completed\\a.lay") == "complete"
    assert study_stage("complete.lay") is None and study_stage("a/b.lay") is None


def test_filters_counts_and_sorting(client, study_root):
    base = study_root / "icu" / "client1"
    make_study(base / "inprogress", "zulu", "01/02/2026")
    make_study(base / "complete", "yankee", "11/30/2025")
    make_study(base / "complete", "xray", "06/15/2026")
    dev_login(client)
    scan(client)

    r = client.get("/api/studies").json()
    assert r["counts"]["in_progress"] == 1 and r["counts"]["complete"] == 2
    assert r["counts"]["needs_review"] == r["total"] == 4  # alpha (no stage folder) included
    stages = {s["patient_name"]: s["stage"] for s in r["items"]}
    assert stages["Zulu, Test"] == "in_progress" and stages["Yankee, Test"] == "complete" and stages["Alpha, Test"] is None

    names = lambda **kw: [s["patient_name"].split(",")[0] for s in client.get("/api/studies", params=kw).json()["items"]]  # noqa: E731
    assert names(stage="complete", sort="name") == ["Xray", "Yankee"]
    assert names(sort="recorded_desc")[:3] == ["Alpha", "Xray", "Zulu"]  # alpha keeps the sample's 12/15/2026
    assert names(sort="recorded_asc")[0] == "Yankee"
    assert client.get("/api/studies", params={"sort": "nope"}).status_code == 422

    # Filtering by location still lists every location the user can open (for the chips).
    r = client.get("/api/studies", params={"location": "icu"}).json()
    assert {l["id"] for l in r["locations"]} == {"icu"}
    dev_login(client, "c", ["ov-user", "eeg-icu", "eeg-emu"])
    r = client.get("/api/studies", params={"location": "icu"}).json()
    assert {l["id"] for l in r["locations"]} == {"icu", "emu"} and all(s["location"]["id"] == "icu" for s in r["items"])


def test_review_state(client):
    csrf = dev_login(client, "alice")
    st = client.get("/api/studies").json()["items"][0]
    assert st["review"] == {"state": "new", "by": None, "at": None}
    url = f"/api/studies/{st['id']}/review"
    h = {"X-CSRF-Token": csrf}

    r = client.put(url, json={"state": "in_review"}, headers=h)
    assert r.status_code == 200 and r.json()["review"]["state"] == "in_review" and r.json()["review"]["by"] == "alice"
    csrf_b = dev_login(client, "bob")
    r = client.put(url, json={"state": "reviewed"}, headers={"X-CSRF-Token": csrf_b})
    assert r.json()["review"]["by"] == "bob" and r.json()["review"]["at"]
    ids = lambda **kw: {s["id"] for s in client.get("/api/studies", params=kw).json()["items"]}  # noqa: E731
    assert st["id"] in ids(review="reviewed") and st["id"] not in ids(review="needs_review")
    assert client.get("/api/studies").json()["counts"]["reviewed"] == 1

    r = client.put(url, json={"state": "new"}, headers={"X-CSRF-Token": csrf_b})
    assert r.json()["review"] == {"state": "new", "by": None, "at": None}
    assert client.put(url, json={"state": "done"}, headers={"X-CSRF-Token": csrf_b}).status_code == 422

    csrf_d = dev_login(client, "dev", ["ov-dev", "eeg-icu"])
    assert client.put(url, json={"state": "reviewed"}, headers={"X-CSRF-Token": csrf_d}).status_code == 403
    csrf_x = dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.put(url, json={"state": "reviewed"}, headers={"X-CSRF-Token": csrf_x}).status_code == 404

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    events = client.get("/api/admin/audit", params={"action": "study.review"}).json()["items"]
    assert [e["detail"]["after"] for e in events] == ["new", "reviewed", "in_review"]


def test_assignment_and_queue(client):
    # Readers become known when they sign in; only those who can see the location are offered.
    dev_login(client, "bob")
    dev_login(client, "eve", ["ov-user", "eeg-emu"])  # cannot see icu
    dev_login(client, "dev", ["ov-dev", "eeg-icu"])  # not a reader
    csrf = dev_login(client, "alice")
    h = {"X-CSRF-Token": csrf}
    st = next(s for s in client.get("/api/studies").json()["items"] if s["location"]["id"] == "icu")
    assert st["assigned"] is None
    readers = client.get(f"/api/studies/{st['id']}/readers").json()["items"]
    assert [r["name"] for r in readers] == ["alice", "bob"] and [r["me"] for r in readers] == [True, False]
    bob = readers[1]["id"]
    eve = client.get("/api/me").json()["sub"].replace("alice", "eve")

    url = f"/api/studies/{st['id']}/assign"
    assert client.put(url, json={"reader": eve}, headers=h).status_code == 422
    assert client.put(url, json={"reader": "nobody"}, headers=h).status_code == 422
    r = client.put(url, json={"reader": bob}, headers=h).json()
    assert r["assigned"]["name"] == "bob" and r["assigned"]["by"] == "alice" and r["assigned"]["at"]

    assert client.get("/api/studies", params={"assigned": "me"}).json()["total"] == 0
    assert client.get("/api/studies").json()["counts"]["mine"] == 0
    dev_login(client, "bob")
    r = client.get("/api/studies", params={"assigned": "me"}).json()
    assert [s["id"] for s in r["items"]] == [st["id"]] and r["counts"]["mine"] == 1
    assert st["id"] not in {s["id"] for s in client.get("/api/studies", params={"assigned": "unassigned"}).json()["items"]}

    # Unassign; non-readers and people without access cannot assign.
    csrf_b = client.get("/api/me").json()["csrf_token"]
    assert client.put(url, json={"reader": None}, headers={"X-CSRF-Token": csrf_b}).json()["assigned"] is None
    csrf_d = dev_login(client, "dev", ["ov-dev", "eeg-icu"])
    assert client.put(url, json={"reader": bob}, headers={"X-CSRF-Token": csrf_d}).status_code == 403
    assert client.get(f"/api/studies/{st['id']}/readers").status_code == 403
    csrf_e = dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.put(url, json={"reader": bob}, headers={"X-CSRF-Token": csrf_e}).status_code == 404

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    events = client.get("/api/admin/audit", params={"action": "study.assign"}).json()["items"]
    assert [(e["detail"]["before"], e["detail"]["after"]) for e in events] == [("bob", None), (None, "bob")]
