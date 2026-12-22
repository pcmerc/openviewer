"""Removing, restoring and relinking studies whose files are gone."""

import json
import os
import re
import shutil

import pytest
from sqlalchemy import select

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)
from .test_moves import annotations, make_study, move, studies

ADMIN = ["ov-admin", "eeg-icu", "eeg-emu"]


def hdr(csrf):
    return {"X-CSRF-Token": csrf}


def gone(client, study_root, name="gone", loc="icu"):
    """A study that was indexed and whose files are about to be removed. Returns (study, remove)."""
    folder = study_root / loc / "in"
    make_study(folder, name)
    scan(client)
    [st] = studies(client, name.capitalize())

    def remove():
        os.remove(folder / f"{name}.lay")
        os.remove(folder / f"{name}.dat")
        scan(client)

    return st, remove


def add_comment(client, csrf, sid, text="seen"):
    r = client.post(f"/api/studies/{sid}/annotations", json={"onset": 5.0, "text": text}, headers=hdr(csrf))
    assert r.status_code == 201
    return r.json()["annotation"]


def sign_report(client, csrf, sid, text="Normal EEG."):
    r = client.put(f"/api/studies/{sid}/interpretation", json={"base_rev": 0, "sections": {"impression": text}}, headers=hdr(csrf))
    assert r.status_code == 200, r.text
    r = client.post(f"/api/studies/{sid}/interpretation/sign", json={"rev": 1}, headers=hdr(csrf))
    assert r.status_code == 200, r.text


def problems(client, **params):
    r = client.get("/api/admin/problems", params=params)
    assert r.status_code == 200
    return r.json()


def remove(client, csrf, *ids):
    r = client.post("/api/admin/problems/remove", json={"ids": list(ids)}, headers=hdr(csrf))
    assert r.status_code == 200, r.text
    return r.json()


def missing_count(client, loc="icu"):
    [l] = [l for l in client.get("/api/admin/status").json()["locations"] if l["id"] == loc]
    return l["studies"].get("missing", 0)


def in_db(fn):
    from app import db as dbmod

    with dbmod.session_factory()() as db:
        return fn(db)


def verified(sid):
    """The report's signature still matches its content and study."""
    from app.models import InterpretationReport
    from app.reporting import report_hash

    def check(db):
        r = db.get(InterpretationReport, sid)
        return r is not None and r.signed_hash == report_hash(r, r.signed_by_sub, r.signed_at)

    return in_db(check)


