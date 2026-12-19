"""Artifact reduction: what it takes out, and what it must leave alone.

Everything here is synthetic: a background EEG from the sample generator,
with artifacts and cerebral patterns of known shape added to it, so the
result can be compared with what went in.
"""

from __future__ import annotations

import base64
import importlib.util
import os

import numpy as np
import pytest
from scipy import signal as sps

from app import artifact
from app.formats.base import Recording

from .test_api import client, dev_login, first_study  # noqa: F401

_spec = importlib.util.spec_from_file_location(
    "make_sample_study", os.path.join(os.path.dirname(__file__), "..", "tools", "make_sample_study.py"))
mk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mk)

FS = 256
SECONDS = 60
LABELS = mk.CHANNELS
IX = {c: i for i, c in enumerate(LABELS)}
EEG = [i for i, c in enumerate(LABELS) if c != "ECG"]
T = np.arange(FS * SECONDS) / FS


class Arr(Recording):
    def __init__(self, data: np.ndarray, labels=LABELS, fs: float = FS) -> None:
        super().__init__()
        self.data = data.astype(np.float32)
        self.sampling_rate = float(fs)
        self.channels = [(label, i) for i, label in enumerate(labels)]

    def sample_count(self) -> int:
        return self.data.shape[1]

    def read(self, start: int, n: int):
        start = max(0, min(int(start), self.data.shape[1]))
        return self.data[:, start: start + int(n)], start


@pytest.fixture(scope="module")
def background() -> np.ndarray:
    return mk.synth(FS, 0.0, SECONDS, (1e9, 1e9 + 1), np.random.default_rng(3))  # no seizure


def _bumps(times, width):
    return sum(np.exp(-((T - t0) ** 2) / (2 * width ** 2)) for t0 in times)


def _field(pattern: dict[str, float], wave: np.ndarray) -> np.ndarray:
    x = np.zeros((len(LABELS), T.size))
    for ch, gain in pattern.items():
        x[IX[ch]] = gain * wave
    return x


def blinks() -> np.ndarray:
    field = {"Fp1": 1, "Fp2": 1, "F3": .35, "F4": .35, "Fz": .4, "F7": .3, "F8": .3, "C3": .08, "C4": .08, "Cz": .1}
    return _field(field, -180 * _bumps([3.2, 7.9, 11.5, 18.0, 24.4, 29.3, 33.1, 41.7, 47.2, 52.9, 57.0], 0.09))


def muscle() -> np.ndarray:
    rng = np.random.default_rng(11)
    sos = sps.butter(2, [20, 110], btype="bandpass", fs=FS, output="sos")
    on = ((T > 10) & (T < 16)) | ((T > 35) & (T < 44))
    x = np.zeros((len(LABELS), T.size))
    for ch, gain in {"T3": 1, "F7": .8, "T5": .5, "T4": .9, "F8": .6}.items():
        x[IX[ch]] = 45 * gain * sps.sosfilt(sos, rng.normal(size=T.size)) * on
    return x


def heartbeat(background: np.ndarray) -> np.ndarray:
    x = np.zeros_like(background)
    for ch in LABELS:
        if ch != "ECG":
            x[IX[ch]] = (0.06 - 0.025 * mk.POS[ch][0]) * background[IX["ECG"]]  # larger on the left
    return x


SPIKE_TIMES = [4.3, 9.1, 15.6, 22.2, 27.7, 31.9, 36.4, 44.8, 51.3, 56.6]


def _spike_wave() -> np.ndarray:
    return 110 * (-_bumps(SPIKE_TIMES, 0.018) + 0.4 * _bumps([t0 + 0.12 for t0 in SPIKE_TIMES], 0.07))


