"""Structured EEG findings in standardized critical care EEG terminology (ACNS).

The vocabulary below is the single source of truth: the API validates against
it, sends it to the browser for the pick-lists, and the PDF uses its labels.
Values are short codes; labels are what readers see.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# (code, label) pairs, in display order. "" (not assessed) is always allowed.
VOCAB: dict[str, list[tuple[str, str]]] = {
    "symmetry": [("symmetric", "Symmetric"), ("mild", "Mild asymmetry"), ("marked", "Marked asymmetry")],
    "side": [("left", "Left"), ("right", "Right")],
    "pdr": [("present", "Present"), ("absent", "Absent"), ("unclear", "Unclear")],
    "frequency": [("beta", "Beta"), ("alpha", "Alpha"), ("theta", "Theta"), ("delta", "Delta")],
    "continuity": [
        ("continuous", "Continuous"),
        ("nearly_continuous", "Nearly continuous"),
        ("discontinuous", "Discontinuous"),
        ("burst_suppression", "Burst suppression / burst attenuation"),
        ("suppression", "Suppression / attenuation"),
    ],
    "voltage": [("normal", "Normal"), ("low", "Low"), ("suppressed", "Suppressed")],
    "reactivity": [("reactive", "Reactive"), ("unreactive", "Unreactive"), ("sirpids_only", "SIRPIDs only"),
                   ("unclear", "Unclear"), ("not_tested", "Not tested")],
    "variability": [("present", "Present"), ("absent", "Absent"), ("unclear", "Unclear")],
    "ap_gradient": [("present", "Present"), ("absent", "Absent"), ("reverse", "Reverse")],
    "sleep_transients": [("normal", "Normal"), ("abnormal", "Present but abnormal"), ("absent", "Absent")],
    "sporadic": [("none", "None"), ("rare", "Rare (<1/h)"), ("occasional", "Occasional (≥1/h)"),
                 ("frequent", "Frequent (≥1/10 min)"), ("abundant", "Abundant (≥1/10 s)")],
    # Rhythmic and periodic patterns: main term 1 (extent) + main term 2 (kind) + modifiers.
    "extent": [("G", "Generalized"), ("L", "Lateralized"), ("BI", "Bilateral independent"),
               ("UI", "Unilateral independent"), ("Mf", "Multifocal")],
    "kind": [("PD", "Periodic discharges"), ("RDA", "Rhythmic delta activity"),
             ("SW", "Spike-and-wave / sharp-and-wave")],
    "plus": [("F", "+F (fast)"), ("R", "+R (rhythmic)"), ("S", "+S (sharp)"), ("FR", "+FR"), ("FS", "+FS")],
    "prevalence": [("continuous", "Continuous (≥90%)"), ("abundant", "Abundant (50–89%)"),
                   ("frequent", "Frequent (10–49%)"), ("occasional", "Occasional (1–9%)"), ("rare", "Rare (<1%)")],
    "duration": [("very_long", "Very long (≥1 h)"), ("long", "Long (5–59 min)"),
                 ("intermediate", "Intermediate (1–4.9 min)"), ("brief", "Brief (10–59 s)"),
                 ("very_brief", "Very brief (<10 s)")],
    "evolution": [("evolving", "Evolving"), ("fluctuating", "Fluctuating"), ("static", "Static")],
    "sharpness": [("spiky", "Spiky"), ("sharp", "Sharp"), ("sharply_contoured", "Sharply contoured"), ("blunt", "Blunt")],
    # Seizure log.
    "seizure": [("ESz", "Electrographic seizure"), ("ECSz", "Electroclinical seizure"),
                ("ESE", "Electrographic status epilepticus"), ("ECSE", "Electroclinical status epilepticus"),
                ("BIRDs", "BIRDs"), ("IIC", "Ictal-interictal continuum")],
}

BACKGROUND_FIELDS: list[tuple[str, str, str]] = [  # (field, vocabulary, label)
    ("symmetry", "symmetry", "Symmetry"),
    ("asymmetry_side", "side", "Lower / slower side"),
    ("pdr", "pdr", "Posterior dominant rhythm"),
    ("frequency", "frequency", "Predominant frequency"),
    ("continuity", "continuity", "Continuity"),
    ("voltage", "voltage", "Voltage"),
    ("reactivity", "reactivity", "Reactivity"),
    ("variability", "variability", "Variability"),
    ("ap_gradient", "ap_gradient", "Anterior-posterior gradient"),
    ("sleep_transients", "sleep_transients", "Stage N2 sleep transients"),
    ("sporadic", "sporadic", "Sporadic epileptiform discharges"),
]

MAX_PATTERNS = 20
MAX_SEIZURES = 500
_SPACE_RE = re.compile(r"\s+")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _codes(vocab: str) -> tuple[str, ...]:
    return ("",) + tuple(c for c, _ in VOCAB[vocab])


def label(vocab: str, code: str) -> str:
    return dict(VOCAB[vocab]).get(code, "")


def _line(v: str, n: int) -> str:
    """One line of free text: no control characters, collapsed spaces."""
    t = _SPACE_RE.sub(" ", _CONTROL_RE.sub(" ", v)).strip()
    if len(t) > n:
        raise ValueError(f"text is longer than {n} characters")
    return t


def _one_of(vocab: str):
    allowed = _codes(vocab)

    def check(v: str) -> str:
        if v not in allowed:
            raise ValueError(f"not a {vocab} term: {v[:20]}")
        return v

    return check


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Background(_Model):
    symmetry: str = ""
    asymmetry_side: str = ""
    pdr: str = ""
    pdr_hz: float | None = Field(None, ge=1, le=20)
    frequency: str = ""
    continuity: str = ""
    voltage: str = ""
    reactivity: str = ""
    variability: str = ""
    ap_gradient: str = ""
    sleep_transients: str = ""
    sporadic: str = ""
    sporadic_location: str = Field("", max_length=200)

    @model_validator(mode="after")
    def _terms(self):
        for f, vocab, _ in BACKGROUND_FIELDS:
            _one_of(vocab)(getattr(self, f))
        self.sporadic_location = _line(self.sporadic_location, 80)
        return self


class Pattern(_Model):
    extent: Literal["G", "L", "BI", "UI", "Mf"]
    kind: Literal["PD", "RDA", "SW"]
    plus: str = ""
    location: str = Field("", max_length=200)
    frequency_hz: float | None = Field(None, ge=0.1, le=30)
    prevalence: str = ""
    duration: str = ""
    evolution: str = ""
    sharpness: str = ""
    stimulus_induced: bool = False

    @model_validator(mode="after")
    def _terms(self):
        for f in ("plus", "prevalence", "duration", "evolution", "sharpness"):
            _one_of(f)(getattr(self, f))
        self.location = _line(self.location, 80)
        return self


class Seizure(_Model):
    start: float = Field(ge=0, le=60 * 86400)  # seconds from the start of the recording
    end: float | None = Field(None, ge=0, le=60 * 86400)
    kind: Literal["ESz", "ECSz", "ESE", "ECSE", "BIRDs", "IIC"] = "ESz"
    location: str = Field("", max_length=200)
    clinical: str = Field("", max_length=400)
    annotation_id: str | None = Field(None, max_length=36)  # the comment it came from

    @model_validator(mode="after")
    def _check(self):
        if self.end is not None and self.end < self.start:
            raise ValueError("a seizure can't end before it starts")
        self.location = _line(self.location, 80)
        self.clinical = _line(self.clinical, 200)
        return self


class Structured(_Model):
    background: Background = Field(default_factory=Background)
    patterns: list[Pattern] = Field(default_factory=list, max_length=MAX_PATTERNS)
    seizures: list[Seizure] = Field(default_factory=list, max_length=MAX_SEIZURES)

    @field_validator("seizures")
    @classmethod
    def _sorted(cls, v: list[Seizure]) -> list[Seizure]:
        return sorted(v, key=lambda s: s.start)


def normalize(raw: dict | None) -> dict:
    """Validated, canonical form. Empty findings are stored as {} so they don't change old hashes."""
    s = Structured.model_validate(raw or {})
    out = s.model_dump()
    return {} if is_empty(out) else out


def is_empty(s: dict | None) -> bool:
    if not s:
        return True
    bg = s.get("background") or {}
    return not s.get("patterns") and not s.get("seizures") and not any(v not in ("", None) for v in bg.values())


def pattern_term(p: dict) -> str:
    """ACNS shorthand, e.g. "LPD+F" or "SI-GRDA"."""
    return f"{'SI-' if p.get('stimulus_induced') else ''}{p['extent']}{p['kind']}{'+' + p['plus'] if p.get('plus') else ''}"


def vocab_out() -> dict:
    return {
        "vocab": {k: [{"code": c, "label": lbl} for c, lbl in v] for k, v in VOCAB.items()},
        "background": [{"field": f, "vocab": v, "label": lbl} for f, v, lbl in BACKGROUND_FIELDS],
    }
