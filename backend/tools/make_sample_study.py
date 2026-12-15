#!/usr/bin/env python3
"""Generate a synthetic Persyst-layout study (.lay + .dat) for testing.

Contains NO real patient data. Usage:

    python tools/make_sample_study.py OUTDIR --name demo --minutes 10
    python tools/make_sample_study.py OUTDIR --name live --minutes 1 --grow 600

``--grow N`` keeps appending one second of data per second for N seconds
to imitate a recording in progress.
"""

from __future__ import annotations

import argparse
import os
import time

import numpy as np

CHANNELS = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz",
            "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6", "ECG"]
CAL = 0.1
# Left temporal maximum, falling off with distance (so bipolar chains show it).
SEIZURE_FIELD = {"T3": 1.0, "F7": 0.7, "T5": 0.7, "C3": 0.6, "F3": 0.3, "Fp1": 0.2, "P3": 0.1, "O1": 0.1}  # µV per integer unit


def synth(fs: int, t0: float, seconds: float, seizure: tuple[float, float], rng) -> np.ndarray:
    n = int(seconds * fs)
    t = t0 + np.arange(n) / fs
    out = np.zeros((len(CHANNELS), n))
    for i, ch in enumerate(CHANNELS):
        if ch == "ECG":
            beats = (np.mod(t, 0.85) < 0.03).astype(float)
            out[i] = 800 * beats + rng.normal(0, 10, n)
            continue
        white = rng.normal(0, 1, n)
        brown = np.cumsum(white)
        brown -= np.convolve(brown, np.ones(fs) / fs, mode="same")
        out[i] = 4 * brown / (np.std(brown) + 1e-9) * 5 + rng.normal(0, 3, n)
        if ch in ("O1", "O2", "P3", "P4", "Pz"):
            out[i] += 30 * np.sin(2 * np.pi * 10 * t + i) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.1 * t))
        s0, s1 = seizure
        mask = (t >= s0) & (t < s1)
        if mask.any() and ch in SEIZURE_FIELD:
            ramp = SEIZURE_FIELD[ch] * np.clip((t - s0) / 10, 0, 1) * mask
            phase = 2 * np.pi * 3 * t
            spike_wave = 120 * (np.sin(phase) + 0.8 * np.maximum(0, np.sin(phase)) ** 12 * 3)
            out[i] += ramp * spike_wave
    return out


def lay_text(dat_name: str, fs: int, name: str) -> str:
    chmap = "\n".join(f"{c}={i + 1}" for i, c in enumerate(CHANNELS))
    return f"""[FileInfo]
File={dat_name}
FileType=Interleaved
SamplingRate={fs}
HeaderLength=0
Calibration={CAL}
WaveformCount={len(CHANNELS)}
DataType=0
[Patient]
First=Test
MI=
Last={name.capitalize()}
Sex=U
BirthDate=01/01/1900
TestDate=12/15/2026
TestTime=09:00:00
ID=SYNTH-{name.upper()}
[ChannelMap]
{chmap}
[SampleTimes]
0=32400.0
[Comments]
5.000,0.000,0,100,Recording start (synthetic)
"""


def write_block(fh, x: np.ndarray) -> None:
    ints = np.clip(np.round(x / CAL), -32768, 32767).astype("<i2")
    fh.write(ints.T.tobytes())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--name", default="demo")
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--fs", type=int, default=256)
    ap.add_argument("--grow", type=int, default=0)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    rng = np.random.default_rng(a.seed)
    dat_name = f"{a.name}.dat"
    seizure = (120.0, 165.0)
    with open(os.path.join(a.outdir, dat_name), "wb") as fh:
        total = a.minutes * 60
        t = 0.0
        while t < total:
            chunk = min(60.0, total - t)
            write_block(fh, synth(a.fs, t, chunk, seizure, rng))
            t += chunk
    with open(os.path.join(a.outdir, f"{a.name}.lay"), "w", newline="\r\n") as fh:
        fh.write(lay_text(dat_name, a.fs, a.name))
    for _ in range(a.grow):
        time.sleep(1)
        with open(os.path.join(a.outdir, dat_name), "ab") as fh:
            write_block(fh, synth(a.fs, t, 1.0, seizure, rng))
        t += 1.0


if __name__ == "__main__":
    main()
