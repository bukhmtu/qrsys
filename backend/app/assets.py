"""Fixed assets and QR inventory (инвентаризация).

Every asset gets an inventory number "<PREFIX>-<account>-<sequence>", e.g. "BX-0150-001482". The QR label holds
only a link to the asset card (<PUBLIC_URL>/#/a/<inv_no>), so a label never goes stale when data changes.

An inventory session is a count by a commission over one department (or the whole organization): every asset in
scope starts "pending"; scanning marks it found (or moved, when found in another room / department); assets
registered during the count are "new"; when the session is closed, whatever was not found becomes "missing" and
goes into the act (INV-1).
"""
from __future__ import annotations

import calendar
import io
import os
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

import segno
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from .config import DATA_DIR
from .db import get_db
from .deps import INVENTORY_OFFICER, asset_reader, audit, client_ip, require, sort_key, unit_scope
from .models import Asset, AssetEvent, AssetPhoto, InventoryItem, InventorySession, Organization, Unit, User, utcnow

from .fastjson import FastRoute

router = APIRouter(prefix="/api", route_class=FastRoute)

ASSET_PREFIX = re.sub(r"[^A-Z0-9]", "", os.getenv("ASSET_PREFIX", "BX").upper()) or "BX"
PUBLIC_URL = os.getenv("PUBLIC_URL", "").strip().rstrip("/")
LABEL_TITLE = os.getenv("LABEL_TITLE", "O'ZBEKISTON TEMIR YO'LLARI").strip()   # top line of the QR label
LABEL_ORG = os.getenv("LABEL_ORG", "").strip()                                 # default: organization code / name
# who keeps the accounting of equipment (transfer acts, assets from receipts)
ACCOUNTING_ROLES = ("chief_accountant", "accountant", "storekeeper")
# who registers equipment, prints labels and runs stock-takes
WRITE_ROLES = ACCOUNTING_ROLES + (INVENTORY_OFFICER,)

# category -> default balance account (Uzbek chart of accounts, NAS 21): 0140 furniture & office equipment,
# 0150 computers & computing equipment, 0190 other fixed assets
CATEGORIES = {"computer": "0150", "laptop": "0150", "monoblock": "0150", "printer": "0150", "monitor": "0150",
              "network": "0150", "ups": "0150", "phone": "0150", "furniture": "0140", "other": "0190"}
ACCOUNTS = ["0120", "0130", "0140", "0150", "0160", "0190"]
# useful life in years for straight-line depreciation (Tax Code of Uzbekistan, art. 308: computers and data
# processing equipment 20 % a year -> 5 years; furniture and other office property 15 % -> ~7 years).
# An asset can carry its own `useful_life`, which wins.
USEFUL_LIFE = {"computer": 5, "laptop": 5, "monoblock": 5, "printer": 5, "monitor": 5, "network": 5, "ups": 5,
               "phone": 5, "furniture": 7, "other": 7}
STATUSES = ("working", "repair", "broken", "written_off")
RESULTS = ("pending", "found", "labeled", "moved", "new", "missing")
DEFAULT_NAME = {"computer": "Kompyuter (tizim bloki)", "laptop": "Noutbuk", "monoblock": "Monoblok",
                "printer": "Printer", "monitor": "Monitor"}
CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-]{2,38}$")
PHOTO_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG": "image/png", b"RIFF": "image/webp"}
MAX_PHOTO = 5 * 1024 * 1024


# ------------------------------------------------------------------ helpers

def org_prefix(db: Session, org_id: int) -> str:
    org = db.get(Organization, org_id)
    return (org.asset_prefix if org and org.asset_prefix else None) or ASSET_PREFIX


def make_inv_no(account: str, seq: int, prefix: str = ASSET_PREFIX) -> str:
    return f"{prefix}-{account}-{seq:06d}"


# words in a fixed asset's name (as 1C writes it, Russian or Uzbek) -> category; the first that fits wins
# ("Компьютер ... + Монитор 22" is a computer: the computer words come before the monitor ones)
NAME_CATEGORY = [(("ноутбук", "noutbuk", "laptop"), "laptop"), (("моноблок", "monoblok"), "monoblock"),
                 (("компьютер", "компютер", "kompyuter", "тизим блок", "сервер", "server", "системный блок"), "computer"),
                 (("мфу", "принтер", "printer", "сканер", "копир"), "printer"), (("монитор", "monitor"), "monitor"),
                 (("ибп", "бесперебой", "ups"), "ups"), (("телефон", "telefon"), "phone"),
                 (("коммутатор", "свитч", "switch", "модем", "маршрутиз", "router", "шасси", "контроллер", "rack",
                   "шкаф-19", "сетев"), "network"),
                 (("стол", "стул", "кресло", "шкаф", "stol", "stul"), "furniture")]


def guess_category(name: str) -> str:
    low = (name or "").lower()
    return next((cat for words, cat in NAME_CATEGORY if any(w in low for w in words)), "other")


def next_seq(db: Session, org_id: int) -> int:
    return (db.scalar(select(func.max(Asset.seq)).where(Asset.org_id == org_id)) or 0) + 1


def code_from_scan(text: str) -> str:
    """The inventory number from whatever a scanner returned: the label URL or the bare number."""
    text = (text or "").strip()
    m = re.search(r"#/a/([^/?#\s]+)", text)
    return (m[1] if m else text).strip().upper()


def event(db: Session, user: User | None, asset: Asset, kind: str, data: dict | None = None,
          session_id: int | None = None) -> None:
    db.add(AssetEvent(org_id=asset.org_id, asset_id=asset.id, kind=kind, data=data, session_id=session_id,
                      user_id=user.id if user else None))


def _dec(v) -> str | None:
    return None if v is None else str(Decimal(v).quantize(Decimal("0.01")))


def life_years(category: str, own: int | None = None) -> int:
    return own or USEFUL_LIFE.get(category, 7)


def depreciation(a: Asset, on: date) -> dict | None:
    """Straight-line depreciation of one asset on a date.

    Only the year of commissioning is known for imported equipment, so charging starts on 1 January of `year_in`
    and a month counts once it is over (on the last day of a month, that month is included)."""
    if a.initial_value is None or a.initial_value <= 0 or not a.year_in:
        return None
    value, life = Decimal(a.initial_value), life_years(a.category, a.useful_life)
    total = life * 12

    def used(d: date) -> int:
        done = d.month if d.day == calendar.monthrange(d.year, d.month)[1] else d.month - 1
        return min(max((d.year - a.year_in) * 12 + done, 0), total)

    def acc(months: int) -> Decimal:
        return value if months >= total else (value * months / total).quantize(Decimal("0.01"))

    months, before = used(on), used(date(on.year - 1, 12, 31))
    return {"life_years": life, "rate": float(round(Decimal(100) / life, 2)), "initial": value,
            "monthly": (value / total).quantize(Decimal("0.01")), "months": months, "months_total": total,
            "this_year": acc(months) - acc(before), "accumulated": acc(months), "net": value - acc(months),
            "fully": months >= total}


