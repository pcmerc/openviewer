"""Search across studies: comments, reports, findings and addenda, within what the person can access."""

from sqlalchemy import select

from app import db as dbmod
from app.api.search import parse_terms, snippet
from app.models import AuditEvent, InterpretationReport
from app.reporting import backfill_search_text

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

BOTH = ("ov-user", "eeg-icu", "eeg-emu")


def _search(client, h, q, **kw):
    r = client.post("/api/search", json={"q": q, **kw}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def test_terms_and_snippets():
    assert parse_terms('Left  "sharp wave" LEFT x') == ["left", "sharp wave", "x"]
    assert parse_terms(' "" ') == []
    text = "Background is normal. " * 20 + "A run of left temporal sharp waves was seen during drowsiness. " + "More text. " * 30
    s = snippet(text, ["sharp waves"])
    assert "left temporal sharp waves" in s and s.startswith("… ") and s.endswith(" …") and len(s) < 200
    assert snippet("Short note", ["note"]) == "Short note"
    assert snippet("no match here", ["zzz"]) == "no match here"


def test_search_comments_and_reports(client):
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    studies = client.get("/api/studies").json()["items"]
    icu = next(s for s in studies if s["location"]["id"] == "icu")
    emu = next(s for s in studies if s["location"]["id"] == "emu")
    for sid, onset, cat, text in (
        (icu["id"], 12.0, "Seizure", "Left temporal rhythmic theta, evolving"),
        (icu["id"], 40.0, "", "Patient coughing, muscle artifact"),
        (emu["id"], 5.0, "Spike", "left temporal sharp wave 100% sure_thing"),
    ):
        r = client.post(f"/api/studies/{sid}/annotations", json={"onset": onset, "duration": 0, "category": cat, "text": text}, headers=h)
        assert r.status_code == 201, r.text
    url = f"/api/studies/{icu['id']}/interpretation"
    structured = {"patterns": [{"extent": "L", "kind": "PD", "plus": "F", "location": "left temporal", "frequency_hz": 1.5}],
                  "seizures": [{"start": 12, "end": 40, "kind": "ESz", "location": "left temporal", "clinical": "right arm clonic"}]}
    r = client.put(url, json={"sections": {"findings": "Frequent lateralized discharges.", "impression": "Focal seizure from the LEFT temporal region."},
                              "structured": structured, "base_rev": None}, headers=h)
    assert r.status_code == 200, r.text

    # Every word must match within one comment or one report; case does not matter.
    got = _search(client, h, "Temporal LEFT")
    assert got["total"] == 2 and got["terms"] == ["temporal", "left"]
    by = {i["study"]["id"]: i for i in got["items"]}
    kinds = [(x["kind"], x.get("section")) for x in by[icu["id"]]["hits"]]
    assert ("report", "Impression") in kinds and ("report", "Standardized findings") in kinds and ("comment", None) in kinds
    c = next(x for x in by[icu["id"]]["hits"] if x["kind"] == "comment")
    assert c["onset"] == 12.0 and c["category"] == "Seizure" and c["by"] == "alice"
    assert by[emu["id"]]["hits"][0]["text"].startswith("left temporal sharp wave")
    assert by[icu["id"]]["study"]["patient_name"] == icu["patient_name"]

    # A phrase, the category, standardized terms and their plain words all find things.
    assert _search(client, h, '"temporal sharp"')["total"] == 1
    assert _search(client, h, "seizure evolving")["items"][0]["hits"][0]["kind"] == "comment"  # category + text
    assert _search(client, h, "LPD+F")["total"] == 1
    assert _search(client, h, "lateralized periodic")["total"] == 1
    assert _search(client, h, "electrographic clonic")["total"] == 1
    assert _search(client, h, "coughing temporal")["total"] == 0  # not in the same comment
    # % and _ are ordinary characters, not wildcards.
    assert _search(client, h, "100%")["total"] == 1 and _search(client, h, "sure_thing")["total"] == 1
    assert _search(client, h, "1_0%")["total"] == 0 and _search(client, h, "te%al")["total"] == 0

    # Scope and location narrow the search.
    assert _search(client, h, "left temporal", scope=["reports"])["total"] == 1
    assert _search(client, h, "left temporal", scope=["comments"])["total"] == 2
    assert _search(client, h, "left temporal", location="emu")["total"] == 1
    assert _search(client, h, "left temporal", location="nope")["total"] == 0
    assert len(_search(client, h, "left temporal", limit=1, offset=1)["items"]) == 1

    # Deleted comments and later edits.
    ann = client.get(f"/api/studies/{emu['id']}/annotations").json()["items"]
    mine = next(a for a in ann if "sure_thing" in a["text"])
    assert client.delete(f"/api/annotations/{mine['id']}", headers=h).status_code in (200, 204)
    assert _search(client, h, "sure_thing")["total"] == 0
    r = client.put(url, json={"sections": {"impression": "Normal."}, "base_rev": 1}, headers=h)  # findings kept (structured is null)
    assert _search(client, h, "focal seizure")["total"] == 0 and _search(client, h, "LPD+F")["total"] == 1
    assert client.post(url + "/sign", json={"rev": 2}, headers=h).status_code == 200
    assert client.post(url + "/addenda", json={"text": "Correction: right hemispheric onset."}, headers=h).status_code == 201
    got = _search(client, h, "hemispheric")
    assert got["total"] == 1 and got["items"][0]["hits"][0]["kind"] == "addendum"

    # Input limits.
    for bad in ("x", " ", '""', " ".join(f"w{i}x" for i in range(9)), "y" * 201):
        assert client.post("/api/search", json={"q": bad}, headers=h).status_code == 422, bad
    assert client.post("/api/search", json={"q": "left", "scope": []}, headers=h).status_code == 422
    assert client.post("/api/search", json={"q": "left"}).status_code == 403  # no CSRF token

    # The audit log has numbers only, never the words.
    with dbmod.session_factory()() as s:
        rows = list(s.scalars(select(AuditEvent).where(AuditEvent.action == "search.run")))
    assert rows and all(set(e.detail) <= {"terms", "scope", "studies", "offset"} for e in rows)
    assert "temporal" not in str([e.detail for e in rows])


def test_search_respects_access(client):
    h = {"X-CSRF-Token": dev_login(client, "alice", BOTH)}
    studies = client.get("/api/studies").json()["items"]
    emu = next(s for s in studies if s["location"]["id"] == "emu")
    icu = next(s for s in studies if s["location"]["id"] == "icu")
    for s in (emu, icu):
        client.post(f"/api/studies/{s['id']}/annotations", json={"onset": 1, "duration": 0, "category": "", "text": "zebra pattern"}, headers=h)
    client.put(f"/api/studies/{emu['id']}/interpretation", json={"sections": {"impression": "zebra"}, "base_rev": None}, headers=h)
    assert _search(client, h, "zebra")["total"] == 2

    # Bob sees the ICU only: nothing from the EMU, not even through the location filter.
    hb = {"X-CSRF-Token": dev_login(client, "bob", ("ov-user", "eeg-icu"))}
    got = _search(client, hb, "zebra")
    assert got["total"] == 1 and got["items"][0]["study"]["id"] == icu["id"]
    assert [l["id"] for l in got["locations"]] == ["icu"]
    assert _search(client, hb, "zebra", location="emu")["total"] == 0
    # No locations at all, and not signed in.
    hn = {"X-CSRF-Token": dev_login(client, "nina", ("ov-user",))}
    assert _search(client, hn, "zebra") == {"terms": ["zebra"], "items": [], "total": 0, "locations": []}
    client.cookies.clear()
    assert client.post("/api/search", json={"q": "zebra"}).status_code == 401


def test_backfill_search_text(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = first_study(client)["id"]
    client.put(f"/api/studies/{sid}/interpretation", json={"sections": {"impression": "Burst suppression."}, "base_rev": None}, headers=h)
    with dbmod.session_factory()() as s:
        s.get(InterpretationReport, sid).search_text = None  # as written before search existed
        s.commit()
    assert _search(client, h, "suppression")["total"] == 0
    with dbmod.session_factory()() as s:
        assert backfill_search_text(s) == 1 and backfill_search_text(s) == 0
    assert _search(client, h, "suppression")["total"] == 1
