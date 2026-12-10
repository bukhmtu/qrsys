"""Request helpers shared by the API modules: authentication, role checks, audit, client IP."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .db import get_db
from .models import AuditLog, User
from .security import read_token


def client_ip(request: Request) -> str | None:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else None)


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    auth = request.headers.get("authorization", "")
    data = read_token(auth[7:]) if auth.lower().startswith("bearer ") else None
    if not data:
        raise HTTPException(401, "unauthorized")
    user = db.get(User, data["uid"])
    if not user or not user.is_active or data.get("v", 0) != (user.token_version or 0):
        raise HTTPException(401, "unauthorized")
    if user.org and user.org.is_active is False:          # the platform administrator disabled this node
        raise HTTPException(401, "unauthorized")
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise HTTPException(403, "password_change_required")
    return user


# what a user holding a temporary password may still call
PASSWORD_CHANGE_PATHS = {"/api/auth/me", "/api/auth/change-password", "/api/meta"}

# roles that work for one unit (station) and see only that unit's documents
UNIT_SCOPED_ROLES = ("station_head",)


def unit_scope(user: User) -> int | None:
    """The unit a user is confined to, or None when the user sees the whole organization."""
    return user.unit_id if user.role in UNIT_SCOPED_ROLES and user.unit_id else None


# Everyone except the administrator. The administrator manages accounts, units and watches the system; they take
# no part in the accounting work (documents, stock, inventory, reports), as the organization decided.
WORK_ROLES = ("chief_accountant", "accountant", "storekeeper", "station_head", "director")
# who sees what is in the warehouses
STOCK_ROLES = ("chief_accountant", "accountant", "storekeeper", "director")


def require(*roles: str):
    """Only these roles (the administrator is not implied)."""
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "forbidden")
        return user
    return dep


worker = require(*WORK_ROLES)

# The inventory officer travels to stations and enterprises: registers their equipment with photo and QR on the
# first visit, scans it against the list a year later. Sees only equipment and stock-takes, no documents or stock.
INVENTORY_OFFICER = "inventory_officer"
ASSET_ROLES = WORK_ROLES + (INVENTORY_OFFICER,)
asset_reader = require(*ASSET_ROLES)


def audit(db: Session, user: User | None, action: str, entity: str, entity_id: int | None, ip: str | None,
          data: dict | None = None) -> None:
    db.add(AuditLog(org_id=user.org_id if user else None, user_id=user.id if user else None, action=action,
                    entity=entity, entity_id=entity_id, ip=ip, data=data))


def sort_key(text: str) -> str:
    """Alphabetical key that is stable across databases: Ё sorts with Е, case-insensitive."""
    return (text or "").lower().replace("ё", "е").strip()
