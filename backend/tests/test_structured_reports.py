"""Structured findings (standardized terminology), the seizure log, and the report PDF."""

import re
import zlib
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.reporting import signed_hash

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

FINDINGS = {
    "background": {"symmetry": "mild", "asymmetry_side": "left", "pdr": "present", "pdr_hz": 8.5,
                   "continuity": "continuous", "reactivity": "reactive", "sporadic": "occasional",
                   "sporadic_location": "left temporal"},
    "patterns": [{"extent": "L", "kind": "PD", "plus": "F", "location": "left temporal", "frequency_hz": 1.5,
                  "prevalence": "frequent", "duration": "brief", "evolution": "static", "sharpness": "sharp"}],
    "seizures": [
        {"start": 300, "end": 390, "kind": "ESz", "location": "left temporal", "clinical": "none"},
        {"start": 60, "end": 100, "kind": "ECSz", "clinical": "right arm clonic"},
    ],
}


def _pdf_text(data: bytes) -> str:
    """The text drawn in a PDF made by app.pdf (decompressed content streams)."""
    out = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", data, re.S):
        try:
            out.append(zlib.decompress(m.group(1)).decode("cp1252"))
        except zlib.error:
            pass
    return "\n".join(out)


def test_structured_findings_saved_validated_and_signed(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/interpretation"
    vocab = client.get("/api/report-templates").json()["acns"]
    assert {"G", "L", "BI", "UI", "Mf"} == {x["code"] for x in vocab["vocab"]["extent"]}
    assert vocab["background"][0]["field"] == "symmetry"

    r = client.put(url, json={"sections": {"impression": "Abnormal."}, "base_rev": None, "structured": FINDINGS}, headers=h)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    s = rep["structured"]
    assert [z["start"] for z in s["seizures"]] == [60, 300]  # kept in time order
    assert s["patterns"][0]["location"] == "left temporal" and s["background"]["pdr_hz"] == 8.5

    # Bad terms, extra fields and impossible times are refused.
    for bad in ({"background": {"symmetry": "lopsided"}}, {"extra": 1},
                {"patterns": [{"extent": "X", "kind": "PD"}]},
                {"seizures": [{"start": 10, "end": 5}]},
                {"seizures": [{"start": 1}] * 501}):
        assert client.put(url, json={"sections": {}, "base_rev": rep["rev"], "structured": bad}, headers=h).status_code == 422

    # Leaving structured out keeps it; sending {} clears it.
    r = client.put(url, json={"sections": {"impression": "Abnormal EEG."}, "base_rev": rep["rev"]}, headers=h)
    rep = r.json()["report"]
    assert rep["structured"]["patterns"] and rep["sections"]["impression"] == "Abnormal EEG."

    r = client.post(url + "/sign", json={"rev": rep["rev"]}, headers=h)
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["integrity"] == "verified"

    # The signature covers the structured findings: changing them is detected.
    from app import db as dbmod
    from app.models import InterpretationReport

    with dbmod.session_factory()() as db:
        row = db.get(InterpretationReport, st["id"])
        row.structured = {**row.structured, "seizures": []}
        db.commit()
    assert client.get(url).json()["report"]["integrity"] == "mismatch"


def test_hash_unchanged_without_structured_findings():
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    sections = {"impression": "Normal EEG."}
    old = signed_hash("s1", sections, "sub", at)
    assert signed_hash("s1", sections, "sub", at, {}) == old
    assert signed_hash("s1", sections, "sub", at, {"background": {}, "patterns": [], "seizures": []}) == old
    assert signed_hash("s1", sections, "sub", at, {"patterns": [{"extent": "G", "kind": "PD"}]}) != old


def test_report_pdf(client):
    h = {"X-CSRF-Token": dev_login(client, "alice")}
    st = first_study(client)
    url = f"/api/studies/{st['id']}/interpretation"
    assert client.get(url + "/pdf").status_code == 404  # no report yet
    rep = client.put(url, json={"sections": {"findings": "Left temporal (LPDs).\nSecond line", "impression": "Abnormal."},
                                "base_rev": None, "structured": FINDINGS}, headers=h).json()["report"]

    r = client.get(url + "/pdf")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment;") and "DRAFT" in r.headers["content-disposition"]
    assert "Nakamura" not in r.headers["content-disposition"]  # no patient details in the file name
    assert r.headers["cache-control"] == "no-store"
    assert r.content.startswith(b"%PDF-1.4") and r.content.rstrip().endswith(b"%%EOF")
    text = _pdf_text(r.content)
    for want in ("DRAFT - NOT SIGNED", "Standardized findings", "LPD+F", "Mild asymmetry", "8.5 Hz",
                 "Seizure log", "2 events; total 2 min 10 s, longest 1 min 30 s", "right arm clonic",
                 r"Left temporal \(LPDs\).", "This report has not been signed."):
        assert want in text, want

    client.post(url + "/sign", json={"rev": rep["rev"]}, headers=h)
    r = client.get(url + "/pdf")
    text = _pdf_text(r.content)
    assert "DRAFT" not in r.headers["content-disposition"] and "DRAFT" not in text
    assert "Electronically signed by alice" in text and "SHA-256 " in text

    from app import db as dbmod
    from app.models import AuditEvent

    with dbmod.session_factory()() as db:
        evs = db.query(AuditEvent).filter(AuditEvent.action == "report.pdf").all()
    assert len(evs) == 2 and evs[0].study_id == st["id"] and set(evs[0].detail) == {"status", "rev", "size", "daily_notes"}

    # Someone without access to the location gets 404.
    other = TestClient(client.app, base_url="https://testserver")
    dev_login(other, "bob", ["ov-user", "eeg-elsewhere"])
    assert other.get(url + "/pdf").status_code == 404
