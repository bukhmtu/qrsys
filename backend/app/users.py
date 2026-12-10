"""User administration: accounts per person, temporary passwords, bulk accounts for stations, Excel import.

Accounts are personal (one login per person): signatures are personal (E-IMZO certificate ↔ PINFL), and the
segregation-of-duties rule and the audit log only mean something when an account is one person.

A new or reset account gets a random temporary password that is shown once to the administrator and must be
changed at the first login. Passwords are stored only as PBKDF2 hashes.
"""
from __future__ import annotations

import io
import os
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from . import workflow as wf
from .db import get_db
from .deps import audit, client_ip, current_user, require, sort_key
from .models import Organization, Unit, User, utcnow
from .config import PASSWORD_PATTERN
from .security import hash_password, seal, unseal

from .fastjson import FastRoute

router = APIRouter(prefix="/api", route_class=FastRoute)

LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
LOGIN_LOCK_MINUTES = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,59}$")
PINFL_RE = re.compile(r"^\d{14}$")
ROLE_SUFFIX = {"station_head": "", "storekeeper": "ombor", "director": "rahbar",
               "chief_accountant": "bosh.buxgalter", "accountant": "material.buxgalter", "inventory_officer": "inventarizator", "admin": "admin"}
COMMON_PASSWORDS = {"12345678", "123456789", "1234567890", "password", "password1", "qwerty123", "qwertyui",
                    "11111111", "00000000", "abc12345", "parol123", "admin123", "demo1234", "qrsys123"}
_ALPHABET = "abcdefghjkmnpqrstuvwxyz"          # no i, l, o: easy to read off a printed slip
_DIGITS = "23456789"

# Cyrillic (Russian + Uzbek) -> Latin, for logins made from names
_TR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i", "й": "y",
       "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
       "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
       "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h"}


# ------------------------------------------------------------------ helpers

def temp_password() -> str:
    """Readable random password like "kq7m-x4tz": 8 random characters from 31, about 40 bits."""
    while True:
        chars = [secrets.choice(_ALPHABET + _DIGITS) for _ in range(8)]
        if any(c in _DIGITS for c in chars) and any(c in _ALPHABET for c in chars):
            return "".join(chars[:4]) + "-" + "".join(chars[4:])


def check_policy(password: str, username: str) -> None:
    if len(password) < 8 or len(password) > 128:
        raise HTTPException(400, "password_too_short")
    if not re.search(r"[A-Za-zА-Яа-яЁё]", password) or not re.search(r"\d", password):
        raise HTTPException(400, "password_needs_letters_digits")
    low = password.lower()
    if low in COMMON_PASSWORDS or (username and username.lower() in low):
        raise HTTPException(400, "password_too_common")


def slug(text: str) -> str:
    text = re.sub(r"^(ст\.?|рзд\.?|разъезд|станция|бекат)\s+", "", (text or "").strip().lower())
    out = "".join(_TR.get(ch, ch) for ch in text)
    out = re.sub(r"[‘’ʻʼ`'´]", "", out)
    out = re.sub(r"[^a-z0-9]+", "-", out).strip("-")
    return out[:40] or "user"


def with_prefix(db: Session, org_id: int, base: str) -> str:
    """Logins are unique on the whole server: a node with a login prefix gets "<prefix>.<login>"."""
    org = db.get(Organization, org_id)
    return f"{org.login_prefix}.{base}" if org and org.login_prefix else base


def free_username(db: Session, base: str, taken: set[str] | None = None) -> str:
    base = base[:56].strip(".-") or "user"
    taken = taken if taken is not None else set()
    name, n = base, 1
    while name in taken or db.scalar(select(User.id).where(User.username == name)):
        n += 1
        name = f"{base}{n}"
    taken.add(name)
    return name


def admin_out(u: User) -> dict:
    now = datetime.now(timezone.utc)
    locked = bool(u.locked_until and _aware(u.locked_until) > now)
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "position": u.position, "role": u.role,
            "unit": None if not u.unit else {"id": u.unit.id, "name": u.unit.name, "short_name": u.unit.short_name,
                                             "kind": u.unit.kind, "code": u.unit.code},
            "pinfl": u.pinfl, "phone": u.phone, "is_active": u.is_active, "locale": u.locale,
            "must_change_password": u.must_change_password, "locked": locked, "password_viewable": bool(u.password_enc),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "created_at": u.created_at.isoformat() if u.created_at else None}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _unit(db: Session, user: User, unit_id: int | None) -> Unit | None:
    if not unit_id:
        return None
    u = db.get(Unit, unit_id)
    if not u or u.org_id != user.org_id:
        raise HTTPException(400, "bad_unit_id")
    return u


