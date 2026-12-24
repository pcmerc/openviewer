"""Co-signature: a trainee sends the report to an attending, who co-signs or returns it."""

from sqlalchemy import select

from app import db as dbmod
from app.models import AuditEvent, InterpretationReport

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

TRAINEE = ("ov-trainee", "eeg-icu")
SECTIONS = {"findings": "Background 9 Hz.", "impression": "Normal awake EEG."}


def _login(client, who, groups=("ov-user", "eeg-icu")):
    return {"X-CSRF-Token": dev_login(client, who, groups)}


def _draft(client, h, sid):
    r = client.put(f"/api/studies/{sid}/interpretation", json={"sections": SECTIONS, "base_rev": None}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _notices(client):
    return [(n["kind"], n["actor"]) for n in client.get("/api/notifications").json()["items"]]


def test_trainee_submits_and_attending_cosigns(client):
    _login(client, "dr-lee")  # the attending has signed in before, so she can be asked
    h = _login(client, "tina", TRAINEE)
    assert set(client.get("/api/me").json()["roles"]) == {"user", "trainee"}
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/interpretation"
    got = _draft(client, h, sid)
    assert got["trainee"] is True and got["attestation_default"] == ""
    assert got["can"] == {"write": True, "sign": False, "submit": True, "recall": False, "return": False}

    # A trainee cannot sign, and can only ask people who may co-sign.
    assert client.post(url + "/sign", json={"rev": 1}, headers=h).status_code == 403
    readers = {r["name"]: r for r in client.get(f"/api/studies/{sid}/readers").json()["items"]}
    assert readers["tina"]["trainee"] is True and readers["dr-lee"]["trainee"] is False
    assert client.post(url + "/submit", json={"rev": 1, "reviewer": readers["tina"]["id"]}, headers=h).status_code == 422
    assert client.post(url + "/submit", json={"rev": 1, "reviewer": "dev:nobody"}, headers=h).status_code == 422
    assert client.post(url + "/submit", json={"rev": 7}, headers=h).status_code == 409

    r = client.post(url + "/submit", json={"rev": 1, "reviewer": readers["dr-lee"]["id"]}, headers=h)
    assert r.status_code == 200, r.text
    got = r.json()
    rep = got["report"]
    assert rep["status"] == "submitted" and rep["author"] == "tina" and rep["reviewer"] == "dr-lee" and rep["rev"] == 2
    assert rep["submitted_at"] and rep["signed_by"] is None
    assert got["can"] == {"write": False, "sign": False, "submit": False, "recall": True, "return": False}
    # Waiting for co-signature: the trainee cannot change or discard it.
    r = client.put(url, json={"sections": dict(SECTIONS, findings="x"), "base_rev": 2}, headers=h)
    assert r.status_code == 409 and "Recall" in r.json()["detail"]
    assert client.delete(url, params={"base_rev": 2}, headers=h).status_code == 409
    assert client.post(url + "/return", json={"rev": 2, "note": "no"}, headers=h).status_code == 403
    assert client.get("/api/studies", params={"report": "submitted"}).json()["total"] == 1
    assert client.get("/api/studies").json()["counts"]["report_submitted"] == 1
    d = client.get("/api/dashboard").json()
    assert d["trainee"] is True and d["counts"]["my_submitted"] == 1 and d["counts"]["awaiting_cosign"] == 1
    assert client.get(url + "/pdf").content.startswith(b"%PDF")

    # The attending is told, changes a word, and co-signs with her statement.
    h2 = _login(client, "dr-lee")
    assert ("cosign", "tina") in _notices(client)
    d = client.get("/api/dashboard").json()
    assert d["trainee"] is False and d["counts"]["cosign_for_me"] == 1 and d["counts"]["my_submitted"] == 0
    got = client.get(url).json()
    assert got["can"] == {"write": True, "sign": True, "submit": False, "recall": False, "return": True}
    assert "I have reviewed the EEG recording" in got["attestation_default"]
    assert client.post(url + "/submit", json={"rev": 2}, headers=h2).status_code == 403
    r = client.put(url, json={"sections": dict(SECTIONS, impression="Normal awake and drowsy EEG."), "base_rev": 2}, headers=h2)
    assert r.status_code == 200 and r.json()["report"]["status"] == "submitted" and r.json()["report"]["rev"] == 3
    assert client.post(url + "/sign", json={"rev": 2}, headers=h2).status_code == 409
    r = client.post(url + "/sign", json={"rev": 3, "attestation": "I reviewed the record and agree.\x07"}, headers=h2)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["status"] == "signed" and rep["signed_by"] == "dr-lee" and rep["author"] == "tina"
    assert rep["attestation"] == "I reviewed the record and agree." and rep["integrity"] == "verified"
    assert rep["reviewer"] is None and r.json()["can"]["sign"] is False
    st = client.get(f"/api/studies/{sid}").json()
    assert st["report"] == "signed" and st["review"]["state"] == "reviewed" and st["review"]["by"] == "dr-lee"
    assert client.get(url + "/pdf").content.startswith(b"%PDF")
    assert client.get("/api/dashboard").json()["counts"]["awaiting_cosign"] == 0

    # The trainee and the statement are part of what was signed.
    with dbmod.session_factory()() as s:
        row = s.get(InterpretationReport, sid)
        row.attestation = "I agree."
        s.commit()
    assert client.get(url).json()["report"]["integrity"] == "mismatch"
    with dbmod.session_factory()() as s:
        row = s.get(InterpretationReport, sid)
        row.attestation, row.author_sub = "I reviewed the record and agree.", "dev:someone-else"
        s.commit()
    assert client.get(url).json()["report"]["integrity"] == "mismatch"

    # The trainee hears about the signature; nothing of the report text reaches the audit log.
    _login(client, "tina", TRAINEE)
    assert ("signed", "dr-lee") in _notices(client)
    with dbmod.session_factory()() as s:
        events = {e.action: e.detail for e in s.scalars(select(AuditEvent).where(AuditEvent.study_id == sid))}
    assert events["report.submit"] == {"rev": 1, "reviewer": "dr-lee"}
    assert events["report.sign"]["cosign"] is True and events["report.sign"]["author"] == "tina"
    assert "Normal" not in str(events) and "agree" not in str(events)


def test_return_recall_and_direct_sign(client):
    h2 = _login(client, "dr-lee")
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/interpretation"
    # The study is assigned to the attending: with nobody named, she is the one told.
    me = next(r for r in client.get(f"/api/studies/{sid}/readers").json()["items"] if r["me"])
    assert client.put(f"/api/studies/{sid}/assign", json={"reader": me["id"]}, headers=h2).status_code == 200
    h = _login(client, "tina", TRAINEE)
    _draft(client, h, sid)
    assert client.post(url + "/recall", json={"rev": 1}, headers=h).status_code == 409  # nothing to recall
    assert client.post(url + "/submit", json={"rev": 1}, headers=h).json()["report"]["reviewer"] is None

    # Recall: back to a draft, and the request disappears from the attending's notices.
    hx = _login(client, "ravi", TRAINEE)
    assert client.post(url + "/recall", json={"rev": 2}, headers=hx).status_code == 403  # not his report
    h = _login(client, "tina", TRAINEE)
    r = client.post(url + "/recall", json={"rev": 2}, headers=h)
    assert r.status_code == 200 and r.json()["report"]["status"] == "draft" and r.json()["report"]["author"] is None
    assert client.get(f"/api/studies/{sid}").json()["report"] == "draft"
    h2 = _login(client, "dr-lee")
    assert not [n for n in _notices(client) if n[0] == "cosign"]

    # Sent again, then returned with a note.
    h = _login(client, "tina", TRAINEE)
    assert client.post(url + "/submit", json={"rev": 3}, headers=h).status_code == 200
    h2 = _login(client, "dr-lee")
    assert ("cosign", "tina") in _notices(client)
    assert client.post(url + "/return", json={"rev": 3, "note": "x" * 1001}, headers=h2).status_code == 422
    r = client.post(url + "/return", json={"rev": 4, "note": "Describe the sleep architecture."}, headers=h2)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["status"] == "draft" and rep["returned"]["by"] == "dr-lee" and rep["returned"]["note"] == "Describe the sleep architecture."
    h = _login(client, "tina", TRAINEE)
    assert ("returned", "dr-lee") in _notices(client)
    assert client.get("/api/dashboard").json()["counts"]["returned_to_me"] == 1
    with dbmod.session_factory()() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "report.return")).one()
    assert ev.detail == {"rev": 4, "note_length": 32}

    # The attending signs the returned draft herself: it is her report, with no co-signature on it.
    r = client.put(url, json={"sections": dict(SECTIONS, findings="N2 sleep with spindles."), "base_rev": 5}, headers=h)
    assert r.status_code == 200
    h2 = _login(client, "dr-lee")
    r = client.post(url + "/sign", json={"rev": 6, "attestation": "ignored"}, headers=h2)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["signed_by"] == "dr-lee" and rep["author"] is None and rep["attestation"] is None
    assert rep["returned"] is None and rep["integrity"] == "verified"


