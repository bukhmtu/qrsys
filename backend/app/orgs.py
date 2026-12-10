"""Several railway nodes (uzels) on one server. The platform administrator (role "superadmin", in the platform
organization) creates a node and its first administrator, edits its details, disables or re-enables it and
restores its administrators' access. Everything else (units, users, documents) the node's own administrator and
staff do; the platform administrator sees only counts, never a node's documents or materials.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import get_db
from .deps import audit, client_ip, require
from .models import AuditLog, Document, Organization, Unit, User, utcnow
from .security import hash_password, seal
from . import users as u_

from .fastjson import FastRoute

router = APIRouter(prefix="/api/orgs", route_class=FastRoute)
superadmin = require("superadmin")
PREFIX_RE = re.compile(r"^[a-z][a-z0-9]{1,15}$")
ASSET_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}$")


def org_out(db: Session, o: Organization) -> dict:
    count = lambda model: db.scalar(select(func.count()).select_from(model).where(model.org_id == o.id)) or 0  # noqa: E731
    last = db.scalar(select(func.max(AuditLog.at)).where(AuditLog.org_id == o.id, AuditLog.action == "login"))
    admins = db.scalars(select(User).where(User.org_id == o.id, User.role == "admin").order_by(User.id)).all()
    return {"id": o.id, "name": o.name, "short_name": o.short_name, "code_1c": o.code_1c, "inn": o.inn,
            "address": o.address, "login_prefix": o.login_prefix, "asset_prefix": o.asset_prefix,
            "is_active": o.is_active is not False, "units": count(Unit), "users": count(User),
            "documents": count(Document), "last_login_at": last.isoformat() if last else None,
            "admins": [{"id": a.id, "username": a.username, "full_name": a.full_name, "is_active": a.is_active}
                       for a in admins]}


def load_org(db: Session, org_id: int) -> Organization:
    o = db.get(Organization, org_id)
    if not o or o.is_platform:
        raise HTTPException(404, "not_found")
    return o


@router.get("")
def list_orgs(user: User = Depends(superadmin), db: Session = Depends(get_db)):
    orgs = db.scalars(select(Organization).where(Organization.is_platform.is_not(True)).order_by(Organization.id))
    return [org_out(db, o) for o in orgs]


class OrgIn(BaseModel):
    name: str = Field(min_length=3, max_length=300)
    short_name: str = Field(min_length=2, max_length=120)
    code_1c: str | None = Field(default=None, max_length=60)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$")
    address: str | None = Field(default=None, max_length=300)
    login_prefix: str = Field(min_length=2, max_length=16)
    asset_prefix: str | None = Field(default=None, max_length=8)
    admin_full_name: str = Field(default="Tizim administratori", min_length=3, max_length=200)


def _check_prefixes(db: Session, login_prefix: str | None, asset_prefix: str | None, org_id: int | None) -> None:
    if login_prefix is not None:
        if not PREFIX_RE.fullmatch(login_prefix):
            raise HTTPException(400, "bad_login_prefix")
        if db.scalar(select(Organization.id).where(Organization.login_prefix == login_prefix,
                                                   Organization.id != (org_id or 0))):
            raise HTTPException(409, "duplicate_login_prefix")
    if asset_prefix and not ASSET_RE.fullmatch(asset_prefix):
        raise HTTPException(400, "bad_asset_prefix")


@router.post("")
def create_org(body: OrgIn, request: Request, user: User = Depends(superadmin), db: Session = Depends(get_db)):
    lp = body.login_prefix.strip().lower()
    ap = (body.asset_prefix or "").strip().upper() or None
    _check_prefixes(db, lp, ap, None)
    o = Organization(name=body.name.strip(), short_name=body.short_name.strip(), code_1c=u_.clean(body.code_1c),
                     inn=u_.clean(body.inn), address=u_.clean(body.address), login_prefix=lp, asset_prefix=ap,
                     is_active=True, is_platform=False)
    db.add(o)
    db.flush()
    admin, password = _new_admin(db, o, body.admin_full_name.strip())
    audit(db, user, "create", "organization", o.id, client_ip(request), {"short_name": o.short_name, "admin": admin.username})
    db.add(AuditLog(org_id=o.id, user_id=user.id, action="create", entity="organization", entity_id=o.id,
                    ip=client_ip(request), data={"by": "superadmin", "admin": admin.username}))
    db.commit()
    return {"org": org_out(db, o), "admin": {"username": admin.username, "password": password}}


def _new_admin(db: Session, o: Organization, full_name: str) -> tuple[User, str]:
    username = u_.free_username(db, u_.with_prefix(db, o.id, "admin"))
    password = u_.initial_password(username)
    a = User(org_id=o.id, username=username, full_name=full_name, position="Administrator", role="admin",
             password_hash=hash_password(password), password_enc=seal(password),
             must_change_password=u_.must_change_initial(), token_version=0, failed_logins=0)
    db.add(a)
    db.flush()
    return a, password


class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=300)
    short_name: str | None = Field(default=None, min_length=2, max_length=120)
    code_1c: str | None = Field(default=None, max_length=60)
    inn: str | None = Field(default=None, pattern=r"^\d{9}$")
    address: str | None = Field(default=None, max_length=300)
    login_prefix: str | None = Field(default=None, max_length=16)
    asset_prefix: str | None = Field(default=None, max_length=8)
    is_active: bool | None = None


@router.patch("/{org_id}")
def patch_org(org_id: int, body: OrgPatch, request: Request, user: User = Depends(superadmin),
              db: Session = Depends(get_db)):
    o = load_org(db, org_id)
    ch = body.model_dump(exclude_unset=True)
    if "login_prefix" in ch:
        ch["login_prefix"] = (ch["login_prefix"] or "").strip().lower() or None
    if "asset_prefix" in ch:
        ch["asset_prefix"] = (ch["asset_prefix"] or "").strip().upper() or None
    _check_prefixes(db, ch.get("login_prefix"), ch.get("asset_prefix"), o.id)
    for k, v in ch.items():
        setattr(o, k, v.strip() if isinstance(v, str) else v)
    if ch.get("is_active") is False:                  # disabled: open sessions end at once
        for x in db.scalars(select(User).where(User.org_id == o.id)):
            x.token_version = (x.token_version or 0) + 1
    audit(db, user, "update", "organization", o.id, client_ip(request), {k: str(v) for k, v in ch.items()})
    db.commit()
    return org_out(db, o)


@router.post("/{org_id}/admins")
def add_admin(org_id: int, request: Request, user: User = Depends(superadmin), db: Session = Depends(get_db)):
    o = load_org(db, org_id)
    admin, password = _new_admin(db, o, "Tizim administratori")
    audit(db, user, "create", "user", admin.id, client_ip(request), {"org": o.short_name, "username": admin.username})
    db.commit()
    return {"org": org_out(db, o), "admin": {"username": admin.username, "password": password}}


@router.post("/{org_id}/admins/{uid}/reset")
def reset_admin(org_id: int, uid: int, request: Request, user: User = Depends(superadmin),
                db: Session = Depends(get_db)):
    """A node's administrator who forgot the password or got locked out: back to the initial password."""
    o = load_org(db, org_id)
    a = db.scalar(select(User).where(User.id == uid, User.org_id == o.id, User.role == "admin"))
    if not a:
        raise HTTPException(404, "not_found")
    password = u_.initial_password(a.username)
    u_.set_password(a, password, must_change=u_.must_change_initial())
    a.failed_logins, a.locked_until, a.is_active = 0, None, True
    a.token_version = (a.token_version or 0) + 1
    audit(db, user, "reset_password", "user", a.id, client_ip(request), {"org": o.short_name, "username": a.username})
    db.commit()
    return {"username": a.username, "password": password}


def ensure_platform(db: Session) -> None:
    """The platform organization and its administrator exist on every server (created once, on first start).
    The password follows PASSWORD_PATTERN unless SUPERADMIN_PASSWORD is set."""
    import os
    if db.scalar(select(Organization.id).where(Organization.is_platform.is_(True))):
        return
    o = Organization(name="QRSYS platformasi", short_name="QRSYS", is_active=True, is_platform=True)
    db.add(o)
    db.flush()
    username = "superadmin"
    if db.scalar(select(User.id).where(User.username == username)):
        username = u_.free_username(db, "superadmin")
    password = os.getenv("SUPERADMIN_PASSWORD") or u_.initial_password(username)
    db.add(User(org_id=o.id, username=username, full_name="Platforma administratori", position="Platforma administratori",
                role="superadmin", password_hash=hash_password(password), password_enc=seal(password),
                must_change_password=False, token_version=0, failed_logins=0, created_at=utcnow()))
    db.commit()
