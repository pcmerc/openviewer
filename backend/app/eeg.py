"""Montages, display filters, decimation and quantitative trends."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
from scipy import signal as sps

from .formats import Recording
from .limits import HEAVY_VALUES, MAX_TREND_VALUES, TooMuchData, check_read

# ---------------------------------------------------------------- labels / montages

_ALIASES = {"T7": "T3", "T8": "T4", "P7": "T5", "P8": "T6"}
# 10-20 / 10-10 electrode names (after normalization), plus mastoid/ear references.
_EEG_RE = re.compile(r"^(FP|AF|F|FC|FT|C|CP|TP|T|P|PO|O|I|N)(\d{1,2}|Z)$|^(A|M)[12]$")


def normalize_label(label: str) -> str:
    s = label.strip().upper()
    s = re.sub(r"^EEG[\s_-]*", "", s)
    s = re.sub(r"[-_](REF|LE|AVG|AV|A1A2|M1M2)$", "", s)
    return _ALIASES.get(s, s)


def display_label(label: str) -> str:
    """Short label for display: 'EEG Fp1-Ref' -> 'Fp1'."""
    s = re.sub(r"^EEG[\s_-]+", "", label.strip(), flags=re.I)
    return re.sub(r"[-_](REF|LE|AVG|AV|A1A2|M1M2)$", "", s, flags=re.I) or label


def is_eeg(label: str) -> bool:
    return bool(_EEG_RE.match(normalize_label(label)))


def is_scalp(label: str) -> bool:
    """EEG electrode excluding ear/mastoid references (excluded from the average)."""
    return is_eeg(label) and not re.match(r"^(A|M)[12]$", normalize_label(label))


def hemisphere(label: str) -> str | None:
    """'left' for odd-numbered electrodes, 'right' for even, None for midline/other."""
    if not is_eeg(label):  # first: the search below is slow on a long row of digits
        return None
    m = re.search(r"(\d+)$", normalize_label(label))
    if not m:
        return None
    return "left" if int(m.group(1)) % 2 else "right"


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
    "reduced": "Reduced (left/right)",
}
REDUCED_MAX_ELECTRODES = 12


def _sides(info: Recording) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    left = [(l, i) for l, i in info.channels if hemisphere(l) == "left"]
    right = [(l, i) for l, i in info.channels if hemisphere(l) == "right"]
    return left, right


def _reduced(info: Recording) -> list["Derivation"]:
    """Montage for reduced electrode sets (e.g. F7/TP9/F8/TP10).

    Per hemisphere: referential channels then the within-hemisphere chain; then
    cross-hemisphere pairs and diagonals. For F7, TP9, F8, TP10 this yields
    F7, TP9, F7-TP9, F8, TP10, F8-TP10, F7-F8, TP9-TP10, F7-TP10, F8-TP9.
    """
    L, R = _sides(info)
    out: list[Derivation] = []
    for side in (L, R):
        out += [Derivation(display_label(l), i, None) for l, i in side]
        out += [Derivation(f"{display_label(a[0])}-{display_label(b[0])}", a[1], b[1]) for a, b in zip(side, side[1:])]
    for a, b in zip(L, R):
        out.append(Derivation(f"{display_label(a[0])}-{display_label(b[0])}", a[1], b[1]))
    for k in range(min(len(L), len(R)) - 1):
        out.append(Derivation(f"{display_label(L[k][0])}-{display_label(R[k + 1][0])}", L[k][1], R[k + 1][1]))
        out.append(Derivation(f"{display_label(R[k][0])}-{display_label(L[k + 1][0])}", R[k][1], L[k + 1][1]))
    return out


def available_montages(info: Recording) -> list[str]:
    """Montages that make sense for this recording's electrodes, best first."""
    n_eeg = sum(1 for l, _ in info.channels if is_eeg(l))
    ids = []
    for m in MONTAGES:
        if m == "reduced" and not (2 <= n_eeg <= REDUCED_MAX_ELECTRODES and all(_sides(info))):
            continue
        n_bip = sum(1 for d in build_montage(info, m) if d.minus is not None and d.minus >= 0)
        if m in ("double_banana", "transverse") and n_bip < 4:
            continue
        ids.append(m)
    if "reduced" in ids:
        ids.remove("reduced")
        ids.insert(0, "reduced")
    return ids