def unit_for_department(db: Session, org_id: int, department: str | None, exclude_id: int | None = None) -> int | None:
    """The unit a department is linked to (fixed_assets.link_departments), taken from its other assets."""
    if not department:
        return None
    return db.scalar(select(Asset.unit_id).where(Asset.org_id == org_id, Asset.department == department,
                                                 Asset.unit_id.is_not(None), Asset.id != (exclude_id or 0)).limit(1)) \
        or db.scalar(select(Unit.id).where(Unit.org_id == org_id, or_(Unit.name == department,         # first visit:
                                                                      Unit.short_name == department)).limit(1))  # a unit's name


def asset_row(a: Asset) -> dict:
    return {"id": a.id, "inv_no": a.inv_no, "category": a.category, "name": a.name, "brand_model": a.brand_model,
            "serial": a.serial, "department": a.department, "location": a.location, "responsible": a.responsible,
            "account": a.account, "year_in": a.year_in, "status": a.status, "ext_inv_no": a.ext_inv_no,
            "unit_id": a.unit_id, "qty": a.qty or 1,
            "spec": (a.specs or {}).get("cpu") or (a.specs or {}).get("printer_type"),
            "label_printed": a.label_printed_at is not None,
            "last_seen_at": a.last_seen_at.isoformat() if a.last_seen_at else None}


# asset_row from plain columns, for long lists: building full Asset objects cost more than the query itself
_ROW_COLS = (Asset.id, Asset.inv_no, Asset.category, Asset.name, Asset.brand_model, Asset.serial, Asset.department,
             Asset.location, Asset.responsible, Asset.account, Asset.year_in, Asset.status, Asset.ext_inv_no,
             Asset.unit_id, Asset.specs, Asset.label_printed_at, Asset.last_seen_at, Asset.qty)


def _row_from_cols(r) -> dict:
    specs = r.specs or {}
    return {"id": r.id, "inv_no": r.inv_no, "category": r.category, "name": r.name, "brand_model": r.brand_model,
            "serial": r.serial, "department": r.department, "location": r.location, "responsible": r.responsible,
            "account": r.account, "year_in": r.year_in, "status": r.status, "ext_inv_no": r.ext_inv_no,
            "unit_id": r.unit_id, "qty": r.qty or 1, "spec": specs.get("cpu") or specs.get("printer_type"),
            "label_printed": r.label_printed_at is not None,
            "last_seen_at": r.last_seen_at.isoformat() if r.last_seen_at else None}


def item_out(it: InventoryItem, with_asset: bool = True) -> dict:
    out = {"id": it.id, "session_id": it.session_id, "result": it.result,
           "expected_department": it.expected_department, "expected_location": it.expected_location,
           "found_department": it.found_department, "found_location": it.found_location,
           "expected_status": it.expected_status, "found_status": it.found_status,
           "scanned_at": it.scanned_at.isoformat() if it.scanned_at else None,
           "scanned_by": it.scanner.full_name if it.scanner else None, "note": it.note,
           "expected_qty": it.expected_qty, "counted": it.counted, "written_off": it.written_off or 0}
    if with_asset:
        out["asset"] = asset_row(it.asset)
    return out


def session_counts(items: list[InventoryItem]) -> dict:
    counts = {r: 0 for r in RESULTS}
    for it in items:
        counts[it.result] = counts.get(it.result, 0) + 1
    counts["total"] = len(items)
    counts["checked"] = len(items) - counts["pending"] - counts["missing"]
    return counts


def session_out(s: InventorySession, items: bool = False) -> dict:
    out = {"id": s.id, "number": s.number, "on_date": str(s.on_date), "department": s.department, "kind": s.kind or "check",
           "category": s.category, "commission": s.commission, "status": s.status, "notes": s.notes,
           "created_at": s.created_at.isoformat(), "closed_at": s.closed_at.isoformat() if s.closed_at else None,
           "counts": session_counts(s.items)}
    if items:
        rows = sorted(s.items, key=lambda it: (RESULTS.index(it.result) if it.result != "pending" else -1,
                                               sort_key(it.asset.department or ""), it.asset.seq))
        out["items"] = [item_out(it) for it in rows]
    return out


def open_item(db: Session, asset: Asset) -> InventoryItem | None:
    return db.scalar(select(InventoryItem).join(InventorySession).where(
        InventoryItem.asset_id == asset.id, InventorySession.status == "open").order_by(InventorySession.id.desc()))


def asset_full(db: Session, a: Asset) -> dict:
    events = db.scalars(select(AssetEvent).where(AssetEvent.asset_id == a.id).options(
        selectinload(AssetEvent.user)).order_by(AssetEvent.at.desc(), AssetEvent.id.desc()).limit(60)).all()
    last = db.scalar(select(InventoryItem).join(InventorySession).where(
        InventoryItem.asset_id == a.id, InventoryItem.scanned_at.is_not(None)).order_by(
        InventoryItem.scanned_at.desc()))
    it = open_item(db, a)
    # every stock-take that saw this thing, newest first: the dates stay with it year after year
    seen = db.execute(select(InventorySession.number, InventorySession.on_date, InventorySession.kind,
                             InventoryItem.scanned_at, InventoryItem.result).join(InventoryItem.session).where(
        InventoryItem.asset_id == a.id, InventoryItem.scanned_at.is_not(None))
        .order_by(InventoryItem.scanned_at.desc()).limit(30)).all()
    dep = depreciation(a, date.today())
    return {**asset_row(a), "receipt_doc": a.receipt_doc, "initial_value": _dec(a.initial_value),
            "residual_value": _dec(a.residual_value), "specs": a.specs or {}, "notes": a.notes,
            "useful_life": a.useful_life, "life_years": life_years(a.category, a.useful_life),
            "unit": {"id": a.unit.id, "name": a.unit.name, "kind": a.unit.kind} if a.unit else None,
            "depreciation": None if not dep else {k: _dec(v) if isinstance(v, Decimal) else v for k, v in dep.items()},
            "has_photo": a.has_photo, "created_at": a.created_at.isoformat(),
            "label_printed_at": a.label_printed_at.isoformat() if a.label_printed_at else None,
            "last_inventory": None if not last else {"number": last.session.number,
                                                     "at": last.scanned_at.isoformat(), "result": last.result},
            "inventories": [{"number": r.number, "on_date": str(r.on_date), "kind": r.kind or "check",
                             "at": r.scanned_at.isoformat(), "result": r.result} for r in seen],
            "open_item": None if not it else {**item_out(it, with_asset=False), "session_number": it.session.number,
                                              "session_department": it.session.department},
            "events": [{"kind": e.kind, "at": e.at.isoformat(), "user": e.user.full_name if e.user else None,
                        "data": e.data, "session_id": e.session_id} for e in events]}


