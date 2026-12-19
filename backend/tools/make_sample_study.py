#!/usr/bin/env python3
"""Generate a synthetic LAY/DAT study (.lay + .dat) for testing.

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


POS = {  # rough scalp x (left -> right), y (front -> back)
    "Fp1": (-1, 2), "Fp2": (1, 2), "F7": (-2, 1), "F3": (-1, 1), "Fz": (0, 1), "F4": (1, 1), "F8": (2, 1),
    "T3": (-2, 0), "C3": (-1, 0), "Cz": (0, 0), "C4": (1, 0), "T4": (2, 0),
    "T5": (-2, -1), "P3": (-1, -1), "Pz": (0, -1), "P4": (1, -1), "T6": (2, -1), "O1": (-1, -2), "O2": (1, -2),
}


def _pink(n: int, rng) -> np.ndarray:
    f = np.fft.rfftfreq(n)
    spec = rng.normal(size=f.size) + 1j * rng.normal(size=f.size)
    spec[1:] /= np.sqrt(f[1:])
    spec[0] = 0
    x = np.fft.irfft(spec, n)
    return x / (x.std() + 1e-12)


BLINK_FIELD = {"Fp1": 1.0, "Fp2": 1.0, "Fz": 0.4, "F3": 0.35, "F4": 0.35, "F7": 0.3, "F8": 0.3, "Cz": 0.1, "C3": 0.08, "C4": 0.08}
MUSCLE_FIELD = {"T3": 1.0, "F7": 0.8, "T5": 0.5, "T4": 0.9, "F8": 0.6}


def add_artifacts(out: np.ndarray, t: np.ndarray, rng) -> None:
    """Add eye blinks, bursts of temporal muscle and heartbeat pickup, for trying artifact reduction.

    All of it is a function of the time ``t``, so a recording written a second at a time gets the same.
    """
    ix = {c: i for i, c in enumerate(CHANNELS)}
    blink = np.exp(-((np.mod(t, 5.3) - 2.0) ** 2) / (2 * 0.09 ** 2))  # one every 5.3 s
    for ch, g in BLINK_FIELD.items():
        out[ix[ch]] -= 180 * g * blink
    burst = (np.mod(t, 30.0) >= 10.0) & (np.mod(t, 30.0) < 16.0)  # 6 s in every 30
    for ch, g in MUSCLE_FIELD.items():
        noise = rng.normal(size=t.size)
        fast = noise - np.convolve(noise, np.ones(5) / 5, mode="same")  # what is left is mostly above 25 Hz
        out[ix[ch]] += 55 * g * fast * burst
    for ch in CHANNELS:
        if ch != "ECG":
            out[ix[ch]] += (0.06 - 0.025 * POS[ch][0]) * out[ix["ECG"]]  # larger on the left


def synth(fs: int, t0: float, seconds: float, seizure: tuple[float, float], rng, artifacts: bool = False) -> np.ndarray:
    """Spatially smooth background (so bipolar derivations look realistic) plus events."""
    n = int(seconds * fs)
    t = t0 + np.arange(n) / fs
    # A few latent cortical sources; electrodes see a distance-weighted mix.
    sources = [((-1.5, 0.5), _pink(n, rng)), ((1.5, 0.5), _pink(n, rng)), ((0, -1.5), _pink(n, rng)), ((0, 1.5), _pink(n, rng))]
    alpha = np.sin(2 * np.pi * 9.8 * t) * (0.7 + 0.3 * np.sin(2 * np.pi * 0.07 * t))
    out = np.zeros((len(CHANNELS), n))
    for i, ch in enumerate(CHANNELS):
        if ch == "ECG":
            beats = np.exp(-((np.mod(t, 0.85) - 0.02) ** 2) / (2 * 0.008 ** 2))
            out[i] = 600 * beats + rng.normal(0, 8, n)
            continue
        x, y = POS[ch]
        sig = np.zeros(n)
        for (sx, sy), src in sources:
            w = np.exp(-((x - sx) ** 2 + (y - sy) ** 2) / 4.0)
            sig += 12 * w * src
        sig += 16 * np.exp(-((y + 2) ** 2) / 1.5) * alpha  # posterior dominant rhythm
        sig += rng.normal(0, 2.0, n)
        s0, s1 = seizure
        mask = (t >= s0) & (t < s1)
        if mask.any() and ch in SEIZURE_FIELD:
            ramp = SEIZURE_FIELD[ch] * np.clip((t - s0) / 10, 0, 1) * mask
            phase = 2 * np.pi * 3 * t
            sig += ramp * 90 * (np.sin(phase) + 2.4 * np.maximum(0, np.sin(phase)) ** 12)
        out[i] = sig
    if artifacts:
        add_artifacts(out, t, rng)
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


def synth_extras(seconds: float, rng) -> list[tuple[str, str, int, float, float, np.ndarray]]:
    """Signals at other rates than the EEG: (label, unit, samples per second, physical min, physical max, values)."""
    n1 = int(seconds)
    t1 = np.arange(n1)
    # SpO2 near 97 %, with one slow dip to about 88 % a third of the way in.
    spo2 = 97 + 0.4 * rng.normal(size=n1) - 9 * np.exp(-((t1 - seconds / 3) ** 2) / (2 * 6.0 ** 2))
    t32 = np.arange(int(seconds * 32)) / 32
    resp = 40 * np.sin(2 * np.pi * 0.25 * t32) + 3 * rng.normal(size=t32.size)  # 15 breaths a minute
    return [("SpO2", "%", 1, 0.0, 100.0, np.clip(spo2, 0, 100)), ("Resp chest", "au", 32, -100.0, 100.0, resp)]


def write_edf(path: str, data: np.ndarray, fs: int, name: str, bdf: bool, annotations: list[tuple[float, float, str]],
              extras: list[tuple[str, str, int, float, float, np.ndarray]] = ()) -> None:
    """Write EDF+ (int16) or BDF+ (int24) with an annotations signal.

    ``extras`` are written after the EEG, each at its own number of samples per record.
    """
    n_ch, n = data.shape
    rec_dur = 1
    nrec = n // fs
    ann_bytes = 120
    bps = 3 if bdf else 2
    ann_samples = ann_bytes // bps
    ann_label = "BDF Annotations" if bdf else "EDF Annotations"
    labels = [f"EEG {c}" if c != "ECG" else "ECG" for c in CHANNELS] + [e[0] for e in extras] + [ann_label]
    ns = len(labels)
    dmax = 8388607 if bdf else 32767
    pmax = 3200.0
    ext = {e[0]: e for e in extras}
    unit_of = lambda lab: "" if lab == ann_label else ext[lab][1] if lab in ext else "uV"  # noqa: E731
    lo_of = lambda lab: -1 if lab == ann_label else ext[lab][3] if lab in ext else -pmax  # noqa: E731
    hi_of = lambda lab: 1 if lab == ann_label else ext[lab][4] if lab in ext else pmax  # noqa: E731
    spr_of = lambda lab: ann_samples if lab == ann_label else ext[lab][2] if lab in ext else fs  # noqa: E731
    def f(v, w):
        b = str(v).encode("ascii")[:w]
        return b + b" " * (w - len(b))
    hdr = (b"\xffBIOSEMI" if bdf else f("0", 8))
    hdr += f(f"SYNTH-{name.upper()} X 01-JAN-1900 {name.capitalize()}_Test", 80)
    hdr += f("Startdate 15-DEC-2026 X X X", 80) + f("15.12.26", 8) + f("09.00.00", 8)
    hdr += f(256 * (ns + 1), 8) + f("BDF+C" if bdf else "EDF+C", 44) + f(nrec, 8) + f(rec_dur, 8) + f(ns, 4)
    for lab in labels: hdr += f(lab, 16)
    for _ in labels: hdr += f("", 80)
    for lab in labels: hdr += f(unit_of(lab), 8)
    for lab in labels: hdr += f(lo_of(lab), 8)
    for lab in labels: hdr += f(hi_of(lab), 8)
    for lab in labels: hdr += f(-dmax - 1 if not bdf or "Annotations" not in lab else -8388608, 8)
    for lab in labels: hdr += f(dmax, 8)
    for _ in labels: hdr += f("", 80)
    for lab in labels: hdr += f(spr_of(lab), 8)
    for _ in labels: hdr += f("", 32)
    gain = (2 * pmax) / (2 * dmax + 1)
    digital = np.clip(np.round((data + pmax) / gain - dmax - 1), -dmax - 1, dmax).astype(np.int64)
    def put(fh, seg):
        if bdf:
            fh.write((seg & 0xFFFFFF).astype("<u4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
        else:
            fh.write(seg.astype("<i2").tobytes())

    ext_digital = []
    for _, _, rate, lo, hi, values in extras:
        g = (hi - lo) / (2 * dmax + 1)
        ext_digital.append((rate, np.clip(np.round((values - lo) / g - dmax - 1), -dmax - 1, dmax).astype(np.int64)))
    with open(path, "wb") as fh:
        fh.write(hdr)
        for r in range(nrec):
            for c in range(n_ch):
                put(fh, digital[c, r * fs:(r + 1) * fs])
            for rate, d in ext_digital:
                put(fh, d[r * rate:(r + 1) * rate])
            tal = f"+{r}\x14\x14\x00".encode()
            for onset, dur, text in annotations:
                if r <= onset < r + 1:
                    tal += f"+{onset}\x15{dur}\x14{text}\x14\x00".encode()
            fh.write(tal[:ann_samples * bps].ljust(ann_samples * bps, b"\x00"))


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
    ap.add_argument("--format", choices=["lay", "edf", "bdf"], default="lay")
    ap.add_argument("--artifacts", action="store_true", help="add eye blinks, temporal muscle bursts and heartbeat pickup")
    ap.add_argument("--extras", action="store_true", help="EDF/BDF: add SpO2 (1 Hz) and respiration (32 Hz) signals")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    rng = np.random.default_rng(a.seed)
    if a.format != "lay":
        data = synth(a.fs, 0.0, a.minutes * 60, (120.0, 165.0), rng, a.artifacts)
        write_edf(os.path.join(a.outdir, f"{a.name}.{a.format}"), data, a.fs, a.name, a.format == "bdf",
                  [(5.0, 0.0, "Recording start (synthetic)"), (60.0, 2.0, "Eyes closed")],
                  synth_extras(a.minutes * 60, rng) if a.extras else ())
        return
    dat_name = f"{a.name}.dat"
    seizure = (120.0, 165.0)
    with open(os.path.join(a.outdir, dat_name), "wb") as fh:
        total = a.minutes * 60
        t = 0.0
        while t < total:
            chunk = min(60.0, total - t)
            write_block(fh, synth(a.fs, t, chunk, seizure, rng, a.artifacts))
            t += chunk
    with open(os.path.join(a.outdir, f"{a.name}.lay"), "w", newline="\r\n") as fh:
        fh.write(lay_text(dat_name, a.fs, a.name))
    for _ in range(a.grow):
        time.sleep(1)
        with open(os.path.join(a.outdir, dat_name), "ab") as fh:
            write_block(fh, synth(a.fs, t, 1.0, seizure, rng, a.artifacts))
        t += 1.0


if __name__ == "__main__":
    main()
