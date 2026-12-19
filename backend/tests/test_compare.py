from sqlalchemy import select

from app import db as dbmod
from app.compare import changes, name_key
from app.models import AuditEvent, Study

from .test_api import client, dev_login  # noqa: F401  (fixture)

BOTH = ("ov-user", "eeg-icu", "eeg-emu")


def _same_patient(names=("Doe, Jane", "Jane Doe")):
    """Make the two sample studies one patient: the EMU study ten days before the ICU one."""
    with dbmod.session_factory()() as s:
        ids = {}
        for st in s.scalars(select(Study)):
            st.patient_id = "MRN-77"
            st.patient_name = names[0] if st.location_id == "icu" else names[1]
            st.test_date = "12/15/2026" if st.location_id == "icu" else "12/05/2026"
            ids[st.location_id] = st.id
        s.commit()
    return ids["icu"], ids["emu"]


def test_changes_between_findings():
    before = {"background": {"continuity": "continuous", "pdr": "present", "pdr_hz": 9},
              "patterns": [{"extent": "L", "kind": "PD", "plus": "", "location": "left temporal", "frequency_hz": 1, "prevalence": "occasional"},
                           {"extent": "G", "kind": "RDA", "plus": ""}],
              "seizures": []}
    after = {"background": {"continuity": "burst_suppression", "pdr": "absent"},
             "patterns": [{"extent": "L", "kind": "PD", "plus": "", "location": "left temporal", "frequency_hz": 2, "prevalence": "abundant"},
                          {"extent": "BI", "kind": "PD", "plus": ""}],
             "seizures": [{"start": 10, "end": 70, "kind": "ESz"}, {"start": 100, "end": 130, "kind": "ESz"}]}
    rows = {r["what"]: (r["before"], r["after"]) for r in changes(before, after)}
    assert rows["Continuity"] == ("Continuous", "Burst suppression / burst attenuation")
    assert rows["Posterior dominant rhythm"] == ("Present", "Absent")
    assert rows["Posterior dominant rhythm frequency"] == ("9 Hz", "Not assessed")
    assert rows["LPD"] == ("left temporal, 1 Hz, occasional", "left temporal, 2 Hz, abundant")
    assert rows["GRDA"] == ("Present", "Not reported")
    assert rows["BIPD"] == ("Not reported", "Present")
    assert rows["Seizures and ictal-interictal patterns"] == ("None logged", "2 ESz (1 min 30 s in all)")
    assert "Symmetry" not in rows
    assert changes(before, before) == []
    assert name_key("Doe, Jane") == name_key("jane DOE")


def test_priors_and_comparison(client):
    h = {"X-CSRF-Token": dev_login(client, "alice", groups=BOTH)}
    icu, emu = _same_patient()
    # The earlier study is listed for the later one, never the other way round.
    assert client.get(f"/api/studies/{emu}/priors").json()["items"] == []
    items = client.get(f"/api/studies/{icu}/priors").json()["items"]
    assert [i["id"] for i in items] == [emu]
    assert items[0]["days_before"] == 10 and items[0]["signed_by"] is None and items[0]["name_differs"] is False
    # An unsigned report on the earlier study is not shown.
    url = f"/api/studies/{emu}/interpretation"
    r = client.put(url, json={"sections": {"impression": "Mild slowing."}, "base_rev": None,
                              "structured": {"background": {"continuity": "continuous"}}}, headers=h)
    assert r.status_code == 200, r.text
    got = client.get(f"/api/studies/{icu}/priors/{emu}").json()
    assert got["report"] is None and got["changes"] == []
    assert client.post(f"{url}/sign", json={"rev": r.json()["report"]["rev"]}, headers=h).status_code == 200
    r = client.put(f"/api/studies/{icu}/interpretation", json={"sections": {"impression": ""}, "base_rev": None,
                   "structured": {"background": {"continuity": "burst_suppression"}}}, headers=h)
    assert r.status_code == 200, r.text
    got = client.get(f"/api/studies/{icu}/priors/{emu}").json()
    assert got["report"]["sections"]["impression"] == "Mild slowing."
    assert got["report"]["signed_by"] and got["comparable"] is True
    assert got["changes"] == [{"what": "Continuity", "before": "Continuous", "after": "Burst suppression / burst attenuation"}]
    assert client.get(f"/api/studies/{icu}/priors").json()["items"][0]["has_findings"] is True
    # Reading the earlier report is audited against that study, with no report text.
    with dbmod.session_factory()() as s:
        ev = [e for e in s.scalars(select(AuditEvent).where(AuditEvent.action == "report.view", AuditEvent.study_id == emu))
              if (e.detail or {}).get("via") == "comparison"]
        assert ev and "Mild" not in str(ev[0].detail)


def test_priors_respect_location_access(client):
    dev_login(client, "alice", groups=BOTH)
    icu, emu = _same_patient()
    dev_login(client, "icu-only", groups=("ov-user", "eeg-icu"))
    assert client.get(f"/api/studies/{icu}/priors").json()["items"] == []
    assert client.get(f"/api/studies/{icu}/priors/{emu}").status_code == 404
    assert client.get(f"/api/studies/{emu}/priors").status_code == 404


def test_same_number_other_name_is_not_a_prior(client):
    dev_login(client, "alice", groups=BOTH)
    icu, emu = _same_patient(names=("Doe, Jane", "Smith, Robert"))
    assert client.get(f"/api/studies/{icu}/priors").json()["items"] == []
    assert client.get(f"/api/studies/{icu}/priors/{emu}").status_code == 404