def load_asset(db: Session, user: User, code: str) -> Asset:
    a = db.scalar(select(Asset).where(Asset.org_id == user.org_id, Asset.inv_no == code_from_scan(code)))
    scope = unit_scope(user)
    if not a or (scope and a.unit_id != scope):         # a station head sees only the equipment of their station
        raise HTTPException(404, "asset_not_found")
    return a


def load_session(db: Session, user: User, sid: int) -> InventorySession:
    s = db.scalar(select(InventorySession).where(InventorySession.id == sid, InventorySession.org_id == user.org_id)
                  .options(selectinload(InventorySession.items).selectinload(InventoryItem.asset),
                           selectinload(InventorySession.items).selectinload(InventoryItem.scanner)))
    if not s:
        raise HTTPException(404, "not_found")
    return s


def clean(v):
    return v.strip() or None if isinstance(v, str) else v


# ------------------------------------------------------------------ QR

@router.get("/qr/{code}.svg", include_in_schema=False)
def qr_svg(code: str, request: Request):
    """QR for a label: a link to the asset card. Public (it holds no data), cached by the browser."""
    code = code.upper()
    if not CODE_RE.fullmatch(code):
        raise HTTPException(400, "bad_code")
    base = PUBLIC_URL or str(request.base_url).rstrip("/")
    qr = segno.make(f"{base}/#/a/{code}", error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", border=0, xmldecl=False, omitsize=True, dark="#000")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


# ------------------------------------------------------------------ assets

PLACE_KINDS = ("station", "department", "facility", "warehouse")


def place_list(deps, counts: dict, last: dict, unit_rows) -> list[dict]:
    """Every place a stock-take can visit, with its kind: the departments written on the equipment (a name that is
    also a unit takes that unit's kind: station, enterprise, warehouse) and every active unit, empty ones too."""
    kind_of = {}
    for u in unit_rows:
        for n in (u.name, u.short_name):
            kind_of.setdefault(n, u.kind if u.kind in PLACE_KINDS else "department")
    names = set(deps) | {u.short_name for u in unit_rows}
    return sorted(({"name": n, "kind": kind_of.get(n, "department"), "n": counts.get(n, 0),
                    "last": str(last[n]) if last.get(n) else None} for n in names), key=lambda p: sort_key(p["name"]))


@router.get("/assets/meta")
def assets_meta(user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    dep_counts = dict(db.execute(select(Asset.department, func.count()).where(
        Asset.org_id == user.org_id, Asset.department.is_not(None), Asset.status != "written_off")
        .group_by(Asset.department)).all())
    deps = db.scalars(select(Asset.department).where(Asset.org_id == user.org_id, Asset.department.is_not(None))
                      .distinct()).all()
    last = dict(db.execute(select(InventorySession.department, func.max(InventorySession.on_date)).where(
        InventorySession.org_id == user.org_id, InventorySession.department.is_not(None))
        .group_by(InventorySession.department)).all())
    unit_rows = db.execute(select(Unit.short_name, Unit.name, Unit.kind).where(
        Unit.org_id == user.org_id, Unit.is_active.is_(True))).all()
    units = [u.short_name for u in unit_rows]
    places = place_list(deps, dep_counts, last, unit_rows)
    counts = dict(db.execute(select(Asset.category, func.count()).where(
        Asset.org_id == user.org_id, Asset.status != "written_off").group_by(Asset.category)).all())
    status = dict(db.execute(select(Asset.status, func.count()).where(Asset.org_id == user.org_id)
                             .group_by(Asset.status)).all())
    labeled = db.scalar(select(func.count()).where(Asset.org_id == user.org_id,
                                                   Asset.label_printed_at.is_not(None))) or 0
    org = db.get(Organization, user.org_id)
    return {"label_title": LABEL_TITLE, "label_org": LABEL_ORG or org.code_1c or org.short_name,
            "categories": CATEGORIES, "accounts": ACCOUNTS, "statuses": STATUSES, "results": RESULTS,
            "departments": sorted(deps, key=sort_key), "dep_counts": dep_counts,
            "last_counts": {k: str(v) for k, v in last.items()}, "units": sorted(set(units) - set(deps), key=sort_key),
            "places": places,
            "counts": counts, "by_status": status, "labeled": labeled,
            "prefix": org.asset_prefix or ASSET_PREFIX, "public_url": PUBLIC_URL,
            "can_write": user.role in WRITE_ROLES}


@router.get("/assets")
def list_assets(q: str | None = None, category: str | None = None, department: str | None = None,
                status: str | None = None, unlabeled: bool = False, user: User = Depends(asset_reader),
                db: Session = Depends(get_db)):
    stmt = select(*_ROW_COLS).where(Asset.org_id == user.org_id)
    if scope := unit_scope(user):
        stmt = stmt.where(Asset.unit_id == scope)
    if category:
        stmt = stmt.where(Asset.category == category)
    if department:
        stmt = stmt.where(Asset.department == department)
    if status:
        stmt = stmt.where(Asset.status == status)
    if unlabeled:
        stmt = stmt.where(Asset.label_printed_at.is_(None))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Asset.inv_no.ilike(like), Asset.name.ilike(like), Asset.brand_model.ilike(like),
                              Asset.serial.ilike(like), Asset.responsible.ilike(like),
                              Asset.department.ilike(like), Asset.ext_inv_no.ilike(like),
                              Asset.location.ilike(like)))
    return [_row_from_cols(r) for r in db.execute(stmt.order_by(Asset.seq).limit(5000))]


