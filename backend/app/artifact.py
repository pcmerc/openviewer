"""Artifact reduction for display.

The EEG is separated into independent components, the components that look
like eye movement, muscle, heartbeat or a single electrode popping are taken
out, and the rest is put back together. It is an aid for reading through
artifact, not a validated signal-processing device: it can leave artifact in
and it can take cerebral activity out, so it is off unless the reader turns
it on, the screen says when it is on, and the recording itself is never
changed.

How it works

* The recording is cut into fixed blocks of ``BLOCK_SECONDS`` that overlap by
  half and start at multiples of half a block, so what a reader sees at a
  given time does not depend on the page length or where the page starts.
  Overlapping blocks are cross-faded, which keeps the result continuous.
* In each block the EEG channels (as recorded, before any montage) are
  high-passed at ``HIGHPASS_HZ`` and separated twice, each time with the
  method that suits the artifact, and a component is taken out only if it
  fits a description that cerebral activity rarely fits:

  1. FastICA, which finds sources made of separate large deflections:

     eye        slow, largest by far at Fp1 and Fp2 with the same sign
                (blinks and vertical movement) or at F7 and F8 with opposite
                signs (sideways movement)
     ecg        follows the ECG channel (only when the recording has one)

     Background EEG has no such sources, so what FastICA makes of it is
     arbitrary; that is why nothing else is judged from these components.

  2. On what is left, canonical correlation between the signal and itself
     one sample later, which orders sources from smooth to noise-like and
     does not depend on their shape:

     muscle     most of its power above 25 Hz, spread over a wide band
                rather than at one frequency (which would be a fast rhythm,
                such as the start of a seizure), and large enough to be more
                than amplifier noise

* An eye component is subtracted only below ``EYE_BELOW_HZ`` and a muscle
  component only above ``MUSCLE_ABOVE_HZ``. Two sources at the same place
  cannot be told apart by where they are, so a spike under a blink or under
  muscle at the same electrode ends up in the artifact's component; limiting
  what is subtracted to the artifact's own frequencies leaves most of the
  spike in.

Left in on purpose: anything on a single electrode. An electrode pop and a
spike seen at one electrode look the same to this method, and taking out a
spike is the worse mistake.

* What is subtracted is the removed components' contribution above the
  high-pass; slower drift is left as it is.

Needs at least ``MIN_CHANNELS`` EEG channels: with fewer there is not enough
spatial information to tell sources apart.
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict

import numpy as np
from scipy import signal as sps

from .eeg import is_eeg, normalize_label
from .formats import Recording

BLOCK_SECONDS = 20.0
HIGHPASS_HZ = 0.5
MIN_CHANNELS = 8
MAX_CHANNELS = 64
MIN_BLOCK_SECONDS = 6.0  # a shorter stretch (the end of a recording in progress) is left as it is
FIT_RATE = 256.0  # the separation is worked out at about this rate; faster recordings are reduced for it
CACHE_BYTES = 64 * 1024 * 1024
MUSCLE_MIN_UV = 4.0  # a noise-like component smaller than this at its largest electrode is left in
MUSCLE_ABOVE_HZ = 15.0  # a muscle component is taken out above this frequency only
EYE_BELOW_HZ = 10.0  # an eye component is taken out below this frequency only
MUSCLE_MAX_PEAK = 0.35  # at most this share of the fast power within 5 Hz: wide-band, not a rhythm
KINDS = ("eye", "muscle", "ecg")

_ECG_NAMES = ("ECG", "EKG")


def eeg_columns(info: Recording) -> list[tuple[str, int]]:
    """(normalized name, column) of the channels artifact reduction works on."""
    return [(normalize_label(lbl), idx) for lbl, idx in info.channels if is_eeg(lbl)]


def ecg_column(info: Recording) -> int | None:
    for lbl, idx in info.channels:
        if normalize_label(lbl).startswith(_ECG_NAMES):
            return idx
    return None


def available(info: Recording) -> bool:
    return MIN_CHANNELS <= len(eeg_columns(info)) <= MAX_CHANNELS and info.sampling_rate >= 100


# ---------------------------------------------------------------- separation


def _fastica(z: np.ndarray, max_iter: int = 50, tol: float = 1e-5) -> np.ndarray:
    """Symmetric FastICA (tanh) on whitened data, rows = signals. Returns the rotation W.

    Starts from the identity, so the same data always gives the same answer.
    The sources this is used for (blinks, heartbeat) settle within a few tens
    of steps. Background EEG never settles, having no such sources, and what
    its components look like is not used; hence the low limit on steps.
    """
    r, n = z.shape
    w = np.eye(r)
    for _ in range(max_iter):
        g = np.tanh(w @ z)
        w_new = (g @ z.T) / n - np.diag((1.0 - g * g).mean(axis=1)) @ w
        # Symmetric decorrelation: W <- (W W^T)^(-1/2) W
        s, u = np.linalg.eigh(w_new @ w_new.T)
        w_new = (u * (1.0 / np.sqrt(np.maximum(s, 1e-12)))) @ u.T @ w_new
        done = np.max(np.abs(np.abs(np.einsum("ij,ij->i", w_new, w)) - 1.0)) < tol
        w = w_new
        if done:
            break
    return w


def _kurtosis(x: np.ndarray) -> np.ndarray:
    x = x - x.mean(axis=1, keepdims=True)
    v = (x * x).mean(axis=1)
    return (x ** 4).mean(axis=1) / np.maximum(v * v, 1e-30) - 3.0


def _band_fractions(s: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each component, of its 1-100 Hz power (mains excluded): the share below 4 Hz and the share above 25 Hz.

    Third: of the power above 25 Hz, the largest share that falls within any
    5 Hz. Near 1 for a rhythm, small for wide-band noise such as muscle.
    """
    f, p = sps.welch(s, fs=fs, nperseg=min(s.shape[1], int(2 * fs)), axis=1)
    top = min(100.0, fs / 2 - 1)
    mains = ((f > 47) & (f < 53)) | ((f > 57) & (f < 63))
    band = (f >= 1.0) & (f <= top) & ~mains
    total = np.maximum(p[:, band].sum(axis=1), 1e-30)
    low = p[:, band & (f < 4.0)].sum(axis=1) / total
    fast = p[:, band & (f > 25.0)]
    high = fast.sum(axis=1) / total
    width = max(1, int(round(5.0 / (f[1] - f[0]))))
    if fast.shape[1] > width:
        csum = np.cumsum(np.pad(fast, ((0, 0), (1, 0))), axis=1)
        peak = (csum[:, width:] - csum[:, :-width]).max(axis=1) / np.maximum(fast.sum(axis=1), 1e-30)
    else:
        peak = np.ones(s.shape[0])
    return low, high, peak


