"""Automated spike and seizure candidates."""

import time

import numpy as np

from app.detect import detect
from app.formats.base import Patient, Recording

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)


class Synthetic(Recording):
    """Background noise with an alpha rhythm, injected spikes and an optional rhythmic seizure."""

    format_id = "test"
    LABELS = ["Fp1", "F7", "T3", "T5", "O1", "Fp2", "F8", "T4", "T6", "O2", "F3", "C3", "P3", "F4", "C4", "P4", "Fz", "Cz", "Pz"]

    def __init__(self, seconds=180, fs=256, spikes=(), seizure=None, seed=3):
        super().__init__()
        self.sampling_rate = fs
        self.channels = [(lbl, i) for i, lbl in enumerate(self.LABELS)]
        self.patient = Patient()
        self.comments = []
        rng = np.random.default_rng(seed)
        n = int(seconds * fs)
        t = np.arange(n) / fs
        common = np.cumsum(rng.normal(0, 1, n))
        common -= np.convolve(common, np.ones(fs) / fs, mode="same")
        x = np.stack([8 * common + rng.normal(0, 6, n) + 12 * np.sin(2 * np.pi * 10 * t + i) for i in range(len(self.LABELS))])
        for st in spikes:
            w = -160 * np.exp(-((t - st) ** 2) / (2 * 0.012 ** 2))
            x[self.LABELS.index("T3")] += w
            x[self.LABELS.index("T5")] += 0.5 * w
        if seizure:
            s0, s1 = seizure
            m = (t >= s0) & (t < s1)
            for lbl in ("F7", "T3", "T5", "F3", "C3", "P3"):
                x[self.LABELS.index(lbl), m] += 120 * np.sin(2 * np.pi * 4 * t[m])
        self.data = x.astype(np.float32)

    def sample_count(self):
        return self.data.shape[1]

    def read(self, start, n):
        start = max(0, start)
        return self.data[:, start: start + n], start


def test_detector_finds_spikes_and_seizure_and_little_else():
    rec = Synthetic(spikes=(20.0, 61.5, 150.0), seizure=(90.0, 120.0))
    found = detect(rec)
    spikes = [c for c in found if c.kind == "spike"]
    seizures = [c for c in found if c.kind == "seizure"]
    assert [round(c.onset, 1) for c in spikes] == [20.0, 61.5, 150.0]
    assert all("T3-T5" in c.channels or "F7-T3" in c.channels for c in spikes)
    assert len(seizures) == 1 and 86 <= seizures[0].onset <= 92 and 26 <= seizures[0].duration <= 34
    # Left-sided only (in-phase neighbours cancel in bipolar pairs, so the edges of the field show it).
    assert seizures[0].channels and all(c.split("-")[0][-1] in "13579" or c.startswith("Fp1") for c in seizures[0].channels)

    assert detect(Synthetic(seed=9)) == []  # background alone: nothing


def _wait(client, url):
    for _ in range(100):
        r = client.get(url).json()
        if r["run"] and r["run"]["status"] != "running":
            return r
        time.sleep(0.1)
    raise AssertionError("search did not finish")


def test_run_review_and_rerun(client):
    csrf = dev_login(client)
    h = {"X-CSRF-Token": csrf}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/detections"
    assert client.get(url).json() == {"run": None, "items": []}
    r = client.post(f"{url}/run", headers=h)
    assert r.status_code == 202 and r.json()["status"] == "running"
    d = _wait(client, url)
    assert d["run"]["status"] == "done" and d["run"]["progress"] == 1 and d["run"]["started_by"] == "alice"
    sz = [x for x in d["items"] if x["kind"] == "seizure"]
    assert len(sz) == 1 and 115 <= sz[0]["onset"] <= 135  # the sample's seizure is at 120-165 s
    assert all(x["status"] == "candidate" for x in d["items"])

    # Confirm the seizure: a comment appears. Dismiss a spike if there is one.
    r = client.put(f"/api/detections/{sz[0]['id']}", json={"status": "confirmed"}, headers=h).json()
    assert r["detection"]["status"] == "confirmed" and r["annotation"]["category"] == "Possible seizure"
    assert r["annotation"]["text"].startswith("automated candidate confirmed: ")
    assert client.put(f"/api/detections/{sz[0]['id']}", json={"status": "dismissed"}, headers=h).status_code == 409
    comments = client.get(f"/api/studies/{st['id']}/annotations").json()["items"]
    assert any(c["id"] == r["annotation"]["id"] for c in comments)

    # A re-run keeps the decision and does not add the seizure again.
    client.post(f"{url}/run", headers=h)
    d2 = _wait(client, url)
    assert [x["status"] for x in d2["items"] if x["kind"] == "seizure"] == ["confirmed"]

    # Permissions: dev cannot run or review; other locations cannot see.
    csrf_d = dev_login(client, "dev", ["ov-dev", "eeg-icu"])
    assert client.post(f"{url}/run", headers={"X-CSRF-Token": csrf_d}).status_code == 403
    assert client.get(url).status_code == 404
    csrf_e = dev_login(client, "eve", ["ov-user", "eeg-emu"])
    assert client.get(url).status_code == 404
    assert client.put(f"/api/detections/{sz[0]['id']}", json={"status": "dismissed"}, headers={"X-CSRF-Token": csrf_e}).status_code == 404

    dev_login(client, "root", ["ov-admin", "eeg-icu"])
    acts = [e["action"] for e in client.get("/api/admin/audit").json()["items"]]
    assert acts.count("study.detect") == 2 and "study.detection_review" in acts
