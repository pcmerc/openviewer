"""Quantitative tools for a stretch of EEG: power spectrum and scalp maps."""

from __future__ import annotations

import numpy as np
from scipy import signal as sps

from .eeg import BANDS, Derivation, apply_filters, apply_montage, build_montage, display_label, filter_padding_seconds, is_scalp, normalize_label
from .formats import Recording
from .limits import MAX_ANALYSIS_VALUES, TooMuchData

MAX_SPECTRUM_SECONDS = 300.0
MAP_BANDS = {**BANDS, "total": (0.5, 30.0)}


def _read(rec: Recording, start_s: float, duration_s: float, pad_s: float) -> tuple[np.ndarray, int]:
    """Raw samples for [start, start+duration) plus up to ``pad_s`` of context before it; returns (data, lead)."""
    fs = rec.sampling_rate
    start = int(round(start_s * fs))
    n = int(round(duration_s * fs))
    pad = int(round(pad_s * fs))
    first = max(0, start - pad)
    if duration_s * rec.values_per_second > MAX_ANALYSIS_VALUES:
        raise TooMuchData("too much data for this recording's channel count and sampling rate; select a shorter stretch")
    raw, got = rec.read(first, n + (start - first))
    return raw, start - got


def spectrum(rec: Recording, start_s: float, duration_s: float, montage: str | list[Derivation], notch: float | None) -> dict:
    """Welch power spectrum per channel (µV²/Hz), band powers and the peak frequency.

    Computed on the montaged signal without the display's low/high filters, so
    the spectrum shows what was recorded; the mains notch is honoured.
    """
    fs = rec.sampling_rate
    derivs = montage if isinstance(montage, list) else build_montage(rec, montage)
    if not derivs:
        raise ValueError("montage has no channels in this recording")
    raw, lead = _read(rec, start_s, duration_s, 1.0 if notch else 0.0)
    x = apply_montage(rec, raw, derivs)
    if notch:
        x = apply_filters(x, fs, None, None, notch)
    x = x[:, max(0, lead):]
    if x.shape[1] < int(fs):
        raise ValueError("at least one second of data is needed")
    nper = min(x.shape[1], int(round(2 * fs)))  # 0.5 Hz resolution
    f, pxx = sps.welch(x.astype(np.float64), fs=fs, nperseg=nper, detrend="linear", axis=1)
    top = min(50.0, fs / 2)
    keep = (f >= 0.5) & (f <= top)
    channels = []
    for i, d in enumerate(derivs):
        p = pxx[i]
        tm = (f >= 0.5) & (f < min(30.0, top))  # relative power is of 0.5-30 Hz
        total = float(np.trapezoid(p[tm], f[tm]))
        bands = {}
        for b, (lo, hi) in BANDS.items():
            m = (f >= lo) & (f < hi)
            bands[b] = float(np.trapezoid(p[m], f[m])) if m.sum() > 1 else 0.0
        pk = (f >= 1.0) & (f <= min(30.0, top))
        channels.append({
            "label": d.label,
            "psd": [round(float(v), 4) for v in p[keep]],
            "band_power": {b: round(v, 3) for b, v in bands.items()},  # µV²
            "relative": {b: round(v / total, 4) if total > 0 else 0.0 for b, v in bands.items()},
            "peak_hz": round(float(f[pk][np.argmax(p[pk])]), 2) if pk.any() else None,
        })
    return {
        "start": start_s,
        "duration": x.shape[1] / fs,
        "freqs": [round(float(v), 3) for v in f[keep]],
        "channels": channels,
        "bands": {b: list(r) for b, r in BANDS.items()},
    }


def _scalp(rec: Recording) -> list[tuple[str, int]]:
    """Scalp electrodes (no ear or mastoid references), one per normalized name."""
    seen: dict[str, int] = {}
    for lbl, idx in rec.channels:
        if is_scalp(lbl):
            seen.setdefault(normalize_label(lbl), idx)
    return list(seen.items())


def scalp_map(
    rec: Recording, mode: str, t_s: float, start_s: float, duration_s: float, band: str,
    lff: float | None, hff: float | None, notch: float | None,
) -> dict:
    """Values per scalp electrode on the common average reference.

    mode "voltage": the filtered potential at time ``t_s`` (µV).
    mode "power": band power over [start, start+duration) (µV²).
    """
    fs = rec.sampling_rate
    elec = _scalp(rec)
    if len(elec) < 4:
        raise ValueError("a scalp map needs at least four EEG electrodes")
    idx = [i for _, i in elec]
    if mode == "voltage":
        win = 1.0
        raw, lead = _read(rec, max(0.0, t_s - win / 2), win, filter_padding_seconds(lff))
        x = raw[idx].astype(np.float64)
        x = x - x.mean(axis=0, keepdims=True)
        x = apply_filters(x.astype(np.float32), fs, lff, hff, notch)
        k = max(0, lead) + int(round((t_s - max(0.0, t_s - win / 2)) * fs))
        if k >= x.shape[1]:
            raise ValueError("no data at that time")
        values = x[:, k]
        unit = "µV"
    elif mode == "power":
        if band not in MAP_BANDS:
            raise ValueError("unknown band")
        raw, lead = _read(rec, start_s, duration_s, 1.0 if notch else 0.0)
        x = raw[idx].astype(np.float64)
        x = x - x.mean(axis=0, keepdims=True)
        if notch:
            x = apply_filters(x.astype(np.float32), fs, None, None, notch).astype(np.float64)
        x = x[:, max(0, lead):]
        if x.shape[1] < int(fs):
            raise ValueError("at least one second of data is needed")
        f, pxx = sps.welch(x, fs=fs, nperseg=min(x.shape[1], int(2 * fs)), detrend="linear", axis=1)
        lo, hi = MAP_BANDS[band]
        m = (f >= lo) & (f < hi)
        values = np.trapezoid(pxx[:, m], f[m], axis=1) if m.sum() > 1 else np.zeros(len(idx))
        unit = "µV²"
    else:
        raise ValueError("unknown map mode")
    labels = {normalize_label(lbl): display_label(lbl) for lbl, _ in rec.channels}
    return {
        "mode": mode,
        "unit": unit,
        "band": band if mode == "power" else None,
        "t": t_s if mode == "voltage" else None,
        "start": start_s if mode == "power" else None,
        "duration": duration_s if mode == "power" else None,
        "electrodes": [{"name": n, "label": labels.get(n, n), "value": round(float(v), 3)} for (n, _), v in zip(elec, values)],
    }