def classify(s: np.ndarray, a: np.ndarray, names: list[str], ecg: np.ndarray | None, fs: float) -> list[str | None]:
    """Which FastICA components are eye or ECG artifact (None: kept).

    ``s``: components (rows) at ``fs``; ``a``: mixing matrix (channels x components).
    """
    share = a * a / np.maximum((a * a).sum(axis=0, keepdims=True), 1e-30)  # each electrode's share of the component
    low = _band_fractions(s, fs)[0]
    kurt = _kurtosis(s)
    pos = {n: i for i, n in enumerate(names)}
    out: list[str | None] = []
    for j in range(s.shape[0]):
        kind = None
        if ecg is not None and abs(np.corrcoef(s[j], ecg)[0, 1]) > 0.5:
            kind = "ecg"
        elif low[j] > 0.5 and kurt[j] > 3.0 and _eye_field(share[:, j], a[:, j], pos):
            kind = "eye"
        out.append(kind)
    return out


def _eye_field(share: np.ndarray, a: np.ndarray, pos: dict[str, int]) -> bool:
    def pair(x: str, y: str, same_sign: bool) -> bool:
        if x not in pos or y not in pos:
            return False
        i, k = pos[x], pos[y]
        return share[i] + share[k] > 0.45 and (a[i] * a[k] > 0) == same_sign and min(share[i], share[k]) > 0.08
    return pair("FP1", "FP2", True) or pair("F7", "F8", False)


