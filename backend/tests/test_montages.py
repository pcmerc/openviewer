"""Custom montages and admin-managed comment categories."""

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

MONTAGE = {
    "name": "Temporal chain",
    "derivations": [{"plus": "fp1", "minus": "F7"}, {"plus": "T7", "minus": "avg"}, {"plus": "C3", "minus": None}],
    "include_other": True,
}


def _post(client, csrf, body, method="post", url="/api/montages"):
    return getattr(client, method)(url, json=body, headers={"X-CSRF-Token": csrf})


def test_custom_montage_lifecycle(client):
    csrf = dev_login(client, "alice")
    st = first_study(client)
    r = _post(client, csrf, MONTAGE)
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["id"].startswith("custom:") and m["editable"] and not m["shared"]
    # Names are normalized (T7 is the 10-10 name for T3) and the average is "AVG".
    assert m["derivations"] == [{"plus": "FP1", "minus": "F7"}, {"plus": "T3", "minus": "AVG"}, {"plus": "C3", "minus": None}]

    detail = client.get(f"/api/studies/{st['id']}").json()
    assert {"id": m["id"], "name": "Temporal chain", "custom": True, "shared": False, "editable": True} in detail["montages"]
    assert {"name": "FP1", "label": "Fp1", "eeg": True} in detail["electrodes"]

    data = client.get(f"/api/studies/{st['id']}/data", params={"montage": m["id"], "duration": 2}).json()
    assert data["labels"] == ["Fp1-F7", "T3-Avg", "C3", "ECG"]  # other channels appended

    m2 = {**MONTAGE, "name": "Renamed", "include_other": False}
    r = _post(client, csrf, m2, "put", f"/api/montages/{m['id']}")
    assert r.status_code == 200 and r.json()["name"] == "Renamed"
    data = client.get(f"/api/studies/{st['id']}/data", params={"montage": m["id"], "duration": 2}).json()
    assert data["labels"] == ["Fp1-F7", "T3-Avg", "C3"]

    # Private to its owner.
    csrf_b = dev_login(client, "bob")
    assert client.get("/api/montages").json()["items"] == []
    assert client.get(f"/api/studies/{st['id']}/data", params={"montage": m["id"]}).status_code == 422
    assert _post(client, csrf_b, m2, "put", f"/api/montages/{m['id']}").status_code == 404
    assert client.delete(f"/api/montages/{m['id']}", headers={"X-CSRF-Token": csrf_b}).status_code == 404

    csrf = dev_login(client, "alice")
    assert client.delete(f"/api/montages/{m['id']}", headers={"X-CSRF-Token": csrf}).status_code == 200
    assert client.get("/api/montages").json()["items"] == []


def test_shared_montages_are_admin_managed(client):
    csrf_u = dev_login(client, "alice")
    assert _post(client, csrf_u, {**MONTAGE, "shared": True}).status_code == 403

    csrf_a = dev_login(client, "root", ["ov-admin", "eeg-icu"])
    m = _post(client, csrf_a, {**MONTAGE, "shared": True}).json()
    assert m["shared"] and m["owner_name"] == "root"

    csrf_u = dev_login(client, "alice")
    [seen] = client.get("/api/montages").json()["items"]
    assert seen["id"] == m["id"] and not seen["editable"]
    assert _post(client, csrf_u, MONTAGE, "put", f"/api/montages/{m['id']}").status_code == 403
    assert client.delete(f"/api/montages/{m['id']}", headers={"X-CSRF-Token": csrf_u}).status_code == 403

    actions = {"montage.create"}
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    items = client.get("/api/admin/audit", params={"action": "montage.create"}).json()["items"]
    assert {i["action"] for i in items} == actions


def test_montage_validation_and_applicability(client):
    csrf = dev_login(client, "alice")
    bad = [
        {**MONTAGE, "derivations": [{"plus": "FP1", "minus": "F7"}, {"plus": "Fp1", "minus": "f7"}]},  # duplicate
        {**MONTAGE, "derivations": [{"plus": "C3", "minus": "C3"}]},  # self-reference
        {**MONTAGE, "derivations": [{"plus": "C3; DROP", "minus": None}]},  # not a channel name
        {**MONTAGE, "derivations": []},
        {**MONTAGE, "name": "   "},
    ]
    for body in bad:
        assert _post(client, csrf, body).status_code == 422, body
    # A montage whose electrodes the recording lacks is not offered for it.
    m = _post(client, csrf, {**MONTAGE, "name": "High density", "derivations": [{"plus": "FC5", "minus": "CP5"}]}).json()
    st = first_study(client)
    assert m["id"] not in {x["id"] for x in client.get(f"/api/studies/{st['id']}").json()["montages"]}


def test_builtin_montage_as_editor_starting_point(client):
    dev_login(client, "alice")
    st = first_study(client)
    r = client.get(f"/api/studies/{st['id']}/montages/double_banana").json()
    assert r["derivations"][0] == {"plus": "FP1", "minus": "F7"}
    assert all(d["plus"] != "ECG" for d in r["derivations"])
    assert client.get(f"/api/studies/{st['id']}/montages/nope").status_code == 404


def test_comment_categories_managed_by_admin(client):
    csrf_u = dev_login(client, "alice")
    st = first_study(client)
    assert client.get(f"/api/studies/{st['id']}").json()["categories"][:2] == ["Possible seizure", "Seizure"]
    url = f"/api/studies/{st['id']}/annotations"
    a = client.post(url, json={"onset": 1, "category": "Artifact"}, headers={"X-CSRF-Token": csrf_u}).json()["annotation"]
    assert client.put("/api/admin/categories", json={"items": ["X"]}, headers={"X-CSRF-Token": csrf_u}).status_code == 403

    csrf_a = dev_login(client, "root", ["ov-admin", "eeg-icu"])
    for bad in ([], ["A", "a"], ["  "]):
        assert client.put("/api/admin/categories", json={"items": bad}, headers={"X-CSRF-Token": csrf_a}).status_code == 422
    r = client.put("/api/admin/categories", json={"items": [" Spike ", "Electrode pop", "Seizure"]}, headers={"X-CSRF-Token": csrf_a})
    assert r.status_code == 200 and r.json()["items"] == ["Spike", "Electrode pop", "Seizure"]
    assert client.get("/api/categories").json()["items"] == ["Spike", "Electrode pop", "Seizure"]
    [ev] = client.get("/api/admin/audit", params={"action": "admin.categories_update"}).json()["items"]
    assert ev["detail"]["after"] == ["Spike", "Electrode pop", "Seizure"]

    csrf_u = dev_login(client, "alice")
    h = {"X-CSRF-Token": csrf_u}
    assert client.post(url, json={"onset": 2, "category": "Electrode pop"}, headers=h).status_code == 201
    assert client.post(url, json={"onset": 2, "category": "Artifact"}, headers=h).status_code == 422
    # A comment keeps a category that was removed, but cannot switch to another removed one.
    assert client.patch(f"/api/annotations/{a['id']}", json={"text": "edited", "category": "Artifact"}, headers=h).status_code == 200
    assert client.patch(f"/api/annotations/{a['id']}", json={"category": "Note"}, headers=h).status_code == 422
