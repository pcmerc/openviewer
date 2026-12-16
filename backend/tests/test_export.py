"""EDF+ export of a segment, and the printable report data."""

import numpy as np

from app.formats import open_recording

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def _export(client, study_id, **params):
    return client.get(f"/api/studies/{study_id}/export.edf", params=params)


def _read_back(tmp_path, content):
    path = tmp_path / "out.edf"
    path.write_bytes(content)
    return open_recording(str(path), lambda p: True), content


def test_export_round_trip_anonymized(client, study_root, tmp_path):
    csrf = dev_login(client)
    st = first_study(client)
    client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 12.5, "duration": 2, "category": "Spike", "text": "L temporal"},
                headers={"X-CSRF-Token": csrf})
    r = _export(client, st["id"], start=10, duration=20)
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"] == f'attachment; filename="openviewer-{st["id"][:8]}-10s.edf"'
    assert int(r.headers["content-length"]) == len(r.content)

    out, raw = _read_back(tmp_path, r.content)
    assert raw[8:88].strip() == b"X X X X" and raw[88:168].strip() == b"Startdate X X X X"
    assert raw[168:184] == b"01.01.8500.00.00" and raw[192:197] == b"EDF+C"
    assert b"Alpha" not in raw and b"SYNTH" not in raw

    src = open_recording(str(study_root / "icu" / "alpha.lay"), lambda p: True)
    assert out.sampling_rate == src.sampling_rate and len(out.channels) == len(src.channels)
    assert out.sample_count() == 20 * src.sampling_rate
    a, _ = src.read(int(10 * src.sampling_rate), out.sample_count())
    b, _ = out.read(0, out.sample_count())
    # Quantized to 16 bits over each channel's range: within one step.
    for (_, ia), (_, ib) in zip(src.channels, out.channels):
        step = (a[ia].max() - a[ia].min() + 2) / 65535
        assert np.abs(a[ia] - b[ib]).max() <= step + 1e-3
    notes = {c.text: (c.time, c.duration) for c in out.comments}
    assert notes["Spike: L temporal"] == (2.5, 2.0)  # relative to the segment start


def test_export_identified_and_without_comments(client, tmp_path):
    csrf = dev_login(client)
    st = first_study(client)
    client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 6, "text": "note"}, headers={"X-CSRF-Token": csrf})
    r = _export(client, st["id"], start=5, duration=3, anonymize="false", comments="false")
    assert r.status_code == 200
    out, raw = _read_back(tmp_path, r.content)
    assert raw[8:88].startswith(b"SYNTH-ALPHA ")
    assert raw[168:184] == b"15.12.2609.00.05"  # start date and time of the segment
    assert out.comments == []


def test_export_limits_and_access(client, monkeypatch):
    csrf = dev_login(client)
    st = first_study(client)
    assert _export(client, st["id"], start=0, duration=7201).status_code == 422
    assert _export(client, st["id"], start=10_000, duration=10).status_code == 422
    assert _export(client, st["id"], start=0).status_code == 422  # duration is required
    dev_login(client, "dev", ["ov-dev", "eeg-icu"])
    assert _export(client, st["id"], start=0, duration=5).status_code == 403
    dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert _export(client, st["id"], start=0, duration=5).status_code == 404

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    assert _export(client, st["id"], start=1, duration=5).status_code == 200
    [ev] = client.get("/api/admin/audit", params={"action": "study.export"}).json()["items"]
    assert ev["study_id"] == st["id"]
    assert ev["detail"] == {"format": "edf", "start": 1.0, "duration": 5.0, "anonymized": True, "comments": True}


def test_report(client):
    csrf = dev_login(client)
    st = first_study(client)
    client.post(f"/api/studies/{st['id']}/annotations", json={"onset": 30, "category": "Seizure", "text": "onset"},
                headers={"X-CSRF-Token": csrf})
    r = client.get(f"/api/studies/{st['id']}/report").json()
    assert r["patient"]["id"] == "SYNTH-ALPHA" and r["generated_by"] == "alice"
    assert [a["text"] for a in r["annotations"]] == ["Recording start (synthetic)", "onset"]
    assert r["review"]["state"] == "new" and "Fp1" in r["channels"]
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    assert client.get("/api/admin/audit", params={"action": "study.report"}).json()["items"]


def test_snapshot_is_audited(client):
    csrf = dev_login(client)
    st = first_study(client)
    url = f"/api/studies/{st['id']}/snapshot"
    assert client.post(url, json={"action": "print", "identified": True}).status_code == 403  # CSRF required
    assert client.post(url, json={"action": "print", "identified": True}, headers={"X-CSRF-Token": csrf}).status_code == 204
    assert client.post(url, json={"action": "share", "identified": True}, headers={"X-CSRF-Token": csrf}).status_code == 422
    csrf_x = dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.post(url, json={"action": "download", "identified": False}, headers={"X-CSRF-Token": csrf_x}).status_code == 404
    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    events = client.get("/api/admin/audit", params={"action": "study.snapshot"}).json()["items"]
    assert [e["detail"] for e in events] == [{"action": "print", "identified": True}]
