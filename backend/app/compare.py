"""What changed between the standardized findings of two reports on one patient."""

from __future__ import annotations

import re

from . import acns

NOT_ASSESSED = "Not assessed"
_WORD_RE = re.compile(r"[^\W_]+")


def name_key(name: str) -> frozenset[str]:
    """A patient name as a set of words, so "Doe, Jane" and "Jane Doe" compare equal."""
    return frozenset(_WORD_RE.findall((name or "").casefold()))


def _fmt(seconds: float) -> str:
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min" if m else f"{h} h"


def _pattern_detail(p: dict) -> str:
    parts = [p.get("location", ""), f"{p['frequency_hz']:g} Hz" if p.get("frequency_hz") else ""]
    parts += [acns.label(k, p.get(k, "")).split(" (")[0].lower() for k in ("prevalence", "evolution")]
    return ", ".join(x for x in parts if x)


def _seizures(items: list[dict]) -> str:
    if not items:
        return "None logged"
    kinds: dict[str, int] = {}
    for z in items:
        kinds[z.get("kind", "ESz")] = kinds.get(z.get("kind", "ESz"), 0) + 1
    total = sum(max(0.0, z["end"] - z["start"]) for z in items if z.get("end") is not None)
    what = ", ".join(f"{n} {k}" for k, n in kinds.items())
    return f"{what} ({_fmt(total)} in all)" if total > 0 else what


def changes(before: dict | None, after: dict | None) -> list[dict]:
    """Differences from the earlier findings to the later ones, as rows of {what, before, after}.

    Only terms a reader picked are compared; free-text sections are not.
    """
    b, a = before or {}, after or {}
    out: list[dict] = []

    def row(what: str, x: str, y: str) -> None:
        if x != y:
            out.append({"what": what, "before": x or NOT_ASSESSED, "after": y or NOT_ASSESSED})

    bb, ab = b.get("background") or {}, a.get("background") or {}
    for field, vocab, lbl in acns.BACKGROUND_FIELDS:
        row(lbl, acns.label(vocab, bb.get(field) or ""), acns.label(vocab, ab.get(field) or ""))
    row("Posterior dominant rhythm frequency",
        f"{bb['pdr_hz']:g} Hz" if bb.get("pdr_hz") else "", f"{ab['pdr_hz']:g} Hz" if ab.get("pdr_hz") else "")

    # Rhythmic and periodic patterns, matched by their ACNS term (e.g. LPD+F).
    bp: dict[str, dict] = {}
    for p in b.get("patterns") or []:
        bp.setdefault(acns.pattern_term(p), p)
    ap: dict[str, dict] = {}
    for p in a.get("patterns") or []:
        ap.setdefault(acns.pattern_term(p), p)
    for term in list(bp) + [t for t in ap if t not in bp]:
        x, y = bp.get(term), ap.get(term)
        if x is None:
            out.append({"what": term, "before": "Not reported", "after": _pattern_detail(y) or "Present"})
        elif y is None:
            out.append({"what": term, "before": _pattern_detail(x) or "Present", "after": "Not reported"})
        elif _pattern_detail(x) != _pattern_detail(y):
            out.append({"what": term, "before": _pattern_detail(x) or "Present", "after": _pattern_detail(y) or "Present"})

    bz, az = b.get("seizures") or [], a.get("seizures") or []
    if _seizures(bz) != _seizures(az):
        out.append({"what": "Seizures and ictal-interictal patterns", "before": _seizures(bz), "after": _seizures(az)})
    return out