def _validate(db: Session, admin: User, role: str, unit: Unit | None, pinfl: str | None, user_id: int | None) -> None:
    if role not in wf.ROLES:
        raise HTTPException(400, "bad_role")
    if role == "station_head" and not unit:
        raise HTTPException(400, "unit_required")
    if role == "storekeeper" and unit and unit.kind != "warehouse":
        raise HTTPException(400, "storekeeper_needs_warehouse")
    if pinfl:
        if not PINFL_RE.fullmatch(pinfl):
            raise HTTPException(400, "bad_pinfl")
        other = db.scalar(select(User.id).where(User.org_id == admin.org_id, User.pinfl == pinfl, User.id != (user_id or 0)))
        if other:
            raise HTTPException(409, "duplicate_pinfl")


def initial_password(username: str) -> str:
    """The organization's pattern (PASSWORD_PATTERN, e.g. "{login}1") or a random temporary password."""
    return PASSWORD_PATTERN.replace("{login}", username) if PASSWORD_PATTERN else temp_password()


def must_change_initial() -> bool:
    """A random temporary password must be replaced at first login; a pattern password is kept."""
    return not PASSWORD_PATTERN


def credentials_for(usernames: list[str]) -> list[tuple[str, str]]:
    """(initial password, hash) for each login. PBKDF2 releases the GIL, so threads hash them in parallel:
    150 station accounts take a few seconds instead of most of a minute."""
    passwords = [initial_password(u) for u in usernames]
    if len(passwords) < 4:
        return [(p, hash_password(p)) for p in passwords]
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        return list(zip(passwords, pool.map(hash_password, passwords)))


def set_password(u: User, password: str, pw_hash: str | None = None, *, must_change: bool) -> None:
    u.password_hash = pw_hash or hash_password(password)
    u.password_enc = seal(password)
    u.must_change_password = must_change


def new_user(db: Session, admin: User, *, username: str, full_name: str, role: str, unit: Unit | None,
             position: str | None = None, pinfl: str | None = None, phone: str | None = None,
             locale: str = "uz", credentials: tuple[str, str] | None = None) -> tuple[User, str]:
    password, pw_hash = credentials or credentials_for([username])[0]
    u = User(org_id=admin.org_id, username=username, full_name=full_name, position=position, role=role,
             unit_id=unit.id if unit else None, pinfl=pinfl, phone=phone, locale=locale,
             password_hash=pw_hash, password_enc=seal(password), must_change_password=must_change_initial(),
             token_version=0, failed_logins=0)
    db.add(u)
    db.flush()
    u.unit = unit
    return u, password


def load_user(db: Session, admin: User, uid: int) -> User:
    u = db.scalar(select(User).where(User.id == uid, User.org_id == admin.org_id).options(selectinload(User.unit)))
    if not u:
        raise HTTPException(404, "not_found")
    return u


def clean(v):
    return (v.strip() or None) if isinstance(v, str) else v


# ------------------------------------------------------------------ login protection (used by /api/auth/login)

