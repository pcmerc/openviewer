"""Candidate spike and seizure detection: a screening aid for the reader.

Simple, transparent rules rather than a trained model, so a reader can see
why something was flagged. Candidates are never shown as findings: a reader
confirms (which adds a comment) or dismisses each one. Not validated for
clinical diagnosis.

Spikes: sharp transients on 1-40 Hz filtered bipolar (or average-reference)
channels that stand out from the channel's own background (robust z-score of
the peak's prominence), 10-100 ms wide at half height, seen on at least two
channels within 100 ms, at least one of them far above it.

Seizures: runs of at least 10 s of 2 s epochs where several channels show
both a large rise in line length over their own median and rhythmic activity
(a dominant spectral peak between 1 and 20 Hz).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
from scipy import signal as sps

from .eeg import Derivation, apply_montage, build_montage, is_eeg
from .formats import Recording
from .limits import MAX_DETECTION_VALUES, TooMuchData

VERSION = 1  # bump when the rules change, so old runs can be told apart
BLOCK_S = 60.0
PAD_S = 2.0
EPOCH_S = 2.0
MAX_SPIKES = 1000

SPIKE_Z = 5.0  # per channel: prominence over the channel's robust background spread
SPIKE_GROUP_Z = 10.0  # the strongest channel of a candidate
SPIKE_MIN_UV = 30.0
SPIKE_WIDTH_S = (0.010, 0.100)  # at half prominence
SPIKE_GROUP_S = 0.10
SPIKE_MERGE_S = 0.25

SZ_LL_RATIO = 2.5
SZ_RHYTHM = 0.30
SZ_MIN_S = 10.0


@dataclass
class Candidate:
    kind: str  # spike | seizure
    onset: float
    duration: float
    channels: list[str]
    score: float


@dataclass
class _Acc:
    spikes: list[tuple[float, int, float]] = field(default_factory=list)  # (time, channel, z)
    ll: list[np.ndarray] = field(default_factory=list)  # per epoch: line length per channel
    rhythm: list[np.ndarray] = field(default_factory=list)  # per epoch: peak power fraction per channel


def _derivations(rec: Recording) -> list[Derivation]:
    bip = [d for d in build_montage(rec, "double_banana") if d.minus is not None and d.minus >= 0]
    if len(bip) >= 4:
        return bip
    return [d for d in build_montage(rec, "average") if d.minus == -1]


def detect(rec: Recording, progress: Callable[[float], None] | None = None) -> list[Candidate]:
    fs = rec.sampling_rate
    derivs = _derivations(rec)
    total = rec.sample_count()
    if not derivs or fs < 100 or total < EPOCH_S * fs:
        return []
    if total / fs * rec.values_per_second > MAX_DETECTION_VALUES:
        raise TooMuchData("this recording is too large to search")
    labels = [d.label for d in derivs]
    sos_spk = sps.butter(4, [1.0, min(40.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos")
    sos_ll = sps.butter(4, [1.0, min(30.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos")
    acc = _Acc()
    block, pad, ep = int(BLOCK_S * fs), int(PAD_S * fs), int(EPOCH_S * fs)
    width = (SPIKE_WIDTH_S[0] * fs, SPIKE_WIDTH_S[1] * fs)
    start = 0
    while start < total:
        n = min(block, total - start)
        n -= n % ep if n >= ep else 0
        if n < ep:
            break
        first = max(0, start - pad)
        raw, got = rec.read(first, n + (start - first) + pad)
        x = apply_montage(rec, raw, derivs).astype(np.float64)
        lead = start - got
        ys = sps.sosfiltfilt(sos_spk, x, axis=1)[:, lead: lead + n]
        yl = sps.sosfiltfilt(sos_ll, x, axis=1)[:, lead: lead + n]
        _spikes(ys, start, fs, width, acc)
        _epochs(yl, fs, ep, acc)
        start += n
        if progress:
            progress(min(1.0, start / total))
    seizures = _seizures(acc, labels)
    spikes = _group_spikes(acc, labels, fs, seizures)
    return sorted(seizures + spikes, key=lambda c: c.onset)


def _spikes(y: np.ndarray, start: int, fs: float, width: tuple[float, float], acc: _Acc) -> None:
    for c in range(y.shape[0]):
        s = y[c]
        spread = 1.4826 * np.median(np.abs(s - np.median(s))) + 1e-6
        floor = max(SPIKE_Z * spread, SPIKE_MIN_UV)
        for sign in (1, -1):
            peaks, props = sps.find_peaks(sign * s, prominence=floor, width=width, rel_height=0.5)
            for pk, prom in zip(peaks, props["prominences"]):
                acc.spikes.append(((start + pk) / fs, c, float(prom / spread)))


def _epochs(y: np.ndarray, fs: float, ep: int, acc: _Acc) -> None:
    k = y.shape[1] // ep
    if not k:
        return
    seg = y[:, : k * ep].reshape(y.shape[0], k, ep)
    ll = np.abs(np.diff(seg, axis=2)).mean(axis=2)  # (channels, epochs)
    spec = np.abs(np.fft.rfft(seg * np.hanning(ep), axis=2)) ** 2
    f = np.fft.rfftfreq(ep, 1 / fs)
    band = (f >= 1.0) & (f <= 20.0)
    p = spec[:, :, band]
    tot = p.sum(axis=2) + 1e-12
    # Power within ±0.5 Hz of the strongest peak, as a share of 1-20 Hz power.
    pk = p.argmax(axis=2)
    near = np.zeros_like(tot)
    for off in (-1, 0, 1):
        idx = np.clip(pk + off, 0, p.shape[2] - 1)
        near += np.take_along_axis(p, idx[..., None], axis=2)[..., 0]
    rhythm = near / tot
    for e in range(k):
        acc.ll.append(ll[:, e])
        acc.rhythm.append(rhythm[:, e])


def _seizures(acc: _Acc, labels: list[str]) -> list[Candidate]:
    if not acc.ll:
        return []
    ll = np.stack(acc.ll)  # (epochs, channels)
    rh = np.stack(acc.rhythm)
    ratio = ll / (np.median(ll, axis=0, keepdims=True) + 1e-9)
    hot = (ratio > SZ_LL_RATIO) & (rh > SZ_RHYTHM)
    need = max(2, int(np.ceil(0.15 * ll.shape[1])))
    flagged = hot.sum(axis=1) >= need
    out: list[Candidate] = []
    e, n = 0, len(flagged)
    while e < n:
        if not flagged[e]:
            e += 1
            continue
        s = e
        last = e
        while e + 1 < n and (flagged[e + 1] or (e + 2 < n and flagged[e + 2])):  # allow one quiet epoch
            e += 1
            if flagged[e]:
                last = e
        e = last
        dur = (e - s + 1) * EPOCH_S
        if dur >= SZ_MIN_S:
            run = hot[s: e + 1]
            chans = [labels[c] for c in np.flatnonzero(run.mean(axis=0) >= 0.5)]
            score = float(np.median(ratio[s: e + 1][run]))
            out.append(Candidate("seizure", s * EPOCH_S, dur, chans, round(score, 2)))
        e += 1
    return out


def _group_spikes(acc: _Acc, labels: list[str], fs: float, seizures: list[Candidate]) -> list[Candidate]:
    if not acc.spikes:
        return []
    pts = sorted(acc.spikes)
    groups: list[list[tuple[float, int, float]]] = [[pts[0]]]
    for p in pts[1:]:
        if p[0] - groups[-1][0][0] <= SPIKE_GROUP_S:
            groups[-1].append(p)
        else:
            groups.append([p])
    events: list[Candidate] = []
    for g in groups:
        chans = sorted({c for _, c, _ in g})
        if len(chans) < 2:
            continue
        t, _, z = max(g, key=lambda p: p[2])
        t, z = float(t), float(z)
        if z < SPIKE_GROUP_Z:
            continue
        # Spikes within a seizure candidate belong to it.
        if any(sz.onset - 2 <= t <= sz.onset + sz.duration + 2 for sz in seizures):
            continue
        if events and t - events[-1].onset < SPIKE_MERGE_S:
            if z > events[-1].score:
                events[-1] = Candidate("spike", round(t, 3), 0.0, [labels[c] for c in chans], round(z, 2))
            continue
        events.append(Candidate("spike", round(t, 3), 0.0, [labels[c] for c in chans], round(z, 2)))
    if len(events) > MAX_SPIKES:
        events = sorted(sorted(events, key=lambda c: -c.score)[:MAX_SPIKES], key=lambda c: c.onset)
    return events


def eeg_channel_count(rec: Recording) -> int:
    return sum(1 for lbl, _ in rec.channels if is_eeg(lbl))