@dataclass
class Derivation:
    label: str
    plus: int  # waveform index
    minus: int | None  # waveform index, None = as recorded, -1 = average


def build_montage(info: Recording, montage: str) -> list[Derivation]:
    if montage == "referential":
        return [Derivation(display_label(lbl), idx, None) for lbl, idx in info.channels]
    if montage == "average":
        return [Derivation(f"{display_label(lbl)}-Avg", idx, -1) for lbl, idx in info.channels if is_eeg(lbl)] + [
            Derivation(display_label(lbl), idx, None) for lbl, idx in info.channels if not is_eeg(lbl)
        ]
    if montage == "reduced":
        return _reduced(info) + [Derivation(display_label(l), i, None) for l, i in info.channels if not is_eeg(l)]
    pairs = {"double_banana": DOUBLE_BANANA, "transverse": TRANSVERSE}.get(montage)
    if pairs is None:
        raise ValueError("unknown montage")
    by_name: dict[str, tuple[str, int]] = {}
    for lbl, idx in info.channels:
        by_name.setdefault(normalize_label(lbl), (lbl, idx))
    out = []
    for a, b in pairs:
        if a in by_name and b in by_name:
            out.append(Derivation(f"{display_label(by_name[a][0])}-{display_label(by_name[b][0])}", by_name[a][1], by_name[b][1]))
    # Keep non-EEG channels (ECG, EMG, EOG, ...) visible below the montage.
    out += [Derivation(display_label(lbl), idx, None) for lbl, idx in info.channels if not is_eeg(lbl)]
    return out


AVG = "AVG"  # "minus" of a custom derivation referenced to the common average


def _channels_by_name(info: Recording) -> dict[str, tuple[str, int]]:
    by_name: dict[str, tuple[str, int]] = {}
    for lbl, idx in info.channels:
        by_name.setdefault(normalize_label(lbl), (lbl, idx))
    return by_name


def build_custom_montage(info: Recording, derivations: list[dict], include_other: bool = True) -> list[Derivation]:
    """Resolve a saved montage against this recording; derivations it lacks channels for are skipped."""
    by_name = _channels_by_name(info)
    out: list[Derivation] = []
    for d in derivations:
        plus = by_name.get(d.get("plus") or "")
        minus_name = d.get("minus")
        if plus is None:
            continue
        if not minus_name:
            out.append(Derivation(display_label(plus[0]), plus[1], None))
        elif minus_name == AVG:
            out.append(Derivation(f"{display_label(plus[0])}-Avg", plus[1], -1))
        elif (minus := by_name.get(minus_name)) is not None:
            out.append(Derivation(f"{display_label(plus[0])}-{display_label(minus[0])}", plus[1], minus[1]))
    if include_other:
        shown = {d.plus for d in out if d.minus is None}
        out += [Derivation(display_label(lbl), idx, None) for lbl, idx in info.channels if not is_eeg(lbl) and idx not in shown]
    return out


def montage_as_names(info: Recording, derivs: list[Derivation]) -> list[dict]:
    """Express derivations by channel name, as the montage editor stores them."""
    name_of = {idx: normalize_label(lbl) for lbl, idx in info.channels}
    return [
        {"plus": name_of[d.plus], "minus": None if d.minus is None else AVG if d.minus == -1 else name_of[d.minus]}
        for d in derivs
    ]


def apply_montage(info: Recording, data: np.ndarray, derivs: list[Derivation]) -> np.ndarray:
    if any(d.minus == -1 for d in derivs):
        eeg_idx = [idx for lbl, idx in info.channels if is_scalp(lbl)]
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
    ar: list[str] | None = None  # artifact reduction: kinds removed in this window; None if it was not applied


