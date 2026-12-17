"""Documents attached to studies: upload, type checks, access, download, delete, audit."""

import io
import json
import zipfile
from urllib.parse import quote

from fastapi.testclient import TestClient

from .test_api import client, dev_login, first_study  # noqa: F401  (fixture)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


def upload(c, sid, data, name, csrf, **headers):
    h = {"X-CSRF-Token": csrf, "X-Filename": quote(name), "Content-Type": "application/octet-stream", **headers}
    return c.post(f"/api/studies/{sid}/documents", content=data, headers=h)


def test_upload_list_download_delete(client):
    csrf = dev_login(client, "alice")
    sid = first_study(client)["id"]
    listing = client.get(f"/api/studies/{sid}/documents").json()
    assert listing["items"] == [] and listing["can_upload"] is True and listing["max_mb"] == 25

    r = upload(client, sid, PDF, "Doe, Jane – outside EEG report.pdf", csrf)
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["filename"] == "Doe, Jane – outside EEG report.pdf" and doc["content_type"] == "application/pdf"
    assert doc["size"] == len(PDF) and doc["uploaded_by"] == "alice" and doc["can_delete"] is True

    # The type comes from the content: a Word file named .pdf is stored as .docx, a PNG gets .png.
    r = upload(client, sid, docx(), "letter.pdf", csrf)
    assert r.status_code == 201 and r.json()["filename"] == "letter.pdf.docx"
    r = upload(client, sid, b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "../../scan", csrf)
    assert r.status_code == 201 and r.json()["filename"] == "scan.png" and r.json()["content_type"] == "image/png"
    # Not accepted: executables, HTML pretending to be a PDF, other zips, empty files.
    for data, name in ((b"MZ\x90\x00\x03", "x.exe"), (b"\x00\x01\x02", "x.pdf"), (b"PK\x03\x04junk", "x.docx"), (b"", "x.txt")):
        assert upload(client, sid, data, name, csrf).status_code in (400, 415), name
    # HTML is plain text here, and is only ever downloaded as text/plain.
    r = upload(client, sid, b"<script>alert(1)</script>", "page.html", csrf)
    assert r.status_code == 201 and r.json()["filename"] == "page.html.txt"
    page = r.json()["id"]

    items = client.get(f"/api/studies/{sid}/documents").json()["items"]
    assert len(items) == 4

    r = client.get(f"/api/studies/{sid}/documents/{doc['id']}")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith('attachment; filename="Doe_ Jane outside EEG report.pdf"')
    assert "filename*=UTF-8''Doe%2C%20Jane%20%E2%80%93%20outside" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"
    r = client.get(f"/api/studies/{sid}/documents/{page}")
    assert r.headers["content-type"].startswith("text/plain") and r.headers["content-disposition"].startswith("attachment")

    # CSRF applies to uploads and deletes.
    assert upload(client, sid, PDF, "x.pdf", "wrong").status_code == 403
    assert client.delete(f"/api/studies/{sid}/documents/{doc['id']}").status_code == 403

    # Someone else with access can see and download, but not delete Alice's documents.
    other = TestClient(client.app, base_url="https://testserver")
    csrf_b = dev_login(other, "bob")
    seen = other.get(f"/api/studies/{sid}/documents").json()["items"]
    assert len(seen) == 4 and not any(d["can_delete"] for d in seen)
    assert other.get(f"/api/studies/{sid}/documents/{doc['id']}").status_code == 200
    r = other.delete(f"/api/studies/{sid}/documents/{doc['id']}", headers={"X-CSRF-Token": csrf_b})
    assert r.status_code == 403 and "alice" in r.json()["detail"]
    # Bob's own upload he can delete.
    mine = upload(other, sid, b"note", "note.txt", csrf_b).json()["id"]
    assert other.delete(f"/api/studies/{sid}/documents/{mine}", headers={"X-CSRF-Token": csrf_b}).status_code == 204

    # The uploader deletes their own; an admin can delete anyone's.
    assert client.delete(f"/api/studies/{sid}/documents/{page}", headers={"X-CSRF-Token": csrf}).status_code == 204
    csrf_a = dev_login(other, "root", ["ov-admin", "eeg-icu"])
    assert other.get(f"/api/studies/{sid}/documents").json()["items"][0]["can_delete"] is True
    assert other.delete(f"/api/studies/{sid}/documents/{doc['id']}", headers={"X-CSRF-Token": csrf_a}).status_code == 204
    assert client.get(f"/api/studies/{sid}/documents/{doc['id']}").status_code == 404
    assert len(client.get(f"/api/studies/{sid}/documents").json()["items"]) == 2

    # Audit: uploads, downloads and deletes, without file names.
    events = other.get("/api/admin/audit", params={"study_id": sid}).json()["items"]
    acts = [e["action"] for e in events]
    for a in ("study.document_upload", "study.document_download", "study.document_delete"):
        assert a in acts, a
    blob = json.dumps([e for e in events if e["action"].startswith("study.document")])
    assert "Doe" not in blob and "letter" not in blob and "scan" not in blob
    deleted = [e for e in events if e["action"] == "study.document_delete" and e["detail"]["document"] == doc["id"]]
    assert deleted[0]["actor"] == "dev:root" and deleted[0]["detail"]["uploaded_by"] == "dev:alice"


def test_access_and_limits(client, monkeypatch):
    from app import db as dbmod
    from app.config import get_settings
    from app.models import Study

    csrf = dev_login(client, "alice", ["ov-user", "eeg-icu"])
    with dbmod.session_factory()() as s:
        emu = s.query(Study).filter_by(location_id="emu").one().id
        icu = s.query(Study).filter_by(location_id="icu").one().id
    # A study in another location doesn't exist as far as Alice can tell.
    assert client.get(f"/api/studies/{emu}/documents").status_code == 404
    assert upload(client, emu, PDF, "x.pdf", csrf).status_code == 404

    doc = upload(client, icu, PDF, "x.pdf", csrf).json()["id"]
    assert client.get(f"/api/studies/{emu}/documents/{doc}").status_code == 404  # wrong study
    other = TestClient(client.app, base_url="https://testserver")
    dev_login(other, "carol", ["ov-user", "eeg-emu"])
    assert other.get(f"/api/studies/{icu}/documents/{doc}").status_code == 404

    # The dev role can't upload.
    csrf_d = dev_login(other, "dana", ["ov-dev", "eeg-icu"])
    assert upload(other, icu, PDF, "x.pdf", csrf_d).status_code == 403

    # Size limit.
    monkeypatch.setenv("OV_MAX_DOCUMENT_MB", "1")
    get_settings.cache_clear()
    r = upload(client, icu, PDF + b"0" * (1024 * 1024), "big.pdf", csrf)
    assert r.status_code == 413 and "1 MB" in r.json()["detail"]
    assert upload(client, icu, PDF + b"0" * 1000, "ok.pdf", csrf).status_code == 201


def test_documents_follow_a_moved_study(client, study_root):
    """When processing moves a study to another folder, its documents stay with it."""
    import shutil

    from .conftest import scan

    csrf = dev_login(client, "alice", ["ov-user", "eeg-icu"])
    sid = first_study(client)["id"]
    doc = upload(client, sid, PDF, "outside.pdf", csrf).json()["id"]
    (study_root / "icu" / "complete").mkdir()
    for f in (study_root / "icu").glob("alpha.*"):
        shutil.move(str(f), str(study_root / "icu" / "complete" / f.name))
    scan(client)
    items = client.get("/api/studies").json()["items"]
    assert [i["id"] for i in items] == [sid]
    assert client.get(f"/api/studies/{sid}/documents/{doc}").content == PDF