def login_locked(u: User) -> int:
    """Minutes left while the account is locked after too many failed attempts (0 = not locked)."""
    if u.locked_until and _aware(u.locked_until) > datetime.now(timezone.utc):
        return max(1, int((_aware(u.locked_until) - datetime.now(timezone.utc)).total_seconds() // 60) + 1)
    return 0


def login_failed(u: User) -> None:
    u.failed_logins = (u.failed_logins or 0) + 1
    if u.failed_logins >= LOGIN_MAX_ATTEMPTS:
        u.locked_until = utcnow() + timedelta(minutes=LOGIN_LOCK_MINUTES)
        u.failed_logins = 0


def login_ok(u: User) -> None:
    u.failed_logins = 0
    u.locked_until = None
    u.last_login_at = utcnow()


# ------------------------------------------------------------------ endpoints

@router.get("/users")
def list_users(q: str | None = None, role: str | None = None, unit_id: int | None = None,
               active: bool | None = None, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    stmt = select(User).where(User.org_id == admin.org_id).options(selectinload(User.unit))
    if role:
        stmt = stmt.where(User.role == role)
    if unit_id:
        stmt = stmt.where(User.unit_id == unit_id)
    if active is not None:
        stmt = stmt.where(User.is_active.is_(active))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.outerjoin(Unit, Unit.id == User.unit_id).where(or_(
            User.username.ilike(like), User.full_name.ilike(like), User.position.ilike(like), User.pinfl.ilike(like),
            Unit.name.ilike(like)))
    users = db.scalars(stmt).all()
    users.sort(key=lambda u: (not u.is_active, sort_key(u.unit.short_name if u.unit else ""), u.role, u.username))
    return [admin_out(u) for u in users]


class UserIn(BaseModel):
    username: str | None = Field(default=None, max_length=60)
    full_name: str = Field(min_length=3, max_length=200)
    position: str | None = Field(default=None, max_length=200)
    role: str
    unit_id: int | None = None
    pinfl: str | None = None
    phone: str | None = Field(default=None, max_length=40)
    locale: str = Field(default="uz", pattern="^(uz|ru)$")


@router.post("/users")
def create_user(body: UserIn, request: Request, admin: User = Depends(require("admin")),
                db: Session = Depends(get_db)):
    unit = _unit(db, admin, body.unit_id)
    pinfl = clean(body.pinfl)
    _validate(db, admin, body.role, unit, pinfl, None)
    username = clean(body.username)
    if username:
        username = username.lower()
        if not USERNAME_RE.fullmatch(username):
            raise HTTPException(400, "bad_username")
        if db.scalar(select(User.id).where(User.username == username)):
            raise HTTPException(409, "duplicate_username")
    else:
        parts = slug(body.full_name).split("-")
        username = free_username(db, with_prefix(db, admin.org_id, ".".join(parts[:2]) if len(parts) > 1 else parts[0]))
    u, password = new_user(db, admin, username=username, full_name=body.full_name.strip(), role=body.role, unit=unit,
                           position=clean(body.position), pinfl=pinfl, phone=clean(body.phone), locale=body.locale)
    audit(db, admin, "create", "user", u.id, client_ip(request),
          {"username": u.username, "role": u.role, "unit": unit.name if unit else None})
    db.commit()
    return {"user": admin_out(u), "password": password}


class UserPatch(BaseModel):
    full_name: str | None = Field(default=None, min_length=3, max_length=200)
    position: str | None = Field(default=None, max_length=200)
    role: str | None = None
    unit_id: int | None = None
    pinfl: str | None = None
    phone: str | None = Field(default=None, max_length=40)
    is_active: bool | None = None
    locale: str | None = Field(default=None, pattern="^(uz|ru)$")


@router.patch("/users/{uid}")
def patch_user(uid: int, body: UserPatch, request: Request, admin: User = Depends(require("admin")),
               db: Session = Depends(get_db)):
    u = load_user(db, admin, uid)
    data = {k: clean(v) for k, v in body.model_dump(exclude_unset=True).items()}
    if u.id == admin.id and (data.get("is_active") is False or data.get("role", "admin") != "admin"):
        raise HTTPException(400, "cannot_lock_yourself_out")
    role = data.get("role", u.role)
    unit = _unit(db, admin, data["unit_id"]) if "unit_id" in data else u.unit
    _validate(db, admin, role, unit, data.get("pinfl", u.pinfl), u.id)
    changes = {}
    for k, v in data.items():
        if getattr(u, k) != v:
            changes[k] = {"from": getattr(u, k), "to": v}
            setattr(u, k, v)
    if "unit_id" in data:
        u.unit = unit
    if "is_active" in changes or "role" in changes or "unit_id" in changes:
        u.token_version = (u.token_version or 0) + 1        # open sessions must log in again with the new rights
    if changes:
        audit(db, admin, "update", "user", u.id, client_ip(request), {"username": u.username, "changes": {
            k: {"from": str(v["from"]) if v["from"] is not None else None, "to": str(v["to"]) if v["to"] is not None else None}
            for k, v in changes.items()}})
    db.commit()
    return admin_out(u)


@router.post("/users/{uid}/reset-password")
def reset_password(uid: int, request: Request, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    u = load_user(db, admin, uid)
    password = initial_password(u.username)
    set_password(u, password, must_change=must_change_initial())
    u.token_version = (u.token_version or 0) + 1
    u.failed_logins, u.locked_until = 0, None
    audit(db, admin, "reset_password", "user", u.id, client_ip(request), {"username": u.username})
    db.commit()
    return {"user": admin_out(u), "password": password}


@router.get("/users/{uid}/password")
def view_password(uid: int, request: Request, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    u = load_user(db, admin, uid)
    password = unseal(u.password_enc)
    if password is None:
        raise HTTPException(404, "password_not_stored")
    audit(db, admin, "view_password", "user", u.id, client_ip(request), {"username": u.username})
    db.commit()
    return {"id": u.id, "username": u.username, "password": password}


@router.get("/users-passwords")
def view_all_passwords(request: Request, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    users = db.scalars(select(User).where(User.org_id == admin.org_id)).all()
    out = {str(u.id): unseal(u.password_enc) for u in users if u.password_enc}
    audit(db, admin, "view_passwords", "user", None, client_ip(request), {"count": len(out)})
    db.commit()
    return out


@router.post("/users-passwords/apply-pattern")
def apply_password_pattern(request: Request, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    """Give every active account its pattern password (PASSWORD_PATTERN). Existing sessions of others end."""
    if not PASSWORD_PATTERN:
        raise HTTPException(400, "no_password_pattern")
    users = db.scalars(select(User).where(User.org_id == admin.org_id, User.is_active.is_(True))).all()
    for u, (pw, h) in zip(users, credentials_for([u.username for u in users])):
        set_password(u, pw, h, must_change=False)
        u.failed_logins, u.locked_until = 0, None
        if u.id != admin.id:
            u.token_version = (u.token_version or 0) + 1
    audit(db, admin, "apply_password_pattern", "user", None, client_ip(request), {"count": len(users)})
    db.commit()
    return {"updated": len(users)}


@router.post("/users/{uid}/unlock")
def unlock_user(uid: int, request: Request, admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    u = load_user(db, admin, uid)
    u.failed_logins, u.locked_until = 0, None
    audit(db, admin, "unlock", "user", u.id, client_ip(request), {"username": u.username})
    db.commit()
    return admin_out(u)


class BulkIn(BaseModel):
    kinds: list[str] = Field(default_factory=lambda: ["station"])
    roles: list[str] = Field(default_factory=lambda: ["station_head"])
    unit_ids: list[int] | None = None          # only these units (default: every active unit of the kinds)
    dry_run: bool = True


@router.post("/users/bulk")
def bulk_accounts(body: BulkIn, request: Request, admin: User = Depends(require("admin")),
                  db: Session = Depends(get_db)):
    """One account per unit and role (e.g. a station head for every station), for units that lack one."""
    if not body.roles or any(r not in ("station_head", "storekeeper") for r in body.roles):
        raise HTTPException(400, "bad_role")
    if "storekeeper" in body.roles and set(body.kinds) - {"warehouse"}:
        raise HTTPException(400, "storekeeper_needs_warehouse")
    stmt = select(Unit).where(Unit.org_id == admin.org_id, Unit.is_active.is_(True), Unit.kind.in_(body.kinds))
    if body.unit_ids:
        stmt = stmt.where(Unit.id.in_(body.unit_ids))
    units = sorted(db.scalars(stmt).all(), key=lambda u: sort_key(u.short_name))
    have = set(db.execute(select(User.unit_id, User.role).where(User.org_id == admin.org_id,
                                                                User.is_active.is_(True))).all())
    taken: set[str] = set()
    rows, skipped = [], 0
    for unit in units:
        for role in body.roles:
            if (unit.id, role) in have:
                skipped += 1
                continue
            suffix = ROLE_SUFFIX[role]
            username = free_username(db, with_prefix(db, admin.org_id, f"{slug(unit.short_name)}.{suffix}" if suffix
                                                     else slug(unit.short_name)), taken)
            label = wf.ROLES[role]
            row = {"username": username, "role": role, "unit": {"id": unit.id, "name": unit.name,
                                                                "short_name": unit.short_name, "kind": unit.kind},
                   "full_name": f"{unit.short_name} — {label}", "password": None}
            rows.append((row, unit, label))
    if not body.dry_run:
        for (row, unit, label), creds in zip(rows, credentials_for([r["username"] for r, _, _ in rows])):
            u, row["password"] = new_user(db, admin, username=row["username"], full_name=row["full_name"],
                                          role=row["role"], unit=unit, position=f"{label} ({unit.short_name})",
                                          credentials=creds)
            row["id"] = u.id
    rows = [r for r, _, _ in rows]
    if not body.dry_run and rows:
        audit(db, admin, "bulk_create", "user", None, client_ip(request),
              {"kinds": body.kinds, "roles": body.roles, "created": len(rows)})
        db.commit()
    return {"rows": rows, "skipped": skipped, "dry_run": body.dry_run}


@router.get("/users/template.xlsx")
def users_template(admin: User = Depends(require("admin")), db: Session = Depends(get_db)):
    wb = Workbook()
    ws = wb.active
    ws.title = "Foydalanuvchilar"
    heads = ["F.I.Sh.", "Lavozim", "Bo'linma (nomi yoki 1C kodi)", "Rol", "JShShIR", "Telefon", "Login (ixtiyoriy)"]
    ws.append(heads)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="E8EEF7")
    ws.append(["Karimov Anvar Baxtiyorovich", "Stansiya boshlig'i", "Нурбулок", "Talab qiluvchi", "", "", ""])
    ws.append(["Rahimova Dilnoza", "MOL", "Нурбулок", "Qabul qiluvchi", "", "", ""])
    for i, w in enumerate([34, 24, 30, 20, 18, 16, 18], start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    roles = wb.create_sheet("Rollar")
    roles.append(["Rol (shu nomlardan biri)", "Kod"])
    for code, name in wf.ROLES.items():
        roles.append([name, code])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="QRSYS_foydalanuvchilar.xlsx"'})


# ------------------------------------------------------------------ Excel import of people (import kind "users")

ROLE_WORDS = [("inventar", "inventory_officer"), ("инвентар", "inventory_officer"), ("bosh buxgalter", "chief_accountant"), ("главный бухгалтер", "chief_accountant"), ("гл. бух", "chief_accountant"),
              ("glavn", "chief_accountant"), ("material", "accountant"), ("buxgalter", "accountant"), ("бухгалтер", "accountant"),
              ("stansiya", "station_head"), ("bekat", "station_head"), ("станци", "station_head"), ("начальник ст", "station_head"),
              ("talab", "station_head"), ("требов", "station_head"), ("qabul", "station_head"), ("получ", "station_head"),
              ("omborxona", "storekeeper"), ("omborchi", "storekeeper"), ("ombor", "storekeeper"), ("кладов", "storekeeper"),
              ("склад", "storekeeper"), ("заведующ", "storekeeper"), ("ruxsat", "director"), ("rahbar", "director"),
              ("руковод", "director"), ("директор", "director"), ("admin", "admin")]


def _role(text: str) -> str | None:
    t = re.sub(r"\s+", " ", (text or "").strip().lower().replace("‘", "'").replace("’", "'"))
    if t in wf.ROLES:
        return t
    return next((code for word, code in ROLE_WORDS if word in t), None)


def _col(h: str) -> str | None:
    h = re.sub(r"\s+", " ", (h or "").lower().replace("‘", "'").replace("’", "'")).strip()
    for words, key in ((("f.i.sh", "fish", "фио", "ф.и.о", "full name"), "full_name"), (("lavozim", "должн", "position"), "position"),
                       (("bo'linma", "bekat", "stansiya", "подраздел", "станц", "unit"), "unit"), (("rol", "роль", "role"), "role"),
                       (("jshshir", "pinfl", "пинфл", "жшшир"), "pinfl"), (("telefon", "телефон", "phone"), "phone"),
                       (("login", "логин", "username"), "username")):
        if any(h.startswith(w) or w in h for w in words):
            return key
    return None


def import_users(db: Session, admin: User, rows: list[list[str]], commit: bool) -> dict:
    if admin.role != "admin":
        raise HTTPException(403, "forbidden")
    problems: list[dict] = []
    header_at, cols = None, {}
    for i, row in enumerate(rows[:20]):
        keys = {j: _col(c) for j, c in enumerate(row)}
        if "full_name" in keys.values() and "role" in keys.values():
            header_at = i
            for j, k in keys.items():
                if k and k not in cols:
                    cols[k] = j
            break
    if header_at is None:
        return {"summary": {}, "preview": [], "problems": [{"level": "error", "code": "users_no_header"}],
                "new_nomenclature": []}
    units = db.scalars(select(Unit).where(Unit.org_id == admin.org_id)).all()
    by_name = {sort_key(u.short_name): u for u in units} | {sort_key(u.name): u for u in units} | {
        sort_key(u.code): u for u in units}
    taken: set[str] = set()
    pinfls: set[str] = set()
    preview, created = [], 0
    for n, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        get = lambda k: (row[cols[k]].strip() if k in cols and cols[k] < len(row) else "")  # noqa: E731
        full_name = re.sub(r"\s+", " ", get("full_name"))
        if not full_name:
            continue
        role = _role(get("role"))
        unit_txt = get("unit")
        unit = by_name.get(sort_key(re.sub(r"^ст\.?\s+", "", unit_txt, flags=re.I))) or by_name.get(sort_key(unit_txt))
        pinfl = re.sub(r"\D", "", get("pinfl")) or None
        state, error = "new", None
        if not role:
            error = "users_bad_role"
        elif unit_txt and not unit:
            error = "users_unit_not_found"
        elif role == "station_head" and not unit:
            error = "unit_required"
        elif role == "storekeeper" and unit and unit.kind != "warehouse":
            error = "storekeeper_needs_warehouse"
        elif pinfl and (not PINFL_RE.fullmatch(pinfl) or pinfl in pinfls or db.scalar(
                select(User.id).where(User.org_id == admin.org_id, User.pinfl == pinfl))):
            error = "bad_pinfl" if not PINFL_RE.fullmatch(pinfl) else "duplicate_pinfl"
        username = get("username").lower() or None
        if not error and username:
            if not USERNAME_RE.fullmatch(username):
                error = "bad_username"
            elif username in taken or db.scalar(select(User.id).where(User.username == username)):
                state = "exists"
        if error:
            problems.append({"level": "error", "code": "users_row", "params": {"row": n, "error": error, "name": full_name}})
            state = "error"
        if state == "new" and not username:
            parts = slug(full_name).split("-")
            username = free_username(db, with_prefix(db, admin.org_id, ".".join(parts[:2]) if len(parts) > 1
                                                     else parts[0]), taken)
        elif username:
            taken.add(username)
        if pinfl:
            pinfls.add(pinfl)
        item = {"row": n, "full_name": full_name, "position": get("position") or None, "role": role,
                "unit": unit.short_name if unit else (unit_txt or None), "unit_id": unit.id if unit else None,
                "username": username, "pinfl": pinfl, "phone": get("phone") or None,
                "state": state, "password": None}
        preview.append(item)
    new_rows = [p for p in preview if p["state"] == "new"]
    if not new_rows:
        problems.append({"level": "error", "code": "users_nothing_new"})
    if commit and not any(p["level"] == "error" for p in problems):
        for p, creds in zip(new_rows, credentials_for([p["username"] for p in new_rows])):
            unit = db.get(Unit, p["unit_id"]) if p["unit_id"] else None
            _, p["password"] = new_user(db, admin, username=p["username"], full_name=p["full_name"], role=p["role"],
                                        unit=unit, position=p["position"], pinfl=p["pinfl"], phone=p["phone"],
                                        credentials=creds)
            created += 1
    summary = {"new": len(new_rows), "existing": sum(p["state"] == "exists" for p in preview),
               "errors": sum(p["state"] == "error" for p in preview)}
    return {"summary": summary, "preview": preview, "problems": problems, "new_nomenclature": [], "created": created}



def reseal_passwords(db: Session) -> int:
    """Stored passwords are encrypted with this server's SECRET_KEY. Data copied from another server (deploy/
    copy_db.py) carries copies the new key cannot open, so the administrator could not view those passwords.
    With a password pattern, such a copy is restored when the account still has its initial password (checked
    against the hash). Returns how many were restored."""
    global RESEAL_STATE
    from .security import verify_password
    fixed = unreadable = 0
    todo = db.scalars(select(User).where(User.password_enc.is_not(None)).order_by(User.id)).all()
    for i, u in enumerate(todo, start=1):
        RESEAL_STATE = f"running:{i}/{len(todo)}:{fixed}"
        if unseal(u.password_enc) is not None:
            continue
        unreadable += 1
        initial = initial_password(u.username)
        if verify_password(initial, u.password_hash):
            u.password_enc = seal(initial)
            db.commit()
            fixed += 1
    RESEAL_STATE = f"done:{fixed}/{unreadable}/{len(todo)}:{'std' if PASSWORD_PATTERN == '{login}1' else 'other'}"
    return fixed


RESEAL_STATE = "off"


def reseal_passwords_in_background() -> None:
    """reseal_passwords at startup, in a thread: the hash check is slow on purpose. Once fixed, nothing to do."""
    global RESEAL_STATE
    if not PASSWORD_PATTERN:
        return
    import threading
    import traceback
    from .db import SessionLocal
    RESEAL_STATE = "running"

    def work():
        global RESEAL_STATE
        try:
            with SessionLocal() as db:
                reseal_passwords(db)
        except Exception as e:                  # never disturb the server: the next start tries again
            RESEAL_STATE = f"error:{type(e).__name__}"
            traceback.print_exc()
    threading.Thread(target=work, daemon=True, name="reseal-passwords").start()
