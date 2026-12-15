"""Custom montages (montage editor) and the shared comment category list."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .. import audit
from ..auth import ROLE_ADMIN, ROLE_USER, Principal, current_principal, require_roles
from ..db import get_db
from ..eeg import AVG, normalize_label
from ..layfile import sanitize_comment_text
from ..models import CommentCategory, CustomMontage

router = APIRouter(prefix="/api")

CUSTOM_PREFIX = "custom:"
MAX_MONTAGES_PER_USER = 50
MAX_CATEGORIES = 30
_NAME_RE = re.compile(r"^[A-Z0-9]{1,16}$")


# ---------------------------------------------------------------- montages

def _channel_name(v: str) -> str:
    n = normalize_label(v)
    if not _NAME_RE.match(n):
        raise ValueError("channel names are letters and digits, up to 16 characters")
    return n


class DerivationIn(BaseModel):
    plus: str = Field(min_length=1, max_length=24)
    minus: str | None = Field(None, max_length=24)

    @field_validator("plus")
    @classmethod
    def _plus(cls, v: str) -> str:
        return _channel_name(v)

    @field_validator("minus")
    @classmethod
    def _minus(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return AVG if v.strip().upper() == AVG else _channel_name(v)


class MontageIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    derivations: list[DerivationIn] = Field(min_length=1, max_length=64)
    include_other: bool = True
    shared: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = sanitize_comment_text(v, 80)
        if not v:
            raise ValueError("name is required")
        return v

    @model_validator(mode="after")
    def _distinct(self) -> MontageIn:
        pairs = [(d.plus, d.minus) for d in self.derivations]
        if len(set(pairs)) != len(pairs):
            raise ValueError("each derivation may appear only once")
        if any(d.plus == d.minus for d in self.derivations):
            raise ValueError("a channel cannot be referenced to itself")
        return self


def visible_montages(db: Session, p: Principal) -> list[CustomMontage]:
    return list(db.scalars(
        select(CustomMontage)
        .where(or_(CustomMontage.owner_sub == p.sub, CustomMontage.shared.is_(True)))
        .order_by(CustomMontage.shared.desc(), func.lower(CustomMontage.name))
    ))


def find_montage(db: Session, p: Principal, montage_id: str) -> CustomMontage | None:
    """A custom montage by its public id ("custom:<uuid>"), if this user may use it."""
    if not montage_id.startswith(CUSTOM_PREFIX):
        return None
    m = db.get(CustomMontage, montage_id[len(CUSTOM_PREFIX):][:36])
    if m is None or not (m.shared or m.owner_sub == p.sub):
        return None
    return m


def _editable(m: CustomMontage, p: Principal) -> bool:
    if m.shared:
        return ROLE_ADMIN in p.roles
    return m.owner_sub == p.sub and bool(p.roles & {ROLE_USER, ROLE_ADMIN})


def montage_out(m: CustomMontage, p: Principal) -> dict:
    return {
        "id": CUSTOM_PREFIX + m.id,
        "name": m.name,
        "derivations": m.derivations,
        "include_other": m.include_other,
        "shared": m.shared,
        "owner_name": m.owner_name,
        "editable": _editable(m, p),
    }


@router.get("/montages")
def list_montages(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return {"items": [montage_out(m, p) for m in visible_montages(db, p)]}


def _apply(m: CustomMontage, body: MontageIn) -> None:
    m.name = body.name
    m.derivations = [d.model_dump() for d in body.derivations]
    m.include_other = body.include_other
    m.shared = body.shared
    m.updated_at = datetime.now(timezone.utc)


@router.post("/montages", status_code=201)
def create_montage(body: MontageIn, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db)):
    if body.shared and ROLE_ADMIN not in p.roles:
        raise HTTPException(403, "only admins can share montages with everyone")
    own = db.scalar(select(func.count()).select_from(CustomMontage).where(CustomMontage.owner_sub == p.sub)) or 0
    if own >= MAX_MONTAGES_PER_USER:
        raise HTTPException(409, f"you already have {MAX_MONTAGES_PER_USER} montages; delete one first")
    m = CustomMontage(owner_sub=p.sub, owner_name=p.display)
    _apply(m, body)
    db.add(m)
    db.commit()
    audit.record(p.sub, "montage.create", actor_name=p.display, ip=p.ip, detail={"montage_id": m.id, "shared": m.shared})
    return montage_out(m, p)


def _load_editable(db: Session, p: Principal, montage_id: str) -> CustomMontage:
    m = find_montage(db, p, montage_id)
    if m is None:
        raise HTTPException(404, "montage not found")
    if not _editable(m, p):
        raise HTTPException(403, "only an admin can change a shared montage" if m.shared else "only the owner can change this montage")
    return m


@router.put("/montages/{montage_id}")
def update_montage(montage_id: str, body: MontageIn, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db)):
    m = _load_editable(db, p, montage_id)
    if body.shared != m.shared and ROLE_ADMIN not in p.roles:
        raise HTTPException(403, "only admins can share montages with everyone")
    _apply(m, body)
    db.commit()
    audit.record(p.sub, "montage.update", actor_name=p.display, ip=p.ip, detail={"montage_id": m.id, "shared": m.shared})
    return montage_out(m, p)


@router.delete("/montages/{montage_id}")
def delete_montage(montage_id: str, p: Principal = Depends(require_roles(ROLE_USER, ROLE_ADMIN)), db: Session = Depends(get_db)):
    m = _load_editable(db, p, montage_id)
    db.delete(m)
    db.commit()
    audit.record(p.sub, "montage.delete", actor_name=p.display, ip=p.ip, detail={"montage_id": m.id, "shared": m.shared})
    return {"ok": True}


# ---------------------------------------------------------------- comment categories

def current_categories(db: Session) -> list[str]:
    return list(db.scalars(select(CommentCategory.name).order_by(CommentCategory.position, CommentCategory.name)))


class CategoriesIn(BaseModel):
    items: list[str] = Field(min_length=1, max_length=MAX_CATEGORIES)

    @field_validator("items")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            c = sanitize_comment_text(raw, 40)
            if not c:
                raise ValueError("categories cannot be empty")
            if c.lower() in (x.lower() for x in out):
                raise ValueError(f"duplicate category: {c}")
            out.append(c)
        return out


@router.get("/categories")
def list_categories(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    return {"items": current_categories(db)}


@router.put("/admin/categories")
def replace_categories(body: CategoriesIn, p: Principal = Depends(require_roles(ROLE_ADMIN)), db: Session = Depends(get_db)):
    """Replace the list. Existing comments keep their category even if it is removed."""
    before = current_categories(db)
    db.execute(delete(CommentCategory))
    db.add_all(CommentCategory(name=n, position=i) for i, n in enumerate(body.items))
    db.commit()
    audit.record(p.sub, "admin.categories_update", actor_name=p.display, ip=p.ip,
                 detail={"before": before, "after": body.items})
    return {"items": body.items}