class AssetIn(BaseModel):
    category: str
    name: str | None = Field(default=None, max_length=300)
    brand_model: str | None = Field(default=None, max_length=200)
    serial: str | None = Field(default=None, max_length=100)
    department: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=120)
    responsible: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, pattern=r"^\d{4}$")
    year_in: int | None = Field(default=None, ge=1950, le=2100)
    receipt_doc: str | None = Field(default=None, max_length=120)
    initial_value: Decimal | None = Field(default=None, ge=0)
    residual_value: Decimal | None = Field(default=None, ge=0)
    useful_life: int | None = Field(default=None, ge=1, le=100)
    status: str = "working"
    ext_inv_no: str | None = Field(default=None, max_length=40)
    specs: dict[str, str] | None = None
    notes: str | None = Field(default=None, max_length=4000)
    session_id: int | None = None          # registered during an inventory count
    # identical pieces arriving together: each becomes its own asset with its own inventory number and QR,
    # or, with one_label (chairs, desks), one asset that counts them under a single QR
    quantity: int = Field(default=1, ge=1, le=500)
    one_label: bool = False


def _validate(data: dict) -> None:
    if "category" in data and data["category"] not in CATEGORIES:
        raise HTTPException(400, "bad_category")
    if "status" in data and data["status"] not in STATUSES:
        raise HTTPException(400, "bad_status")
    if data.get("specs") and (len(data["specs"]) > 40 or any(len(str(v)) > 300 for v in data["specs"].values())):
        raise HTTPException(400, "bad_specs")


@router.post("/assets")
def create_asset(body: AssetIn, request: Request, user: User = Depends(require(*WRITE_ROLES)),
                 db: Session = Depends(get_db)):
    data = {k: clean(v) for k, v in body.model_dump(exclude={"session_id", "quantity", "one_label"}).items()}
    _validate(data)
    if not data.get("name") and not data.get("brand_model"):
        raise HTTPException(400, "name_required")
    if body.quantity > 1 and data.get("serial"):        # a serial number belongs to one piece
        raise HTTPException(400, "serial_with_quantity")
    session = None
    if body.session_id:
        session = load_session(db, user, body.session_id)
        if session.status != "open":
            raise HTTPException(409, "session_closed")
    if data.get("serial") and db.scalar(select(Asset.id).where(Asset.org_id == user.org_id,
                                                              Asset.serial == data["serial"])):
        raise HTTPException(409, "duplicate_serial")
    data["account"] = data.get("account") or CATEGORIES[data["category"]]
    data["name"] = data.get("name") or data["brand_model"]
    if session and not data.get("department"):
        data["department"] = session.department
    seq = next_seq(db, user.org_id)
    prefix = org_prefix(db, user.org_id)
    unit_id = unit_for_department(db, user.org_id, data.get("department"))
    made = []
    group = body.one_label and body.quantity > 1
    for _ in range(1 if group else body.quantity):
        a = Asset(org_id=user.org_id, seq=seq, inv_no=make_inv_no(data["account"], seq, prefix), created_by=user.id,
                  unit_id=unit_id, qty=body.quantity if group else 1, **data)
        db.add(a)
        db.flush()
        event(db, user, a, "created", {"inv_no": a.inv_no}, session.id if session else None)
        if session:
            now = utcnow()
            a.last_seen_at = now
            db.add(InventoryItem(session_id=session.id, asset_id=a.id, result="new", found_department=a.department,
                                 found_location=a.location, found_status=a.status, scanned_at=now, scanned_by=user.id,
                                 counted=a.qty if a.qty > 1 else None))
        made.append(a)
        seq += 1
    first = made[0]
    audit(db, user, "create", "asset", first.id, client_ip(request),
          {"inv_no": first.inv_no} if len(made) == 1 else {"inv_no": first.inv_no, "to": made[-1].inv_no, "count": len(made)})
    db.commit()
    out = asset_full(db, first)
    if len(made) > 1:
        out["batch"] = [asset_row(a) for a in made]
    return out


class RenameIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=50)       # department spellings to merge
    to: str = Field(min_length=2, max_length=200)


@router.post("/assets/departments/merge")
def merge_departments(body: RenameIn, request: Request, user: User = Depends(require("chief_accountant")),
                      db: Session = Depends(get_db)):
    """Give several spellings of one department a single name (in assets and open inventory sessions)."""
    to = tidy_name(body.to)
    names = [n for n in body.names if n != to]
    assets = db.scalars(select(Asset).where(Asset.org_id == user.org_id, Asset.department.in_(names))).all()
    for a in assets:
        event(db, user, a, "updated", {"department": {"from": a.department, "to": to}})
        a.department = to
    for s in db.scalars(select(InventorySession).where(InventorySession.org_id == user.org_id,
                                                       InventorySession.department.in_(names))).all():
        s.department = to
    audit(db, user, "merge_departments", "asset", None, client_ip(request), {"from": names, "to": to,
                                                                             "assets": len(assets)})
    db.commit()
    return {"ok": True, "assets": len(assets)}


@router.get("/assets/{code}")
def get_asset(code: str, user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    return asset_full(db, load_asset(db, user, code))


class AssetPatch(BaseModel):
    category: str | None = None
    name: str | None = Field(default=None, max_length=300)
    brand_model: str | None = Field(default=None, max_length=200)
    serial: str | None = Field(default=None, max_length=100)
    department: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=120)
    responsible: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, pattern=r"^\d{4}$")
    year_in: int | None = Field(default=None, ge=1950, le=2100)
    receipt_doc: str | None = Field(default=None, max_length=120)
    initial_value: Decimal | None = Field(default=None, ge=0)
    residual_value: Decimal | None = Field(default=None, ge=0)
    useful_life: int | None = Field(default=None, ge=1, le=100)
    status: str | None = None
    ext_inv_no: str | None = Field(default=None, max_length=40)
    specs: dict[str, str] | None = None
    notes: str | None = Field(default=None, max_length=4000)
    qty: int | None = Field(default=None, ge=1, le=100000)


@router.patch("/assets/{code}")
def patch_asset(code: str, body: AssetPatch, request: Request, user: User = Depends(require(*WRITE_ROLES)),
                db: Session = Depends(get_db)):
    a = load_asset(db, user, code)
    changes = {k: clean(v) for k, v in body.model_dump(exclude_unset=True).items()}
    _validate(changes)
    if "name" in changes and not changes["name"]:
        raise HTTPException(400, "name_required")
    diff = {}
    for k, v in changes.items():
        old = getattr(a, k)
        if (str(old) if old is not None else None) != (str(v) if v is not None else None) and not (
                isinstance(old, Decimal) and v is not None and Decimal(v) == old):
            diff[k] = {"from": None if old is None else str(old), "to": None if v is None else str(v)}
            setattr(a, k, v)
    if not diff:
        return asset_full(db, a)
    sid = (it := open_item(db, a)) and it.session_id
    if "status" in diff:
        event(db, user, a, "status", diff.pop("status"), sid)
        if it:
            it.found_status = a.status
    if "department" in diff:
        a.unit_id = unit_for_department(db, a.org_id, a.department, a.id)
    if "location" in diff or "department" in diff:
        moved = {k: diff.pop(k) for k in ("department", "location") if k in diff}
        event(db, user, a, "moved", moved, sid)
    if diff:
        event(db, user, a, "updated", diff, sid)
    audit(db, user, "update", "asset", a.id, client_ip(request), {"inv_no": a.inv_no, "fields": sorted(changes)})
    db.commit()
    return asset_full(db, a)


