"""Comments that are about particular channels."""

from __future__ import annotations

from .conftest import scan
from .test_api import client, dev_login, first_study  # noqa: F401


def test_channel_marks_roundtrip(client, study_root):
    csrf = dev_login(client)
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"

    r = client.post(url, json={"onset": 12.5, "category": "Spike", "text": "phase reversal",
                               "channels": ["F7-T3", " T3-T5 ", "F7-T3", ""]}, headers=h)
    assert r.status_code == 201, r.text
    a = r.json()["annotation"]
    # Trimmed, no repeats, no empty names; the order given is kept.
    assert a["channels"] == ["F7-T3", "T3-T5"]
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"12.500,0.000,0,100,Spike: phase reversal [F7-T3, T3-T5]\r\n" in lay

    # A rescan keeps it as our comment, with its channels, and does not read the line back as a file comment.
    scan(client)
    items = client.get(url).json()["items"]
    assert len(items) == 2
    mine = next(x for x in items if x["origin"] == "app")
    assert mine["channels"] == ["F7-T3", "T3-T5"] and mine["text"] == "phase reversal"
    other = next(x for x in items if x["origin"] == "file")
    assert other["channels"] == []

    # Leaving channels out of an edit keeps them; an empty list clears them.
    r = client.patch(f"/api/annotations/{a['id']}", json={"text": "confirmed"}, headers=h)
    assert r.json()["annotation"]["channels"] == ["F7-T3", "T3-T5"]
    assert b"Spike: confirmed [F7-T3, T3-T5]\r\n" in (study_root / "icu" / "alpha.lay").read_bytes()
    r = client.patch(f"/api/annotations/{a['id']}", json={"channels": ["Fp1-F7"]}, headers=h)
    assert r.json()["annotation"]["channels"] == ["Fp1-F7"]
    assert b"Spike: confirmed [Fp1-F7]\r\n" in (study_root / "icu" / "alpha.lay").read_bytes()
    r = client.patch(f"/api/annotations/{a['id']}", json={"channels": []}, headers=h)
    assert r.json()["annotation"]["channels"] == []
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"Spike: confirmed\r\n" in lay and b"[Fp1-F7]" not in lay

    # A mark with channels and nothing else is still not a comment.
    assert client.post(url, json={"onset": 1, "channels": ["C3-P3"]}, headers=h).status_code == 422


def test_channel_labels_are_cleaned_and_limited(client, study_root):
    csrf = dev_login(client)
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/annotations"

    # Nothing in a label can break the one-line study file format or the bracket list.
    r = client.post(url, json={"onset": 3, "text": "x", "channels": ["F3\r\n9.0,0,0,100,injected", "A[1],B"]}, headers=h)
    assert r.status_code == 201
    assert r.json()["annotation"]["channels"] == ["F3 9.0 0 0 100 injected", "A 1 B"]
    lay = (study_root / "icu" / "alpha.lay").read_bytes()
    assert b"\r\n9.0,0,0,100,injected" not in lay
    assert b"3.000,0.000,0,100,x [F3 9.0 0 0 100 injected, A 1 B]\r\n" in lay

    assert client.post(url, json={"onset": 3, "text": "x", "channels": ["x" * 41]}, headers=h).status_code == 422
    assert client.post(url, json={"onset": 3, "text": "x", "channels": [f"c{i}" for i in range(65)]}, headers=h).status_code == 422
    assert client.post(url, json={"onset": 3, "text": "x", "channels": "F3"}, headers=h).status_code == 422


def test_channels_in_export_search_and_report(client):
    csrf = dev_login(client)
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    sid = st["id"]
    r = client.post(f"/api/studies/{sid}/annotations",
                    json={"onset": 20, "category": "Sharp wave", "text": "zebrafinch", "channels": ["T4-T6"]}, headers=h)
    assert r.status_code == 201

    edf = client.get(f"/api/studies/{sid}/export.edf?start=0&duration=30").content
    assert b"Sharp wave: zebrafinch [T4-T6]" in edf

    hits = client.post("/api/search", json={"q": "zebrafinch"}, headers=h).json()["items"][0]["hits"]
    assert hits[0]["kind"] == "comment" and hits[0]["channels"] == ["T4-T6"]

    rep = client.get(f"/api/studies/{sid}/report").json()
    assert [a["channels"] for a in rep["annotations"] if a["text"] == "zebrafinch"] == [["T4-T6"]]