def render_window(
    info: Recording,
    start_s: float,
    duration_s: float,
    montage: str | list[Derivation],
    lff: float | None,
    hff: float | None,
    notch: float | None,
    max_points: int,
    ar: bool = False,
) -> Window:
    """A window of the recording as it is drawn: montage, then filters, then decimation.

    ``ar``: take artifact out first (see ``artifact.py``), on the channels as
    recorded, so every montage shows the same cleaned signal.
    """
    fs = info.sampling_rate
    derivs = montage if isinstance(montage, list) else build_montage(info, montage)
    if not derivs:
        raise ValueError("montage has no channels in this recording")
    pad = int(round(filter_padding_seconds(lff) * fs)) if (lff or hff or notch) else 0
    start = int(round(start_s * fs))
    n = int(round(duration_s * fs))
    raw, first = info.read(max(0, start - pad), n + pad + (start - max(0, start - pad)))
    lead = start - first
    removed = None
    if ar:
        from . import artifact  # here, not at the top: artifact.py uses this module's channel helpers

        if artifact.available(info):
            raw, removed = artifact.reduce(info, raw, first)
    x = apply_montage(info, raw, derivs)
    x = apply_filters(x, fs, lff, hff, notch)
    x = x[:, max(0, lead): max(0, lead) + n]
    nshown = x.shape[1]
    x, dec = minmax_decimate(x, max_points)
    return Window([d.label for d in derivs], x, start, nshown, dec, info.sample_count(), removed)


MAX_EXTRA_SAMPLES = 2_000_000  # per signal and request, whatever the header claims


def render_extra(info: Recording, start_s: float, duration_s: float, max_points: int) -> list[dict]:
    """The recording's extra signals over a window, each at its own rate and in its own unit.

    A window holds the samples whose time falls in [start, start + duration),
    so consecutive windows neither overlap nor leave a sample out, plus one
    more so that a line drawn through them reaches the next window.
    """
    out = []
    for k, sig in enumerate(info.extra):
        first = math.ceil(start_s * sig.rate - 1e-9)
        n = math.ceil((start_s + duration_s) * sig.rate - 1e-9) - first
        if n <= 0 or n > MAX_EXTRA_SAMPLES:
            values, first, n = np.zeros(0, dtype=np.float32), max(0, first), 0
        else:
            values, first = info.read_extra(k, first, n + 1)
        x, dec = minmax_decimate(values[None, :], max_points)
        out.append({
            "label": sig.label, "unit": sig.unit, "rate": sig.rate,
            "start_sample": int(first), "n_samples": int(values.shape[0]),
            "decimated": dec, "points": int(x.shape[1]), "data": x[0].astype("<f4"),
        })
    return out


# ---------------------------------------------------------------- trends

BANDS = {"delta": (0.5, 4.0), "theta": (4.0, 8.0), "alpha": (8.0, 13.0), "beta": (13.0, 30.0)}
_LEFT = [("FP1", "F7"), ("F7", "T3"), ("T3", "T5"), ("T5", "O1"), ("FP1", "F3"), ("F3", "C3"), ("C3", "P3"), ("P3", "O1")]
_RIGHT = [("FP2", "F8"), ("F8", "T4"), ("T4", "T6"), ("T6", "O2"), ("FP2", "F4"), ("F4", "C4"), ("C4", "P4"), ("P4", "O2")]


def _hemisphere_pairs(info: Recording) -> dict[str, list[tuple[int, int | None]]]:
    """Signals summarized per hemisphere in trends.

    Standard 10-20 bipolar chains when available; otherwise, for reduced
    electrode sets, bipolar chains within each hemisphere (e.g. F7-TP9 and
    F8-TP10), or referential channels per side as a last resort.
    """
    by_name = {normalize_label(lbl): idx for lbl, idx in info.channels}
    groups: dict[str, list[tuple[int, int | None]]] = {}
    for name, pairs in (("left", _LEFT), ("right", _RIGHT)):
        sel = [(by_name[a], by_name[b]) for a, b in pairs if a in by_name and b in by_name]
        if len(sel) >= 2:
            groups[name] = sel
    if groups:
        return groups
    L, R = _sides(info)
    for name, side in (("left", L), ("right", R)):
        if len(side) >= 2:
            groups[name] = [(a[1], b[1]) for a, b in zip(side, side[1:])]
        elif side:
            groups[name] = [(side[0][1], None)]
    if not groups:
        eeg = [idx for lbl, idx in info.channels if is_eeg(lbl)] or [idx for _, idx in info.channels]
        groups["all"] = [(i, None) for i in eeg]
    return groups


def _aeeg_pair(info: Recording, plus: str, minus: str) -> tuple[int, int] | None:
    by_name = {normalize_label(lbl): idx for lbl, idx in info.channels}
    if plus in by_name and minus in by_name:
        return by_name[plus], by_name[minus]
    return None


