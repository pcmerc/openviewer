"""The interpretation report as a PDF (signed or draft), laid out with pdf.py."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from . import acns
from .pdf import Document
from .reporting import SECTIONS

RED = (0.75, 0.1, 0.1)


def hms(secs: float) -> str:
    s = int(round(max(0.0, secs)))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def span(secs: float) -> str:
    s = int(round(max(0.0, secs)))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s"
    return f"{s // 3600} h {s % 3600 // 60} min"


class Clock:
    """Recording offset to time of day, from [SampleTimes] sync points or the start time."""

    def __init__(self, test_time: str, sample_times: list, rate: float):
        self.st, self.rate = sample_times or [], rate or 0
        m = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?", test_time or "")
        self.start = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3] or 0) if m else None
        if self.st and self.rate:
            self.start = self.st[0][1] - self.st[0][0] / self.rate

    def at(self, t: float) -> str:
        if self.st and self.rate:
            s = t * self.rate
            i = 0
            while i + 1 < len(self.st) and self.st[i + 1][0] <= s:
                i += 1
            c = self.st[i][1] + (s - self.st[i][0]) / self.rate
        elif self.start is not None:
            c = self.start + t
        else:
            return ""
        return hms(c % 86400)


def _utc(iso: str | None) -> str:
    if not iso:
        return ""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _day_title(d: dict) -> str:
    """"Day 2  |  2026-12-16  |  signed by ..." for a daily note."""
    parts = [f"Day {d['index'] + 1}"]
    if d.get("date"):
        parts.append(d["date"])
    parts.append(span(max(0.0, d["end"] - d["start"])))
    if d["status"] == "signed":
        parts.append(f"signed by {d.get('signed_by') or '-'} on {_utc(d.get('signed_at'))}")
    else:
        parts.append("not signed")
    return "  |  ".join(parts)


def build(study, loc_name: str, rep: dict, clock: Clock, generated_by: str, daily_notes: list[dict] | None = None) -> bytes:
    draft = rep["status"] != "signed"
    waiting = rep["status"] == "submitted"
    mark = "AWAITING CO-SIGNATURE, NOT SIGNED" if waiting else "DRAFT, NOT SIGNED"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    who = study.patient_name or "Patient"
    doc = Document(
        title=f"EEG report {study.test_date}".strip(),
        header=f"EEG report  |  {who}  |  MRN {study.patient_id or '-'}" + (f"  |  {mark}" if draft else ""),
        footer=f"OpenViewer  |  study {study.id[:8]}  |  generated {now} by {generated_by}",
    )
    doc.space(6)
    doc.text(54, doc.y - 18, "EEG report", "F2", 20)
    if draft:
        doc.text(190, doc.y - 18, mark.replace(",", " -"), "F2", 12, RED)
    doc.space(30)

    doc.heading("Patient")
    doc.grid([("Name", who), ("MRN", study.patient_id), ("Sex", study.patient_sex), ("Date of birth", study.birth_date)])
    doc.heading("Recording")
    chans = f"{study.channel_count} @ {study.sampling_rate:g} Hz" if study.channel_count else ""
    doc.grid([("Recorded", study.test_date), ("Start", clock.at(0)), ("Duration", span(study.duration_seconds)),
              ("Channels", chans), ("Location", loc_name)])

    for key, label in SECTIONS:
        text = (rep["sections"].get(key) or "").strip()
        if text:
            doc.heading(label)
            doc.paragraph(text)

    s = rep.get("structured") or {}
    bg = s.get("background") or {}
    rows = []
    for f, vocab, lbl in acns.BACKGROUND_FIELDS:
        if f == "asymmetry_side":
            continue  # shown with symmetry
        v = acns.label(vocab, bg.get(f, ""))
        if f == "symmetry" and v and bg.get("asymmetry_side") and bg.get("symmetry") != "symmetric":
            v = f"{v}, lower / slower on the {bg['asymmetry_side']}"
        if f == "pdr" and bg.get("pdr_hz"):
            v = f"{v}, {bg['pdr_hz']:g} Hz" if v else f"{bg['pdr_hz']:g} Hz"
        if f == "sporadic" and bg.get("sporadic_location"):
            v = f"{v}, {bg['sporadic_location']}" if v else bg["sporadic_location"]
        if v:
            rows.append((lbl, v))
    patterns = s.get("patterns") or []
    if rows or patterns:
        doc.heading("Standardized findings (ACNS terminology)")
    if rows:
        doc.subheading("Background")
        doc.grid(rows)
    if patterns:
        doc.subheading("Rhythmic and periodic patterns")
        doc.table(
            ["Pattern", "Location", "Frequency", "Prevalence", "Duration", "Evolution", "Sharpness"],
            [[f"{acns.pattern_term(p)}  ({acns.label('extent', p['extent'])} {acns.label('kind', p['kind']).lower()})",
              p.get("location", ""), f"{p['frequency_hz']:g} Hz" if p.get("frequency_hz") else "",
              acns.label("prevalence", p.get("prevalence", "")), acns.label("duration", p.get("duration", "")),
              acns.label("evolution", p.get("evolution", "")), acns.label("sharpness", p.get("sharpness", ""))]
             for p in patterns],
            [2.6, 1.4, 0.9, 1.3, 1.3, 1, 1],
        )

    seizures = s.get("seizures") or []
    if seizures:
        doc.heading("Seizure log")
        lengths = [z["end"] - z["start"] for z in seizures if z.get("end") is not None]
        summary = f"{len(seizures)} event{'s' if len(seizures) != 1 else ''}"
        if lengths:
            summary += f"; total {span(sum(lengths))}, longest {span(max(lengths))}"
        doc.paragraph(summary, size=9.5)
        doc.space(4)
        doc.table(
            ["#", "Start", "Elapsed", "End", "Length", "Type", "Onset", "Clinical signs"],
            [[str(i), clock.at(z["start"]), hms(z["start"]),
              clock.at(z["end"]) if z.get("end") is not None else "",
              span(z["end"] - z["start"]) if z.get("end") is not None else "",
              z["kind"], z.get("location", ""), z.get("clinical", "")]
             for i, z in enumerate(seizures, 1)],
            [0.35, 0.9, 0.9, 0.9, 0.9, 0.7, 1.4, 2.2],
        )

    if daily_notes:
        # Each day's note carries its own signature; the report's signature below does not cover them.
        doc.heading("Daily reports")
        for d in daily_notes:
            doc.subheading(_day_title(d))
            doc.paragraph(d["text"].strip())
            if d.get("integrity") == "mismatch":
                doc.paragraph("Warning: this note no longer matches what was signed.", "F2", 9, color=RED)
            doc.space(6)

    doc.heading("Signature")
    if waiting:
        doc.paragraph("This report has not been signed. It is waiting for an attending's co-signature.", "F2", 10, color=RED)
        doc.paragraph(f"Prepared by {rep.get('author') or '-'} (trainee) and sent for co-signature on "
                      f"{_utc(rep.get('submitted_at'))}.")
    elif draft:
        doc.paragraph("This report has not been signed.", "F2", 10, color=RED)
        doc.paragraph(f"Last changed by {rep.get('updated_by') or '-'} on {_utc(rep.get('updated_at'))}.")
    else:
        if rep.get("author"):
            doc.paragraph(f"Prepared by {rep['author']} (trainee), sent for co-signature on {_utc(rep.get('submitted_at'))}.")
            doc.paragraph(f"Electronically co-signed by {rep.get('signed_by')} on {_utc(rep.get('signed_at'))}.", "F2")
            if rep.get("attestation"):
                doc.paragraph(f"Attending statement: {rep['attestation']}")
        else:
            doc.paragraph(f"Electronically signed by {rep.get('signed_by')} on {_utc(rep.get('signed_at'))}.", "F2")
        if rep.get("integrity") == "mismatch":
            doc.paragraph("Warning: the report no longer matches what was signed.", "F2", 10, color=RED)
        doc.paragraph(f"SHA-256 {rep.get('hash')}", "F3", 8)
    for a in rep.get("addenda") or []:
        doc.subheading(f"Addendum  |  {a['author']}  |  {_utc(a.get('created_at'))}")
        doc.paragraph(a["text"])
    return doc.render()
