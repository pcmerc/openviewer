"""Activation procedures and sleep stages, read from the study's comments.

Protocol marks are ordinary comments in a reserved category, so they are
written to the study file, searched and exported like any other comment:

    Hyperventilation     text "Start" or "End"
    Photic stimulation   text "10 Hz" (a flash rate) or "End"
    Eyes open / Eyes closed
    Sleep stage          text "Awake", "N1", "N2", "N3" or "REM"

Each mark is a point in time; the stretches are worked out here. A comment
with a length is taken as the whole stretch. Technologist comments from the
study file that begin with the usual wording ("HV start", "Photic 10 Hz",
"Eyes closed", "Stage N2") are recognised as well.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

HV = "Hyperventilation"
PHOTIC = "Photic stimulation"
EYES_OPEN = "Eyes open"
EYES_CLOSED = "Eyes closed"
STAGE = "Sleep stage"
CATEGORIES = (HV, PHOTIC, EYES_OPEN, EYES_CLOSED, STAGE)
STAGES = ("Awake", "N1", "N2", "N3", "REM")

# With no end mark a stretch is drawn this long and reported as open.
OPEN_HV_SECONDS = 180.0
OPEN_PHOTIC_SECONDS = 10.0
MAX_ITEMS = 500
MAX_TEXT = 500  # of one comment; a file can hold much longer ones

_END_RE = re.compile(r"\b(end|ends|ended|stop|stops|stopped|off|finish|finished|over|done|post)\b", re.I)
_RATE_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\s*(?:hz|/\s*s(?:ec)?\b|fps|per\s+sec)", re.I)
_HV_RE = re.compile(r"^\W*(?:(?:start|begin|end|stop|post)\w*\s+(?:of\s+)?)?(?:hv|hyperventilat\w*|overbreath\w*)\b", re.I)
_PHOTIC_RE = re.compile(r"^\W*(?:(?:start|begin|end|stop|post)\w*\s+(?:of\s+)?)?(?:photic|ips|flash\w*|strobe)\b", re.I)
_EYES_RE = re.compile(r"^\W*eyes?\s+(open|opened|opening|closed|close|closure|shut)\b", re.I)
_STAGE_RE = re.compile(r"^\W*(?:(?:sleep\s+)?stage\s+|sleep\s*(?:[:\-]\s*)?)?(awake|wake|wakefulness|drowsy|drowsiness|n1|n2|n3|rem|i{1,3}|[123])\b", re.I)
_STAGE_WORDS = {
    "awake": "Awake", "wake": "Awake", "wakefulness": "Awake",
    "drowsy": "N1", "drowsiness": "N1", "n1": "N1", "i": "N1", "1": "N1",
    "n2": "N2", "ii": "N2", "2": "N2",
    "n3": "N3", "iii": "N3", "3": "N3",
    "rem": "REM",
}
# File comments are free text; only these categories are read for wording.
_PLAIN_CATEGORIES = {"", "event", "note"}


def classify(category: str, text: str) -> tuple[str, object] | None:
    """What a comment says about the protocol, or None.

    Returns one of ("hv", "start" | "end"), ("photic", rate | None for end),
    ("eyes", "open" | "closed"), ("stage", name).
    """
    category = (category or "").strip()
    text = (text or "")[:MAX_TEXT].strip()
    if category == HV:
        return ("hv", "end" if _END_RE.search(text) else "start")
    if category == PHOTIC:
        m = _RATE_RE.search(text) or re.fullmatch(r"(\d{1,2}(?:\.\d)?)", text)
        if m:
            return ("photic", float(m.group(1)))
        return ("photic", None) if _END_RE.search(text) else ("photic", 0.0)
    if category == EYES_OPEN:
        return ("eyes", "open")
    if category == EYES_CLOSED:
        return ("eyes", "closed")
    if category == STAGE:
        m = _STAGE_RE.match(text)
        return ("stage", _STAGE_WORDS[m.group(1).lower()]) if m else None
    if category.lower() not in _PLAIN_CATEGORIES:
        return None
    if _HV_RE.match(text):
        return ("hv", "end" if _END_RE.search(text) else "start")
    if _PHOTIC_RE.match(text):
        m = _RATE_RE.search(text)
        if m:
            return ("photic", float(m.group(1)))
        return ("photic", None) if _END_RE.search(text) else ("photic", 0.0)
    m = _EYES_RE.match(text)
    if m:
        return ("eyes", "open" if m.group(1).lower().startswith("open") else "closed")
    # A stage needs the word "stage", or a stage name that is the whole comment
    # or follows "sleep", so that "REM artifact" or "2 spikes" is not a stage.
    m = _STAGE_RE.match(text)
    if m:
        word = m.group(1).lower()
        numeric = word.isdigit() or word in {"i", "ii", "iii"}
        says_stage = bool(re.match(r"^\W*(sleep\s+)?stage\b", text, re.I))
        says_sleep = bool(re.match(r"^\W*sleep\b", text, re.I))
        if says_stage or (not numeric and (says_sleep or m.end() == len(text))):
            return ("stage", _STAGE_WORDS[word])
    return None


def _fmt(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def _rate(r: float) -> str:
    return f"{r:g}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def summarize(comments: Iterable[tuple[float, float, str, str]], duration: float) -> dict:
    """Stretches and a plain-language summary from (onset, length, category, text) comments.

    The summary says what was done and for how long, never what it showed.
    """
    duration = max(0.0, float(duration or 0))
    marks = []
    for onset, length, category, text in sorted(comments, key=lambda c: c[0]):
        k = classify(category, text)
        if k and onset >= 0:
            marks.append((float(onset), max(0.0, float(length or 0)), k[0], k[1]))
    marks = marks[:MAX_ITEMS * 4]

    def clip(t: float) -> float:
        return round(min(duration, t) if duration else t, 2)

    hv: list[dict] = []
    open_hv: float | None = None
    for onset, length, kind, val in marks:
        if kind != "hv":
            continue
        if length > 0:
            hv.append({"start": clip(onset), "end": clip(onset + length), "open": False})
            open_hv = None
        elif val == "start":
            if open_hv is not None and onset - open_hv <= 2 * OPEN_HV_SECONDS:
                continue  # marked twice (say, by the technologist and by a reader)
            if open_hv is not None:
                hv.append({"start": clip(open_hv), "end": clip(min(onset, open_hv + OPEN_HV_SECONDS)), "open": True})
            open_hv = onset
        elif open_hv is not None:
            hv.append({"start": clip(open_hv), "end": clip(onset), "open": False})
            open_hv = None
    if open_hv is not None:
        hv.append({"start": clip(open_hv), "end": clip(open_hv + OPEN_HV_SECONDS), "open": True})

    photic: list[dict] = []
    ph = [(o, ln, v) for o, ln, k, v in marks if k == "photic"]
    for i, (onset, length, rate) in enumerate(ph):
        if rate is None:
            continue  # an end mark only closes the train before it
        nxt = ph[i + 1][0] if i + 1 < len(ph) else None
        if length > 0:
            end, is_open = onset + length, False
        elif nxt is not None and nxt - onset <= 120:
            end, is_open = nxt, False
        else:
            end, is_open = onset + OPEN_PHOTIC_SECONDS, True
        photic.append({"start": clip(onset), "end": clip(end), "rate": rate or None, "open": is_open})

    eyes = [{"t": clip(o), "state": v} for o, _, k, v in marks if k == "eyes"]

    stages: list[dict] = []
    st = [(o, ln, v) for o, ln, k, v in marks if k == "stage"]
    for i, (onset, length, name) in enumerate(st):
        end = st[i + 1][0] if i + 1 < len(st) else max(duration, onset)
        if stages and stages[-1]["stage"] == name and abs(stages[-1]["end"] - clip(onset)) < 0.01:
            stages[-1]["end"] = clip(end)
        elif end > onset:
            stages.append({"start": clip(onset), "end": clip(end), "stage": name})
    stage_seconds = {s: 0.0 for s in STAGES}
    for s in stages:
        stage_seconds[s["stage"]] += s["end"] - s["start"]
    stage_seconds = {k: round(v, 1) for k, v in stage_seconds.items()}

    hv, photic, eyes, stages = hv[:MAX_ITEMS], photic[:MAX_ITEMS], eyes[:MAX_ITEMS], stages[:MAX_ITEMS]

    lines: list[str] = []
    if hv:
        closed = [h for h in hv if not h["open"]]
        if closed and len(closed) == len(hv):
            total = sum(h["end"] - h["start"] for h in closed)
            lines.append(f"Hyperventilation was performed for {_fmt(total)}" + (f" ({len(hv)} periods)." if len(hv) > 1 else "."))
        else:
            lines.append("Hyperventilation was performed (the end was not marked).")
    if photic:
        rates = sorted({p["rate"] for p in photic if p["rate"]})
        if rates:
            span = f"{_rate(rates[0])} to {_rate(rates[-1])} Hz" if len(rates) > 2 else _join([_rate(r) for r in rates]) + " Hz"
            detail = f" ({', '.join(_rate(r) for r in rates)} Hz)" if len(rates) > 2 else ""
            lines.append(f"Photic stimulation was performed at {span}{detail}.")
        else:
            lines.append("Photic stimulation was performed.")
    if eyes:
        lines.append("Eye opening and eye closure were tested." if {e["state"] for e in eyes} == {"open", "closed"}
                     else f"Eye {'opening' if eyes[0]['state'] == 'open' else 'closure'} was tested.")
    if stages:
        names = {"Awake": "wakefulness", "N1": "N1 sleep (drowsiness)", "N2": "N2 sleep", "N3": "N3 sleep", "REM": "REM sleep"}
        seen = [s for s in STAGES if stage_seconds[s] > 0]
        parts = [f"{names[s]} ({_fmt(stage_seconds[s])})" for s in seen]
        if parts:
            lines.append(f"States marked: {_join(parts)}.")
    return {
        "hv": hv,
        "photic": photic,
        "eyes": eyes,
        "stages": stages,
        "stage_seconds": stage_seconds,
        "marks": len(marks),
        "text": " ".join(lines),
    }