def test_cosign_rules(client):
    h = _login(client, "tina", TRAINEE)
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/interpretation"
    # No impression: nothing to send.
    client.put(url, json={"sections": {"findings": "x"}, "base_rev": None}, headers=h)
    assert client.post(url + "/submit", json={"rev": 1}, headers=h).status_code == 422
    client.put(url, json={"sections": SECTIONS, "base_rev": 1}, headers=h)
    assert client.post(url + "/submit", json={"rev": 2}, headers=h).status_code == 200

    # Tina becomes an attending: she still cannot co-sign what she wrote.
    h = _login(client, "tina")
    r = client.post(url + "/sign", json={"rev": 3}, headers=h)
    assert r.status_code == 403 and "own report" in r.json()["detail"]
    assert client.get(url).json()["can"]["sign"] is False
    # Another trainee cannot sign or return it; someone without access sees nothing.
    hx = _login(client, "ravi", TRAINEE)
    assert client.post(url + "/sign", json={"rev": 3}, headers=hx).status_code == 403
    assert client.post(url + "/return", json={"rev": 3}, headers=hx).status_code == 403
    ho = _login(client, "olga", ("ov-user", "eeg-emu"))
    for path, body in (("/sign", {"rev": 3}), ("/return", {"rev": 3}), ("/recall", {"rev": 3}), ("/submit", {"rev": 3})):
        assert client.post(url + path, json=body, headers=ho).status_code == 404
    assert client.get("/api/dashboard").json()["counts"]["awaiting_cosign"] == 0
    # An administrator can recall it for a trainee who has left.
    ha = _login(client, "root", ("ov-admin", "eeg-icu"))
    r = client.post(url + "/recall", json={"rev": 3}, headers=ha)
    assert r.status_code == 200 and r.json()["report"]["status"] == "draft"