class LabelIn(BaseModel):
    copies: int = Field(default=1, ge=1, le=20)


@router.post("/assets/{code}/label")
def label_printed(code: str, body: LabelIn, request: Request, user: User = Depends(require(*WRITE_ROLES)),
                  db: Session = Depends(get_db)):
    """Record that a label was printed (printing itself happens on the tablet / PC)."""
    a = load_asset(db, user, code)
    first = a.label_printed_at is None
    a.label_printed_at = utcnow()
    it = open_item(db, a)
    if it and it.result in ("pending", "found"):
        it.result = "labeled"
        it.scanned_at = it.scanned_at or utcnow()
        it.scanned_by = it.scanned_by or user.id
        a.last_seen_at = utcnow()
    event(db, user, a, "label", {"copies": body.copies, "first": first}, it.session_id if it else None)
    db.commit()
    return asset_full(db, a)


@router.post("/labels/printed")
def labels_printed(body: dict, user: User = Depends(require(*WRITE_ROLES)), db: Session = Depends(get_db)):
    """Bulk version for a printed sheet of labels: {"codes": [...]}."""
    codes = [code_from_scan(c) for c in (body.get("codes") or [])][:1000]
    assets = db.scalars(select(Asset).where(Asset.org_id == user.org_id, Asset.inv_no.in_(codes))).all()
    now = utcnow()
    for a in assets:
        first = a.label_printed_at is None
        a.label_printed_at = now
        event(db, user, a, "label", {"copies": 1, "first": first, "bulk": True})
    db.commit()
    return {"ok": True, "count": len(assets)}


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/assets/{code}/note")
def add_note(code: str, body: NoteIn, user: User = Depends(require(*WRITE_ROLES)), db: Session = Depends(get_db)):
    a = load_asset(db, user, code)
    it = open_item(db, a)
    event(db, user, a, "note", {"text": body.text.strip()}, it.session_id if it else None)
    db.commit()
    return asset_full(db, a)


class WriteOffIn(BaseModel):
    qty: int = Field(default=1, ge=1, le=100000)
    reason: Literal["broken", "lost", "worn", "other"] = "broken"
    note: str | None = Field(default=None, max_length=2000)


@router.post("/assets/{code}/writeoff")
def write_off(code: str, body: WriteOffIn, request: Request, user: User = Depends(require(*WRITE_ROLES)),
              db: Session = Depends(get_db)):
    """Take pieces off the books (broken, lost), e.g. 2 of 10 chairs found broken at a stock-take.

    Part of a set: the count and the value go down in proportion, the rest stays on the same QR.
    All of it (or a single thing): the asset becomes written off and keeps its value as it was."""
    a = load_asset(db, user, code)
    if a.status == "written_off":
        raise HTTPException(409, "asset_written_off")
    have = a.qty or 1
    if body.qty > have:
        raise HTTPException(400, "writeoff_too_many")
    value_out = {}
    if body.qty < have:
        share = Decimal(body.qty) / Decimal(have)
        for f in ("initial_value", "residual_value"):
            v = getattr(a, f)
            if v is not None:
                part = (Decimal(v) * share).quantize(Decimal("0.01"))
                value_out[f] = str(part)
                setattr(a, f, Decimal(v) - part)
        a.qty = have - body.qty
    else:
        a.status = "written_off"
    it = open_item(db, a)
    if it:
        it.written_off = (it.written_off or 0) + body.qty
        if a.status == "written_off":
            it.found_status = a.status
    event(db, user, a, "written_off", {"qty": body.qty, "left": 0 if a.status == "written_off" else a.qty,
                                       "reason": body.reason, "note": clean(body.note), "value": value_out or None,
                                       "session": it.session.number if it else None}, it.session_id if it else None)
    audit(db, user, "write_off", "asset", a.id, client_ip(request),
          {"inv_no": a.inv_no, "qty": body.qty, "of": have, "reason": body.reason})
    db.commit()
    return asset_full(db, a)


def move_photos_to_db(db: Session) -> int:
    """Photos saved as files by earlier versions (backend/data/photos/<org>/<asset>.img) go into the database."""
    folder = DATA_DIR / "photos"
    if not folder.is_dir():
        return 0
    n = 0
    for f in folder.glob("*/*.img"):
        a = db.get(Asset, int(f.stem)) if f.stem.isdigit() else None
        if a and not db.get(AssetPhoto, a.id):
            db.add(AssetPhoto(asset_id=a.id, data=f.read_bytes()))
            a.has_photo = True
            n += 1
    if n:
        db.commit()
    return n


@router.post("/assets/{code}/photo")
async def upload_photo(code: str, request: Request, file: UploadFile = File(...),
                       user: User = Depends(require(*WRITE_ROLES)), db: Session = Depends(get_db)):
    a = load_asset(db, user, code)
    data = await file.read(MAX_PHOTO + 1)
    if len(data) > MAX_PHOTO:
        raise HTTPException(413, "file_too_large")
    if not any(data.startswith(sig) for sig in PHOTO_TYPES) or (data.startswith(b"RIFF") and data[8:12] != b"WEBP"):
        raise HTTPException(400, "not_an_image")
    row = db.get(AssetPhoto, a.id)
    if row:
        row.data, row.created_at = data, utcnow()
    else:
        db.add(AssetPhoto(asset_id=a.id, data=data))
    a.has_photo = True
    it = open_item(db, a)
    event(db, user, a, "photo", None, it.session_id if it else None)
    audit(db, user, "photo", "asset", a.id, client_ip(request), {"inv_no": a.inv_no, "bytes": len(data)})
    db.commit()
    return asset_full(db, a)


