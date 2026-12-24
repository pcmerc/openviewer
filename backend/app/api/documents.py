"""Documents attached to a study: upload, list, download, delete.

Anyone who can open a study can see and download its documents. Readers
(clinicians and admins) can upload; a document can be deleted by the person
who uploaded it or by an admin. Uploads are sent as the raw request body, the
file name in ``X-Filename`` (percent-encoded), so it never appears in URLs or
access logs. File names can identify patients: the audit log records the
document id, type and size, never the name.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections import Counter
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer
from starlette.requests import ClientDisconnect

from .. import audit
from .. import documents as D
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, aware, current_principal, require_roles
from ..capacity import give_back, take_again
from ..config import get_settings
from ..db import get_db
from ..models import StudyDocument
from .studies import load_study

router = APIRouter(prefix="/api")

READERS = (ROLE_USER, ROLE_ADMIN)
MAX_PER_STUDY = 100
# An upload is held in memory until it is complete, so one person can't have many under way.
UPLOADS_PER_PERSON = 3
UPLOAD_SECONDS = 600
_uploading: Counter[str] = Counter()  # used on the event loop only


def _can_delete(d: StudyDocument, p: Principal) -> bool:
    return d.uploaded_by_sub == p.sub or ROLE_ADMIN in p.roles


def _out(d: StudyDocument, p: Principal) -> dict:
    return {
        "id": d.id,
        "filename": d.filename,
        "content_type": d.content_type,
        "size": d.size,
        "uploaded_by": d.uploaded_by_name,
        "uploaded_at": aware(d.uploaded_at).isoformat() if d.uploaded_at else None,
        "can_delete": _can_delete(d, p),
    }


@router.get("/studies/{study_id}/documents")
def list_documents(study_id: str, request: Request, p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    study, _ = load_study(db, request, p, study_id)
    docs = db.scalars(select(StudyDocument).where(StudyDocument.study_id == study.id).order_by(StudyDocument.uploaded_at.desc()))
    return {
        "items": [_out(d, p) for d in docs],
        "can_upload": bool(p.roles & set(READERS)),
        "max_mb": get_settings().max_document_mb,
        "accepted": D.ACCEPTED,
    }


async def _read_body(request: Request, limit: int) -> bytes:
    too_big = HTTPException(413, f"The file is larger than {limit // (1024 * 1024)} MB.")
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        raise HTTPException(400, "invalid Content-Length") from None
    if declared > limit:
        raise too_big
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_big
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/studies/{study_id}/documents", status_code=201)
async def upload_document(study_id: str, request: Request, p: Principal = Depends(require_roles(*READERS)),
                          db: Session = Depends(get_db)):
    # Check access before reading the body, so a refused upload isn't transferred.
    study, _ = await run_in_threadpool(load_study, db, request, p, study_id)
    if _uploading[p.sub] >= UPLOADS_PER_PERSON:
        raise HTTPException(429, "Wait for your other uploads to finish.", headers={"Retry-After": "5"})
    _uploading[p.sub] += 1
    try:
        # The file can take minutes to arrive: hold neither a database connection nor a place meanwhile.
        await run_in_threadpool(give_back, request, db)
        async with asyncio.timeout(UPLOAD_SECONDS):
            data = await _read_body(request, get_settings().max_document_mb * 1024 * 1024)
        await take_again(request)
        return await _keep(db, study.id, p, request.headers.get("x-filename", ""), data)
    except TimeoutError:
        raise HTTPException(408, "The upload took too long.") from None
    except ClientDisconnect:
        raise HTTPException(400, "The upload was not finished.") from None
    finally:
        _uploading[p.sub] -= 1
        if not _uploading[p.sub]:
            del _uploading[p.sub]


async def _keep(db: Session, study_id: str, p: Principal, filename: str, data: bytes) -> dict:
    if not data:
        raise HTTPException(400, "The file is empty.")
    ctype = await run_in_threadpool(D.sniff, data)
    if ctype is None:
        raise HTTPException(415, f"That file type isn't accepted. Upload a {D.ACCEPTED} file.")
    name = D.clean_filename(unquote(filename)[:1000], ctype)
    return await run_in_threadpool(_store, db, study_id, p, name, ctype, data)


def _store(db: Session, study_id: str, p: Principal, name: str, ctype: str, data: bytes) -> dict:
    count = len(db.scalars(select(StudyDocument.id).where(StudyDocument.study_id == study_id)).all())
    if count >= MAX_PER_STUDY:
        raise HTTPException(409, f"A study can have at most {MAX_PER_STUDY} documents.")
    doc = StudyDocument(
        study_id=study_id, filename=name, content_type=ctype, size=len(data),
        sha256=hashlib.sha256(data).hexdigest(), data=data,
        uploaded_by_sub=p.sub, uploaded_by_name=p.display[:200],
    )
    db.add(doc)
    db.commit()
    audit.record(p.sub, "study.document_upload", actor_name=p.display, study_id=study_id, ip=p.ip,
                 detail={"document": doc.id, "type": ctype, "size": doc.size, "sha256": doc.sha256})
    return _out(doc, p)


def _find(db: Session, request: Request, p: Principal, study_id: str, doc_id: str, *, with_data: bool = False):
    study, _ = load_study(db, request, p, study_id)
    q = select(StudyDocument).where(StudyDocument.id == doc_id, StudyDocument.study_id == study.id)
    if with_data:
        q = q.options(undefer(StudyDocument.data))
    doc = db.scalars(q).first() if len(doc_id) <= 36 else None
    if doc is None:
        raise HTTPException(404, "document not found")
    return study, doc


@router.get("/studies/{study_id}/documents/{doc_id}")
def download_document(study_id: str, doc_id: str, request: Request, p: Principal = Depends(current_principal),
                      db: Session = Depends(get_db)):
    study, doc = _find(db, request, p, study_id, doc_id, with_data=True)
    audit.record(p.sub, "study.document_download", actor_name=p.display, study_id=study.id, ip=p.ip,
                 detail={"document": doc.id})
    return Response(
        content=doc.data,
        media_type=doc.content_type,
        headers={"Content-Disposition": D.content_disposition(doc.filename)},
    )


@router.delete("/studies/{study_id}/documents/{doc_id}", status_code=204)
def delete_document(study_id: str, doc_id: str, request: Request, p: Principal = Depends(require_roles(*READERS)),
                    db: Session = Depends(get_db)):
    study, doc = _find(db, request, p, study_id, doc_id)
    if not _can_delete(doc, p):
        raise HTTPException(403, f"Only {doc.uploaded_by_name or 'the person who uploaded it'} or an administrator can delete this document.")
    detail = {"document": doc.id, "type": doc.content_type, "size": doc.size, "sha256": doc.sha256,
              "uploaded_by": doc.uploaded_by_sub}
    db.delete(doc)
    db.commit()
    audit.record(p.sub, "study.document_delete", actor_name=p.display, study_id=study.id, ip=p.ip, detail=detail)
    return Response(status_code=204)