def test_an_attending_can_be_required_for_addenda_and_reviews(client):
    h = _login(client, "dr-lee")
    sid = first_study(client)["id"]
    url = f"/api/studies/{sid}/interpretation"
    review, rules = f"/api/studies/{sid}/review", "/api/admin/trainee-rules"
    _draft(client, h, sid)
    assert client.post(url + "/sign", json={"rev": 1}, headers=h).status_code == 200
    assert client.get(rules).status_code == 403 and client.put(rules, json={"require_attending": True}, headers=h).status_code == 403

    # Off unless an administrator turns it on: a trainee is a reader like the others.
    ht = _login(client, "tina", TRAINEE)
    assert client.get("/api/me").json()["needs_attending"] is False
    assert client.get(url).json()["can_add_addendum"] is True
    assert client.post(url + "/addenda", json={"text": "one"}, headers=ht).status_code == 201
    for state in ("new", "reviewed"):
        assert client.put(review, json={"state": state}, headers=ht).status_code == 200

    ha = _login(client, "root", ("ov-admin", "eeg-icu"))
    assert client.get(rules).json() == {"require_attending": False, "updated_at": None, "updated_by": None}
    assert client.put(rules, json={"require_attending": "yes"}, headers=ha).status_code == 422
    r = client.put(rules, json={"require_attending": True}, headers=ha).json()
    assert r["require_attending"] is True and r["updated_by"] == "root"
    assert client.get("/api/me").json()["needs_attending"] is False  # not a trainee

    ht = _login(client, "tina", TRAINEE)
    assert client.get("/api/me").json()["needs_attending"] is True
    assert client.get(f"/api/studies/{sid}").json()["needs_attending"] is True
    assert client.get(url).json()["can_add_addendum"] is False
    assert client.post(url + "/addenda", json={"text": "two"}, headers=ht).status_code == 403
    for state in ("new", "in_review", "reviewed"):  # reviewed: only an attending reopens it
        assert client.put(review, json={"state": state}, headers=ht).status_code == 403
    h = _login(client, "dr-lee")
    assert client.put(review, json={"state": "new"}, headers=h).status_code == 200
    assert client.post(url + "/addenda", json={"text": "three"}, headers=h).status_code == 201
    ht = _login(client, "tina", TRAINEE)
    assert client.put(review, json={"state": "in_review"}, headers=ht).status_code == 200
    assert client.put(review, json={"state": "reviewed"}, headers=ht).status_code == 403

    # Off again: applies at once. Each change is audited.
    ha = _login(client, "root", ("ov-admin", "eeg-icu"))
    client.put(rules, json={"require_attending": False}, headers=ha)
    with dbmod.session_factory()() as s:
        got = s.scalars(select(AuditEvent.detail).where(AuditEvent.action == "admin.trainee_rules").order_by(AuditEvent.id)).all()
    assert [d["require_attending"] for d in got] == [{"from": False, "to": True}, {"from": True, "to": False}]
    ht = _login(client, "tina", TRAINEE)
    assert client.put(review, json={"state": "reviewed"}, headers=ht).status_code == 200
