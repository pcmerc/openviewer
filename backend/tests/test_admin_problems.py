"""Admin list of unreadable and missing studies, and development sign-in prefill."""

import json
import os
import shutil

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401  (fixture)


def _break_and_remove(study_root):
    # An unreadable study: the .lay names a data file that does not exist.
    lay = (study_root / "icu" / "alpha.lay").read_bytes().replace(b"File=alpha.dat", b"File=wrong.dat")
    (study_root / "icu" / "Broken Patient.lay").write_bytes(lay)
    # A missing study: seen once, then removed.
    shutil.copyfile(study_root / "emu" / "beta.lay", study_root / "emu" / "gone.lay")
    shutil.copyfile(study_root / "emu" / "beta.dat", study_root / "emu" / "gone.dat")


def test_problem_studies_listed_with_reason(client, study_root):
    _break_and_remove(study_root)
    scan(client)
    os.remove(study_root / "emu" / "gone.lay")
    os.remove(study_root / "emu" / "gone.dat")
    scan(client)

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    r = client.get("/api/admin/problems")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    err, missing = body["items"]  # unreadable first
    assert err["status"] == "error" and err["reason"] == "data file missing or outside location"
    assert err["path"] == "Broken Patient.lay" and err["id"] and err["location_id"] == "icu"
    # The admin is not in the EMU group: no file name (it may hold a patient name).
    assert missing["status"] == "missing" and missing["reason"] is None
    assert missing["path"] is None and missing["id"] is None and missing["location_name"] == "EMU"

    audit = client.get("/api/admin/audit", params={"action": "admin.problems_view"}).json()["items"]
    assert audit and audit[0]["detail"] == {"count": 2, "paths_shown": 1}
    assert "Broken" not in json.dumps(audit)


def test_problem_studies_admin_only(client):
    dev_login(client, "u", ["ov-user", "eeg-icu"])
    assert client.get("/api/admin/problems").status_code == 403
    dev_login(client, "d", ["ov-dev", "eeg-icu"])
    assert client.get("/api/admin/problems").status_code == 403


def test_dev_sign_in_prefills_location_groups(client):
    cfg = client.get("/auth/config").json()
    assert cfg["mode"] == "dev"
    assert cfg["dev_groups"] == ["ov-user", "eeg-emu", "eeg-icu"]
    assert cfg["dev_admin_group"] == "ov-admin"