def separate(x: np.ndarray, names: list[str], ecg: np.ndarray | None, fs: float) -> tuple[np.ndarray, set[str]]:
    """The artifact in a block: (array like ``x``, kinds found).

    ``x``: high-passed EEG, channels x samples, at ``fs``. ``ecg``: the ECG over the same samples, or None.
    """
    c, n = x.shape
    art = np.zeros_like(x)
    live = np.flatnonzero(x.std(axis=1) > 0.05)  # a flat channel (disconnected, or all zeros) is left out
    if live.size < MIN_CHANNELS:
        return art, set()
    q = max(1, int(fs // FIT_RATE))
    xl = x[live]
    xd = sps.resample_poly(xl, 1, q, axis=1) if q > 1 else xl
    xd = xd - xd.mean(axis=1, keepdims=True)
    ed = None
    if ecg is not None and ecg.std() > 1e-6:
        ed = sps.resample_poly(ecg, 1, q) if q > 1 else ecg
    xc = xl - xl.mean(axis=1, keepdims=True)
    found: set[str] = set()
    removed = np.zeros_like(xl)

    # 1. Sources made of separate large deflections: eye, ECG.
    parts = _whiten(xd)
    if parts is None:
        return art, set()
    white, colour = parts
    w = _fastica(white @ xd)
    unmix, mix = w @ white, colour @ w.T
    kinds = classify(unmix @ xd, mix, [names[i] for i in live], ed, fs / q)
    bad = [j for j, k in enumerate(kinds) if k]
    if bad:
        comps = unmix[bad] @ xc
        for row, j in enumerate(bad):
            if kinds[j] == "eye":  # only the slow part: anything fast that got into the component stays
                comps[row] = _filter(comps[row], fs, EYE_BELOW_HZ, "lowpass")
        removed += mix[:, bad] @ comps
        rest = xc - removed
        xd = sps.resample_poly(rest, 1, q, axis=1) if q > 1 else rest
        found |= {kinds[j] for j in bad}

    # 2. Noise-like sources: muscle.
    parts = _whiten(xd)
    if parts is not None:
        white, colour = parts
        z = white @ xd
        lagged = z[:, :-1] @ z[:, 1:].T / (z.shape[1] - 1)
        _, u = np.linalg.eigh((lagged + lagged.T) / 2)
        unmix, mix = u.T @ white, colour @ u
        _, high, peak = _band_fractions(unmix @ xd, fs / q)
        bad = [j for j in range(mix.shape[1])
               if high[j] > 0.5 and peak[j] < MUSCLE_MAX_PEAK and np.abs(mix[:, j]).max() >= MUSCLE_MIN_UV]
        if bad:
            # Only the fast part: a spike at the same electrode keeps its shape below that.
            removed += mix[:, bad] @ _filter(unmix[bad] @ (xc - removed), fs, MUSCLE_ABOVE_HZ, "highpass")
            found.add("muscle")
    art[live] = removed
    return art, found


def _filter(x: np.ndarray, fs: float, hz: float, kind: str) -> np.ndarray:
    return sps.sosfiltfilt(sps.butter(4, hz, btype=kind, fs=fs, output="sos"), x, axis=-1)


def _whiten(x: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """(whitening matrix r x c, its inverse c x r) for zero-mean rows, or None if there is nothing to separate."""
    evals, evecs = np.linalg.eigh(x @ x.T / x.shape[1])
    keep = evals > evals.max() * 1e-7
    if keep.sum() < 2:
        return None
    return (evecs[:, keep] / np.sqrt(evals[keep])).T, evecs[:, keep] * np.sqrt(evals[keep])


# ---------------------------------------------------------------- blocks and cache

_cache: OrderedDict[tuple, tuple[np.ndarray, frozenset[str]]] = OrderedDict()
_cache_size = 0
_lock = threading.Lock()
_working: dict[tuple, threading.Lock] = {}  # one computation per block at a time; others wait for its result


def _identity(info: Recording) -> tuple:
    try:
        st = os.stat(info.files[0])
        return (info.files[0], st.st_dev, st.st_ino)
    except (OSError, IndexError):
        return (id(info),)


def _highpass(x: np.ndarray, fs: float) -> np.ndarray:
    sos = sps.butter(2, HIGHPASS_HZ, btype="highpass", fs=fs, output="sos")
    return sps.sosfiltfilt(sos, x, axis=-1)


def block_artifact(info: Recording, b: int) -> tuple[np.ndarray, frozenset[str]]:
    """The artifact in block ``b``: (EEG channels x samples, float32), and the kinds found."""
    fs = info.sampling_rate
    hop = int(round(BLOCK_SECONDS / 2 * fs))
    start = b * hop
    n = max(0, min(2 * hop, info.sample_count() - start))
    cols = eeg_columns(info)
    if n < MIN_BLOCK_SECONDS * fs:
        return np.zeros((len(cols), n), dtype=np.float32), frozenset()
    key = (*_identity(info), fs, len(cols), b, n)
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
        busy = _working.setdefault(key, threading.Lock())
    with busy:
        try:
            with _lock:
                hit = _cache.get(key)
            if hit is not None:  # worked out by another request while this one waited
                return hit
            return _compute_block(info, key, start, n, cols)
        finally:
            with _lock:
                _working.pop(key, None)


def _compute_block(info: Recording, key: tuple, start: int, n: int, cols: list[tuple[str, int]]) -> tuple[np.ndarray, frozenset[str]]:
    global _cache_size
    fs = info.sampling_rate
    pad = int(round(2 * fs))  # for the high-pass to settle
    raw, first = info.read(max(0, start - pad), n + pad + (start - max(0, start - pad)))
    lead = start - first
    x = _highpass(raw[[i for _, i in cols]].astype(np.float64), fs)[:, lead: lead + n]
    ecg_col = ecg_column(info)
    ecg = _highpass(raw[ecg_col].astype(np.float64), fs)[lead: lead + n] if ecg_col is not None else None
    art, kinds = separate(x, [name for name, _ in cols], ecg, fs)
    out = (art.astype(np.float32), frozenset(kinds))
    with _lock:
        if key not in _cache:
            _cache[key] = out
            _cache_size += out[0].nbytes
            while _cache_size > CACHE_BYTES and len(_cache) > 1:
                _, old = _cache.popitem(last=False)
                _cache_size -= old[0].nbytes
    return out


def reduce(info: Recording, raw: np.ndarray, first: int) -> tuple[np.ndarray, list[str]]:
    """``raw`` (all channels, starting at sample ``first``) with the artifact taken out of its EEG channels.

    Returns a new array and the kinds of artifact that were removed in it.
    """
    n = raw.shape[1]
    if n == 0 or not available(info):
        return raw, []
    fs = info.sampling_rate
    hop = int(round(BLOCK_SECONDS / 2 * fs))
    cols = [i for _, i in eeg_columns(info)]
    art = np.zeros((len(cols), n), dtype=np.float64)
    weight = np.zeros(n, dtype=np.float64)
    found: set[str] = set()
    for b in range(max(0, first // hop - 1), (first + n - 1) // hop + 1):
        block, kinds = block_artifact(info, b)
        size = block.shape[1]
        lo, hi = max(first, b * hop), min(first + n, b * hop + size)
        if hi <= lo:
            continue
        # A block counts most in its middle and fades towards its ends, so
        # two overlapping blocks blend into each other.
        k = np.arange(lo - b * hop, hi - b * hop)
        w = np.sin(np.pi * (k + 0.5) / (2 * hop)) ** 2 + 1e-3
        art[:, lo - first: hi - first] += block[:, k] * w
        weight[lo - first: hi - first] += w
        if kinds and np.abs(block[:, k]).max() > 0:
            found |= kinds
    out = raw.astype(np.float32, copy=True)
    out[cols] -= (art / np.maximum(weight, 1e-9)).astype(np.float32)
    return out, [k for k in KINDS if k in found]