RHYTHM_BAND = (1.0, 25.0)
RHYTHM_MAX_DB = 20.0
ASYMMETRY_BAND = (1.0, 18.0)


def rhythmicity(f: np.ndarray, pxx: np.ndarray) -> np.ndarray:
    """How far each frequency stands out of the signal's own 1/f background, in dB.

    A sustained rhythm is a narrow peak in the spectrum; irregular activity
    follows a smooth slope. A line is fitted to log power against log
    frequency for each signal (twice: the second fit leaves out the peaks
    the first one found), and what rises above it is the rhythmic part.
    ``pxx`` is (..., signals, frequencies); the result covers ``f`` and is the
    mean of the two signals where the rhythm is strongest, so a focal rhythm
    is not diluted and one noisy channel does not carry the row.
    """
    x = np.log10(f)
    y = 10 * np.log10(pxx + 1e-9)
    w = np.ones_like(y)
    fit = y
    for _ in range(2):
        sw, sx, sy = w.sum(-1), (w * x).sum(-1), (w * y).sum(-1)
        sxx, sxy = (w * x * x).sum(-1), (w * x * y).sum(-1)
        det = sw * sxx - sx * sx
        det[det == 0] = 1.0
        slope = (sw * sxy - sx * sy) / det
        icpt = (sy - slope * sx) / np.maximum(sw, 1.0)
        fit = slope[..., None] * x + icpt[..., None]
        w = ((y - fit) < 3.0).astype(float)
    prom = np.clip(y - fit, 0.0, RHYTHM_MAX_DB)
    if prom.shape[-2] >= 2:
        return np.sort(prom, axis=-2)[..., -2:, :].mean(axis=-2)
    return prom[..., 0, :]


def _epoch_blocks(info: Recording, starts: np.ndarray, n: int, shortest: int, size: int = 32):
    """The epochs of ``n`` samples at ``starts`` (seconds), ``size`` at a time, up to the first one cut too short."""
    block: list[np.ndarray] = []
    for t0 in starts:
        raw, _ = info.read(int(t0 * info.sampling_rate), n)
        if raw.shape[1] < shortest:
            break
        if block and (len(block) == size or raw.shape != block[0].shape):
            yield np.stack(block)
            block = []
        block.append(raw)
    if block:
        yield np.stack(block)


