"""Spectrum and scalp-map analysis of a stretch of EEG."""

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


def test_spectrum_finds_the_alpha_rhythm(client):
    dev_login(client)
    st = first_study(client)
    r = client.get(f"/api/studies/{st['id']}/spectrum", params={"start": 10, "duration": 20, "montage": "double_banana", "notch": 60})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["freqs"][0] == 0.5 and d["freqs"][-1] <= 50 and abs(d["duration"] - 20) < 0.01
    occ = next(c for c in d["channels"] if c["label"] == "T5-O1")
    # The synthetic posterior dominant rhythm is 9.8 Hz.
    assert 9 <= occ["peak_hz"] <= 10.5
    assert occ["relative"]["alpha"] > occ["relative"]["beta"]
    assert len(occ["psd"]) == len(d["freqs"])

    url = f"/api/studies/{st['id']}/spectrum"
    assert client.get(url, params={"start": 0, "duration": 0.5}).status_code == 422
    assert client.get(url, params={"start": 0, "duration": 600}).status_code == 422
    assert client.get(url, params={"start": 0, "duration": 5, "montage": "nope"}).status_code == 422
    dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.get(url, params={"start": 0, "duration": 5}).status_code == 404


def test_scalp_maps(client):
    dev_login(client)
    st = first_study(client)
    url = f"/api/studies/{st['id']}/map"
    v = client.get(url, params={"mode": "voltage", "t": 30, "lff": 1, "hff": 70}).json()
    names = {e["name"] for e in v["electrodes"]}
    assert {"FP1", "O2", "CZ"} <= names and "ECG" not in names and v["unit"] == "µV"
    assert abs(sum(e["value"] for e in v["electrodes"])) < 1.0  # average reference sums to ~0

    pw = client.get(url, params={"mode": "power", "start": 10, "duration": 20, "band": "alpha"}).json()
    by = {e["name"]: e["value"] for e in pw["electrodes"]}
    assert by["O1"] > by["FP1"] and pw["unit"] == "µV²"  # alpha is posterior
    assert client.get(url, params={"mode": "power", "band": "gamma"}).status_code == 422
    assert client.get(url, params={"mode": "nope"}).status_code == 422
