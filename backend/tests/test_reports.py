"""Interpretation reports: shared draft with conflict detection, sign-off, addenda, templates."""

import json

from app.models import InterpretationReport
from app.reporting import signed_hash

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def test_draft_sign_and_addenda(client):
    csrf = dev_login(client, "alice")
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/interpretation"
    assert st["report"] is None
    got = client.get(url).json()
    assert got["report"] is None and got["can_edit"] is True and got["trainee"] is False

    # Templates come seeded; the editor starts from one.
    t = client.get("/api/report-templates").json()
    assert [s["key"] for s in t["sections"]] == ["history", "technique", "findings", "impression", "correlation"]
    routine = next(x for x in t["items"] if x["name"] == "Routine EEG")
    assert "10-20" in routine["sections"]["technique"]

    r = client.put(url, json={"sections": routine["sections"], "template": "Routine EEG", "base_rev": None}, headers=h)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["status"] == "draft" and rep["rev"] == 1 and rep["template"] == "Routine EEG" and rep["created_by"] == "alice"
    assert client.get("/api/studies", params={"report": "draft"}).json()["total"] == 1
    assert client.get("/api/studies").json()["counts"]["report_draft"] == 1

    # Unknown sections, control characters and overlong text.
    assert client.put(url, json={"sections": {"bogus": "x"}, "base_rev": 1}, headers=h).status_code == 422
    assert client.put(url, json={"sections": {"impression": "x" * 8001}, "base_rev": 1}, headers=h).status_code == 422
    sec = dict(rep["sections"], findings="Background: 9 Hz\r\nalpha\x07", impression="")
    r = client.put(url, json={"sections": sec, "base_rev": 1}, headers=h)
    assert r.status_code == 200 and r.json()["report"]["sections"]["findings"] == "Background: 9 Hz\nalpha"
    assert r.json()["report"]["rev"] == 2

    # Bob edits on top of rev 2; alice's next save, still based on rev 2, is refused.
    bh = {"X-CSRF-Token": dev_login(client, "bob")}
    r = client.put(url, json={"sections": dict(sec, history="Spells"), "base_rev": 2}, headers=bh)
    assert r.status_code == 200 and r.json()["report"]["updated_by"] == "bob"
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    r = client.put(url, json={"sections": sec, "base_rev": 2}, headers=h)
    assert r.status_code == 409 and "bob changed the report" in r.json()["detail"]
    # Starting a second report while one exists is a conflict too.
    assert client.put(url, json={"sections": sec, "base_rev": None}, headers=h).status_code == 409

    # Signing needs an impression and the current revision.
    assert client.post(url + "/sign", json={"rev": 3}, headers=h).status_code == 422
    r = client.put(url, json={"sections": dict(sec, history="Spells", impression="Normal EEG."), "base_rev": 3}, headers=h)
    assert r.json()["report"]["rev"] == 4
    assert client.post(url + "/sign", json={"rev": 3}, headers=h).status_code == 409
    r = client.post(url + "/sign", json={"rev": 4}, headers=h)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["status"] == "signed" and rep["signed_by"] == "alice" and rep["integrity"] == "verified"
    assert len(rep["hash"]) == 64
    st = client.get(f"/api/studies/{st['id']}").json()
    assert st["report"] == "signed" and st["review"]["state"] == "reviewed" and st["review"]["by"] == "alice"

    # Locked: no edits, no discard, no second signature.
    assert client.put(url, json={"sections": sec, "base_rev": 5}, headers=h).status_code == 409
    assert client.delete(url, params={"base_rev": 5}, headers=h).status_code == 409
    assert client.post(url + "/sign", json={"rev": 5}, headers=h).status_code == 409

    # Addenda are added after signing, by anyone who reads the study.
    bh = {"X-CSRF-Token": dev_login(client, "bob")}
    r = client.post(url + "/addenda", json={"text": "  Correction: drowsiness seen.\n"}, headers=bh)
    assert r.status_code == 201
    add = r.json()["report"]["addenda"]
    assert [(a["text"], a["author"]) for a in add] == [("Correction: drowsiness seen.", "bob")]
    assert client.post(url + "/addenda", json={"text": "   "}, headers=bh).status_code == 422

    # The printable report carries the interpretation.
    rep = client.get(f"/api/studies/{st['id']}/report").json()["interpretation"]
    assert rep["sections"]["impression"] == "Normal EEG." and len(rep["addenda"]) == 1

    # Other locations cannot see it; devs cannot write.
    dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.get(url).status_code == 404
    dh = {"X-CSRF-Token": dev_login(client, "dan", ["ov-dev", "eeg-icu"])}
    assert client.post(url + "/addenda", json={"text": "x"}, headers=dh).status_code == 403

    # Audit: actions recorded, report text never.
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    events = client.get("/api/admin/audit", params={"study_id": st["id"]}).json()["items"]
    acts = {e["action"] for e in events}
    assert {"report.create", "report.update", "report.sign", "report.addendum", "study.review", "report.view"} <= acts
    blob = json.dumps(events)
    assert "Normal EEG" not in blob and "drowsiness" not in blob and "Spells" not in blob


def test_tampering_is_detected(client):
    import app.db as dbmod

    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/interpretation"
    client.put(url, json={"sections": {"impression": "Abnormal."}, "base_rev": None}, headers=h)
    assert client.post(url + "/sign", json={"rev": 1}, headers=h).json()["report"]["integrity"] == "verified"
    with dbmod.session_factory()() as db:
        r = db.get(InterpretationReport, st["id"])
        assert r.signed_hash == signed_hash(st["id"], r.sections, r.signed_by_sub, r.signed_at)
        r.sections = dict(r.sections, impression="Normal.")
        db.commit()
    assert client.get(url).json()["report"]["integrity"] == "mismatch"


def test_discard_draft(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/interpretation"
    client.put(url, json={"sections": {"history": "x"}, "base_rev": None}, headers=h)
    assert client.delete(url, params={"base_rev": 7}, headers=h).status_code == 409
    r = client.delete(url, params={"base_rev": 1}, headers=h)
    assert r.status_code == 200 and r.json()["report"] is None
    assert client.get(f"/api/studies/{st['id']}").json()["report"] is None
    # An editor still holding the discarded draft is told, not silently recreating it.
    assert client.put(url, json={"sections": {"history": "y"}, "base_rev": 1}, headers=h).status_code == 409


def test_templates_admin_only(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    body = {"items": [{"name": "Short", "sections": {"impression": "Normal EEG."}}]}
    assert client.put("/api/admin/report-templates", json=body, headers=h).status_code == 403
    h = {"X-CSRF-Token": dev_login(client, "root", ["ov-admin", "eeg-icu"])}
    r = client.put("/api/admin/report-templates", json=body, headers=h)
    assert r.status_code == 200
    assert [(t["name"], t["sections"]["impression"], t["sections"]["history"]) for t in r.json()["items"]] == [("Short", "Normal EEG.", "")]
    dup = {"items": [{"name": "A", "sections": {}}, {"name": "a", "sections": {}}]}
    assert client.put("/api/admin/report-templates", json=dup, headers=h).status_code == 422
    assert client.put("/api/admin/report-templates", json={"items": [{"name": " ", "sections": {}}]}, headers=h).status_code == 422
    assert client.put("/api/admin/report-templates", json={"items": [{"name": "B", "sections": {"x": ""}}]}, headers=h).status_code == 422
    ev = client.get("/api/admin/audit", params={"action": "admin.report_templates_update"}).json()["items"]
    assert ev[0]["detail"]["after"] == ["Short"] and "Routine EEG" in ev[0]["detail"]["before"]
