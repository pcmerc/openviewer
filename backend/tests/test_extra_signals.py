"""EDF/BDF signals recorded at another rate than the EEG (SpO2, respiration)."""

from __future__ import annotations

import base64
import os
import subprocess
import sys

import numpy as np
import pytest

from .conftest import scan
from .test_api import client, dev_login  # noqa: F401

TOOL = os.path.join(os.path.dirname(__file__), "..", "tools", "make_sample_study.py")


def _make(outdir, name: str, fmt: str = "edf", extras: bool = True) -> str:
    cmd = [sys.executable, TOOL, str(outdir), "--name", name, "--minutes", "1", "--format", fmt]
    subprocess.run(cmd + (["--extras"] if extras else []), check=True)
    return str(outdir / f"{name}.{fmt}")


@pytest.mark.parametrize("fmt", ["edf", "bdf"])
def test_reader_keeps_signals_at_other_rates(tmp_path, fmt):
    from app.formats import open_recording

    rec = open_recording(_make(tmp_path, "multi", fmt), lambda p: True)
    # The EEG is unchanged by the two signals written after it.
    assert rec.sampling_rate == 256 and len(rec.channels) == 20 and rec.sample_count() == 60 * 256
    assert [(e.label, e.unit, e.rate) for e in rec.extra] == [("SpO2", "%", 1.0), ("Resp chest", "au", 32.0)]

    spo2, first = rec.read_extra(0, 0, 60)
    assert first == 0 and spo2.shape == (60,)
    # In its own unit: about 97 %, dipping towards 88 % around 20 s.
    assert 95 < np.median(spo2) < 99 and 86 < spo2[20] < 91
    resp, first = rec.read_extra(1, 32 * 10 - 5, 20)  # across a record boundary
    assert first == 315 and resp.shape == (20,) and np.abs(resp).max() < 60
    whole, _ = rec.read_extra(1, 0, 60 * 32)
    assert np.allclose(whole[315:335], resp)
    # 15 breaths a minute: the spectrum peaks at 0.25 Hz.
    f = np.fft.rfftfreq(whole.size, 1 / 32)
    assert abs(f[np.argmax(np.abs(np.fft.rfft(whole - whole.mean())))] - 0.25) < 0.02
    # Past the end: clipped, never an error.
    tail, first = rec.read_extra(0, 58, 10)
    assert first == 58 and tail.shape == (2,)
    assert rec.read_extra(0, 500, 10)[0].shape == (0,)

    plain = open_recording(_make(tmp_path, "plain", fmt, extras=False), lambda p: True)
    assert plain.extra == []


def test_windows_tile_without_gaps():
    from app.eeg import render_extra
    from app.formats.base import ExtraSignal, Recording

    class Fake(Recording):
        sampling_rate = 256.0
        channels = []

        def __init__(self):
            super().__init__()
            self.extra = [ExtraSignal("slow", "", 0.3), ExtraSignal("fast", "mV", 1000.0)]

        def sample_count(self):
            return 0

        def read(self, a, n):
            raise NotImplementedError

        def read_extra(self, k, start, n):
            return np.arange(start, start + n, dtype=np.float32), start

    rec = Fake()
    seen = []
    for k in range(6):  # 10 s windows over a minute
        slow, fast = render_extra(rec, k * 10.0, 10.0, 4000)
        # One sample more than the window holds, so a line reaches the next window.
        seen.append((slow["start_sample"], slow["n_samples"] - 1))
        assert fast["decimated"] and fast["points"] == 4000 and fast["n_samples"] == 10_001
    assert [s for s, _ in seen] == [0, 3, 6, 9, 12, 15] and sum(n for _, n in seen) == 18  # 60 s at 0.3 Hz
    # A header that claims an absurd rate is not read.
    rec.extra = [ExtraSignal("huge", "", 1e9)]
    assert render_extra(rec, 0.0, 10.0, 4000)[0]["n_samples"] == 0


def test_extra_signals_in_the_api(client, study_root):
    _make(study_root / "icu", "multi")
    csrf = dev_login(client)
    scan(client)
    st = next(s for s in client.get("/api/studies").json()["items"] if s["patient_name"] == "Multi Test")
    detail = client.get(f"/api/studies/{st['id']}").json()
    assert detail["extra_signals"] == [{"label": "SpO2", "unit": "%", "rate": 1.0}, {"label": "Resp chest", "unit": "au", "rate": 32.0}]
    assert len(detail["channels"]) == 20

    w = client.get(f"/api/studies/{st['id']}/data?start=10&duration=10&montage=referential").json()
    assert len(w["labels"]) == 20 and "SpO2" not in w["labels"]
    spo2, resp = w["extra"]
    assert (spo2["label"], spo2["unit"], spo2["rate"], spo2["start_sample"], spo2["n_samples"], spo2["decimated"]) == ("SpO2", "%", 1.0, 10, 11, False)
    values = np.frombuffer(base64.b64decode(spo2["data"]), dtype="<f4")
    assert values.shape == (11,) and 85 < values.min() and values.max() <= 100
    assert (resp["start_sample"], resp["n_samples"], resp["points"]) == (320, 321, 321)
    # Decimated like the EEG when there are more samples than points asked for.
    small = client.get(f"/api/studies/{st['id']}/data?start=0&duration=30&montage=referential&max_points=100").json()
    assert small["extra"][1]["decimated"] and small["extra"][1]["points"] == 100
    # A recording without such signals says so with an empty list.
    other = next(s for s in client.get("/api/studies").json()["items"] if s["patient_name"] != "Multi Test")
    assert client.get(f"/api/studies/{other['id']}").json()["extra_signals"] == []
    assert client.get(f"/api/studies/{other['id']}/data?start=0&duration=5").json()["extra"] == []
