"""Seizure burden: combining what readers marked, and the per-study endpoint."""

from app import burden

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def test_merge_and_summary():
    assert burden.is_seizure_category("Seizure") and burden.is_seizure_category("Electrographic seizures")
    assert burden.is_seizure_category("Status epilepticus")
    assert not burden.is_seizure_category("Possible seizure") and not burden.is_seizure_category("Seizure?")
    assert not burden.is_seizure_category("Spike") and not burden.is_seizure_category("")

    # Overlaps count once; marks are clipped to the recording; empty ones are dropped.
    m = burden.merge([(100, 160), (150, 200), (-5, 10), (500, 500), (3590, 4000)], 3600)
    assert m == [(0, 10), (100, 200), (3590, 3600)]
    s = burden.summarize([(100, 160), (150, 200), (-5, 10), (3590, 4000)], 3600)
    assert s["events"] == 3 and s["seconds"] == 120 and s["percent"] == 3.33
    assert s["bin_seconds"] == 60 and len(s["burden"]) == 60
    assert s["burden"][0] == round(100 * 10 / 60, 1) and s["burden"][2] == 100.0 and s["burden"][5] == 0.0
    assert s["worst_hour_seconds"] == 120

    # Six hours: 5-minute bins, and the worst hour is the one with the cluster.
    marks = [(600, 900), (7200, 7500), (7800, 8700), (9000, 9300)]
    s = burden.summarize(marks, 6 * 3600)
    assert s["bin_seconds"] == 300 and len(s["burden"]) == 72
    assert s["worst_hour_seconds"] == 1500  # 7200-10800 holds 300 + 900 + 300
    assert burden.summarize([], 600) == {
        "intervals": [], "events": 0, "seconds": 0, "percent": 0.0, "worst_hour_seconds": 0.0,
        "bin_seconds": 60, "burden": [0.0] * 10,
    }
    assert burden.summarize([(1, 2)], 0)["burden"] == []


def test_burden_endpoint(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/seizure-burden"
    got = client.get(url).json()
    assert got["events"] == 0 and got["sources"] == {"log": 0, "comments": 0, "candidates": 0}

    def add(onset, duration, category):
        r = client.post(f"/api/studies/{sid}/annotations",
                        json={"onset": onset, "duration": duration, "category": category, "text": ""}, headers=h)
        assert r.status_code == 201, r.text
        return r.json()["annotation"]

    add(120, 45, "Seizure")
    add(20, 10, "Possible seizure")  # a suspicion, not counted
    add(60, 0, "Seizure")  # no length, nothing to add up
    gone = add(10, 5, "Seizure")
    assert client.delete(f"/api/annotations/{gone['id']}", headers=h).status_code in (200, 204)
    # The seizure log overlaps the comment and adds a second event.
    structured = {"seizures": [{"start": 130, "end": 170, "kind": "ESz"}, {"start": 30, "end": 40, "kind": "ESz"},
                               {"start": 90, "end": None, "kind": "ESz"}]}
    r = client.put(f"/api/studies/{sid}/interpretation",
                   json={"sections": {"impression": "x"}, "structured": structured, "base_rev": None}, headers=h)
    assert r.status_code == 200, r.text
    got = client.get(url).json()
    assert got["intervals"] == [[30, 40], [120, 170]] and got["events"] == 2 and got["seconds"] == 60
    assert got["sources"] == {"log": 2, "comments": 1, "candidates": 0}
    assert got["percent"] == round(100 * 60 / 180, 2) and got["worst_hour_seconds"] == 60
    assert got["bin_seconds"] == 60 and got["burden"] == [round(100 * 10 / 60, 1), 0.0, round(100 * 50 / 60, 1)]

    # Someone without access to the location gets nothing.
    dev_login(client, "olga", ("ov-user", "eeg-emu"))
    assert client.get(url).status_code == 404
