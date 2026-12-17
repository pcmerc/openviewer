"""Patient view (studies by MRN), the reading-room dashboard, and bulk assignment."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from .test_api import client, dev_login  # noqa: F401  (fixture)

BOTH = ["ov-user", "eeg-icu", "eeg-emu"]


def _studies():
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as s:
        return {st.location_id: st.id for st in s.query(Study).all()}


def _set(sid, **values):
    from app import db as dbmod
    from app.models import Study

    with dbmod.session_factory()() as s:
        st = s.get(Study, sid)
        for k, v in values.items():
            setattr(st, k, v)
        s.commit()


def test_patient_filter_and_counts(client):
    ids = _studies()
    _set(ids["icu"], patient_id="MRN-7")
    _set(ids["emu"], patient_id="MRN-7")
    dev_login(client, "alice", BOTH)
    items = client.get("/api/studies").json()["items"]
    assert {i["patient_studies"] for i in items} == {2}
    r = client.get("/api/studies", params={"patient": "MRN-7"}).json()
    assert r["total"] == 2
    assert client.get("/api/studies", params={"patient": "MRN-8"}).json()["total"] == 0
    # Someone who sees one location counts only what they can see.
    other = TestClient(client.app, base_url="https://testserver")
    dev_login(other, "bob", ["ov-user", "eeg-icu"])
    items = other.get("/api/studies", params={"patient": "MRN-7"}).json()["items"]
    assert len(items) == 1 and items[0]["patient_studies"] == 1


def test_dashboard(client):
    import app.db as dbmod
    from app.models import InterpretationReport

    ids = _studies()
    dev_login(client, "carol", BOTH)  # so carol is a known reader
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    d = client.get("/api/dashboard").json()
    assert d["counts"]["unassigned"] == 2 and d["counts"]["my_queue"] == 0 and d["turnaround_hours"] is None
    assert d["oldest_waiting"]["id"] in ids.values()

    assert client.put(f"/api/studies/{ids['icu']}/assign", json={"reader": "dev:alice"}, headers=h).status_code == 200
    assert client.put(f"/api/studies/{ids['emu']}/assign", json={"reader": "dev:carol"}, headers=h).status_code == 200
    # Alice's study has a signed report, 30 hours after it arrived.
    now = datetime.now(timezone.utc)
    _set(ids["icu"], first_seen=now - timedelta(hours=32), report_state="signed", review_state="reviewed")
    with dbmod.session_factory()() as s:
        s.add(InterpretationReport(study_id=ids["icu"], status="signed", signed_by_sub="dev:alice", signed_by_name="alice",
                                   signed_at=now - timedelta(hours=2)))
        s.commit()
    _set(ids["emu"], report_state="draft")
    d = client.get("/api/dashboard").json()
    c = d["counts"]
    assert c["my_queue"] == 0 and c["unassigned"] == 0 and c["awaiting_signature"] == 1 and c["my_drafts"] == 0
    assert c["signed_7d"] == 1 and d["turnaround_hours"] == 30.0 and d["turnaround_n"] == 1
    assert d["oldest_waiting"]["id"] == ids["emu"]
    work = {w["name"]: w for w in d["workload"]}
    assert work["carol"]["open"] == 1 and work["alice"]["signed_30d"] == 1 and work["alice"]["me"] is True

    # Only what you can see counts; no patient details are returned.
    other = TestClient(client.app, base_url="https://testserver")
    dev_login(other, "bob", ["ov-user", "eeg-icu"])
    d = other.get("/api/dashboard").json()
    assert d["counts"]["awaiting_signature"] == 0 and d["oldest_waiting"] is None
    assert "patient" not in str(d).lower()


def test_bulk_assign(client):
    ids = _studies()
    dev_login(client, "bob", ["ov-user", "eeg-icu"])  # bob can only see the ICU
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    both = [ids["icu"], ids["emu"]]
    names = [r["name"] for r in client.get("/api/readers").json()["items"]]
    assert names == ["alice", "bob"]
    r = client.post("/api/studies/bulk-assign", json={"studies": both, "reader": "dev:bob"}, headers=h).json()
    assert [u["id"] for u in r["updated"]] == [ids["icu"]]
    assert r["skipped"] == [{"id": ids["emu"], "reason": "that reader can't see this study"}]
    r = client.post("/api/studies/bulk-assign", json={"studies": both + ["nope"], "reader": "dev:alice"}, headers=h).json()
    assert len(r["updated"]) == 2 and r["skipped"] == [{"id": "nope", "reason": "not found"}]
    assert client.get("/api/dashboard").json()["counts"]["my_queue"] == 2
    r = client.post("/api/studies/bulk-assign", json={"studies": both, "reader": None}, headers=h).json()
    assert all(u["assigned"] is None for u in r["updated"])
    assert client.post("/api/studies/bulk-assign", json={"studies": both}).status_code == 403  # CSRF

    # Someone who can't see a study can't assign it, and learns nothing about it.
    other = TestClient(client.app, base_url="https://testserver")
    hb = {"X-CSRF-Token": dev_login(other, "bob", ["ov-user", "eeg-icu"])}
    r = other.post("/api/studies/bulk-assign", json={"studies": [ids["emu"]], "reader": "dev:bob"}, headers=hb).json()
    assert r == {"updated": [], "skipped": [{"id": ids["emu"], "reason": "not found"}]}
    # The dev role can't assign.
    hd = {"X-CSRF-Token": dev_login(other, "dana", ["ov-dev", "eeg-icu"])}
    assert other.post("/api/studies/bulk-assign", json={"studies": [ids["icu"]]}, headers=hd).status_code == 403

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    ev = client.get("/api/admin/audit", params={"action": "study.assign"}).json()["items"]
    assert sum(1 for e in ev if e["detail"].get("bulk")) == 5
