from app import protocol
from app.protocol import classify, summarize

from .test_api import client, dev_login, first_study  # noqa: F401


def test_classify_reserved_and_file_wording():
    assert classify("Hyperventilation", "Start") == ("hv", "start")
    assert classify("Hyperventilation", "End") == ("hv", "end")
    assert classify("Photic stimulation", "10 Hz") == ("photic", 10.0)
    assert classify("Photic stimulation", "End") == ("photic", None)
    assert classify("Eyes closed", "") == ("eyes", "closed")
    assert classify("Sleep stage", "N2") == ("stage", "N2")
    # Technologist wording in file comments (no category)
    assert classify("", "HV start") == ("hv", "start")
    assert classify("", "End of hyperventilation") == ("hv", "end")
    assert classify("", "Post HV 1 min") == ("hv", "end")
    assert classify("", "Photic 6Hz") == ("photic", 6.0)
    assert classify("", "Photic off") == ("photic", None)
    assert classify("", "Eyes Open") == ("eyes", "open")
    assert classify("", "Stage II") == ("stage", "N2")
    assert classify("", "Drowsy") == ("stage", "N1")
    assert classify("", "REM") == ("stage", "REM")
    # Not protocol marks
    assert classify("", "REM artifact") is None
    assert classify("", "2 spikes") is None
    assert classify("", "Patient says the HV made her dizzy") is None
    assert classify("Seizure", "HV start") is None


def test_summarize_stretches_and_text():
    out = summarize([
        (60, 0, "Hyperventilation", "Start"),
        (240, 0, "Hyperventilation", "End"),
        (300, 0, "Photic stimulation", "5 Hz"),
        (310, 0, "Photic stimulation", "10 Hz"),
        (320, 0, "Photic stimulation", "20 Hz"),
        (330, 0, "Photic stimulation", "End"),
        (20, 0, "Eyes closed", ""),
        (30, 0, "Eyes open", ""),
        (0, 0, "Sleep stage", "Awake"),
        (400, 0, "Sleep stage", "N1"),
        (460, 0, "Sleep stage", "N2"),
        (580, 0, "Sleep stage", "Awake"),
    ], 600)
    assert out["hv"] == [{"start": 60, "end": 240, "open": False}]
    assert [(p["start"], p["end"], p["rate"]) for p in out["photic"]] == [(300, 310, 5.0), (310, 320, 10.0), (320, 330, 20.0)]
    assert [s["stage"] for s in out["stages"]] == ["Awake", "N1", "N2", "Awake"]
    assert out["stage_seconds"]["N2"] == 120
    assert out["stage_seconds"]["Awake"] == 420
    t = out["text"]
    assert "Hyperventilation was performed for 3 min." in t
    assert "5 to 20 Hz (5, 10, 20 Hz)" in t
    assert "Eye opening and eye closure were tested." in t
    assert "N2 sleep (2 min)" in t


def test_summarize_open_and_empty():
    assert summarize([], 600)["text"] == ""
    out = summarize([(100, 0, "", "HV start"), (500, 30, "Photic stimulation", "")], 600)
    assert out["hv"] == [{"start": 100, "end": 100 + protocol.OPEN_HV_SECONDS, "open": True}]
    assert "end was not marked" in out["text"]
    assert out["photic"] == [{"start": 500, "end": 530, "rate": None, "open": False}]


def test_protocol_marks_api(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    sid = first_study(client)["id"]
    for onset, cat, text in [(10, "Hyperventilation", "Start"), (70, "Hyperventilation", "End"), (90, "Sleep stage", "N2")]:
        r = client.post(f"/api/studies/{sid}/annotations", json={"onset": onset, "duration": 0, "category": cat, "text": text}, headers=h)
        assert r.status_code == 201, r.text
    # Still refuses a category that is neither in the list nor reserved
    r = client.post(f"/api/studies/{sid}/annotations", json={"onset": 5, "duration": 0, "category": "Made up", "text": ""}, headers=h)
    assert r.status_code == 422
    out = client.get(f"/api/studies/{sid}/protocol").json()
    assert out["hv"] == [{"start": 10, "end": 70, "open": False}]
    assert out["stages"][0]["stage"] == "N2" and out["stages"][0]["start"] == 90
    assert "Sleep stage" in out["categories"]
    # The reserved categories stay out of the general pick list
    assert "Hyperventilation" not in client.get(f"/api/studies/{sid}").json()["categories"]


def test_protocol_needs_access(client):
    dev_login(client, "alice")
    sid = first_study(client)["id"]
    dev_login(client, "mallory", groups=("ov-user",))
    assert client.get(f"/api/studies/{sid}/protocol").status_code == 404


def test_repeated_start_is_one_period():
    out = summarize([(30, 0, "", "HV start"), (31, 0, "Hyperventilation", "Start"), (210, 0, "Hyperventilation", "End")], 600)
    assert out["hv"] == [{"start": 30, "end": 210, "open": False}]