def compute_trends(info: Recording, max_columns: int = 1200, epoch_s: float = 4.0) -> dict:
    fs = info.sampling_rate
    total = info.sample_count()
    duration = total / fs
    epoch_n = int(epoch_s * fs)
    if epoch_n < 16 or total < epoch_n:
        return {"times": [], "freqs": [], "spectrogram": {}, "band_power": {}, "aeeg": {}, "duration": duration,
                "rhythmicity": {"freqs": [], "data": {}}}
    step_s = max(epoch_s, duration / max_columns)
    per_epoch = epoch_s * info.values_per_second
    check_read(per_epoch)
    if per_epoch * duration / step_s > MAX_TREND_VALUES:
        raise TooMuchData("this recording is too large for trends")
    starts = np.arange(0, duration - epoch_s + 1e-9, step_s)
    groups = _hemisphere_pairs(info)
    aeeg_pairs = {k: v for k, v in (("left", _aeeg_pair(info, "C3", "P3")), ("right", _aeeg_pair(info, "C4", "P4"))) if v}
    if not aeeg_pairs:  # reduced montages: first bipolar pair of each hemisphere
        aeeg_pairs = {k: v[0] for k, v in groups.items() if k != "all" and v and v[0][1] is not None}
    nper = min(epoch_n, int(2 * fs))
    freqs = None
    fmask = None
    rmask = None
    amask = None
    rhythm = {k: [] for k in groups}
    side_power = {k: [] for k in groups}
    spec = {k: [] for k in groups}
    bands = {k: {b: [] for b in BANDS} for k in groups}
    aeeg = {k: {"min": [], "max": []} for k in aeeg_pairs}
    adr = {k: [] for k in groups}
    suppression = {k: [] for k in groups}
    sos_supp = sps.butter(2, [0.5, min(30.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos") if fs > 64 else None
    sos_aeeg = sps.butter(2, [2.0, min(15.0, fs / 2 - 1)], btype="bandpass", fs=fs, output="sos") if fs > 32 else None
    seg = max(1, int(0.5 * fs))
    for raw in _epoch_blocks(info, starts, epoch_n, nper, size=max(1, min(32, int(HEAVY_VALUES / per_epoch)))):  # (epochs, channels, samples)
        for name, pairs in groups.items():
            sigs = np.stack([raw[:, p] - (raw[:, m] if m is not None else 0) for p, m in pairs], axis=1)
            f, pxx = sps.welch(sigs, fs=fs, nperseg=nper, axis=-1)
            if freqs is None:
                fmask = (f >= 0.5) & (f <= min(30.0, fs / 2))
                freqs = f[fmask]
                rmask = (f >= RHYTHM_BAND[0]) & (f <= min(RHYTHM_BAND[1], fs / 2 - 1))
                amask = (f >= ASYMMETRY_BAND[0]) & (f <= min(ASYMMETRY_BAND[1], fs / 2 - 1))
            mean_p = pxx.mean(axis=1)
            if rmask.sum() >= 8:
                rhythm[name].extend(rhythmicity(f[rmask], pxx[..., rmask]))
            side_power[name].extend(mean_p[:, amask].sum(axis=1).tolist())
            spec[name].extend(10 * np.log10(mean_p[:, fmask] + 1e-6))
            tot = mean_p[:, fmask].sum(axis=1).astype(float) + 1e-12
            band_abs = {}
            for b, (lo, hi) in BANDS.items():
                band_abs[b] = mean_p[:, (f >= lo) & (f < hi)].sum(axis=1).astype(float)
                bands[name][b].extend((band_abs[b] / tot).tolist())
            # Alpha/delta ratio: falls with focal or diffuse slowing (e.g. ischemia).
            adr[name].extend(np.round(band_abs["alpha"] / (band_abs["delta"] + 1e-12), 4).tolist())
            # Suppression ratio: % of 0.5 s segments where every channel stays within ±5 µV.
            if sos_supp is not None:
                filt = np.abs(sps.sosfiltfilt(sos_supp, sigs.astype(np.float64), axis=-1))
                k = filt.shape[-1] // seg
                peak = filt[..., : k * seg].reshape(*filt.shape[:2], k, seg).max(axis=(1, 3))
                suppression[name].extend(np.round(100.0 * (peak < 5.0).mean(axis=1), 1).tolist() if k else [0.0] * len(raw))
        if sos_aeeg is not None:
            for name, (p, m) in aeeg_pairs.items():
                y = np.abs(sps.sosfiltfilt(sos_aeeg, (raw[:, p] - raw[:, m]).astype(np.float64), axis=-1))
                k = y.shape[-1] // seg
                env = 2 * y[:, : k * seg].reshape(len(y), k, seg).max(axis=2)  # peak-to-peak estimate
                aeeg[name]["min"].extend(np.percentile(env, 10, axis=1).tolist())
                aeeg[name]["max"].extend(np.percentile(env, 90, axis=1).tolist())
    ncols = len(next(iter(spec.values()))) if spec else 0
    # Asymmetry index: +1 all the power on the right, -1 all on the left, 0 equal.
    asymmetry = {}
    if side_power.get("left") and side_power.get("right"):
        left, right = np.array(side_power["left"]), np.array(side_power["right"])
        asymmetry = {"all": np.round((right - left) / (right + left + 1e-12), 3).tolist()}
    return {
        "duration": duration,
        "epoch_seconds": epoch_s,
        "times": [float(t + epoch_s / 2) for t in starts[:ncols]],
        "freqs": [float(x) for x in (freqs if freqs is not None else [])],
        "spectrogram": {k: np.round(np.array(v), 2).tolist() for k, v in spec.items()},
        "band_power": {k: {b: [round(x, 4) for x in vals] for b, vals in v.items()} for k, v in bands.items()},
        "aeeg": aeeg,
        "ratios": {"adr": adr, "suppression": {k: v for k, v in suppression.items() if v}, "asymmetry": asymmetry},
        "rhythmicity": {
            "freqs": [float(x) for x in f[rmask]] if rmask is not None and rmask.sum() >= 8 else [],
            "data": {k: np.round(np.array(v), 1).tolist() for k, v in rhythm.items() if v},
        },
    }