@router.get("/assets/{code}/photo")
def get_photo(code: str, user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    a = load_asset(db, user, code)
    row = db.get(AssetPhoto, a.id) if a.has_photo else None
    if not row:
        raise HTTPException(404, "no_photo")
    data = row.data
    mime = next((m for sig, m in PHOTO_TYPES.items() if data.startswith(sig)), "application/octet-stream")
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=300"})


# ------------------------------------------------------------------ inventory sessions

@router.get("/inventory/sessions")
def list_sessions(user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    rows = db.scalars(select(InventorySession).where(InventorySession.org_id == user.org_id).options(
        selectinload(InventorySession.items)).order_by(InventorySession.id.desc())).all()
    return [session_out(s) for s in rows]


class SessionIn(BaseModel):
    department: str | None = Field(default=None, max_length=200)
    category: str | None = None
    on_date: date | None = None
    commission: str | None = Field(default=None, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)
    kind: Literal["initial", "check"] = "check"
    reuse_open: bool = False        # a re-check of a place that already has an open one continues that one


@router.post("/inventory/sessions")
def create_session(body: SessionIn, request: Request, user: User = Depends(require(*WRITE_ROLES)),
                   db: Session = Depends(get_db)):
    if body.category and body.category not in CATEGORIES:
        raise HTTPException(400, "bad_category")
    if body.kind == "initial" and not clean(body.department):       # a first visit is to one place
        raise HTTPException(400, "initial_needs_department")
    if body.reuse_open and clean(body.department):
        sid = db.scalar(select(InventorySession.id).where(
            InventorySession.org_id == user.org_id, InventorySession.status == "open",
            InventorySession.department == clean(body.department), InventorySession.category.is_(None),
            or_(InventorySession.kind == body.kind, InventorySession.kind.is_(None)) if body.kind == "check"
            else InventorySession.kind == body.kind)
            .order_by(InventorySession.id.desc()).limit(1))
        if sid:
            return {**session_out(load_session(db, user, sid), items=True), "reused": True}
    on = body.on_date or date.today()
    n = db.scalar(select(func.count()).where(InventorySession.org_id == user.org_id,
                                             InventorySession.number.like(f"%/{on.year}"))) or 0
    s = InventorySession(org_id=user.org_id, number=f"{n + 1}/{on.year}", on_date=on,
                         department=clean(body.department), category=body.category, kind=body.kind,
                         commission=clean(body.commission), notes=clean(body.notes), created_by=user.id)
    db.add(s)
    db.flush()
    stmt = select(Asset).where(Asset.org_id == user.org_id, Asset.status != "written_off")
    if s.department:
        stmt = stmt.where(Asset.department == s.department)
    if s.category:
        stmt = stmt.where(Asset.category == s.category)
    assets = db.scalars(stmt).all()
    # a first visit starts from an empty list: everything is registered there and then; a check needs a list
    if not assets and not (body.kind == "initial" and s.department):
        raise HTTPException(400, "no_assets_in_scope")
    for a in assets:
        db.add(InventoryItem(session_id=s.id, asset_id=a.id, expected_department=a.department,
                             expected_location=a.location, expected_status=a.status, expected_qty=a.qty or 1))
    audit(db, user, "create", "inventory", s.id, client_ip(request),
          {"number": s.number, "department": s.department, "assets": len(assets)})
    db.commit()
    return session_out(load_session(db, user, s.id), items=True)


@router.get("/inventory/sessions/{sid}")
def get_session(sid: int, user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    return session_out(load_session(db, user, sid), items=True)


class ScanIn(BaseModel):
    code: str = Field(min_length=3, max_length=500)
    location: str | None = Field(default=None, max_length=120)      # room the commission is in now


@router.post("/inventory/sessions/{sid}/scan")
def scan(sid: int, body: ScanIn, user: User = Depends(require(*WRITE_ROLES)), db: Session = Depends(get_db)):
    s = load_session(db, user, sid)
    if s.status != "open":
        raise HTTPException(409, "session_closed")
    a = load_asset(db, user, body.code)
    it = next((x for x in s.items if x.asset_id == a.id), None)
    already = bool(it and it.scanned_at)
    here = clean(body.location)
    if not it:            # belongs to another department (or was added after the session started)
        it = InventoryItem(session_id=s.id, asset_id=a.id, result="pending", expected_department=a.department,
                           expected_location=a.location, expected_status=a.status, expected_qty=a.qty or 1)
        db.add(it)
        s.items.append(it)
    if not already:
        now = utcnow()
        it.scanned_at, it.scanned_by = now, user.id
        it.found_department = s.department or a.department
        it.found_location = here or a.location
        it.found_status = a.status
        out_of_scope = bool(s.department and a.department != s.department)
        room_changed = bool(here and a.location and here.lower() != a.location.lower())
        if it.result in ("pending", "missing"):
            it.result = "moved" if (out_of_scope or room_changed) else "found"
        a.last_seen_at = now
        event(db, user, a, "found", {"session": s.number, "location": it.found_location, "result": it.result}, s.id)
        db.commit()
    db.refresh(it)
    return {"already": already, "item": item_out(it), "asset": asset_full(db, a)}


class ItemPatch(BaseModel):
    result: str | None = None
    found_location: str | None = Field(default=None, max_length=120)
    found_department: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=2000)
    apply_location: bool = False        # write the found room / department into the asset card
    counted: int | None = Field(default=None, ge=0, le=100000)      # pieces counted of a set under one QR


@router.post("/inventory/sessions/{sid}/items/{item_id}")
def update_item(sid: int, item_id: int, body: ItemPatch, user: User = Depends(require(*WRITE_ROLES)),
                db: Session = Depends(get_db)):
    s = load_session(db, user, sid)
    if s.status != "open":
        raise HTTPException(409, "session_closed")
    it = next((x for x in s.items if x.id == item_id), None)
    if not it:
        raise HTTPException(404, "not_found")
    a = it.asset
    data = body.model_dump(exclude_unset=True)
    if "result" in data:
        if data["result"] not in ("pending", "found", "moved", "labeled"):
            raise HTTPException(400, "bad_result")
        it.result = data["result"]
        if it.result == "pending":
            it.scanned_at = it.scanned_by = it.found_location = it.found_department = None
        elif not it.scanned_at:
            it.scanned_at, it.scanned_by = utcnow(), user.id
            a.last_seen_at = it.scanned_at
            event(db, user, a, "found", {"session": s.number, "result": it.result, "manual": True}, s.id)
    for k in ("found_location", "found_department", "note"):
        if k in data:
            setattr(it, k, clean(data[k]))
    if data.get("counted") is not None:
        it.counted = data["counted"]
        if it.result == "pending":          # counting it means it was seen
            it.result = "found"
            it.scanned_at, it.scanned_by = utcnow(), user.id
            a.last_seen_at = it.scanned_at
        event(db, user, a, "counted", {"session": s.number, "counted": it.counted,
                                       "expected": it.expected_qty or a.qty}, s.id)
    if body.apply_location:
        moved = {}
        for field, val in (("location", it.found_location), ("department", it.found_department)):
            if val and val != getattr(a, field):
                moved[field] = {"from": getattr(a, field), "to": val}
                setattr(a, field, val)
        if moved:
            event(db, user, a, "moved", moved, s.id)
    db.commit()
    db.refresh(it)
    return {"item": item_out(it), "asset": asset_full(db, a)}


@router.post("/inventory/sessions/{sid}/close")
def close_session(sid: int, request: Request, user: User = Depends(require(*WRITE_ROLES)),
                  db: Session = Depends(get_db)):
    s = load_session(db, user, sid)
    if s.status != "open":
        raise HTTPException(409, "session_closed")
    missing = 0
    for it in s.items:
        if it.result == "pending":
            it.result = "missing"
            missing += 1
            event(db, user, it.asset, "missing", {"session": s.number}, s.id)
    s.status, s.closed_at, s.closed_by = "closed", utcnow(), user.id
    audit(db, user, "close", "inventory", s.id, client_ip(request), {"number": s.number, "missing": missing})
    db.commit()
    return session_out(load_session(db, user, s.id), items=True)


# ------------------------------------------------------------------ INV-1 act (Excel)

RESULT_INITIAL_RU = "Взято на учёт (первичная инвентаризация)"


def act_result(s: InventorySession, it: InventoryItem, fact: int, book: int) -> str:
    text = RESULT_INITIAL_RU if s.kind == "initial" and it.result == "new" else RESULT_RU.get(it.result, it.result)
    if it.result not in ("missing", "pending", "new") and fact < book:
        text += f"; недостача {book - fact} шт."
    if it.written_off:
        text += f"; списано {it.written_off} шт."
    return text
RESULT_RU = {"found": "В наличии", "labeled": "В наличии (новая бирка)", "moved": "В наличии, другое место",
             "new": "Выявлено (излишек)", "missing": "Недостача", "pending": "Не проверено"}


@router.get("/inventory/sessions/{sid}/act.xlsx")
def session_act(sid: int, user: User = Depends(asset_reader), db: Session = Depends(get_db)):
    s = load_session(db, user, sid)
    org = db.get(Organization, user.org_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "ИНВ-1"
    thin = Side(style="thin", color="999999")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="E8EEF7")
    widths = [5, 38, 18, 18, 26, 14, 8, 14, 8, 14, 24]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws["A1"] = org.name
    ws["A2"] = "ИНВЕНТАРИЗАЦИОННАЯ ОПИСЬ ОСНОВНЫХ СРЕДСТВ (форма ИНВ-1)"
    ws["A2"].font = Font(bold=True, size=13)
    ws["A3"] = (f"№ {s.number} от {s.on_date:%d.%m.%Y}   ·   Подразделение: {s.department or 'все'}"
                f"   ·   Статус: {'завершена' if s.status == 'closed' else 'идёт'}")
    heads = ["№", "Наименование, марка", "Инвентарный №", "Заводской №", "Подразделение / место", "Счёт",
             "Факт, кол.", "Факт, стоим.", "Учёт, кол.", "Учёт, стоим.", "Результат"]
    r0 = 5
    for j, h in enumerate(heads, start=1):
        c = ws.cell(r0, j, h)
        c.font, c.fill, c.border = bold, head_fill, box
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    rows = sorted(s.items, key=lambda it: (sort_key(it.asset.department or ""), it.asset.seq))
    totals = {"fact": 0, "book": 0, "fact_sum": Decimal(0), "book_sum": Decimal(0)}
    for i, it in enumerate(rows, start=1):
        a = it.asset
        value = a.residual_value if a.residual_value is not None else a.initial_value
        if value is not None:               # the value of one piece (a set under one QR is valued as a whole)
            value = value / (a.qty or 1)
        book = 0 if it.result == "new" else (it.expected_qty or 1)
        fact = 0 if it.result in ("missing", "pending") else (
            it.counted if it.counted is not None else (a.qty or 1) if it.result == "new" else book)
        place = " / ".join(x for x in (it.found_department or a.department, it.found_location or a.location) if x)
        title = a.name if not a.brand_model or a.brand_model == a.name else f"{a.name} ({a.brand_model})"
        vals = [i, title, a.inv_no, a.serial, place, a.account, fact, float(value) * fact if value is not None else None,
                book, float(value) * book if value is not None else None, act_result(s, it, fact, book)]
        for j, v in enumerate(vals, start=1):
            c = ws.cell(r0 + i, j, v)
            c.border = box
            if j in (8, 10):
                c.number_format = "#,##0.00"
        totals["fact"] += fact
        totals["book"] += book
        if value is not None:
            totals["fact_sum"] += value * fact
            totals["book_sum"] += value * book
    rt = r0 + len(rows) + 1
    ws.cell(rt, 2, "ИТОГО").font = bold
    for j, v in ((7, totals["fact"]), (8, float(totals["fact_sum"])), (9, totals["book"]),
                 (10, float(totals["book_sum"]))):
        c = ws.cell(rt, j, v)
        c.font, c.border = bold, box
        if j in (8, 10):
            c.number_format = "#,##0.00"
    counts = session_counts(s.items)
    r = rt + 2
    ws.cell(r, 2, f"Недостача: {counts['missing']}   ·   Излишек (выявлено): {counts['new']}   ·   "
                  f"Изменено место: {counts['moved']}").font = bold
    r += 2
    ws.cell(r, 2, "Члены комиссии:").font = bold
    for name in (s.commission or "").splitlines() or ["", "", ""]:
        r += 1
        ws.cell(r, 2, name.strip() or "_______________________")
        ws.cell(r, 5, "подпись ____________")
    r += 2
    ws.cell(r, 2, "Материально ответственное лицо: _______________________")
    buf = io.BytesIO()
    wb.save(buf)
    name = f"INV-1_{s.number.replace('/', '-')}.xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ------------------------------------------------------------------ import from the inventory workbook

SHEET_CATEGORY = [("noutbuk", "laptop"), ("laptop", "laptop"), ("monoblok", "monoblock"), ("printer", "printer"),
                  ("monitor", "monitor"), ("kompyuter", "computer"), ("computer", "computer")]
STATUS_WORDS = [("ta'mir", "repair"), ("nosoz", "broken"), ("ishlamay", "broken"), ("yaroqsiz", "broken"),
                ("hisobdan", "written_off"), ("soz", "working"), ("ishlay", "working"), ("yaxshi", "working")]


def tidy_name(s: str | None) -> str | None:
    """One spelling for names typed by hand: Uzbek apostrophes (‘ ’ ` ʻ ʼ) -> ', Azeri ə -> a, single spaces."""
    if not s:
        return s
    s = re.sub(r"[‘’ʻʼ`´]", "'", s).replace("ə", "a").replace("Ə", "A")
    return re.sub(r"\s+", " ", s).strip()


def _n(s: str) -> str:
    s = re.sub(r"[‘’ʻʼ`´]", "'", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def _column_key(h: str) -> str | None:
    h = _n(h)
    if not h:
        return None
    if h == "№" or h.startswith("№ ") or h in ("n", "no"):
        return "no"
    rules = [("inventar", "ext_inv_no"), ("bo'lim", "department"), ("xona", "department"),
             ("foydalanuvchi", "responsible"), ("mas'ul", "responsible"), ("brend", "brand_model"),
             ("model", "brand_model"), ("seriya", "serial"), ("protsessor", "cpu"), ("cpu", "cpu"),
             ("ram", "ram_gb"), ("hdd", "storage_gb"), ("ssd", "storage_gb"), ("ekran", "screen"),
             ("batareya", "battery"), ("operatsion", "os"), ("mac", "mac"), ("izoh", "notes"),
             ("internet turi", "internet_type"), ("internetga", "internet"), ("printer turi", "printer_type"),
             ("ulanish", "connection"), ("kirim yili", "year_in"), ("qiymat", "initial_value"),
             ("joylashuv", "location")]
    if h.startswith("ip"):
        return "ip"
    if h == "holati":
        return "status"
    for word, key in rules:
        if word in h:
            return key
    return None


SPEC_KEYS = ("cpu", "ram_gb", "storage_gb", "screen", "battery", "os", "ip", "mac", "internet", "internet_type",
             "printer_type", "connection")


def import_assets(db: Session, user: User, sheets: list[tuple[str, list[list[str]]]], commit: bool) -> dict:
    prefix = org_prefix(db, user.org_id)
    problems: list[dict] = []
    parsed: list[dict] = []
    for title, rows in sheets:
        category = next((c for w, c in SHEET_CATEGORY if w in _n(title)), None)
        if not category:
            continue
        header_at, cols = None, {}
        for i, row in enumerate(rows[:30]):
            keys = {j: _column_key(c) for j, c in enumerate(row)}
            if "no" in keys.values() and "department" in keys.values():
                header_at = i
                for j, k in keys.items():
                    if k and k not in cols:
                        cols[k] = j
                break
        if header_at is None:
            problems.append({"level": "warn", "code": "sheet_no_header", "params": {"sheet": title}})
            continue
        for row in rows[header_at + 1:]:
            get = lambda k: (row[cols[k]].strip() if k in cols and cols[k] < len(row) else "")  # noqa: E731
            no = get("no")
            if not re.fullmatch(r"\d+", no):
                continue
            dept, brand = get("department"), get("brand_model")
            if not dept and not brand and not get("responsible"):
                continue
            if " / " in dept:
                dept = dept.split(" / ", 1)[1].strip()
            dept = tidy_name(dept)
            raw_status = _n(get("status"))
            status = next((s for w, s in STATUS_WORDS if w in raw_status), "working")
            if raw_status and not any(w in raw_status for w, _ in STATUS_WORDS):
                problems.append({"level": "info", "code": "unknown_status",
                                 "params": {"sheet": title, "no": no, "value": get("status")}})
            year = get("year_in")
            value = get("initial_value").replace(" ", "").replace(",", ".")
            parsed.append({
                "sheet": title, "no": no, "category": category, "department": dept or None,
                "responsible": get("responsible") or None, "brand_model": re.sub(r"\s+", " ", brand) or None,
                "serial": get("serial") or None, "ext_inv_no": get("ext_inv_no") or None,
                "location": get("location") or None, "notes": get("notes") or None, "status": status,
                "year_in": int(year) if re.fullmatch(r"(19|20)\d\d", year) else None,
                "initial_value": Decimal(value) if re.fullmatch(r"\d+(\.\d+)?", value) else None,
                "specs": {k: get(k) for k in SPEC_KEYS if get(k)},
            })
    if not parsed:
        problems.append({"level": "error", "code": "no_rows"})
        return {"summary": {}, "preview": [], "problems": problems, "new_nomenclature": []}

    existing = set(db.scalars(select(Asset.source_ref).where(Asset.org_id == user.org_id,
                                                             Asset.source_ref.is_not(None))).all())
    serials = {s: i for s, i in db.execute(select(Asset.serial, Asset.inv_no).where(
        Asset.org_id == user.org_id, Asset.serial.is_not(None))).all()}
    seen_serials: set[str] = set()
    seq = next_seq(db, user.org_id)
    summary: dict[str, int] = {"new": 0, "existing": 0}
    preview = []
    for p in parsed:
        ref = f"{p['sheet']}#{p['no']}"
        state = "new"
        if ref in existing:
            state = "exists"
        elif p["serial"] and (p["serial"] in serials or p["serial"] in seen_serials):
            state = "exists"
            problems.append({"level": "info", "code": "duplicate_serial", "params": {"serial": p["serial"]}})
        if p["serial"]:
            seen_serials.add(p["serial"])
        inv_no = None
        if state == "new":
            account = CATEGORIES[p["category"]]
            inv_no = make_inv_no(account, seq, prefix)
            summary["new"] += 1
            summary[p["category"]] = summary.get(p["category"], 0) + 1
            if commit:
                a = Asset(org_id=user.org_id, seq=seq, inv_no=inv_no, account=account, created_by=user.id,
                          name=p["brand_model"] or DEFAULT_NAME.get(p["category"], p["category"]),
                          source_ref=ref, **{k: v for k, v in p.items() if k not in ("sheet", "no")})
                a.specs = a.specs or None
                db.add(a)
                db.flush()
                event(db, user, a, "imported", {"source": ref})
            seq += 1
        else:
            summary["existing"] += 1
        preview.append({"sheet": p["sheet"], "no": p["no"], "category": p["category"], "inv_no": inv_no,
                        "department": p["department"], "responsible": p["responsible"],
                        "brand_model": p["brand_model"], "serial": p["serial"], "status": p["status"],
                        "state": state})
    if summary["new"] == 0:
        problems.append({"level": "error", "code": "nothing_new"})
    return {"summary": summary, "preview": preview[:500], "problems": problems, "new_nomenclature": []}