def cerebral(kind: str) -> np.ndarray:
    if kind == "seizure":  # 3 Hz spike and wave, left temporal, building up
        on = (T >= 20) & (T < 50)
        phase = 2 * np.pi * 3 * T
        wave = np.clip((T - 20) / 10, 0, 1) * on * 90 * (np.sin(phase) + 2.4 * np.maximum(0, np.sin(phase)) ** 12)
        return _field(mk.SEIZURE_FIELD, wave)
    if kind == "spikes":  # left temporal spikes with a small field
        return _field({"T3": 1, "F7": .45, "T5": .4, "C3": .2}, _spike_wave())
    if kind == "one-electrode spikes":
        return _field({"T3": 1}, _spike_wave())
    if kind == "frontal slow":  # frontal intermittent rhythmic delta: slow and frontal, like a blink, but a rhythm
        runs = sum(np.clip(np.minimum(T - a, b - T), 0, 1) for a, b in [(6, 10), (19, 24), (33, 37), (48, 53)])
        field = {"Fp1": 1, "Fp2": 1, "F3": .85, "F4": .85, "Fz": .9, "F7": .6, "F8": .6, "C3": .4, "C4": .4, "Cz": .45}
        return _field(field, 70 * runs * np.sin(2 * np.pi * 2.2 * T))
    if kind == "fast rhythm":  # 30 Hz, left temporal, as at the start of a seizure: fast, like muscle, but a rhythm
        return _field({"T3": 1, "F7": .7, "T5": .6, "C3": .5}, 30 * np.sin(2 * np.pi * 30 * T) * ((T > 20) & (T < 30)))
    raise AssertionError(kind)


def _hp(x: np.ndarray) -> np.ndarray:
    return sps.sosfiltfilt(sps.butter(2, 1.0, btype="highpass", fs=FS, output="sos"), x, axis=1)


def _run(data: np.ndarray):
    artifact._cache.clear()
    rec = Arr(data)
    return artifact.reduce(rec, rec.data, 0)


def test_clean_eeg_is_left_alone(background):
    out, kinds = _run(background)
    assert kinds == [] and np.array_equal(out, background.astype(np.float32))


@pytest.mark.parametrize("name,least", [("eye", 0.95), ("muscle", 0.85), ("ecg", 0.7)])
def test_each_kind_of_artifact_is_reduced(background, name, least):
    art = {"eye": blinks, "muscle": muscle, "ecg": lambda: heartbeat(background)}[name]()
    out, kinds = _run(background + art)
    assert kinds == [name]
    left = _hp(out[EEG] - background[EEG])
    removed = 1 - (left ** 2).sum() / (_hp(art[EEG]) ** 2).sum()
    assert removed > least, removed
    # The ECG channel itself is never changed.
    assert np.array_equal(out[IX["ECG"]], (background + art)[IX["ECG"]].astype(np.float32))


@pytest.mark.parametrize("pattern", ["seizure", "spikes", "one-electrode spikes", "frontal slow", "fast rhythm"])
def test_cerebral_patterns_are_kept(background, pattern):
    brain = cerebral(pattern)
    want = _hp(brain[EEG])

    def lost(out):  # the share of the pattern that went missing
        return -(_hp(out[EEG] - (background + brain)[EEG]) * want).sum() / (want ** 2).sum()

    # On its own, the pattern is not taken for artifact at all.
    out, kinds = _run(background + brain)
    assert kinds == [] and abs(lost(out)) < 1e-6
    # Under eye movement, muscle and heartbeat together, nearly all of it is still there.
    out, kinds = _run(background + brain + blinks() + muscle() + heartbeat(background))
    assert kinds == ["eye", "muscle", "ecg"]
    assert lost(out) < 0.08, lost(out)


def test_an_electrode_pop_is_left_in(background):
    # Deliberately: it cannot be told from a spike seen at one electrode.
    pop = _field({"P4": 1}, sum(250 * np.exp(-(T - t0) / 0.25) * (T >= t0) for t0 in (21.0, 38.5)))
    out, kinds = _run(background + pop)
    assert kinds == [] and np.array_equal(out, (background + pop).astype(np.float32))


