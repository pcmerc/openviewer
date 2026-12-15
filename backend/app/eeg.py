"""Montages, display filters, decimation and quantitative trends."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from scipy import signal as sps

from .datfile import read_window, sample_count
from .layfile import LayInfo

# ---------------------------------------------------------------- labels / montages

_ALIASES = {"T7": "T3", "T8": "T4", "P7": "T5", "P8": "T6"}
_EEG_1020 = {
    "FP1", "FP2", "F7", "F3", "FZ", "F4", "F8", "T3", "C3", "CZ", "C4", "T4",
    "T5", "P3", "PZ", "P4", "T6", "O1", "O2", "A1", "A2", "FPZ", "OZ",
}


def normalize_label(label: str) -> str:
    s = label.strip().upper()
    s = re.sub(r"^EEG[\s_-]*", "", s)
    s = re.sub(r"[-_](REF|LE|AVG|AV|A1A2|M1M2)$", "", s)
    return _ALIASES.get(s, s)


def is_eeg(label: str) -> bool:
    return normalize_label(label) in _EEG_1020


DOUBLE_BANANA = [
    ("FP1", "F7"), ("F7", "T3"), ("T3", "T5"), ("T5", "O1"),
    ("FP2", "F8"), ("F8", "T4"), ("T4", "T6"), ("T6", "O2"),
    ("FP1", "F3"), ("F3", "C3"), ("C3", "P3"), ("P3", "O1"),
    ("FP2", "F4"), ("F4", "C4"), ("C4", "P4"), ("P4", "O2"),
    ("FZ", "CZ"), ("CZ", "PZ"),
]
TRANSVERSE = [
    ("F7", "F3"), ("F3", "FZ"), ("FZ", "F4"), ("F4", "F8"),
    ("T3", "C3"), ("C3", "CZ"), ("CZ", "C4"), ("C4", "T4"),
    ("T5", "P3"), ("P3", "PZ"), ("PZ", "P4"), ("P4", "T6"),
]
MONTAGES = {
    "referential": "Referential (as recorded)",
    "average": "Average reference",
    "double_banana": "Bipolar longitudinal (double banana)",
    "transverse": "Bipolar transverse",
}


@dataclass
class Derivation:
    label: str
    plus: int  # waveform index
    minus: int | None  # waveform index, None = as recorded, -1 = average


def build_montage(info: LayInfo, montage: str) -> list[Derivation]:
    if montage == "referential":
        return [Derivation(lbl, idx, None) for lbl, idx in info.channels]
    if montage == "average":
        return [Derivation(f"{lbl}-Avg", idx, -1) for lbl, idx in info.channels if is_eeg(lbl)] + [
            Derivation(lbl, idx, None) for lbl, idx in info.channels if not is_eeg(lbl)
        ]
    pairs = {"double_banana": DOUBLE_BANANA, "transverse": TRANSVERSE}.get(montage)
    if pairs is None:
        raise ValueError("unknown montage")
    by_name: dict[str, tuple[str, int]] = {}
    for lbl, idx in info.channels:
        by_name.setdefault(normalize_label(lbl), (lbl, idx))
    out = []
    for a, b in pairs:
        if a in by_name and b in by_name:
            out.append(Derivation(f"{by_name[a][0]}-{by_name[b][0]}", by_name[a][1], by_name[b][1]))
    # Keep non-EEG channels (ECG, EMG, EOG, ...) visible below the montage.
    out += [Derivation(lbl, idx, None) for lbl, idx in info.channels if not is_eeg(lbl)]
    return out


def apply_montage(info: LayInfo, data: np.ndarray, derivs: list[Derivation]) -> np.ndarray:
    if any(d.minus == -1 for d in derivs):
        eeg_idx = [idx for lbl, idx in info.channels if is_eeg(lbl)]
        avg = data[eeg_idx].mean(axis=0) if eeg_idx else np.zeros(data.shape[1], np.float32)
    out = np.empty((len(derivs), data.shape[1]), dtype=np.float32)
    for i, d in enumerate(derivs):
        if d.minus is None:
            out[i] = data[d.plus]
        elif d.minus == -1:
            out[i] = data[d.plus] - avg
        else:
            out[i] = data[d.plus] - data[d.minus]
    return out


# ---------------------------------------------------------------- filters


def filter_padding_seconds(lff: float | None) -> float:
    # Enough context to keep edge transients out of the displayed window.
    return float(min(10.0, max(1.0, 3.0 / lff))) if lff else 1.0


def apply_filters(x: np.ndarray, fs: float, lff: float | None, hff: float | None, notch: float | None) -> np.ndarray:
    if x.shape[1] < 16:
        return x
    nyq = fs / 2.0
    y = x.astype(np.float64)
    if lff and 0 < lff < nyq:
        sos = sps.butter(2, lff, btype="highpass", fs=fs, output="sos")
        y = sps.sosfiltfilt(sos, y, axis=1, padlen=min(y.shape[1] - 1, 3 * 7))
    if hff and 0 < hff < nyq:
        sos = sps.butter(4, hff, btype="lowpass", fs=fs, output="sos")
        y = sps.sosfiltfilt(sos, y, axis=1, padlen=min(y.shape[1] - 1, 3 * 13))
    if notch and 0 < notch < nyq:
        b, a = sps.iirnotch(notch, 30.0, fs=fs)
        y = sps.filtfilt(b, a, y, axis=1, padlen=min(y.shape[1] - 1, 9))
    return y.astype(np.float32)


def minmax_decimate(x: np.ndarray, max_points: int) -> tuple[np.ndarray, bool]:
    """Reduce to at most ``max_points`` per channel, keeping peaks (min/max pairs)."""
    n = x.shape[1]
    if n <= max_points or max_points < 4:
        return x, False
    buckets = max_points // 2
    edges = np.linspace(0, n, buckets + 1).astype(int)
    out = np.empty((x.shape[0], buckets * 2), dtype=np.float32)
    mins = np.minimum.reduceat(x, edges[:-1], axis=1)
    maxs = np.maximum.reduceat(x, edges[:-1], axis=1)
    out[:, 0::2] = mins
    out[:, 1::2] = maxs
    return out, True


@dataclass
class Window:
    labels: list[str]
    data: np.ndarray
    first_sample: int
    n_samples: int
    decimated: bool
    total_samples: int


def render_window(
    dat_path: str,
    info: LayInfo,
    start_s: float,
    duration_s: float,
    montage: str,
    lff: float | None,
    hff: float | None,
    notch: float | None,
    max_points: int,
) -> Window:
    fs = info.sampling_rate
    derivs = build_montage(info, montage)
    pad = int(round(filter_padding_seconds(lff) * fs)) if (lff or hff or notch) else 0
    start = int(round(start_s * fs))
    n = int(round(duration_s * fs))
    raw, first = read_window(dat_path, info, max(0, start - pad), n + pad + (start - max(0, start - pad)))
    lead = start - first
    x = apply_montage(info, raw, derivs)
    x = apply_filters(x, fs, lff, hff, notch)
    x = x[:, max(0, lead): max(0, lead) + n]
    nshown = x.shape[1]
    x, dec = minmax_decimate(x, max_points)
    return Window([d.label for d in derivs], x, start, nshown, dec, sample_count(dat_path, info))


# ---------------------------------------------------------------- trends

BANDS = {"delta": (0.5, 4.0), "theta": (4.0, 8.0), "alpha": (8.0, 13.0), "beta": (13.0, 30.0)}
_LEFT = [("FP1", "F7"), ("F7", "T3"), ("T3", "T5"), ("T5", "O1"), ("FP1", "F3"), ("F3", "C3"), ("C3", "P3"), ("P3", "O1")]
_RIGHT = [("FP2", "F8"), ("F8", "T4"), ("T4", "T6"), ("T6", "O2"), ("FP2", "F4"), ("F4", "C4"), ("C4", "P4"), ("P4", "O2")]


def _hemisphere_pairs(info: LayInfo) -> dict[str, list[tuple[int, int | None]]]:
    by_name = {normalize_label(lbl): idx for lbl, idx in info.channels}
    groups: dict[str, list[tuple[int, int | None]]] = {}
    for name, pairs in (("left", _LEFT), ("right", _RIGHT)):
        sel = [(by_name[a], by_name[b]) for a, b in pairs if a in by_name and b in by_name]
        if sel:
            groups[name] = sel
    if not groups:
        eeg = [idx for lbl, idx in info.channels if is_eeg(lbl)] or [idx for _, idx in info.channels]
        groups["all"] = [(i, None) for i in eeg]
    return groups


def _aeeg_pair(info: LayInfo, plus: str, minus: str) -> tuple[int, int] | None:
    by_name = {normalize_label(lbl): idx for lbl, idx in info.channels}
    if plus in by_name and minus in by_name:
        return by_name[plus], by_name[minus]
    return None


def compute_trends(dat_path: str, info: LayInfo, max_columns: int = 1200, epoch_s: float = 4.0) -> dict:
    fs = info.sampling_rate
    total = sample_count(dat_path, info)
    duration = total / fs
    epoch_n = int(epoch_s * fs)
    if epoch_n < 16 or total < epoch_n:
        return {"times": [], "freqs": [], "spectrogram": {}, "band_power": {}, "aeeg": {}, "duration": duration}
    step_s = max(epoch_s, duration / max_columns)
    starts = np.arange(0, duration - epoch_s + 1e-9, step_s)
    groups = _hemisphere_pairs(info)
    aeeg_pairs = {k: v for k, v in (("left", _aeeg_pair(info, "C3", "P3")), ("right", _aeeg_pair(info, "C4", "P4"))) if v}
    nper = min(epoch_n, int(2 * fs))
    freqs = None
    fmask = None
    spec = {k: [] for k in groups}
    bands = {k: {b: [] for b in BANDS} for k in groups}
    aeeg = {k: {"min": [], "max": []} for k in aeeg_pairs}
    adr = {k: [] for k in groups}
    suppression = {k: [] for k in groups}
    sos_supp = sps.butter(2, [0.5, min(30.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos") if fs > 64 else None
    sos_aeeg = sps.butter(2, [2.0, min(15.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos") if fs > 32 else None
    for t0 in starts:
        raw, _ = read_window(dat_path, info, int(t0 * fs), epoch_n)
        if raw.shape[1] < nper:
            break
        for name, pairs in groups.items():
            sigs = np.stack([raw[p] - (raw[m] if m is not None else 0) for p, m in pairs])
            f, pxx = sps.welch(sigs, fs=fs, nperseg=nper, axis=1)
            if freqs is None:
                fmask = (f >= 0.5) & (f <= min(30.0, fs / 2))
                freqs = f[fmask]
            mean_p = pxx.mean(axis=0)
            spec[name].append(10 * np.log10(mean_p[fmask] + 1e-6))
            tot = float(mean_p[fmask].sum()) + 1e-12
            band_abs = {}
            for b, (lo, hi) in BANDS.items():
                bm = (f >= lo) & (f < hi)
                band_abs[b] = float(mean_p[bm].sum())
                bands[name][b].append(band_abs[b] / tot)
            # Alpha/delta ratio: falls with focal or diffuse slowing (e.g. ischemia).
            adr[name].append(round(band_abs["alpha"] / (band_abs["delta"] + 1e-12), 4))
            # Suppression ratio: % of 0.5 s segments where every channel stays within ±5 µV.
            if sos_supp is not None:
                filt = np.abs(sps.sosfiltfilt(sos_supp, sigs.astype(np.float64), axis=1))
                seg = max(1, int(0.5 * fs))
                k = filt.shape[1] // seg
                peak = filt[:, : k * seg].reshape(filt.shape[0], k, seg).max(axis=(0, 2))
                suppression[name].append(round(100.0 * float((peak < 5.0).mean()) if k else 0.0, 1))
        if sos_aeeg is not None:
            for name, (p, m) in aeeg_pairs.items():
                y = np.abs(sps.sosfiltfilt(sos_aeeg, (raw[p] - raw[m]).astype(np.float64)))
                seg = max(1, int(0.5 * fs))
                k = len(y) // seg
                env = 2 * y[: k * seg].reshape(k, seg).max(axis=1)  # peak-to-peak estimate
                aeeg[name]["min"].append(float(np.percentile(env, 10)))
                aeeg[name]["max"].append(float(np.percentile(env, 90)))
    ncols = len(next(iter(spec.values()))) if spec else 0
    return {
        "duration": duration,
        "epoch_seconds": epoch_s,
        "times": [float(t + epoch_s / 2) for t in starts[:ncols]],
        "freqs": [float(x) for x in (freqs if freqs is not None else [])],
        "spectrogram": {k: np.round(np.array(v), 2).tolist() for k, v in spec.items()},
        "band_power": {k: {b: [round(x, 4) for x in vals] for b, vals in v.items()} for k, v in bands.items()},
        "aeeg": aeeg,
        "ratios": {"adr": adr, "suppression": {k: v for k, v in suppression.items() if v}},
    }
