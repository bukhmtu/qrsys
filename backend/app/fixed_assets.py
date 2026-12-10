"""Fixed-asset accounting on top of the QR register: depreciation, department -> unit links, move acts.

- depreciation: straight-line (равномерный метод), see assets.depreciation; statement on a date + Excel
- departments:  the free-text "department" of imported assets is linked to a structural unit (station, office
                department, facility). The link is stored on every asset (assets.unit_id) and lets a station head see
                the equipment of their own station.
- moves:        act of an internal move (OS-2): several assets change department / room / responsible person at once;
                the act keeps the "from" side so it prints the same forever.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .assets import (ACCOUNTING_ROLES, CATEGORIES, asset_row, clean, code_from_scan, depreciation, event, life_years,
                     open_item, tidy_name)
from .db import get_db
from .deps import asset_reader as worker, audit, client_ip, require, sort_key
from .models import Asset, AssetMove, Organization, Unit, User
from .reports import NUM, REPORT_ROLES, _head, _m, _row, _sheet, _xlsx

from .fastjson import FastRoute

router = APIRouter(prefix="/api/fixed", route_class=FastRoute)
ZERO = Decimal(0)
LINK_ROLES = ("chief_accountant", "accountant")            # who may link departments to units
LINK_KINDS = ("station", "department", "facility", "warehouse")


def _unit_out(u: Unit | None) -> dict | None:
    return None if not u else {"id": u.id, "name": u.name, "kind": u.kind}


# ------------------------------------------------------------------ depreciation

def depreciation_data(db: Session, user: User, on: date, department: str | None, category: str | None,
                      account: str | None, written_off: bool) -> dict:
    stmt = select(Asset).where(Asset.org_id == user.org_id)
    if not written_off:
        stmt = stmt.where(Asset.status != "written_off")
    if department:
        stmt = stmt.where(Asset.department == department)
    if category:
        stmt = stmt.where(Asset.category == category)
    if account:
        stmt = stmt.where(Asset.account == account)
    rows, no_value = [], 0
    tot = dict.fromkeys(("initial", "accumulated", "net", "monthly", "period"), ZERO)
    for a in db.scalars(stmt.order_by(Asset.seq)).all():
        d = depreciation(a, on)
        if not d:
            no_value += 1
            continue
        rows.append({**asset_row(a), **{k: (_m(v) if isinstance(v, Decimal) else v) for k, v in d.items()}})
        for k in ("initial", "accumulated", "net", "monthly"):
            tot[k] += d[k]
        tot["period"] += d["this_year"]
    rows.sort(key=lambda r: (sort_key(r["department"] or ""), r["inv_no"]))
    return {"on_date": str(on), "rows": rows, "no_value": no_value, "totals": {k: _m(v) for k, v in tot.items()},
            "useful_life": {c: life_years(c) for c in CATEGORIES}}


@router.get("/depreciation")
def depreciation_report(on_date: date | None = None, department: str | None = None, category: str | None = None,
                        account: str | None = None, written_off: bool = False,
                        user: User = Depends(require(*REPORT_ROLES)), db: Session = Depends(get_db)):
    return depreciation_data(db, user, on_date or date.today(), department, category, account, written_off)


@router.get("/depreciation.xlsx")
def depreciation_xlsx(on_date: date | None = None, department: str | None = None, category: str | None = None,
                      account: str | None = None, written_off: bool = False,
                      user: User = Depends(require(*REPORT_ROLES)), db: Session = Depends(get_db)):
    on = on_date or date.today()
    data = depreciation_data(db, user, on, department, category, account, written_off)
    org = db.get(Organization, user.org_id)
    wb, ws, r = _sheet("Амортизация", org, [
        f"ВЕДОМОСТЬ НАЧИСЛЕНИЯ АМОРТИЗАЦИИ ОСНОВНЫХ СРЕДСТВ на {on:%d.%m.%Y}",
        "Метод: линейный (равномерный); начало начисления — 1 января года ввода в эксплуатацию"
        + (f"   ·   Подразделение: {department}" if department else "")])
    r = _head(ws, r, ["№", "Инв. №", "Наименование", "Подразделение", "Счёт", "Год ввода", "Срок, лет", "Норма, %",
                      "Первоначальная стоимость", "Амортизация в месяц", "Месяцев начислено",
                      f"Амортизация за {on.year} г.", "Накопленная амортизация", "Остаточная стоимость"],
              [5, 17, 34, 26, 7, 8, 7, 8, 15, 13, 10, 14, 15, 15])
    money = {i: NUM for i in (9, 10, 12, 13, 14)}
    for i, x in enumerate(data["rows"], start=1):
        r = _row(ws, r, [i, x["inv_no"], x["name"], x["department"], x["account"], x["year_in"], x["life_years"],
                         x["rate"], float(x["initial"]), float(x["monthly"]), x["months"], float(x["this_year"]),
                         float(x["accumulated"]), float(x["net"])], money)
    t = data["totals"]
    r = _row(ws, r, ["", "", "ИТОГО", "", "", "", "", "", float(t["initial"]), float(t["monthly"]), "",
                     float(t["period"]), float(t["accumulated"]), float(t["net"])], money, bold=True)
    if data["no_value"]:
        ws.cell(row=r + 1, column=3, value=f"Без стоимости или года ввода (не вошли в ведомость): {data['no_value']}")
    ws.cell(row=r + 3, column=3, value="Главный бухгалтер ____________________")
    ws.freeze_panes = ws.cell(row=7, column=4)
    return _xlsx(wb, f"Amortizatsiya_{on:%Y-%m-%d}.xlsx")


# ------------------------------------------------------------------ department -> unit

_CYR = dict(zip("абвгдезийклмнопрстуфхцчшщъыьэюяёўқғҳж",
                ["a", "b", "v", "g", "d", "e", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
                 "x", "ts", "ch", "sh", "sh", "", "i", "", "e", "yu", "ya", "yo", "o", "q", "g", "x", "j"]))
_STOP = {"ржу", "rju", "bolimi", "bolim", "otdel", "отдел", "st", "ст", "sektori", "sektor", "ishlari", "va", "xojaligi",
         "xujaligi", "xojalik", "boyicha"}


def _tokens(s: str) -> set[str]:
    s = "".join(_CYR.get(ch, ch) for ch in (s or "").lower()).replace("h", "x")
    s = re.sub(r"[`'ʻʼ‘’]", "", s)
    return {w for w in re.split(r"[^a-z0-9]+", s) if len(w) >= 4 and w not in _STOP}


def _suggest(department: str, units: list[Unit]) -> Unit | None:
    """Best unit for a department name: every word of the unit name must appear in the department name, as a stem
    ("Кадр" ~ "Kadrlar") or sharing the first six letters. Cyrillic and Latin spellings are compared."""
    dt = _tokens(department)

    def same(unit_word: str, dep_word: str) -> bool:
        return dep_word.startswith(unit_word) or (len(unit_word) >= 6 and unit_word[:6] == dep_word[:6])

    best, score, tie = None, 0, False
    for u in units:
        ut = _tokens(u.name)
        if not ut or not all(any(same(a, b) for b in dt) for a in ut):
            continue
        s = len(ut)
        if s > score:
            best, score, tie = u, s, False
        elif s and s == score:
            tie = True
    return None if tie else best


@router.get("/departments")
def departments(user: User = Depends(worker), db: Session = Depends(get_db)):
    units = db.scalars(select(Unit).where(Unit.org_id == user.org_id, Unit.is_active.is_(True),
                                          Unit.kind.in_(LINK_KINDS))).all()
    by_id = {u.id: u for u in units}
    per_dep: dict[str, Counter] = {}
    for dep, unit_id, n in db.execute(select(Asset.department, Asset.unit_id, func.count()).where(
            Asset.org_id == user.org_id, Asset.department.is_not(None)).group_by(Asset.department, Asset.unit_id)):
        per_dep.setdefault(dep, Counter())[unit_id] += n
    rows = []
    for dep, cnt in per_dep.items():
        linked = [uid for uid in cnt if uid]
        unit = by_id.get(cnt.most_common(1)[0][0]) if linked else None
        if linked and not unit:                         # most common is "not linked": take the most common link
            unit = by_id.get(max(linked, key=lambda uid: cnt[uid]))
        rows.append({"department": dep, "count": sum(cnt.values()), "unit": _unit_out(unit),
                     "partial": bool(linked) and (len(cnt) > 1),
                     "suggest": None if unit else _unit_out(_suggest(dep, units))})
    rows.sort(key=lambda r: (r["unit"] is not None, sort_key(r["department"])))
    return {"rows": rows, "units": [_unit_out(u) for u in sorted(units, key=lambda u: (LINK_KINDS.index(u.kind),
                                                                                       sort_key(u.name)))],
            "can_edit": user.role in LINK_ROLES}


class LinkIn(BaseModel):
    department: str = Field(min_length=1, max_length=200)
    unit_id: int | None = None


class LinksIn(BaseModel):
    links: list[LinkIn] = Field(min_length=1, max_length=500)


@router.post("/departments")
def link_departments(body: LinksIn, request: Request, user: User = Depends(require(*LINK_ROLES)),
                     db: Session = Depends(get_db)):
    done = {}
    for link in body.links:
        unit = None
        if link.unit_id:
            unit = db.get(Unit, link.unit_id)
            if not unit or unit.org_id != user.org_id or unit.kind not in LINK_KINDS:
                raise HTTPException(404, "not_found")
        assets = db.scalars(select(Asset).where(Asset.org_id == user.org_id,
                                                Asset.department == link.department)).all()
        for a in assets:
            if a.unit_id != (unit.id if unit else None):
                a.unit_id = unit.id if unit else None
        done[link.department] = {"unit": unit.name if unit else None, "assets": len(assets)}
    audit(db, user, "link_departments", "asset", None, client_ip(request), done)
    db.commit()
    return {"ok": True, "linked": done}


# ------------------------------------------------------------------ move acts (OS-2)

def move_out(m: AssetMove, full: bool = False) -> dict:
    out = {"id": m.id, "number": m.number, "on_date": str(m.on_date), "to_department": m.to_department,
           "to_unit": _unit_out(m.to_unit), "to_location": m.to_location, "to_responsible": m.to_responsible,
           "reason": m.reason, "count": len(m.items or []), "created_at": m.created_at.isoformat(),
           "author": m.author.full_name if m.author else None,
           "from_departments": sorted({i.get("from_department") or "—" for i in m.items or []}, key=sort_key)}
    if full:
        out["items"] = m.items
    return out


def load_move(db: Session, user: User, mid: int) -> AssetMove:
    m = db.scalar(select(AssetMove).where(AssetMove.id == mid, AssetMove.org_id == user.org_id).options(
        selectinload(AssetMove.to_unit), selectinload(AssetMove.author)))
    if not m:
        raise HTTPException(404, "not_found")
    return m


@router.get("/moves")
def list_moves(user: User = Depends(worker), db: Session = Depends(get_db)):
    rows = db.scalars(select(AssetMove).where(AssetMove.org_id == user.org_id).options(
        selectinload(AssetMove.to_unit), selectinload(AssetMove.author)).order_by(AssetMove.id.desc())).all()
    return [move_out(m) for m in rows]


@router.get("/moves/{mid}")
def get_move(mid: int, user: User = Depends(worker), db: Session = Depends(get_db)):
    return move_out(load_move(db, user, mid), full=True)


class MoveIn(BaseModel):
    codes: list[str] = Field(min_length=1, max_length=500)
    on_date: date | None = None
    to_department: str | None = Field(default=None, max_length=200)
    to_unit_id: int | None = None
    to_location: str | None = Field(default=None, max_length=120)
    to_responsible: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/moves")
def create_move(body: MoveIn, request: Request, user: User = Depends(require(*ACCOUNTING_ROLES)),
                db: Session = Depends(get_db)):
    to_dep, to_loc, to_resp = tidy_name(clean(body.to_department)), clean(body.to_location), clean(body.to_responsible)
    if not (to_dep or to_loc or to_resp):
        raise HTTPException(400, "move_nothing_changes")
    unit = None
    if body.to_unit_id:
        unit = db.get(Unit, body.to_unit_id)
        if not unit or unit.org_id != user.org_id or unit.kind not in LINK_KINDS:
            raise HTTPException(404, "not_found")
    codes = list(dict.fromkeys(code_from_scan(c) for c in body.codes))
    assets = db.scalars(select(Asset).where(Asset.org_id == user.org_id, Asset.inv_no.in_(codes))).all()
    if len(assets) != len(codes):
        raise HTTPException(404, "asset_not_found")
    if any(a.status == "written_off" for a in assets):
        raise HTTPException(409, "asset_written_off")
    if to_dep and not unit:                  # the department may already be linked to a unit
        unit_id = db.scalar(select(Asset.unit_id).where(Asset.org_id == user.org_id, Asset.department == to_dep,
                                                        Asset.unit_id.is_not(None)).limit(1))
        unit = db.get(Unit, unit_id) if unit_id else None
    on = body.on_date or date.today()
    n = db.scalar(select(func.count()).where(AssetMove.org_id == user.org_id,
                                             AssetMove.number.like(f"%/{on.year}"))) or 0
    items = []
    for a in sorted(assets, key=lambda a: a.seq):
        d = depreciation(a, on)
        items.append({"asset_id": a.id, "inv_no": a.inv_no, "name": a.name, "brand_model": a.brand_model,
                      "serial": a.serial, "account": a.account, "from_department": a.department,
                      "from_location": a.location, "from_responsible": a.responsible,
                      "initial_value": _m(a.initial_value) if a.initial_value is not None else None,
                      "net_value": _m(d["net"]) if d else (_m(a.residual_value) if a.residual_value is not None else None)})
    m = AssetMove(org_id=user.org_id, number=f"{n + 1}/{on.year}", on_date=on, to_department=to_dep,
                  to_unit_id=unit.id if unit else None, to_location=to_loc, to_responsible=to_resp,
                  reason=clean(body.reason), items=items, created_by=user.id)
    db.add(m)
    db.flush()
    for a in assets:
        moved = {}
        for field, val in (("department", to_dep), ("location", to_loc), ("responsible", to_resp)):
            if val and val != getattr(a, field):
                moved[field] = {"from": getattr(a, field), "to": val}
                setattr(a, field, val)
        if to_dep:
            a.unit_id = unit.id if unit else None
        it = open_item(db, a)
        event(db, user, a, "moved", {**moved, "act": m.number}, it.session_id if it else None)
    audit(db, user, "create", "asset_move", m.id, client_ip(request), {"number": m.number, "assets": len(assets),
                                                                       "to": to_dep or to_loc or to_resp})
    db.commit()
    return move_out(load_move(db, user, m.id), full=True)


@router.get("/moves/{mid}/act.xlsx")
def move_act(mid: int, user: User = Depends(worker), db: Session = Depends(get_db)):
    m = load_move(db, user, mid)
    org = db.get(Organization, user.org_id)
    to = " / ".join(x for x in (m.to_department, m.to_unit.name if m.to_unit and m.to_unit.name != m.to_department
                                else None, m.to_location) if x)
    wb, ws, r = _sheet("ОС-2", org, [
        f"АКТ № {m.number} О ВНУТРЕННЕМ ПЕРЕМЕЩЕНИИ ОСНОВНЫХ СРЕДСТВ (форма ОС-2) от {m.on_date:%d.%m.%Y}",
        f"Сдал (подразделение): {', '.join(move_out(m)['from_departments'])}",
        f"Принял (подразделение, помещение): {to or 'без изменения'}"
        + (f"   ·   Материально ответственное лицо: {m.to_responsible}" if m.to_responsible else ""),
        f"Основание: {m.reason or '_______________________________'}"])
    r = _head(ws, r, ["№", "Наименование, марка", "Инв. №", "Заводской №", "Счёт", "Откуда (подразделение, место)",
                      "МОЛ (сдал)", "Первоначальная стоимость", "Остаточная стоимость"],
              [5, 36, 17, 18, 7, 30, 24, 15, 15])
    money = {8: NUM, 9: NUM}
    tot_i = tot_n = ZERO
    for i, x in enumerate(m.items, start=1):
        title = x["name"] if not x.get("brand_model") or x["brand_model"] == x["name"] else f"{x['name']} ({x['brand_model']})"
        place = " / ".join(v for v in (x.get("from_department"), x.get("from_location")) if v)
        iv = Decimal(x["initial_value"]) if x.get("initial_value") else None
        nv = Decimal(x["net_value"]) if x.get("net_value") else None
        tot_i += iv or ZERO
        tot_n += nv or ZERO
        r = _row(ws, r, [i, title, x["inv_no"], x.get("serial"), x.get("account"), place, x.get("from_responsible"),
                         float(iv) if iv is not None else None, float(nv) if nv is not None else None], money)
    r = _row(ws, r, ["", f"ИТОГО: {len(m.items)} шт.", "", "", "", "", "", float(tot_i), float(tot_n)], money,
             bold=True)
    r += 2
    for label in ("Сдал", "Принял", "Главный бухгалтер", "Утверждаю: руководитель"):
        ws.cell(row=r, column=2, value=f"{label}:")
        ws.cell(row=r, column=3, value="____________________")
        ws.cell(row=r, column=6, value="подпись ____________     дата ________")
        r += 2
    return _xlsx(wb, f"OS-2_{m.number.replace('/', '-')}.xlsx")