def test_result_does_not_depend_on_the_page(background):
    data = background + blinks() + muscle()
    whole, _ = _run(data)
    rec = Arr(data)
    for start, seconds in [(0, 10), (10, 10), (23, 7), (37.5, 15), (50, 10)]:
        a, n = int(start * FS), int(seconds * FS)
        part, _ = artifact.reduce(rec, rec.data[:, a: a + n], a)
        assert np.allclose(part, whole[:, a: a + n], atol=1e-3)
    # No step where blocks meet (10 s, 20 s, ...): the artifact estimate is continuous there.
    removed = data.astype(np.float32) - whole
    jumps = np.abs(np.diff(removed[IX["Fp1"]]))
    edges = [k * 10 * FS - 1 for k in range(1, 6)]
    assert jumps[edges].max() < 4 * np.percentile(jumps, 99) + 1.0


def test_needs_enough_channels_and_data(background):
    few = ["Fp1", "F7", "T3", "Fp2", "F8", "T4", "ECG"]
    rec = Arr(background[[IX[c] for c in few]], few)
    assert not artifact.available(rec)
    out, kinds = artifact.reduce(rec, rec.data, 0)
    assert kinds == [] and out is rec.data
    # A stretch too short to separate (the first seconds of a recording in progress) comes back as recorded.
    artifact._cache.clear()
    short = Arr((background + blinks())[:, : 4 * FS])
    out, kinds = artifact.reduce(short, short.data, 0)
    assert kinds == [] and np.array_equal(out, short.data)
    # Flat channels (electrodes not connected) are ignored rather than breaking the separation.
    artifact._cache.clear()
    flat = background + blinks()
    flat[[IX["O1"], IX["O2"]]] = 0
    out, kinds = artifact.reduce(Arr(flat), flat.astype(np.float32), 0)
    assert kinds == ["eye"] and not out[IX["O1"]].any()


def test_recordings_at_a_higher_rate(background):
    fs = 1024
    data = sps.resample_poly(background + blinks(), 4, 1, axis=1)
    artifact._cache.clear()
    rec = Arr(data, fs=fs)
    out, kinds = artifact.reduce(rec, rec.data, 0)
    clean = sps.resample_poly(background, 4, 1, axis=1)
    art = sps.resample_poly(blinks(), 4, 1, axis=1)
    hp = lambda x: sps.sosfiltfilt(sps.butter(2, 1.0, btype="highpass", fs=fs, output="sos"), x, axis=1)  # noqa: E731
    assert kinds == ["eye"]
    assert 1 - (hp(out[EEG] - clean[EEG]) ** 2).sum() / (hp(art[EEG]) ** 2).sum() > 0.95


def _window(client, sid: str, **params) -> tuple[dict, np.ndarray]:
    r = client.get(f"/api/studies/{sid}/data", params={"start": 120, "duration": 10, "montage": "referential", **params})
    assert r.status_code == 200, r.text
    w = r.json()
    return w, np.frombuffer(base64.b64decode(w["data"]), dtype="<f4").reshape(len(w["labels"]), w["points"])


def test_artifact_reduction_in_the_api(client):
    dev_login(client)
    st = first_study(client)
    detail = client.get(f"/api/studies/{st['id']}").json()
    assert detail["artifact_reduction"] == {"available": True, "ecg": True, "min_channels": 8}

    plain, x0 = _window(client, st["id"])
    assert plain["ar"] is None
    w, x1 = _window(client, st["id"], ar="true")
    assert w["ar"]["applied"] is True and set(w["ar"]["kinds"]) <= {"eye", "muscle", "ecg"}
    assert w["labels"] == plain["labels"] and x1.shape == x0.shape
    # The ECG channel is the last one and is never touched; asking again gives the same answer.
    assert np.array_equal(x1[-1], x0[-1])
    assert np.array_equal(_window(client, st["id"], ar="true")[1], x1)
    # The same cleaned signal under another montage and with filters.
    w2, _ = _window(client, st["id"], ar="true", montage="double_banana", lff=1, hff=70)
    assert w2["ar"]["applied"] is True
