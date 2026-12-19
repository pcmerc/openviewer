from sqlalchemy import select

from app import db as dbmod
from app.models import AuditEvent

from .test_api import client, dev_login  # noqa: F401  (fixture)

NORMAL = {"code": "nl", "title": "Normal awake", "section": "impression", "text": "Normal awake EEG."}


def test_personal_phrases_are_private(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    r = client.put("/api/report-phrases", headers=h, json={"items": [
        NORMAL, {"code": "PDR", "text": "Posterior dominant rhythm of [ ] Hz.\nSymmetric and reactive.\n"}]})
    assert r.status_code == 200, r.text
    mine = r.json()["mine"]
    # Codes are lower-cased, the title falls back to the code, order is kept, line breaks survive.
    assert [(x["code"], x["title"], x["section"]) for x in mine] == [("nl", "Normal awake", "impression"), ("pdr", "pdr", "")]
    assert mine[1]["text"] == "Posterior dominant rhythm of [ ] Hz.\nSymmetric and reactive."
    assert r.json()["shared"] == []

    # Another reader sees none of it, and saving their own list leaves alice's alone.
    h2 = {"X-CSRF-Token": dev_login(client, "bob")}
    assert client.get("/api/report-phrases").json()["mine"] == []
    assert client.put("/api/report-phrases", headers=h2, json={"items": [{"code": "nl", "text": "Bob's normal."}]}).status_code == 200
    dev_login(client, "alice")
    assert [x["text"] for x in client.get("/api/report-phrases").json()["mine"]][0] == "Normal awake EEG."

    # The audit trail has the count, never the text.
    with dbmod.session_factory()() as s:
        ev = [e for e in s.scalars(select(AuditEvent).where(AuditEvent.action == "report_phrases.update"))]
    assert [e.detail for e in ev] == [{"count": 2}, {"count": 1}]


def test_phrase_validation(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    bad = [
        [{"code": "two words", "text": "x"}],
        [{"code": "-x", "text": "x"}],
        [{"code": "ok", "text": "   \n"}],
        [{"code": "ok", "text": "x", "section": "summary"}],
        [{"code": "a", "text": "x"}, {"code": "A", "text": "y"}],
        [{"code": "ok", "text": "x" * 4001}],
        [{"code": f"c{i}", "text": "x"} for i in range(101)],
    ]
    for items in bad:
        assert client.put("/api/report-phrases", headers=h, json={"items": items}).status_code == 422, items
    assert client.get("/api/report-phrases").json()["mine"] == []
    # Without the CSRF token nothing is saved.
    assert client.put("/api/report-phrases", json={"items": [NORMAL]}).status_code == 403


def test_shared_phrases_are_for_admins_to_manage(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    assert client.put("/api/admin/report-phrases", headers=h, json={"items": [NORMAL]}).status_code == 403
    ha = {"X-CSRF-Token": dev_login(client, "root", groups=("ov-admin", "eeg-icu"))}
    r = client.put("/api/admin/report-phrases", headers=ha, json={"items": [NORMAL]})
    assert r.status_code == 200, r.text
    assert [x["code"] for x in r.json()["shared"]] == ["nl"] and r.json()["mine"] == []
    # Every signed-in person is offered the shared list.
    dev_login(client, "alice")
    assert [x["text"] for x in client.get("/api/report-phrases").json()["shared"]] == ["Normal awake EEG."]
    with dbmod.session_factory()() as s:
        ev = s.scalars(select(AuditEvent).where(AuditEvent.action == "admin.report_phrases_update")).one()
    assert ev.detail == {"before": [], "after": ["nl"]}


def test_people_who_cannot_write_reports_have_no_list(client):
    h = {"X-CSRF-Token": dev_login(client, "dev", groups=("ov-dev",))}
    assert client.put("/api/report-phrases", headers=h, json={"items": [NORMAL]}).status_code == 403