def test_missing_without_work_is_deleted(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    vanish()
    assert missing_count(client) == 1
    [item] = problems(client)["items"]
    assert item["id"] == st["id"] and item["work"] == {}

    assert remove(client, csrf, st["id"]) == {"deleted": 1, "archived": 0, "skipped": 0}
    assert missing_count(client) == 0
    assert problems(client) == {"items": [], "total": 0, "removed_total": 0}
    assert client.get(f"/api/studies/{st['id']}").status_code == 404
    # A second request does nothing.
    assert remove(client, csrf, st["id"])["skipped"] == 1

    [ev] = client.get("/api/admin/audit", params={"action": "admin.study_remove"}).json()["items"]
    assert ev["study_id"] == st["id"] and ev["detail"] == {"result": "deleted", "location": "icu"}


def test_missing_with_work_is_archived_and_restored(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    add_comment(client, csrf, st["id"])
    sign_report(client, csrf, st["id"])
    vanish()
    [item] = problems(client)["items"]
    assert item["work"] == {"comments": 1, "report": "signed", "triage": True}

    assert remove(client, csrf, st["id"]) == {"deleted": 0, "archived": 1, "skipped": 0}
    assert missing_count(client) == 0 and problems(client)["items"] == []
    assert st["id"] not in {s["id"] for s in client.get("/api/studies", params={"include_missing": True}).json()["items"]}
    out = problems(client, removed=True)
    assert out["total"] == 1 and out["items"][0]["removed_by"] and out["items"][0]["removed_at"]
    assert problems(client)["removed_total"] == 1
    # The report can still be read, and a rescan does not bring the entry back.
    assert client.get(f"/api/studies/{st['id']}/interpretation/pdf").content[:4] == b"%PDF"
    scan(client)
    assert missing_count(client) == 0

    assert client.post(f"/api/admin/problems/{st['id']}/restore", headers=hdr(csrf)).status_code == 200
    assert missing_count(client) == 1 and problems(client, removed=True)["total"] == 0
    assert verified(st["id"])


def test_removed_study_returns_with_its_files(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    a = add_comment(client, csrf, st["id"])
    away = study_root / "away"
    shutil.copytree(study_root / "icu" / "in", away)
    vanish()
    remove(client, csrf, st["id"])
    shutil.copytree(away, study_root / "icu" / "in", dirs_exist_ok=True)
    scan(client)
    [back] = studies(client, "Gone")
    assert back["id"] == st["id"] and a["id"] in {x["id"] for x in annotations(client, st["id"])}
    # Missing once more: listed again, not still hidden by the earlier removal.
    vanish()
    assert missing_count(client) == 1 and problems(client)["removed_total"] == 0


def test_removed_study_is_still_matched_after_a_move(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    add_comment(client, csrf, st["id"])
    shutil.copytree(study_root / "icu" / "in", study_root / "away")
    vanish()
    remove(client, csrf, st["id"])
    shutil.copytree(study_root / "away", study_root / "icu" / "complete")
    scan(client)
    [back] = studies(client, "Gone")
    assert back["id"] == st["id"] and problems(client)["removed_total"] == 0


def test_only_missing_studies_can_be_removed_or_relinked(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    scan(client)
    [st] = studies(client, "Alpha")
    assert remove(client, csrf, st["id"], "no-such-id", "x" * 5000) == {"deleted": 0, "archived": 0, "skipped": 3}
    assert studies(client, "Alpha")
    for action, body in (("restore", None), ("candidates", {}), ("relink", {"target_id": st["id"]})):
        assert client.post(f"/api/admin/problems/{st['id']}/{action}", json=body, headers=hdr(csrf)).status_code == 409


def test_access_rules(client, study_root):
    dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    vanish()
    paths = [("remove", {"ids": [st["id"]]}), (f"{st['id']}/restore", None), (f"{st['id']}/candidates", {}),
             (f"{st['id']}/relink", {"target_id": st["id"]})]
    # Not an administrator.
    for sub, groups in (("u", ["ov-user", "eeg-icu"]), ("d", ["ov-dev", "eeg-icu"]), ("t", ["ov-trainee", "eeg-icu"])):
        csrf = dev_login(client, sub, groups)
        for path, body in paths:
            assert client.post(f"/api/admin/problems/{path}", json=body, headers=hdr(csrf)).status_code == 403
    # An administrator outside the location's groups learns nothing and changes nothing.
    csrf = dev_login(client, "other", ["ov-admin", "eeg-emu"])
    assert remove(client, csrf, st["id"]) == {"deleted": 0, "archived": 0, "skipped": 1}
    for path, body in paths[1:]:
        assert client.post(f"/api/admin/problems/{path}", json=body, headers=hdr(csrf)).status_code == 404
    [item] = problems(client)["items"]
    assert item["id"] is None and item["path"] is None and item["work"] is None
    # No CSRF token.
    dev_login(client, "root", ADMIN)
    for path, body in paths:
        assert client.post(f"/api/admin/problems/{path}", json=body).status_code == 403
    assert missing_count(client) == 1


def corrected(study_root, name="gone", new_name="fixed", mrn=b"SYNTH-CORRECTED"):
    """Move a study and change its MRN, so that it is not matched automatically."""
    move(study_root / "icu" / "in", study_root / "icu" / "done", name, new_name)
    lay = study_root / "icu" / "done" / f"{new_name}.lay"
    # Without the comments OpenViewer wrote: those would identify the recording.
    raw = re.sub(rb"[^\n]*from the old entry\r?\n", b"", lay.read_bytes())
    assert b"ID=SYNTH-" + name.upper().encode() in raw
    lay.write_bytes(raw.replace(b"ID=SYNTH-" + name.upper().encode(), b"ID=" + mrn))


def test_relink_by_hand(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, _ = gone(client, study_root)
    sign_report(client, csrf, st["id"])
    corrected(study_root)
    scan(client)
    assert missing_count(client) == 1

    r = client.post(f"/api/admin/problems/{st['id']}/candidates", json={}, headers=hdr(csrf)).json()
    best = r["items"][0]
    assert best["path"] == "done/fixed.lay" and best["differs"] == ["MRN"] and best["conflict"] is None
    assert all(i["path"] != "beta.lay" for i in r["items"])  # nothing from the other location
    found = client.post(f"/api/admin/problems/{st['id']}/candidates", json={"q": "corrected"}, headers=hdr(csrf)).json()
    assert [i["id"] for i in found["items"]] == [best["id"]]

    url = f"/api/admin/problems/{st['id']}/relink"
    r = client.post(url, json={"target_id": best["id"]}, headers=hdr(csrf))
    assert r.status_code == 409 and "MRN" in r.json()["detail"]
    assert missing_count(client) == 1
    r = client.post(url, json={"target_id": best["id"], "confirm_differences": True}, headers=hdr(csrf))
    assert r.status_code == 200 and r.json()["id"] == st["id"]
    [after] = studies(client, "Gone")
    assert after["id"] == st["id"] and after["patient_id"] == "SYNTH-CORRECTED" and after["report"] == "signed"
    assert verified(st["id"]) and missing_count(client) == 0
    scan(client)
    assert missing_count(client) == 0 and len(studies(client, "Gone")) == 1

    events = client.get("/api/admin/audit", params={"action": "admin.study_relink"}).json()["items"]
    assert events[0]["detail"] == {"missing": st["id"], "target": best["id"], "location": "icu", "differs": ["MRN"]}
    assert "CORRECTED" not in json.dumps(events) and "fixed" not in json.dumps(events)


def test_relink_keeps_a_signature_made_on_the_new_entry(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, _ = gone(client, study_root)
    a = add_comment(client, csrf, st["id"], "from the old entry")
    corrected(study_root)
    scan(client)
    [new] = studies(client, "Gone")
    assert new["id"] != st["id"]
    sign_report(client, csrf, new["id"])
    r = client.post(f"/api/admin/problems/{st['id']}/relink", json={"target_id": new["id"], "confirm_differences": True}, headers=hdr(csrf))
    assert r.status_code == 200 and r.json()["id"] == new["id"]
    assert verified(new["id"])
    assert a["id"] in {x["id"] for x in annotations(client, new["id"])}
    assert client.get(f"/api/studies/{st['id']}").status_code == 404 and missing_count(client) == 0


def test_two_reports_are_never_joined(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, _ = gone(client, study_root)
    sign_report(client, csrf, st["id"], "First reading.")
    corrected(study_root)
    scan(client)
    [new] = studies(client, "Gone")
    sign_report(client, csrf, new["id"], "Second reading.")
    c = client.post(f"/api/admin/problems/{st['id']}/candidates", json={}, headers=hdr(csrf)).json()["items"][0]
    assert c["conflict"] == "Both entries have a report."
    r = client.post(f"/api/admin/problems/{st['id']}/relink", json={"target_id": new["id"], "confirm_differences": True}, headers=hdr(csrf))
    assert r.status_code == 409 and r.json()["detail"] == "Both entries have a report."
    assert verified(st["id"]) and verified(new["id"]) and missing_count(client) == 1


def test_relink_stays_in_the_location(client, study_root):
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    vanish()
    [other] = studies(client, "Beta")
    r = client.post(f"/api/admin/problems/{st['id']}/relink", json={"target_id": other["id"], "confirm_differences": True}, headers=hdr(csrf))
    assert r.status_code == 422
    assert missing_count(client) == 1 and studies(client, "Beta")


@pytest.mark.parametrize("which", ["report", "assigned"])
def test_automatic_match_follows_reports_and_assignments(client, study_root, which):
    csrf = dev_login(client, "root", ADMIN)
    st, _ = gone(client, study_root)
    if which == "report":
        sign_report(client, csrf, st["id"])
    else:
        in_db(lambda db: _assign(db, st["id"]))
    move(study_root / "icu" / "in", study_root / "icu" / "done", "gone")
    scan(client)
    [after] = studies(client, "Gone")
    assert after["id"] == st["id"] and missing_count(client) == 0
    if which == "report":
        assert after["report"] == "signed" and verified(st["id"])


def _assign(db, sid):
    from app.models import Study

    s = db.get(Study, sid)
    s.assigned_sub, s.assigned_name = "alice", "Alice"
    db.commit()


def test_automatic_match_never_drops_a_report(client, study_root):
    """A copy read on its own keeps its report when the original disappears."""
    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    sign_report(client, csrf, st["id"], "Original.")
    shutil.copytree(study_root / "icu" / "in", study_root / "icu" / "copy")
    scan(client)
    [copy] = [s for s in studies(client, "Gone") if s["id"] != st["id"]]
    sign_report(client, csrf, copy["id"], "Copy.")
    vanish()
    assert verified(st["id"]) and verified(copy["id"]) and missing_count(client) == 1


def test_join_carries_everything_over(client, study_root):
    from app import entries
    from app.models import DailyReport, Detection, DetectionRun, Notification, Study, StudyCoverage, StudyDocument, StudyVideo

    csrf = dev_login(client, "root", ADMIN)
    st, vanish = gone(client, study_root)
    vanish()
    [new] = studies(client, "Alpha")

    def fill(db):
        n = new["id"]
        db.add_all([
            DailyReport(study_id=n, day=0, text="day"), DetectionRun(study_id=n, status="done"), DetectionRun(study_id=st["id"], status="done"),
            Detection(study_id=n, kind="spike", onset=1, status="confirmed"), Detection(study_id=st["id"], kind="spike", onset=2),
            Notification(user_sub="a", kind="mention", study_id=n), StudyVideo(study_id=n, name="v.mp4", manual_start=3.0),
            StudyDocument(study_id=n, filename="a.pdf", content_type="application/pdf", size=1, sha256="0", data=b"x", uploaded_by_sub="a"),
            StudyCoverage(study_id=n, sub="a", spans=[[0, 10]], seconds=10), StudyCoverage(study_id=st["id"], sub="a", spans=[[5, 20]], seconds=15),
            StudyCoverage(study_id=n, sub="b", spans=[[0, 4]], seconds=4),
        ])
        db.commit()
        rows = entries.lock_rows(db, st["id"], n)
        rows[n].assigned_sub = "alice"
        db.flush()
        kept = entries.join(db, rows[st["id"]], rows[n])
        db.commit()
        assert kept.id == st["id"] and kept.assigned_sub == "alice" and db.get(Study, n) is None
        db.expire_all()
        for model in (DailyReport, DetectionRun, Detection, Notification, StudyVideo, StudyDocument):
            assert [r.study_id for r in db.scalars(select(model))] == [st["id"]], model
        assert db.scalars(select(Detection)).one().status == "confirmed"
        cov = {c.sub: c.spans for c in db.scalars(select(StudyCoverage))}
        assert cov == {"a": [[0, 20]], "b": [[0, 4]]}

    in_db(fill)
