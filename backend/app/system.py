"""System status for the administrator: is the server healthy, how big is the data, when was the last backup, who
is locked out, what in the configuration needs attention. Read-only, no accounting data beyond counts."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import eimzo
from .config import DATA_DIR, DATABASE_URL, PASSWORD_PATTERN, ROOT_DIR
from .db import get_db
from .deps import require
from .models import Asset, AuditLog, Document, Unit, User, utcnow

from .fastjson import FastRoute

router = APIRouter(prefix="/api/system", route_class=FastRoute)
STARTED = datetime.now(timezone.utc)


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else 0


def _backups() -> dict:
    folder = Path(os.getenv("BACKUP_DIR") or ROOT_DIR / "backups")
    files = sorted(folder.glob("qrsys_*.zip"), key=lambda f: f.stat().st_mtime) if folder.is_dir() else []
    last = files[-1] if files else None
    at = datetime.fromtimestamp(last.stat().st_mtime, timezone.utc) if last else None
    return {"folder": str(folder), "count": len(files), "last_file": last.name if last else None,
            "last_at": at.isoformat() if at else None, "last_size": last.stat().st_size if last else None,
            "age_hours": round((datetime.now(timezone.utc) - at).total_seconds() / 3600, 1) if at else None}


@router.get("/status")
def status(user: User = Depends(require("admin")), db: Session = Depends(get_db)):
    org = user.org_id
    now = utcnow()
    day_ago = now - timedelta(hours=24)
    sqlite = DATABASE_URL.startswith("sqlite")
    db_file = Path(DATABASE_URL.split("sqlite:///", 1)[1]) if sqlite else None
    db_size = sum(_size(Path(str(db_file) + sfx)) for sfx in ("", "-wal", "-shm")) if db_file else None
    disk = shutil.disk_usage(DATA_DIR)

    users = db.scalars(select(User).where(User.org_id == org)).all()
    locked = [u for u in users if u.locked_until and u.locked_until.replace(tzinfo=u.locked_until.tzinfo or timezone.utc) > now]
    by_role: dict[str, int] = {}
    for u in users:
        if u.is_active:
            by_role[u.role] = by_role.get(u.role, 0) + 1
    units = dict(db.execute(select(Unit.kind, func.count()).where(Unit.org_id == org, Unit.is_active.is_(True))
                            .group_by(Unit.kind)).all())
    heads = {u.unit_id for u in users if u.is_active and u.role == "station_head"}
    stations = db.scalars(select(Unit.id).where(Unit.org_id == org, Unit.kind == "station", Unit.is_active.is_(True))).all()
    docs = dict(db.execute(select(Document.status, func.count()).where(Document.org_id == org)
                           .group_by(Document.status)).all())

    def audit_count(action: str) -> int:
        return db.scalar(select(func.count()).where(AuditLog.org_id == org, AuditLog.action == action,
                                                    AuditLog.at >= day_ago)) or 0
    failed = db.scalar(select(func.count()).where(AuditLog.action == "login_failed", AuditLog.at >= day_ago)) or 0
    recent = db.execute(select(AuditLog.at, User.full_name, User.role, AuditLog.ip).join(User, User.id == AuditLog.user_id)
                        .where(AuditLog.org_id == org, AuditLog.action == "login")
                        .order_by(AuditLog.at.desc()).limit(12)).all()

    backups = _backups()
    warnings = []
    if not os.getenv("PUBLIC_URL"):
        warnings.append({"level": "warn", "code": "no_public_url"})
    if backups["age_hours"] is None:
        warnings.append({"level": "error", "code": "no_backup"})
    elif backups["age_hours"] > 48:
        warnings.append({"level": "warn", "code": "old_backup", "params": {"hours": backups["age_hours"]}})
    if PASSWORD_PATTERN:
        warnings.append({"level": "info", "code": "password_pattern"})
    if eimzo.SIGNATURE_MODE != "eimzo":
        warnings.append({"level": "info", "code": "internal_signature"})
    if disk.free < 2 * 1024 ** 3:
        warnings.append({"level": "error", "code": "low_disk", "params": {"free_gb": round(disk.free / 1024 ** 3, 1)}})
    if len(stations) - len(heads & set(stations)) > 0:
        warnings.append({"level": "info", "code": "stations_without_profile",
                         "params": {"n": len(stations) - len(heads & set(stations))}})
    if locked:
        warnings.append({"level": "warn", "code": "locked_accounts", "params": {"n": len(locked)}})

    return {
        "ok": True, "now": now.isoformat(), "started_at": STARTED.isoformat(),
        "uptime_minutes": int((datetime.now(timezone.utc) - STARTED).total_seconds() // 60),
        "server": {"python": sys.version.split()[0], "platform": platform.platform(terse=True),
                   "database": "SQLite" if sqlite else DATABASE_URL.split(":", 1)[0].split("+")[0],
                   "db_size": db_size, "data_size": _size(DATA_DIR) - (db_size or 0),
                   "disk_free": disk.free, "disk_total": disk.total,
                   "signature_mode": eimzo.SIGNATURE_MODE, "public_url": os.getenv("PUBLIC_URL") or None},
        "users": {"total": len(users), "active": sum(u.is_active for u in users), "by_role": by_role,
                  "locked": [{"id": u.id, "username": u.username, "full_name": u.full_name} for u in locked],
                  "logins_24h": audit_count("login"), "failed_24h": failed},
        "units": units, "stations": len(stations), "stations_with_profile": len(heads & set(stations)),
        "documents": {"total": sum(docs.values()), "by_status": docs},
        "assets": db.scalar(select(func.count()).where(Asset.org_id == org)) or 0,
        "backups": backups,
        "recent_logins": [{"at": at.isoformat(), "user": name, "role": role, "ip": ip} for at, name, role, ip in recent],
        "warnings": warnings,
    }
